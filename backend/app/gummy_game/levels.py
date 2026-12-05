"""Shared character XP and permanent levels for both bears (owner, 2026-12-05; preview artifact deebbb27). Behind BEAR_LEVELS_MODE (off | live).

It reuses the game's own XP, g["evo_xp"]: while this is on it is the bear's lifetime XP and never goes back. A new generation keeps a marker
(levels["hatch"]) so his forms still start again with the egg while his level stays. Personal points (and the Passport) are untouched: they
no longer feed the bear's XP.

What earns shared XP: half of the need points a tap really filled (food, mood, clean, love; a need already at FULL or above counts for
nothing), real room jobs (TIDY_XP), the daily mission (as before), and a good day (needs averaging GOOD_DAY_AVG over the awake hours).
At most DAY_CAP a day. Same numbers for both bears."""

from __future__ import annotations

import time
from typing import Any

from app.gummy_game import characters, engine
from app.gummy_game import levels_words as LW

NEEDS4 = ("food", "happy", "hygiene", "affection")
GAINS = NEEDS4 + ("health",)  # what a tap can really give him (health too: broccoli, a dance); costs are counted on the four needs
FULL = 90
XP_RATE = 0.5
TIDY_XP = {"clean": 6, "water": 8, "fix": 12}
TIDY_DAY_CAP = 60  # room jobs a day that earn XP: rubbish comes faster for a bigger crowd, the XP it can earn doesn't (equal chances)
GOOD_DAY_XP, GOOD_DAY_AVG, GOOD_DAY_SAMPLES = 40, 60, 6
DAY_CAP = 450
SAMPLE_SECONDS = 600
MOMENT_SECONDS = 90
EVO_LEVELS = (1, 3, 6, 10, 15)  # the level of each form, 0-4, in the first generation
LEGEND_LEVEL = 20
OLD_STAGE_XP = (0, 300, 1000, 2500, 5000)  # the forms before levels (rules.json "evolutions")
# level: things it gives (outfit keys go into the wardrobe; the rest the picture and the menus read from the level)
OUTFIT_AT = {4: "shades", 11: "wizard", 16: "cape", 19: "crown"}


def mode(settings: Any = None) -> str:
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    return str(getattr(settings, "bear_levels_mode", "off") or "off")


def on(g: dict[str, Any]) -> bool:
    return bool((g.get("levels") or {}).get("on"))


TAIL_FROM, TAIL_STEP = 14, 50  # from level 14 each level costs only TAIL_STEP more, so a level never takes much over a week (90-day check)


def curve(level: int) -> int:
    """XP from `level` to the next one: quick at first, growing, then a gentle rise from TAIL_FROM."""
    if level > TAIL_FROM:
        return curve(TAIL_FROM) + TAIL_STEP * (level - TAIL_FROM)
    return 120 + 60 * (level - 1) + 4 * (level - 1) ** 2


def total(level: int) -> int:
    """Lifetime XP at which `level` starts."""
    return sum(curve(k) for k in range(1, level))


def level_of(xp: float) -> tuple[int, float, int]:
    """(level, XP into it, XP the level takes)."""
    lv, start = 1, 0
    while xp >= start + curve(lv):
        start += curve(lv)
        lv += 1
    return lv, xp - start, curve(lv)


STAGE_XP = tuple(total(lv) for lv in EVO_LEVELS)


def level(g: dict[str, Any]) -> int:
    return level_of(float(g.get("evo_xp") or 0))[0]


def stage_for(g: dict[str, Any]) -> int:
    """His form from the XP of this generation (since he hatched)."""
    x = float(g.get("evo_xp") or 0) - float((g.get("levels") or {}).get("hatch") or 0)
    return max(i for i, need in enumerate(STAGE_XP) if x >= need)


