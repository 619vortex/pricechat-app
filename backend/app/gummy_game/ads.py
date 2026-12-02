"""The Telegram Ads onboarding funnel (owner, 2026-12-02), in the existing bot. TG_ADS_MODE: off | preview (only the owner's Telegram) | live.

t.me/<bot>?start=ad_<g|b|c>_<campaign>   (GUMMY, BAKED, or both to choose from)
  GUMMY VS BAKED, choose your side -> first care action right there -> his reaction, the two teams' live numbers and today's goals -> his
  community and the pinned game.

It's the same game: the action goes through the game's own button handler (same bear, same player row, same goals), so what somebody does in
the private chat is theirs when they join the group. No registration, no purchase, nothing about tokens before they play.

Counted once per Telegram account (first ad start wins; somebody who already played or has a Passport is marked `existing` and left out of the
acquisition numbers). The numbers come from the game's own records: player days, gg_rewards, Passports. Money spent is typed in by the owner
(Telegram Ads has no API): nothing here buys an ad or posts anywhere."""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, engine

log = logging.getLogger(__name__)
KEY = "tg_ads"
PREFIX = "tgad:"
START = re.compile(r"^ad_([gbc])_([a-z0-9]{1,24})$")
WHO = {"g": "gummy", "b": "baked", "c": "both"}
LETTER = {v: k for k, v in WHO.items()}
JOIN_CHECKS, JOIN_EVERY, JOIN_DAYS = 10, 1800, 7
HELLO = {
    "gummy": "<b>This is GUMMY.</b>\nHe's dying again. He isn't. He just likes the attention.\n\n💭 “{thought}”",
    "baked": "<b>This is BAKED.</b>\nHe lives on a couch. He isn't stuck. He's committed.\n\n💭 “{thought}”",
}
PICK = "<b>GUMMY VS BAKED</b>\n\nOne is always dying. One is always lying down.\n\n<b>CHOOSE YOUR SIDE</b>"
PICK_LABEL = {"gummy": "🍬 TEAM GUMMY", "baked": "💚 TEAM BAKED"}
AFTER = "\n\n🎯 <b>Your goals today: {done}/{total}</b>\n{goals}\n\nWhat you just did counts in his group too."


def mode(settings: Any = None) -> str:
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    m = str(getattr(settings, "tg_ads_mode", "off") or "off")
    return m if m in ("off", "preview", "live") else "off"


def open_for(db: Session, settings: Any, uid: int) -> bool:
    from app.members.gummy_welcome import is_owner_tg

    m = mode(settings)
    return m == "live" or (m == "preview" and is_owner_tg(db, uid))


# --- campaigns -------------------------------------------------------------------------------------------------------------------------------


def _value(db: Session) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY)
    return dict((row.value or {}) if row is not None else {})


def campaigns(db: Session) -> dict[str, dict[str, Any]]:
    return dict(_value(db).get("campaigns") or {})


def save_campaign(db: Session, code: str, who: str, name: str, spend_usd: float) -> None:
    from app.models.exchange import ExSetting

    if not re.fullmatch(r"[a-z0-9]{1,24}", code):
        raise ValueError("The code is 1 to 24 small letters and digits.")
    if who not in LETTER:
        raise ValueError("gummy, baked or both")
    if not 0 <= spend_usd <= 1_000_000:
        raise ValueError("The spend must be a positive amount.")
    v = _value(db)
    c = dict(v.get("campaigns") or {})
    if code in c and c[code]["who"] != who:
        raise ValueError("That code is already used for another bear.")
    c[code] = {"who": who, "name": name.strip()[:60] or code, "spend_usd": round(float(spend_usd), 2), "created_at": (c.get(code) or {}).get("created_at") or utcnow().isoformat()}
    db.merge(ExSetting(key=KEY, value={**v, "campaigns": c}, updated_at=utcnow()))
    db.commit()


def link(db: Session, code: str, who: str) -> str:
    from app.telegram.ingestion import get_bot_state

    return f"https://t.me/{get_bot_state(db).bot_username or 'cryptopricechatbot'}?start=ad_{LETTER[who]}_{code}"


# --- the pictures ----------------------------------------------------------------------------------------------------------------------------------


def welcome_gif() -> bytes:
    from app.gummy_game import art

    return art.welcome()


# --- the funnel -----------------------------------------------------------------------------------------------------------------------------------------


def _row(db: Session, uid: int) -> Any:
    from app.models.gummy_life import TgAdUser

    return db.scalar(select(TgAdUser).where(TgAdUser.tg_user_id == int(uid)))


