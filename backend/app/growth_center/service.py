"""Price Chat Growth Center: measurement, attribution and the one-time Telegram -> Passport nudge (owner-approved 2026-11-28).

Everything here reads data Price Chat already has, plus the first-party records in app/models/growth_center.py. Numbers are
kept apart where they mean different things: lifetime activity is never presented as retention, and each channel's
conversion is computed inside that channel (X clicks are never divided by YouTube views).
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.growth_center import rules
from app.models.growth_center import GcDaily, GcDigest, GcJoin, GcLink, GcNudge, GcSalt, GcSignup, GcVisit, GcVisitor
from app.models.members import LinkedIdentity, Member, Referral, ReputationEvent
from app.models.telegram import TelegramMessage, TelegramSource, TgStrike
from app.telegram import destinations

# ---------------------------------------------------------------- switches


def mode(settings: Any) -> str:
    return getattr(settings, "growth_center_mode", "off") or "off"


def on(settings: Any) -> bool:
    return mode(settings) == "on"


def sub(settings: Any, name: str) -> str:
    """growth_nudge_mode / growth_welcome_mode / growth_digest_mode; always 'off' while the Growth Center itself is off."""
    return (getattr(settings, f"growth_{name}_mode", "off") or "off") if on(settings) else "off"


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _day(d: datetime) -> str:
    return _aware(d).astimezone(timezone.utc).date().isoformat()  # type: ignore[union-attr]


# ---------------------------------------------------------------- the community group


def community(db: Session) -> tuple[int | None, set[int]]:
    """(current id, every id it has had) of @thepricechat, from telegram_sources by @username (ids change when Telegram upgrades a group)."""
    name = destinations.COMMUNITY.lstrip("@").lower()
    rows = db.scalars(select(TelegramSource).where(func.lower(TelegramSource.username) == name)
                      .order_by(TelegramSource.enabled.desc(), TelegramSource.id.desc())).all()
    current = next((r.chat_id for r in rows if r.enabled), rows[0].chat_id if rows else None)
    return current, {r.chat_id for r in rows}


def _is_community(db: Session, chat: dict[str, Any]) -> bool:
    cid, ids = community(db)
    if chat.get("id") in ids:
        return True
    return (chat.get("username") or "").lower() == destinations.COMMUNITY.lstrip("@").lower()


# ---------------------------------------------------------------- named invite links


def link_name(source: str, label: str = "") -> str:
    tail = re.sub(r"[^a-z0-9]+", "-", (label or "").lower()).strip("-") if source == "other" else ""
    return (rules.LINK_PREFIX + source + (f"-{tail}" if tail else ""))[:32]


def links(db: Session) -> list[GcLink]:
    return list(db.scalars(select(GcLink).order_by(GcLink.revoked_at.is_not(None), GcLink.id)))


def source_of_link(db: Session, name: str | None) -> str:
    if not name:
        return "unattributed"
    row = db.scalar(select(GcLink).where(GcLink.name == name))
    if row is not None:
        return row.source
    return "worker" if name.startswith("wk") else "other_link"


async def create_link(db: Session, client: Any, source: str, label: str, actor: str) -> GcLink:
    if source not in rules.SOURCES:
        raise ValueError("Unknown source.")
    name = link_name(source, label)
    live = db.scalar(select(GcLink).where(GcLink.name == name, GcLink.revoked_at.is_(None)))
    if live is not None:
        return live  # one live link per source: the same link is shown again
    url = await client.create_invite_link(destinations.COMMUNITY, name)
    old = db.scalar(select(GcLink).where(GcLink.name == name))
    if old is not None:  # a revoked link of the same name: reuse the row, keep its history of joins (they're by name)
        old.url, old.revoked_at, old.created_by = url, None, actor
        row = old
    else:
        row = GcLink(source=source, label=(label or rules.SOURCES[source][0])[:64], name=name, url=url, chat=destinations.COMMUNITY,
                     created_by=actor[:64])
        db.add(row)
    db.commit()
    return row


async def revoke_link(db: Session, client: Any, link_id: int) -> GcLink:
    row = db.get(GcLink, link_id)
    if row is None:
        raise ValueError("No such link.")
    if row.revoked_at is None:
        await client.revoke_invite_link(row.chat, row.url)
        row.revoked_at = utcnow()
        db.commit()
    return row


def website_link(db: Session) -> str | None:
    """The named link for the website's Telegram buttons, when the Growth Center made one."""
    return db.scalar(select(GcLink.url).where(GcLink.source == "website", GcLink.revoked_at.is_(None)).order_by(GcLink.id.desc()).limit(1))


# ---------------------------------------------------------------- joins and leaves


def record_update(db: Session, update: dict[str, Any]) -> int:
    """Joins and leaves of the community group from one Telegram update (chat_member, or the service messages). Idempotent."""
    n = 0
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if msg and _is_community(db, chat):
        at = datetime.fromtimestamp(int(msg.get("date") or 0), tz=timezone.utc)
        for u in msg.get("new_chat_members") or []:
            n += _add(db, f"m:{chat.get('id')}:{msg.get('message_id')}:{u.get('id')}", u, int(chat.get("id") or 0), "join", at, None)
        left = msg.get("left_chat_member")
        if left:
            n += _add(db, f"l:{chat.get('id')}:{msg.get('message_id')}", left, int(chat.get("id") or 0), "leave", at, None)
    cm = update.get("chat_member")
    if cm and _is_community(db, cm.get("chat") or {}):
        new, old = cm.get("new_chat_member") or {}, cm.get("old_chat_member") or {}
        at = datetime.fromtimestamp(int(cm.get("date") or 0), tz=timezone.utc)
        inside = ("member", "administrator", "creator", "restricted")
        joined = new.get("status") in inside and old.get("status") in ("left", "kicked", None)
        gone = new.get("status") in ("left", "kicked") and old.get("status") in inside
        if joined or gone:
            name = (cm.get("invite_link") or {}).get("name") if joined else None
            n += _add(db, f"c:{update.get('update_id')}", new.get("user") or {}, int((cm.get("chat") or {}).get("id") or 0),
                      "join" if joined else "leave", at, name)
    return n


