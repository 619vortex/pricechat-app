"""Price Chat production on the Spark (2026-12-29, owner: "move it all"): the muted environment can never post, poll, charge or decrypt,
and the production check refuses a standby, a wrong database, Railway-only names and any credential while muted."""

import importlib.util
import sys
from pathlib import Path

SPARK = Path(__file__).resolve().parents[2] / "docs" / "migration" / "spark"


def _load(name):
    sys.path.insert(0, str(SPARK))
    spec = importlib.util.spec_from_file_location(name, SPARK / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SC = _load("standby_check")
PE = _load("production_env")

RAILWAY = {
    "DATABASE_URL": "sqlite:////data/price_chat.db", "RAILWAY_VOLUME_MOUNT_PATH": "/data", "RAILWAY_PUBLIC_DOMAIN": "x.up.railway.app",
    "PORT": "8080", "APP_ENCRYPTION_KEY": "real-key", "ADMIN_PASSWORD_HASH": "$argon2$hash", "NOWPAYMENTS_API_KEY": "np",
    "NOWPAYMENTS_IPN_SECRET": "ipn", "PORTFOLIO_S3_SECRET": "s3", "PORTFOLIO_BUCKET": "bucket", "X_MEMBER_CLIENT_SECRET": "x",
    "INTEL_WORKER_TOKEN_SHA256": "h", "SCHEDULER_ENABLED": "true", "SCHEDULER_DISABLED_JOBS": "a,b", "CORS_ORIGINS": '["https://pricechat.live"]',
    "TELEGRAM_LONG_POLL_SECONDS": "25", "SOME_NEW_API_KEY": "k",
}


def _run(fn, env):
    SC.RESULTS.clear()
    fn(env)
    return {n: s for s, n, _ in SC.RESULTS}


def test_live_keeps_railways_values_and_drops_only_railway_names():
    live, muted, dropped = PE.build(dict(RAILWAY))
    assert dropped == ["PORT", "RAILWAY_PUBLIC_DOMAIN", "RAILWAY_VOLUME_MOUNT_PATH"]
    assert live["DATABASE_URL"] == PE.DB_URL and live["NOWPAYMENTS_API_KEY"] == "np" and live["APP_ENCRYPTION_KEY"] == "real-key"
    assert live["SCHEDULER_ENABLED"] == "true"
    assert "FAIL" not in _run(SC.check_production_env, live).values()


def test_muted_blanks_every_credential_and_cannot_decrypt_or_schedule():
    live, muted, _ = PE.build(dict(RAILWAY))
    for k in ("NOWPAYMENTS_API_KEY", "NOWPAYMENTS_IPN_SECRET", "PORTFOLIO_S3_SECRET", "X_MEMBER_CLIENT_SECRET", "INTEL_WORKER_TOKEN_SHA256",
              "SOME_NEW_API_KEY"):
        assert muted[k] == "", k
    assert muted["APP_ENCRYPTION_KEY"] not in ("", "real-key")  # its own key: what the database sealed stays sealed
    assert muted["SCHEDULER_ENABLED"] == "false" and muted["PRICECHAT_MUTED"] == "true"
    assert muted["CORS_ORIGINS"] == live["CORS_ORIGINS"] and muted["SCHEDULER_DISABLED_JOBS"] == "a,b"  # configuration kept
    r = _run(SC.check_production_env, muted)
    assert r["env:muted_no_credentials"] == "PASS" and r["env:muted_scheduler"] == "PASS" and "FAIL" not in r.values()


def test_the_check_refuses_a_credential_or_the_scheduler_while_muted():
    _, muted, _ = PE.build(dict(RAILWAY))
    assert _run(SC.check_production_env, {**muted, "NOWPAYMENTS_API_KEY": "np"})["env:muted_no_credentials"] == "FAIL"
    assert _run(SC.check_production_env, {**muted, "TELEGRAM_BOT_TOKEN": "t"})["env:muted_no_credentials"] == "FAIL"
    assert _run(SC.check_production_env, {**muted, "SCHEDULER_ENABLED": "true"})["env:muted_scheduler"] == "FAIL"


def test_the_check_refuses_a_standby_a_wrong_database_and_railway_names():
    live, _, _ = PE.build(dict(RAILWAY))
    assert _run(SC.check_production_env, {**live, "STANDBY_REPLICA": "true"})["env:not_standby"] == "FAIL"
    assert _run(SC.check_production_env, {**live, "DATABASE_URL": "sqlite:////data/price_chat.db"})["env:database"] == "FAIL"
    assert _run(SC.check_production_env, {**live, "RAILWAY_TOKEN": "x"})["env:no_railway_names"] == "FAIL"


def test_a_value_with_a_quote_is_written_safely():
    assert PE.line("A", "it's") == 'A="it\'s"'
    assert PE.line("B", 'x"y') == "B='x\"y'"