def ensure(g: dict[str, Any], enabled: bool, now: float) -> None:
    """Switch on (the first time: his XP moves to the level scale so his level matches the form he has; nothing is lost) or off (nothing lost;
    his form is kept and the old rules carry on from there)."""
    lv = g.get("levels")
    if not enabled:
        if lv and lv.get("on"):
            lv["on"] = False
            lv["menu"] = None
        return
    if lv is None:
        stage = int(g.get("stage") or 0)
        old = float(g.get("evo_xp") or 0)
        if stage >= 4:
            new = STAGE_XP[4] + max(0.0, old - OLD_STAGE_XP[4]) * (STAGE_XP[4] - STAGE_XP[3]) / (OLD_STAGE_XP[4] - OLD_STAGE_XP[3])
        else:
            lo, hi = OLD_STAGE_XP[stage], OLD_STAGE_XP[stage + 1]
            frac = max(0.0, min(0.999, (old - lo) / (hi - lo)))
            new = STAGE_XP[stage] + frac * (STAGE_XP[stage + 1] - STAGE_XP[stage])
        gens = int((g.get("pet") or {}).get("gen") or 1) - 1  # each finished generation reached his last form
        hatch = gens * STAGE_XP[4]
        g["evo_xp"] = round(new + hatch, 2)
        lv = g["levels"] = {"on": True, "since": now, "hatch": hatch, "from": {"stage": stage, "evo_xp": old}, "day": engine.day_key(now),
                            "today": 0.0, "samples": [0.0, 0], "sampled": 0.0, "moment": None, "menu": None, "seen": level_of(g["evo_xp"])[0]}
        _grant(g, lv["seen"], [])  # what his level already earned
        return
    lv["on"] = True


def add(g: dict[str, Any], amount: float, out: list[str] | None = None, now: float | None = None) -> float:
    """Shared XP (within today's cap). Returns what was added. Level-ups and forms follow from engine._xp."""
    if not on(g) or amount <= 0:
        return 0.0
    lv = g["levels"]
    now = time.time() if now is None else now
    d = engine.day_key(now)
    if lv.get("day") != d:
        lv["day"], lv["today"] = d, 0.0
    room = max(0.0, DAY_CAP - float(lv.get("today") or 0))
    got = round(min(float(amount), room), 2)
    if got <= 0:
        return 0.0
    lv["today"] = round(float(lv.get("today") or 0) + got, 2)
    engine._xp(g, got, out if out is not None else [], levelled=True)
    return got


def counted(g: dict[str, Any], amount: float) -> None:
    """XP the engine itself gave (the mission, a boss) counts against today's cap too."""
    lv = g["levels"]
    lv["today"] = round(float(lv.get("today") or 0) + amount, 2)


def care_xp(before: dict[str, float], after: dict[str, float]) -> float:
    """What the tap really did for him, not what the button promised: half of the need points it filled (a need already at FULL or more
    counts for nothing), minus what it cost him (a treat's mess, a game's appetite). Never below 0."""
    filled = sum(max(0.0, float(after.get(k, 0)) - float(before.get(k, 0))) for k in GAINS if float(before.get(k, 100)) < FULL)
    cost = sum(max(0.0, float(before.get(k, 0)) - float(after.get(k, 0))) for k in NEEDS4)
    return max(0, round((filled - cost) * XP_RATE))


def helps(before: dict[str, float], after: dict[str, float]) -> bool:
    """Does the tap give him anything he needs (a need below FULL goes up)? A tap that doesn't is refused (no XP, no wait)."""
    return any(float(after.get(k, 0)) > float(before.get(k, 0)) for k in GAINS if float(before.get(k, 100)) < FULL)


def tidy_xp(g: dict[str, Any], chore: str, now: float) -> float:
    """A room job's XP, within today's TIDY_DAY_CAP."""
    lv = g["levels"]
    d = engine.day_key(now)
    if lv.get("tidy_day") != d:
        lv["tidy_day"], lv["tidy_today"] = d, 0.0
    got = max(0.0, min(float(TIDY_XP.get(chore, 0)), TIDY_DAY_CAP - float(lv.get("tidy_today") or 0)))
    lv["tidy_today"] = float(lv.get("tidy_today") or 0) + got
    return got