def _add(db: Session, key: str, user: dict[str, Any], chat_id: int, kind: str, at: datetime, name: str | None) -> int:
    uid = user.get("id")
    if not isinstance(uid, int) or db.scalar(select(GcJoin.id).where(GcJoin.event_key == key[:80])):
        return 0
    # Telegram sends both a service message and a chat_member update for the same join: keep one, preferring the one with the link
    twin = db.scalar(select(GcJoin).where(GcJoin.tg_user_id == uid, GcJoin.kind == kind,
                                          GcJoin.joined_at.between(at - timedelta(minutes=2), at + timedelta(minutes=2))))
    if twin is not None:
        if name and not twin.link_name:
            twin.link_name, twin.source = name, source_of_link(db, name)
        return 0
    db.add(GcJoin(event_key=key[:80], tg_user_id=uid, chat_id=chat_id, kind=kind, joined_at=at, link_name=name,
                  source=source_of_link(db, name) if kind == "join" else "", is_bot=bool(user.get("is_bot"))))
    db.flush()
    return 1


# ---------------------------------------------------------------- first-party website analytics


def classify(referrer: str, utm_source: str, src: str, own_host: str | tuple[str, ...]) -> str:
    for v in (src, utm_source):
        v = re.sub(r"[^a-z0-9_-]+", "", (v or "").lower())[:24]
        if v:
            return v
    host = (urlparse(referrer).hostname or "").lower() if referrer else ""
    own = (own_host,) if isinstance(own_host, str) else own_host
    if not host or any(o and host.removeprefix("www.").endswith(o) for o in own):
        return "direct"
    for needles, source in rules.REFERRER_SOURCES:
        if any(n in host for n in needles):
            return source
    return "other_site"


def clean_path(path: str) -> str:
    p = (path or "/").split("?")[0].split("#")[0][: rules.VISIT_PATH_MAX] or "/"
    p = re.sub(r"^/u/[^/]+", "/u/:member", p)
    p = re.sub(r"/\d+(?=/|$)", "/:id", p)
    return p if p.startswith("/") else "/" + p


def _salt(db: Session, day: str) -> str:
    row = db.scalar(select(GcSalt).where(GcSalt.day == day))
    if row is None:
        row = GcSalt(day=day, salt=secrets.token_hex(32))
        try:
            with db.begin_nested():
                db.add(row)
        except IntegrityError:
            row = db.scalar(select(GcSalt).where(GcSalt.day == day))
    return row.salt  # type: ignore[union-attr]


def is_bot_agent(ua: str) -> bool:
    u = (ua or "").lower()
    return not u or any(b in u for b in rules.BOT_UA)


def record_visit(db: Session, *, path: str, referrer: str, utm_source: str = "", utm_campaign: str = "", src: str = "",
                 ua: str = "", ip: str = "", own_host: str | tuple[str, ...] = "", member: Member | None = None, now: datetime | None = None) -> bool:
    """One page view. The visitor key is sha256(today's random salt + IP + browser), cut short; the IP is never stored, and the
    salt is deleted after a day, so a key can't be traced back or matched across days."""
    if is_bot_agent(ua):
        return False
    now = now or utcnow()
    day = _day(now)
    source = classify(referrer, utm_source, src, own_host)
    campaign = re.sub(r"[^A-Za-z0-9_.-]+", "", utm_campaign or "")[:40]
    p = clean_path(path)
    vkey = hashlib.sha256(f"{_salt(db, day)}|{ip}|{ua}".encode()).hexdigest()[:24]
    first = False
    seen = db.scalar(select(GcVisitor).where(GcVisitor.day == day, GcVisitor.vkey == vkey))
    if seen is None:
        try:
            with db.begin_nested():
                db.add(GcVisitor(day=day, vkey=vkey, source=source))
            first = True
        except IntegrityError:
            seen = db.scalar(select(GcVisitor).where(GcVisitor.day == day, GcVisitor.vkey == vkey))
    if seen is not None and source == "direct":
        source = seen.source  # an internal click keeps the visitor's first source that day
    row = db.scalar(select(GcVisit).where(GcVisit.day == day, GcVisit.path == p, GcVisit.source == source, GcVisit.campaign == campaign))
    if row is None:
        row = GcVisit(day=day, path=p, source=source, campaign=campaign, views=0, visitors=0)
        db.add(row)
    row.views += 1
    row.visitors += int(first)
    if member is not None and _aware(member.created_at) and now - _aware(member.created_at) <= rules.SIGNUP_WINDOW:  # type: ignore[operator]
        first_source = seen.source if seen is not None else source
        if not db.scalar(select(GcSignup.id).where(GcSignup.member_id == member.id)):
            db.add(GcSignup(member_id=member.id, source=first_source, campaign=campaign))
    db.commit()
    return True


