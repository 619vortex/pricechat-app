"""Own-channel measurement (owner, 2026-12-03: "start immediately when deployed"). Our announcement channel only:

- subscribers: getChatMemberCount about once an hour (Bot API), kept as a time series (pl_subscribers);
- reactions: Telegram's message_reaction_count updates for our channel's posts (the bot is an administrator there; the counts are
  anonymous totals), latest totals per post (pl_posts, by chat + message id) with the time of the update. The GUMMY game's
  message_reaction updates are a different update type and are untouched (app/telegram/ingestion);
- views / forwards of OUR posts through the existing Telethon account (PULSE_OWN_VIEWS, off until the owner's terms check). Not a member
  of the channel, or no session: reported in the state and on the dashboard, never an error;
- snapshots per post at about 1 h, 6 h, 24 h and 72 h after publication (the newest due checkpoint is taken; one missed while the job
  was off is skipped, never taken late: the x_history pattern), each with reactions (and views / forwards when on);
- each post linked to its nd_telegram_posts row, so it has a lane; lanes compared: median reactions (and views) per lane, normalised by
  hour of day, and the subscriber change in the 2 hours after each post (indicative only: many things move a channel's count).
"""

from __future__ import annotations

import logging
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent, NdTelegramPost
from app.models.pulse import PlPost, PlState, PlSubscriber

logger = logging.getLogger(__name__)

CHECKPOINTS: tuple[tuple[int, str], ...] = ((1, "1h"), (6, "6h"), (24, "24h"), (72, "72h"))
CURVE_GRACE = timedelta(hours=24)
SUBSCRIBER_EVERY = timedelta(minutes=55)
TRACK_DAYS = 4  # posts younger than this are followed (72 h + grace)
SUB_WINDOW = timedelta(minutes=90)  # a subscriber sample this close counts as "at" a moment
LANES = ("market", "levels", "desk_slot", "breaking", "desk_news", "pulse", "ai_editor", "findings", "owner", "recap", "other")


def _aware(d: datetime | None) -> datetime | None:
    return None if d is None else (d if d.tzinfo else d.replace(tzinfo=timezone.utc))


def state_row(db: Session) -> PlState:
    from app.db.singleton import get_or_create

    return get_or_create(db, PlState, lambda: PlState(id=1, state={}))


def set_state(db: Session, **kv: Any) -> None:
    row = state_row(db)
    row.state = {**(row.state or {}), **kv}


# ------------------------------------------------------------------ lanes

def lane_of(post: NdTelegramPost, events: dict[int, NdEvent] | None = None) -> str:
    """Which lane sent this channel post, from its claim link and writer (app/newsdesk/telegram.send and its callers)."""
    link, writer = post.story_link or "", post.writer or ""
    if link.startswith("pulse:"):
        return "pulse"
    if writer == "market-lane-levels":
        return "levels"
    if link.startswith("lane:") or writer.startswith("market-lane"):
        return "market"
    if link.startswith("editor:"):
        return "ai_editor"
    if link.startswith("finding:"):
        return "findings"
    if link.startswith("terminal:"):
        return "owner"
    if writer == "recap":
        return "recap"
    if link.startswith("event:"):
        ev = (events or {}).get(int(link.split(":", 1)[1])) if link.split(":", 1)[1].isdigit() else None
        slot = (ev.slot if ev is not None else "") or ""
        if slot == "slot":
            return "desk_slot"
        if slot in ("breaking", "extra") or (ev is not None and (ev.facts or {}).get("major")):
            return "breaking"
        return "desk_news"
    return "other"


def _channel_ids(db: Session) -> set[int]:
    return {int(c) for c in db.scalars(select(NdTelegramPost.chat_id).where(NdTelegramPost.chat_id.isnot(None)).distinct()) if c is not None}


def is_our_channel(db: Session, chat: dict[str, Any], handle: str | None) -> bool:
    cid = chat.get("id")
    uname = str(chat.get("username") or "")
    if handle:
        h = handle.strip()
        if h.startswith("@") and uname and f"@{uname}".lower() == h.lower():
            return True
        if h.lstrip("-").isdigit() and cid is not None and int(h) == int(cid):
            return True
    return cid is not None and int(cid) in _channel_ids(db)


