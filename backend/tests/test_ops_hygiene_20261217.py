"""Ops hygiene 2026-12-17: scheduler instance guard, single-scheduler lease, retired jobs, deploy target guard, backup verifier."""

import asyncio
import hashlib
import importlib.util
import sqlite3
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models.routing import ScheduledJob, SchedulerLease
from app.scheduler import instance
from app.scheduler.lease import SchedulerLeaseHolder
from app.scheduler.retired import RETIRED_JOBS
from app.scheduler.scheduler import JobSpec, Scheduler

PROD = {"RAILWAY_PROJECT_ID": instance.PRODUCTION_PROJECT, "RAILWAY_SERVICE_ID": instance.PRODUCTION_SERVICE,
        "RAILWAY_ENVIRONMENT_ID": instance.PRODUCTION_ENVIRONMENT, "RAILWAY_ENVIRONMENT": "production"}
STRAY = {"RAILWAY_PROJECT_ID": "2d8d241f-56ba-4ad9-b0fa-aa04573e6d23", "RAILWAY_SERVICE_ID": "74c35650-85ab-49dc-9cd7-2a23cee0329f",
         "RAILWAY_ENVIRONMENT_ID": "65cc9840-9e4c-4617-850a-4ea9d428191f", "RAILWAY_ENVIRONMENT": "production"}
SIX = {"newsdesk.benchmark", "newsdesk.pulse", "newsdesk.pulse_metrics", "newsdesk.x_conversion_report", "newsdesk.metrics",
       "newsdesk.trending_metrics"}
REPO = Path(__file__).resolve().parents[2]


def _settings(**kw: Any) -> SimpleNamespace:
    base = {"scheduler_node_role": "", "scheduler_node_token": None, "scheduler_node_token_sha256": "", "scheduler_railway_allow": ""}
    return SimpleNamespace(**{**base, **kw})


# --- instance guard ----------------------------------------------------------------------------------------------------------


def test_local_machine_keeps_todays_behaviour() -> None:
    d = instance.decide(_settings(), env={})
    assert d.authorised and d.role == "local" and not d.on_railway


def test_production_is_authorised_with_no_new_variable() -> None:
    d = instance.decide(_settings(), env=PROD)
    assert d.authorised and d.role == "platform" and d.on_railway


@pytest.mark.parametrize("env", [
    STRAY,  # the 11-19 stray, exactly as Railway described it
    {"RAILWAY_PROJECT_ID": "b894e0b2-51ba-4eba-9062-e03d56a17228", "RAILWAY_SERVICE_ID": "x", "RAILWAY_ENVIRONMENT_ID": "y"},
    {**PROD, "RAILWAY_ENVIRONMENT_ID": "another-env-of-pricechat"},  # a staging environment of the same project
    {**PROD, "RAILWAY_SERVICE_ID": "another-service"},
    {"RAILWAY_PROJECT_ID": instance.PRODUCTION_PROJECT},  # partial: never assume production
])
def test_any_other_railway_service_is_refused(env: dict[str, str]) -> None:
    d = instance.decide(_settings(), env=env)
    assert not d.authorised and d.role is None and d.on_railway
    assert "not authorised" in d.reason and "railway up" in d.reason


def test_extra_railway_service_can_be_allowed_explicitly() -> None:
    s = _settings(scheduler_railway_allow=f"{STRAY['RAILWAY_PROJECT_ID']}:{STRAY['RAILWAY_SERVICE_ID']}:{STRAY['RAILWAY_ENVIRONMENT_ID']}")
    assert instance.decide(s, env=STRAY).authorised


def test_node_role_needs_its_token() -> None:
    good = "t0ken-for-tests"
    digest = hashlib.sha256(good.encode()).hexdigest()
    assert not instance.decide(_settings(scheduler_node_role="platform"), env=STRAY).authorised  # no token
    bad = _settings(scheduler_node_role="platform", scheduler_node_token=SecretStr("wrong"), scheduler_node_token_sha256=digest)
    assert not instance.decide(bad, env=STRAY).authorised
    ok = _settings(scheduler_node_role="platform", scheduler_node_token=SecretStr(good), scheduler_node_token_sha256=f"aa,{digest}")
    d = instance.decide(ok, env=STRAY)
    assert d.authorised and d.role == "platform"
    assert good not in d.reason and digest not in d.reason  # never the token, never its hash