def forget_old_visitors(db: Session, now: datetime) -> int:
    keep = _day(now - rules.VISITOR_KEEP)
    n = db.execute(delete(GcVisitor).where(GcVisitor.day < keep)).rowcount or 0
    db.execute(delete(GcSalt).where(GcSalt.day < keep))
    db.commit()
    return int(n)


# ---------------------------------------------------------------- people and their Telegram activity


def _linked_tg(db: Session) -> dict[int, int]:
    """Telegram user id -> member id, for linked (active) Telegram identities."""
    out: dict[int, int] = {}
    for uid, mid in db.execute(select(LinkedIdentity.platform_user_id, LinkedIdentity.member_id).where(
            LinkedIdentity.platform == "telegram", LinkedIdentity.status == "active")):
        if str(uid).lstrip("-").isdigit():
            out[int(uid)] = mid
    return out


def _meaningful(text: str | None, media: str | None, forward: str | None) -> bool:
    if forward:
        return False
    t = (text or "").strip()
    if t.startswith("/"):
        return False
    return len(t) >= rules.MEANINGFUL_MIN_CHARS or bool(media)


def activity(db: Session, since: datetime | None = None) -> tuple[dict[int, set[str]], dict[int, str]]:
    """(author -> days they posted, author -> first day they ever posted) in the community group, people only."""
    _, ids = community(db)
    if not ids:
        return {}, {}
    days: dict[int, set[str]] = defaultdict(set)
    first: dict[int, str] = {}
    q = select(TelegramMessage.author_id, func.date(TelegramMessage.sent_at)).where(
        TelegramMessage.chat_id.in_(ids), TelegramMessage.author_is_bot.is_(False), TelegramMessage.author_id.is_not(None)).distinct()
    for a, d in db.execute(q):
        days[a].add(str(d))
    for a, ds in days.items():
        first[a] = min(ds)
    if since is not None:
        cut = _day(since)
        days = defaultdict(set, {a: {d for d in ds if d >= cut} for a, ds in days.items()})
    return days, first


# ---------------------------------------------------------------- the one-time Telegram -> Passport nudge


def _struck(db: Session, uid: int, now: datetime) -> bool:
    return bool(db.scalar(select(TgStrike.id).where(TgStrike.user_id == uid, TgStrike.cleared.is_(False), TgStrike.created_at >= now - rules.STRIKE_QUIET).limit(1)))


