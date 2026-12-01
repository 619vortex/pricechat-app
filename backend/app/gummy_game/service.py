"""GUMMY Life Support on Telegram: one shared GUMMY, one editable game message, buttons for everyone.

- /gummy in the community chat posts the game message once; after that /gummy replies to it (a tap jumps there). Admin › GUMMY Life
  can repost it. In preview mode (GUMMY_LIFE_MODE=preview) it only works in the owner's private chat.
- A button press answers instantly with a popup (the funny line, achievements, the Passport nudge) and updates the message, at most
  every EDIT_GAP seconds; the job (every minute) ticks the game and flushes anything waiting. The picture (an animated GIF) is only
  replaced when GUMMY's look changes; otherwise only the caption is edited. Never a new message per press.
- Caretakers linked to a Kiwi Passport get their achievements and level on the Passport (members API). Normal XP is untouched.
- pricechat.live/earn/gummy shows the same GUMMY (life_view, life.gif); his real market mood (DEX trades) feeds the game's events.
- No payments, wagering or prizes: points, titles and cosmetics only."""

from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import engine, sprite
from app.models.gummy_life import GgPlayer

log = logging.getLogger(__name__)
KEY = "gummy_life"
PREFIX = "gg:"
COMMANDS = {"/gummy"}
EDIT_GAP = 4.0  # seconds between edits of the game message (Telegram allows ~20 a minute in a group)
REFRESH = 600  # the job re-edits at least every 10 minutes while something on it changes by time alone (boss timer, decay)


def mode(settings: Any) -> str:
    return str(getattr(settings, "gummy_life_mode", "off") or "off")


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    st = db.get(ExSetting, KEY)
    if st is None:
        now = time.time()
        rnd = engine.Rnd(int(now))
        st = ExSetting(key=KEY, value={"game": engine.new_state(now, rnd), "rng": rnd.a, "msg": None}, updated_at=utcnow())
        db.add(st)
        db.flush()
    return st


def load(db: Session) -> tuple[Any, dict[str, Any], engine.Rnd]:
    import copy

    row = _row(db)
    v = copy.deepcopy(dict(row.value or {}))  # a deep copy: editing the stored dict in place would make the save look like no change
    return row, v, engine.Rnd(int(v.get("rng") or 1))


def save(db: Session, row: Any, v: dict[str, Any], rnd: engine.Rnd) -> None:
    v["rng"] = rnd.a
    row.value, row.updated_at = {**v}, utcnow()  # a new dict: JSON columns save on reassignment
    db.flush()


def players(db: Session) -> tuple[dict[str, dict[str, Any]], dict[str, GgPlayer]]:
    rows = {str(p.tg_user_id): p for p in db.scalars(select(GgPlayer))}
    import copy

    return {k: {**engine.new_player(r.name), **copy.deepcopy(r.data or {})} for k, r in rows.items()}, rows


def _store_players(db: Session, ps: dict[str, dict[str, Any]], rows: dict[str, GgPlayer], touched: set[str]) -> None:
    for uid in touched:
        p = ps[uid]
        r = rows.get(uid)
        if r is None:
            r = GgPlayer(tg_user_id=int(uid), name=p["name"][:64], data={})
            db.add(r)
            rows[uid] = r
        r.name, r.points, r.data, r.updated_at = p["name"][:64], int(p["points"]), dict(p), utcnow()
        if r.member_id is None:
            from app.members.gummy_welcome import member_of_tg

            m = member_of_tg(db, int(uid))
            r.member_id = m.id if m else None


def look(game: dict[str, Any], now: float) -> str:
    return f"{game['stage']}:{engine.condition(game, now)}"


def _gif(lk: str) -> bytes:
    stage, cond = lk.split(":")
    return sprite.gif(int(stage), cond)


async def _market_mood() -> str | None:
    try:
        from app.earn import gummy_market

        data = await gummy_market.market()
        return gummy_market.mood_of(data.get("trades_1h")) if data else None
    except Exception:  # noqa: BLE001 - the game never depends on DEX Screener
        return None


# --- the message ----------------------------------------------------------------------------------------------------------------