def test_intel_role_is_implemented_with_its_token() -> None:
    # 2026-12-18: the Spark's collector node (allow-listed jobs only; tests/test_spark_standby_20261218.py)
    tok = "spark"
    s = _settings(scheduler_node_role="intel", scheduler_node_token=SecretStr(tok), scheduler_node_token_sha256=hashlib.sha256(tok.encode()).hexdigest())
    d = instance.decide(s, env={})
    assert d.authorised and d.role == "intel"
    assert not instance.decide(_settings(scheduler_node_role="intel"), env={}).authorised  # no token: refused
    assert not instance.decide(_settings(scheduler_node_role="banana", scheduler_node_token=SecretStr(tok),
                                         scheduler_node_token_sha256=hashlib.sha256(tok.encode()).hexdigest()), env={}).authorised


def _spec(name: str, calls: list[str], interval: int = 60) -> JobSpec:
    async def run(ctx: Any) -> dict[str, Any]:
        calls.append(name)
        return {}

    return JobSpec(name, name, name, interval, run, initial_delay_seconds=0)


def test_refused_scheduler_runs_nothing_and_writes_nothing(db: Any) -> None:
    calls: list[str] = []
    d = instance.decide(_settings(), env=STRAY)
    sched = Scheduler(SessionLocal, [_spec("ops.refused_probe", calls)], instance=d)

    async def go() -> Any:
        sched.start()
        assert sched._loop_task is None  # no loop at all
        sched.request_run("ops.refused_probe")
        return await sched.run_job("ops.refused_probe", trigger="manual")

    out = asyncio.run(go())
    assert out.status == "disabled" and out.error.startswith("This server may not run background jobs")
    assert calls == [] and db.get(ScheduledJob, "ops.refused_probe") is None  # not even the row sync
    assert sched.status()["state"] == "refused" and sched.status()["authorised"] is False


def test_app_on_a_stray_service_keeps_the_api_and_reports_the_refusal(monkeypatch: Any, fake_provider: Any, fake_embedder: Any) -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app

    for k, v in STRAY.items():
        monkeypatch.setenv(k, v)
    app = create_app(provider=fake_provider, embedder=fake_embedder, background_jobs=True)  # SCHEDULER_ENABLED=false in tests
    with TestClient(app) as c:
        sched = app.state.runtime.scheduler
        assert sched.refused and sched.lease is None and sched._loop_task is None
        assert c.get("/api/health/live").json()["status"] == "ok"  # the web app is up
        check = c.get("/api/health").json()["checks"]["scheduler_instance"]
        assert check["status"] == "fail" and check["state"] == "refused" and "not authorised" in check["detail"]
        assert c.post("/api/jobs/system.alerts/run").json()["status"] == "disabled"


def test_production_app_reports_role_platform(monkeypatch: Any, fake_provider: Any, fake_embedder: Any) -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app

    for k, v in PROD.items():
        monkeypatch.setenv(k, v)
    app = create_app(provider=fake_provider, embedder=fake_embedder, background_jobs=False)
    with TestClient(app) as c:
        sched = app.state.runtime.scheduler
        assert not sched.refused and sched.instance.role == "platform" and sched.lease is not None
        check = c.get("/api/health").json()["checks"]["scheduler_instance"]
        assert check["state"] == "off" and check["role"] == "platform"  # tests never start the loop


# --- lease -------------------------------------------------------------------------------------------------------------------


def _clear_lease() -> None:
    with SessionLocal() as s:
        s.query(SchedulerLease).delete()
        s.commit()


def test_one_lease_holder_per_database() -> None:
    _clear_lease()
    a = SchedulerLeaseHolder(SessionLocal, holder="a", ttl_s=60, renew_s=0)
    b = SchedulerLeaseHolder(SessionLocal, holder="b", ttl_s=60, renew_s=0)
    now = utcnow()
    assert a.hold(now) is True
    assert b.hold(now) is False and b.other == "a"
    assert a.hold(now + timedelta(seconds=30)) is True  # renewal
    assert b.hold(now + timedelta(seconds=60)) is False  # a renewed at +30: still held until +90
    assert b.hold(now + timedelta(seconds=91)) is True  # a went silent: b takes over by itself
    assert a.hold(now + timedelta(seconds=92)) is False and a.other == "b"  # and a, back from the dead, is now the standby
    b.release()
    assert a.hold(utcnow()) is True  # a graceful stop hands over at once
    a.release()
    _clear_lease()