def candidates(db: Session, now: datetime, admins: set[int] | None = None, recent_only: bool = True) -> list[dict[str, Any]]:
    """Unlinked people active on NUDGE_MIN_DAYS+ days in the last NUDGE_WINDOW who were never nudged. recent_only: only those
    whose latest message is fresh enough to reply to (what the sender uses); the dashboard shows everyone eligible."""
    cid, ids = community(db)
    if not ids:
        return []
    linked = _linked_tg(db)
    done = set(db.scalars(select(GcNudge.tg_user_id).where(GcNudge.kind == "passport", GcNudge.status != "dry")))  # dry never uses up the one time
    days_back = rules.NUDGE_WINDOW.days - 1  # today and the 13 days before it: never "15 days in the last two weeks"
    since = (now - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = db.execute(select(TelegramMessage.author_id, TelegramMessage.author_name, TelegramMessage.sent_at, TelegramMessage.text,
                             TelegramMessage.media_type, TelegramMessage.forward_from, TelegramMessage.message_id, TelegramMessage.chat_id)
                      .where(TelegramMessage.chat_id.in_(ids), TelegramMessage.author_is_bot.is_(False), TelegramMessage.sent_at >= since)
                      .order_by(TelegramMessage.sent_at)).all()
    per: dict[int, dict[str, Any]] = {}
    for a, name, at, text, media, fwd, mid, chat in rows:
        if a is None or a in linked or a in done or (admins and a in admins):
            continue
        p = per.setdefault(a, {"tg_user_id": a, "name": (name or "").split(" ")[0][:40], "days": set(), "last_at": None, "last_id": None,
                               "chat_id": chat})
        if _meaningful(text, media, fwd):
            p["days"].add(_day(at))
        p["last_at"], p["last_id"], p["chat_id"] = _aware(at), mid, chat
    out = []
    for p in per.values():
        if len(p["days"]) < rules.NUDGE_MIN_DAYS or _struck(db, p["tg_user_id"], now):
            continue
        if recent_only and (p["last_at"] is None or now - p["last_at"] > rules.NUDGE_REPLY_WITHIN or p["chat_id"] != cid):
            continue
        p["active_days"] = len(p.pop("days"))
        p["pending_predictor_xp"] = _pending_predictor_xp(db, p["tg_user_id"])
        out.append(p)
    out.sort(key=lambda p: (-p["active_days"], p["last_at"] or now))
    return out


def _pending_predictor_xp(db: Session, uid: int) -> int:
    """Real pending XP only: Predictor XP from Price Chat Predictions calls (it waits for a Passport). Telegram messages earn XP only
    after linking (app/members/verified.py), so nothing is promised for them."""
    try:
        from app.predictions.service import pending_xp

        return int(pending_xp(db, f"tg:{uid}") or 0)
    except Exception:  # noqa: BLE001 - Predictions off or not installed: nothing pending
        return 0


def welcome_candidates(db: Session, now: datetime, admins: set[int] | None = None) -> list[dict[str, Any]]:
    """People whose very first message in the group arrived in the last WELCOME_MAX_AGE, never welcomed."""
    cid, ids = community(db)
    if not ids:
        return []
    done = set(db.scalars(select(GcNudge.tg_user_id).where(GcNudge.kind == "welcome", GcNudge.status != "dry")))
    recent = db.execute(select(TelegramMessage.author_id, func.min(TelegramMessage.sent_at), TelegramMessage.author_name)
                        .where(TelegramMessage.chat_id == cid, TelegramMessage.author_is_bot.is_(False),
                               TelegramMessage.sent_at >= now - rules.WELCOME_MAX_AGE).group_by(TelegramMessage.author_id)).all()
    out = []
    for a, at, name in recent:
        if a is None or a in done or (admins and a in admins) or _struck(db, a, now):
            continue
        earlier = db.scalar(select(TelegramMessage.id).where(TelegramMessage.chat_id.in_(ids), TelegramMessage.author_id == a,
                                                             TelegramMessage.sent_at < at).limit(1))
        if earlier:
            continue
        mid = db.scalar(select(TelegramMessage.message_id).where(TelegramMessage.chat_id == cid, TelegramMessage.author_id == a,
                                                                 TelegramMessage.sent_at == at).limit(1))
        out.append({"tg_user_id": a, "name": (name or "").split(" ")[0][:40], "last_id": mid, "chat_id": cid, "at": _aware(at)})
    return out


def room(db: Session, now: datetime) -> int:
    """How many more bot replies (nudges and welcomes together) the group may get right now."""
    sent = select(func.count(GcNudge.id)).where(GcNudge.status == "sent")
    hour = db.scalar(sent.where(GcNudge.sent_at >= now - timedelta(hours=1))) or 0
    day = db.scalar(sent.where(GcNudge.sent_at >= now - timedelta(days=1))) or 0
    return max(0, min(rules.NUDGE_PER_HOUR - hour, rules.NUDGE_PER_DAY - day))


def logged_dry(db: Session, kind: str, uid: int) -> bool:
    return bool(db.scalar(select(GcNudge.id).where(GcNudge.kind == kind, GcNudge.tg_user_id == uid, GcNudge.status == "dry")))


def new_nudge(db: Session, kind: str, c: dict[str, Any], status: str, now: datetime) -> GcNudge:
    """The nudge (or welcome) row. A person decided in dry mode keeps that row: going live turns it into the real one."""
    old = db.scalar(select(GcNudge).where(GcNudge.kind == kind, GcNudge.tg_user_id == c["tg_user_id"], GcNudge.status == "dry"))
    if old is not None:
        old.status, old.sent_at, old.chat_id, old.reply_to = status, now, c["chat_id"], c.get("last_id")
        old.details = {k: c[k] for k in ("active_days", "pending_predictor_xp") if k in c}
        db.flush()
        return old
    row = GcNudge(kind=kind, tg_user_id=c["tg_user_id"], first_name=c.get("name") or "", chat_id=c["chat_id"], reply_to=c.get("last_id"),
                  status=status, sent_at=now, token=secrets.token_urlsafe(12)[:16],
                  details={k: c[k] for k in ("active_days", "pending_predictor_xp") if k in c})
    db.add(row)
    db.flush()
    return row


def click(db: Session, token: str, now: datetime | None = None) -> GcNudge | None:
    row = db.scalar(select(GcNudge).where(GcNudge.token == token[:24]))
    if row is not None and row.clicked_at is None:
        row.clicked_at = now or utcnow()
        db.commit()
    return row


def on_telegram_linked(db: Session, member: Member, tg_user_id: int) -> None:
    """A Telegram account was linked to a Passport: the nudge (or welcome) sent to it converted."""
    now = utcnow()
    for row in db.scalars(select(GcNudge).where(GcNudge.tg_user_id == tg_user_id, GcNudge.converted_at.is_(None))):
        row.converted_member_id, row.converted_at = member.id, now


# ---------------------------------------------------------------- the daily numbers


def _days(end: date, n: int) -> list[str]:
    return [(end - timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]


def rollup(db: Session, now: datetime, days: int = 65) -> int:
    """Recompute the last `days` days of gc_daily (two 30-day periods and a margin, so comparisons are real) from the source tables. Idempotent; cheap enough to run hourly."""
    end = now.astimezone(timezone.utc).date()
    span = _days(end, days)
    start = span[0]
    vals: dict[tuple[str, str, str], float] = defaultdict(float)
    linked = _linked_tg(db)
    # Telegram
    tg_days, first = activity(db)
    people: dict[str, set[str]] = defaultdict(set)
    for a, ds in tg_days.items():
        key = f"m:{linked[a]}" if a in linked else f"t:{a}"
        for d in ds:
            if d >= start:
                vals[(d, "tg_posters", "")] += 1
                people[d].add(key)
                vals[(d, "active_tg", "")] += 0  # placeholder so the series exists
    for a, d in first.items():
        if d >= start:
            vals[(d, "tg_new_posters", "")] += 1
    # Passport activity (any XP event the member caused), new Passports, Telegram links
    for mid, d in db.execute(select(ReputationEvent.member_id, ReputationEvent.day).where(
            ReputationEvent.day >= start, ReputationEvent.reversed_at.is_(None), ReputationEvent.reverses_id.is_(None)).distinct()):
        people[str(d)].add(f"m:{mid}")
        vals[(str(d), "active_passport", "")] += 1
    for (created,) in db.execute(select(Member.created_at).where(Member.created_at >= datetime.fromisoformat(start))):
        vals[(_day(created), "passports_new", "")] += 1
    for (created,) in db.execute(select(LinkedIdentity.created_at).where(LinkedIdentity.platform == "telegram",
                                                                         LinkedIdentity.created_at >= datetime.fromisoformat(start))):
        vals[(_day(created), "tg_linked_new", "")] += 1
    # Predictions
    try:
        from app.models.predictions import PredVote

        for key, at in db.execute(select(PredVote.voter_key, PredVote.voted_at).where(PredVote.voted_at >= datetime.fromisoformat(start),
                                                                                      PredVote.status == "counted")):
            d = _day(at)
            vals[(d, "pred_votes", "")] += 1
            if key.startswith("member:"):
                people[d].add(f"m:{key.split(':', 1)[1]}")
            elif key.startswith("tg:"):
                uid = int(key.split(":", 1)[1])
                people[d].add(f"m:{linked[uid]}" if uid in linked else f"t:{uid}")
        voters: dict[str, set[str]] = defaultdict(set)
        for key, at in db.execute(select(PredVote.voter_key, PredVote.voted_at).where(PredVote.voted_at >= datetime.fromisoformat(start))):
            voters[_day(at)].add(key)
        for d, s in voters.items():
            vals[(d, "pred_voters", "")] = len(s)
    except Exception:  # noqa: BLE001 - no Predictions tables: nothing to count
        pass
    for d, s in people.items():
        if d >= start:
            vals[(d, "active", "")] = len(s)
    # joins and leaves
    for kind, at, source, is_bot in db.execute(select(GcJoin.kind, GcJoin.joined_at, GcJoin.source, GcJoin.is_bot).where(
            GcJoin.joined_at >= datetime.fromisoformat(start))):
        if is_bot:
            continue
        d = _day(at)
        vals[(d, "joins" if kind == "join" else "leaves", "")] += 1
        if kind == "join":
            vals[(d, "joins_by_source", source)] += 1
    # referrals
    for created, qualified in db.execute(select(Referral.created_at, Referral.qualified_at).where(
            Referral.created_at >= datetime.fromisoformat(start))):
        vals[(_day(created), "referrals_joined", "")] += 1
        if qualified:
            vals[(_day(qualified), "referrals_qualified", "")] += 1
    # website
    for d, source, views, visitors in db.execute(select(GcVisit.day, GcVisit.source, func.sum(GcVisit.views), func.sum(GcVisit.visitors))
                                                 .where(GcVisit.day >= start).group_by(GcVisit.day, GcVisit.source)):
        vals[(d, "site_views", "")] += views or 0
        vals[(d, "site_visitors", "")] += visitors or 0
        vals[(d, "site_visitors_by_source", source)] += visitors or 0
    for created, source in db.execute(select(GcSignup.created_at, GcSignup.source).where(GcSignup.created_at >= datetime.fromisoformat(start))):
        vals[(_day(created), "signups_by_source", source)] += 1
    # nudges and welcomes
    for kind, status, sent, clicked, converted in db.execute(select(GcNudge.kind, GcNudge.status, GcNudge.sent_at, GcNudge.clicked_at,
                                                                     GcNudge.converted_at).where(GcNudge.sent_at >= datetime.fromisoformat(start))):
        d = _day(sent)
        vals[(d, f"{kind}_{status}", "")] += 1
        if clicked:
            vals[(d, f"{kind}_clicked", "")] += 1
        if converted:
            vals[(d, f"{kind}_converted", "")] += 1
    _social(db, start, vals)
    # write
    db.execute(delete(GcDaily).where(GcDaily.day >= start))
    for (d, metric, key), v in vals.items():
        if d >= start and metric != "active_tg":
            db.add(GcDaily(day=d, metric=metric, key=key[:32], value=float(v)))
    db.commit()
    return len(vals)


def _social(db: Session, start: str, vals: dict[tuple[str, str, str], float]) -> None:
    """X (own posts, by the day they were posted, X's own counts), YouTube (view growth per day) and audience sizes."""
    from app.models.content_items import ContentItemMetric
    from app.models.social import SocialPost
    from app.models.social_intel import GrowthSnapshot, SocialPostMetric

    latest = (select(SocialPostMetric.post_id, func.max(SocialPostMetric.impressions).label("imp"), func.max(SocialPostMetric.profile_visits).label("pv"),
                     func.max(SocialPostMetric.url_clicks).label("uc")).group_by(SocialPostMetric.post_id).subquery())
    for posted, imp, pv, uc in db.execute(select(SocialPost.posted_at, latest.c.imp, latest.c.pv, latest.c.uc).join(latest, latest.c.post_id == SocialPost.id)
                                          .where(SocialPost.is_own.is_(True), SocialPost.posted_at >= datetime.fromisoformat(start))):
        if posted is None:
            continue
        d = _day(posted)
        vals[(d, "x_posts", "")] += 1
        vals[(d, "x_impressions", "")] += imp or 0
        vals[(d, "x_profile_visits", "")] += pv or 0
        vals[(d, "x_link_clicks", "")] += uc or 0
    per_item: dict[int, list[tuple[str, int]]] = defaultdict(list)
    since = datetime.fromisoformat(start) - timedelta(days=1)
    for item, at, views in db.execute(select(ContentItemMetric.item_id, ContentItemMetric.captured_at, ContentItemMetric.views)
                                      .where(ContentItemMetric.captured_at >= since).order_by(ContentItemMetric.captured_at)):
        per_item[item].append((_day(at), int(views or 0)))
    for series in per_item.values():
        last_by_day: dict[str, int] = {}
        for d, v in series:
            last_by_day[d] = max(v, last_by_day.get(d, 0))
        ordered = sorted(last_by_day.items())
        for (d0, v0), (d1, v1) in zip(ordered, ordered[1:]):
            if d1 >= start and v1 >= v0:
                vals[(d1, "yt_views", "")] += v1 - v0
    for kind, metric in (("x_account", "x_followers"), ("youtube_channel", "yt_subscribers")):
        for d, v in db.execute(select(func.date(GrowthSnapshot.taken_at), func.max(GrowthSnapshot.followers)).where(
                GrowthSnapshot.kind == kind, GrowthSnapshot.taken_at >= datetime.fromisoformat(start)).group_by(func.date(GrowthSnapshot.taken_at))):
            vals[(str(d), metric, "")] = float(v or 0)
    cid, _ = community(db)
    if cid is not None:
        for d, v in db.execute(select(func.date(GrowthSnapshot.taken_at), func.max(GrowthSnapshot.members)).where(
                GrowthSnapshot.kind == "telegram_chat", GrowthSnapshot.subject == str(cid),
                GrowthSnapshot.taken_at >= datetime.fromisoformat(start)).group_by(func.date(GrowthSnapshot.taken_at))):
            vals[(str(d), "tg_members", "")] = float(v or 0)


def series(db: Session, metric: str, days: list[str], key: str | None = "") -> list[float]:
    q = select(GcDaily.day, func.sum(GcDaily.value)).where(GcDaily.metric == metric, GcDaily.day >= days[0], GcDaily.day <= days[-1])
    if key is not None:
        q = q.where(GcDaily.key == key)
    got = dict(db.execute(q.group_by(GcDaily.day)).all())
    return [float(got.get(d, 0)) for d in days]


def by_key(db: Session, metric: str, days: list[str]) -> dict[str, float]:
    return {k: float(v) for k, v in db.execute(select(GcDaily.key, func.sum(GcDaily.value)).where(
        GcDaily.metric == metric, GcDaily.day >= days[0], GcDaily.day <= days[-1]).group_by(GcDaily.key))}


def _last(xs: list[float]) -> float | None:
    vals = [x for x in xs if x]
    return vals[-1] if vals else None


def _rate(a: float, b: float) -> float | None:
    return round(100 * a / b, 1) if b else None


# ---------------------------------------------------------------- retention (kept apart from lifetime activity)


def retention(db: Session, now: datetime, weeks: int = 8) -> dict[str, Any]:
    days, first = activity(db)
    today = now.astimezone(timezone.utc).date()
    complete_until = (today - timedelta(days=8)).isoformat()  # a first day this old has had all 7 following days
    cohorts: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])  # people, next day, within 7, within 30
    for a, f in first.items():
        fd = date.fromisoformat(f)
        wk = (fd - timedelta(days=fd.weekday())).isoformat()
        later = [date.fromisoformat(d) for d in days[a] if d > f]
        c = cohorts[wk]
        c[0] += 1
        c[1] += any(x == fd + timedelta(days=1) for x in later)
        c[2] += any(x <= fd + timedelta(days=7) for x in later)
        c[3] += any(x <= fd + timedelta(days=30) for x in later)
    rows = []
    for wk in sorted(cohorts)[-weeks:]:
        n, d1, d7, d30 = cohorts[wk]
        wk_end = (date.fromisoformat(wk) + timedelta(days=6)).isoformat()
        rows.append({"week": wk, "people": n, "d1": _rate(d1, n) if wk_end <= (today - timedelta(days=2)).isoformat() else None,
                     "d7": _rate(d7, n) if wk_end <= complete_until else None,
                     "d30": _rate(d30, n) if wk_end <= (today - timedelta(days=31)).isoformat() else None})
    # the headline 7-day return: first posts in the 28 days before the window became complete
    lo = (today - timedelta(days=35)).isoformat()
    base = [a for a, f in first.items() if lo <= f <= complete_until]
    back = [a for a in base if any(first[a] < d <= (date.fromisoformat(first[a]) + timedelta(days=7)).isoformat() for d in days[a])]
    return {"cohorts": rows, "d7": _rate(len(back), len(base)), "d7_people": len(base), "d7_from": lo, "d7_to": complete_until}