async def post(db: Session, client: Any, chat_id: int) -> int | None:
    """Post the game message in this chat (the previous one, if any, loses its buttons)."""
    row, v, rnd = load(db)
    now = time.time()
    engine.tick(v["game"], now, rnd)
    old = v.get("msg")
    lk = look(v["game"], now)
    sent = await client.send_animation(chat_id, _gif(lk), engine.caption(v["game"], now), engine.buttons(v["game"], PREFIX), html=True, silent=True)
    mid = (sent or {}).get("message_id")
    chat_obj = (sent or {}).get("chat") or {}
    real = chat_obj.get("id", chat_id)  # @username -> the numeric id Telegram answered with (edits use it)
    uname = chat_obj.get("username") or (str(chat_id)[1:] if str(chat_id).startswith("@") else None)
    link = f"https://t.me/{uname}/{mid}" if uname and mid else None
    v["msg"] = {"chat": real, "id": mid, "look": lk, "edited": now, "rev": v["game"]["rev"], "dirty": False, "link": link}
    save(db, row, v, rnd)
    db.commit()
    if old and old.get("id"):
        try:
            await client.edit_caption(old["chat"], old["id"], "🍬 GUMMY moved: the game is in the newest message.", [], html=True)
        except Exception:  # noqa: BLE001
            pass
    return mid


async def flush(db: Session, client: Any, force: bool = False) -> bool:
    """Edit the game message if something changed (and the last edit was EDIT_GAP ago). True when it was edited."""
    row, v, rnd = load(db)
    msg = v.get("msg")
    if not msg or not msg.get("id"):
        return False
    now = time.time()
    lk = look(v["game"], now)
    changed = msg.get("dirty") or v["game"]["rev"] != msg.get("rev") or lk != msg.get("look") or now - msg.get("edited", 0) >= REFRESH
    if not changed and not force:
        return False
    if now - msg.get("edited", 0) < EDIT_GAP and not force:
        msg["dirty"] = True
        save(db, row, v, rnd)
        db.commit()
        return False
    cap, btns = engine.caption(v["game"], now), engine.buttons(v["game"], PREFIX)
    try:
        if lk != msg.get("look"):
            await client.edit_animation(msg["chat"], msg["id"], _gif(lk), cap, btns, html=True)
        else:
            await client.edit_caption(msg["chat"], msg["id"], cap, btns, html=True)
    except Exception as exc:  # noqa: BLE001 - "message is not modified", rate limits: try again next time
        if "not modified" not in str(exc):
            log.info("GUMMY Life message not edited (%s)", type(exc).__name__)
            msg["dirty"] = True
            save(db, row, v, rnd)
            db.commit()
            return False
    msg.update(look=lk, edited=now, rev=v["game"]["rev"], dirty=False)
    save(db, row, v, rnd)
    db.commit()
    return True


# --- Telegram -------------------------------------------------------------------------------------------------------------------


def is_ours(text: str) -> bool:
    return text.strip().split()[0].split("@")[0].lower() in COMMANDS if text.strip() else False


def target_chat(db: Session, settings: Any) -> int | str | None:
    """Where the game message lives: GUMMY_LIFE_CHAT (e.g. @thegummyonsolana) or the Price Chat community group."""
    chat = str(getattr(settings, "gummy_life_chat", "") or "").strip()
    if chat:
        return chat
    from app.community.reconnect import community_ids

    return community_ids(db)[0]


def _allowed_chat(db: Session, settings: Any, chat_id: int, user_id: int) -> bool:
    if mode(settings) == "preview":
        from app.members.gummy_welcome import is_owner_tg

        return chat_id > 0 and is_owner_tg(db, user_id)
    from app.community.reconnect import community_ids

    return int(chat_id) in community_ids(db)[1]


