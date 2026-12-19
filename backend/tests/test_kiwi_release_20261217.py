"""Worker contract v1.1 (2026-12-17): the Spark's customer worker hands a claimed, unstarted job back when the owner needs the
machine (POST /jobs/{id}/release), and heartbeats carry measured `resources` with None kept as None (never the text "None")."""

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kiwi import flows, jobs, ledger
from app.models.kiwi import KiwiJob, KiwiUsage
from tests.test_kiwi_ai_20261217 import H, TGApi, api, claim, heartbeat, ok_meta, open_all, owner_member, preview, result  # noqa: F401
from tests.test_kiwi_services_20261217 import tokens  # noqa: F401
from tests.test_vpn_telegram_20261217 import OWNER_UID, live, run  # noqa: F401


def release(client: TestClient, job_id: str, worker_id: str = "spark-kiwi-1") -> Any:
    return client.post(f"/api/kiwi/worker/jobs/{job_id}/release", headers=H, json={"worker_id": worker_id, "reason": "owner priority"})


def test_release_requeues_without_using_an_attempt_and_the_job_still_completes(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                               preview: None, api: TGApi) -> None:  # noqa: F811
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    job = jobs.create(db, "ai", m.id, OWNER_UID, OWNER_UID, {"messages": []})
    db.commit()
    jid = claim(client).json()["job"]["id"]
    assert jid == job.id
    assert release(client, jid, "someone-else").status_code == 404  # only the lease holder
    r = release(client, jid)
    assert r.status_code == 200 and r.json() == {"ok": True, "requeued": True, "paused": True}  # v1.2: paused, keeping its place
    db.expire_all()
    j = db.get(KiwiJob, jid)
    assert j.status == "paused" and j.attempts == 0 and j.worker_id == "" and j.created_at is not None
    assert release(client, jid).status_code == 404  # not leased any more
    assert claim(client).json()["job"]["id"] == jid
    assert result(client, jid, ok_meta("hello")).status_code == 200
    db.expire_all()
    assert db.get(KiwiJob, jid).status == "done" and db.get(KiwiJob, jid).error == ""
    assert release(client, jid).status_code == 409
    assert db.scalar(select(KiwiUsage.outcome)) is not None


def test_a_job_handed_back_in_a_loop_fails_kindly_and_uses_nothing(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                    preview: None, api: TGApi) -> None:  # noqa: F811
    """v1.2: owner activity is not counted against a retry limit (test_kiwi_owner_paused_20261218.py); only a worker handing the
    same job back in a loop (past MAX_PAUSES) fails it, told kindly, nothing used."""
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    flows.start(OWNER_UID, "ai")
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "hi"))
    for _ in range(jobs.MAX_PAUSES):
        jid = claim(client).json()["job"]["id"]
        assert release(client, jid).json()["requeued"] is True
    jid = claim(client).json()["job"]["id"]
    r = release(client, jid)
    assert r.status_code == 200 and r.json() == {"ok": True, "requeued": False, "paused": False}
    db.expire_all()
    assert db.get(KiwiJob, jid).status == "failed" and db.get(KiwiJob, jid).error == "unavailable"
    assert "busy right now" in api.calls[-1][1]["text"]
    assert ledger.check(db, m, "ai", 1)["remaining"] == 10
    assert claim(client).status_code == 204


def test_a_cancelled_job_cannot_be_released(client: TestClient, db: Session, tokens: None, preview: None) -> None:  # noqa: F811
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    job = jobs.create(db, "ai", m.id, OWNER_UID, OWNER_UID, {"messages": []})
    db.commit()
    jobs.cancel(db, job.id, OWNER_UID)
    db.commit()
    assert release(client, job.id).status_code == 409  # resolved, like done / failed
    db.expire_all()
    assert db.get(KiwiJob, job.id).status == "canceled"


def test_heartbeat_keeps_unmeasured_readings_as_none_and_stores_resources(client: TestClient, db: Session, tokens: None) -> None:  # noqa: F811
    r = client.post("/api/kiwi/worker/heartbeat", headers=H, json={
        "worker_id": "spark-kiwi-1", "kinds": ["ai.chat"],
        "gpu": {"name": "GB10", "util_pct": None, "mem_used_mb": None},
        "resources": {"state": "paused", "paused_reason": "owner priority: owner-busy flag", "mem_available_mb": 40123,
                      "psi_some_avg10": None, "limits": {"nested": "dropped"}},
        "security": {"passed": True, "checks": {"no_inbound_ports": "pass"}}})
    assert r.status_code == 200, r.text
    w = jobs.workers(db)[0]
    assert w["gpu"]["util_pct"] is None and w["gpu"]["mem_used_mb"] is None
    assert w["resources"] == {"state": "paused", "paused_reason": "owner priority: owner-busy flag", "mem_available_mb": 40123,
                              "psi_some_avg10": None}
    assert jobs.mem_peaks(db) == {}  # an unmeasured reading never becomes a peak
