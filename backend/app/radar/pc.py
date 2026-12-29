"""The Intelligence Radar's AI work on the owner's PC (owner, 2026-12-01: "Use my PC for AI processing, always prioritizing the AI Editor").

Two job types over the existing intel channel, both keyed "rd:" so the channel ranks them last:
- intel.embed: nomic vectors for items (rd:v:<item id>);
- radar.think: the PC's chat model names a narrative or judges a contradiction (rd:n:<id> / rd:c:<id>), answering a small JSON schema.

Rules, all enforced here and in app.intel.channel.claim:
- queued only while the PC is online AND no AI editor job is waiting; the channel also refuses to hand out an rd: job while an editor
  decision is queued, so the editor always comes first;
- never the cloud: a radar job the PC doesn't answer ends as "rules" (app.intel.router.fallback) and the radar keeps its rule result;
- a bounded number in flight, and a 48-hour life (the PC sleeps at night; the work is not urgent).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.intel import IntelJob

LIFE = timedelta(hours=48)
MAX_EMBED_IN_FLIGHT = 60
MAX_THINK_IN_FLIGHT = 2
EMBED_DIM = 256  # nomic is Matryoshka-trained: the first 256 dimensions, renormalised, keep most of the meaning at a third of the storage
URL = re.compile(r"(https?://|www\.)\S*", re.I)

NAME_SCHEMA: dict[str, Any] = {"type": "object", "additionalProperties": False, "required": ["title", "thesis"],
                               "properties": {"title": {"type": "string", "maxLength": 90}, "thesis": {"type": "string", "maxLength": 320}}}
JUDGE_SCHEMA: dict[str, Any] = {"type": "object", "additionalProperties": False, "required": ["verdict", "both_on_record", "why"],
                                "properties": {"verdict": {"type": "string", "enum": ["contradiction", "compatible", "unclear"]},
                                               "both_on_record": {"type": "boolean"}, "why": {"type": "string", "maxLength": 240}}}


def editor_waiting(db: Session) -> bool:
    return db.scalar(select(IntelJob.id).where(IntelJob.kind == "editor.decide", IntelJob.status.in_(("queued", "leased"))).limit(1)) is not None


def in_flight(db: Session, kind: str) -> int:
    return int(db.scalar(select(func.count(IntelJob.id)).where(IntelJob.kind == kind, IntelJob.key.like("rd:%"),
                                                                IntelJob.status.in_(("queued", "leased")))) or 0)


def may_queue(db: Session, now: datetime, settings: Any) -> bool:
    from app.intel import channel

    return bool(settings.intel_enabled) and channel.pc_online(db, now, settings) and not editor_waiting(db)


def _enqueue(db: Session, kind: str, payload: dict[str, Any], key: str, now: datetime, settings: Any) -> IntelJob | None:
    from app.intel import router

    job = router.enqueue(db, kind, payload, "bulk", key=key, now=now, settings=settings)
    if job is not None:
        job.expires_at = now + LIFE
        db.commit()
    return job


def embed(db: Session, item_id: int, text: str, now: datetime, settings: Any) -> IntelJob | None:
    return _enqueue(db, "intel.embed", {"text": text[:300], "purpose": "document"}, f"rd:v:{item_id}", now, settings)


def think(db: Session, key: str, system: str, user: str, schema: dict[str, Any], purpose: str, now: datetime, settings: Any) -> IntelJob | None:
    return _enqueue(db, "radar.think", {"system": system, "user": user, "text": user, "schema": schema, "purpose": purpose,
                                        "prompt_version": "rd1"}, key, now, settings)


def answer(db: Session, job_id: int | None) -> tuple[str, Any]:
    """("pending" | "pc" | "none", output). "none": finished without a PC answer (expired, failed, or rules)."""
    if not job_id:
        return "none", None
    j = db.get(IntelJob, job_id)
    if j is None:
        return "none", None
    if j.status in ("queued", "leased"):
        return "pending", None
    if j.status == "done" and j.result_by == "pc":
        return "pc", (j.result or {}).get("output")
    return "none", None


def truncate(vec: list[float], dim: int = EMBED_DIM) -> list[float]:
    return [float(x) for x in vec[:dim]]


def validate(output: Any) -> dict[str, Any]:
    """A radar.think answer (app.intel.channel.validate_output): a narrative's name, or a contradiction's verdict. Never a URL."""
    if not isinstance(output, dict):
        raise ValueError("radar.think output must be an object")
    if "story" in output and "claims" in output:  # R6: a viral post read by the PC (app/radar/viral.py)
        from app.radar import viral

        return viral.validate(output)
    if "is_claim" in output or "outcome" in output:  # R4: a claim read from a headline, or a claim's outcome (app/radar/claims.py)
        from app.radar import claims

        return claims.validate(output)
    if "verdict" in output:
        v = output.get("verdict")
        if v not in ("contradiction", "compatible", "unclear"):
            raise ValueError("verdict must be contradiction | compatible | unclear")
        why = str(output.get("why") or "").strip()[:240]
        return {"verdict": v, "both_on_record": bool(output.get("both_on_record")), "why": URL.sub("", why)}
    title, thesis = str(output.get("title") or "").strip(), str(output.get("thesis") or "").strip()
    if not title or len(title) > 90 or len(thesis) > 320:
        raise ValueError("a name needs a title (<= 90) and a thesis (<= 320)")
    if URL.search(title) or URL.search(thesis):
        raise ValueError("no links in a narrative's name")
    return {"title": title, "thesis": thesis}