async def handle_command(db: Session, client: Any, settings: Any, chat_id: int, user_id: int, group: bool, reply_to: int | None) -> bool:
    """/gummy. True when answered."""
    if mode(settings) == "off":
        return False
    if not _allowed_chat(db, settings, chat_id, user_id):
        if not group:
            await client.send_message(chat_id, "🍬 GUMMY lives in the Price Chat group: t.me/thepricechat. Type /gummy there.")
        return True
    _, v, _ = load(db)
    msg = v.get("msg")
    if msg and msg.get("chat") == chat_id and msg.get("id"):
        await client.send_message(chat_id, "🍬 GUMMY is right here ↑ (tap the message above)", reply_to=msg["id"])
        return True
    if msg and msg.get("id") and msg.get("link"):  # he lives in another group (the GUMMY group)
        await client.send_message(chat_id, f"🍬 GUMMY lives here: {msg['link']}", reply_to=reply_to)
        return True
    await post(db, client, chat_id)
    return True


def _nudge(db: Session, settings: Any, uid: int, p: dict[str, Any], now: float) -> str | None:
    """Once a day, for caretakers without a Passport, while the GUMMY welcome campaign is visible."""
    from app.members import gummy_welcome

    if gummy_welcome.member_of_tg(db, uid) is not None or p.get("nudged") == engine.day_key(now):
        return None
    if not gummy_welcome.visible(settings, gummy_welcome.is_owner_tg(db, uid)):
        return None
    p["nudged"] = engine.day_key(now)
    return engine.RULES["passport_nudge"]


async def handle_callback(db: Session, client: Any, settings: Any, cq: dict[str, Any]) -> None:
    data = str(cq.get("data") or "")
    action = data[len(PREFIX):]
    frm = cq.get("from") or {}
    uid = int(frm.get("id") or 0)
    name = (frm.get("first_name") or frm.get("username") or "Someone")[:24]
    if mode(settings) == "off" or not uid:
        await client.answer_callback(cq.get("id"), "GUMMY is resting. Back soon.")
        return
    now = time.time()
    if action == "help":
        await client.answer_callback(cq.get("id"), engine.HELP, alert=True)
        return
    ps, rows = players(db)
    if action == "top":
        await client.answer_callback(cq.get("id"), engine.leaderboard(ps, now, str(uid)), alert=True)
        return
    row, v, rnd = load(db)
    out = engine.act(v["game"], ps, str(uid), name, action, now, rnd)
    touched = {str(uid)} | {h for h in ps if h in rows and ps[h].get("boss_wins") != (rows[h].data or {}).get("boss_wins", 0)}
    nudge = _nudge(db, settings, uid, ps[str(uid)], now) if out["ok"] else None
    _store_players(db, ps, rows, touched)
    save(db, row, v, rnd)
    db.commit()
    text = out["toast"]
    for key in out["new_achievements"]:
        a = engine.RULES["achievements"][key]
        text += f"\n🏅 Achievement: {a['name']} (title: {a['title']})"
    if nudge:
        text += "\n\n" + nudge
    await client.answer_callback(cq.get("id"), text[:200], alert=bool(out["new_achievements"] or nudge))
    if out["ok"]:
        await _to_chat(db, client, [out["toast"]], out["announce"])
        await flush(db, client)


async def _to_chat(db: Session, client: Any, actions: list[str], moments: list[str]) -> None:
    """The ticker and the big moments in the chat (app/gummy_game/chat.py). Never raises."""
    from app.gummy_game import chat

    try:
        row, v, rnd = load(db)
        for line in actions:
            await chat.on_action(db, client, v, line)
        await chat.announce(client, v, moments)
        save(db, row, v, rnd)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("GUMMY chat activity skipped (%s)", type(exc).__name__)


async def on_buys(db: Session, client: Any, settings: Any, usds: list[float]) -> int:
    """GUMMY purchases seen on Solana this minute (app/earn/gummy_trades): each feeds him (engine.chain_buy). Returns lines said."""
    if mode(settings) == "off" or not usds:
        return 0
    row, v, rnd = load(db)
    lines = [x for x in (engine.chain_buy(v["game"], u, time.time(), rnd) for u in usds) if x]
    said = len(lines)
    save(db, row, v, rnd)
    db.commit()
    if lines and client is not None:
        await _to_chat(db, client, lines, [])
    if said and client is not None:
        await flush(db, client)
    return said


