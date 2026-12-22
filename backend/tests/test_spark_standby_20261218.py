"""DGX Spark migration (2026-12-18): the STANDBY_REPLICA guard (stage S1) and the "intel" node role (stage S3).

A standby is the API on a restored copy of production's database: it must run no job and reach no host but loopback. The intel node
runs only allow-listed store-only collectors and may not reach a publishing API. Both default off (Railway and the PC unchanged).
"""

import asyncio
import hashlib
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import requests
from pydantic import SecretStr

from app import standby
from app.config.settings import Settings
from app.scheduler import instance

PROD = {"RAILWAY_PROJECT_ID": instance.PRODUCTION_PROJECT, "RAILWAY_SERVICE_ID": instance.PRODUCTION_SERVICE,
        "RAILWAY_ENVIRONMENT_ID": instance.PRODUCTION_ENVIRONMENT}
TOK = "spark-node-token-for-tests"
TOK_SHA = hashlib.sha256(TOK.encode()).hexdigest()


def _s(**kw: Any) -> SimpleNamespace:
    base = {"scheduler_node_role": "", "scheduler_node_token": None, "scheduler_node_token_sha256": "", "scheduler_railway_allow": "",
            "standby_replica": False}
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture(autouse=True)
def _restore_httpx() -> Any:
    yield
    standby.uninstall()


# --- the scheduler decision -------------------------------------------------------------------------------------------------


def test_default_is_unchanged_everywhere() -> None:
    assert standby.mode(_s()) is None
    assert instance.decide(_s(), env={}).role == "local"
    assert instance.decide(_s(), env=PROD).role == "platform"
    assert Settings().standby_replica is False  # default off: Railway needs no new variable


@pytest.mark.parametrize("env", [{}, PROD])
def test_standby_runs_no_job_anywhere(env: dict[str, str]) -> None:
    d = instance.decide(_s(standby_replica=True), env=env)
    assert not d.authorised and d.role == "standby" and "STANDBY_REPLICA" in d.reason
    # a valid node role does not lift it
    d = instance.decide(_s(standby_replica=True, scheduler_node_role="platform", scheduler_node_token=SecretStr(TOK),
                           scheduler_node_token_sha256=TOK_SHA), env=env)
    assert not d.authorised and d.role == "standby"


def test_intel_role_runs_only_its_allow_list() -> None:
    d = instance.decide(_s(scheduler_node_role="intel", scheduler_node_token=SecretStr(TOK), scheduler_node_token_sha256=TOK_SHA), env={})
    assert d.authorised and d.role == "intel"
    names = ["tradingos.oi", "tradingos.structure", "growth.collect", "newsdesk.tick", "newsdesk.telegram", "system.backup",
             "telegram.ingest", "x.own", "newsdesk.market_lane"]
    off = instance.jobs_off_for_role(d, names)
    assert off == set(names) - {"tradingos.oi", "tradingos.structure", "growth.collect"}
    for role_env in ({}, PROD):
        assert instance.jobs_off_for_role(instance.decide(_s(), env=role_env), names) == set()  # local / platform: no allow-list


def test_intel_allow_list_holds_no_publishing_job() -> None:
    publishing = ("newsdesk.", "telegram.", "x.", "growth.originals", "growth.write", "terminal.", "predictions.", "gummy.", "system.")
    assert not [j for j in instance.ROLE_JOBS["intel"] if j.startswith(publishing) and j != "growth.collect"]


# --- the outbound refusal ---------------------------------------------------------------------------------------------------


def _req(url: str, method: str = "POST") -> httpx.Request:
    return httpx.Request(method, url)


def test_standby_refuses_every_non_loopback_host() -> None:
    for url in ("https://api.telegram.org/botX/sendMessage", "https://api.x.com/2/tweets", "https://api.hyperliquid.xyz/info",
                "https://www.sec.gov/cgi-bin/browse-edgar", "https://s3.example.com/bucket", "http://192.168.1.5:11434/api/chat"):
        why = standby.refusal(_req(url), "standby")
        assert why and why.startswith("standby replica") and "botX" not in why  # host only, never the path (tokens live there)
    for url in ("http://127.0.0.1:11434/api/tags", "http://localhost:8710/api/health", "http://[::1]:8710/x"):
        assert standby.refusal(_req(url), "standby") is None


def test_intel_refuses_publishing_and_orders_only() -> None:
    for url in ("https://api.telegram.org/botX/sendPhoto", "https://api.x.com/2/tweets", "https://upload.twitter.com/1.1/media/upload.json",
                "https://open.tiktokapis.com/v2/post/publish/", "https://discord.com/api/webhooks/1/2", "https://api.hyperliquid.xyz/exchange"):
        assert standby.refusal(_req(url), "intel"), url
    for url in ("https://api.hyperliquid.xyz/info", "https://www.okx.com/api/v5/public/liquidation-orders", "https://api.alternative.me/fng/",
                "http://127.0.0.1:11434/api/chat"):
        assert standby.refusal(_req(url), "intel") is None, url
    assert standby.refusal(_req("https://api.telegram.org/botX/sendMessage"), None) is None


