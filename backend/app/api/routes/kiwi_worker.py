"""The Kiwi customer worker API (/api/kiwi/worker/*): the DGX Spark's customer worker PULLS jobs over HTTPS (docs/kiwi/WORKER_CONTRACT.md).
Price Chat never calls the Spark; no inbound port is needed anywhere.

Outside the admin login (admin_auth.PUBLIC_PREFIXES). Every route needs `Authorization: Bearer <VORTEX_CUSTOMER_TOKEN>`, compared in
constant time. The OWNER token (vortex_assist_token) is refused here (401), and when both tokens hold the same value the customer
channel is closed altogether (isolation can't be told apart). Failed tokens are rate-limited per client; a good token is rate-limited
too. Tokens, prompts and answers are never logged.

POST /heartbeat              every 30 s: kinds whose self-test passed, models, GPU, the security block. Returns accept_kinds.
POST /claim                  long poll (up to 25 s; optional "wait" 0-25): 204 nothing, 200 {"job": {...}}. Only for a worker online
                             with a passing security block, only kinds it listed.
GET  /jobs/{id}/input        doc.analyze only: the uploaded document's bytes, for the worker holding the lease (?worker_id=...);
                             404 for anyone else, after the lease, or once the job is resolved. The bytes are never logged.
POST /jobs/{id}/release      v1.2: {"worker_id", "reason"} hand a claimed, unstarted job back (owner priority): it is paused, keeping
                             its place, and claimed again when the worker is free. 200 {"ok", "requeued", "paused"},
                             404 unknown / not leased to this worker, 409 resolved. Not billed; after 3 releases the job fails.
POST /jobs/{id}/result       multipart: "meta" (JSON) + optional "file" (<= 8 MB). 404 unknown / expired / not leased (to this worker
                             when meta names it), 409 already resolved. The result is delivered into the Telegram chat at once.
"""

import asyncio
import hmac
import json
import logging
import time
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import DbSession, Runtime
from app.kiwi import flows, jobs
from app.security.admin_auth import client_key
from app.security.rate_limit import LIMITS
from app.tradingos import assist

logger = logging.getLogger(__name__)

router = APIRouter(tags=["kiwi-worker"])
P = "/kiwi/worker"
Bearer = Annotated[str | None, Header(alias="Authorization")]


def tokens_distinct() -> bool:
    owner, cust = assist.token(), assist.customer_token()
    return not (owner and cust and hmac.compare_digest(owner.encode(), cust.encode()))


def _auth(request: Request, authorization: str | None) -> None:
    got = (authorization or "").removeprefix("Bearer ").strip().encode()
    cust = assist.customer_token()
    ok = bool(cust and got and hmac.compare_digest(got, cust.encode()))
    if ok and tokens_distinct():
        if LIMITS["kiwi_worker"].hit("worker") is not None:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Slow down.", headers={"Retry-After": "2"})
        return
    wait = LIMITS["kiwi_worker_auth"].hit(client_key(request))
    if wait is not None:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts.", headers={"Retry-After": str(wait)})
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown token.")


def telegram_client(runtime: Any) -> Any:
    """The bot's Telegram client for delivering a result (tests replace this)."""
    from app.telegram.service import make_client

    return make_client(runtime.settings, runtime.telegram.transport)


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)


class Security(_Loose):
    passed: bool = False
    checked_at: str = Field("", max_length=40)
    checks: dict[str, str] = Field(default_factory=dict, max_length=60)
    summary: str = Field("", max_length=400)


class HeartbeatIn(_Loose):
    worker_id: str = Field(..., min_length=1, max_length=64)
    version: str = Field("", max_length=32)
    kinds: list[str] = Field(default_factory=list, max_length=30)
    models: dict[str, str] = Field(default_factory=dict, max_length=30)
    gpu: dict[str, Any] = Field(default_factory=dict, max_length=12)
    security: Security = Field(default_factory=Security)
    resources: dict[str, Any] = Field(default_factory=dict, max_length=60)  # v1.1: measured memory / pressure / pause state


def _scalar(v: Any) -> Any:
    """A reported reading as-is when it is a number / bool / None (None = the worker could not measure it: keep None, never the
    text "None"); anything else as short text."""
    return v if v is None or isinstance(v, (int, float, bool)) else str(v)[:64]


