"""The Telegram Ads onboarding funnel (owner, 2026-12-02), in the existing bot. TG_ADS_MODE: off | preview (only the owner's Telegram) | live.

t.me/<bot>?start=ad_<g|b|c>_<campaign>   (GUMMY, BAKED, or both to choose from)
  The ad's own screen: one button a bear, and the tap that chooses him is already the first care -> his reaction, the team and today's score ->
  his community and the pinned game. 🎯 shows today's goals, the score and who can get a reward, in plain words.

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
HELLO = {"gummy": "<b>You've got GUMMY.</b>\n💭 “{thought}”", "baked": "<b>You've got BAKED.</b>\n💭 “{thought}”"}
PICK = "<b>GUMMY VS BAKED</b>\nOne tap: choose your bear and look after him."
# the advertisements, each with its own link, first screen and picture (a code with digits after it is the same ad: vs2 for a second channel)
CONCEPTS: dict[str, dict[str, str]] = {
    "vs": {"who": "both", "name": "GUMMY VS BAKED", "title": "GUMMY vs BAKED", "screen": PICK,
           "ad": "Two pixel bears, one game. GUMMY is always dramatic. BAKED never leaves the couch. Pick your bear and look after it with a whole team."},
    "save": {"who": "gummy", "name": "Save GUMMY", "title": "Save GUMMY", "screen": "<b>Save GUMMY</b>\nHe's very dramatic. One tap helps.",
             "ad": "GUMMY is a very dramatic pixel bear. He needs a snack, a hug and a lot of patience. Help him in one tap, then join the people who keep him going."},
    "retro": {"who": "both", "name": "Pocket pet nostalgia", "title": "The pocket pet is back", "screen": "<b>The pocket pet is back</b>\nThis time you share it. One tap looks after your bear.",
              "ad": "A pocket pet like the ones from the nineties, only this one is shared. Feed it, wash it, keep it happy together. Choose GUMMY or BAKED."},
}
AD_LIMIT = 160  # Telegram's limit for the ad text (guidelines 1)
ICON = {"gummy": "🍬", "baked": "💚"}
AFTER = "\n\nYou're TEAM {name} until Sunday. It already counts."
AFTER_FREE = "\n\nIt already counts for TEAM {name}."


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
    made = dict(_value(db).get("campaigns") or {})
    return {**made, **{k: {"who": c["who"], "name": c["name"], "spend_usd": 0.0} for k, c in CONCEPTS.items() if k not in made}}


def concept(code: str) -> str:
    c = code.rstrip("0123456789")
    return c if c in CONCEPTS else "vs"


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
    if campaigns(db).get(code, {}).get("who", who) != who:
        raise ValueError("That code is already used for another bear.")
    c[code] = {"who": who, "name": name.strip()[:60] or code, "spend_usd": round(float(spend_usd), 2), "created_at": (c.get(code) or {}).get("created_at") or utcnow().isoformat()}
    db.merge(ExSetting(key=KEY, value={**v, "campaigns": c}, updated_at=utcnow()))
    db.commit()


def link(db: Session, code: str, who: str) -> str:
    from app.telegram.ingestion import get_bot_state

    return f"https://t.me/{get_bot_state(db).bot_username or 'cryptopricechatbot'}?start=ad_{LETTER[who]}_{code}"


# --- the pictures ----------------------------------------------------------------------------------------------------------------------------------


def welcome_gif(which: str = "vs") -> bytes:
    from app.gummy_game import ads_art

    return ads_art.first(which)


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


def _kb_pick(db: Session, first: str = "gummy") -> list[list[dict[str, str]]]:
    """One big button a bear: what he wants most right now. Pressing it chooses him and looks after him."""
    from app.gummy_game import service

    rows = []
    for w in (("baked", "gummy") if first == "baked" else ("gummy", "baked")):
        with characters.use(w) as c:
            _, v, _ = service.load(db)
            g, now = v["game"], time.time()
            rows.append([_care_button(care(g, now)[0], w, g, now, f"{ICON[w]} {c.name}: ", "danger" if w == "gummy" else "success")])
    return rows


def care(g: dict[str, Any], now: float) -> list[str]:
    """Four kinds of care, what he wants most first."""
    from app.gummy_game import pet

    if g["dead"]:
        return ["revive"]
    if not pet.on(g):
        return ["feed", "heal", "slap", "exercise"]
    want, acts = pet.need(g, now)[0], pet.actions(g, now)
    return ([want] + [a for a in acts if a != want] if want else acts)[:4]


def _care_button(a: str, who: str, g: dict[str, Any], now: float, label: str = "", style: str = "") -> dict[str, str]:
    from app.gummy_game import pet

    b = {**pet.button(g, a, now, "")} if pet.on(g) and a not in ("revive", "feed") else {"text": f"{engine.RULES['actions'][a]['emoji']} {engine.RULES['actions'][a]['label']}"}
    b.pop("style", None)
    return {**b, "text": label + b["text"], "callback_data": f"{PREFIX}act:{who}:{a}", **({"style": style} if style else {})}


def meet(db: Session, who: str) -> tuple[bytes, str, list[list[dict[str, str]]]]:
    from app.gummy_game import ads_art, pet, service

    with characters.use(who):
        _, v, _ = service.load(db)
        g, now = v["game"], time.time()
        thought = pet.need(g, now)[1] if pet.on(g) else engine.text("ads_thought", "Is anybody out there? Anybody with snacks?")
        row = [_care_button(a, who, g, now, style="success" if i == 0 else "") for i, a in enumerate(care(g, now)[:3])]
        kb = [row[:1], row[1:], [{"text": "↩️ Other bear", "callback_data": f"{PREFIX}sides:{who}"}]]
        return ads_art.bear(who, g, now), HELLO[who].format(thought=thought), [r for r in kb if r]


def first_screen(db: Session, code: str, who: str) -> tuple[bytes, str, list[list[dict[str, str]]]]:
    """What the advertisement promised: its own picture and words. Save GUMMY helps him straight away (BAKED is one tap away)."""
    from app.gummy_game import service

    k = concept(code)
    if k != "save":
        return welcome_gif(k), CONCEPTS[k]["screen"], _kb_pick(db, who)
    with characters.use("gummy"):
        _, v, _ = service.load(db)
        g, now = v["game"], time.time()
        help_ = _care_button(care(g, now)[0], "gummy", g, now, "SAVE GUMMY: ", "danger")
    return welcome_gif(k), CONCEPTS[k]["screen"], [[help_], [{"text": "💚 I'd rather have BAKED", "callback_data": f"{PREFIX}pick:baked"}]]


async def start(db: Session, client: Any, settings: Any, chat_id: int, uid: int, payload: str) -> None:
    """/start ad_g_code (a private chat; the person pressed Start)."""
    m = START.match(payload)
    if not m or not open_for(db, settings, uid):
        return
    who, code = WHO[m[1]], m[2]
    r = record_start(db, uid, who, code)
    db.commit()
    mine = _side(db, settings, uid)
    if mine:  # they're on a team already: straight to it
        with characters.use(mine) as c:
            _, v, _ = service_load(db)
            gif = ads_bear(mine, v["game"], time.time())
            text, kb = f"<b>You're TEAM {c.name}.</b>" + _score_line(db, settings), _kb_done(c, v)
        await client.send_animation(chat_id, gif, text, kb, html=True)
        return
    gif, text, kb = first_screen(db, code, who)
    await client.send_animation(chat_id, gif, text, kb, html=True)
    await _members_before(db, client, r)  # after the screen: nobody waits for it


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
        await client.edit_animation(chat["id"], msg["message_id"], welcome_gif(), PICK, _kb_pick(db, who), html=True)
        return
    if parts[0] == "today":  # today's goals, the score and the reward, as its own message
        await client.answer_callback(cq.get("id"), "")
        with characters.use(who) as c:
            _, v, _ = service_load(db)
            await client.send_message(chat["id"], today_text(db, settings, uid), _kb_done(c, v, False), html=True)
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
        feed, first = [str(x) for x in g.get("feed") or ["He noticed."]], str((cq.get("from") or {}).get("first_name") or "")[:24]
        line = _esc(next((x for x in reversed(feed) if first and first in x), feed[-1]))  # what they just did, not a boss that walked in
        from app.gummy_game import ads_art

        text = f"<b>{line}</b>" + (AFTER if _side(db, settings, uid) else AFTER_FREE).format(name=c.name) + _score_line(db, settings)
        kb = _kb_done(c, v)
        await client.edit_animation(chat["id"], msg["message_id"], ads_art.bear(who, g, now, cared=True), text[:1000], kb, html=True)


def service_load(db: Session) -> tuple[Any, dict[str, Any], Any]:
    from app.gummy_game import service

    return service.load(db)


def ads_bear(who: str, g: dict[str, Any], now: float) -> bytes:
    from app.gummy_game import ads_art

    return ads_art.bear(who, g, now)


def _side(db: Session, settings: Any, uid: int) -> str | None:
    """The team they play for this season (None: not yet, they may still choose)."""
    from app.gummy_game import league, teams

    return teams.team(db, uid) if league.mode(settings) == "live" and not teams.can_choose(db, uid, time.time()) else None


def _score_line(db: Session, settings: Any) -> str:
    from app.gummy_game import league

    return f"\n{league.lead(db)}" if league.mode(settings) == "live" else ""


def _kb_done(c: Any, v: dict[str, Any], more: bool = True) -> list[list[dict[str, str]]]:
    kb: list[list[dict[str, str]]] = [[{"text": f"{c.emoji} PLAY WITH TEAM {c.name}", "url": _group(v), "style": "success"}]]
    return [*kb, [{"text": "🎯 Goals and score", "callback_data": f"{PREFIX}today:{c.key}"}]] if more else kb


def today_text(db: Session, settings: Any, uid: int) -> str:
    """Goals, team score and reward in plain words (for the character in use)."""
    from app.gummy_game import goals, league, service

    c, now = characters.current(), time.time()
    out: list[str] = []
    if goals.mode(settings) != "off":
        _, v, _ = service.load(db)
        ps, _ = service.players(db)
        p = ps.get(str(uid)) or engine.new_player("")
        g = goals.ensure(v["game"], p, str(uid), now)  # shown, not saved: the first counted care saves the same ones
        done, total = goals.tally(g)
        acts = engine.RULES["actions"]
        out += [f"🎯 <b>Your goals today: {done} of {total}</b>",
                *(f"{'✅' if g['done'].get(a, 0) >= n else '⬜'} {acts[a]['emoji']} {acts[a]['label']}" + (f" {min(n, g['done'].get(a, 0))}/{n}" if n > 1 else "") for a, n in g["need"].items()), ""]
    if league.mode(settings) == "live":
        out += ["⚔️ <b>The match</b>", league.lead(db), "Every day is worth 100 points and the better bear takes the day. Most days by Sunday wins the season.", ""]
    if goals.mode(settings) != "off":
        out += goals.reward_lines(db, settings, p, str(uid), now)
    return "\n".join(out).strip() or f"Look after {c.name} with everybody in his group."


async def _members_before(db: Session, client: Any, r: Any) -> None:
    """Which groups they were in before the ad: joining those isn't the ad's doing."""
    if r is None or r.existing or "before" in (r.data or {}):
        return
    before = []
    for c in characters.ALL.values():
        try:
            m = await client.get_chat_member("@" + c.links["telegram"].rsplit("/", 1)[-1], r.tg_user_id)
            if _is_in(m):
                before.append(c.key)
        except Exception:  # noqa: BLE001 - never been there, or Telegram can't tell
            pass
    r.data = {**(r.data or {}), "before": before}
    db.commit()


def _is_in(m: dict[str, Any]) -> bool:
    return m.get("status") in ("member", "administrator", "creator") or (m.get("status") == "restricted" and bool(m.get("is_member")))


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
        if characters.current().key not in ((r.data or {}).get("before") or []):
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
    due = [r for r in rows if c.key not in ((r.data or {}).get("before") or []) and now - float((r.data or {}).get("checked") or 0) >= JOIN_EVERY][:JOIN_CHECKS]
    chat = "@" + c.links["telegram"].rsplit("/", 1)[-1]
    n = 0
    for r in due:
        r.data = {**(r.data or {}), "checked": now}
        try:
            m = await client.get_chat_member(chat, r.tg_user_id)
            if _is_in(m):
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

    secs = sorted((_aware(u.acted_at) - _aware(u.started_at)).total_seconds() for u in active)
    return {"first_care_seconds": round(secs[len(secs) // 2], 1) if secs else None, "under_30s": sum(1 for x in secs if x <= 30), "starts": len(users), "new_starts": len(new), "existing": len(users) - len(new),
            "picked": {w: sum(1 for u in new if u.who == w) for w in ("gummy", "baked")}, "first_action": len(active),
            "joined": sum(1 for u in new if u.joined_at), "in_group_before": sum(1 for u in new if (u.data or {}).get("before")), "group_action": sum(1 for u in new if u.group_acted_at),
            "goal_completions": sum(comp.get(u.tg_user_id, 0) for u in new), "goal_players": sum(1 for u in new if comp.get(u.tg_user_id)),
            "passports": passports, "claims": sum(claims.get(u.tg_user_id, 0) for u in new), "claimers": sum(1 for u in new if claims.get(u.tg_user_id)),
            "d1": kept(1), "d7": kept(7), "d30": kept(30), "spend_usd": round(spend, 2),
            "cost_per_player": round(spend / len(active), 2) if active and spend else None,
            "cost_per_passport": round(spend / passports, 2) if passports and spend else None}


# read from promote.telegram.org/guidelines and core.telegram.org/bots/blockchain-guidelines on 2026-12-02
ELIGIBILITY: list[dict[str, str]] = [
    {"rule": "1 The ad is a text of up to 160 characters and a button", "state": "ok", "note": "All three ads fit. The public rules say nothing about pictures or video in the ad itself."},
    {"rule": "2 No line breaks, lists, excessive capitals or emoji", "state": "ok", "note": "Plain sentences, no emoji; capitals only in the bears' names."},
    {"rule": "3 A bot link may carry a start parameter", "state": "ok", "note": "Each ad has its own link. Nothing else is linked in the text."},
    {"rule": "4.1 The bot has a photo and an About text", "state": "fix", "note": "It has a photo. Its public page shows no About text: set one in BotFather before advertising."},
    {"rule": "4.2 / 4.3 The bot works by itself, matches the ad and isn't only a redirect", "state": "ok", "note": "Same title and picture as the ad; the first care happens in the bot."},
    {"rule": "5.3 No third-party trademarks", "state": "ok", "note": "Tamagotchi is a registered brand, so no ad or first screen says it: 'pocket pet'."},
    {"rule": "5.4 No scare tactics, personal questions or comparing with another brand", "state": "ok", "note": "Both bears are ours. GUMMY is 'dramatic', not dying; no questions about the reader."},
    {"rule": "5.6 No gaming involving prizes or goods of any value", "state": "risk",
     "note": "The ads and the screens up to the group never mention rewards; the optional Goals and score page explains GUMMY's. His daily goals pay a real token: ask Telegram Ads before paying, or advertise with claims off."},
    {"rule": "5.11 No incentivised actions", "state": "risk", "note": "A token for completing tasks can read as this. Never reward joining a group or channel."},
    {"rule": "5.9 No drugs", "state": "risk", "note": "BAKED's own Telegram group describes him as a stoner who loves getting high. Expect ads that lead there to be refused while it says so."},
    {"rule": "Blockchain rules: TON only, for bots with a Mini App", "state": "ok", "note": "Our bot has no Mini App, so it's exempt. Adding one would end this exemption."},
    {"rule": "5.7 No financial promises", "state": "ok", "note": "No price, profit or trading words anywhere in the funnel."},
]
