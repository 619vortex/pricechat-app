"""X engagement that leads to conversations and follows, not empty likes (owner, 2026-11-30). Prepared for the next experiment after
December 4: the current experiment is left exactly as it is.

Measurement (switch X_ENGAGEMENT_READ, read only, on now so the next experiment has a baseline):
- the replies and mentions to @pricechat, one incremental read (x_ingest mentions_only, inside the X budget guard);
- per post and per content type: likes, replies, replies per 1,000 impressions; the posts that get likes but no replies;
- unique commenters and returning commenters (people who commented on two or more different posts or days), and follower conversion.

The next experiment (switch X_ENGAGEMENT_TEST, off until the owner starts it):
- findings carry a discussion variant: the same finding plus one meaningful question tied to its own facts (a comparison, a contradiction or
  an unexpected observation), never generic bait ("thoughts?", "agree?", "like if"); the follow line appears on every fourth post of a
  series at most (repeated follow requests put people off);
- genuine comments on our posts get a drafted reply (the PC's model, through the existing growth.write job kind) that answers the comment
  with the facts of our post; every draft goes to the existing X approval queue (Admin › X › Approvals), where the guard re-checks it
  (tone included) before anything is sent. Nothing posts by itself.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.base import utcnow

logger = logging.getLogger(__name__)

BAIT = re.compile(r"\b(thoughts\??|agree\??|what do you think\??|like if|retweet if|rt if|drop a|comment below|let me know below|follow for more|smash)\b", re.I)
SPAM = re.compile(r"(https?://|t\.me/|dm me|whatsapp|giveaway|airdrop claim|send \d|join my|check my (bio|pinned)|100x|pump group)", re.I)
REPLY_MAX = 240
FOLLOW_EVERY = 4


# ------------------------------------------------------------------ measurement


def _own_posts(db: Session, since: datetime) -> list[Any]:
    from app.models.enums import Platform
    from app.models.social import SocialPost

    return list(db.scalars(select(SocialPost).where(SocialPost.platform == Platform.X, SocialPost.is_own.is_(True),
                                                    SocialPost.posted_at >= since, SocialPost.external_id.is_not(None))))


def comments(db: Session, since: datetime) -> list[dict[str, Any]]:
    """People's replies to our posts since `since` (from the stored mentions): who, on which post, when, what."""
    from app.models.enums import Platform
    from app.models.social import SocialPost
    from app.models.social_intel import SocialProfile

    own = {p.external_id for p in _own_posts(db, since - timedelta(days=7)) if p.external_id}
    if not own:
        return []
    me = {pid for (pid,) in db.execute(select(SocialProfile.id).where(SocialProfile.is_self.is_(True))).all()}
    rows = db.scalars(select(SocialPost).where(SocialPost.platform == Platform.X, SocialPost.is_own.is_(False), SocialPost.posted_at >= since,
                                               or_(SocialPost.in_reply_to_external_id.in_(own), SocialPost.conversation_id.in_(own))))
    out = []
    for c in rows:
        if c.author_profile_id in me:
            continue
        on = c.in_reply_to_external_id if c.in_reply_to_external_id in own else c.conversation_id
        out.append({"id": c.id, "x_id": c.external_id, "author": c.author_handle or "", "author_id": c.author_profile_id, "on": on,
                    "at": c.posted_at, "text": c.text or ""})
    return out


def commenter_stats(db: Session, now: datetime, days: int = 7) -> dict[str, Any]:
    """Unique commenters in the window; returning = commented on 2+ different posts or days (in the window or before it)."""
    window = comments(db, now - timedelta(days=days))
    history = comments(db, now - timedelta(days=60))
    seen: dict[Any, set[str]] = defaultdict(set)
    for c in history:
        if c["author_id"] is not None:
            seen[c["author_id"]].add(f"{c['on']}|{c['at']:%Y-%m-%d}" if c["at"] else str(c["on"]))
    authors = {c["author_id"] for c in window if c["author_id"] is not None}
    returning = {a for a in authors if len({k.split("|")[0] for k in seen[a]}) >= 2 or len({k.split("|")[-1] for k in seen[a]}) >= 2}
    return {"comments": len(window), "unique_commenters": len(authors), "returning_commenters": len(returning),
            "genuine_comments": sum(1 for c in window if genuine(c["text"]))}