@router.post(f"{P}/heartbeat")
def heartbeat(body: HeartbeatIn, request: Request, db: DbSession, authorization: Bearer = None) -> dict[str, Any]:
    _auth(request, authorization)
    hb = body.model_dump()
    hb["kinds"] = [k for k in body.kinds if k in jobs.KINDS]
    hb["models"] = {k: str(v)[:64] for k, v in body.models.items() if k in jobs.KINDS}
    hb["gpu"] = {str(k)[:40]: _scalar(v) for k, v in body.gpu.items()}
    hb["resources"] = {str(k)[:40]: _scalar(v) for k, v in body.resources.items() if not isinstance(v, (dict, list))}
    hb["security"]["checks"] = {str(k)[:40]: (v if v in ("pass", "fail", "warn") else "fail") for k, v in body.security.checks.items()}
    accept = jobs.record_heartbeat(db, hb)
    # not assist.mark_seen: a heartbeat says the Kiwi queue is served, not that anyone takes trade checks; /api/vortex/claim does
    db.commit()
    return {"ok": True, "accept_kinds": accept}


class ClaimIn(_Loose):
    worker_id: str = Field(..., min_length=1, max_length=64)
    kinds: list[str] = Field(default_factory=list, max_length=30)
    wait: int = Field(jobs.MAX_WAIT, ge=0, le=jobs.MAX_WAIT)  # an extension: tests and a quick check use 0


def _claim_once(worker_id: str, kinds: list[str]) -> dict[str, Any] | None:
    from app.db import session as dbs

    db = dbs.SessionLocal()
    try:
        job = jobs.claim_one(db, worker_id, kinds)
        db.commit()
        return job
    finally:
        db.close()


@router.post(f"{P}/claim", response_model=None)
async def claim(body: ClaimIn, request: Request, authorization: Bearer = None) -> Any:
    """Long poll: wakes at once when a job is queued in this process (jobs.wake), with a database look every few seconds as a
    fallback. Each look opens and closes its own short session; nothing is held while waiting."""
    _auth(request, authorization)
    deadline = time.monotonic() + body.wait
    while True:
        job = await asyncio.to_thread(_claim_once, body.worker_id, body.kinds)
        if job is not None:
            logger.info("Kiwi job leased: %s %s to %s", job["kind"], job["id"], body.worker_id)
            return {"job": job}
        left = deadline - time.monotonic()
        if left <= 0:
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        await jobs.wait(min(jobs.FALLBACK_LOOK, left))


@router.get(f"{P}/jobs/{{job_id}}/input", response_model=None)
def job_input(job_id: str, request: Request, db: DbSession, worker_id: str = "", authorization: Bearer = None) -> Response:
    _auth(request, authorization)
    try:
        blob, mime = jobs.job_input(db, job_id, worker_id)
    except jobs.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.") from None
    return Response(content=blob, media_type=mime, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


class ReleaseIn(_Loose):
    worker_id: str = Field(..., min_length=1, max_length=64)
    reason: str = Field("", max_length=120)


@router.post(f"{P}/jobs/{{job_id}}/release")
async def release(job_id: str, body: ReleaseIn, request: Request, db: DbSession, runtime: Runtime,
                  authorization: Bearer = None) -> dict[str, Any]:
    _auth(request, authorization)
    try:
        job = jobs.release(db, job_id, body.worker_id)
    except jobs.NotFound:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.") from None
    except jobs.Conflict:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Already resolved.") from None
    db.commit()
    if job.status == "paused":
        jobs.wake()
        return {"ok": True, "requeued": True, "paused": True}
    client = telegram_client(runtime)  # past its pause deadline or handed back in a loop: failed ("unavailable"); told like any failure
    try:
        await flows.deliver(db, client, job)
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()
    return {"ok": True, "requeued": False, "paused": False}


@router.post(f"{P}/jobs/{{job_id}}/result")
async def result(job_id: str, request: Request, db: DbSession, runtime: Runtime, meta: str = Form(..., max_length=100_000),
                 file: UploadFile | None = File(None), authorization: Bearer = None) -> dict[str, Any]:
    _auth(request, authorization)
    try:
        m = json.loads(meta)
        if not isinstance(m, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "meta must be a JSON object.") from None
    blob, mime = None, ""
    if file is not None:
        blob = await file.read(jobs.MAX_FILE + 1)
        if len(blob) > jobs.MAX_FILE:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "The file is over 8 MB.")
        mime = file.content_type or ""
    try:
        job = jobs.resolve(db, job_id, m, blob or None, mime, worker_id=str(m.get("worker_id") or "")[:64] or None)
    except jobs.NotFound:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.") from None
    except jobs.Conflict:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Already resolved.") from None
    flows.remember_context(job, m)  # doc.analyze: the document's text for follow-up questions (this process's memory only)
    db.commit()
    client = telegram_client(runtime)
    try:
        delivered = await flows.deliver(db, client, job)
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()
    return {"ok": True, "delivered": delivered}
