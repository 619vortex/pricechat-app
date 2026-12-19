"""One-off clean-up of AI data made from Telegram group messages BEFORE the consent gate (2026-12-03, app/community/ai_consent.py).

The gate stops new AI processing of members who haven't consented; this removes what was already made from their messages. Nothing
runs by itself: the owner decides (dry run by default, it only counts).

    python -m app.community.ai_consent_purge            # counts only
    python -m app.community.ai_consent_purge --apply    # deletes / clears, in one transaction

What --apply does (raw messages, counters, XP, moderation and games are untouched):
- deletes the embeddings (telegram_message_vectors) of every message an AI may no longer read, and their queued PC embedding jobs ("cm:")
- takes those messages out of topics and question groups (topic_id / question_id = NULL)
- topics / question groups left with no eligible message lose their centroid and AI description (the keyword name stays)
- deletes community summaries written before the gate, and their provenance links
What it only counts (owner decision): community memories (layer community) and content opportunities made from chats.
"""

from __future__ import annotations

import argparse
from typing import Any

from sqlalchemy import delete, exists, func, not_, select, update
from sqlalchemy.orm import Session

from app.community import ai_consent
from app.models.community import CommunityQuestion, CommunitySummary, CommunityTopic, ContentOpportunity, ProvenanceLink
from app.models.enums import DerivedKind, MemoryLayer
from app.models.memory import Memory
from app.models.telegram import TelegramMessage, TelegramMessageVector


def purge(db: Session, apply: bool = False) -> dict[str, Any]:
    M = TelegramMessage
    not_ok = select(M.id).where(not_(ai_consent.clause(M)))
    out: dict[str, Any] = {"applied": apply}
    out["vectors"] = int(db.scalar(select(func.count()).select_from(TelegramMessageVector).where(TelegramMessageVector.message_id.in_(not_ok))) or 0)
    out["messages_in_topics_or_questions"] = int(db.scalar(select(func.count()).select_from(M).where(
        not_(ai_consent.clause(M)), (M.topic_id.is_not(None)) | (M.question_id.is_not(None)))) or 0)
    summaries = [s for s in db.scalars(select(CommunitySummary)) if not ai_consent.gated_summary(s)]
    out["summaries_before_gate"] = len(summaries)
    out["community_memories"] = int(db.scalar(select(func.count()).select_from(Memory).where(Memory.layer == MemoryLayer.COMMUNITY)) or 0)
    out["content_opportunities"] = int(db.scalar(select(func.count()).select_from(ContentOpportunity)) or 0)
    try:
        from app.models.intel import IntelJob

        out["pc_embedding_jobs"] = int(db.scalar(select(func.count()).select_from(IntelJob).where(IntelJob.key.like("cm:%"))) or 0)
    except Exception:  # noqa: BLE001  (no intel tables in an old database)
        IntelJob = None  # type: ignore[assignment,misc]
        out["pc_embedding_jobs"] = 0
    if not apply:
        return out

    opts = {"synchronize_session": False}
    db.execute(delete(TelegramMessageVector).where(TelegramMessageVector.message_id.in_(not_ok)), execution_options=opts)
    db.execute(update(M).where(not_(ai_consent.clause(M))).values(topic_id=None, question_id=None), execution_options=opts)
    has_topic_msg = exists().where(M.topic_id == CommunityTopic.id)
    db.execute(update(CommunityTopic).where(not_(has_topic_msg)).values(centroid=None, description="", needs_naming=False, named_by_model=None),
               execution_options=opts)
    has_q_msg = exists().where(M.question_id == CommunityQuestion.id)
    db.execute(update(CommunityQuestion).where(not_(has_q_msg)).values(centroid=None, needs_canonical=False), execution_options=opts)
    ids = [s.id for s in summaries]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        db.execute(delete(ProvenanceLink).where(ProvenanceLink.derived_kind == DerivedKind.SUMMARY, ProvenanceLink.derived_id.in_(chunk)),
                   execution_options=opts)
        db.execute(delete(CommunitySummary).where(CommunitySummary.id.in_(chunk)), execution_options=opts)
    if IntelJob is not None:
        db.execute(delete(IntelJob).where(IntelJob.key.like("cm:%")), execution_options=opts)
    db.commit()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="delete / clear (default: count only)")
    args = ap.parse_args()
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        print(purge(db, apply=args.apply))


if __name__ == "__main__":
    main()
