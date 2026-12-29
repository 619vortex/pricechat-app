"""The one X sender (Terminal simplification, step 3): HOW a post goes out on X, the same for the News Desk (engine.publish) and Trending
Topics (app/trending/engine.publish). Each lane still decides WHAT it says (its words and its own content checks, before the send and in
Lane.after_claim); this module sends it, in one order:

  1. the publish gate (gate.may_publish): the emergency stop, the Terminal's pause for the automatic lanes (gate.AUTOMATIC: the News Desk's
     event posts; Trending is not one) and, when the lane passes the text's sources (Lane.source_text), the claim gate on the exact text;
  2. the claim of the post row: one conditional UPDATE (queued -> publishing, attempts + 1), so two runs can't both send it;
  3. the lane's own last checks on the claimed post (Lane.after_claim);
  4. dry run: recorded, never sent, while the lane isn't live (Lane.live: each lane keeps its own switch);
  5. the social action guard's plain-post rule (SocialActionGuard.news_problem: the policy's kill switch, outbound, X's connection), and a
     single-use permit for the upload and another for the post;
  6. the picture (owner, 2026-12-04: NO IMAGE = NO PUBLICATION, gate.picture_problem), its upload, and the post, through the X client
     (app/social/x_service.make_x_client). The client's budget check and usage record are the one X budget every lane shares: a post with
     a link counts settings.x_write_url_cost_usd ($0.20), a plain post settings.x_write_cost_estimate_usd ($0.015), against
     x_daily_budget_usd (at most $5) and x_monthly_budget_usd (at most $30);
  7. the outcome on the post row: published with X's id (and the guard's record), or the lane's handling of what went wrong (Lane.failed:
     retry, uncertain, pause, alert). One post's failure never raises.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.newsdesk import gate

logger = logging.getLogger(__name__)

STOPPED = "stopped"
ALREADY_CLAIMED = "already claimed"

# what went wrong, for Lane.failed (each lane keeps its own retry / uncertain / pause rules)
UNAVAILABLE = "unavailable"  # X or the network didn't answer (a timeout at the post may have reached X)
REFUSED = "refused"  # X refused the account: credentials, credit, forbidden
RATE_LIMITED = "rate_limited"  # X's rate limit or usage cap
X_ERROR = "x_error"  # any other answer from X (including the local X budget)
UNEXPECTED = "unexpected"  # a bug or an odd answer (a refused permit is a PermissionError: nothing was sent)
NO_ID = "no_id"  # X answered without a post id: it may have posted


@dataclass(frozen=True)
class Failure:
    kind: str
    stage: str  # "image", "permit", "upload" or "post"
    error: BaseException | None = None

    @property
    def timed_out(self) -> bool:
        """X didn't answer in time: the request may have reached X."""
        return self.error is not None and "in time" in str(self.error)


def failure_of(stage: str, e: BaseException) -> Failure:
    from app.connectors.x.errors import XAuthError, XCreditsError, XError, XForbiddenError, XRateLimitError, XUnavailableError

    if isinstance(e, XUnavailableError):
        return Failure(UNAVAILABLE, stage, e)
    if isinstance(e, (XCreditsError, XAuthError, XForbiddenError)):
        return Failure(REFUSED, stage, e)
    if isinstance(e, XRateLimitError):
        return Failure(RATE_LIMITED, stage, e)
    if isinstance(e, XError):
        return Failure(X_ERROR, stage, e)
    return Failure(UNEXPECTED, stage, e)