def record_start(db: Session, uid: int, who: str, code: str) -> Any:
    """The first ad start of this Telegram account (later ones change nothing)."""
    from sqlalchemy.exc import IntegrityError

    from app.members.gummy_welcome import member_of_tg
    from app.models.gummy_life import BkPlayer, GgPlayer, TgAdUser

    r = _row(db, uid)
    if r is not None:
        return r
    c = campaigns(db).get(code)
    existing = member_of_tg(db, uid) is not None or any(db.scalar(select(M.id).where(M.tg_user_id == uid)) for M in (GgPlayer, BkPlayer))
    try:
        with db.begin_nested():
            r = TgAdUser(tg_user_id=int(uid), campaign=code if c and c["who"] == who else "other", link_who=who, existing=existing, data={})
            db.add(r)
    except IntegrityError:
        return _row(db, uid)
    return r


def _kb_pick(first: str = "gummy") -> list[list[dict[str, str]]]:
    return [[{"text": PICK_LABEL[w], "callback_data": f"{PREFIX}pick:{w}", "style": "danger" if w == "gummy" else "success"} for w in (("baked", "gummy") if first == "baked" else ("gummy", "baked"))]]


def meet(db: Session, who: str) -> tuple[bytes, str, list[list[dict[str, str]]]]:
    from app.gummy_game import pet, service

    with characters.use(who) as c:
        _, v, _ = service.load(db)
        g, now = v["game"], time.time()
        if pet.on(g):
            thought, acts = pet.need(g, now)[1], [a for a in pet.actions(g, now)][:4]
        else:
            thought, acts = engine.text("ads_thought", "Is anybody out there? Anybody with snacks?"), ["feed", "heal", "slap", "exercise"]
        rules = engine.RULES["actions"]
        if g["dead"]:
            acts = ["revive"]
        row = [{"text": f"{rules[a]['emoji']} {rules[a]['label']}", "callback_data": f"{PREFIX}act:{who}:{a}"} for a in acts]
        kb = [row[:2], row[2:], [{"text": "↩️ Change sides", "callback_data": f"{PREFIX}sides:{who}"}]]
        return service._gif(service.look(g, now)), HELLO[who].format(thought=thought), [r for r in kb if r]


def _pick(db: Session, settings: Any) -> str:
    """Choose your side, with the League's live score when it's on."""
    from app.gummy_game import league

    return PICK + (f"\n\n{league.short(db)}" if league.mode(settings) == "live" else "")


async def start(db: Session, client: Any, settings: Any, chat_id: int, uid: int, payload: str) -> None:
    """/start ad_g_code (a private chat; the person pressed Start)."""
    m = START.match(payload)
    if not m or not open_for(db, settings, uid):
        return
    who, code = WHO[m[1]], m[2]
    record_start(db, uid, who, code)
    db.commit()
    await client.send_animation(chat_id, welcome_gif(), _pick(db, settings), _kb_pick(who), html=True)  # the advertised bear's button first


async def handle_callback(db: Session, client: Any, settings: Any, cq: dict[str, Any]) -> None:
    uid = int((cq.get("from") or {}).get("id") or 0)
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    parts = str(cq.get("data") or "")[len(PREFIX):].split(":")
    if not uid or chat.get("type") != "private" or not open_for(db, settings, uid) or len(parts) < 2 or parts[1] not in characters.ALL:
        await client.answer_callback(cq.get("id"), "")
        return
    who = parts[1]
    if parts[0] == "sides":
        await client.answer_callback(cq.get("id"), "")
        await client.edit_animation(chat["id"], msg["message_id"], welcome_gif(), _pick(db, settings), _kb_pick(who), html=True)
        return
    if parts[0] == "pick":
        r = _row(db, uid)
        if r is not None and r.acted_at is None:  # the side is settled by the first care action
            r.who, r.picked_at = who, r.picked_at or utcnow()
            db.commit()
        gif, text, kb = meet(db, who)
        await client.answer_callback(cq.get("id"), "")
        await client.edit_animation(chat["id"], msg["message_id"], gif, text, kb, html=True)
        return
    if parts[0] == "league":  # the shared scoreboard, as its own message
        from app.gummy_game import league

        await client.answer_callback(cq.get("id"), "")
        await league.command(db, client, settings, chat["id"], False)
        return
    if parts[0] != "act" or len(parts) != 3:
        await client.answer_callback(cq.get("id"), "")
        return
    from app.gummy_game import service

    with characters.use(who) as c:
        before = _actions(db, uid)
        await service.handle_callback(db, client, settings, {**cq, "data": c.prefix + parts[2]})
        ps, _ = service.players(db)
        p = ps.get(str(uid))
        if p is None or _actions(db, uid) == before:  # a cooldown, or he's dead: the popup said so
            return
        _, v, _ = service.load(db)
        g, now = v["game"], time.time()
        line = _esc(str((g.get("feed") or ["He noticed."])[-1]))
        from app.gummy_game import goals

        from app.gummy_game import versus

        text = f"<b>{line}</b>"
        from app.gummy_game import league

        if league.mode(settings) == "live":
            text += f"\n\n{league.compact(db)}"
        elif versus.mode(settings) == "live":
            text += f"\n\n{versus.board(db)}"
        kb: list[list[dict[str, str]]] = [[{"text": f"{c.emoji} Join TEAM {c.name}", "url": _group(v)}]]
        if goals.mode(settings) != "off":
            q = goals.ensure(g, p, str(uid), now)
            done, total = goals.tally(q)
            acts = engine.RULES["actions"]
            rows = "\n".join(f"{'✅' if q['done'].get(a, 0) >= n else '⬜'} {acts[a]['emoji']} {acts[a]['label']} {min(n, q['done'].get(a, 0))}/{n}" for a, n in q["need"].items())
            text += AFTER.format(done=done, total=total, goals=rows)
            kb.append([{"text": "🎯 My goals", "callback_data": c.prefix + "goalsnew"}])
        else:
            text += "\n\nWhat you just did counts in his group too."
        if league.mode(settings) == "live":
            kb.append([{"text": "⚔️ The League", "callback_data": f"{PREFIX}league:{who}"}])
        await client.edit_animation(chat["id"], msg["message_id"], service._gif(service.look(g, now)), text[:1000], kb, html=True)