def likes_without_replies(posts: list[dict[str, Any]]) -> dict[str, Any]:
    """The audit: measured posts that got likes and no replies, by group and format, with examples (performance.report posts)."""
    measured = [p for p in posts if p.get("at_24h")]
    hit = [p for p in measured if int(p["at_24h"].get("likes") or 0) > 0 and int(p["at_24h"].get("replies") or 0) == 0]
    talk = [p for p in measured if int(p["at_24h"].get("replies") or 0) > 0]
    by: dict[str, dict[str, int]] = defaultdict(lambda: {"measured": 0, "likes_no_replies": 0, "with_replies": 0})
    for p in measured:
        k = f"{p['group']}:{p['format']}"
        by[k]["measured"] += 1
        by[k]["likes_no_replies"] += p in hit
        by[k]["with_replies"] += p in talk
    return {"measured": len(measured), "likes_no_replies": len(hit), "with_replies": len(talk), "by_type": dict(by),
            "examples": [{"x_id": p["x_id"], "group": p["group"], "format": p["format"], "likes": p["at_24h"].get("likes"),
                          "impressions": p["at_24h"].get("impressions"), "text": (p.get("text") or "")[:140]}
                         for p in sorted(hit, key=lambda p: -int(p["at_24h"].get("likes") or 0))[:10]]}


def engagement_summary(db: Session, now: datetime | None = None, days: int = 7) -> dict[str, Any]:
    """Replies per 1,000 impressions, the likes-without-replies audit, commenters, follower conversion: for the daily report."""
    from app.growth import performance

    now = now or utcnow()
    rep = performance.report(db, days=days + 1, now=now, include_posts=True)
    posts = [p for p in (rep.get("posts") or []) if p.get("at_24h") and datetime.fromisoformat(p["published_at"]) >= now - timedelta(days=days)]
    imp = sum(int(p["at_24h"].get("impressions") or 0) for p in posts)
    rep_n = sum(int(p["at_24h"].get("replies") or 0) for p in posts)
    likes = sum(int(p["at_24h"].get("likes") or 0) for p in posts)
    by_group: dict[str, dict[str, Any]] = {}
    for g in sorted({p["group"] for p in posts}):
        gp = [p for p in posts if p["group"] == g]
        gi = sum(int(p["at_24h"].get("impressions") or 0) for p in gp)
        gr = sum(int(p["at_24h"].get("replies") or 0) for p in gp)
        by_group[g] = {"posts": len(gp), "impressions": gi, "replies": gr, "replies_per_1k": round(gr / gi * 1000, 2) if gi else None}
    return {"days": days, "posts": len(posts), "impressions": imp, "replies": rep_n, "likes": likes,
            "replies_per_1k": round(rep_n / imp * 1000, 2) if imp else None, "likes_per_reply": round(likes / rep_n, 1) if rep_n else None,
            "by_group": by_group, "likes_without_replies": likes_without_replies(posts), **commenter_stats(db, now, days)}


async def read_comments(db: Session, settings: Any, runtime: Any) -> dict[str, Any]:
    from app.social.x_ingest import ingest_x

    return (await ingest_x(db, settings, runtime, None, mentions_only=True)).as_dict()


# ------------------------------------------------------------------ the discussion variant of a finding


def discussion(r: Any) -> dict[str, str] | None:
    """One meaningful question tied to the finding's own facts, and the angle it takes (comparison | contradiction | unexpected). None when
    there is no honest question to ask."""
    f = r.facts or {}
    kind, subj = r.kind, (r.subject or "").split(",")[0]
    if kind == "narrative" and r.key.startswith("nar:list"):
        v = f.get("venues") or []
        if len(v) >= 2:
            return {"angle": "comparison", "question": f"{', '.join(v[:-1])} and {v[-1]} moved within {f.get('hours', '?')} hours. "
                                                         f"Is {subj} a token you'd heard of before this week?"}
    if kind == "narrative" and r.key.startswith("nar:delist"):
        return {"angle": "unexpected", "question": "Delistings usually come one at a time. What do you think these have in common?"}
    if kind == "narrative" and r.key.startswith("nar:8k"):
        n = len(f.get("companies") or [])
        return {"angle": "unexpected", "question": f"{n} companies, the same 8-K item, two days. Coincidence, or the same cause?"}
    if kind == "weekly":
        return {"angle": "comparison", "question": f"{f.get('listings', 0)} listings against {f.get('delistings', 0)} delistings this week. "
                                                   "Which side of that would you rather be on?"}
    if kind == "unexplained":
        return {"angle": "unexpected", "question": f"No confirmed catalyst yet. What were you watching on {f.get('name') or subj} when it moved?"}
    if kind == "record":
        since = f.get("since")
        return {"angle": "comparison", "question": f"The last time it was here was {since}. What's different this time?" if since else
                "What would it take to break it?"}
    if kind in ("divergence", "cross"):
        a = [str(x.get("asset")) for x in (f.get("assets") or [])[:2]]
        if len(a) == 2:
            return {"angle": "contradiction", "question": f"{a[0]} and {a[1]} usually move together. Which one is telling the truth?"}
    if kind == "flow":
        return {"angle": "contradiction", "question": "Positioning says one thing, price another. Which one gives way first?"}
    return None


