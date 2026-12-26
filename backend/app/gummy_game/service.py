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

import functools
import json
import logging
import random
import time
from html import escape as html_escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, engine, sprite

log = logging.getLogger(__name__)
KEY = "gummy_life"
PREFIX = "gg:"
COMMANDS = {"/gummy"}  # GUMMY's (KEY, PREFIX, COMMANDS are his; any other character's are in characters.py)
LOST_REPOST_GAP = 600  # a deleted game message is replaced at most once every 10 minutes
EDIT_GAP = 4.0  # seconds between edits of the game message (Telegram allows ~20 a minute in a group)
REFRESH = 600  # the job re-edits at least every 10 minutes while something on it changes by time alone (boss timer, decay)


def mode(settings: Any) -> str:
    return str(characters.setting(settings, "life_mode", "off"))


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    key = characters.current().state_key
    st = db.get(ExSetting, key)
    if st is None:
        now = time.time()
        rnd = engine.Rnd(int(now))
        st = ExSetting(key=key, value={"game": engine.new_state(now, rnd), "rng": rnd.a, "msg": None}, updated_at=utcnow())
        db.add(st)
        db.flush()
    return st


def load(db: Session) -> tuple[Any, dict[str, Any], engine.Rnd]:
    import copy

    row = _row(db)
    v = copy.deepcopy(dict(row.value or {}))  # a deep copy: editing the stored dict in place would make the save look like no change
    if v.get("game"):
        now = time.time()
        g = v["game"]
        g["crowd"] = crowd(v, now)
        g["no_bosses"] = not engine.BOSSES  # boss battles paused (engine.BOSSES)
        from app.gummy_game import pet

        pet.upgrade(g, now)  # G2: a game saved before it loads without loss (new keys get defaults)
        g["today_n"] = {"day": engine.day_key(now), "n": len(((v.get("daily") or {}).get(str(engine.day_key(now))) or {}).get("players") or [])}
        equal_rules(g)
        from app.gummy_game import simple

        if simple.mode() == "live":  # GAME_SIMPLE (simple.py): everything that shows the game reads it from here
            g["simple"] = True
        else:
            g.pop("simple", None)
    return row, v, engine.Rnd(int(v.get("rng") or 1))


def equal_rules(g: dict[str, Any], strategic: bool = False) -> None:
    """G2 (owner, 2026-12-05: "Equal underlying rules for both characters"): while the pet is on, both bears drain at the same speed, their
    random events are words only and their likes don't change numbers (engine.tick, pet.tick, pet.after_act read these). Off: as before
    (the strategic League's equal drain while LEAGUE_STRATEGY is live)."""
    from app.gummy_game import pet, strategy

    if pet.on(g):
        g["equal"] = True
        g["equal_decay"] = dict(pet.EQUAL_DECAY)
        return
    g.pop("equal", None)
    strategy.equalize(g, strategic)


def crowd(v: dict[str, Any], now: float) -> float | None:
    """Caretakers on a typical recent day: the middle of the last three whole days (a day nobody came counts as 0). None before the first whole day."""
    from statistics import median

    daily, today = v.get("daily") or {}, engine.day_key(now)
    first = min((int(k) for k in daily), default=today)
    seen = [len((daily.get(str(d)) or {}).get("players") or []) for d in range(max(first, today - 3), today)]
    return float(median(seen)) if seen else None


def save(db: Session, row: Any, v: dict[str, Any], rnd: engine.Rnd) -> None:
    v["rng"] = rnd.a
    row.value, row.updated_at = {**v}, utcnow()  # a new dict: JSON columns save on reassignment
    db.flush()


def _merge(base: Any, mine: Any, theirs: Any) -> Any:
    """Three-way merge for the minute job (tick_job): what the job changed (base -> mine) laid over the game as saved now (theirs), so a
    tap saved while the job awaited the network is kept. Numbers both sides changed add up (decay + a feed), lists keep the other side's
    new items, anything else the job changed wins."""
    if mine == base or theirs == mine:
        return theirs
    if theirs == base:
        return mine
    if isinstance(base, dict) and isinstance(mine, dict) and isinstance(theirs, dict):
        out = dict(theirs)
        for k in set(mine) | set(base):
            if k not in mine:
                if k in out and out[k] == base.get(k):
                    out.pop(k)  # the job removed it and nobody else changed it
            elif k not in out or k not in base:
                out[k] = mine[k] if k not in out else _merge(None, mine[k], out[k])
            else:
                out[k] = _merge(base[k], mine[k], out[k])
        return out
    num = (int, float)
    if all(isinstance(x, num) and not isinstance(x, bool) for x in (base, mine, theirs)):
        return theirs + (mine - base)
    if isinstance(mine, list) and isinstance(theirs, list):
        old = base if isinstance(base, list) else []
        return mine + [x for x in theirs if x not in old and x not in mine]
    return mine


def _save_job(db: Session, row: Any, base: dict[str, Any], v: dict[str, Any], rnd: engine.Rnd) -> dict[str, Any]:
    """The minute job's save: re-read the game (locked until the commit that follows) and keep whatever was saved since the job loaded it
    (a tap, a reaction), with the job's own changes on top. No await between this and the commit."""
    import copy

    db.refresh(row, with_for_update=True)
    cur = copy.deepcopy(dict(row.value or {}))
    if cur != base:
        cur.pop("rng", None)
        v = _merge(base, v, cur)
        g = v.get("game") or {}
        for k in engine.RULES.get("max") or {}:
            if k in (g.get("stats") or {}):
                engine._clamp(g, k)
    save(db, row, v, rnd)
    return v


def players(db: Session) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    rows = {str(p.tg_user_id): p for p in db.scalars(select(characters.player_model()))}
    import copy

    return {k: {**engine.new_player(r.name), **copy.deepcopy(r.data or {})} for k, r in rows.items()}, rows


def _store_players(db: Session, ps: dict[str, dict[str, Any]], rows: dict[str, Any], touched: set[str]) -> None:
    for uid in touched:
        p = ps[uid]
        r = rows.get(uid)
        if r is None:
            r = characters.player_model()(tg_user_id=int(uid), name=p["name"][:64], data={})
            db.add(r)
            rows[uid] = r
        r.name, r.points, r.data, r.updated_at = p["name"][:64], int(p["points"]), dict(p), utcnow()
        if r.member_id is None:
            from app.members.gummy_welcome import member_of_tg

            m = member_of_tg(db, int(uid))
            r.member_id = m.id if m else None


def controls(db: Session) -> dict[str, Any]:
    """The owner's switches for this character (Admin): paused (the whole game), trades (buy / sell posts), duo (visits and the weekly match)."""
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, characters.current().state_key)
    return {"paused": False, "trades": True, "duo": True, "comedy": True, **(((row.value or {}).get("controls") or {}) if row is not None else {})}


def game_paused(db: Session) -> bool:
    return bool(controls(db)["paused"])


def look(game: dict[str, Any], now: float) -> str:
    """stage:condition, plus ":k" while a Passport member's kiwi sticker is on the picture (":kiwi:outfit:v" while the other character visits)."""
    from app.gummy_game import pet

    if pet.on(game):
        lk = pet.look(game, now)
        if not _pixel():
            return lk
        from app.gummy_game import levels

        return lk + "/n" + needs_code(game) + ("." + levels.code(game, now) if levels.on(game) else "")
    kiwi = "k" if now < float(game.get("kiwi_until") or 0) and not game["dead"] else ""
    costume = str(game.get("costume") or "") if now < float(game.get("costume_until") or 0) else ""
    outfit = (str(game.get("outfit") or "") or costume) if not engine.is_night(now) else ""
    tail = f":{kiwi}" + (f":{outfit}" if outfit else "") if (kiwi or outfit) else ""
    if now < float(game.get("visitor_until") or 0) and not game["dead"] and not engine.is_night(now):
        tail = f":{kiwi}:{outfit}:v"
    return f"{game['stage']}:{engine.condition(game, now)}{tail}"


def _caption(game: dict[str, Any], now: float) -> str:
    from app.gummy_game import pet

    return pet.caption(game, now) if pet.on(game) else engine.caption(game, now)


def _buttons(game: dict[str, Any], now: float) -> list[list[dict[str, str]]]:
    from app.gummy_game import pet

    prefix = characters.current().prefix
    rows = pet.buttons(game, now, prefix) if pet.on(game) else engine.buttons(game, prefix)
    from app.gummy_game import goals

    from app.gummy_game import league

    top = [{"text": "🎯 My goals", "callback_data": prefix + "goals"}] if goals.mode() != "off" and not game["dead"] else []
    if now < float(game.get("join_until") or 0) and not game["dead"]:  # somebody was just asked to join the team (only while the League is on)
        from app.gummy_game import teams

        c = characters.current()
        rows = [*rows[:-1], [{"text": f"{teams.ICON[c.key]} Join TEAM {c.name}", "callback_data": prefix + "join", "style": "primary"}], rows[-1]]
    if pet.on(game) and not game["dead"]:  # goals and the League live in ☰ More now (owner, 2026-12-04: a pet, not a dashboard)
        return rows
    if league.mode() == "live":
        rows = rows[:-1] + [[*top, {"text": "⚔️ League", "callback_data": prefix + "league"}], rows[-1]]
    elif top:
        rows = rows[:-1] + [top + rows[-1]]
    return rows