def lifetime(db: Session) -> dict[str, Any]:
    days, _ = activity(db)
    one = sum(1 for ds in days.values() if len(ds) == 1)
    return {"posters": len(days), "one_day": one, "one_day_share": _rate(one, len(days))}


# ---------------------------------------------------------------- the Telegram -> Passport conversion (the priority)


def tg_to_passport(db: Session, now: datetime, period_days: int, admins: set[int] | None = None) -> dict[str, Any]:
    days, _ = activity(db, now - timedelta(days=period_days))
    active = {a for a, ds in days.items() if ds}
    linked = _linked_tg(db)
    with_passport = active & set(linked)
    eligible = candidates(db, now, admins, recent_only=False)
    since = now - timedelta(days=period_days)
    n = db.execute(select(GcNudge.status, GcNudge.clicked_at, GcNudge.converted_at).where(GcNudge.kind == "passport", GcNudge.sent_at >= since)).all()
    sent = [r for r in n if r[0] == "sent"]
    return {
        "active": len(active), "linked": len(with_passport), "rate": _rate(len(with_passport), len(active)),
        "eligible": len(eligible), "eligible_sample": [{"name": c["name"] if any(ch.isalnum() for ch in c["name"]) else "", "active_days": c["active_days"], "pending_predictor_xp": c["pending_predictor_xp"]}
                                                       for c in eligible[:8]],
        "nudged": len(sent), "dry": sum(1 for r in n if r[0] == "dry"), "clicked": sum(1 for r in sent if r[1]),
        "converted": sum(1 for r in sent if r[2]), "click_rate": _rate(sum(1 for r in sent if r[1]), len(sent)),
        "convert_rate": _rate(sum(1 for r in sent if r[2]), len(sent)),
        "linked_new": int(sum(series(db, "tg_linked_new", _days(now.date() - timedelta(days=1), period_days)))),
    }