def variants(r: Any, number: int | None, test: bool) -> list[dict[str, str]]:
    """The X versions of a finding: A = the finding (follow line on every FOLLOW_EVERY-th post of a series), B = A + its question (only
    while the engagement test runs)."""
    from app.terminal import findings

    base = findings.x_text(r, number)
    follow = "\n\nFollow @pricechat for every "
    if follow in base and number and (number - 1) % FOLLOW_EVERY != 0:
        base = base.split(follow)[0]  # not every post asks for a follow
    out = [{"variant": "A", "angle": "finding", "text": base}]
    d = discussion(r) if test else None
    if d and not BAIT.search(d["question"]):
        text = base.split(follow)[0] + "\n\n" + d["question"]
        if len(text) <= 280:
            out.append({"variant": "B", "angle": d["angle"], "text": text})
    return out


# ------------------------------------------------------------------ replies to genuine comments (drafts for approval)


def genuine(text: str) -> bool:
    """A comment worth answering: words, not just emoji or tags; no links, spam or giveaways; not an insult (app/social/tone)."""
    from app.social import tone

    t = re.sub(r"@\w+", "", text or "").strip()
    words = re.findall(r"[A-Za-z]{2,}", t)
    return len(words) >= 4 and not SPAM.search(t) and not tone.problem(t)


SYSTEM = ("You write one reply from Price Chat Terminal, an original financial intelligence account, to a person who commented on our post. "
          "Answer what they said, using only the facts in our post. Be specific and useful: a figure, a comparison or a clear explanation. "
          "Plain and friendly; never insults, sarcasm, hype, financial advice, links, hashtags or requests to follow. If their comment needs "
          "facts we don't have, say what we know and what we don't. At most 240 characters. Return JSON {\"text\": \"...\"}.")


def _key(comment_x_id: str) -> str:
    return "xr:" + hashlib.sha1(comment_x_id.encode()).hexdigest()[:24]


def draft_replies(db: Session, settings: Any, now: datetime | None = None, limit: int = 10) -> dict[str, int]:
    """Queue drafts for new genuine comments on the PC (growth.write), then propose the finished ones for approval."""
    from app.intel import router
    from app.models.enums import Platform, SocialAction
    from app.models.intel import IntelJob
    from app.models.social import SocialPost
    from app.models.social_intel import ApprovalRequest
    from app.services.agent_service import get_agent_config
    from app.social import approvals, tone
    from app.social.guard import ActionRequest

    now = now or utcnow()
    out = {"queued": 0, "proposed": 0, "refused": 0}
    recent = [c for c in comments(db, now - timedelta(hours=48)) if c["x_id"] and genuine(c["text"])]
    proposed = {a.target_external_id for a in db.scalars(select(ApprovalRequest).where(ApprovalRequest.source_kind == "x_comment"))}
    for c in recent:
        if c["x_id"] in proposed:
            continue
        key = _key(c["x_id"])
        job = db.scalar(select(IntelJob).where(IntelJob.key == key).order_by(IntelJob.id.desc()))
        if job is None:
            if out["queued"] >= limit:
                continue
            ours = db.scalar(select(SocialPost.text).where(SocialPost.external_id == c["on"]))
            user = f"Our post:\n{(ours or '')[:600]}\n\nTheir comment (@{c['author']}):\n{c['text'][:500]}\n\nWrite our reply."
            if router.enqueue(db, "growth.write", {"text": c["text"][:500], "system": SYSTEM, "user": user, "prompt_version": "xr1",
                                                   "schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
                              "bulk", key=key, now=now, settings=settings) is not None:
                out["queued"] += 1
            continue
        if job.status != "done" or job.result_by != "pc" or (job.payload or {}).get("refused"):
            continue
        text = str(((job.result or {}).get("output") or {}).get("text") or "").strip().strip('"')
        if not text or len(text) > REPLY_MAX or tone.problem(text) or SPAM.search(text) or "follow" in text.lower():
            job.payload = {**(job.payload or {}), "refused": "empty, too long, off-tone, spam-like or a follow request"}  # remembered
            db.commit()
            out["refused"] += 1
            proposed.add(c["x_id"])
            continue
        handle = c["author"].lstrip("@")
        req = ActionRequest(Platform.X, SocialAction.REPLY, target_external_id=c["x_id"], target_username=handle or None,
                            text=(f"@{handle} " if handle and not text.startswith("@") else "") + text)
        approvals.propose(db, get_agent_config(db).id, req, source_kind="x_comment", source_id=c["id"],
                          extra={"comment": c["text"][:280], "on": c["on"]}, actor="x_engagement", settings=settings)
        proposed.add(c["x_id"])
        out["proposed"] += 1
    return out