async def tick_job(db: Session, client: Any, settings: Any) -> dict[str, Any]:
    """Every minute: time passes for GUMMY (decay, events, the boss, the mission), then the message is brought up to date."""
    if mode(settings) == "off":
        return {"mode": "off"}
    mood = await _market_mood()
    row, v, rnd = load(db)
    today = engine.day_key(time.time())
    crowned = None
    if v["game"].get("crowned") is None:
        v["game"]["crowned"] = today - 1  # nobody is crowned for the days before the game existed
    elif v["game"]["crowned"] < today - 1:
        ps, _ = players(db)
        crowned = engine.crown(v["game"], ps, today - 1)
    if mode(settings) == "live" and client is not None and not (v.get("msg") or {}).get("id"):
        chat = target_chat(db, settings)
        if chat:  # launch: the first run posts the game message by itself
            try:
                await post(db, client, chat)
                return {"posted": str(chat)}
            except Exception as exc:  # noqa: BLE001 - e.g. the bot can't post there yet: try again next minute
                log.warning("GUMMY Life message not posted in %s (%s: %s)", chat, type(exc).__name__, str(exc)[:160])
                return {"post_failed": type(exc).__name__}
    said = engine.tick(v["game"], time.time(), rnd, mood) + ([crowned] if crowned else [])
    if client is not None:  # big moments in the chat (boss, death, crown...) and any ticker edit still waiting
        from app.gummy_game import chat

        try:
            await chat.announce(client, v, said)
            await chat.flush_ticker(client, v)
        except Exception as exc:  # noqa: BLE001
            log.info("GUMMY chat activity not sent (%s)", type(exc).__name__)
    save(db, row, v, rnd)
    db.commit()
    edited = await flush(db, client) if client is not None else False
    return {"said": len(said), "edited": edited}


# --- pricechat.live (earn/gummy and the Passport) ---------------------------------------------------------------------------------


def life_view(db: Session) -> dict[str, Any]:
    """The shared GUMMY for pricechat.live/earn/gummy: the same numbers and look as the Telegram message."""
    row, v, rnd = load(db)
    now = time.time()
    g = v["game"]
    engine.tick(g, now, rnd)  # read-only view: the tick is not saved here (the job owns time)
    boss = None
    if g["boss"]:
        bd = next(b for b in engine.RULES["boss"]["list"] if b["key"] == g["boss"]["key"])
        boss = {"name": bd["name"], "emoji": bd["emoji"], "hp": g["boss"]["hp"], "max": g["boss"]["max"], "ends_at": g["boss"]["ends_at"]}
    msg = v.get("msg") or {}
    return {"stats": {k: round(g["stats"][k]) for k in engine.STATS}, "dead": g["dead"], "cause": g["cause"], "deaths": g["deaths"],
            "revives": g["revives"], "stage": g["stage"], "stage_name": engine.RULES["evolutions"][g["stage"]]["name"],
            "condition": engine.condition(g, now), "look": look(g, now), "age_days": engine.age_days(g, now) + 1,
            "evo_xp": int(g["evo_xp"]), "boss": boss, "mission": g["mission"], "feed": g["feed"], "asleep": engine.is_night(now),
            "play_url": msg.get("link") or "https://t.me/thepricechat"}


def member_view(db: Session, member_id: int) -> dict[str, Any] | None:
    """A Passport member's caretaker record (achievements, title, level), when their linked Telegram account has played."""
    r = db.scalar(select(GgPlayer).where(GgPlayer.member_id == member_id))
    if r is None:
        from app.members.gummy_welcome import telegram_of
        from app.models.members import Member

        m = db.get(Member, member_id)
        tg = telegram_of(db, m) if m else None
        r = db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == int(tg.platform_user_id))) if tg else None
    if r is None:
        return None
    p = {**engine.new_player(r.name), **(r.data or {})}
    lv = engine.level_of(p["points"])
    nxt = engine.RULES["levels"][lv] if lv < len(engine.RULES["levels"]) else None
    return {"points": p["points"], "level": lv, "next_level_at": nxt, "title": engine.title_of(p), "counts": p["counts"],
            "achievements": [{"key": k, **{f: engine.RULES["achievements"][k][f] for f in ("name", "title")}} for k in p["achievements"]],
            "locked": [{"key": k, "name": a["name"], "need": a["need"]} for k, a in engine.RULES["achievements"].items() if k not in p["achievements"]]}
