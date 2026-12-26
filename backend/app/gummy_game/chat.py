"""GUMMY Life Support in the chat itself (owner, 2026-12-02: "make the click in the game do something in chat"), without flooding a
6,000-member group:

- The activity ticker: the first tap of a burst posts ONE short message at the bottom of the chat ("🎮 GUMMY live" + the last
  TICKER_LINES actions with names); taps within BURST_GAP are added to that same message by editing it (at most every EDIT_GAP s,
  the job flushes the rest). A new burst posts a new ticker, so it shows where people are reading. Each ticker has a 🎮 Play button
  that opens the game message and is deleted after TICKER_LIFE minutes.
- Big moments get a message of their own and stay: death, revive, a boss arriving / beaten / escaping, an evolution, a group hug, a
  mission done, the daily crown. At most BIG_PER_HOUR an hour.
State lives next to the game (ex_settings "gummy_life": "ticker", "big")."""

from __future__ import annotations

import html
import logging
import time
from datetime import timedelta
from typing import Any

from app.db.base import utcnow
from app.gummy_game import characters, engine

log = logging.getLogger(__name__)
BURST_GAP = 180  # seconds of quiet that end a burst: the next tap posts a new ticker at the bottom
TICKER_LINES = 5
TICKER_LIFE = 30  # minutes before a ticker deletes itself
EDIT_GAP = 4.0
BIG_PER_HOUR = 6
BIG = ("💀", "⚡", "BOSS", "🏆", "😵", "✨", "🎯", "🤗", "👑", "🎉", "🏥")  # 🏥 he's seriously ill (G2)


def is_big(line: str) -> bool:
    return any(line.startswith(p) or (p == "BOSS" and "BOSS:" in line[:12]) for p in BIG)


def _play(v: dict[str, Any]) -> list[list[dict[str, str]]] | None:
    link = (v.get("msg") or {}).get("link")
    return [[{"text": "🎮 Play", "url": link}]] if link else None


def _ticker_text(lines: list[str]) -> str:
    return engine.text("ticker", "🎮 <b>GUMMY live</b>") + "\n" + "\n".join(f"• {html.escape(x)}" for x in lines[-TICKER_LINES:][::-1])


def _schedule_delete(db: Any, chat: Any, mid: int | None) -> None:
    if not mid:
        return
    from app.models.tradingos import TsAutoDelete

    db.add(TsAutoDelete(chat_id=int(chat), message_id=int(mid), delete_at=utcnow() + timedelta(minutes=TICKER_LIFE)))


async def on_action(db: Any, client: Any, v: dict[str, Any], line: str, now: float | None = None) -> None:
    """A successful tap: add its line to the ticker (a new ticker message when the last burst ended). Mutates v; the caller saves.
    Simple mode: no ticker; the line becomes the game message's second line (simple.say)."""
    g = v.get("game") or {}
    if g.get("simple"):
        from app.gummy_game import simple

        simple.say(g, line, now or time.time())
        if v.get("msg"):
            v["msg"]["dirty"] = True
        return
    msg = v.get("msg") or {}
    chat = msg.get("chat")
    if not chat or client is None:
        return
    now = now or time.time()
    t = v.get("ticker") or {}
    fresh = not t.get("id") or now - float(t.get("last", 0)) > BURST_GAP
    lines = ([] if fresh else list(t.get("lines") or [])) + [line[:140]]
    if fresh:
        from app.tradingos import autodelete

        with autodelete.keep():  # our own clean-up time
            sent = await client.send_message(chat, _ticker_text(lines), _play(v), html=True, silent=True)
        mid = (sent or {}).get("message_id")
        _schedule_delete(db, (sent or {}).get("chat", {}).get("id", chat) if isinstance(sent, dict) else chat, mid)
        v["ticker"] = {"id": mid, "lines": lines, "last": now, "edited": now, "dirty": False}
        return
    t.update(lines=lines[-TICKER_LINES:], last=now)
    if now - float(t.get("edited", 0)) >= EDIT_GAP:
        try:
            await client.edit_message_text(chat, t["id"], _ticker_text(t["lines"]), html=True, buttons=_play(v))
            t.update(edited=now, dirty=False)
        except Exception as exc:  # noqa: BLE001
            log.info("%s ticker not edited (%s)", characters.current().name, type(exc).__name__)
            t["dirty"] = True
    else:
        t["dirty"] = True
    v["ticker"] = t