def after_xp(g: dict[str, Any], out: list[str], now: float | None = None) -> None:
    """Called by engine._xp: a new level announces itself, gives what it unlocks and puts its moment on the picture."""
    lv = g["levels"]
    new = level_of(float(g["evo_xp"]))[0]
    seen = int(lv.get("seen") or 1)
    if new <= seen:
        return
    now = float(g.get("last_tick") or time.time()) if now is None else now
    who = characters.current().key
    for n in range(seen + 1, new + 1):
        what = unlock_name(n)
        _grant(g, n, out)
        if n in EVO_LEVELS[1:] or n == LEGEND_LEVEL:
            from app.gummy_game import pet

            form = pet.stage_name(g) if (g.get("pet") or {}).get("on") else engine.RULES["evolutions"][int(g["stage"])]["name"]
            if n == LEGEND_LEVEL:
                form = f"Legendary {characters.current().name}"
            line = LW.EVOLVED[who].format(lv=n, form=form, what=what)
        else:
            line = LW.LEVEL_UP[who].format(lv=n, what=what)
        engine._say(g, line)
        out.append(line)
    lv["seen"] = new
    lv["moment"] = {"lv": new, "evo": any(n in EVO_LEVELS[1:] or n == LEGEND_LEVEL for n in range(seen + 1, new + 1)), "until": now + MOMENT_SECONDS}


def unlock_name(n: int) -> str:
    who = characters.current().key
    u = LW.UNLOCKS.get(n)
    if not u:
        return LW.LATER[0 if who == "gummy" else 1]
    return u[1] if who == "gummy" else u[2]


def _grant(g: dict[str, Any], upto: int, out: list[str]) -> None:
    """Outfits a level gives go into his wardrobe (once). Everything else is read from the level where it's used."""
    p = g.get("pet")
    if not p:
        return
    for n, key in OUTFIT_AT.items():
        if n <= upto and key not in p["wardrobe"]:
            p["wardrobe"].append(key)


def tick(g: dict[str, Any], now: float, out: list[str]) -> None:
    """Every SAMPLE_SECONDS while he's awake: his average need, for the good day bonus given when the Dubai day ends."""
    lv = g["levels"]
    d = engine.day_key(now)
    s = lv.setdefault("samples", [0.0, 0])
    if lv.get("gd_day") is None:
        lv["gd_day"] = d
    if lv["gd_day"] != d:
        total_, n = float(s[0]), int(s[1])
        lv["gd_day"], lv["samples"] = d, [0.0, 0]
        if n >= GOOD_DAY_SAMPLES and total_ / n >= GOOD_DAY_AVG and not g.get("dead"):
            got = add(g, GOOD_DAY_XP, out, now)
            if got:
                line = LW.GOOD_DAY[characters.current().key].format(x=int(got))
                engine._say(g, line)
                out.append(line)
        s = lv["samples"]
    if engine.is_night(now) or g.get("dead") or now - float(lv.get("sampled") or 0) < SAMPLE_SECONDS:
        return
    st = g["stats"]
    if not all(k in st for k in NEEDS4):
        return
    lv["sampled"] = now
    s[0] = round(float(s[0]) + sum(float(st[k]) for k in NEEDS4) / 4, 2)
    s[1] = int(s[1]) + 1


def moment(g: dict[str, Any], now: float) -> dict[str, Any] | None:
    m = (g.get("levels") or {}).get("moment")
    return m if m and now < float(m.get("until") or 0) else None


def code(g: dict[str, Any], now: float) -> str:
    """For the picture: level.progress-tenths.moment(u<level> or e<level>).legend"""
    lv, into, need = level_of(float(g.get("evo_xp") or 0))
    m = moment(g, now)
    mm = (("e" if m["evo"] else "u") + str(m["lv"])) if m else ""
    return f"{lv}.{min(9, int(into / need * 10))}.{mm}.{'L' if lv >= LEGEND_LEVEL else ''}"


def parse(c: str) -> dict[str, Any] | None:
    parts = (c.split(".") + ["", "", "", ""])[:4]
    if not parts[0].isdigit():
        return None
    m = parts[2]
    return {"lv": int(parts[0]), "tenth": int(parts[1] or 0), "moment": (m[0], int(m[1:])) if len(m) > 1 and m[1:].isdigit() else None,
            "legend": parts[3] == "L"}


def public(g: dict[str, Any]) -> dict[str, Any]:
    lv, into, need = level_of(float(g.get("evo_xp") or 0))
    return {"level": lv, "xp": int(g.get("evo_xp") or 0), "into": int(into), "need": need, "next_unlock": unlock_name(lv + 1)}
