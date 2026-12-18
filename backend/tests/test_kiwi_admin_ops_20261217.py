"""Admin › Kiwi Services operations view (owner 2026-12-17): app/kiwi/admin.py ops(). Every number from stored rows: requests per
service per day, the open queue with ages, failures by reason and the failure rate, p50 / p95 timings, GPU seconds and memory as the
worker reported them, the operating-cost estimate (formula, defaults labelled), genuine-active users and KiwiVPN usage.

TEST FIXTURES only: the rows below are made up in a throwaway test database."""

import datetime as dt
import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.kiwi import admin, jobs, ledger
from app.members import service as members
from app.members.catalog import ensure_catalog
from app.models.finance import FinCost
from app.models.kiwi import KiwiActiveDay, KiwiJob, KiwiUsage
from app.models.vpn import VpnAccount, VpnActiveDay, VpnDevice, VpnServer

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
GB = 1024 ** 3


def _member(db: Session) -> Any:
    ensure_catalog(db)
    m = members.create_member(db)
    db.flush()
    return m


def _job(db: Session, service: str, status: str, created: dt.datetime, *, run_ms: int | None = None, total_ms: int | None = None,
         gpu: float = 0.0, error: str = "", leased: dt.datetime | None = None, attempts: int = 0) -> KiwiJob:
    from app.kiwi import registry

    j = KiwiJob(id=str(uuid.uuid4()), kind=registry.KINDS[service], service=service, tg_user_id=1, chat_id=1, status=status, created_at=created,
                run_ms=run_ms, total_ms=total_ms, gpu_seconds=gpu, error=error, leased_at=leased, attempts=attempts,
                lease_until=(leased + dt.timedelta(minutes=3)) if leased else None,
                finished_at=created + dt.timedelta(seconds=10) if status in jobs.FINISHED else None)
    db.add(j)
    return j


def test_empty_database_is_honest_zeroes_and_nones(db: Session) -> None:
    o = admin.ops(db, NOW)
    assert o["active"] == {w: {"any": 0, "ai": 0, "vpn": 0} for w in ("d1", "d7", "d30")}
    assert len(o["days"]) == 14 and o["days"][-1] == "2026-12-17"
    assert all(r["total"] == 0 and r["per_day"] == [0] * 14 for r in o["requests"])
    assert o["queue"] == {"queued": 0, "paused": 0, "running": 0, "jobs": [], "oldest_queued_s": None, "oldest_running_s": None}
    assert o["failures"]["rate"] is None and o["failures"]["reasons"] == [] and o["failures"]["recent"] == []
    assert o["timings"]["run_p50_ms"] is None and o["timings"]["total_p95_ms"] is None
    g = o["gpu"]
    assert g["month_s"] == 0 and g["mem_used_mb"] is None and g["mem_peak_today_mb"] is None and g["jobs_not_reported"] == 0
    assert o["worker"] == {"ever": False, "last_at": None, "age_s": None, "online": False, "secure": False, "kinds_online": []}
    assert o["vpn"]["registered"] == 0 and o["vpn"]["month_gb"] == 0 and o["vpn"]["median_gb"] is None


