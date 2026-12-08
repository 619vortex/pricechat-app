"""Kiwi Reconnect (owner, 2026-12-01): bring quiet members of the community group (@thepricechat) back into the conversation.

Twice a day, at random times inside the owner's windows (Dubai time by default), one member is picked at random from those who:
- wrote at least `min_messages` public messages in the group before, and none for `inactive_days` (14) or more (but within
  `max_inactive_days`, 180: older than that they have most likely gone);
- are still in the group (never left, removed or banned: Telegram's chat_member updates and a live getChatMember check), are not a bot,
  an admin or the group itself, have no uncleared group-rule strike, and have not opted out;
- were not tagged in the last `cooldown_days` (60).
They are tagged ONCE in the group with a short, friendly question about crypto or markets. When they talked about a coin or a topic
before, the question is about that (taken only from their own public messages in the group, and never quoting them); otherwise a
general one. Wording is picked at random from reviewed templates, never the same template twice in a row. The question never mentions
that they have been quiet. No private message, ever, and no follow-up if they don't answer.

Opting out: the "Don't tag me" button under the tag (only the person tagged can press it), /reconnect_off anywhere (and /reconnect_on to
undo), or the admin panel. Permanent.

Tracking: for 7 days after a tag, did they write again (and was it a reply to the tag), how many messages, and did they "return"
(`return_messages`, 3, or more). Shadow picks (KIWI_RECONNECT_MODE=shadow: drafted, never posted) are tracked the same way: they are
the baseline of members who come back on their own, so the live numbers can be compared with doing nothing.

KIWI_RECONNECT_MODE: off (default; the job isn't even registered) | shadow (picks and drafts, posts nothing) | live (posts).
"""

from __future__ import annotations

import html
import logging
import random
import re
import secrets
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.reconnect import KrMemberStatus, KrOptOut, KrSettings, KrTag
from app.models.telegram import TelegramMessage, TgStrike

log = logging.getLogger(__name__)

PREFIX = "kr:"
COMMANDS = {"/reconnect_off", "/reconnect_on"}
TRACK = timedelta(days=7)
LATE = timedelta(hours=2)  # a slot missed by more than this (the service was down) is skipped, never posted late in a burst
MAX_PER_DAY = 2
RECENT = 6  # wordings kept out of rotation: about three days at two a day
TRIES = 8  # candidates checked per slot (left the group, became an admin...) before giving up
GONE = {"left", "kicked"}
STAFF = {"administrator", "creator"}