# ---------------------------------------------------------------- the dashboard


def overview(db: Session, settings: Any, now: datetime, period_days: int = 30, admins: set[int] | None = None) -> dict[str, Any]:
    yesterday = now.astimezone(timezone.utc).date() - timedelta(days=1)  # today is never complete: periods end yesterday
    span = _days(yesterday, period_days)
    prev = _days(date.fromisoformat(span[0]) - timedelta(days=1), period_days)
    covered = db.scalar(select(func.min(GcDaily.day)).where(GcDaily.metric == "active"))
    has_prev = bool(covered and covered <= prev[0])
    s = lambda m, k="": series(db, m, span, k)  # noqa: E731
    ps = lambda m, k="": series(db, m, prev, k)  # noqa: E731
    active = s("active")
    measured_from = db.scalar(select(func.min(GcJoin.joined_at)))
    site_from = db.scalar(select(func.min(GcVisit.day)))
    joins_by = by_key(db, "joins_by_source", span)
    link_rows = []
    for ln in links(db):
        joined = db.scalars(select(GcJoin.tg_user_id).where(GcJoin.link_name == ln.name, GcJoin.kind == "join", GcJoin.is_bot.is_(False))).all()
        ids = set(joined)
        _, cids = community(db)
        posted = {a for (a,) in db.execute(select(TelegramMessage.author_id).where(TelegramMessage.author_id.in_(ids),
                                                                                   TelegramMessage.chat_id.in_(cids)).distinct())} if ids else set()
        lk = set(_linked_tg(db)) & ids
        link_rows.append({"id": ln.id, "source": ln.source, "label": ln.label, "name": ln.name, "url": ln.url, "where": rules.SOURCES.get(ln.source, ("", ""))[1],
                          "revoked": ln.revoked_at is not None, "joins": len(ids), "posted": len(posted), "passport": len(lk),
                          "created_at": _aware(ln.created_at).isoformat() if ln.created_at else None})  # type: ignore[union-attr]
    x_imp, x_pv, x_uc = sum(s("x_impressions")), sum(s("x_profile_visits")), sum(s("x_link_clicks"))
    site_vis = sum(s("site_visitors"))
    signups = by_key(db, "signups_by_source", span)
    joins_total, joins_prev = sum(s("joins")), sum(ps("joins"))
    return {
        "mode": mode(settings), "nudge_mode": sub(settings, "nudge"), "welcome_mode": sub(settings, "welcome"), "digest_mode": sub(settings, "digest"),
        "period": period_days, "days": span, "definitions": rules.DEFINITIONS,
        "tiles": {
            "active_avg": round(sum(active) / len(active), 1) if active else 0,
            "active_prev_avg": round(sum(ps("active")) / period_days, 1) if has_prev else None,
            "passports_new": int(sum(s("passports_new"))), "passports_new_prev": int(sum(ps("passports_new"))) if has_prev else None,
            "tg_linked": int(sum(s("tg_linked_new"))),
            "joins": int(joins_total), "joins_prev": int(joins_prev) if has_prev else None, "leaves": int(sum(s("leaves"))),
            "tg_new_posters": int(sum(s("tg_new_posters"))), "referrals_joined": int(sum(s("referrals_joined"))),
            "referrals_qualified": int(sum(s("referrals_qualified"))),
            "pred_voters_avg": round(sum(s("pred_voters")) / period_days, 1), "pred_votes": int(sum(s("pred_votes"))),
            "site_visitors": int(site_vis),
        },
        "series": {"active": active, "tg_posters": s("tg_posters"), "tg_new_posters": s("tg_new_posters"), "active_passport": s("active_passport"),
                   "pred_voters": s("pred_voters"), "joins": s("joins"), "leaves": s("leaves"), "site_visitors": s("site_visitors")},
        "tg_to_passport": tg_to_passport(db, now, period_days, admins),
        "retention": retention(db, now), "lifetime": lifetime(db),
        "community_funnel": {
            "measured_from": _aware(measured_from).isoformat() if measured_from else None,  # type: ignore[union-attr]
            "joined": int(joins_total), "first_post": int(sum(s("tg_new_posters"))), "linked": int(sum(s("tg_linked_new"))),
        },
        "channels": {
            "x": {"impressions": int(x_imp), "profile_visits": int(x_pv), "link_clicks": int(x_uc), "posts": int(sum(s("x_posts"))),
                  "visit_rate": _rate(x_pv, x_imp), "click_rate": _rate(x_uc, x_imp), "followers": _last(s("x_followers")),
                  "followers_start": next((v for v in s("x_followers") if v), None), "joins": int(joins_by.get("x", 0))},
            "youtube": {"views": int(sum(s("yt_views"))), "subscribers": _last(s("yt_subscribers")),
                        "subscribers_start": next((v for v in s("yt_subscribers") if v), None), "joins": int(joins_by.get("youtube", 0))},
            "website": {"visitors": int(site_vis), "views": int(sum(s("site_views"))), "signups": int(sum(signups.values())),
                        "signup_rate": _rate(sum(signups.values()), site_vis), "measured_from": site_from,
                        "joins": int(joins_by.get("website", 0))},
            "telegram": {"members": _last(s("tg_members")), "members_start": next((v for v in s("tg_members") if v), None)},
        },
        "acquisition": {"joins_by_source": joins_by, "visitors_by_source": by_key(db, "site_visitors_by_source", span), "signups_by_source": signups,
                        "links": link_rows, "sources": {k: {"label": v[0], "where": v[1]} for k, v in rules.SOURCES.items()}},
        "nudges": recent_nudges(db),
        "updated_at": db.scalar(select(func.max(GcDaily.day))),
    }