async def flush_ticker(client: Any, v: dict[str, Any], now: float | None = None) -> bool:
    t, chat = v.get("ticker") or {}, (v.get("msg") or {}).get("chat")
    now = now or time.time()
    if not t.get("dirty") or not chat or not t.get("id") or now - float(t.get("edited", 0)) < EDIT_GAP:
        return False
    try:
        await client.edit_message_text(chat, t["id"], _ticker_text(t["lines"]), html=True, buttons=_play(v))
        t.update(edited=now, dirty=False)
        return True
    except Exception:  # noqa: BLE001
        return False


async def announce(client: Any, v: dict[str, Any], lines: list[str], now: float | None = None,
                   extra: list[dict[str, str]] | None = None) -> int:
    """Big moments: one message each, kept in the chat, at most BIG_PER_HOUR an hour. Mutates v. Simple mode: simple_announce."""
    if (v.get("game") or {}).get("simple"):
        return await simple_announce(client, v, lines, now, extra)
    chat = (v.get("msg") or {}).get("chat")
    big = [x for x in lines if is_big(x)]
    if not chat or not big or client is None:
        return 0
    now = now or time.time()
    sent_at = [t for t in (v.get("big") or []) if now - t < 3600]
    n = 0
    for line in big:
        if len(sent_at) >= BIG_PER_HOUR:
            break
        from app.tradingos import autodelete

        try:
            buttons = (_play(v) or []) + ([extra] if extra and n == 0 else [])  # the claim button, on the first one only
            with autodelete.keep():  # big moments stay in the chat
                await client.send_message(chat, f"<b>{html.escape(line)}</b>", buttons or None, html=True)
            sent_at.append(now)
            n += 1
        except Exception as exc:  # noqa: BLE001
            log.info("%s big moment not posted (%s)", characters.current().name, type(exc).__name__)
            break
    v["big"] = sent_at
    return n


async def simple_announce(client: Any, v: dict[str, Any], lines: list[str], now: float | None = None,
                          extra: list[dict[str, str]] | None = None) -> int:
    """Simple mode's big moments: only a level-up, an evolution, a situation's result and the weekly trophy (plus the serious-illness and death
    alerts, which are never held back but count), at most simple.BIG_PER_DAY a Dubai day in each group, each with his picture and one bold
    line. Mutates v."""
    from app.gummy_game import service, simple

    chat = (v.get("msg") or {}).get("chat")
    if not chat or client is None:
        return 0
    now = now or time.time()
    day = engine.day_key(now)
    st = v.get("big_day") or {}
    if st.get("day") != day:
        st = {"day": day, "n": 0}
    n = 0
    for line in lines:
        k = simple.kind(line, v)
        if k is None or (st["n"] >= simple.BIG_PER_DAY and k not in simple.ALWAYS):
            continue
        from app.tradingos import autodelete

        try:
            who = characters.current()
            if k == "trophy" and v.get("trophy_pic"):  # the winner's picture, in both groups
                pic = v["trophy_pic"]
                with characters.use(pic["who"]):
                    gif = await service.gif(pic["look"])
            else:
                gif = await service.gif(service.look(v["game"], now))
            buttons = (_play(v) or []) + ([extra] if extra and n == 0 else [])
            with characters.use(who), autodelete.keep():  # big moments stay in the chat
                await client.send_animation(chat, gif, f"<b>{html.escape(line, quote=False)}</b>", buttons or None, html=True)
            st["n"] += 1
            n += 1
        except Exception as exc:  # noqa: BLE001
            log.info("%s big moment not posted (%s)", characters.current().name, type(exc).__name__)
            break
    v["big_day"] = st
    v.pop("trophy_pic", None)
    return n
