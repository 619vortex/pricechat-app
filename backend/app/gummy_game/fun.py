"""Little surprises in the game (owner, 2026-12-02: "improve the game ... go crazy, make it fun"), for both characters. All outside the engine
(whose rules the preview copies line by line), all cosmetic or tiny: no points, no prizes, nothing by chance that is worth anything.

- Team-ups: TEAM different caretakers doing the same thing within TEAM_SECONDS start a scene (a food fight, a spa day, a flash mob...).
  Everyone's doing it together, so it's shown as a big moment. Each kind at most once every TEAM_GAP seconds.
- Costumes: now and then (1 tap in COSTUME_ODDS) a tap dresses him up for 15 minutes. Purely for the picture.
- Streaks: looking after him on consecutive days is said in the popup."""

from __future__ import annotations

import random
from typing import Any

from app.gummy_game import characters, engine

TEAM, TEAM_SECONDS, TEAM_GAP = 3, 120, 2700
COSTUME_ODDS, COSTUME_SECONDS = 25, 900
COSTUMES = {"shades": "a pair of sunglasses", "cape": "a cape", "party": "a party hat", "moustache": "a fake moustache"}
SCENES: dict[str, dict[str, Any]] = {
    "feed": {"gummy": "🎉 FOOD FIGHT! {names} started it. GUMMY is wearing lunch.", "baked": "🎉 BUFFET! {names} opened it. BAKED asked for the menu to be read aloud.",
             "effects": {"food": 6, "happy": 4}},
    "slap": {"gummy": "🎉 SLAP CHOIR! {names} hit every note. GUMMY is in B flat.", "baked": "🎉 POKE-A-THON! {names} poked in rhythm. BAKED almost danced.",
             "effects": {"happy": 6}},
    "heal": {"gummy": "🎉 SPA DAY! {names} brought cucumbers. GUMMY ate the cucumbers.", "baked": "🎉 PILLOW FORT! {names} built it. BAKED lives there now.",
             "effects": {"health": 6, "happy": 3}},
    "educate": {"gummy": "🎉 SCHOOL TRIP! {names} took GUMMY to a museum. He was mistaken for an exhibit.",
                "baked": "🎉 LECTURE MARATHON! {names} taught back to back. BAKED graduated in his sleep.", "effects": {"iq": 4}},
    "exercise": {"gummy": "🎉 FLASH MOB! {names} got GUMMY dancing. The IV pole led.", "baked": "🎉 CONGA LINE! {names} pulled the couch. BAKED was on it.",
                 "effects": {"health": 4, "happy": 5}},
}


def streak(days: list[int], today: int) -> int:
    have, n = set(days), 0
    while today - n in have:
        n += 1
    return n


def after_tap(v: dict[str, Any], uid: str, name: str, action: str, p: dict[str, Any], now: float, rnd: random.Random | None = None) -> dict[str, list[str]]:
    """Mutates the game document. Returns {"toast": [...], "announce": [...]} (announce: big moments)."""
    rnd = rnd or random.Random()
    g = v["game"]
    out: dict[str, list[str]] = {"toast": [], "announce": []}
    if g["dead"]:
        return out
    n = streak(p.get("days") or [], engine.day_key(now))
    if n >= 2 and p.get("streak_day") != engine.day_key(now):
        p["streak_day"] = engine.day_key(now)
        p["best_streak"] = max(n, int(p.get("best_streak") or 0))
        out["toast"].append(f"🔥 {n} days in a row.")
    if action in SCENES:
        t = v.setdefault("team", {})
        seen = [x for x in t.get(action, []) if now - x[2] <= TEAM_SECONDS and x[0] != uid] + [[uid, name, now]]
        t[action] = seen
        if len(seen) >= TEAM and now - float((v.get("team_at") or {}).get(action) or 0) >= TEAM_GAP:
            v.setdefault("team_at", {})[action] = now
            t[action] = []
            s = SCENES[action]
            line = s[characters.current().key].format(names=", ".join(x[1] for x in seen))
            engine._apply(g, s["effects"])
            engine._say(g, line)
            out["announce"].append(line)
    if not (g.get("pet") or {}).get("on") and not g.get("outfit") and rnd.randrange(COSTUME_ODDS) == 0:
        key = rnd.choice(sorted(COSTUMES))
        g["costume"], g["costume_until"] = key, now + COSTUME_SECONDS
        line = f"🎭 {name} found {COSTUMES[key]}. {characters.current().name} is wearing it."
        engine._say(g, line)
        out["toast"].append(f"🎭 You found {COSTUMES[key]}!")
    return out
