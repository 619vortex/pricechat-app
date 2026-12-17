"""The Kiwi customer job queue (kiwi_jobs) and the customer worker's heartbeat (docs/kiwi/WORKER_CONTRACT.md).

PULL only: the Spark's customer worker calls Price Chat over HTTPS (/api/kiwi/worker/*, app/api/routes/kiwi_worker.py); Price Chat
never calls the Spark. This module is the database side (no Telegram): create, claim with a lease, requeue once then fail, resolve,
wipe, the heartbeat store, which kinds are ONLINE, and an in-process wake-up so a waiting long-poll claim hears about a new job at
once instead of polling the database (a slow fallback look every FALLBACK_LOOK seconds covers jobs made by another process).

A kind is ONLINE only when a heartbeat younger than ONLINE_WINDOW lists it AND that heartbeat's security block passed. No job is
handed to a worker whose last security report failed. Customer jobs only: the owner's personal Vortex (cm_llm_jobs, ts_assist_jobs,
/api/vortex/*) is a different table and a different token; neither side can read the other's jobs.

Privacy: input / output / file are wiped on delivery (and at the latest WIPE_AFTER after a job finishes, by the kiwi.jobs sweep); the
row then keeps numbers only. Nothing here logs request or answer text.
"""

import asyncio
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.kiwi import registry
from app.models.kiwi import KiwiJob

HEARTBEAT_KEY = "kiwi_worker"
ONLINE_WINDOW = timedelta(seconds=90)
QUEUE_MAX = timedelta(minutes=5)  # a job nobody claims in this time expires (the person is told; nothing is used)
WIPE_AFTER = timedelta(minutes=10)
RETAIN = timedelta(days=90)  # numbers-only rows kept this long for Admin
MAX_ATTEMPTS = 2  # one requeue after a lost lease, then failed
MAX_FILE = 8 * 1024 * 1024
PEAK_DAYS = 30  # daily GPU-memory peaks (from heartbeats) kept for Admin
MAX_WAIT = 25  # long-poll seconds
FALLBACK_LOOK = 5.0  # seconds between database looks while a claim waits (in case a job was made in another process)
KINDS = tuple(registry.KINDS.values())
LIMITS: dict[str, dict[str, int]] = {
    "ai.chat": {"timeout_s": 120, "max_tokens": 700},
    "sec.research": {"timeout_s": 180, "max_tokens": 1200},
    "image.generate": {"timeout_s": 150},
    "audio.tts": {"timeout_s": 120},
}
OPEN = ("queued", "leased")
FINISHED = ("done", "failed", "expired")


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def _aware(d: datetime | None) -> datetime | None:
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _ms(a: datetime | None, b: datetime | None) -> int | None:
    a, b = _aware(a), _aware(b)
    return None if a is None or b is None else max(0, int((b - a).total_seconds() * 1000))


def lease_s(kind: str) -> int:
    return LIMITS[kind]["timeout_s"] + 60


# --- wake-up (in process) -------------------------------------------------------------------------------------------------

_lock = threading.Lock()
_waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Future]] = set()


def wake() -> None:
    """A job was queued (after its commit): every waiting claim looks now. Safe from any thread."""
    with _lock:
        waiting = list(_waiters)
    for loop, fut in waiting:
        try:
            loop.call_soon_threadsafe(lambda f=fut: f.done() or f.set_result(True))
        except RuntimeError:  # that loop is closed
            pass


async def wait(timeout: float) -> bool:
    """Wait until wake() or the timeout. True when woken."""
    if timeout <= 0:
        return False
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    item = (loop, fut)
    with _lock:
        _waiters.add(item)
    try:
        await asyncio.wait_for(fut, timeout)
        return True
    except asyncio.TimeoutError:
        return False
    finally:
        with _lock:
            _waiters.discard(item)


# --- heartbeat --------------------------------------------------------------------------------------------------------------