def recent_nudges(db: Session, limit: int = 25) -> list[dict[str, Any]]:
    out = []
    for r in db.scalars(select(GcNudge).order_by(GcNudge.sent_at.desc()).limit(limit)):
        out.append({"kind": r.kind, "name": r.first_name, "status": r.status, "sent_at": _aware(r.sent_at).isoformat(),  # type: ignore[union-attr]
                    "deleted": r.deleted_at is not None, "clicked": r.clicked_at is not None, "converted": r.converted_at is not None,
                    "details": r.details, "error": r.error})
    return out


# ---------------------------------------------------------------- weekly digest


def week_of(now: datetime) -> str:
    d = now.astimezone(timezone.utc).date()
    return (d - timedelta(days=d.weekday())).isoformat()


def build_digest(db: Session, now: datetime, site: str = "https://pricechat.live") -> tuple[str, dict[str, Any]]:
    """The weekly community digest: last week's group in numbers, Predictions, and one way in for people without a Passport. No
    one is named except on the Predictions board people already appear on publicly."""
    from html import escape

    end = date.fromisoformat(week_of(now))
    start = end - timedelta(days=7)
    cid, ids = community(db)
    q = select(func.count(TelegramMessage.id), func.count(func.distinct(TelegramMessage.author_id))).where(
        TelegramMessage.chat_id.in_(ids or {0}), TelegramMessage.author_is_bot.is_(False),
        TelegramMessage.sent_at >= datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc),
        TelegramMessage.sent_at < datetime.combine(end, datetime.min.time(), tzinfo=timezone.utc))
    msgs, people = db.execute(q).one()
    _, first = activity(db)
    newcomers = sum(1 for f in first.values() if start.isoformat() <= f < end.isoformat())
    joined = db.scalar(select(func.count(GcJoin.id)).where(GcJoin.kind == "join", GcJoin.is_bot.is_(False),
                                                         GcJoin.joined_at >= datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc),
                                                         GcJoin.joined_at < datetime.combine(end, datetime.min.time(), tzinfo=timezone.utc))) or 0
    board: list[dict[str, Any]] = []
    calls = 0
    try:
        from app.models.predictions import PredQuestion, PredVote
        from app.predictions.service import leaderboard

        calls = db.scalar(select(func.count(func.distinct(PredVote.voter_key))).join(PredQuestion, PredQuestion.id == PredVote.question_id).where(
            PredVote.voted_at >= datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc),
            PredVote.voted_at < datetime.combine(end, datetime.min.time(), tzinfo=timezone.utc))) or 0
        lb = leaderboard(db, "week", now=datetime.combine(end - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=23), limit=3)
        board = [{"name": r.get("name") or r.get("username"), "points": r.get("points")} for r in (lb.get("rows") or [])[:3]]
    except Exception:  # noqa: BLE001 - Predictions off: the digest simply leaves it out
        pass
    data = {"from": start.isoformat(), "to": (end - timedelta(days=1)).isoformat(), "messages": int(msgs or 0), "people": int(people or 0),
            "newcomers": newcomers, "joined": int(joined), "predictors": int(calls), "board": board}
    last = end - timedelta(days=1)
    lines = [f"📊 <b>Price Chat this week</b> ({start.day} {start:%b} to {last.day} {last:%b})",
             "",
             f"💬 {data['messages']:,} messages from {data['people']} people",
             f"👋 {newcomers} people posted here for the first time" + (f", {joined} joined" if joined else "")]
    if calls:
        lines.append(f"🎯 {calls} people made Predictions calls")
    if board:
        lines += ["", "<b>Top predictors</b>"] + [f"{i}. {escape(str(r['name']))} · {r['points']} pts" for i, r in enumerate(board, 1)]
    lines += ["", f"🥝 New here? A free Kiwi Passport turns your messages into XP: {site}/passport"]
    return "\n".join(lines), data


def digest_draft(db: Session, now: datetime, site: str) -> GcDigest:
    wk = week_of(now)
    row = db.scalar(select(GcDigest).where(GcDigest.week == wk))
    text, data = build_digest(db, now, site)
    if row is None:
        row = GcDigest(week=wk, status="draft", text=text, data=data, chat=destinations.COMMUNITY)
        db.add(row)
    elif row.status == "draft":
        row.text, row.data = text, data
    db.commit()
    return row


def db_empty(db: Session) -> bool:
    return db.scalar(select(GcDaily.id).limit(1)) is None