def test_install_is_a_no_op_by_default() -> None:
    send = httpx.AsyncClient.send
    assert standby.install(_s()) is None
    assert httpx.AsyncClient.send is send and standby.status()["mode"] is None


def test_standby_refuses_before_a_byte_leaves(monkeypatch: Any) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"ok": True, "result": {"id": 1, "username": "b"}})

    assert standby.install(_s(standby_replica=True)) == "standby"
    assert standby.status()["mode"] == "standby"

    from app.telegram.client import TelegramBotClient, TelegramUnavailableError

    async def go() -> None:
        bot = TelegramBotClient("123:abc", transport=httpx.MockTransport(handler))
        with pytest.raises(TelegramUnavailableError) as exc:
            await bot.send_message(-100, "hello")
        assert "123:abc" not in str(exc.value)  # never the token
        with pytest.raises(TelegramUnavailableError):
            await bot.send_document(-100, b"x", "a.txt")
        await bot.aclose()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            assert (await c.get("http://127.0.0.1:8710/api/health/live")).status_code == 200  # loopback still works
            with pytest.raises(standby.PublishingRefused):
                await c.post("https://api.x.com/2/tweets", json={"text": "x"})

    asyncio.run(go())
    with httpx.Client(transport=httpx.MockTransport(handler)) as c, pytest.raises(standby.PublishingRefused):
        c.get("https://open.tiktokapis.com/v2/user/info/")
    with pytest.raises(requests.ConnectionError, match="PublishingRefused"):
        requests.Session().post("https://api.hyperliquid.xyz/exchange", json={})
    assert calls == ["http://127.0.0.1:8710/api/health/live"]  # nothing else reached a transport

    standby.uninstall()
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert c.get("https://api.telegram.org/botX/getMe").status_code == 200  # restored


def test_intel_install_refuses_orders_but_not_reads() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={})

    assert standby.install(_s(scheduler_node_role="intel")) == "intel"
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert c.post("https://api.hyperliquid.xyz/info", json={}).status_code == 200
        with pytest.raises(standby.PublishingRefused):
            c.post("https://api.hyperliquid.xyz/exchange", json={})
        with pytest.raises(standby.PublishingRefused):
            c.post("https://api.telegram.org/botX/sendMessage", json={})
    assert seen == ["/info"]


# --- the app ----------------------------------------------------------------------------------------------------------------


def test_standby_app_serves_the_api_and_runs_nothing(monkeypatch: Any, fake_provider: Any, fake_embedder: Any) -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app

    for k, v in PROD.items():  # even with production's own Railway ids, a standby stays a standby
        monkeypatch.setenv(k, v)
    app = create_app(app_settings=Settings(standby_replica=True), provider=fake_provider, embedder=fake_embedder, background_jobs=True)
    with TestClient(app, base_url="http://127.0.0.1") as c:  # the guard lets only loopback through, the test client included
        sched = app.state.runtime.scheduler
        assert sched.refused and sched.lease is None and sched._loop_task is None and sched.instance.role == "standby"
        assert c.get("/api/health/live").json()["status"] == "ok"
        check = c.get("/api/health").json()["checks"]["scheduler_instance"]
        assert check["state"] == "refused" and check["role"] == "standby"
        assert c.post("/api/jobs/system.alerts/run").json()["status"] == "disabled"
        assert standby.status()["mode"] == "standby"
        assert app.state.watchdog._task is None  # no owner alerts from a standby


def test_intel_app_disables_every_job_outside_the_allow_list(fake_provider: Any, fake_embedder: Any) -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app

    s = Settings(scheduler_node_role="intel", scheduler_node_token=SecretStr(TOK), scheduler_node_token_sha256=TOK_SHA)
    app = create_app(app_settings=s, provider=fake_provider, embedder=fake_embedder, background_jobs=False)
    with TestClient(app):
        sched = app.state.runtime.scheduler
        assert not sched.refused and sched.instance.role == "intel"
        runnable = {n for n in sched.specs if n not in sched.disabled}
        assert runnable and runnable <= instance.ROLE_JOBS["intel"]
        assert "telegram.ingest" in sched.disabled and "system.backup" in sched.disabled
        assert standby.status()["mode"] == "intel"


# --- the Spark-side start check (docs/migration/spark/standby_check.py, ExecStartPre of the standby unit) -------------------------