def _esc(s: str) -> str:
    from html import escape

    return escape(s, quote=False)


def _group(v: dict[str, Any]) -> str:
    """His pinned game message in his community (opening it shows the group and its Join button)."""
    return (v.get("msg") or {}).get("link") or characters.current().links["telegram"]


def _actions(db: Session, uid: int) -> int:
    P = characters.player_model()
    d = db.scalar(select(P.data).where(P.tg_user_id == int(uid)).execution_options(populate_existing=True))
    return sum(int(n) for n in ((d or {}).get("counts") or {}).values())


def on_action(db: Session, settings: Any, uid: int, private: bool) -> None:
    """From the game, after a tap that counted: the first action, and the first one in the group."""
    if mode(settings) == "off":
        return
    r = _row(db, uid)
    if r is None:
        return
    if r.acted_at is None:
        r.acted_at = utcnow()
        r.who = r.who or characters.current().key
    if not private and r.group_acted_at is None:
        r.group_acted_at = utcnow()
        r.joined_at = r.joined_at or r.group_acted_at
    db.commit()


async def tick(db: Session, client: Any, settings: Any, now: float | None = None) -> int:
    """Who joined the community since their ad start (a few at a time, the first week)."""
    from app.models.gummy_life import TgAdUser

    if mode(settings) == "off" or client is None:
        return 0
    now = now or time.time()
    c = characters.current()
    rows = db.scalars(select(TgAdUser).where(TgAdUser.joined_at.is_(None), TgAdUser.who == c.key,
                                             TgAdUser.started_at >= datetime.fromtimestamp(now - JOIN_DAYS * 86400, timezone.utc)).order_by(TgAdUser.id)).all()
    due = [r for r in rows if now - float((r.data or {}).get("checked") or 0) >= JOIN_EVERY][:JOIN_CHECKS]
    chat = "@" + c.links["telegram"].rsplit("/", 1)[-1]
    n = 0
    for r in due:
        r.data = {**(r.data or {}), "checked": now}
        try:
            m = await client.get_chat_member(chat, r.tg_user_id)
            if m.get("status") in ("member", "administrator", "creator") or (m.get("status") == "restricted" and m.get("is_member")):
                r.joined_at = utcnow()
                n += 1
        except Exception:  # noqa: BLE001 - never been there, or Telegram can't tell
            pass
    if due:
        db.commit()
    return n


# --- the dashboard ---------------------------------------------------------------------------------------------------------------------------------


def _aware(t: Any) -> datetime | None:
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=timezone.utc))