def test_lease_renews_at_most_every_renew_interval() -> None:
    _clear_lease()
    a = SchedulerLeaseHolder(SessionLocal, holder="a", ttl_s=60, renew_s=15)
    now = utcnow()
    assert a.hold(now)
    first = a.last_ok_at
    assert a.hold(now + timedelta(seconds=5)) and a.last_ok_at == first  # no write
    assert a.hold(now + timedelta(seconds=16)) and a.last_ok_at != first
    a.release()
    _clear_lease()


def test_second_scheduler_on_the_same_database_stays_standby(db: Any) -> None:
    _clear_lease()
    calls: list[str] = []
    local = instance.decide(_settings(), env={})
    s1 = Scheduler(SessionLocal, [_spec("ops.lease_probe", calls)], instance=local, lease=SchedulerLeaseHolder(SessionLocal, holder="one"))
    s2 = Scheduler(SessionLocal, [_spec("ops.lease_probe", calls)], instance=local, lease=SchedulerLeaseHolder(SessionLocal, holder="two"))

    async def go() -> Any:
        assert await s1._hold_lease() is True
        assert await s2._hold_lease() is False
        return await s2.run_job("ops.lease_probe", trigger="manual")

    out = asyncio.run(go())
    assert s2.standby and out.status == "disabled" and "one" in out.error and calls == []
    assert s2.status()["state"] == "off"  # its loop isn't started in this test; the standby flag is what blocks it
    assert s2.status()["lease"]["other_holder"] == "one"
    s1.lease.release()
    _clear_lease()


def test_standby_loop_runs_no_job_then_takes_over(db: Any) -> None:
    _clear_lease()
    calls: list[str] = []
    other = SchedulerLeaseHolder(SessionLocal, holder="other", ttl_s=60, renew_s=0)
    assert other.hold()
    sched = Scheduler(SessionLocal, [_spec("ops.lease_loop", calls)], tick_seconds=0.05, instance=instance.decide(_settings(), env={}),
                      lease=SchedulerLeaseHolder(SessionLocal, holder="me", renew_s=0))

    async def go() -> None:
        sched.start()
        await asyncio.sleep(0.4)
        assert sched.standby and calls == [] and sched.status()["state"] == "standby"
        other.release()
        for _ in range(60):
            await asyncio.sleep(0.05)
            if calls:
                break
        await sched.stop()

    asyncio.run(go())
    assert calls and not sched.standby
    with SessionLocal() as s:
        row = s.get(SchedulerLease, "platform")
        assert row is not None and row.holder == "me" and row.expires_at <= utcnow()  # released on stop
    _clear_lease()


# --- retired jobs ------------------------------------------------------------------------------------------------------------


def test_the_six_redundant_jobs_are_retired() -> None:
    assert set(RETIRED_JOBS) == SIX


def test_retired_jobs_are_never_scheduled(client: Any, db: Any) -> None:
    from app.config.settings import get_settings
    from app.jobs import build_jobs

    specs = build_jobs(client.app.state.runtime)
    names = {s.name for s in specs}
    assert SIX <= names  # still registered: code, rows and tables untouched
    assert SIX <= get_settings().jobs_off(names)
    sched = client.app.state.runtime.scheduler
    assert SIX <= sched.disabled
    # every retired row due now: the scheduler's tick starts none of them
    for n in SIX:
        row = db.get(ScheduledJob, n)
        row.enabled, row.next_run_at = True, utcnow() - timedelta(minutes=5)
    db.commit()
    started: list[str] = []

    async def go() -> None:
        started.extend(await sched.tick())
        await asyncio.gather(*list(sched._running), return_exceptions=True)

    asyncio.run(go())
    assert not SIX & set(started)
    out = client.post("/api/jobs/newsdesk.metrics/run").json()
    assert out["status"] == "disabled" and "Retired" in out["error"]


def test_benchmark_experiment_is_hidden_once_retired() -> None:
    from app.terminal.feed import experiments_running

    assert experiments_running()["benchmark"] is False


def test_retirement_keeps_other_newsdesk_jobs(client: Any) -> None:
    sched = client.app.state.runtime.scheduler
    for keep in ("newsdesk.tick", "newsdesk.trending", "newsdesk.x_history", "newsdesk.telegram", "newsdesk.market_lane"):
        assert keep in sched.specs and keep not in sched.disabled


# --- deploy target guard (scripts/railway_api.py) ---------------------------------------------------------------------------


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"ops_{name}", REPO / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _info(ra: Any, **over: Any) -> dict[str, Any]:
    info = {"project": {"id": ra.PROJECT, "name": "pricechat"}, "services": [{"id": ra.SERVICE, "name": "api"}],
            "environments": [{"id": ra.ENVIRONMENT, "name": "production"}]}
    info.update(over)
    return info