class Lane:
    """What differs per lane. A lane sets its attributes and overrides the hooks; every hook records its outcome on the post and commits."""

    gate_lane = "owner"  # the publish gate's lane: gate.AUTOMATIC lanes are held by the Terminal's pause
    live = False  # False: a dry run records the post instead of sending it
    source_text: str | None = None  # the text's sources, for the gate's claim check at the send (None: the lane checked its words itself)
    wire = False  # the claim check's wire rules (hype, superlatives, dropped qualifiers)
    guard_outcome = "executed"  # the social action guard's record of a sent post
    guard_reason = ""

    def not_sent(self, db: Session, post: Any, verdict: gate.Verdict) -> str:
        """The publish gate refused before the post was claimed (it stays queued unless the lane says otherwise)."""
        return STOPPED

    def after_claim(self, db: Session, post: Any) -> str | None:
        """The lane's own last checks on the claimed post: a status ends the send there, None goes on."""
        return None

    def dry_run(self, db: Session, post: Any) -> str:
        raise NotImplementedError

    def guard_blocked(self, db: Session, post: Any, problem: str) -> str:
        raise NotImplementedError

    async def picture(self, db: Session, post: Any) -> tuple[bytes, str]:
        """(the picture, why there is none)."""
        raise NotImplementedError

    def no_picture(self, db: Session, post: Any, why: str) -> str:
        raise NotImplementedError

    async def failed(self, db: Session, post: Any, f: Failure) -> str:
        raise NotImplementedError

    async def published(self, db: Session, post: Any, x_id: str, picture: bytes) -> None:
        """After the post row says published (status, x_id, published_at) and the guard recorded it: the lane's own records."""


def claim(db: Session, post: Any) -> bool:
    """One conditional UPDATE: queued -> publishing (and one more attempt), so two runs can't both send the same post."""
    model = type(post)
    done = db.execute(update(model).where(model.id == post.id, model.status == "queued").values(status="publishing", attempts=model.attempts + 1, updated_at=utcnow()))
    db.commit()
    return done.rowcount == 1


async def send(db: Session, post: Any, lane: Lane, settings: Any, runtime: Any, agent_id: int, now: datetime) -> str:
    """Send one post on X (or record it, in dry run). Returns its outcome; never raises for one post's failure."""
    from app.models.enums import Platform, SocialAction
    from app.social.guard import ActionRequest, SocialActionGuard

    if not (verdict := gate.may_publish(db, lane=lane.gate_lane, platform="x", now=now, text=post.text if lane.source_text is not None else None,
                                        source_text=lane.source_text, wire=lane.wire)):
        return lane.not_sent(db, post, verdict)
    if not claim(db, post):
        return ALREADY_CLAIMED
    db.refresh(post)
    if (ended := lane.after_claim(db, post)) is not None:
        return ended
    if not lane.live:
        return lane.dry_run(db, post)
    guard = SocialActionGuard(db, agent_id, settings)
    req = ActionRequest(Platform.X, SocialAction.POST, text=post.text)
    if (problem := guard.news_problem(req)):
        return lane.guard_blocked(db, post, problem)
    try:
        image, why = await lane.picture(db, post)
    except Exception as e:  # noqa: BLE001 - making the picture failed: nothing was sent
        return await lane.failed(db, post, failure_of("image", e))
    if gate.picture_problem(image):  # the publish gate's picture rule: no picture, nothing is sent
        return lane.no_picture(db, post, why)
    from app.social.x_service import make_x_client

    client = make_x_client(db, settings, runtime)
    stage = "permit"
    try:
        upload_permit = guard.issue_news_permit(req)  # permits are single use (guard.require_permit): the upload and the post each need one
        stage = "upload"
        media = [await client.upload_image(image, permit=upload_permit)]
        stage = "permit"
        permit = guard.issue_news_permit(req)
        stage = "post"
        data = await client.create_post(post.text, permit=permit, media_ids=media)
    except Exception as e:  # noqa: BLE001 - recorded on the post by the lane; the post is never left "publishing"
        return await lane.failed(db, post, failure_of(stage, e))
    finally:
        await client.aclose()
    x_id = str((data or {}).get("id") or "")
    if not x_id:
        return await lane.failed(db, post, Failure(NO_ID, "post"))
    post.status, post.x_id, post.published_at, post.error = "published", x_id, now, None
    guard.record_attempt(req, None, None, lane.guard_outcome, reason=lane.guard_reason, external_id=x_id)
    await lane.published(db, post, x_id, image)
    return "published"