def test_requests_queue_failures_and_timings(db: Session) -> None:
    today = NOW - dt.timedelta(hours=1)
    yesterday = NOW - dt.timedelta(days=1)
    for ms in (1000, 2000, 3000, 4000, 10_000):
        _job(db, "ai", "done", today, run_ms=ms, total_ms=ms + 500, gpu=ms / 1000)
    _job(db, "ai", "failed", today, error="model_error")
    _job(db, "ai", "failed", yesterday, error="timeout", attempts=2)
    _job(db, "images", "expired", yesterday, error="no_worker")
    _job(db, "images", "done", NOW - dt.timedelta(days=20), run_ms=99_000, gpu=50)  # Nov 27: outside every window
    _job(db, "sec", "queued", NOW - dt.timedelta(seconds=90))
    _job(db, "docs", "canceled", yesterday, error="canceled")  # the person cancelled it: not a failure
    _job(db, "audio", "leased", NOW - dt.timedelta(seconds=200), leased=NOW - dt.timedelta(seconds=40), attempts=1)
    db.add(KiwiUsage(service="ai", units=1, unit_kind="message", gpu_seconds=0, outcome="limited", created_at=today))
    db.add(KiwiUsage(service="images", units=1, unit_kind="picture", gpu_seconds=0, outcome="blocked", created_at=yesterday))
    db.add(KiwiUsage(service="ai", units=1, unit_kind="message", gpu_seconds=1, outcome="ok", created_at=today))  # a result, not a refusal
    db.commit()

    o = admin.ops(db, NOW)
    req = {r["service"]: r for r in o["requests"]}
    assert req["ai"]["today"] == 7 and req["ai"]["total"] == 8 and req["ai"]["refused"] == 1  # 6 jobs + 1 limit today, 1 job yesterday
    assert req["images"]["per_day"][-2] == 2 and req["images"]["total"] == 2  # expired job + blocked; the 20-day-old job is outside
    assert o["requests"][0]["service"] == "ai"  # most requested first
    q = o["queue"]
    assert (q["queued"], q["running"]) == (1, 1)
    assert [(j["service"], j["status"], j["age_s"], j["running_s"]) for j in q["jobs"]] == [("audio", "leased", 200, 40), ("sec", "queued", 90, None)]
    assert q["oldest_queued_s"] == 90 and q["oldest_running_s"] == 40
    f = o["failures"]
    assert (f["done"], f["failed"], f["expired"]) == (5, 2, 1) and f["rate"] == round(3 / 8, 4)
    assert f["canceled"] == 1 and f["other"] == {}  # counted on its own, outside the rate and the reasons
    stats = {s["service"]: s for s in admin.job_stats(db, NOW)}
    assert stats["docs"]["canceled_7d"] == 1 and stats["docs"]["failed_7d"] == 0 and stats["docs"]["success_rate"] is None
    assert {(r["service"], r["error"], r["count"]) for r in f["reasons"]} == {("ai", "model_error", 1), ("ai", "timeout", 1), ("images", "no_worker", 1)}
    assert len(f["recent"]) == 3 and f["recent"][0]["error"] == "model_error"
    t = o["timings"]
    assert (t["run_p50_ms"], t["run_p95_ms"]) == (3000, 10_000) and (t["total_p50_ms"], t["total_p95_ms"]) == (3500, 10_500)


def test_gpu_is_only_what_the_worker_reported(db: Session) -> None:
    _job(db, "ai", "done", NOW - dt.timedelta(hours=1), run_ms=5000, gpu=7.5)
    _job(db, "ai", "done", NOW - dt.timedelta(days=2), run_ms=5000, gpu=0)  # the worker didn't report GPU time
    db.commit()
    assert admin.ops(db, NOW)["gpu"]["mem_used_mb"] is None  # no heartbeat: "not reported"
    jobs.record_heartbeat(db, {"worker_id": "w1", "kinds": ["ai.chat"], "gpu": {"name": "GB10", "mem_used_mb": 30_000, "mem_total_mb": 120_000},
                               "security": {"passed": True}}, NOW - dt.timedelta(minutes=10))
    jobs.record_heartbeat(db, {"worker_id": "w1", "kinds": ["ai.chat"], "gpu": {"name": "GB10", "mem_used_mb": 12_000, "mem_total_mb": 120_000},
                               "security": {"passed": True}}, NOW - dt.timedelta(seconds=20))
    db.commit()
    o = admin.ops(db, NOW)
    g = o["gpu"]
    assert (g["today_s"], g["d7_s"], g["month_s"]) == (7.5, 7.5, 7.5)
    assert g["per_day"][-1] == 7.5 and g["per_day"][-3] == 0
    assert (g["jobs_reported"], g["jobs_not_reported"]) == (1, 1)
    assert (g["mem_used_mb"], g["mem_total_mb"], g["mem_peak_today_mb"], g["mem_peak_7d_mb"]) == (12_000, 120_000, 30_000, 30_000)
    w = o["worker"]
    assert w["ever"] and w["online"] and w["secure"] and w["kinds_online"] == ["ai.chat"] and w["age_s"] == 20