def _link(db: Session, row: PlPost) -> None:
    """Attach the nd_telegram_posts row (lane, headline, published time) when there is one."""
    if row.tg_post_id is not None and row.lane:
        return
    p = db.scalar(select(NdTelegramPost).where(NdTelegramPost.chat_id == row.chat_id, NdTelegramPost.message_id == row.message_id))
    if p is None:
        return
    ev = None
    if (p.story_link or "").startswith("event:") and p.story_link.split(":", 1)[1].isdigit():
        ev = db.get(NdEvent, int(p.story_link.split(":", 1)[1]))
    row.tg_post_id = p.id
    row.lane = lane_of(p, {ev.id: ev} if ev is not None else {})
    row.headline = (p.headline or "")[:200]
    row.published_at = row.published_at or p.delivered_at or p.created_at


def ensure_posts(db: Session, now: datetime) -> int:
    """Every delivered channel post of the last TRACK_DAYS days has its pl_posts row (linked to its lane)."""
    made = 0
    rows = db.scalars(select(NdTelegramPost).where(NdTelegramPost.status == "delivered", NdTelegramPost.message_id.isnot(None),
                                                   NdTelegramPost.chat_id.isnot(None), NdTelegramPost.created_at >= now - timedelta(days=TRACK_DAYS)))
    for p in rows:
        row = db.scalar(select(PlPost).where(PlPost.chat_id == p.chat_id, PlPost.message_id == p.message_id))
        if row is None:
            row = PlPost(chat_id=int(p.chat_id), message_id=int(p.message_id), reactions={}, reactions_total=0, snapshots={},  # type: ignore[arg-type]
                         created_at=now, updated_at=now)
            db.add(row)
            made += 1
        _link(db, row)
    db.flush()
    return made


# ------------------------------------------------------------------ reactions (Bot API message_reaction_count)

def on_reaction_count(db: Session, update: dict[str, Any], handle: str | None, now: datetime) -> bool:
    """One message_reaction_count update. Only our announcement channel's posts are recorded; anything else is ignored. True when stored."""
    chat = update.get("chat") or {}
    mid = update.get("message_id")
    if not isinstance(mid, int) or chat.get("id") is None or not is_our_channel(db, chat, handle):
        return False
    counts: dict[str, int] = {}
    for r in update.get("reactions") or []:
        t = r.get("type") or {}
        key = t.get("emoji") or (f"custom:{t.get('custom_emoji_id')}" if t.get("type") == "custom_emoji" else "paid" if t.get("type") == "paid" else "other")
        counts[str(key)] = counts.get(str(key), 0) + int(r.get("total_count") or 0)
    at = datetime.fromtimestamp(int(update["date"]), tz=timezone.utc) if isinstance(update.get("date"), int) else now
    row = db.scalar(select(PlPost).where(PlPost.chat_id == int(chat["id"]), PlPost.message_id == mid))
    if row is None:
        row = PlPost(chat_id=int(chat["id"]), message_id=mid, reactions={}, reactions_total=0, snapshots={}, created_at=now, updated_at=now)
        db.add(row)
    if row.reactions_at is not None and _aware(row.reactions_at) > at:  # type: ignore[operator]
        return False  # an older update arriving late never overwrites a newer total
    row.reactions, row.reactions_total, row.reactions_at = counts, sum(counts.values()), at
    _link(db, row)
    db.commit()
    return True


# ------------------------------------------------------------------ subscribers

async def sample_subscribers(db: Session, client: Any, handle: str, now: datetime, force: bool = False) -> int | None:
    last = db.scalar(select(PlSubscriber).order_by(PlSubscriber.at.desc()).limit(1))
    if not force and last is not None and _aware(last.at) > now - SUBSCRIBER_EVERY:  # type: ignore[operator]
        return None
    chat = await client.get_chat(handle)
    n = int(await client.get_chat_member_count(int(chat["id"])))
    db.add(PlSubscriber(chat=handle[:64], chat_id=int(chat["id"]), count=n, at=now))
    db.commit()
    return n


