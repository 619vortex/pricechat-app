"""Random situations (simple mode, owner 2026-12-17: "occasional funny random situations where the community votes on what happens next").

At most one a Dubai day in each group, from a random minute between START_HOUR and LAST_START (Dubai), only if somebody looked after that bear
in the last 24 hours and never while he's dead, seriously ill or asleep. The game message asks the question with two vote buttons for
VOTE_SECONDS (one vote a person); then the winning option (a tie: chance) plays out: his line and picture for OUTCOME_SECONDS and one big
moment in the chat. Every vote gives him the same small hidden shared XP (VOTE_XP, within the levels' daily cap), whichever button; votes
never count for the weekly score or anybody's goals. Situations take turns without repeats until all have been seen.

State: g["situation"] (today's) and g["sit_seen"] (the keys used since the last full round)."""

from __future__ import annotations

import html
import random
from typing import Any

from app.gummy_game import characters, engine
from app.gummy_game import situations_words as SW

START_HOUR, LAST_START, END_HOUR = 10.0, 19.5, 20.0
VOTE_SECONDS, OUTCOME_SECONDS, REACT_SECONDS = 1800, 2700, 600
VOTE_XP = 3
PLAYED_WITHIN = 86400


def _who() -> str:
    return characters.current().key


def _all() -> list[tuple[str, str, tuple[str, str], tuple[str, str], tuple[str, str]]]:
    return SW.SITUATIONS[_who()]


def _get(key: str) -> tuple[str, str, tuple[str, str], tuple[str, str], tuple[str, str]] | None:
    return next((s for s in _all() if s[0] == key), None)


def played(v: dict[str, Any], now: float) -> bool:
    """Somebody looked after him in the last 24 hours (the last care tap; else anybody in today's or yesterday's records)."""
    last = float((v.get("game") or {}).get("last_care") or 0)
    if last and now - last < PLAYED_WITHIN:
        return True
    daily, d = v.get("daily") or {}, engine.day_key(now)
    return any((daily.get(str(k)) or {}).get("players") for k in (d, d - 1))


def awake(g: dict[str, Any], now: float) -> bool:
    from app.gummy_game import pet

    return not g.get("dead") and not g["pet"].get("critical") and not engine.is_night(now) and not pet.napping(g, now)


def start_at(day: int) -> float:
    """Today's random start (Dubai), the same all day."""
    m = random.Random(f"{_who()}:{day}:situation").randint(0, int((LAST_START - START_HOUR) * 60))
    return day * engine.DAY - engine.RULES["night"]["tz_offset_hours"] * engine.HOUR + START_HOUR * engine.HOUR + m * 60


def pick(g: dict[str, Any], day: int) -> str:
    seen = list(g.get("sit_seen") or [])
    keys = [s[0] for s in _all()]
    left = [k for k in keys if k not in seen]
    if not left:
        seen, left = [], keys
    k = random.Random(f"{_who()}:{day}:pick").choice(left)
    g["sit_seen"] = seen + [k]
    return k


def tick(v: dict[str, Any], now: float) -> list[str]:
    """Opens today's situation when its time comes, closes the vote and plays the result. Returns the big moment (the result)."""
    g = v["game"]
    if not (g.get("pet") or {}).get("on"):
        return []
    day = engine.day_key(now)
    s = g.get("situation") or {}
    out: list[str] = []
    if s.get("open") and not s.get("done") and now >= float(s.get("until") or 0):
        out += resolve(g, now)
        s = g["situation"]
    if s.get("day") != day:
        if s.get("open") and not s.get("done"):
            return out  # yesterday's vote is still being decided
        s = g["situation"] = {"day": day, "at": start_at(day), "key": None, "open": None, "done": False, "votes": {}}
    if s.get("key") or s.get("skip"):
        return out
    h = engine.hour_of(now)
    if now < float(s["at"]):
        return out
    if h >= END_HOUR:
        s["skip"] = True  # nobody was around (or he was asleep, ill) all afternoon: no situation today
        return out
    if not played(v, now) or not awake(g, now):
        return out
    s.update(key=pick(g, day), open=now, until=now + VOTE_SECONDS, votes={}, done=False)
    g["rev"] = int(g.get("rev") or 0) + 1
    return out


def resolve(g: dict[str, Any], now: float, rnd: random.Random | None = None) -> list[str]:
    from app.gummy_game import pet

    s = g["situation"]
    sit = _get(s.get("key") or "")
    s["done"] = True
    g["rev"] = int(g.get("rev") or 0) + 1
    if sit is None:
        return []
    votes = list((s.get("votes") or {}).values())
    n = [votes.count(0), votes.count(1)]
    won = 0 if n[0] > n[1] else 1 if n[1] > n[0] else (rnd or random.Random(f"{_who()}:{s.get('day')}:tie")).randint(0, 1)
    s.update(won=won, out_until=now + OUTCOME_SECONDS)
    if pet.on(g) and not g.get("dead"):
        g["pet"]["react"] = {"k": sit[4][won], "until": now + REACT_SECONDS}
    line = f"{sit[1].split(' ', 1)[0]} {sit[3][won]}"
    s["said"] = line
    return [line]


def vote(g: dict[str, Any], uid: str, choice: int, now: float, out: list[str] | None = None) -> tuple[bool, str]:
    """One vote a person. (counted?, popup). A vote gives him VOTE_XP of shared XP (hidden), whichever option."""
    s = g.get("situation") or {}
    sit = _get(s.get("key") or "")
    if sit is None or not s.get("open") or s.get("done") or now >= float(s.get("until") or 0) or choice not in (0, 1):
        return False, SW.CLOSED
    votes = s.setdefault("votes", {})
    if str(uid) in votes:
        return False, SW.ALREADY.format(label=sit[2][int(votes[str(uid)])])
    votes[str(uid)] = choice
    from app.gummy_game import levels

    if levels.on(g):
        levels.add(g, VOTE_XP, out if out is not None else [], now)
    return True, SW.VOTED.format(label=sit[2][choice])


def is_open(g: dict[str, Any], now: float) -> bool:
    s = g.get("situation") or {}
    return bool(s.get("key") and s.get("open") and not s.get("done") and now < float(s.get("until") or 0)) and not g.get("dead")


def caption(g: dict[str, Any], now: float) -> list[str]:
    """The caption's first lines while a situation is open (its question) or playing out (its result). [] otherwise."""
    s = g.get("situation") or {}
    sit = _get(s.get("key") or "")
    if sit is None or g.get("dead"):
        return []
    if is_open(g, now):
        return [f"<b>{html.escape(sit[1], quote=False)}</b>", SW.ASK]
    if s.get("done") and s.get("won") is not None and now < float(s.get("out_until") or 0):
        c = characters.current()
        return [f"{c.emoji} <b>{c.name}</b>: {html.escape(sit[3][int(s['won'])], quote=False)}"]
    return []


def buttons(g: dict[str, Any], now: float, prefix: str) -> list[list[dict[str, str]]]:
    if not is_open(g, now):
        return []
    sit = _get(g["situation"]["key"])
    return [[{"text": sit[2][i], "callback_data": f"{prefix}sv:{i}", "style": "primary"} for i in (0, 1)]] if sit else []
