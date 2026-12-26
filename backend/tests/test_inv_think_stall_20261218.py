"""An investigation never waits for good on a model that isn't answering (2026-12-18: production runs without intel.tick, so nothing
else expires a queued intel.think step). TEST FIXTURES only: a throwaway database, no worker, no model."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.intel import investigate as INV
from app.models.intel import IntelJob, IntelWorker

PC, SPARK = "a" * 64, "b" * 64
PAY = {"text": "t", "system": "s", "user": "u", "messages": [], "tools": [], "schema": {}}


@pytest.fixture(autouse=True)
def _clean(db: Session) -> Any:
    db.execute(delete(IntelJob))
    db.execute(delete(IntelWorker))
    db.commit()


def thinker(db: Session) -> tuple[Any, Any]:
    case = SimpleNamespace(id=1, pending={})
    s = SimpleNamespace(intel_enabled=True, intel_worker_token_sha256=PC, intel_think_token_sha256=SPARK, intel_breaking_cloud_first=True)
    return case, INV.channel_thinker(db, {"case": case}, s)


def worker(db: Session, token: str, models: list[str], ago: int = 0) -> IntelWorker:
    w = IntelWorker(name="t", token_hash=token, last_seen_at=datetime.now(timezone.utc) - timedelta(seconds=ago), info={"models": models})
    db.add(w)
    db.commit()
    return w


def jobs(db: Session) -> list[IntelJob]:
    db.expire_all()
    return list(db.scalars(select(IntelJob)))


def test_with_no_worker_the_rules_take_the_step_and_nothing_is_queued(db: Session) -> None:
    case, think = thinker(db)
    assert think(PAY) is None and jobs(db) == [] and not case.pending
    worker(db, PC, [])  # heartbeating, but its Ollama is down
    assert think(PAY) is None and jobs(db) == []
    worker(db, SPARK, ["qwen"], ago=600)  # gone for ten minutes
    assert think(PAY) is None and jobs(db) == []


@pytest.mark.parametrize("token", [PC, SPARK])
def test_either_worker_is_waited_for_but_not_past_the_limit(db: Session, token: str) -> None:
    worker(db, token, ["qwen"])
    case, think = thinker(db)
    assert think(PAY) == "pending" and think(PAY) == "pending" and len(jobs(db)) == 1
    j = jobs(db)[0]
    j.created_at = datetime.now(timezone.utc) - INV.THINK_WAIT - timedelta(minutes=1)
    db.commit()
    assert think(PAY) is None and jobs(db)[0].status == "expired" and not case.pending


def test_a_worker_that_vanishes_frees_the_case_unless_it_still_holds_the_lease(db: Session) -> None:
    w = worker(db, SPARK, ["qwen"])
    case, think = thinker(db)
    assert think(PAY) == "pending"
    w.last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    db.commit()  # before jobs(): it expires the session, which drops unsaved changes
    j = jobs(db)[0]
    j.status, j.lease_until = "leased", datetime.now(timezone.utc) + timedelta(seconds=60)
    db.commit()
    assert think(PAY) == "pending"
    j = jobs(db)[0]
    j.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert think(PAY) is None and jobs(db)[0].status == "expired" and not case.pending


def test_a_finished_answer_is_returned(db: Session) -> None:
    worker(db, SPARK, ["qwen"])
    case, think = thinker(db)
    assert think(PAY) == "pending"
    j = jobs(db)[0]
    j.status, j.result_by, j.result = "done", "pc", {"output": {"action": "conclude"}}
    db.commit()
    assert think(PAY) == {"action": "conclude"} and not case.pending