def test_cost_estimate_formula_defaults_and_vpn_server_sources(db: Session) -> None:
    _job(db, "images", "done", NOW - dt.timedelta(hours=1), run_ms=1000, gpu=3600)  # one GPU-hour this month
    db.commit()
    e = admin.ops(db, NOW)["estimate"]
    assert e["uses_defaults"] and all(v["default"] for v in e["inputs"].values())
    lines = {x["key"]: x for x in e["lines"]}
    assert lines["gpu"]["usd"] == round(3600 * 200 / 3_600_000 * 0.15, 4) == 0.03  # 0.2 kWh × $0.15
    assert "3,600.0 GPU-s × 200 W" in lines["gpu"]["formula"]
    assert lines["spark_baseline"]["usd"] == round(40 * 730 / 1000 * 0.15, 2)  # $4.38
    seeds = 15.09 + 8.09 + 21.09  # app/finance/service.py SEEDS (Hetzner list prices)
    assert lines["vpn_servers"]["default"] and lines["vpn_servers"]["usd"] == round(seeds, 2) and "Hetzner" in lines["vpn_servers"]["formula"]
    assert e["total_usd"] == round(0.03 + 4.38 + seeds, 2) and e["gpu_usd_per_job"] == 0.03
    # Finance's own VPN-server items win over the repo default; Admin's figure wins over both
    db.add(FinCost(vendor="hel1", category="vpn_servers", project="kiwi_vpn", amount=10.0, currency="USD", cadence="monthly", status="active"))
    db.add(FinCost(vendor="old", category="vpn_servers", project="kiwi_vpn", amount=99.0, currency="USD", cadence="monthly", status="cancelled"))
    db.commit()
    v = {x["key"]: x for x in admin.ops(db, NOW)["estimate"]["lines"]}["vpn_servers"]
    assert v["usd"] == 10.0 and not v["default"] and "Finance" in v["formula"]
    ledger.set_costs(db, {"vpn_server_usd_month": 25.0, "spark_load_watts": 100.0, "usd_per_kwh": 0.3, "spark_idle_watts": 0.0})
    db.commit()
    e = admin.ops(db, NOW)["estimate"]
    lines = {x["key"]: x for x in e["lines"]}
    assert not e["uses_defaults"] and lines["vpn_servers"]["usd"] == 25.0 and lines["gpu"]["usd"] == 0.03 and lines["spark_baseline"]["usd"] == 0


def test_active_users_and_vpn_usage(db: Session) -> None:
    a, b, c = _member(db), _member(db), _member(db)
    srv = VpnServer(name="de-1", agent_url="https://1.2.3.4:8443", agent_token_enc="x", cert_sha256="0" * 64, dns=[], online=True)
    db.add(srv)
    db.flush()
    accts = [VpnAccount(member_id=m.id) for m in (a, b)] + [VpnAccount(is_owner=True)]
    db.add_all(accts)
    db.flush()
    for i, (acct, gb) in enumerate(zip(accts, (45, 2, 500))):  # the owner's 500 GB never counts
        db.add(VpnDevice(account_id=acct.id, server_id=srv.id, name="d", public_key=f"k{i}", ip=f"10.0.0.{i + 2}", usage_month="2026-12",
                         rx_bytes=gb * GB, tx_bytes=0))
    db.add(VpnDevice(account_id=accts[1].id, server_id=srv.id, name="old", public_key="kold", ip="10.0.0.9", usage_month="2026-11", rx_bytes=GB))
    db.add(VpnActiveDay(day=NOW.date(), account_id=accts[0].id))
    db.add(VpnActiveDay(day=NOW.date() - dt.timedelta(days=10), account_id=accts[1].id))
    db.add(KiwiActiveDay(day=NOW.date() - dt.timedelta(days=3), member_id=c.id, service="ai"))
    db.add(KiwiActiveDay(day=NOW.date(), member_id=a.id, service="sec"))
    db.commit()
    o = admin.ops(db, NOW)
    assert o["active"]["d1"] == {"any": 1, "ai": 1, "vpn": 1}
    assert o["active"]["d7"] == {"any": 2, "ai": 2, "vpn": 1}
    assert o["active"]["d30"] == {"any": 3, "ai": 2, "vpn": 2}
    v = o["vpn"]
    assert v["registered"] == 2 and v["active"] == {"d1": 1, "d7": 1, "d30": 2}
    assert v["month_gb"] == 47.0 and v["accounts_with_traffic"] == 2 and v["top_gb"] == [45.0, 2.0]
    assert v["allowance_gb"] == 50 and not v["cap_set"] and v["over_80pct"] == 1 and v["at_allowance"] == 0


def test_estimate_settings_save_through_the_admin_route(client: TestClient, db: Session) -> None:
    r = client.put("/api/kiwi/admin/settings", json={"costs": {"usd_per_kwh": 0.11, "spark_load_watts": 180}})
    assert r.status_code == 200 and r.json()["costs"]["usd_per_kwh"] == 0.11
    d = client.get("/api/kiwi/admin").json()
    assert d["ops"]["estimate"]["inputs"]["usd_per_kwh"] == {"value": 0.11, "default": False}
    assert d["ops"]["estimate"]["inputs"]["spark_idle_watts"] == {"value": 40.0, "default": True}
    assert d["jobs"][0]["total_p95_ms"] is None
