"""Worker contract v1.2 (2026-12-18): a job handed back for the Spark's owner is PAUSED. An intentional pause uses no expiration
time, no retry limit and no allowance; the job resumes by itself (the worker claims it again when it is free, in its place); the
wait is bounded (PAUSE_MAX from the first pause), then it expires "unavailable", the person is told, nothing used."""

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.kiwi import flows, jobs, ledger
from app.models.kiwi import KiwiJob, KiwiUsage
from tests.test_kiwi_ai_20261217 import H, TGApi, api, claim, heartbeat, ok_meta, open_all, owner_member, preview, result  # noqa: F401
from tests.test_kiwi_release_20261217 import release
from tests.test_kiwi_services_20261217 import tokens  # noqa: F401
from tests.test_vpn_telegram_20261217 import OWNER_UID, live, run  # noqa: F401



def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


@pytest.fixture
def online(monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker keeps its heartbeat while the owner is busy (kiwi_worker advertises its ready kinds even when paused), so the
    kinds stay online at the simulated later times."""
    monkeypatch.setattr(jobs, "online_kinds", lambda db, now=None: set(jobs.KINDS))


def _ask(client: TestClient, db: Session, api: TGApi) -> tuple[Any, str]:
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    flows.start(OWNER_UID, "ai")
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "hi"))
    return m, db.scalar(select(KiwiJob.id).where(KiwiJob.status == "queued"))


def _get(db: Session, jid: str) -> KiwiJob:
    db.expire_all()
    return db.get(KiwiJob, jid)


def test_repeated_owner_activity_then_done_uses_one_allowance_and_one_attempt(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                              preview: None, api: TGApi) -> None:  # noqa: F811
    m, jid = _ask(client, db, api)
    for _ in range(6):  # more than v1.1's limit of 3
        assert claim(client).json()["job"]["id"] == jid
        assert release(client, jid).json() == {"ok": True, "requeued": True, "paused": True}
        assert _get(db, jid).status == "paused" and ledger.check(db, m, "ai", 1)["remaining"] == 10
    assert claim(client).json()["job"]["id"] == jid  # resumed by the worker's normal claim
    assert result(client, jid, ok_meta("hello")).status_code == 200
    j = _get(db, jid)
    assert j.status == "done" and j.attempts == 1 and j.error == ""
    assert db.scalar(select(func.count()).select_from(KiwiUsage)) == 1
    assert ledger.check(db, m, "ai", 1)["remaining"] == 9


def test_a_pause_does_not_run_the_queue_clock_but_the_wait_is_bounded(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                                      api: TGApi, online: None) -> None:
    m, jid = _ask(client, db, api)
    claim(client)
    release(client, jid)
    j = _get(db, jid)
    deadline = jobs.pause_deadline(j)
    now = dt.datetime.now(dt.timezone.utc)
    assert deadline is not None and dt.timedelta(minutes=19) < deadline - now <= jobs.PAUSE_MAX
    out = run(flows.sweep(db, api.client(), _now() + jobs.QUEUE_MAX + dt.timedelta(minutes=5)))  # 10 min: queued would have expired
    assert out["expired"] == 0 and _get(db, jid).status == "paused"
    out = run(flows.sweep(db, api.client(), deadline + dt.timedelta(seconds=1)))
    j = _get(db, jid)
    assert out["expired"] == 1 and j.status == "expired" and j.error == "unavailable" and j.input is None
    assert "busy right now" in api.sent("sendMessage")[-1][1]["text"] and "Nothing was used" in api.sent("sendMessage")[-1][1]["text"]
    assert ledger.check(db, m, "ai", 1)["remaining"] == 10


def test_the_deadline_is_from_the_first_pause_and_a_late_hand_back_fails(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                         preview: None, api: TGApi) -> None:  # noqa: F811
    _, jid = _ask(client, db, api)
    claim(client)
    release(client, jid)
    first = jobs.pause_deadline(_get(db, jid))
    claim(client)
    release(client, jid)
    j = _get(db, jid)
    assert jobs.pause_deadline(j) == first and jobs.pauses(j) == 2
    claim(client)
    db.expire_all()
    j = jobs.release(db, jid, "spark-kiwi-1", now=first + dt.timedelta(seconds=1))
    assert j.status == "failed" and j.error == "unavailable"


def test_a_worker_that_goes_away_still_expires_a_paused_job_early(client: TestClient, db: Session, tokens: None,  # noqa: F811
                                                                  preview: None, api: TGApi) -> None:  # noqa: F811
    _, jid = _ask(client, db, api)
    claim(client)
    release(client, jid)
    out = run(flows.sweep(db, api.client(), _now() + jobs.ONLINE_WINDOW + jobs.OFFLINE_GRACE + dt.timedelta(seconds=5)))
    j = _get(db, jid)
    assert out["expired"] == 1 and j.status == "expired" and j.error == "no_worker"


def test_a_paused_job_keeps_its_place_ahead_of_newer_ones(client: TestClient, db: Session, tokens: None, preview: None) -> None:  # noqa: F811
    m = owner_member(db)
    open_all(client)
    heartbeat(client)
    older = jobs.create(db, "ai", m.id, OWNER_UID, OWNER_UID, {"messages": []}, now=_now() - dt.timedelta(seconds=30))
    db.commit()
    assert claim(client).json()["job"]["id"] == older.id
    release(client, older.id)
    newer = jobs.create(db, "ai", m.id, OWNER_UID, OWNER_UID, {"messages": []})
    db.commit()
    assert claim(client).json()["job"]["id"] == older.id and newer.id != older.id


def test_a_lost_lease_after_a_pause_keeps_the_pause_deadline(client: TestClient, db: Session, tokens: None, preview: None,  # noqa: F811
                                                             api: TGApi, online: None) -> None:
    _, jid = _ask(client, db, api)
    claim(client)
    release(client, jid)
    claim(client)
    later = _now() + dt.timedelta(minutes=8)  # past the lease and past QUEUE_MAX from creation
    assert jobs.requeue_lost(db, later) == [] and _get(db, jid).status == "queued"
    db.commit()
    assert run(flows.sweep(db, api.client(), later + dt.timedelta(seconds=5)))["expired"] == 0 and _get(db, jid).status == "queued"


def test_the_person_can_cancel_a_paused_job(client: TestClient, db: Session, tokens: None, preview: None, api: TGApi) -> None:  # noqa: F811
    m, jid = _ask(client, db, api)
    claim(client)
    release(client, jid)
    j = jobs.cancel(db, jid, OWNER_UID)
    db.commit()
    assert j.status == "canceled" and j.input is None and claim(client).status_code == 204
    assert ledger.check(db, m, "ai", 1)["remaining"] == 10


def test_v1_1_released_rows_still_count_and_keep_the_queue_clock(db: Session) -> None:
    j = KiwiJob(error="released:2")
    assert jobs.pauses(j) == 2 and jobs.pause_deadline(j) is None
    assert jobs.pauses(KiwiJob(error="paused:4:1766100000")) == 4
    assert jobs.pause_deadline(KiwiJob(error="paused:4:1766100000")) == dt.datetime.fromtimestamp(1766100000, tz=dt.timezone.utc)
    assert jobs.pause_deadline(KiwiJob(error="timeout")) is None and jobs.pauses(KiwiJob(error="")) == 0
    assert len("paused:%d:%d" % (jobs.MAX_PAUSES, 9_999_999_999)) <= 32  # fits kiwi_jobs.error


def test_the_status_message_says_paused_with_cancel() -> None:
    text = flows.status_text("ai", "paused", 75)
    assert "Paused" in text and "continues by itself" in text and "Nothing is used" in text
    assert flows.status_buttons("j1", "paused")[0][0]["callback_data"] == "svc:x:j1"
    assert flows.TRACK_FOR >= (max(jobs.QUEUE_MAX, *jobs.QUEUE_MAX_KIND.values()) + jobs.PAUSE_MAX).total_seconds() + max(v["timeout_s"] for v in jobs.LIMITS.values())