COINS: dict[str, tuple[str, ...]] = {
    "BTC": ("btc", "bitcoin", "sats"), "ETH": ("eth", "ethereum", "ether"), "SOL": ("sol", "solana"), "XRP": ("xrp", "ripple"),
    "BNB": ("bnb",), "DOGE": ("doge", "dogecoin"), "ADA": ("ada", "cardano"), "TON": ("ton", "toncoin"), "SUI": ("sui",),
    "HYPE": ("hype", "hyperliquid"), "LINK": ("link", "chainlink"), "AVAX": ("avax", "avalanche"), "PEPE": ("pepe",),
    "gold": ("gold", "xau"), "silver": ("silver", "xag"),
}
TOPICS: dict[str, tuple[str, ...]] = {
    "airdrops": ("airdrop", "airdrops"), "staking": ("staking", "stake", "yield"), "trading": ("futures", "leverage", "long", "short", "scalp"),
    "ETFs": ("etf", "etfs"), "memecoins": ("meme", "memecoin", "memecoins"), "DeFi": ("defi", "dex", "liquidity"),
    "the Fed and rates": ("fed", "rates", "inflation", "cpi", "powell"), "altcoins": ("alts", "altcoin", "altcoins", "altseason"),
}
# Reviewed wording (owner can edit these here; tests check every one stays friendly, short and free of inactivity remarks)
TEMPLATES: dict[str, list[tuple[str, str]]] = {
    "coin": [
        ("coin_read", "{name}, you've talked about {topic} here before. What's your read on it right now?"),
        ("coin_watch", "Hey {name}, is {topic} still on your watchlist, or has something else caught your eye?"),
        ("coin_months", "{name}, quick one for you: where do you see {topic} heading over the next few months?"),
        ("coin_lately", "{name}, you've brought up {topic} here a few times. Anything you're paying attention to with it lately?"),
        ("coin_level", "{name}, is there a {topic} level you're watching at the moment?"),
        ("coin_add", "{name}, are you adding to {topic} at these prices, holding, or waiting it out?"),
        ("coin_case", "{name}, what would change your mind on {topic}, either way?"),
        ("coin_compare", "{name}, if you had to pick one: {topic} or BTC for the next quarter? Curious how you'd call it."),
    ],
    "topic": [
        ("topic_approach", "{name}, you've shared thoughts on {topic} here before. How are you approaching it these days?"),
        ("topic_take", "Hey {name}, what's your take on {topic} at the moment?"),
        ("topic_change", "{name}, has your view on {topic} changed this year?"),
        ("topic_mistake", "{name}, what's the most common mistake you see people make with {topic}?"),
        ("topic_tip", "{name}, one tip on {topic} you'd give someone just starting out?"),
        ("topic_next", "{name}, where do you think {topic} goes from here?"),
    ],
    "general": [
        ("gen_watch", "Hey {name}, what's one coin or market you're watching this week, and why?"),
        ("gen_bias", "{name}, quick question: are you more bullish or bearish on crypto for the rest of the month?"),
        ("gen_lesson", "{name}, what's the best trade or lesson you've had in markets this year?"),
        ("gen_tool", "{name}, what's one tool or indicator you couldn't trade without?"),
        ("gen_news", "{name}, what's the one headline this week you think actually matters for markets?"),
        ("gen_under", "{name}, what's a coin or stock you think most people are ignoring right now?"),
        ("gen_hold", "{name}, what's the one position you'd still hold if markets dropped 20% tomorrow?"),
        ("gen_follow", "{name}, who or what do you follow to stay on top of markets? Always looking for good sources."),
        ("gen_macro", "{name}, rates, ETFs or regulation: which one do you think moves crypto most this month?"),
        ("gen_plan", "{name}, are you mostly trading or mostly holding these days?"),
    ],
}

FOOTER = "<i>Prefer not to be tagged? Tap below or send /reconnect_off.</i>"
BUTTON = "🔕 Don't tag me"


# --- settings ---------------------------------------------------------------------------------------------------------------------


def mode(settings: Any) -> str:
    return str(getattr(settings, "kiwi_reconnect_mode", "off") or "off")


def settings_row(db: Session) -> KrSettings:
    s = db.get(KrSettings, 1)
    if s is None:
        s = KrSettings(id=1, state={})
        db.add(s)
        db.flush()
    return s


def tz(s: KrSettings) -> ZoneInfo:
    try:
        return ZoneInfo(s.timezone)
    except Exception:  # noqa: BLE001 - a bad setting falls back to Dubai
        return ZoneInfo("Asia/Dubai")


def parse_windows(text: str) -> list[tuple[time, time]]:
    """'11:00-14:00,18:00-22:00' -> [(11:00, 14:00), (18:00, 22:00)]; at most two, each a real interval. Raises ValueError."""
    out = []
    for part in [p.strip() for p in (text or "").split(",") if p.strip()]:
        m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", part)
        if not m:
            raise ValueError(f"window '{part}' must look like 11:00-14:00")
        a, b = time(int(m[1]), int(m[2])), time(int(m[3]), int(m[4]))
        if b <= a:
            raise ValueError(f"window '{part}' must end after it starts")
        out.append((a, b))
    if not 1 <= len(out) <= MAX_PER_DAY:
        raise ValueError("one or two windows")
    return out


