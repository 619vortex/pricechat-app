"""The Vortex worker API (/api/vortex/*): the owner's home AI long-polls for trade-check jobs and posts its answers.

The same channel carries the Kiwi AI Investment Committee's LLM calls ("l_…" ids, kind "llm", app/committee/remote.py):
claim hands them out after the trade checks; answer / fail take {"text", "model", "tokens_in", "tokens_out"} for them, and
their text goes back to the committee as is (it grounds it), never to Telegram.

Outside the admin login (admin_auth.PUBLIC_PREFIXES): every route needs `Authorization: Bearer <token>`, compared in constant time;
failed tokens are rate-limited. Tokens are never logged. See app/tradingos/assist.py.

Two tokens (Kiwi Services, 2026-12-17). Every job has an audience: the owner's own Admin ask is "owner"; trade checks (/help) and AI
Committee calls are "public".
- vortex_assist_token (the owner's personal Vortex): owner jobs; and public jobs too while VORTEX_PUBLIC_ON_OWNER_TOKEN is on (the
  default, so nothing changes until the Spark's customer worker runs).
- vortex_customer_token (the customer worker): public jobs only. An owner job is never handed to it, and answering, failing or
  looking one up with it is "No such job." (404), exactly like an unknown id.
"""

import asyncio
import hmac
import time
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import Field

from app.api.deps import DbSession, Runtime
from app.api.schemas import StrictInput
from app.security.admin_auth import client_key
from app.security.rate_limit import LIMITS
from app.committee import remote
from app.tradingos import assist

router = APIRouter(tags=["vortex"])
P = "/vortex"
MAX_WAIT = 25
POLL_EVERY = 1.0  # seconds between looks at the queue while long-polling (no database session is held in between)

Bearer = Annotated[str | None, Header(alias="Authorization")]


def _auth(request: Request, authorization: str | None) -> str:
    """"owner" (the owner's token) or "customer" (the customer token); anything else 401 (rate-limited)."""
    got = (authorization or "").removeprefix("Bearer ").strip().encode()
    owner, customer = assist.token(), assist.customer_token()
    hit_owner = bool(owner and got and hmac.compare_digest(got, owner.encode()))
    hit_customer = bool(customer and got and hmac.compare_digest(got, customer.encode()))
    if hit_owner and not hit_customer:
        return "owner"
    if hit_customer and not hit_owner:
        return "customer"
    # both equal (a misconfiguration): treated as the customer, so an owner job can never leak through a shared value
    if hit_owner and hit_customer:
        return "customer"
    wait = LIMITS["vortex_auth"].hit(client_key(request))
    if wait is not None:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts.", headers={"Retry-After": str(wait)})
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown token.")


def _tg(runtime: Any) -> Any:
    from app.telegram.service import make_client

    return make_client(runtime.settings, runtime.telegram.transport)


class ClaimIn(StrictInput):
    max: int = Field(3, ge=1, le=10)
    wait: int = Field(MAX_WAIT, ge=0, le=60)


def audiences(who: str) -> tuple[str, ...]:
    """Which jobs this token may see: the customer token public ones only; the owner's own, plus public ones while
    VORTEX_PUBLIC_ON_OWNER_TOKEN is on."""
    if who == "customer":
        return ("public",)
    return ("owner", "public") if assist.public_on_owner() else ("owner",)


def _claim_once(max_jobs: int, seen: bool, who: str = "owner") -> list[dict[str, Any]]:
    from app.db import session as dbs

    allowed = audiences(who)
    db = dbs.SessionLocal()
    try:
        if seen:
            assist.mark_seen(db, who=who)
            db.commit()
        jobs = assist.claim(db, max_jobs) if "public" in allowed else []  # trade checks are public jobs
        return jobs + remote.claim(db, max_jobs - len(jobs), audiences=allowed)
    finally:
        db.close()


@router.post(f"{P}/claim")
async def claim(body: ClaimIn, request: Request, authorization: Bearer = None) -> dict[str, Any]:
    """Long-poll up to `wait` seconds (at most 25) for jobs. Each look opens and closes its own short session."""
    who = _auth(request, authorization)
    deadline = time.monotonic() + min(body.wait, MAX_WAIT)
    jobs = await asyncio.to_thread(_claim_once, body.max, True, who)
    while not jobs and time.monotonic() + POLL_EVERY <= deadline:
        await asyncio.sleep(POLL_EVERY)
        jobs = await asyncio.to_thread(_claim_once, body.max, False, who)
    return {"jobs": jobs}


class AnswerIn(StrictInput):
    text: str = Field("", max_length=remote.MAX_ANSWER)
    model: str | None = Field(None, max_length=64)  # committee llm jobs (ignored for trade checks)
    tokens_in: int | None = Field(None, ge=0, le=10_000_000)
    tokens_out: int | None = Field(None, ge=0, le=10_000_000)


class FailIn(StrictInput):
    reason: str = Field("", max_length=500)


def _job(db: Any, job_id: str, who: str) -> Any:
    job = assist.find(db, job_id)
    if job is None or "public" not in audiences(who):  # trade checks are public jobs
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.")
    return job


@router.post(f"{P}/jobs/{{job_id}}/answer")
async def answer(job_id: str, body: AnswerIn, request: Request, db: DbSession, runtime: Runtime, authorization: Bearer = None) -> dict[str, Any]:
    who = _auth(request, authorization)
    if job_id.startswith("l_"):
        return _llm_answer(db, job_id, body, who)
    text = body.text.strip()
    if not text or len(text) > assist.MAX_ANSWER:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"text must be 1-{assist.MAX_ANSWER} characters.")
    job = _job(db, job_id, who)
    tg = _tg(runtime)
    try:
        await assist.answer(db, tg, job, text)
    except assist.Conflict as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nothing left after removing links and markup.") from None
    finally:
        await tg.aclose()
    return {"ok": True}


def _llm_job(db: Any, job_id: str, who: str) -> Any:
    job = remote.find(db, job_id)
    if job is None or (job.audience or "public") not in audiences(who):  # an owner job is invisible to the customer token
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such job.")
    return job


def _llm_answer(db: Any, job_id: str, body: AnswerIn, who: str) -> dict[str, Any]:
    job = _llm_job(db, job_id, who)
    try:
        remote.answer(db, job, body.text, body.model, body.tokens_in, body.tokens_out)
    except remote.Conflict as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    return {"ok": True}


@router.post(f"{P}/jobs/{{job_id}}/fail")
async def fail(job_id: str, body: FailIn, request: Request, db: DbSession, runtime: Runtime, authorization: Bearer = None) -> dict[str, Any]:
    who = _auth(request, authorization)
    if job_id.startswith("l_"):
        try:
            remote.fail(db, _llm_job(db, job_id, who))
        except remote.Conflict as e:
            raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
        return {"ok": True}
    job = _job(db, job_id, who)
    tg = _tg(runtime)
    try:
        await assist.fail(db, tg, job)
    except assist.Conflict as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    finally:
        await tg.aclose()
    return {"ok": True}


@router.get(f"{P}/health")
def health(request: Request, db: DbSession, authorization: Bearer = None) -> dict[str, Any]:
    who = _auth(request, authorization)
    return {"ok": True, "pending": assist.pending_count(db) if "public" in audiences(who) else 0}