def test_deploy_target_must_be_production() -> None:
    ra = _load("railway_api")
    assert ra.ids_problems() == [] and ra.target_problems(_info(ra)) == []
    assert ra.PRODUCTION_IDS["project"] == instance.PRODUCTION_PROJECT and ra.PRODUCTION_IDS["service"] == instance.PRODUCTION_SERVICE
    assert ra.target_problems(_info(ra, project={"id": ra.PROJECT, "name": "backend"}))
    assert ra.target_problems(_info(ra, services=[{"id": ra.SERVICE, "name": "backend"}]))
    assert ra.target_problems(_info(ra, environments=[{"id": ra.ENVIRONMENT, "name": "staging"}]))
    assert any("known stray" in p for p in ra.ids_problems(project="2d8d241f-56ba-4ad9-b0fa-aa04573e6d23"))
    assert ra.env_problems({"RAILWAY_PROJECT_ID": "2d8d241f-56ba-4ad9-b0fa-aa04573e6d23"})
    assert ra.env_problems({"RAILWAY_PROJECT_ID": ra.PROJECT}) == []


def test_up_checks_the_target_before_uploading(monkeypatch: Any) -> None:
    ra = _load("railway_api")
    monkeypatch.setattr(ra, "target_info", lambda: _info(ra, project={"id": ra.PROJECT, "name": "backend"}))

    def no_upload(*a: Any, **k: Any) -> Any:
        raise AssertionError("must not upload")

    monkeypatch.setattr(ra.urllib.request, "urlopen", no_upload)
    monkeypatch.setattr(ra, "token", lambda: "x")
    with pytest.raises(SystemExit, match="not production"):
        ra.up("HEAD")


def test_cli_link_resolution_follows_the_nearest_linked_parent(tmp_path: Path) -> None:
    ra = _load("railway_api")
    good = {"name": "pricechat", "project": ra.PROJECT, "environment": ra.ENVIRONMENT, "service": ra.SERVICE}
    stray = {"name": "backend", "project": "2d8d241f-56ba-4ad9-b0fa-aa04573e6d23", "environment": "e", "service": "s"}
    wt = tmp_path / "kiwi-hardening"
    (wt / "backend").mkdir(parents=True)
    (wt / "frontend").mkdir()
    (tmp_path / "loose").mkdir()
    cfg = {"projects": {str(wt): stray, str(wt / "backend"): good}}
    assert ra.link_problems(str(wt / "backend"), cfg) == []
    assert ra.link_problems(str(wt / "backend" / "app"), cfg) == []  # nested folder: the backend link applies
    assert any("known stray" in p for p in ra.link_problems(str(wt / "frontend"), cfg))  # falls back to the stray root link
    assert "not linked" in ra.link_problems(str(tmp_path / "loose"), cfg)[0]


def test_deploy_script_runs_the_target_checks() -> None:
    text = (REPO / "scripts" / "deploy-production.sh").read_text(encoding="utf-8")
    assert "railway_api.py\" check-target" in text and "railway_api.py\" check-link \"$linked\"" in text
    assert text.index("check-link") < text.index("rw up ")


# --- backup verifier (read-only) ---------------------------------------------------------------------------------------------


def test_backup_verifier_checks_a_copy_read_only(tmp_path: Path) -> None:
    vb = _load("verify_backup")
    p = tmp_path / "copy.db"
    con = sqlite3.connect(p)
    con.execute("create table alembic_version (version_num text)")
    con.execute("insert into alembic_version values ('0154_scheduler_lease')")
    con.execute("create table pokemon_cards (id integer primary key)")
    con.executemany("insert into pokemon_cards (id) values (?)", [(i,) for i in range(5)])
    con.commit()
    con.close()
    before = p.read_bytes()
    rep = vb.check_db(str(p), tables=["pokemon_cards"])
    assert rep["ok"] and rep["integrity"] == "ok" and rep["rows"] == {"pokemon_cards": 5} and rep["alembic_version"] == ["0154_scheduler_lease"]
    assert p.read_bytes() == before  # opened read-only
    rep = vb.check_db(str(p), tables=["pokemon_cards", "pl_candidates"])
    assert not rep["ok"] and rep["rows"]["pl_candidates"] is None and "missing table pl_candidates" in rep["problems"]
    assert set(vb.CANDIDATE_TABLES) >= {"pokemon_provider_valuations", "pl_candidates", "tb_posts"}
