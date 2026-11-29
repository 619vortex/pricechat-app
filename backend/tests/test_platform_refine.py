"""Platform fixes: the shared cache's bookkeeping, heavy jobs kept off the event loop, scheduler chaining. Test database only."""

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models.routing import ScheduledJob
from app.services import cache as history
from app.scheduler.scheduler import JobContext, JobSpec, Scheduler


@contextmanager
def statements(db: Session) -> Iterator[list[str]]:
    seen: list[str] = []

    def grab(conn, cursor, statement, params, context, executemany):  # type: ignore[no-untyped-def]
        seen.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", grab)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", grab)


# --- the shared cache ---------------------------------------------------------------------------


def test_cache_build_locks_do_not_pile_up() -> None:
    history.invalidate()
    for i in range(50):  # keys carry the minute / the query: each one used to leave a lock behind forever
        assert history.cached(("refine-test", i), lambda i=i: i) == i
    assert not [k for k in history._building if isinstance(k, tuple) and k[:1] == ("refine-test",)]

    builds = {"n": 0}
    gate = threading.Event()

    def slow() -> str:
        builds["n"] += 1
        gate.wait(2)
        return "v"

    out: list[str] = []
    threads = [threading.Thread(target=lambda: out.append(history.cached(("refine-test", "same"), slow))) for _ in range(4)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join(5)
    assert out == ["v"] * 4 and builds["n"] == 1  # still one build per key at a time
    assert ("refine-test", "same") not in history._building


def _spec(client: TestClient, name: str) -> JobSpec:
    from app.jobs import build_jobs

    return next(s for s in build_jobs(client.app.state.runtime) if s.name == name)  # type: ignore[attr-defined]


def test_retention_runs_in_a_worker_thread(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app import retention

    threads: list[str] = []
    monkeypatch.setattr(retention, "run", lambda *a, **k: threads.append(threading.current_thread().name) or {"activity_logs": 0})

    async def run(name: str) -> dict:
        loop_thread = threading.current_thread().name
        with SessionLocal() as db:
            out = await _spec(client, name).func(JobContext(db=db, trigger="manual", now=utcnow()))
        assert threads[-1] != loop_thread  # the website keeps answering while it builds
        return out

    assert asyncio.run(run("system.retention")) == {"activity_logs": 0}


# --- scheduler ---------------------------------------------------------------------------------------------------------


async def test_a_job_that_chains_itself_runs_again_soon_not_after_its_interval() -> None:
    s: Scheduler

    async def job(ctx: JobContext) -> dict:
        s.request_run("test.job", 5)  # "more may be waiting"
        return {}

    s = Scheduler(SessionLocal, [JobSpec("test.job", "Test job", "testing", 3600, job, initial_delay_seconds=0)])
    s.sync_jobs()
    assert (await s.run_job("test.job")).status == "success"
    with SessionLocal() as db:
        row = db.get(ScheduledJob, "test.job")
        assert row is not None and row.next_run_at is not None
        assert row.next_run_at - utcnow() < timedelta(seconds=30)

    async def plain(ctx: JobContext) -> dict:
        return {}

    s.specs["test.job"].func = plain
    await s.run_job("test.job", trigger="manual")
    with SessionLocal() as db:
        row = db.get(ScheduledJob, "test.job")
        assert row is not None and row.next_run_at - utcnow() > timedelta(minutes=59)  # no request: the regular interval


async def test_a_timeout_error_raised_by_the_job_is_not_reported_as_the_scheduler_timeout() -> None:
    async def job(ctx: JobContext) -> dict:
        raise TimeoutError("upstream read timed out")

    s = Scheduler(SessionLocal, [JobSpec("test.job", "Test job", "testing", 60, job, initial_delay_seconds=0, timeout_seconds=900)])
    s.sync_jobs()
    out = await s.run_job("test.job")
    assert out.status == "failed" and "upstream read timed out" in (out.error or "") and "900s" not in (out.error or "")