def subscribers_near(db: Session, at: datetime, window: timedelta = SUB_WINDOW) -> int | None:
    rows = list(db.scalars(select(PlSubscriber).where(PlSubscriber.at >= at - window, PlSubscriber.at <= at + window)))
    if not rows:
        return None
    return min(rows, key=lambda r: abs((_aware(r.at) - at).total_seconds())).count  # type: ignore[operator]


def sub_change_2h(db: Session, published: datetime | None) -> int | None:
    """Subscribers ~2 hours after the post minus just before it (indicative only)."""
    if published is None:
        return None
    published = _aware(published)  # type: ignore[assignment]
    before = subscribers_near(db, published)  # type: ignore[arg-type]
    after = subscribers_near(db, published + timedelta(hours=2))  # type: ignore[operator]
    return None if before is None or after is None else after - before


# ------------------------------------------------------------------ views (Telethon, our own channel only)

async def read_views(db: Session, settings: Any, account_rt: Any, handle: str, rows: list[PlPost], now: datetime) -> str:
    """Views and forwards of OUR posts through the Telethon account. Returns "" or the problem, which is also kept in the state."""
    from app.telegram import account_service
    from app.telegram.account import AccountError

    if not rows:
        return ""
    if account_rt is None or not account_service.has_session(settings):
        problem = "no Telegram account session (Settings › Telegram account): views are not read"
        set_state(db, views_problem=problem)
        db.commit()
        return problem
    want = handle.lstrip("@").lower()
    try:
        async with account_service.session(db, settings, account_rt) as gw:
            dialogs = await gw.dialogs()
            chan = next((d for d in dialogs if (d.username or "").lower() == want or (handle.lstrip("-").isdigit() and d.chat_id == int(handle))), None)
            if chan is None:
                problem = f"the Telegram account is not a member of {handle}: views are not read (join the channel with that account)"
                set_state(db, views_problem=problem)
                db.commit()
                return problem
            reader = getattr(gw, "message_stats", None)
            if reader is None:
                problem = "this Telegram gateway can't read message statistics"
                set_state(db, views_problem=problem)
                db.commit()
                return problem
            stats = await reader(chan, [int(r.message_id) for r in rows])
    except AccountError as e:
        problem = f"Telegram account: {e}"[:300]
        set_state(db, views_problem=problem)
        db.commit()
        return problem
    for r in rows:
        s = stats.get(int(r.message_id))
        if s:
            r.views, r.forwards, r.views_at = s.get("views"), s.get("forwards"), now
    set_state(db, views_problem="", views_at=now.isoformat())
    db.commit()
    return ""


# ------------------------------------------------------------------ snapshots

def due_checkpoint(published: datetime, snaps: dict[str, Any], now: datetime) -> str | None:
    """The newest checkpoint that is due and not yet taken, or None. An older missed one is skipped (never taken late)."""
    age = now - published
    due = [label for hours, label in CHECKPOINTS if age >= timedelta(hours=hours)]
    if not due or age > timedelta(hours=CHECKPOINTS[-1][0]) + CURVE_GRACE:
        return None
    newest = due[-1]
    return None if newest in snaps else newest


def take_snapshots(db: Session, now: datetime, with_views: bool) -> int:
    n = 0
    for r in db.scalars(select(PlPost).where(PlPost.published_at.isnot(None), PlPost.published_at >= now - timedelta(days=TRACK_DAYS))):
        label = due_checkpoint(_aware(r.published_at), dict(r.snapshots or {}), now)  # type: ignore[arg-type]
        if label is None:
            continue
        snap: dict[str, Any] = {"at": now.isoformat(), "reactions": int(r.reactions_total or 0), "by_emoji": dict(r.reactions or {})}
        if with_views and r.views_at is not None and _aware(r.views_at) >= now - timedelta(minutes=20):  # type: ignore[operator]
            snap["views"], snap["forwards"] = r.views, r.forwards
        r.snapshots = {**(r.snapshots or {}), label: snap}
        n += 1
    db.commit()
    return n