def report(db: Session, settings: Any, now: float | None = None) -> dict[str, Any]:
    from app.members.gummy_welcome import member_of_tg
    from app.models.gummy_life import BkPlayer, GgPlayer, GgReward, TgAdUser

    now = now or time.time()
    camps = campaigns(db)
    users = db.scalars(select(TgAdUser)).all()
    ids = {u.tg_user_id for u in users}
    days: dict[int, set[int]] = {}
    for M in (GgPlayer, BkPlayer):
        for uid, d in db.execute(select(M.tg_user_id, M.data)):
            if uid in ids:
                days.setdefault(uid, set()).update((d or {}).get("days") or [])
    comp: dict[int, int] = {}
    claims: dict[int, int] = {}
    for kind, uid in db.execute(select(GgReward.kind, GgReward.tg_user_id).where(GgReward.kind.in_(("complete", "claim")))):
        if uid in ids:
            (comp if kind == "complete" else claims)[uid] = (comp if kind == "complete" else claims).get(uid, 0) + 1
    out = []
    for code in [*camps, *(["other"] if any(u.campaign == "other" for u in users) else [])]:
        c = camps.get(code) or {"who": "both", "name": "Links without a campaign", "spend_usd": 0}
        out.append({"code": code, **c, "link": link(db, code, c["who"]) if code in camps else None,
                    **_numbers([u for u in users if u.campaign == code], days, comp, claims, lambda uid: member_of_tg(db, uid), float(c["spend_usd"]), now)})
    total = _numbers(list(users), days, comp, claims, lambda uid: member_of_tg(db, uid), sum(float(c["spend_usd"]) for c in camps.values()), now)
    teams = {w: _numbers([u for u in users if u.who == w], days, comp, claims, lambda uid: member_of_tg(db, uid),
                         sum(float(c["spend_usd"]) for c in camps.values() if c["who"] == w), now) for w in ("gummy", "baked")}
    from app.gummy_game import versus

    return {"mode": mode(settings), "campaigns": out, "total": total, "teams": teams, "versus": versus.view(db), "eligibility": ELIGIBILITY}


def _numbers(users: list[Any], days: dict[int, set[int]], comp: dict[int, int], claims: dict[int, int], member_of: Any, spend: float, now: float) -> dict[str, Any]:
    new = [u for u in users if not u.existing]
    active = [u for u in new if u.acted_at]

    def made_passport(u: Any) -> bool:
        m = member_of(u.tg_user_id)
        return m is not None and (_aware(m.created_at) or utcnow()) >= (_aware(u.started_at) or utcnow())

    passports = sum(1 for u in new if made_passport(u))

    def kept(n: int) -> dict[str, Any]:
        base = [u for u in active if engine.day_key(_aware(u.acted_at).timestamp()) + n < engine.day_key(now)]  # that whole day has passed
        back = sum(1 for u in base if engine.day_key(_aware(u.acted_at).timestamp()) + n in days.get(u.tg_user_id, set()))
        return {"of": len(base), "back": back, "pct": round(100 * back / len(base), 1) if base else None}

    return {"starts": len(users), "new_starts": len(new), "existing": len(users) - len(new),
            "picked": {w: sum(1 for u in new if u.who == w) for w in ("gummy", "baked")}, "first_action": len(active),
            "joined": sum(1 for u in new if u.joined_at), "group_action": sum(1 for u in new if u.group_acted_at),
            "goal_completions": sum(comp.get(u.tg_user_id, 0) for u in new), "goal_players": sum(1 for u in new if comp.get(u.tg_user_id)),
            "passports": passports, "claims": sum(claims.get(u.tg_user_id, 0) for u in new), "claimers": sum(1 for u in new if claims.get(u.tg_user_id)),
            "d1": kept(1), "d7": kept(7), "d30": kept(30), "spend_usd": round(spend, 2),
            "cost_per_player": round(spend / len(active), 2) if active and spend else None,
            "cost_per_passport": round(spend / passports, 2) if passports and spend else None}


# read from promote.telegram.org/guidelines and core.telegram.org/bots/blockchain-guidelines on 2026-12-02
ELIGIBILITY: list[dict[str, str]] = [
    {"rule": "4.1 The bot has a photo and an About text", "state": "fix", "note": "It has a photo. It has no About text yet: set one in BotFather before advertising."},
    {"rule": "4.2 / 4.3 The bot works by itself and isn't only a redirect", "state": "ok", "note": "The first care action happens in the bot."},
    {"rule": "3 The ad's link and any link in its text go to the same place", "state": "ok", "note": "Use one campaign link per ad."},
    {"rule": "5.6 No gaming involving prizes or goods of any value", "state": "risk",
     "note": "Daily goals pay a real token. Reviewers judge the product, not only the ad text. Ask Telegram Ads before paying, or advertise the game with claims off."},
    {"rule": "5.11 No incentivised actions", "state": "risk", "note": "A token for completing tasks can read as this. Never reward joining a group or channel."},
    {"rule": "5.9 No drugs", "state": "risk", "note": "BAKED's own Telegram group describes him as a stoner who loves getting high. Expect BAKED ads to be refused while it says so."},
    {"rule": "7 Blockchain features only on TON", "state": "ok", "note": "Applies to Mini Apps and the bots connected to one. Our bot has none. Adding a Mini App would end this exemption."},
    {"rule": "5.7 No financial promises", "state": "ok", "note": "No price, profit or trading words anywhere in the funnel."},
]