# The four needs the pixel picture shows (owner, 2026-12-04: "Four visible needs inside the image"), in four steps each, so the picture is
# redrawn when a bar visibly changes and not on every point. The step's middle value is what the bar draws; under 25 is the red step.
NEEDS = ("food", "happy", "hygiene", "affection")
STEP_MID = (12, 37, 62, 87)


def _pixel() -> bool:
    try:
        from app.gummy_game import pixel_art

        return pixel_art.style() == "pixel"
    except Exception:  # noqa: BLE001 - the classic picture never depends on the pixel renderer
        return False


def needs_code(game: dict[str, Any]) -> str:
    if game.get("simple"):  # simple mode draws no need bars: "s", so a need's step never redraws the picture
        return "s"
    st = game.get("stats") or {}
    return "".join(str(min(3, max(0, int(float(st.get(k, 50) or 0) // 25)))) for k in NEEDS)


def _needs(code: str) -> dict[str, float]:
    return {k: float(STEP_MID[int(c)]) for k, c in zip(NEEDS, code) if c.isdigit() and int(c) < 4}


def _gif(lk: str) -> bytes:
    if lk.startswith("p/"):
        parts = lk.split("/")
        ncode = parts.pop()[1:] if parts[-1].startswith("n") and len(parts) > 9 else None
        needs = _needs(ncode.split(".", 1)[0]) if ncode is not None else None
        _, stage, cond, kiwi, outfit, vis, branch, react, marks, *room = parts
        if cond == "critical" and not _draws("pixel_art" if needs is not None else "art", "critical"):
            cond = "sick"  # G2's seriously ill bear, until his own picture is drawn
        if needs is not None:
            from app.gummy_game import levels, pixel_art

            lv = levels.parse(ncode.split(".", 1)[1]) if "." in ncode else None
            full = {"full": True} if ncode.startswith("s") else {}  # simple mode: no need bars, the room reaches the bottom
            return pixel_art.gif(int(stage), cond, kiwi == "k", outfit, characters.current().key, vis == "v", branch, react, marks,
                                 room[0] if room else "", needs, **({"lv": lv} if lv else {}), **full)
        react = react.split("+", 1)[0]  # a care menu's sparkle is the pixel picture's only
        from app.gummy_game import art

        return art.gif(int(stage), cond, kiwi == "k", outfit, characters.current().key, vis == "v", branch, react, marks, room[0] if room else "")
    parts = lk.split(":")
    return sprite.gif(int(parts[0]), parts[1], len(parts) > 2 and parts[2] == "k", parts[3] if len(parts) > 3 else "",
                      characters.current().key, len(parts) > 4)


@functools.lru_cache(maxsize=None)
def _draws(module: str, cond: str) -> bool:
    """Does this renderer draw the condition (its source names it)? A new one degrades to an old one until it does."""
    from pathlib import Path

    try:
        return f'"{cond}"' in (Path(__file__).parent / f"{module}.py").read_text(encoding="utf-8")
    except OSError:
        return False


async def gif(lk: str) -> bytes:
    """The picture, drawn off the event loop (it takes a second or two the first time)."""
    import asyncio

    return await asyncio.to_thread(_gif, lk)


async def _market_mood() -> str | None:
    try:
        from app.earn import gummy_market

        data = await gummy_market.market()
        return gummy_market.mood_of(data.get("trades_1h")) if data else None
    except Exception:  # noqa: BLE001 - the game never depends on DEX Screener
        return None


# --- the message ----------------------------------------------------------------------------------------------------------------


def _gone(exc: Exception) -> bool:
    s = str(exc).lower()
    return "message to edit not found" in s or "message_id_invalid" in s


async def post(db: Session, client: Any, chat_id: int) -> int | None:
    """Post the game message in this chat (the previous one, if any, loses its buttons)."""
    row, v, rnd = load(db)
    now = time.time()
    engine.tick(v["game"], now, rnd)
    old = v.get("msg")
    lk = look(v["game"], now)
    sent = await client.send_animation(chat_id, _gif(lk), _caption(v["game"], now), _buttons(v["game"], now), html=True, silent=True)
    mid = (sent or {}).get("message_id")
    chat_obj = (sent or {}).get("chat") or {}
    real = chat_obj.get("id", chat_id)  # @username -> the numeric id Telegram answered with (edits use it)
    uname = chat_obj.get("username") or (str(chat_id)[1:] if str(chat_id).startswith("@") else None)
    link = f"https://t.me/{uname}/{mid}" if uname and mid else None
    v["msg"] = {"chat": real, "id": mid, "look": lk, "edited": now, "rev": v["game"]["rev"], "dirty": False, "link": link}
    if engine.hour_of(now) >= engine.RULES["night"]["to_hour"]:
        v["wake_day"] = engine.day_key(now)  # a message posted after 07:00 is already today's fresh one
    save(db, row, v, rnd)
    db.commit()
    if old and old.get("id"):
        if old.get("pinned"):
            try:
                await client.unpin_message(old["chat"], old["id"])
            except Exception:  # noqa: BLE001
                pass
        try:
            await client.delete_message(old["chat"], old["id"])  # one game message in the chat, always
        except Exception:  # noqa: BLE001 - too old or no right to delete: it says where GUMMY went instead
            try:
                await client.edit_caption(old["chat"], old["id"], engine.text("moved", "🍬 GUMMY moved: the game is in the newest message."), [], html=True)
            except Exception:  # noqa: BLE001
                pass
    await pin(db, client)
    return mid


async def pin(db: Session, client: Any) -> bool:
    """Pin the game message silently (owner, 2026-12-02: "approve the pinned game"). Needs the bot's "pin messages" right in the group;
    without it the refusal is noted once a day in the logs and the game carries on unpinned."""
    row, v, rnd = load(db)
    msg = v.get("msg") or {}
    if not msg.get("id") or msg.get("pinned"):
        return bool(msg.get("pinned"))
    today = engine.day_key(time.time())
    if msg.get("pin_tried") == today:
        return False
    msg["pin_tried"] = today
    try:
        await client.pin_message(msg["chat"], msg["id"], silent=True)
        msg["pinned"] = True
        log.info("%s Life message pinned in %s", characters.current().name, msg["chat"])
    except Exception as exc:  # noqa: BLE001
        log.warning("%s Life message not pinned (%s: %s): give the bot the 'Pin messages' right in the group", characters.current().name, type(exc).__name__, str(exc)[:120])
    v["msg"] = msg
    save(db, row, v, rnd)
    db.commit()
    return bool(msg.get("pinned"))


async def flush(db: Session, client: Any, force: bool = False) -> bool:
    """Edit the game message if something changed (and the last edit was EDIT_GAP ago). True when it was edited."""
    row, v, rnd = load(db)
    msg = v.get("msg")
    if not msg or not msg.get("id"):
        return False
    now = time.time()
    lk = look(v["game"], now)
    if lk != msg.get("look") and (force or now - msg.get("edited", 0) >= EDIT_GAP):
        db.commit()
        await gif(lk)  # drawn first (and kept), so no tap is lost between reading the game and saving it
        db.expire_all()
        row, v, rnd = load(db)
        msg, now = v.get("msg"), time.time()
        if not msg or not msg.get("id"):
            return False
        lk = look(v["game"], now)
    mk = _menu_key(v["game"], now)
    changed = (msg.get("dirty") or v["game"]["rev"] != msg.get("rev") or lk != msg.get("look") or now - msg.get("edited", 0) >= REFRESH
               or mk != msg.get("menu", ""))
    if not changed and not force:
        return False
    if now - msg.get("edited", 0) < EDIT_GAP and not force:
        msg["dirty"] = True
        save(db, row, v, rnd)
        db.commit()
        return False
    cap, btns = _caption(v["game"], now), _buttons(v["game"], now)
    try:
        if lk != msg.get("look"):
            await client.edit_animation(msg["chat"], msg["id"], _gif(lk), cap, btns, html=True)
        else:
            await client.edit_caption(msg["chat"], msg["id"], cap, btns, html=True)
    except Exception as exc:  # noqa: BLE001 - "message is not modified", rate limits: try again next time
        if _gone(exc) and now - float(v.get("lost_repost") or 0) >= LOST_REPOST_GAP:
            # the game message was deleted in the chat (2026-12-04: every edit failed "message to edit not found"): post a new one
            log.warning("%s Life message %s is gone from the chat: posting a new game message", characters.current().name, msg["id"])
            v["lost_repost"] = now
            save(db, row, v, rnd)
            db.commit()
            return bool(await post(db, client, msg["chat"]))
        if "not modified" not in str(exc):
            log.info("%s Life message not edited (%s: %s)", characters.current().name, type(exc).__name__, str(exc)[:300])
            msg["dirty"] = True
            save(db, row, v, rnd)
            db.commit()
            return False
    msg.update(look=lk, edited=now, rev=v["game"]["rev"], dirty=False, menu=mk)
    save(db, row, v, rnd)
    db.commit()
    return True


# --- Telegram -------------------------------------------------------------------------------------------------------------------


def _menu_key(game: dict[str, Any], now: float) -> str:
    """The open care menu (care.py) and how it looks, so opening, using and closing it edits the buttons."""
    from app.gummy_game import care, levels

    if not levels.on(game):
        return ""
    m = care.menu_open(game, now)
    if not m:
        return ""
    return m + ":" + str(game["rev"]) + ":" + needs_code(game)


def is_ours(text: str) -> bool:
    return text.strip().split()[0].split("@")[0].lower() == characters.current().command if text.strip() else False


def target_chat(db: Session, settings: Any) -> int | str | None:
    """Where the game message lives: GUMMY_LIFE_CHAT (e.g. @thegummyonsolana) or the Price Chat community group."""
    chat = str(characters.setting(settings, "life_chat", "")).strip()
    if chat or characters.current().key != "gummy":  # only GUMMY falls back to the Price Chat community group
        return chat or None
    from app.community.reconnect import community_ids

    return community_ids(db)[0]


def _allowed_chat(db: Session, settings: Any, chat_id: int, user_id: int) -> bool:
    if mode(settings) == "preview":
        from app.members.gummy_welcome import is_owner_tg

        return chat_id > 0 and is_owner_tg(db, user_id)
    from app.community.reconnect import community_ids

    # his own group (the one the game message is in: GUMMY's @thegummyonsolana, BAKED's @bakedonsol) and the Price Chat community
    return int(chat_id) == (load(db)[1].get("msg") or {}).get("chat") or int(chat_id) in community_ids(db)[1]


async def handle_command(db: Session, client: Any, settings: Any, chat_id: int, user_id: int, group: bool, reply_to: int | None) -> bool:
    """/gummy. True when answered."""
    if mode(settings) == "off":
        return False
    if not _allowed_chat(db, settings, chat_id, user_id):
        if not group:
            await client.send_message(chat_id, engine.text("only_group", "🍬 GUMMY lives in the Price Chat group: t.me/thepricechat. Type /gummy there.").format(home=characters.current().home))
        return True
    _, v, _ = load(db)
    msg = v.get("msg")
    if msg and msg.get("chat") == chat_id and msg.get("id"):
        await client.send_message(chat_id, engine.text("here", "🍬 GUMMY is right here ↑ (tap the message above)"), reply_to=msg["id"])
        return True
    if msg and msg.get("id") and msg.get("link"):  # he lives in another group (the GUMMY group)
        await client.send_message(chat_id, engine.text("lives", "🍬 GUMMY lives here: {link}").format(link=msg["link"]), reply_to=reply_to)
        return True
    if characters.current().key != "gummy" and mode(settings) == "live":
        return True  # his message is posted by the job, after the launch check
    await post(db, client, chat_id)
    return True


def _nudge(db: Session, settings: Any, uid: int, p: dict[str, Any], now: float, room: int = 1000) -> str | None:
    """Once a day, for caretakers without a Passport, while the GUMMY welcome campaign is visible. Counted as a GUMMY Welcome touch, so a
    Passport made afterwards is attributed to the game. room: what's left in the popup; a nudge that doesn't fit whole waits for another tap."""
    from app.members import gummy_welcome

    if gummy_welcome.member_of_tg(db, uid) is not None or p.get("nudged") == engine.day_key(now):
        return None
    if len(engine.RULES["passport_nudge"]) + 2 > room:
        return None
    if not gummy_welcome.visible(settings, gummy_welcome.is_owner_tg(db, uid)):
        return None
    from app.gummy_game import ads

    if ads.arrived(db, uid):  # no reward offers to people an advertisement brought (Telegram's rule 5.6)
        return None
    p["nudged"] = engine.day_key(now)
    gummy_welcome.event(db, "card", tg_user_id=uid, source="game")
    return engine.RULES["passport_nudge"]


POPUP = 200  # Telegram shows at most 200 characters in a callback answer
JOIN_SECONDS = 600  # how long the 🚩 Join TEAM button stays under the game after somebody was asked


def cut(text: str, limit: int = POPUP) -> str:
    """Never mid-word: at the last space that fits, with an ellipsis."""
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    return (head.rsplit(" ", 1)[0] if " " in head else head).rstrip(" ,.;:") + "…"


def fit(first: str, *more: str, limit: int = POPUP) -> str:
    """The popup (owner, 2026-12-04): the first line always (cut at a word if it must be), then each further part only if it fits whole."""
    out = cut(first, limit)
    for x in more:
        if x and len(out) + 1 + len(x) <= limit:
            out += "\n" + x
    return out


def _saved(ps: dict[str, dict[str, Any]], uids: list[str], me: str, out: dict[str, Any]) -> list[str]:
    """Everyone who nursed him back counts one more save (the "saved" achievement, G2); the tapper's new achievements go in their popup."""
    done = []
    for h in uids:
        p = ps.get(h)
        if p is None:
            continue
        p["counts"]["saved"] = int(p["counts"].get("saved") or 0) + 1
        new = engine.achievements_due(p)
        p["achievements"] += new
        if h == me:
            out["new_achievements"] = out["new_achievements"] + [k for k in new if k not in out["new_achievements"]]
        done.append(h)
    return done


def _achievement_lines(keys: list[str]) -> list[str]:
    return [f"🏅 {engine.RULES['achievements'][k]['name']}!" for k in keys]


async def handle_callback(db: Session, client: Any, settings: Any, cq: dict[str, Any]) -> None:
    data = str(cq.get("data") or "")
    action = data[len(characters.current().prefix):]
    frm = cq.get("from") or {}
    uid = int(frm.get("id") or 0)
    name = (frm.get("first_name") or frm.get("username") or "Someone")[:24]
    if mode(settings) == "off" or not uid or (action not in ("top", "help") and game_paused(db)):
        await client.answer_callback(cq.get("id"), engine.text("resting", "GUMMY is resting. Back soon."))
        return
    now = time.time()
    if action.startswith("friend:"):  # GUMMY's friendship (consent), from his DM card
        from app.gummy_game import story

        await story.friend_answer(db, client, cq, action == "friend:yes")
        return
    from app.gummy_game import pet

    if action == "help":
        _, hv, _ = load(db)
        from app.gummy_game import pet_words

        from app.gummy_game import levels, levels_words

        how = levels_words.HOW_TO if levels.on(hv["game"]) else pet_words.HOW_TO
        if hv["game"].get("simple"):  # simple mode (an old message's ❓ button): five seconds, no mechanics
            from app.gummy_game import simple

            how = simple.HOW
        await client.answer_callback(cq.get("id"), how[characters.current().key][:POPUP] if pet.on(hv["game"]) else engine.help_text(), alert=True)
        return
    ps, rows = players(db)
    from app.gummy_game import goals, menu

    if action == "menu":  # the private menu: the person opens it themselves
        _, mv, _ = load(db)
        here = _private(cq)
        await client.answer_callback(cq.get("id"), "" if pet.on(mv["game"]) else "Not yet.", **({"url": menu.open_url(db)} if pet.on(mv["game"]) and not here else {}))
        if here:
            await menu.open_menu(db, client, settings, cq["message"]["chat"]["id"], uid)
        return
    if action.startswith("m:"):
        await menu.handle(db, client, settings, cq, action, uid, name)
        return
    if action in ("goals", "goalsnew", "claim", "withdraw"):
        await _goal_button(db, client, settings, cq, action, uid, name, ps, rows, now)
        return
    if action in ("me", "dress", "egg"):
        await _pet_button(db, client, settings, cq, action, uid, name, ps, rows, now)
        return
    if action == "league":
        from app.gummy_game import league

        await client.answer_callback(cq.get("id"), league.popup(db, characters.current().key, now) if league.mode(settings) == "live" else "Not yet.", alert=True)
        return
    if action == "top":
        await client.answer_callback(cq.get("id"), engine.leaderboard(ps, now, str(uid)), alert=True)
        return
    if action == "join":
        await _join(db, client, settings, cq, uid, name, now)
        return
    if action.startswith("sv:"):  # a vote on today's situation (simple mode, situations.py)
        await _vote(db, client, settings, cq, action, uid, now)
        return
    if await _not_your_team(db, client, settings, cq, uid, now):
        return
    row, v, rnd = load(db)
    from app.gummy_game import home, simple

    simple_on = simple.on(v["game"])
    direct = action == "hug"  # a choice made without its menu (Hug, a Wash with one choice) leaves anybody's open menu alone
    if simple_on:  # simple mode: Hug is one tap (the care option "cuddle"), Tidy does the job, a Wash with one choice just does it
        from app.gummy_game import care, levels

        g0 = v["game"]
        menus_on = levels.on(g0) and pet.on(g0) and not g0["dead"]
        if action == "hug":
            action = "x:cuddle" if menus_on else "cuddle"
        elif action == "o:tidy":
            action = "tidy"
        elif action == "o:wash" and menus_on and not care.closed_reason(g0, "wash", now):
            have = simple.choices(g0, "wash", now)
            if len(have) == 1:
                action, direct = "x:" + have[0], True

    option = ""
    if action.startswith(("o:", "x:")):  # the care menus (care.py, with the shared levels)
        from app.gummy_game import care, levels, levels_words

        g0 = v["game"]
        if not levels.on(g0) or not pet.on(g0) or g0["dead"]:
            await client.answer_callback(cq.get("id"), "Not yet.")
            return
        engine.tick(g0, now, rnd)
        busy = care.guarded(g0, str(uid), now)
        if busy and simple_on:
            busy = simple.GUARD.format(name=(g0["levels"].get("menu") or {}).get("name") or "Someone", what=levels_words.MENU_WORD[care.menu_open(g0, now)])
        if busy and (action == "o:back" or (action.startswith("o:") and action[2:] != care.menu_open(g0, now))):
            await client.answer_callback(cq.get("id"), cut(busy))  # don't pull somebody's menu away from them
            return
        if action == "o:back":
            care.close(g0)
            save(db, row, v, rnd)
            db.commit()
            await client.answer_callback(cq.get("id"), "")
            await flush(db, client, force=True)
            return
        if action.startswith("o:"):
            m = action[2:]
            if m not in care.MENUS:
                await client.answer_callback(cq.get("id"), "?")
                return
            if m == "feed" and g0["stats"]["food"] >= engine.RULES["actions"]["feed"]["overfed_at"]:
                action = "feed"  # he's full: the pet says so below, nothing counts
            else:
                why = care.closed_reason(g0, m, now)
                if why and simple_on and m in ("play", "wash"):
                    why = simple.refuse(m)  # in character, no mechanics words
                if why:
                    await client.answer_callback(cq.get("id"), cut(why))
                    return
                jobs = home.todo(g0) if m == "tidy" else []
                if care.menu_open(g0, now) == m:  # it's open already (someone else's): nothing to change
                    await client.answer_callback(cq.get("id"), "")
                    return
                if len(jobs) == 1:
                    action = jobs[0]  # one job in the room: Tidy just does it
                else:
                    care.open_menu(g0, m, now, str(uid), name)
                    save(db, row, v, rnd)
                    db.commit()
                    await client.answer_callback(cq.get("id"), "")
                    await flush(db, client, force=True)
                    return
        else:
            key = action[2:]
            if key not in care.OPTIONS:
                await client.answer_callback(cq.get("id"), "?")
                return
            o = care.OPTIONS[key]
            if o["lv"] > levels.level(g0):
                await client.answer_callback(cq.get("id"), simple.LATER[characters.current().key] if simple_on else levels_words.LOCKED.format(lv=o["lv"]))
                return
            if not care.offered(g0, key, now) or not care.helps(g0, key):  # a stale button, or a tap that would do him no good
                await client.answer_callback(cq.get("id"), simple.refuse("hug" if key == "cuddle" else o["menu"]) if simple_on else levels_words.USELESS)
                return
            left = care.rest_left(ps.get(str(uid)) or {}, key, now)
            if left:
                await client.answer_callback(cq.get("id"), simple.rest_text(ps.get(str(uid)), o["action"], now, int(now // 60)) if simple_on
                                             else care.wait_text(key, left))
                return
            option, action = key, o["action"]

    if action in home.CHORES:
        await _chore(db, client, settings, cq, action, uid, name, ps, rows, (row, v, rnd), now)
        return
    if action == "cure":  # 💊: the kind of care the illness needs that has no button of its own
        cure = pet.cure_action(v["game"]) if pet.on(v["game"]) else None
        if cure is None:
            await client.answer_callback(cq.get("id"), "He doesn't need medicine right now. Feed, Play, Wash or Tidy instead.")
            return
        action = cure
    from app.members.gummy_welcome import member_of_tg

    member = member_of_tg(db, uid) is not None
    p0 = ps.setdefault(str(uid), engine.new_player(name))
    p0["member"] = member
    p0.setdefault("first_member", member)  # had a Passport when they first played? (conversion tracking)
    from app.gummy_game import duo

    duo.mark_player(db, uid, p0, now)  # plays both games? (the shared achievements)
    if member:  # Passport members wear the badge everywhere in the game (owner, 2026-12-02)
        name = f"{engine.RULES['member_badge']} {name}"
    from app.gummy_game import activity, league

    from app.gummy_game import strategy

    playing = league.mode(settings) == "live"
    smode = strategy.mode(settings) if playing else "off"  # the strategic League (LEAGUE_STRATEGY): preview counts beside the game, live is the game
    if playing:
        equal_rules(v["game"], smode == "live")
    ticked = engine.tick(v["game"], now, rnd)  # first, so only what the tap itself gives is softened (act would tick first anyway)
    g = v["game"]
    if (pet.on(g) and action == "feed" and not g["dead"] and g["stats"]["food"] >= engine.RULES["actions"]["feed"]["overfed_at"]
            and not engine.waiting(p0, "feed", now)):  # he's full: nothing improves, nothing counts, he says so
        p0["name"] = name
        p0.setdefault("last", {})["feed"] = now
        line = pet.full(g, name, now, random.Random())
        activity.record(db, uid, "full", _private(cq), now)
        _store_players(db, ps, rows, {str(uid)})
        save(db, row, v, rnd)
        db.commit()
        await client.answer_callback(cq.get("id"), cut(line))
        await _to_chat(db, client, [line], ticked, settings)
        await flush(db, client)
        return
    before, times = dict(g["stats"]), league.done_today(v, str(uid), action, now) if playing else 0
    seen = (league.look(db, v, before, action, now) if smode != "off" and action in league.CARE and not g["dead"] and not engine.is_night(now)
            else None)
    from app.gummy_game import care, levels, levels_words

    out = engine.act(g, ps, str(uid), name, action, now, rnd, effects=care.effects(option, g) if option else None)
    out["announce"] = ticked + out["announce"]
    if out["ok"] and simple_on:
        g["last_care"] = now  # situations.played
    if out["ok"] and option:
        ps[str(uid)].setdefault("last", {})["x:" + option] = now
        if not (simple_on and direct):
            care.close(g)
    note = ""
    if out["ok"] and playing and action in league.CARE and not g["dead"]:
        strat_live = seen is not None and smode == "live"
        if strat_live:
            strategy.unpunish(g, before, seen)  # a wasted tap gives nothing extra and isn't punished
        if not any(x.startswith("🤗") for x in out["announce"]):  # a group hug is everybody's
            league.soften(g, before, times, action, seen["factor"] if strat_live else 1.0, strategic=strat_live)
        if strat_live:
            strategy.charge(g, action)  # energy is the shared budget
        out["announce"] += league.on_care(v, str(uid), action, now, seen["useful"] if seen is not None else None, smode == "live")
        if seen is not None and (smode == "live" or league._owner(db, uid)):  # the private answer; in preview the owner's only
            r = v["league"][str(engine.day_key(now))]
            note = ("" if smode == "live" else "🧪 ") + strategy.feedback(r, before, g["stats"], action, seen, now)
    line = out["toast"]
    cured, nurse, saved_by = "", "", []
    extra_fun: dict[str, list[str]] = {"toast": [], "announce": []}
    if out["ok"]:
        out["announce"] += engine.coop(g, str(uid), action, now)  # today's cooperation mission
        if member:  # the cosmetic ability: a kiwi sticker on GUMMY's picture for everyone to see
            g["kiwi_until"] = now + engine.RULES["kiwi_sticker_minutes"] * 60
        _count(v, now, str(uid), action, ps[str(uid)], out)
        from app.gummy_game import fun

        extra_fun = fun.after_tap(v, str(uid), name, action, ps[str(uid)], now)
        if pet.on(g):
            more = pet.after_act(g, ps[str(uid)], str(uid), name, action, now, out["announce"], random.Random(), said=out["toast"], option=option)
            extra_fun = {"toast": more["toast"] + extra_fun["toast"], "announce": extra_fun["announce"] + more["announce"]}
            line, cured, nurse = more.get("line") or line, more.get("cured") or "", more.get("nurse") or ""
            if more.get("saved_by"):  # he pulled through: everyone who nursed him gets the achievement (G2)
                saved_by = _saved(ps, more["saved_by"], str(uid), out)
                activity.event(db, "recovered", now)
        if goals.mode(settings) != "off":
            extra_fun["toast"] = goals.after_act(db, g, ps[str(uid)], str(uid), name, action, now) + extra_fun["toast"]
        xp_line = ""
        if levels.on(g) and not g["dead"]:  # the shared levels: the need this tap really filled
            got = levels.add(g, levels.care_xp(before, g["stats"]), extra_fun["announce"], now)
            xp_line = (levels_words.GAINED.format(x=int(round(got)), me=characters.current().name, lv=levels.level(g)) if got
                       else levels_words.NO_GAIN)
        out["xp_line"] = xp_line
        out["announce"] = out["announce"] + extra_fun["announce"]
        activity.record(db, uid, action, _private(cq), now)
    touched = {str(uid)} | {h for h in ps if h in rows and ps[h].get("boss_wins") != (rows[h].data or {}).get("boss_wins", 0)} | set(saved_by)
    if pet.on(g) and simple_on:  # simple mode: what he did, nothing else (no XP, achievements or timers); a level-up says so
        text = cured or line
        if out.get("wait"):
            text = simple.rest_text(ps[str(uid)], action, now, int(now // 60))
        else:
            text = fit(text, nurse, *[x for x in out["announce"] if simple.is_level_line(x)][:1])
    elif pet.on(g):
        text = (note + "\n" if note else "") + (cured or line)
        if out.get("wait"):  # says what they can do meanwhile, and stays until they close it
            can = engine.ready(ps[str(uid)], list(pet.BUTTONS), now)
            text = fit(text, f"Ready now: {can}" if can else "Others can still help him meanwhile.")
        else:
            text = fit(text, nurse, *([out["xp_line"]] if out.get("xp_line") else []), *_achievement_lines(out["new_achievements"]))
    else:
        text = (note + "\n" if note else "") + out["toast"] + ("".join(" " + x for x in extra_fun["toast"]) if out["ok"] else "")
        if out.get("wait"):
            can = engine.ready(ps[str(uid)], [a for a in engine.RULES["actions"] if a != "revive"], now)
            text += f"\nReady now: {can}" if can else "\nEverything is resting. Others can still help."
        elif out["ok"] and engine.cooldown(action):
            text += f"\n⏳ Again in {engine.cooldown(action) / 60:g} min."
        for key in out["new_achievements"]:
            a = engine.RULES["achievements"][key]
            text += f"\n🏅 Achievement: {a['name']} (title: {a['title']})"
        text = cut(text)
    nudge = _nudge(db, settings, uid, ps[str(uid)], now, POPUP - len(text)) if out["ok"] else None
    if nudge:
        text += "\n\n" + nudge
    _store_players(db, ps, rows, touched)
    save(db, row, v, rnd)
    db.commit()
    if out["ok"]:  # Kiwi Passport: eligible game XP, GUMMY badges and missions (GUMMY_PASSPORT_MODE; never raises, a no-op while off)
        from app.members import gummy_passport

        gummy_passport.on_play(db, uid, action, out["points"], out["new_achievements"], now)
        from app.gummy_game import ads

        try:
            ads.on_action(db, settings, uid, _private(cq))
        except Exception as exc:  # noqa: BLE001 - counting never stops the game
            db.rollback()
            log.warning("ads count skipped (%s)", type(exc).__name__)
    alert = bool(nudge) if simple_on else bool(out["new_achievements"] or nudge or out.get("wait"))
    await client.answer_callback(cq.get("id"), text[:POPUP], alert=alert)
    if out["ok"]:
        await _to_chat(db, client, [line], out["announce"], settings)
        await flush(db, client, force=bool(option))  # a care menu choice: the main row comes back at once
    await _refresh_panel(db, client, settings, cq, uid, ps, v)


async def _vote(db: Session, client: Any, settings: Any, cq: dict[str, Any], action: str, uid: int, now: float) -> None:
    """🗳 a situation's vote (simple mode): one a person; the small hidden XP it gives can level him up (that's said in the chat)."""
    from app.gummy_game import situations

    row, v, rnd = load(db)
    try:
        choice = int(action[3:])
    except ValueError:
        choice = -1
    moments: list[str] = []
    ok, text = situations.vote(v["game"], str(uid), choice, now, moments)
    if ok:
        save(db, row, v, rnd)
        db.commit()
    await client.answer_callback(cq.get("id"), cut(text))
    if moments:
        await _to_chat(db, client, [], moments, settings)
        await flush(db, client)


async def _join(db: Session, client: Any, settings: Any, cq: dict[str, Any], uid: int, name: str, now: float) -> None:
    """🚩 Join TEAM <bear>: the one-tap yes to teams.refusal's question (owner, 2026-12-04: nobody is put on a team silently)."""
    from app.gummy_game import teams

    c = characters.current()
    said = teams.choose(db, settings, uid, c.key, now)
    joined = "until Sunday!" in said
    await client.answer_callback(cq.get("id"), cut(said), alert=not joined)
    if joined:
        await _to_chat(db, client, [f"{teams.ICON[c.key]} {name} joined TEAM {c.name}."], [], settings)


async def _chore(db: Session, client: Any, settings: Any, cq: dict[str, Any], chore: str, uid: int, name: str, ps: dict[str, Any], rows: dict[str, Any],
                 doc: tuple[Any, dict[str, Any], engine.Rnd], now: float) -> None:
    """🧹 Tidy (and the old 🧹 💧 buttons) and 🔧 Fix, his room (home.py): a tap like any other, for the same team, points and records."""
    from app.gummy_game import activity, ads, home, pet
    from app.members.gummy_welcome import member_of_tg

    row, v, rnd = doc
    if not home.on(v["game"]) or not pet.on(v["game"]):
        await client.answer_callback(cq.get("id"), "Not yet.")
        return
    p = ps.setdefault(str(uid), engine.new_player(name))
    p["name"] = name
    p["member"] = member_of_tg(db, uid) is not None
    p.setdefault("first_member", p["member"])
    shown = f"{engine.RULES['member_badge']} {name}" if p["member"] else name
    out = home.act(v["game"], p, str(uid), shown, chore, now, random.Random())
    from app.gummy_game import simple

    simple_on = simple.on(v["game"])
    if not out["ok"]:
        toast = out["toast"]
        if simple_on:  # no timers or counts
            toast = simple.rest_text(p, chore, now, int(now // 60)) if toast.startswith("Again in") else simple.scrub(toast)
        await client.answer_callback(cq.get("id"), cut(toast))
        return
    if simple_on:
        out["toast"] = simple.scrub(out["toast"])
        v["game"]["last_care"] = now
    done = out.get("chore") or chore
    extra: dict[str, list[str]] = {"toast": [], "announce": []}
    from app.gummy_game import care, levels, levels_words

    if levels.on(v["game"]):  # the shared levels: a real room job
        care.close(v["game"])
        got = levels.add(v["game"], levels.tidy_xp(v["game"], done, now), extra["announce"], now)
        if got and not simple_on:
            out["toast"] = fit(out["toast"], levels_words.GAINED.format(x=int(got), me=characters.current().name, lv=levels.level(v["game"])))
    pet._bond(v["game"], p, done, now, extra)
    out["announce"] += engine.coop(v["game"], str(uid), done, now)  # tidying counts for today's cooperation mission too
    _count(v, now, str(uid), done, p, out)
    activity.record(db, uid, done, _private(cq), now)
    _store_players(db, ps, rows, {str(uid)})
    save(db, row, v, rnd)
    db.commit()
    try:
        ads.on_action(db, settings, uid, _private(cq))
    except Exception as exc:  # noqa: BLE001 - counting never stops the game
        db.rollback()
        log.warning("ads count skipped (%s)", type(exc).__name__)
    await client.answer_callback(cq.get("id"), cut(out["toast"]))
    await _to_chat(db, client, [out["toast"]], out["announce"] + extra["announce"], settings)
    await flush(db, client, force=levels.on(v["game"]))  # from the Tidy menu: the main row comes back at once


async def _not_your_team(db: Session, client: Any, settings: Any, cq: dict[str, Any], uid: int, now: float) -> bool:
    """One team per person (teams.py). Before a care counts for a bear the person hasn't joined this season, they're asked: in the group a
    popup and a 🚩 Join button under the game for a few minutes; in the private chat the same question as a message with the button."""
    from app.gummy_game import simple, teams

    if simple.mode(settings) == "live":  # simple mode: anyone can look after both bears (teams stay as they are)
        return False
    no = teams.refusal(db, settings, uid, now)
    if no is None:
        return False
    text, can = no
    if not can:
        await client.answer_callback(cq.get("id"), cut(text), alert=True)
        return True
    c = characters.current()
    if _private(cq):
        await client.answer_callback(cq.get("id"), cut(text), alert=True)
        await client.send_message(cq["message"]["chat"]["id"], text, [[{"text": f"{teams.ICON[c.key]} Join TEAM {c.name}", "callback_data": c.prefix + "join"}]])
        return True
    row, v, rnd = load(db)
    v["game"]["join_until"] = now + JOIN_SECONDS
    if v.get("msg"):
        v["msg"]["dirty"] = True
    save(db, row, v, rnd)
    db.commit()
    await client.answer_callback(cq.get("id"), cut(text.rstrip(".") + " under the picture."), alert=True)
    await flush(db, client)
    return True


def _private(cq: dict[str, Any]) -> bool:
    return ((cq.get("message") or {}).get("chat") or {}).get("type") == "private"


async def _refresh_panel(db: Session, client: Any, settings: Any, cq: dict[str, Any], uid: int, ps: dict[str, Any], v: dict[str, Any]) -> None:
    """A care button tapped in the player's own goals panel (private chat): the panel shows the new progress."""
    from app.gummy_game import goals

    if not _private(cq) or goals.mode(settings) == "off" or str(uid) not in ps or (cq.get("message") or {}).get("animation"):
        return
    msg = cq["message"]
    text, btns = goals.panel(db, settings, v["game"], ps[str(uid)], str(uid), time.time())
    try:
        await client.edit_message_text(msg["chat"]["id"], msg["message_id"], text, html=True, buttons=btns or None)
    except Exception:  # noqa: BLE001 - nothing new to show
        pass


async def _goal_button(db: Session, client: Any, settings: Any, cq: dict[str, Any], action: str, uid: int, name: str, ps: dict[str, Any], rows: dict[str, Any],
                       now: float) -> None:
    """🎯 my goals (opens the player's private panel), 🎁 claim, 💸 withdraw (app/gummy_game/goals.py)."""
    from app.gummy_game import goals

    if goals.mode(settings) == "off":
        await client.answer_callback(cq.get("id"), "Not yet.")
        return
    if action == "goals" and not _private(cq):
        await client.answer_callback(cq.get("id"), "", url=goals.open_url(db))
        return
    if action == "goalsnew":  # from the ads welcome (a picture): the panel comes as its own message
        await client.answer_callback(cq.get("id"), "")
        if _private(cq):
            await goals.open_panel(db, client, settings, cq["message"]["chat"]["id"], uid)
        return
    _, v, _ = load(db)
    p = ps.setdefault(str(uid), engine.new_player(name))
    toast = ""
    if action == "claim":
        _, toast = goals.claim(db, settings, p, str(uid), now)
    elif action == "withdraw":
        from app.members.gummy_welcome import member_of_tg

        m = member_of_tg(db, uid)
        toast = goals.request_withdraw(db, settings, m, now)[1] if m is not None else "You need a Price Chat Passport first."
    await client.answer_callback(cq.get("id"), toast[:200], alert=bool(toast))
    if v["game"].get("simple") and _private(cq) and (cq.get("message") or {}).get("animation"):
        from app.gummy_game import menu

        await menu.refresh(db, client, settings, cq, uid, "gift")  # simple mode: the ☰ menu's 🎁 Today's gift page
        return
    await _refresh_panel(db, client, settings, cq, uid, ps, v)


PET_HELP = ("Look after GUMMY together. The buttons change with what he needs. How you care decides who he becomes. Nothing you miss can hurt "
            "him for good, and he never forgets you. 🤝 shows your bond.")


async def _pet_button(db: Session, client: Any, settings: Any, cq: dict[str, Any], action: str, uid: int, name: str, ps: dict[str, Any], rows: dict[str, Any],
                      now: float) -> None:
    """🤝 me, 👗 dress, 🥚 egg (the deeper Tamagotchi, pet.py)."""
    from app.gummy_game import pet

    row, v, rnd = load(db)
    if not pet.on(v["game"]):
        await client.answer_callback(cq.get("id"), "Not yet.")
        return
    if action == "me":
        await client.answer_callback(cq.get("id"), pet.me_text(v["game"], ps.get(str(uid)), now), alert=True)
        return
    if await _not_your_team(db, client, settings, cq, uid, now):
        return
    big: list[str] = []
    if action == "dress":
        ok, toast = pet.dress(v["game"], name, now)
        if not ok and v["game"].get("simple") and "Again in" in toast:
            from app.gummy_game import simple

            toast = simple.DRESS_WAIT
    else:
        ok, toast, big = pet.egg_vote(v["game"], str(uid), name, now)
    if ok:
        save(db, row, v, rnd)
        db.commit()
    await client.answer_callback(cq.get("id"), toast[:200])
    if ok:
        await _to_chat(db, client, [toast], big, settings)
        await flush(db, client)


MOMENT_KINDS = {"💀": "deaths", "⚡": "revives", "🤗": "group_hugs", "🏆": "bosses_beaten", "😵": "bosses_escaped", "🎯": "missions",
                "✨": "evolutions"}


def _count(v: dict[str, Any], now: float, uid: str, action: str, p: dict[str, Any], out: dict[str, Any]) -> None:
    """Daily participation (kept 30 days): what people do, who plays, who is new, who has a Passport, the moments they caused."""
    day = str(engine.day_key(now))
    daily = v.setdefault("daily", {})
    d = daily.setdefault(day, {"actions": {}, "players": [], "new": 0, "members": [], "moments": {}})
    d["actions"][action] = d["actions"].get(action, 0) + 1
    if uid not in d["players"]:
        d["players"].append(uid)
        if len(p.get("days") or []) <= 1:
            d["new"] += 1
    if v.get("game"):  # people who played today (pet.nurses_needed)
        v["game"]["today_n"] = {"day": int(day), "n": len(d["players"])}
    if p.get("member") and uid not in d["members"]:
        d["members"].append(uid)
    tie = p.get("tie") or {}
    if tie.get("day") != int(day):  # for fair rankings (engine.standing): the kinds of care today, and when today's score was reached
        tie = {"day": int(day), "kinds": [], "at": None}
    if action not in tie["kinds"]:
        tie["kinds"].append(action)
    if out.get("points"):
        tie["at"] = now
    p["tie"] = tie
    for line in out.get("announce") or []:
        for pre, key in MOMENT_KINDS.items():
            if line.startswith(pre):
                d["moments"][key] = d["moments"].get(key, 0) + 1
    for k in sorted(daily)[:-30]:
        daily.pop(k, None)


def stats(db: Session, now: float | None = None) -> dict[str, Any]:
    """Real participation for the owner (2026-12-02: "monitor real participation for 48 hours"): unique and returning players, daily
    actions by type, Passport members, Passports made after playing and the conversion rate. Stored data only."""
    now = now or time.time()
    _, v, _ = load(db)
    rows = list(db.scalars(select(characters.player_model())))
    ps = [{**engine.new_player(r.name), **(r.data or {}), "_member_id": r.member_id} for r in rows]
    started_without = [p for p in ps if p.get("first_member") is False]
    converted = [p for p in started_without if p["_member_id"]]
    days = []
    for k in sorted((v.get("daily") or {}), reverse=True)[:7]:
        d = v["daily"][k]
        days.append({"day": int(k), "players": len(d["players"]), "new": d["new"], "returning": len(d["players"]) - d["new"],
                     "members": len(d["members"]), "actions": d["actions"], "total_actions": sum(d["actions"].values()),
                     "moments": d.get("moments", {})})
    return {"players": len(ps), "returning_players": sum(1 for p in ps if len(p.get("days") or []) >= 2),
            "passport_players": sum(1 for p in ps if p["_member_id"]), "started_without_passport": len(started_without),
            "made_a_passport_after_playing": len(converted),
            "conversion_pct": round(100 * len(converted) / len(started_without), 1) if started_without else None,
            "actions_all_time": {a: sum(p["counts"].get(a, 0) for p in ps) for a in engine.RULES["actions"]},
            "days": days, "deaths": v["game"]["deaths"], "revives": v["game"]["revives"], "stage": v["game"]["stage"]}


def board(ps: dict[str, dict[str, Any]], day: int, n: int = 10) -> list[tuple[int, int, str]]:
    """The day's caretakers, best first: (place, points, name). Ranked by engine.standing (points, then kinds of care, then who got there
    first), never by name or id; a complete tie shares the place."""
    best = engine.ranked([(engine.standing(p, day), p["name"], k) for k, p in ps.items() if p.get("day") == day and p["day_points"] > 0])
    return [(place, key[0], nm) for place, key, nm, _ in best[:n]]


def claim_row(db: Session, settings: Any, v: dict[str, Any], now: float) -> list[dict[str, str]] | None:
    """The "Claim your Kiwi +100 GUMMY" button, occasionally (once every 6 h at most) under a milestone, and only once the funded
    GUMMY Welcome campaign is approved: distribution activated and GUMMY_WELCOME_MODE live."""
    from app.members import gummy_welcome

    if gummy_welcome.mode(settings) != "live" or not gummy_welcome.activated(db):
        return None
    if now - float(v.get("claim_btn_at") or 0) < 6 * 3600:
        return None
    amount = int(gummy_welcome.config(db)["amount"])
    return [{"text": f"🎁 Claim your +{amount} GUMMY", "url": gummy_welcome.join_url("game")}]


async def _to_chat(db: Session, client: Any, actions: list[str], moments: list[str], settings: Any = None) -> None:
    """The ticker and the big moments in the chat (app/gummy_game/chat.py). Never raises."""
    from app.gummy_game import chat

    try:
        row, v, rnd = load(db)
        for line in actions:
            await chat.on_action(db, client, v, line)
        extra = claim_row(db, settings, v, time.time()) if settings is not None and any(chat.is_big(x) for x in moments) else None
        if await chat.announce(client, v, moments, extra=extra) and extra:
            v["claim_btn_at"] = time.time()
        save(db, row, v, rnd)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("GUMMY chat activity skipped (%s)", type(exc).__name__)


REACTIONS_ACT = False  # emoji reactions on the game message were silent taps that also picked a team: switched off (2026-12-04)


class _Quiet:
    """The Telegram client for a reaction tap: Telegram has no pop-up for a reaction, so the answer goes to the chat ticker only."""

    def __init__(self, client: Any) -> None:
        self._c = client

    def __getattr__(self, name: str) -> Any:
        return getattr(self._c, name)

    async def answer_callback(self, *a: Any, **k: Any) -> None:
        return None


def reaction_action(game: dict[str, Any], emojis: list[str]) -> str | None:
    """The action an emoji means (rules.json "reactions"); revive only when he's dead, never otherwise."""
    rx = engine.RULES["reactions"]
    for em in emojis:
        if game["dead"]:
            if em in rx["revive"]:
                return "revive"
            continue
        for action in ("feed", "heal", "slap", "educate", "exercise") + (("cuddle", "wash", "rest") if (game.get("pet") or {}).get("on") else ()):
            if em in rx[action]:
                return action
    return None


async def on_reaction(db: Session, client: Any, settings: Any, r: dict[str, Any]) -> bool:
    """A message_reaction update. Emoji reactions are just reactions again (owner, 2026-12-04): they never care for him and never pick a
    team, so this does nothing (False) while REACTIONS_ACT is off. The old mapping stays below, unused, in case the owner wants it back."""
    if mode(settings) == "off" or not REACTIONS_ACT:
        return False
    _, v, _ = load(db)
    msg = v.get("msg") or {}
    chat = (r.get("chat") or {}).get("id")
    user = r.get("user") or {}
    if not msg.get("id") or r.get("message_id") != msg["id"] or str(chat) != str(msg.get("chat")) or not user.get("id") or user.get("is_bot"):
        return False
    old = {x.get("emoji") for x in r.get("old_reaction") or [] if x.get("type") == "emoji"}
    new = [x.get("emoji") for x in r.get("new_reaction") or [] if x.get("type") == "emoji" and x.get("emoji") not in old]
    action = reaction_action(v["game"], new)
    if action is None:
        return False
    cq = {"id": "", "data": characters.current().prefix + action, "from": user}
    await handle_callback(db, _Quiet(client), settings, cq)
    return True


async def on_buys(db: Session, client: Any, settings: Any, usds: list[float]) -> int:
    """Purchases seen on Solana this minute (app/earn/gummy_trades): each feeds him (engine.chain_buy). Returns lines said."""
    if mode(settings) == "off" or not usds or game_paused(db):
        return 0
    row, v, rnd = load(db)
    lines = [x for x in (engine.chain_buy(v["game"], u, time.time(), rnd) for u in usds) if x]
    said = len(lines)
    save(db, row, v, rnd)
    db.commit()
    if lines and client is not None and not characters.current().swaps_only:  # (BAKED's trade message already says it in the chat)
        await _to_chat(db, client, lines, [])
    if said and client is not None:
        await flush(db, client)
    return said


async def tick_job(db: Session, client: Any, settings: Any) -> dict[str, Any]:
    """Every minute: time passes for GUMMY (decay, events, the boss, the mission), then the message is brought up to date."""
    if mode(settings) == "off":
        return {"mode": "off"}
    if game_paused(db):
        return {"paused": True}
    _passport_account(db, settings)
    mood = await _market_mood()
    import copy

    row, v, rnd = load(db)
    base = copy.deepcopy(v)  # what the job loaded: _save_job keeps any tap saved while the job awaits the network
    today = engine.day_key(time.time())
    crowned = None
    if v["game"].get("crowned") is None:
        v["game"]["crowned"] = today - 1  # nobody is crowned for the days before the game existed
    elif v["game"]["crowned"] < today - 1:
        ps, _ = players(db)
        crowned = engine.crown(v["game"], ps, today - 1)
    if mode(settings) == "live" and client is not None and not (v.get("msg") or {}).get("id"):
        chat = target_chat(db, settings)
        if chat and characters.current().key != "gummy":  # his launch check: token, market and Telegram rights (preflight.py)
            from app.gummy_game import preflight

            if not (await preflight.ensure(db, client, settings)).get("ok"):
                return {"waiting": "launch check"}
        if chat:  # launch: the first run posts the game message by itself
            try:
                await post(db, client, chat)
                return {"posted": str(chat)}
            except Exception as exc:  # noqa: BLE001 - e.g. the bot can't post there yet: try again next minute
                log.warning("%s Life message not posted in %s (%s: %s)", characters.current().name, chat, type(exc).__name__, str(exc)[:160])
                return {"post_failed": type(exc).__name__}
    pet_said: list[str] = []
    from app.gummy_game import home, pet

    on = str(characters.setting(settings, "pet_mode", "off")) == "live"
    if on and "pet" not in v["game"]:
        totals: dict[str, int] = {}
        for p in players(db)[0].values():
            for a, n in (p.get("counts") or {}).items():
                totals[a] = totals.get(a, 0) + int(n)
        pet.ensure(v["game"], True, time.time(), totals)  # he is already somebody: what people did so far counts
    else:
        pet.ensure(v["game"], on, time.time())
    home.ensure(v["game"], on and str(characters.setting(settings, "home_mode", "off")) == "live", time.time())
    from app.gummy_game import levels

    levels.ensure(v["game"], on and levels.mode(settings) == "live", time.time())  # shared levels + care menus (BEAR_LEVELS_MODE)
    if on:
        mood = None  # the pet is never linked to trading (owner, 2026-12-02)
    from app.gummy_game import strategy

    equal_rules(v["game"], strategy.mode(settings) == "live")  # equal bears: always with the pet on (G2); else while the strategic League is live
    said = engine.tick(v["game"], time.time(), rnd, mood) + ([crowned] if crowned else [])
    if on:
        try:
            was_critical = bool(v["game"]["pet"].get("critical"))
            pet_said = pet.tick(v["game"], time.time(), random.Random())
            if v["game"]["pet"].get("critical") and not was_critical:
                _event(db, "critical")
            if home.on(v["game"]):
                pet_said += home.tick(v["game"], time.time(), random.Random())
            if v["game"].get("simple"):  # simple mode's random situations (situations.py)
                from app.gummy_game import situations

                pet_said += situations.tick(v, time.time())
            said += pet_said
        except Exception as exc:  # noqa: BLE001 - the game never stops for it
            log.warning("pet pass failed (%s: %s)", type(exc).__name__, str(exc)[:140])
    from app.gummy_game import story, wallet

    story_out = {"feed": [], "big": []}
    try:
        await wallet.tick(db, settings)
        story_out = await story.tick(db, client if mode(settings) == "live" else None, settings, v, rnd)
    except Exception as exc:  # noqa: BLE001 - the game never stops for the story
        log.warning("GUMMY story / wallet pass failed (%s)", type(exc).__name__)
    said += story_out["big"]
    try:  # what the two bears did together today, and the weekly match (duo.py)
        from app.gummy_game import duo

        await duo.count_members(db, client if mode(settings) == "live" else None)
        met = duo.tick(db, settings, v)
        for line in met["feed"]:
            engine._say(v["game"], line)
        story_out["feed"] += met["feed"]
        said += met["big"]
        from app.gummy_game import versus

        from app.gummy_game import league

        # GUMMY vs BAKED: the League (LEAGUE_MODE), else the simple daily match (VERSUS_MODE)
        held = (v["game"].get("trophy") or {}).get("week")
        derby = league.tick(db, settings, v) if league.mode(settings) == "live" else versus.tick(db, settings, v)
        if (v["game"].get("trophy") or {}).get("week") != held:
            _event(db, "trophy")
        for line in derby["feed"]:
            engine._say(v["game"], line)
        story_out["feed"] += derby["feed"]
        said += derby["big"]
    except Exception as exc:  # noqa: BLE001
        log.warning("duo pass failed (%s)", type(exc).__name__)
    if client is not None and story_out["feed"]:
        from app.gummy_game import chat as gchat

        for line in story_out["feed"]:
            try:
                await gchat.on_action(db, client, v, line)
            except Exception:  # noqa: BLE001
                pass
    hour = engine.hour_of(time.time())
    morning = engine.RULES["night"]["to_hour"]
    if (client is not None and mode(settings) == "live" and morning <= hour < morning + 3 and v.get("wake_day") != today
            and (v.get("msg") or {}).get("id")):
        v["wake_day"] = today  # GUMMY wakes up at the bottom of the chat, where people are reading (owner, 2026-12-02)
        v = _save_job(db, row, base, v, rnd)
        db.commit()
        try:
            await post(db, client, (v.get("msg") or {}).get("chat") or target_chat(db, settings))
            return {"said": len(said), "reposted": True}
        except Exception as exc:  # noqa: BLE001
            log.warning("GUMMY morning message not posted (%s)", type(exc).__name__)
        row, v, rnd = load(db)
        base = copy.deepcopy(v)
    board_hour = 21 if story.mode(settings) == "live" else 22  # with his story on: 21:00, with his favourites
    if client is not None and engine.hour_of(time.time()) >= board_hour and v.get("board_day") != today and (v.get("msg") or {}).get("chat"):
        v["board_day"] = today  # the daily caretaker leaderboard, once, before he sleeps
        ps_today = players(db)[0]
        top = board(ps_today, today)
        if top and v["game"].get("simple"):  # simple mode: no leaderboard; a short thank-you, only on a night tips were really sent
            from app.gummy_game import chat as gchat, simple, tips

            tip_line = await tips.run(db, settings, ps_today, today)
            if tip_line and "solscan.io/tx/" in tip_line:
                try:
                    from app.tradingos import autodelete

                    with autodelete.keep():
                        await client.send_message(v["msg"]["chat"], simple.THANKS[characters.current().key] + "\n\n" + tip_line, gchat._play(v), html=True)
                except Exception as exc:  # noqa: BLE001
                    log.info("%s tips thank-you not posted (%s)", characters.current().name, type(exc).__name__)
        elif top:
            from app.gummy_game import chat as gchat

            text = engine.text("board", "🏆 <b>Today's GUMMY caretakers</b>") + "\n" + "\n".join(f"{place}. {html_escape(nm)}: {pts}" for place, pts, nm in top)
            text += "\n\n🪪 = Price Chat Passport member"
            fav = story.favourites_line(db, ps_today, today) if story.mode(settings) == "live" else None
            if fav:
                text += "\n" + html_escape(fav)
            from app.gummy_game import tips

            tip_line = await tips.run(db, settings, ps_today, today)  # real GUMMY for the top active members (GUMMY_TIPS_MODE)
            if tip_line:
                text += "\n\n" + tip_line
            extra = claim_row(db, settings, v, time.time())
            if story.mode(settings) == "live":  # befriending GUMMY needs a Passport: the natural invitation
                from app.telegram.ingestion import get_bot_state

                bot_name = get_bot_state(db).bot_username or "cryptopricechatbot"
                extra = (extra or []) + [{"text": f"🤝 Be {characters.current().name}'s friend", "url": f"https://t.me/{bot_name}?start={characters.current().friend_start}"}]
            try:
                from app.tradingos import autodelete

                with autodelete.keep():
                    await client.send_message(v["msg"]["chat"], text, (gchat._play(v) or []) + ([extra] if extra else []) or None, html=True)
                if extra:
                    v["claim_btn_at"] = time.time()
            except Exception as exc:  # noqa: BLE001
                log.info("GUMMY leaderboard not posted (%s)", type(exc).__name__)
    if v.get("activity_purged") != today:  # the activity log keeps 90 days (activity.py), checked once a day
        from app.gummy_game import activity

        try:
            with db.begin_nested():
                gone = activity.purge(db, time.time())
            v["activity_purged"] = today
            if gone:
                log.info("%s activity log: %s old rows deleted", characters.current().key, gone)
        except Exception as exc:  # noqa: BLE001 - the game never stops for it
            log.warning("activity purge skipped (%s)", type(exc).__name__)
    if crowned is not None or (v["game"].get("crowned") == today - 1 and v.get("stats_day") != today):
        v["stats_day"] = today  # once a day, with the crown: the numbers, in the logs (and Admin)
        log.warning("%s life stats: %s", characters.current().key, json.dumps(stats(db), default=str))
    if client is not None:  # big moments in the chat (boss, death, crown...) and any ticker edit still waiting
        from app.gummy_game import chat

        try:
            await chat.announce(client, v, said)
            await chat.flush_ticker(client, v)
        except Exception as exc:  # noqa: BLE001
            log.info("GUMMY chat activity not sent (%s)", type(exc).__name__)
    v = _save_job(db, row, base, v, rnd)
    db.commit()
    edited = await flush(db, client) if client is not None else False
    if client is not None and mode(settings) == "live":
        await pin(db, client)  # the current message, once it can be (a no-op once pinned or tried today)
    try:  # the reward treasury and the daily batch of withdrawals (GUMMY_GOALS_MODE)
        from app.gummy_game import goals

        await goals.tick(db, settings, time.time())
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("goals pass failed (%s: %s)", type(exc).__name__, str(exc)[:140])
    from app.gummy_game import tips

    await tips.tick(db, settings, time.time())  # last night's tips, confirmed on chain (never raises; nothing to do when all are settled)
    try:  # who from the ads joined the community (TG_ADS_MODE)
        from app.gummy_game import ads

        await ads.tick(db, client if mode(settings) == "live" else None, settings)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("ads pass failed (%s: %s)", type(exc).__name__, str(exc)[:140])
    try:  # GUMMY's own X (GUMMY_X_MODE)
        from app.gummy_game import x_life

        if x_life.mode(settings) != "off":
            _, xv, _ = load(db)
            moments = await x_life.tick(db, settings, xv["game"])
            if moments:
                db.expire_all()
                row, v, rnd = load(db)
                x_life.apply(v["game"], moments, time.time())
                save(db, row, v, rnd)
                db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("GUMMY's X pass failed (%s: %s)", type(exc).__name__, str(exc)[:140])
    try:
        await _comedy(db, client, settings)  # last, after the save: it waits for Telegram and must not hold the game's document
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("comedy pass failed (%s: %s)", type(exc).__name__, str(exc)[:140])
    return {"said": len(said), "edited": edited}


def _event(db: Session, kind: str) -> None:
    """A game-level moment in the activity log (no person in it). Never stops the game."""
    from app.gummy_game import activity

    try:
        with db.begin_nested():
            activity.event(db, kind, time.time())
    except Exception as exc:  # noqa: BLE001
        log.info("activity event %s not logged (%s)", kind, type(exc).__name__)


def _passport_account(db: Session, settings: Any) -> None:
    """His official Passport profile (and the XP rule, badges and missions), made once when his Passport mode is switched on."""
    from app.members import gummy_passport

    try:
        if gummy_passport.mode(settings) != "off" and gummy_passport.account(db) is None:
            gummy_passport.ensure(db, settings)
            db.commit()
            log.warning("%s Passport profile created", characters.current().name)
    except Exception as exc:  # noqa: BLE001 - the game never waits for the Passport
        db.rollback()
        log.warning("%s Passport profile not created (%s: %s)", characters.current().name, type(exc).__name__, str(exc)[:160])


async def _comedy(db: Session, client: Any, settings: Any) -> None:
    from app.gummy_game import comedy

    if comedy.mode(settings) == "off":
        return
    _, v, _ = load(db)
    lines = await comedy.tick(db, client if mode(settings) == "live" else None, settings, v)
    if lines:  # the results of votes: in his ticker
        row, v, rnd = load(db)
        for line in lines:
            engine._say(v["game"], line)
        save(db, row, v, rnd)
        db.commit()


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
    # public: never the ids of the people who took part
    mission = {k: g["mission"][k] for k in ("day", "text", "goal", "progress", "done")} if g["mission"] else None
    from app.gummy_game import pet

    return {"pet": pet.public(g, now) if pet.on(g) else None, "stats": {k: round(g["stats"][k]) for k in engine.STATS}, "dead": g["dead"], "cause": g["cause"], "deaths": g["deaths"],
            "revives": g["revives"], "stage": g["stage"], "stage_name": engine.RULES["evolutions"][g["stage"]]["name"],
            "condition": engine.condition(g, now), "look": look(g, now), "age_days": engine.age_days(g, now) + 1,
            "evo_xp": int(g["evo_xp"]), "boss": boss, "mission": mission, "feed": g["feed"], "asleep": engine.is_night(now),
            "play_url": msg.get("link") or (characters.current().links.get("telegram") if characters.current().key != "gummy" else "https://t.me/thepricechat")}


def member_view(db: Session, member_id: int) -> dict[str, Any] | None:
    """A Passport member's caretaker record (achievements, title, level), when their linked Telegram account has played."""
    GgPlayer = characters.player_model()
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
    from app.gummy_game import pet

    b = int((p.get("bond") or {}).get("n") or 0)
    return {"bond": {"points": b, "level": pet.bond_level(b)} if b else None, "points": p["points"], "level": lv, "next_level_at": nxt, "title": engine.title_of(p), "counts": p["counts"],
            "achievements": [{"key": k, **{f: engine.RULES["achievements"][k][f] for f in ("name", "title")}} for k in p["achievements"]],
            "locked": [{"key": k, "name": a["name"], "need": a["need"]} for k, a in engine.RULES["achievements"].items() if k not in p["achievements"]]}