def needs_views(db: Session, now: datetime) -> list[PlPost]:
    """Posts whose checkpoint is due now: one Telethon read serves them all, right before their snapshots are taken."""
    return [r for r in db.scalars(select(PlPost).where(PlPost.published_at.isnot(None), PlPost.published_at >= now - timedelta(days=TRACK_DAYS)))
            if due_checkpoint(_aware(r.published_at), dict(r.snapshots or {}), now) is not None]  # type: ignore[arg-type]


# ------------------------------------------------------------------ comparison

def _value(r: PlPost, field: str) -> float | None:
    """The 24 h snapshot's value, else the latest snapshot's, else the live total."""
    snaps = r.snapshots or {}
    for label in ("24h", "72h", "6h", "1h"):
        if label in snaps and snaps[label].get(field) is not None:
            return float(snaps[label][field])
    live = r.reactions_total if field == "reactions" else getattr(r, field, None)
    return None if live is None else float(live)


def _median(xs: list[float]) -> float | None:
    return round(statistics.median(xs), 2) if xs else None


def comparison(db: Session, now: datetime, days: int = 14) -> dict[str, Any]:
    """Per lane: posts, median reactions (raw and normalised by the hour of day), median views when read, and the median subscriber change
    in the 2 hours after a post (indicative)."""
    rows = [r for r in db.scalars(select(PlPost).where(PlPost.published_at.isnot(None), PlPost.published_at >= now - timedelta(days=days)))
            if _aware(r.published_at) <= now - timedelta(hours=1)]  # type: ignore[operator]
    reacts = [(r, _value(r, "reactions")) for r in rows]
    overall = _median([v for _, v in reacts if v is not None])
    buckets: dict[int, list[float]] = {}
    for r, v in reacts:
        if v is not None:
            buckets.setdefault(_aware(r.published_at).hour // 4, []).append(v)  # type: ignore[union-attr]
    factor = {b: (statistics.median(vs) / overall) if overall and len(vs) >= 2 and statistics.median(vs) > 0 else 1.0 for b, vs in buckets.items()}
    lanes: dict[str, dict[str, list[float]]] = {}
    for r, v in reacts:
        d = lanes.setdefault(r.lane or "other", {"reactions": [], "normalised": [], "views": [], "subs": []})
        if v is not None:
            d["reactions"].append(v)
            d["normalised"].append(v / factor.get(_aware(r.published_at).hour // 4, 1.0))  # type: ignore[union-attr]
        if (vw := _value(r, "views")) is not None:
            d["views"].append(vw)
        if (c := sub_change_2h(db, r.published_at)) is not None:
            d["subs"].append(float(c))
    out = {lane: {"posts": len(d["reactions"]) or 0, "median_reactions": _median(d["reactions"]), "median_reactions_by_hour": _median(d["normalised"]),
                  "median_views": _median(d["views"]), "median_sub_change_2h": _median(d["subs"]), "sub_change_note": "indicative"}
           for lane, d in sorted(lanes.items())}
    return {"days": days, "baseline_reactions": overall, "lanes": out, "hour_factors": {f"{b * 4:02d}-{b * 4 + 3:02d} UTC": round(f, 2) for b, f in sorted(factor.items())}}


def performance(db: Session, now: datetime, lane: str = "pulse", days: int = 14) -> dict[str, Any]:
    """Pulse's comparable posts against the channel's baseline, hour-normalised: {"ratio", "n"}; ratio None until measured."""
    c = comparison(db, now, days)
    me = c["lanes"].get(lane) or {}
    base = c.get("baseline_reactions")
    val = me.get("median_reactions_by_hour")
    if not base or val is None:
        return {"ratio": None, "n": int(me.get("posts") or 0)}
    return {"ratio": round(val / base, 2), "n": int(me.get("posts") or 0)}


def subscriber_series(db: Session, now: datetime, days: int = 14) -> list[dict[str, Any]]:
    return [{"at": _aware(s.at).isoformat(), "count": s.count}  # type: ignore[union-attr]
            for s in db.scalars(select(PlSubscriber).where(PlSubscriber.at >= now - timedelta(days=days)).order_by(PlSubscriber.at))]


def subscriber_change(db: Session, now: datetime, hours: int = 24) -> int | None:
    first = db.scalar(select(PlSubscriber).where(PlSubscriber.at >= now - timedelta(hours=hours)).order_by(PlSubscriber.at).limit(1))
    last = db.scalar(select(PlSubscriber).order_by(PlSubscriber.at.desc()).limit(1))
    return None if first is None or last is None else last.count - first.count


# ------------------------------------------------------------------ the job

async def tick(db: Session, settings: Any, client: Any, now: datetime, account_rt: Any = None) -> dict[str, Any]:
    """PULSE_OWN_METRICS: subscribers (hourly), posts linked to lanes, views when PULSE_OWN_VIEWS, snapshots. Reads only, never sends."""
    from app.members.telegram_missions import channel_handle
    from app.pulse import modes

    out: dict[str, Any] = {}
    handle = channel_handle(db)
    out["posts_added"] = ensure_posts(db, now)
    db.commit()
    if handle and client is not None:
        try:
            out["subscribers"] = await sample_subscribers(db, client, handle, now)
            set_state(db, subscribers_problem="")
        except Exception as e:  # noqa: BLE001 - one failed read: next run
            db.rollback()
            set_state(db, subscribers_problem=f"getChatMemberCount failed: {type(e).__name__}: {str(e)[:160]}")
            out["subscribers_error"] = type(e).__name__
    elif not handle:
        set_state(db, subscribers_problem="no announcement channel set")
    views = modes.own_views(settings)
    if views and handle:
        rows = needs_views(db, now)
        if rows:
            out["views_problem"] = await read_views(db, settings, account_rt, handle, rows, now) or None
    out["snapshots"] = take_snapshots(db, now, with_views=views)
    set_state(db, metrics_run=now.isoformat())
    db.commit()
    return out


# ------------------------------------------------------------------ what we already hold (no Telegram reads)

def own_records(db: Session, now: datetime, days: int = 7) -> dict[str, Any]:
    """Our own channel posts from nd_telegram_posts only (owner, 2026-12-03: while PULSE_OWN_METRICS / PULSE_OWN_VIEWS are off until the
    terms question is clarified): posts per lane, hour of day, and detection to publication for desk events (first seen -> delivered)."""
    rows = list(db.scalars(select(NdTelegramPost).where(NdTelegramPost.status == "delivered", NdTelegramPost.created_at >= now - timedelta(days=days))
                           .order_by(NdTelegramPost.created_at.desc())))
    ev_ids = [int(p.story_link.split(":", 1)[1]) for p in rows if (p.story_link or "").startswith("event:") and p.story_link.split(":", 1)[1].isdigit()]
    events = {e.id: e for e in db.scalars(select(NdEvent).where(NdEvent.id.in_(ev_ids)))} if ev_ids else {}
    lanes: dict[str, dict[str, Any]] = {}
    hours = [0] * 24
    recent = []
    for p in rows:
        lane = lane_of(p, events)
        at = _aware(p.delivered_at or p.created_at)
        d = lanes.setdefault(lane, {"posts": 0, "lead": []})
        d["posts"] += 1
        hours[at.hour] += 1  # type: ignore[union-attr]
        lead = None
        if (p.story_link or "").startswith("event:") and (ev := events.get(int(p.story_link.split(":", 1)[1]) if p.story_link.split(":", 1)[1].isdigit() else -1)) is not None:
            first = _aware(ev.first_seen or ev.created_at)
            lead = round((at - first).total_seconds() / 60, 1) if first and at else None  # type: ignore[operator]
            if lead is not None and lead >= 0:
                d["lead"].append(lead)
        if len(recent) < 25:
            recent.append({"id": p.id, "lane": lane, "headline": p.headline, "at": at.isoformat() if at else None, "url": p.url, "detection_to_post_min": lead})
    return {"days": days, "posts": len(rows), "per_day": round(len(rows) / days, 1),
            "lanes": {k: {"posts": v["posts"], "median_detection_to_post_min": _median(v["lead"])} for k, v in sorted(lanes.items())},
            "by_hour_utc": hours, "recent": recent, "source": "our own nd_telegram_posts records (no Telegram reads)"}