def _aware(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def community_ids(db: Session) -> tuple[int | None, set[int]]:
    from app.workers import service as wk

    return wk.community_chat_id(db), wk.community_chat_ids(db)


# --- schedule ---------------------------------------------------------------------------------------------------------------------


def plan(db: Session, s: KrSettings, now: datetime, rng: random.Random | None = None) -> dict[str, Any]:
    """Today's slot times (owner's timezone): one random minute inside each window, chosen once per day and kept in kr_settings.state."""
    zone = tz(s)
    day = now.astimezone(zone).date().isoformat()
    st = dict(s.state or {})
    if st.get("day") != day:
        rng = rng or random.Random(secrets.randbits(64))
        slots = []
        for a, b in parse_windows(s.windows):
            start = datetime.combine(date.fromisoformat(day), a, zone)
            span = int((datetime.combine(date.fromisoformat(day), b, zone) - start).total_seconds() // 60)
            slots.append((start + timedelta(minutes=rng.randrange(max(1, span)))).astimezone(timezone.utc).isoformat())
        st = {"day": day, "slots": slots, "done": {}}
        s.state = st
        db.flush()
    return st


# --- eligibility ------------------------------------------------------------------------------------------------------------------


def _staff_and_banned(db: Session, chat_ids: set[int]) -> tuple[set[int], set[int]]:
    rows = db.execute(select(KrMemberStatus.user_id, KrMemberStatus.status).where(KrMemberStatus.chat_id.in_(chat_ids))).all()
    gone = {u for u, st in rows if st in GONE}
    staff = {u for u, st in rows if st in STAFF}
    struck = set(db.scalars(select(TgStrike.user_id).where(TgStrike.chat_id.in_(chat_ids), TgStrike.cleared.is_(False))))
    return staff, gone | struck


def candidates(db: Session, s: KrSettings, now: datetime, chat_ids: set[int]) -> list[dict[str, Any]]:
    """Everyone who may be tagged right now, with their message count and last message (no Telegram calls)."""
    if not chat_ids:
        return []
    quiet_since, too_old = now - timedelta(days=s.inactive_days), now - timedelta(days=s.max_inactive_days)
    rows = db.execute(
        select(TelegramMessage.author_id, func.count(TelegramMessage.id), func.max(TelegramMessage.sent_at), func.max(TelegramMessage.author_name))
        .where(TelegramMessage.chat_id.in_(chat_ids), TelegramMessage.author_id.is_not(None), TelegramMessage.author_is_bot.is_(False),
               TelegramMessage.author_id > 0)  # negative ids: the group or a channel posting as itself
        .group_by(TelegramMessage.author_id)).all()
    opted = set(db.scalars(select(KrOptOut.user_id).where(KrOptOut.active.is_(True))))
    recent = set(db.scalars(select(KrTag.user_id).where(KrTag.mode == "live", KrTag.status == "posted",
                                                        KrTag.picked_at >= now - timedelta(days=s.cooldown_days))))
    staff, banned = _staff_and_banned(db, chat_ids)
    out = []
    for uid, n, last, name in rows:
        last = _aware(last)
        if n < s.min_messages or last is None or last > quiet_since or last < too_old:
            continue
        if uid in opted or uid in recent or uid in staff or uid in banned:
            continue
        out.append({"user_id": int(uid), "messages": int(n), "last_at": last, "name": name or ""})
    return out


# --- the question -----------------------------------------------------------------------------------------------------------------


def interests(texts: list[str]) -> tuple[str, str]:
    """('coin', 'SOL') / ('topic', 'staking') / ('general', '') from the member's own public messages: the most mentioned coin (twice or
    more), else the most mentioned topic (twice or more)."""
    words = Counter(w for t in texts for w in re.findall(r"\$?[a-z][a-z0-9]+", (t or "").lower()))
    def best(table: dict[str, tuple[str, ...]]) -> tuple[str, int]:
        scores = {k: sum(words[a] + words["$" + a] for a in aliases) for k, aliases in table.items()}
        k = max(scores, key=lambda x: scores[x]) if scores else ""
        return k, scores.get(k, 0)
    coin, cn = best(COINS)
    if cn >= 2:
        return "coin", coin
    topic, tn = best(TOPICS)
    if tn >= 2:
        return "topic", topic
    return "general", ""


# a first word that is not a name ("Crypto King", "Mr Bean", "Ex Trader"): use the whole display name instead
NOT_A_NAME = {"crypto", "mr", "mr.", "mrs", "ms", "dr", "dr.", "sir", "the", "ex", "its", "it's", "im", "i'm", "official", "real", "just",
              "king", "queen", "big", "lil", "btc", "eth", "sol", "trader", "whale", "degen"}


def display_name(name: str) -> str:
    """What the tag shows: their first name when it looks like one (2+ letters, not a generic word; ALL CAPS softened), else their
    whole display name as they wrote it (symbols, fancy letters), else "there"."""
    full = " ".join((name or "").split())
    if not full:
        return "there"
    first = full.split()[0]
    letters = sum(ch.isalpha() for ch in first)
    if letters >= 2 and letters >= len(first) - 2 and first.lower() not in NOT_A_NAME:
        return first.capitalize() if first.isupper() and len(first) > 3 else first
    return full[:32]


def mention(user_id: int, name: str) -> str:
    return f'<a href="tg://user?id={int(user_id)}">{html.escape(display_name(name)[:32])}</a>'


def compose(db: Session, user_id: int, name: str, chat_ids: set[int], rng: random.Random) -> dict[str, Any]:
    texts = list(db.scalars(select(TelegramMessage.text).where(TelegramMessage.chat_id.in_(chat_ids), TelegramMessage.author_id == user_id)
                            .order_by(TelegramMessage.sent_at.desc()).limit(200)))
    kind, topic = interests(texts)
    # no wording used in the last RECENT drafts or tags (shadow drafts count: the owner reads them); "BTC or BTC" never asked
    recent = list(db.scalars(select(KrTag.template).order_by(KrTag.id.desc()).limit(RECENT)))
    fits = [t for t in TEMPLATES[kind] if not (t[0] == "coin_compare" and topic == "BTC")]
    options = [t for t in fits if t[0] not in recent] or [t for t in fits if t[0] not in recent[:3]] or fits
    key, words = rng.choice(options)
    line = words.format(name=mention(user_id, name), topic=html.escape(topic))
    return {"text": f"{line}\n\n{FOOTER}", "template": key, "topic": topic or "markets", "kind": kind}


def buttons(user_id: int) -> list[list[dict[str, str]]]:
    return [[{"text": BUTTON, "callback_data": f"{PREFIX}off:{int(user_id)}"}]]


# --- the job ----------------------------------------------------------------------------------------------------------------------


async def _status(client: Any, chat_id: int, user_id: int) -> str | None:
    try:
        m = await client.get_chat_member(chat_id, user_id)
    except Exception as exc:  # noqa: BLE001 - e.g. "user not found": treat as gone
        log.info("reconnect: getChatMember failed (%s)", type(exc).__name__)
        return "left"
    st = str((m or {}).get("status") or "")
    if st == "restricted" and not (m or {}).get("is_member", True):
        return "left"
    return st or None


def note_status(db: Session, chat_id: int, user_id: int, status: str, now: datetime) -> None:
    row = db.scalar(select(KrMemberStatus).where(KrMemberStatus.chat_id == chat_id, KrMemberStatus.user_id == user_id))
    if row is None:
        db.add(KrMemberStatus(chat_id=chat_id, user_id=user_id, status=status, seen_at=now))
    else:
        row.status, row.seen_at = status, now


async def run_slot(db: Session, settings: Any, s: KrSettings, client: Any, now: datetime, slot: str, rng: random.Random) -> dict[str, Any]:
    m = mode(settings)
    chat_id, chat_ids = community_ids(db)
    if chat_id is None:
        return {"slot": slot, "result": "no community group"}
    pool = candidates(db, s, now, chat_ids)
    eligible = len(pool)
    rng.shuffle(pool)
    for c in pool[:TRIES]:
        if client is not None:
            st = await _status(client, chat_id, c["user_id"])
            if st is not None and st not in ("member", "restricted"):
                note_status(db, chat_id, c["user_id"], st, now)  # left, removed or an admin: never again
                continue
        q = compose(db, c["user_id"], c["name"], chat_ids, rng)
        tag = KrTag(chat_id=chat_id, user_id=c["user_id"], user_name=c["name"][:128], slot=slot, mode=m, picked_at=now, text=q["text"],
                    topic=q["topic"][:64], template=q["template"], last_message_at=c["last_at"], status="drafted",
                    detail={"eligible": eligible, "earlier_messages": c["messages"], "kind": q["kind"]})
        if m == "live":
            if client is None:
                return {"slot": slot, "result": "no Telegram client"}
            try:
                sent = await client.send_message(chat_id, q["text"], buttons(c["user_id"]), html=True)
                tag.status, tag.message_id = "posted", int((sent or {}).get("message_id") or 0) or None
            except Exception as exc:  # noqa: BLE001 - never retried in a burst: the slot is spent
                tag.status, tag.detail = "failed", {**tag.detail, "error": type(exc).__name__}
        db.add(tag)
        db.flush()
        return {"slot": slot, "result": tag.status, "user_id": c["user_id"], "eligible": eligible}
    return {"slot": slot, "result": "none eligible", "eligible": eligible}


def evaluate(db: Session, s: KrSettings, now: datetime) -> int:
    """Update every tag younger than 7 days (and settle the ones that just turned 7 days old)."""
    n = 0
    for tag in db.scalars(select(KrTag).where(KrTag.settled_at.is_(None), KrTag.status.in_(("posted", "drafted")))):
        start = _aware(tag.picked_at)
        end = min(now, start + TRACK)  # type: ignore[operator]
        msgs = list(db.scalars(select(TelegramMessage).where(TelegramMessage.author_id == tag.user_id, TelegramMessage.sent_at > start,
                                                              TelegramMessage.sent_at <= end).order_by(TelegramMessage.sent_at)))
        group = [x for x in msgs if x.chat_id == tag.chat_id]
        tag.messages_7d = len(group)
        tag.replied_at = _aware(group[0].sent_at) if group else None
        tag.replied_to_tag = bool(tag.message_id) and any(x.reply_to_message_id == tag.message_id for x in group)
        tag.returned = len(group) >= s.return_messages
        if now >= start + TRACK:  # type: ignore[operator]
            tag.settled_at = now
        n += 1
    return n


async def tick(db: Session, settings: Any, client: Any, now: datetime, rng: random.Random | None = None) -> dict[str, Any]:
    if mode(settings) == "off":
        return {"mode": "off"}
    s = settings_row(db)
    out: dict[str, Any] = {"mode": mode(settings), "evaluated": evaluate(db, s, now), "slots": []}
    if s.paused:
        db.commit()
        return {**out, "paused": True}
    st = plan(db, s, now)
    done = dict(st.get("done") or {})
    rng = rng or random.Random(secrets.randbits(64))
    for i, at in enumerate(st["slots"][:MAX_PER_DAY]):
        key = f"{st['day']}#{i + 1}"
        if key in done or now < datetime.fromisoformat(at):
            continue
        if now - datetime.fromisoformat(at) > LATE:
            done[key] = "missed"
        else:
            r = await run_slot(db, settings, s, client, now, key, rng)
            done[key] = r["result"]
            out["slots"].append(r)
    s.state = {**st, "done": done}
    db.commit()
    return out


# --- opting out and membership (from the bot's update loop) -----------------------------------------------------------------------


def set_optout(db: Session, user_id: int, name: str | None, via: str, active: bool = True) -> KrOptOut:
    row = db.scalar(select(KrOptOut).where(KrOptOut.user_id == user_id))
    if row is None:
        row = KrOptOut(user_id=user_id, user_name=(name or "")[:128] or None, via=via, active=active)
        db.add(row)
    else:
        row.active, row.via = active, via
        if name:
            row.user_name = name[:128]
    if active:
        for tag in db.scalars(select(KrTag).where(KrTag.user_id == user_id, KrTag.settled_at.is_(None))):
            tag.opted_out = True
    db.flush()
    return row


def is_ours(text: str) -> bool:
    return (text or "").strip().split()[0].split("@")[0].lower() in COMMANDS if (text or "").strip() else False


async def handle_command(db: Session, client: Any, chat_id: int, user_id: int, text: str, group: bool, reply_to: int | None,
                         author: str | None) -> None:
    word = text.strip().split()[0].split("@")[0].lower()
    off = word == "/reconnect_off"
    set_optout(db, user_id, author, "command", active=off)
    db.commit()
    from app.config.settings import get_settings

    # QA 2026-12-08: say what is true now (Reconnect may be off) and call the bot what members see: the Price Chat bot, not "Kiwi"
    on = mode(get_settings()) == "live"
    msg = ("Done: the Price Chat bot won't tag you. Send /reconnect_on if you change your mind." if off
           else "Done: the Price Chat bot may tag you now and then with a question for the group. /reconnect_off stops it." if on
           else "Done: you can be tagged again if the Price Chat bot starts asking quiet members questions. /reconnect_off stops it.")
    await client.send_message(chat_id, msg, reply_to=reply_to if group else None, silent=True)


async def handle_callback(db: Session, client: Any, cq: dict[str, Any]) -> None:
    data = str(cq.get("data") or "")
    who = int(((cq.get("from") or {}).get("id")) or 0)
    try:
        target = int(data[len(PREFIX):].split(":")[1])
    except (IndexError, ValueError):
        await client.answer_callback(cq.get("id", ""), "This button has expired.")
        return
    if who != target:
        await client.answer_callback(cq.get("id", ""), "Only the person tagged can use this button.", alert=True)
        return
    name = " ".join(x for x in ((cq.get("from") or {}).get("first_name"), (cq.get("from") or {}).get("last_name")) if x)
    set_optout(db, who, name, "button")
    db.commit()
    await client.answer_callback(cq.get("id", ""), "Got it: you won't be tagged again. /reconnect_on undoes it.", alert=True)


def on_member_update(db: Session, update: dict[str, Any], chat_ids: set[int], now: datetime) -> bool:
    """chat_member update in the community group: remember who left, was removed or became an admin."""
    cm = update.get("chat_member") or {}
    chat_id = int((cm.get("chat") or {}).get("id") or 0)
    new = cm.get("new_chat_member") or {}
    uid = int((new.get("user") or {}).get("id") or 0)
    status = str(new.get("status") or "")
    if chat_id not in chat_ids or not uid or not status:
        return False
    if status == "restricted" and not new.get("is_member", True):
        status = "left"
    note_status(db, chat_id, uid, status, now)
    return True


# --- admin ------------------------------------------------------------------------------------------------------------------------


def stats(db: Session, now: datetime) -> dict[str, Any]:
    def block(m: str) -> dict[str, Any]:
        tags = list(db.scalars(select(KrTag).where(KrTag.mode == m, KrTag.status.in_(("posted", "drafted")))))
        settled = [t for t in tags if t.settled_at is not None]
        def pct(k: int, n: int) -> float | None:
            return round(100 * k / n, 1) if n else None
        return {"tags": len(tags), "settled": len(settled), "replied": sum(1 for t in settled if t.replied_at),
                "replied_to_tag": sum(1 for t in settled if t.replied_to_tag), "returned": sum(1 for t in settled if t.returned),
                "opted_out": sum(1 for t in tags if t.opted_out),
                "reply_rate": pct(sum(1 for t in settled if t.replied_at), len(settled)),
                "return_rate": pct(sum(1 for t in settled if t.returned), len(settled)),
                "messages_7d": sum(t.messages_7d for t in settled), "last_30d": sum(1 for t in tags if _aware(t.picked_at) >= now - timedelta(days=30))}  # type: ignore[operator]
    return {"live": block("live"), "shadow": block("shadow"),
            "optouts": int(db.scalar(select(func.count(KrOptOut.id)).where(KrOptOut.active.is_(True))) or 0)}


def tag_dict(t: KrTag) -> dict[str, Any]:
    return {"id": t.id, "user_id": t.user_id, "user_name": t.user_name, "slot": t.slot, "mode": t.mode, "status": t.status,
            "picked_at": _aware(t.picked_at).isoformat(), "message_id": t.message_id, "text": t.text, "topic": t.topic,  # type: ignore[union-attr]
            "template": t.template, "last_message_at": _aware(t.last_message_at).isoformat() if t.last_message_at else None,
            "replied_at": _aware(t.replied_at).isoformat() if t.replied_at else None, "replied_to_tag": t.replied_to_tag,
            "messages_7d": t.messages_7d, "returned": t.returned, "opted_out": t.opted_out, "settled": t.settled_at is not None,
            "detail": t.detail or {}}
