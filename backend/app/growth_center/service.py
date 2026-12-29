"""Price Chat Growth Center, measurement only: joins per named link, first-party website visits and the numbers built from them
(owner-approved 2026-11-28; measurement-only build 2026-12-07).

Nothing in this module sends a Telegram message, and nothing changes XP, ranks, rewards or money. Group messages are only counted
(who posted on which day); their content is never read for meaning. Definitions and thresholds live in rules.py.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.growth_center import rules
from app.models.growth_center import GcJoin, GcLink, GcSalt, GcSignup, GcVisit, GcVisitor
from app.models.members import LinkedIdentity, Member, ReputationEvent
from app.models.telegram import TelegramMessage, TelegramSource
from app.telegram import destinations

# ---------------------------------------------------------------- the switch


def mode(settings: Any) -> str:
    return getattr(settings, "growth_center_mode", "off") or "off"


def on(settings: Any) -> bool:
    return mode(settings) == "on"


def _settings(settings: Any | None) -> Any:
    if settings is not None:
        return settings
    from app.config.settings import get_settings

    return get_settings()


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _day(d: datetime) -> str:
    return _aware(d).astimezone(timezone.utc).date().isoformat()  # type: ignore[union-attr]


def _rate(a: float, b: float) -> float | None:
    return round(100 * a / b, 1) if b else None


def _chunks(xs: list[Any], n: int = 500) -> list[list[Any]]:
    return [xs[i:i + n] for i in range(0, len(xs), n)]


# ---------------------------------------------------------------- the community group


def community(db: Session) -> tuple[int | None, set[int]]:
    """(current id, every id it has had) of @thepricechat, from telegram_sources by @username (ids change when Telegram upgrades a group)."""
    name = destinations.COMMUNITY.lstrip("@").lower()
    rows = db.scalars(select(TelegramSource).where(func.lower(TelegramSource.username) == name)
                      .order_by(TelegramSource.enabled.desc(), TelegramSource.id.desc())).all()
    current = next((r.chat_id for r in rows if r.enabled), rows[0].chat_id if rows else None)
    return current, {r.chat_id for r in rows}


def _is_community(db: Session, chat: dict[str, Any]) -> bool:
    _, ids = community(db)
    if chat.get("id") in ids:
        return True
    return (chat.get("username") or "").lower() == destinations.COMMUNITY.lstrip("@").lower()


# ---------------------------------------------------------------- named invite links


def link_name(source: str) -> str:
    return (rules.LINK_PREFIX + source.replace("_", ""))[:32]


def links(db: Session) -> list[GcLink]:
    return list(db.scalars(select(GcLink).order_by(GcLink.revoked_at.is_not(None), GcLink.id)))


def live_links(db: Session) -> dict[str, GcLink]:
    """source -> its live (not revoked) link."""
    out: dict[str, GcLink] = {}
    for row in db.scalars(select(GcLink).where(GcLink.revoked_at.is_(None)).order_by(GcLink.id)):
        out[row.source] = row
    return out


def source_of_link(db: Session, name: str | None) -> str:
    if not name:
        return rules.UNATTRIBUTED
    row = db.scalar(select(GcLink).where(GcLink.name == name))
    if row is not None:
        return row.source
    return "worker" if name.startswith("wk") else "other_link"


async def create_link(db: Session, client: Any, source: str, actor: str) -> GcLink:
    """Creates the named invite link for one source. Called only from the admin dashboard's Create links button (never at startup or
    from a job). One live link per source: if it exists, it is returned and Telegram is not called."""
    if source not in rules.SOURCES:
        raise ValueError("Unknown source.")
    name = link_name(source)
    live = db.scalar(select(GcLink).where(GcLink.name == name, GcLink.revoked_at.is_(None)))
    if live is not None:
        return live
    url = await client.create_invite_link(destinations.COMMUNITY, name)
    old = db.scalar(select(GcLink).where(GcLink.name == name))
    if old is not None:  # a revoked link of the same name: reuse the row, keep its history of joins (they're by name)
        old.url, old.revoked_at, old.created_by = url, None, actor[:64]
        row = old
    else:
        row = GcLink(source=source, label=rules.SOURCES[source][0][:64], name=name, url=url, chat=destinations.COMMUNITY, created_by=actor[:64])
        db.add(row)
    db.commit()
    return row


async def create_missing_links(db: Session, client: Any, actor: str) -> list[GcLink]:
    """The dashboard's Create links button: one link for every source that has none yet."""
    have = live_links(db)
    return [await create_link(db, client, s, actor) for s in rules.SOURCES if s not in have]