def _hb_row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, HEARTBEAT_KEY)
    if row is None:
        row = ExSetting(key=HEARTBEAT_KEY, value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def record_heartbeat(db: Session, hb: dict[str, Any], now: datetime | None = None) -> list[str]:
    """Store the worker's last heartbeat (kinds, models, GPU, security). Returns the kinds Price Chat wants now: those of services
    switched to preview or available in Admin. The caller commits."""
    now = now or utcnow()
    row = _hb_row(db)
    workers = dict((row.value or {}).get("workers") or {})
    wid = str(hb.get("worker_id") or "")[:64]
    workers[wid] = {**hb, "worker_id": wid, "at": now.isoformat()}
    if len(workers) > 5:  # the five most recent workers only
        workers = dict(sorted(workers.items(), key=lambda kv: kv[1].get("at", ""), reverse=True)[:5])
    row.value, row.updated_at = {**(row.value or {}), "workers": workers, "mem_peak": _mem_peak(row.value or {}, hb, now)}, now
    return wanted_kinds(db)


def _mem_peak(value: dict[str, Any], hb: dict[str, Any], now: datetime) -> dict[str, int]:
    """{UTC day: the highest gpu.mem_used_mb any heartbeat reported that day}, the last PEAK_DAYS days. Only what the worker
    reported: a heartbeat without the field adds nothing."""
    peaks = {k: int(v) for k, v in (value.get("mem_peak") or {}).items() if isinstance(v, (int, float))}
    gpu = hb.get("gpu") if isinstance(hb.get("gpu"), dict) else {}
    used = _int(gpu.get("mem_used_mb"))
    if used is not None:
        day = now.astimezone(timezone.utc).date().isoformat()
        peaks[day] = max(peaks.get(day, 0), used)
    return dict(sorted(peaks.items())[-PEAK_DAYS:])


def mem_peaks(db: Session) -> dict[str, int]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, HEARTBEAT_KEY)
    return dict((row.value or {}).get("mem_peak") or {}) if row is not None else {}


def wanted_kinds(db: Session) -> list[str]:
    st = registry.statuses(db)
    return [kind for svc, kind in registry.KINDS.items() if st.get(svc) in ("preview", "available")]