def _start_check() -> Any:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "docs" / "migration" / "spark" / "standby_check.py"
    spec = importlib.util.spec_from_file_location("standby_check", path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    import sys

    dont, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no __pycache__ inside docs/
    try:
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
    finally:
        sys.dont_write_bytecode = dont
    mod.RESULTS.clear()
    return mod


GOOD_ENV = {"STANDBY_REPLICA": "true", "ENVIRONMENT": "production", "DATABASE_URL": "sqlite:////var/lib/pricechat-api/data/price_chat.db",
            "SCHEDULER_ENABLED": "false", "APP_ENCRYPTION_KEY": "k" * 44, "ADMIN_PASSWORD_HASH": "scrypt$1$2$3$a$b",
            "TELEGRAM_BOT_TOKEN": "", "PATH": "/usr/bin", "INVOCATION_ID": "abc"}


def test_start_check_accepts_the_installers_environment() -> None:
    mod = _start_check()
    mod.check_env(dict(GOOD_ENV))
    assert [r for r in mod.RESULTS if r[0] == "FAIL"] == []


@pytest.mark.parametrize("extra", [
    {"TELEGRAM_BOT_TOKEN": "123:abc"}, {"X_ACCESS_TOKEN": "t"}, {"PORTFOLIO_S3_SECRET": "s"}, {"PORTFOLIO_BUCKET": "b"},
    {"NOWPAYMENTS_API_KEY": "k"}, {"RAILWAY_PROJECT_ID": "c2a48c3b"}, {"SCHEDULER_NODE_TOKEN": "t"}, {"HCLOUD_TOKEN": "t"},
    {"SOME_NEW_WEBHOOK_URL": "https://x"}, {"ANOTHER_API_KEY": "k"}, {"STANDBY_REPLICA": "false"}, {"SCHEDULER_ENABLED": "true"},
    {"DATABASE_URL": "sqlite:////data/price_chat.db"}, {"SECRETS_FILE": "/var/lib/pricechat-api/data/secrets.json"},
])
def test_start_check_refuses_credentials_and_non_standby_settings(extra: dict[str, str]) -> None:
    mod = _start_check()
    mod.check_env({**GOOD_ENV, **extra})
    failed = [r for r in mod.RESULTS if r[0] == "FAIL"]
    assert failed
    assert not any(v in " ".join(r[2] for r in mod.RESULTS) for v in extra.values() if len(v) > 5)  # names only, never a value


def _installer_env() -> dict[str, str]:
    """The environment install_api_standby.sh really writes (its heredoc), with the installer's variables filled in."""
    from pathlib import Path

    sh = (Path(__file__).resolve().parents[2] / "docs" / "migration" / "spark" / "install_api_standby.sh").read_text(encoding="utf-8")
    body = sh[sh.index('cat > "$NEW" <<EOF\n') + len('cat > "$NEW" <<EOF\n'):]
    body = body[:body.index("\nEOF\n")]
    subs = {"$DB": "/var/lib/pricechat-api/data/price_chat.db", "$DATA": "/var/lib/pricechat-api/data", "$HASH": "scrypt$1$2$3$a$b",
            "$KEY": "k" * 44}
    env: dict[str, str] = {}
    for line in body.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        k, v = line.split("=", 1)
        for name, val in sorted(subs.items(), key=lambda x: -len(x[0])):
            v = v.replace(name, val)
        env[k] = v.strip("'")
    return env


def test_start_check_accepts_what_the_installer_really_writes() -> None:
    """Owner 2026-12-18: the first Spark install stopped at iso:env:no_credentials because the installer wrote SECRETS_FILE, which
    the start check (rightly) refuses by name, while this file's hand-written GOOD_ENV passed. Check the installer's own lines."""
    env = _installer_env()
    assert env["STANDBY_REPLICA"] == "true" and env["SCHEDULER_ENABLED"] == "false" and "SECRETS_FILE" not in env
    mod = _start_check()
    mod.check_env(env)
    assert [r for r in mod.RESULTS if r[0] == "FAIL"] == [], mod.RESULTS


def test_without_secrets_file_the_store_is_new_and_next_to_the_restored_database(monkeypatch: Any) -> None:
    """Dropping the line changes nothing at run time: with the installer's whole environment (production mode), the app puts the
    store next to the restored database, a new file in the standby's own 0700 folder, never production's."""
    from pathlib import Path

    from cryptography.fernet import Fernet

    from app.config.settings import Settings

    env = _installer_env()
    env["APP_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    for k in list(__import__("os").environ):
        if k in env or k == "SECRETS_FILE":
            monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    s = Settings(_env_file=None)
    assert s.is_production
    assert Path(s.secrets_file) == Path("/var/lib/pricechat-api/data/secrets.json")


def test_spark_scripts_are_lf_and_parse() -> None:
    import shutil
    import subprocess
    from pathlib import Path

    spark = Path(__file__).resolve().parents[2] / "docs" / "migration" / "spark"
    for name in ("install_api_standby.sh", "pricechat-api-firewall.sh", "pricechat-api-standby.service", "standby_check.py"):
        assert b"\r" not in (spark / name).read_bytes(), name  # CRLF breaks bash and systemd on the Spark
    unit = (spark / "pricechat-api-standby.service").read_text(encoding="utf-8")
    for line in ("IPAddressDeny=any", "IPAddressAllow=localhost", "--host 127.0.0.1", "User=pricechat-api", "ProtectHome=yes",
                 "ExecStartPre=/opt/pricechat-api/venv/bin/python /opt/pricechat-api/standby_check.py --env", "Slice=pricechat.slice"):
        assert line in unit, line
    bash = shutil.which("bash")
    if bash:
        for name in ("install_api_standby.sh", "pricechat-api-firewall.sh"):
            r = subprocess.run([bash, "-n", str(spark / name)], capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