async def revoke_link(db: Session, client: Any, link_id: int) -> GcLink:
    row = db.get(GcLink, link_id)
    if row is None:
        raise ValueError("No such link.")
    if row.revoked_at is None:
        await client.revoke_invite_link(row.chat, row.url)
        row.revoked_at = utcnow()
        db.commit()
    return row


def link_for(db: Session, source: str, settings: Any | None = None) -> str | None:
    """The live named invite link for a source, for code that wants to carry it (website buttons, and later Market Battles posts,
    GUMMY / BAKED bot messages, referral pages). None while GROWTH_CENTER_MODE is off or when no link was created. Never raises."""
    try:
        if not on(_settings(settings)):
            return None
        return db.scalar(select(GcLink.url).where(GcLink.source == source, GcLink.revoked_at.is_(None)).order_by(GcLink.id.desc()).limit(1))
    except Exception:  # noqa: BLE001 - a caller posting something must never fail because of measurement
        return None


def website_link(db: Session) -> str | None:
    """The named link for the website's Telegram buttons (switched automatically once it exists)."""
    return link_for(db, "website")


# ---------------------------------------------------------------- joins and leaves


def record_update(db: Session, update_: dict[str, Any]) -> int:
    """Joins and leaves of the community group from one Telegram update (chat_member, or the service messages). Idempotent."""
    n = 0
    msg = update_.get("message") or {}
    chat = msg.get("chat") or {}
    if msg and _is_community(db, chat):
        at = datetime.fromtimestamp(int(msg.get("date") or 0), tz=timezone.utc)
        for u in msg.get("new_chat_members") or []:
            n += _add(db, f"m:{chat.get('id')}:{msg.get('message_id')}:{u.get('id')}", u, int(chat.get("id") or 0), "join", at, None)
        left = msg.get("left_chat_member")
        if left:
            n += _add(db, f"l:{chat.get('id')}:{msg.get('message_id')}", left, int(chat.get("id") or 0), "leave", at, None)
    cm = update_.get("chat_member")
    if cm and _is_community(db, cm.get("chat") or {}):
        new, old = cm.get("new_chat_member") or {}, cm.get("old_chat_member") or {}
        at = datetime.fromtimestamp(int(cm.get("date") or 0), tz=timezone.utc)
        inside = ("member", "administrator", "creator", "restricted")
        joined = new.get("status") in inside and old.get("status") in ("left", "kicked", None)
        gone = new.get("status") in ("left", "kicked") and old.get("status") in inside
        if joined or gone:
            name = (cm.get("invite_link") or {}).get("name") if joined else None
            n += _add(db, f"c:{update_.get('update_id')}", new.get("user") or {}, int((cm.get("chat") or {}).get("id") or 0),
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


def on_telegram_linked(db: Session, member: Member, tg_user_id: str | int, settings: Any | None = None) -> None:
    """A Telegram account was linked to a Passport: the joins recorded for it note when (the funnel's "linked a Passport"). Changes
    nothing else. Never raises; nothing while the Growth Center is off."""
    try:
        if not on(_settings(settings)) or not str(tg_user_id).lstrip("-").isdigit():
            return
        with db.begin_nested():
            db.execute(update(GcJoin).where(GcJoin.tg_user_id == int(tg_user_id), GcJoin.linked_at.is_(None))
                       .values(linked_at=utcnow(), linked_member_id=member.id))
    except Exception:  # noqa: BLE001 - linking a Passport must never fail because of measurement
        pass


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


def website_summary(db: Session, now: datetime, days: int = 30) -> dict[str, Any]:
    start = _day(now - timedelta(days=days))
    visitors = db.scalar(select(func.sum(GcVisit.visitors)).where(GcVisit.day >= start)) or 0
    signups = db.scalar(select(func.count(GcSignup.id)).where(GcSignup.created_at >= now - timedelta(days=days))) or 0
    return {"days": days, "visitors": int(visitors), "passports": int(signups), "rate": _rate(signups, visitors),
            "measured_from": db.scalar(select(func.min(GcVisit.day)))}


# ---------------------------------------------------------------- people and their Telegram activity (counted, never read)


def _linked_tg(db: Session) -> dict[int, int]:
    """Telegram user id -> member id, for linked (active) Telegram identities."""
    out: dict[int, int] = {}
    for uid, mid in db.execute(select(LinkedIdentity.platform_user_id, LinkedIdentity.member_id).where(
            LinkedIdentity.platform == "telegram", LinkedIdentity.status == "active")):
        if str(uid).lstrip("-").isdigit():
            out[int(uid)] = mid
    return out


def activity(db: Session) -> tuple[dict[int, set[str]], dict[int, str]]:
    """(author -> UTC days they posted, author -> first day they ever posted) in the community group, people only."""
    _, ids = community(db)
    if not ids:
        return {}, {}
    days: dict[int, set[str]] = defaultdict(set)
    q = select(TelegramMessage.author_id, func.date(TelegramMessage.sent_at)).where(
        TelegramMessage.chat_id.in_(ids), TelegramMessage.author_is_bot.is_(False), TelegramMessage.author_id.is_not(None)).distinct()
    for a, d in db.execute(q):
        days[a].add(str(d))
    return days, {a: min(ds) for a, ds in days.items()}


def joiner_facts(db: Session) -> list[dict[str, Any]]:
    """One row per person whose join the bot recorded (bots left out): the source of their first join, whether they are still in,
    when they first posted after joining, on how many days they posted in their first 14, whether they posted between day 23 and
    30, whether they came back within 7 days of their first message, and when their Telegram was linked to a Passport."""
    per: dict[int, dict[str, Any]] = {}
    for uid, kind, at, source, linked in db.execute(select(GcJoin.tg_user_id, GcJoin.kind, GcJoin.joined_at, GcJoin.source, GcJoin.linked_at)
                                                    .where(GcJoin.is_bot.is_(False)).order_by(GcJoin.joined_at, GcJoin.id)):
        p = per.get(uid)
        if p is None:
            if kind != "join":
                continue  # a leave of someone who joined before measuring began
            p = per[uid] = {"uid": uid, "source": source or rules.UNATTRIBUTED, "joined_at": _aware(at), "member": True, "linked_at": None}
        else:
            p["member"] = kind == "join"
        if linked is not None and p["linked_at"] is None:
            p["linked_at"] = _aware(linked)
    if not per:
        return []
    uids = list(per)
    for chunk in _chunks([str(u) for u in uids]):  # accounts linked while the Growth Center was off, or before the join was recorded
        for uid_s, created in db.execute(select(LinkedIdentity.platform_user_id, LinkedIdentity.created_at).where(
                LinkedIdentity.platform == "telegram", LinkedIdentity.platform_user_id.in_(chunk))):
            p = per.get(int(uid_s))
            if p is not None and (p["linked_at"] is None or _aware(created) < p["linked_at"]):  # type: ignore[operator]
                p["linked_at"] = _aware(created)
    msgs: dict[int, list[datetime]] = defaultdict(list)
    _, ids = community(db)
    if ids:
        for chunk in _chunks(uids):
            for a, at in db.execute(select(TelegramMessage.author_id, TelegramMessage.sent_at).where(
                    TelegramMessage.chat_id.in_(ids), TelegramMessage.author_is_bot.is_(False), TelegramMessage.author_id.in_(chunk))):
                msgs[a].append(_aware(at))  # type: ignore[arg-type]
    for p in per.values():
        j = p["joined_at"]
        after = sorted(t for t in msgs.get(p["uid"], []) if t >= j)
        first = after[0] if after else None
        p["first_post_at"] = first
        p["days14"] = len({t.date() for t in after if t < j + rules.ACTIVE_WINDOW})
        p["day30"] = any(j + rules.DAY30_FROM <= t < j + rules.DAY30_TO for t in after)
        p["returned7"] = bool(first) and any(t.date() > first.date() and t.date() <= first.date() + timedelta(days=7) for t in after)  # type: ignore[union-attr]
    return list(per.values())


def _label(source: str) -> str:
    if source in rules.SOURCES:
        return rules.SOURCES[source][0]
    return {rules.UNATTRIBUTED: rules.UNATTRIBUTED_LABEL, "worker": "Worker invite links", "other_link": "Other invite links"}.get(source, source)


def source_funnel(db: Session, now: datetime, since: datetime | None = None, facts: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The per-source table (definitions: rules.DEFINITIONS). Every source is listed, with or without a link, then "No named link"."""
    facts = joiner_facts(db) if facts is None else facts
    live = live_links(db)

    def empty(k: str) -> dict[str, Any]:
        ln = live.get(k)
        meta = rules.SOURCES.get(k)
        return {"source": k, "label": _label(k), "where": meta[1] if meta else "", "placed": meta[2] if meta else "",
                "link": {"id": ln.id, "name": ln.name, "url": ln.url} if ln else None,
                "joins": 0, "still_members": 0, "posted": 0, "passport": 0, "active3": 0, "active3_n": 0, "day30": 0, "day30_n": 0}

    rows: dict[str, dict[str, Any]] = {k: empty(k) for k in [*rules.SOURCES, rules.UNATTRIBUTED]}
    for p in facts:
        j = p["joined_at"]
        if since is not None and j < since:
            continue
        r = rows.setdefault(p["source"], empty(p["source"]))
        r["joins"] += 1
        r["still_members"] += int(p["member"])
        r["posted"] += int(p["first_post_at"] is not None)
        r["passport"] += int(p["linked_at"] is not None)
        if now - j >= rules.ACTIVE_WINDOW:
            r["active3_n"] += 1
            r["active3"] += int(p["days14"] >= rules.ACTIVE_MIN_DAYS)
        if now - j >= rules.DAY30_TO:
            r["day30_n"] += 1
            r["day30"] += int(p["day30"])
    return list(rows.values())


def active_people(db: Session, start: datetime, end: datetime) -> set[str]:
    """Distinct people who, in [start, end), posted in the group, voted in Predictions or caused a Passport XP event. A linked
    Telegram account and its Passport are one person."""
    linked = _linked_tg(db)
    people: set[str] = set()
    _, ids = community(db)
    if ids:
        for (a,) in db.execute(select(TelegramMessage.author_id).where(
                TelegramMessage.chat_id.in_(ids), TelegramMessage.author_is_bot.is_(False), TelegramMessage.author_id.is_not(None),
                TelegramMessage.sent_at >= start, TelegramMessage.sent_at < end).distinct()):
            people.add(f"m:{linked[a]}" if a in linked else f"t:{a}")
    for (mid,) in db.execute(select(ReputationEvent.member_id).where(
            ReputationEvent.day >= _day(start), ReputationEvent.day <= _day(end - timedelta(microseconds=1)),
            ReputationEvent.reversed_at.is_(None), ReputationEvent.reverses_id.is_(None)).distinct()):
        people.add(f"m:{mid}")
    try:
        from app.models.predictions import PredVote

        for (key,) in db.execute(select(PredVote.voter_key).where(PredVote.voted_at >= start, PredVote.voted_at < end,
                                                                  PredVote.status == "counted").distinct()):
            if key.startswith("member:"):
                people.add(f"m:{key.split(':', 1)[1]}")
            elif key.startswith("tg:") and key[3:].lstrip("-").isdigit():
                uid = int(key[3:])
                people.add(f"m:{linked[uid]}" if uid in linked else f"t:{uid}")
    except Exception:  # noqa: BLE001 - no Predictions tables: nothing to count
        db.rollback()
    return people


def tg_to_passport(db: Session, now: datetime, days: int = 30) -> dict[str, Any]:
    _, ids = community(db)
    posters: set[int] = set()
    if ids:
        posters = {a for (a,) in db.execute(select(TelegramMessage.author_id).where(
            TelegramMessage.chat_id.in_(ids), TelegramMessage.author_is_bot.is_(False), TelegramMessage.author_id.is_not(None),
            TelegramMessage.sent_at >= now - timedelta(days=days)).distinct())}
    linked = posters & set(_linked_tg(db))
    return {"days": days, "posters": len(posters), "linked": len(linked), "rate": _rate(len(linked), len(posters))}


def return7(db: Session, now: datetime) -> dict[str, Any]:
    """The 7-day return (rules.DEFINITIONS["return7"]): first-ever messages 8 to 35 days ago, so everyone had the full 7 days."""
    days, first = activity(db)
    today = now.astimezone(timezone.utc).date()
    hi, lo = (today - timedelta(days=8)).isoformat(), (today - timedelta(days=35)).isoformat()
    base = [a for a, f in first.items() if lo <= f <= hi]
    back = [a for a in base if any(first[a] < d <= (date.fromisoformat(first[a]) + timedelta(days=7)).isoformat() for d in days[a])]
    return {"rate": _rate(len(back), len(base)), "returned": len(back), "people": len(base), "from": lo, "to": hi}


# ---------------------------------------------------------------- the dashboard


def overview(db: Session, settings: Any, now: datetime, period: int = 30) -> dict[str, Any]:
    from app.growth_center import lessons

    since = now - timedelta(days=period) if period else None
    facts = joiner_facts(db)
    funnel = source_funnel(db, now, since, facts)
    acquired = sum(r["joins"] for r in funnel)
    unattributed = sum(r["joins"] for r in funnel if r["source"] == rules.UNATTRIBUTED)
    measured_from = db.scalar(select(func.min(GcJoin.joined_at)))
    return {
        "mode": mode(settings), "measurement_only": rules.MEASUREMENT_ONLY, "period": period, "definitions": rules.DEFINITIONS,
        "measured_from": _aware(measured_from).isoformat() if measured_from else None,  # type: ignore[union-attr]
        "headline": {
            "acquired": acquired, "acquired_named": acquired - unattributed, "acquired_unattributed": unattributed,
            "active7": len(active_people(db, now - timedelta(days=7), now)),
            "tg_to_passport": tg_to_passport(db, now), "return7": return7(db, now),
        },
        "sources": funnel,
        "website": website_summary(db, now),
        "lessons": lessons.listing(db, now),
        "lesson_rules": {"min_sample": rules.MIN_SAMPLE, "window_days": rules.VERDICT_WINDOW.days, "z": rules.VERDICT_Z,
                         "metrics": {k: v[0] for k, v in rules.METRICS.items()}},
    }


def tick(db: Session, now: datetime) -> dict[str, Any]:
    """The hourly job: forget yesterday's visitor keys, refresh the lessons and their verdicts. Never touches Telegram."""
    from app.growth_center import lessons

    out: dict[str, Any] = {"forgotten_visitors": forget_old_visitors(db, now)}
    out.update(lessons.run(db, now))
    return out