def workers(db: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """Each known worker's last heartbeat with "online" (heard within ONLINE_WINDOW) and "secure" (its security block passed)."""
    from app.models.exchange import ExSetting

    now = now or utcnow()
    row = db.get(ExSetting, HEARTBEAT_KEY)
    out = []
    for hb in ((row.value or {}).get("workers") or {}).values() if row is not None else []:
        try:
            age = (now - _aware(datetime.fromisoformat(hb.get("at", "")))).total_seconds()  # type: ignore[operator]
        except (TypeError, ValueError):
            continue
        sec = hb.get("security") if isinstance(hb.get("security"), dict) else {}
        out.append({**hb, "age_s": round(age, 1), "online": age <= ONLINE_WINDOW.total_seconds(), "secure": sec.get("passed") is True})
    return sorted(out, key=lambda w: w["age_s"])


def online_kinds(db: Session, now: datetime | None = None) -> set[str]:
    got: set[str] = set()
    for w in workers(db, now):
        if w["online"] and w["secure"]:
            got |= {k for k in (w.get("kinds") or []) if k in KINDS}
    return got


def kind_online(db: Session, kind: str, now: datetime | None = None) -> bool:
    return kind in online_kinds(db, now)


def secure_worker(db: Session, worker_id: str, now: datetime | None = None) -> dict[str, Any] | None:
    """This worker's heartbeat when it is online with a passing security block; else None (no jobs for it)."""
    for w in workers(db, now):
        if w.get("worker_id") == worker_id and w["online"] and w["secure"]:
            return w
    return None


# --- jobs -------------------------------------------------------------------------------------------------------------------


def create(db: Session, service: str, member_id: int | None, tg_user_id: int, chat_id: int, data: dict[str, Any],
           now: datetime | None = None) -> KiwiJob:
    """Queue one job (the caller commits, then calls wake())."""
    job = KiwiJob(id=str(uuid.uuid4()), kind=registry.KINDS[service], service=service, member_id=member_id, tg_user_id=int(tg_user_id),
                  chat_id=int(chat_id), status="queued", input=data, created_at=now or utcnow())
    db.add(job)
    db.flush()
    return job


def in_flight(db: Session, tg_user_id: int, kind: str) -> bool:
    return db.scalar(select(KiwiJob.id).where(KiwiJob.tg_user_id == int(tg_user_id), KiwiJob.kind == kind,
                                              KiwiJob.status.in_(OPEN)).limit(1)) is not None


def requeue_lost(db: Session, now: datetime | None = None) -> list[KiwiJob]:
    """Leases past their time: back to the queue once; on the second loss the job fails ("timeout"). Returns the jobs that just
    failed (the caller tells their owners). The caller commits."""
    now = now or utcnow()
    failed = []
    for job in db.scalars(select(KiwiJob).where(KiwiJob.status == "leased", KiwiJob.lease_until < now).execution_options(populate_existing=True)):
        if job.attempts < MAX_ATTEMPTS:
            job.status, job.worker_id, job.lease_until = "queued", "", None
        else:
            job.status, job.error, job.finished_at = "failed", "timeout", now
            failed.append(job)
    db.flush()
    return failed


def expire_stale(db: Session, now: datetime | None = None) -> list[KiwiJob]:
    """Queued jobs nobody claimed within QUEUE_MAX: expired (the caller tells their owners: nothing is used)."""
    now = now or utcnow()
    out = list(db.scalars(select(KiwiJob).where(KiwiJob.status == "queued", KiwiJob.created_at < now - QUEUE_MAX).execution_options(populate_existing=True)))
    for job in out:
        job.status, job.error, job.finished_at = "expired", "no_worker", now
    db.flush()
    return out


def claim_one(db: Session, worker_id: str, kinds: list[str], now: datetime | None = None) -> dict[str, Any] | None:
    """Lease the oldest queued job of the kinds this worker asked for AND has online. None when there is nothing (or the worker
    isn't online with a passing security report). The caller commits."""
    now = now or utcnow()
    hb = secure_worker(db, worker_id, now)
    if hb is None:
        return None
    allowed = [k for k in kinds if k in KINDS and k in (hb.get("kinds") or [])]
    if not allowed:
        return None
    requeue_lost(db, now)
    for job in db.scalars(select(KiwiJob).where(KiwiJob.status == "queued", KiwiJob.kind.in_(allowed))
                          .order_by(KiwiJob.created_at).limit(5)):
        until = now + timedelta(seconds=lease_s(job.kind))
        got = db.execute(update(KiwiJob).where(KiwiJob.id == job.id, KiwiJob.status == "queued").values(
            status="leased", worker_id=worker_id[:64], lease_until=until, leased_at=now, attempts=KiwiJob.attempts + 1,
            queue_ms=KiwiJob.queue_ms if job.queue_ms is not None else _ms(job.created_at, now)).execution_options(synchronize_session=False))
        if got.rowcount == 1:
            db.flush()
            db.refresh(job)
            return {"id": job.id, "kind": job.kind, "lease_s": lease_s(job.kind), "input": job.input or {}, "limits": dict(LIMITS[job.kind])}
    return None


def resolve(db: Session, job_id: str, meta: dict[str, Any], file: bytes | None, mime: str, worker_id: str | None = None,
            now: datetime | None = None) -> KiwiJob:
    """The worker's result. NotFound: unknown / expired id, or a job not leased (to this worker, when it says who it is).
    Conflict: already resolved. The caller commits and delivers."""
    now = now or utcnow()
    job = db.get(KiwiJob, job_id) if isinstance(job_id, str) and len(job_id) <= 36 else None
    if job is None or job.status == "expired":
        raise NotFound(job_id)
    if job.status in ("done", "failed"):
        raise Conflict(job_id)
    if job.status != "leased" or (worker_id and job.worker_id and worker_id != job.worker_id):
        raise NotFound(job_id)
    ok = bool(meta.get("ok"))
    timings = meta.get("timings") if isinstance(meta.get("timings"), dict) else {}
    usage = meta.get("usage") if isinstance(meta.get("usage"), dict) else {}
    job.status = "done" if ok else "failed"
    job.error = "" if ok else (str(meta.get("error") or "model_error")[:32])
    job.output = str(meta.get("text") or "")[:20_000] if ok else None
    job.file, job.file_mime = (file, mime[:32]) if ok and file else (None, "")
    job.run_ms = _int(timings.get("run_ms"))
    job.gpu_seconds = _num(meta.get("gpu_seconds"))
    if not job.gpu_seconds and _int(timings.get("gpu_ms")):
        job.gpu_seconds = round((_int(timings.get("gpu_ms")) or 0) / 1000, 3)
    job.tokens_in, job.tokens_out = _int(usage.get("tokens_in")) or 0, _int(usage.get("tokens_out")) or 0
    job.model = str(meta.get("model") or "")[:64]
    job.finished_at, job.lease_until = now, None
    job.total_ms = _ms(job.created_at, now)
    db.flush()
    return job


MAX_RELEASES = 3  # a worker may hand one job back this many times (owner priority), then it fails "unavailable"


def release(db: Session, job_id: str, worker_id: str, now: datetime | None = None) -> KiwiJob:
    """Contract v1.1: the lease holder hands a claimed, NOT started job back (e.g. the Spark's owner needs the machine). The job goes
    back to the queue keeping its place (created_at); the claim does not count as an attempt and nothing is billed. Past MAX_RELEASES
    the job fails ("unavailable") and is returned so the caller can tell its owner. NotFound: unknown, or not leased to this worker.
    Conflict: already resolved. The release count lives in `error` ("released:N") while the job is open; resolve() overwrites it."""
    now = now or utcnow()
    job = db.get(KiwiJob, job_id) if isinstance(job_id, str) and len(job_id) <= 36 else None
    if job is None or job.status == "expired":
        raise NotFound(job_id)
    if job.status in ("done", "failed"):
        raise Conflict(job_id)
    if job.status != "leased" or not worker_id or job.worker_id != worker_id:
        raise NotFound(job_id)
    n = releases(job) + 1
    if n > MAX_RELEASES:
        job.status, job.error, job.finished_at, job.lease_until = "failed", "unavailable", now, None
    else:
        job.status, job.worker_id, job.lease_until = "queued", "", None
        job.attempts = max(0, (job.attempts or 0) - 1)
        job.error = f"released:{n}"
    db.flush()
    return job


def releases(job: KiwiJob) -> int:
    e = job.error or ""
    tail = e.split(":", 1)[1] if e.startswith("released:") else ""
    return int(tail) if tail.isdigit() else 0


def _int(v: Any) -> int | None:
    try:
        return max(0, min(int(v), 2_000_000_000)) if v is not None and not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None


def _num(v: Any) -> float:
    try:
        return max(0.0, min(float(v), 1e7)) if v is not None and not isinstance(v, bool) else 0.0
    except (TypeError, ValueError):
        return 0.0


def wipe(job: KiwiJob, now: datetime | None = None) -> None:
    """Drop everything the person sent or got back; the numbers stay."""
    job.input, job.output, job.file, job.file_mime = None, None, None, ""
    job.wiped_at = now or utcnow()


def wipe_old(db: Session, now: datetime | None = None) -> int:
    """Any finished job still holding text or a file WIPE_AFTER after it finished (a delivery that never completed): wiped. Rows
    older than RETAIN: deleted."""
    now = now or utcnow()
    n = 0
    for job in db.scalars(select(KiwiJob).where(KiwiJob.status.in_(FINISHED), KiwiJob.wiped_at.is_(None),
                                                KiwiJob.finished_at < now - WIPE_AFTER).execution_options(populate_existing=True)):
        wipe(job, now)
        n += 1
    for job in db.scalars(select(KiwiJob).where(KiwiJob.created_at < now - RETAIN)):
        db.delete(job)
    db.flush()
    return n


def undelivered(db: Session, now: datetime | None = None) -> list[KiwiJob]:
    """Finished jobs whose message didn't reach the person yet (a Telegram hiccup), within the wipe window: retried by the sweep."""
    now = now or utcnow()
    return list(db.scalars(select(KiwiJob).where(KiwiJob.status.in_(FINISHED), KiwiJob.delivered_at.is_(None), KiwiJob.wiped_at.is_(None),
                                                 KiwiJob.finished_at >= now - WIPE_AFTER).execution_options(populate_existing=True)))
