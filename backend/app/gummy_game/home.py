"""Where the bears live (owner, 2026-12-02: "if nobody cleans, his environment has trash ... other mechanics that make players participate in the
environment, which is visible"). Part of the deeper Tamagotchi (pet.py), behind GUMMY_HOME_MODE / BAKED_HOME_MODE (off | live). Plain functions
over the game's own document.

Everything here is seen in the picture:
- rubbish lands on the floor through the day, and some after meals; flies come at 4, a mouse moves in at 6. 🧹 takes one piece away.
- the plant gets thirsty and droops; watered days make it grow and flower. 💧 waters it. It never dies.
- once a day something breaks (the lamp, the pipe or the window). 🔧 needs a few DIFFERENT people. Whatever is left is mended overnight.
- a tidy day (clean for most of the day, and somebody cleaned) counts; tidy days put decorations in the room for good.

Nothing happens at night. A filthy room makes him dirty a little faster, down to his usual floor, and nothing is ever lost. The League doesn't score
the room itself, only the bear in it (a filthy room costs cleanliness, a tidy one cheers him up). No messages of its own."""

from __future__ import annotations

import math
import random
from typing import Any

from app.gummy_game import characters, engine

CHORES = ("clean", "water", "fix", "tidy")  # tidy (owner, 2026-12-04) is the group's one room button: it cleans, and waters the plant too
MAX_TRASH, TIDY, FLIES, MOUSE, FILTHY = 8, 2, 4, 6, 5
GAP_HOURS = (1.0, 2.5)  # a piece of rubbish this often: the first for a big crowd, the second for a small one
EVERY_MEALS = 4  # ... and one after so many meals
DRY = 5.0  # the plant, an hour
THIRSTY, WILTED = 50, 20
WAIT = {"clean": 120, "water": 900, "fix": 0}  # a person's own wait, in seconds
POINTS = {"clean": 1, "water": 1, "fix": 2}
BREAKS = {"lamp": ("💡", "the lamp"), "pipe": ("🚰", "the pipe"), "window": ("🪟", "the window")}
BREAK_HOURS = (11.0, 18.0)
TIDY_SHARE, TIDY_SAMPLES = 0.6, 30  # of the day's ten-minute looks
DECOR = ((1, "fairy lights"), (2, "a lava lamp"), (4, "balloons"), (7, "a radio"), (11, "a cactus"), (16, "a trophy"))
BUDS = 3  # watered days to the next size of the plant
LABEL = {"clean": "🧹 Clean", "water": "💧 Water", "fix": "🔧 Fix", "tidy": "🧹 Tidy"}
REACT = {"clean": "sweep", "water": "pour", "fix": "mend"}

DID = {"clean": {"gummy": ["🧹 {name} picked up GUMMY's rubbish. He'd named it.", "🧹 {name} swept around GUMMY. He lifted his feet like royalty.",
                           "🧹 {name} cleaned up. GUMMY says he was about to.",
                           "🧹 {name} tidied GUMMY's room. He gave a tearful speech about the old mess.",
                           "🧹 {name} cleaned up. GUMMY found a sock he'd been mourning for weeks.",
                           "🧹 {name} swept up. GUMMY announced that the room is now, basically, a palace."],
                 "baked": ["🧹 {name} cleaned up around BAKED. He lifted one foot. Eventually.", "🧹 {name} found the floor. BAKED had wondered about it.",
                           "🧹 {name} tidied. BAKED supervised, horizontally.",
                           "🧹 {name} tidied around BAKED. He moved his feet one inch. Teamwork.",
                           "🧹 {name} cleaned up. BAKED says he liked it better 'lived in'.",
                           "🧹 {name} swept under BAKED. Found: three snacks, a remote, his ambition."]},
       "water": {"gummy": ["💧 {name} watered the plant. GUMMY asked if he could have some too.", "💧 {name} watered the plant. GUMMY told it to be brave."],
                 "baked": ["💧 {name} watered the plant. BAKED told it not to get up.", "💧 {name} watered the plant. BAKED says it's his plant now. He did nothing."]},
       "fix": {"gummy": ["🔧 {name} is mending {thing} ({n}/{need}). GUMMY is holding the torch wrong."],
               "baked": ["🔧 {name} is mending {thing} ({n}/{need}). BAKED is holding the instructions."]}}
BROKE = {"lamp": {"gummy": "💡 The lamp went out. GUMMY assumes it's an omen.", "baked": "💡 The lamp went out. BAKED prefers it."},
         "pipe": {"gummy": "🚰 A pipe is leaking. GUMMY is bailing with a spoon.", "baked": "🚰 A pipe is leaking. BAKED calls it a water feature."},
         "window": {"gummy": "🪟 The window cracked. GUMMY felt it in his knees.", "baked": "🪟 The window cracked. BAKED says it was like that."}}
MENDED = "🔧 {names} mended {thing} together!"
SPOTLESS = {"gummy": "✨ Spotless! GUMMY can see his own face in the floor. He's moved.", "baked": "✨ Spotless. BAKED doesn't know where anything is now."}
MOUSE_IN = {"gummy": "🐭 A mouse has moved in with GUMMY. They're arguing over the crumbs.", "baked": "🐭 A mouse has moved in. BAKED says it pays rent."}
NEW = "🎀 A tidy day! {me}'s room now has {thing}."
WANT = {"gummy": "There's rubbish everywhere. I live like an animal. I AM an animal.", "baked": "The floor's gone. I liked the floor."}


def on(g: dict[str, Any]) -> bool:
    return bool((g.get("home") or {}).get("on"))


def ensure(g: dict[str, Any], enabled: bool, now: float) -> None:
    """Switch it on (made the first time, with a little mess so there's something to do) or off (nothing is lost)."""
    h = g.get("home")
    if h is None:
        if not enabled:
            return
        h = g["home"] = {"t": now, "trash": 2, "next": now + 2 * engine.HOUR, "meals": 0, "water": 70.0, "grown": 0, "buds": 0, "broken": None, "break_plan": None,
                         "day": engine.day_key(now), "n": 0, "tidy": 0, "dry": 0, "chores": 0, "tidy_days": 0, "by": {}, "mouse": False}
    h["on"] = bool(enabled)


def _gap(g: dict[str, Any]) -> float:
    c = g.get("crowd")
    few, many = GAP_HOURS[1], GAP_HOURS[0]
    return few if c is None else max(many, min(few, 2.9 - 0.19 * float(c)))


def needed(g: dict[str, Any]) -> int:
    """How many different people a repair takes."""
    c = g.get("crowd")
    return 3 if c is not None and c >= 6 else 2


def _drop(g: dict[str, Any]) -> None:
    h = g["home"]
    h["trash"] = min(MAX_TRASH, h["trash"] + 1)
    if h["trash"] >= MOUSE and not h["mouse"]:
        h["mouse"] = True
        engine._say(g, MOUSE_IN[characters.current().key])


def tick(g: dict[str, Any], now: float, rnd: random.Random) -> list[str]:
    """Time passes, in ten-minute steps. Returns big moments (a new decoration)."""
    h, out = g["home"], []
    t = float(h["t"])
    if now - t > engine.DAY:  # after a long pause: pick up from here
        t = now - engine.DAY
        h["next"] = max(float(h["next"]), t)
    if now - t < 600:
        return out
    while now - t >= 600:
        t += 600
        if g["dead"]:
            continue
        if engine.day_key(t) != h["day"]:
            _end_day(g, out)
            h["day"] = engine.day_key(t)
        if engine.is_night(t):
            h["next"] = max(float(h["next"]), t + 0.5 * engine.HOUR)  # the night is never made up for
            continue
        if t >= float(h["next"]):
            _drop(g)
            h["next"] = t + _gap(g) * engine.HOUR * rnd.uniform(0.8, 1.2)
        h["water"] = round(max(0.0, h["water"] - DRY / 6), 2)
        h["n"] += 1
        h["tidy"] += 1 if h["trash"] <= TIDY else 0
        h["dry"] += 1 if h["water"] < WILTED else 0
        if h["trash"] >= FILTHY and "hygiene" in g["stats"]:
            from app.gummy_game import pet

            pet._add(g, "hygiene", -1 / 6, pet.FLOOR["hygiene"])
        _break(g, t, rnd)
    h["t"] = t
    return out


def _break(g: dict[str, Any], t: float, rnd: random.Random) -> None:
    h, d = g["home"], engine.day_key(t)
    if (h["break_plan"] or {}).get("day") != d:
        h["break_plan"] = {"day": d, "hour": round(rnd.uniform(*BREAK_HOURS), 2), "kind": rnd.choice(sorted(BREAKS)), "done": False}
    plan = h["break_plan"]
    if not plan["done"] and plan["hour"] <= engine.hour_of(t):
        plan["done"] = True
        if engine.hour_of(t) < 21 and not h["broken"]:  # too late in the day to ask people to come
            h["broken"] = {"kind": plan["kind"], "by": []}
            engine._say(g, BROKE[plan["kind"]][characters.current().key])


def _end_day(g: dict[str, Any], out: list[str]) -> None:
    h = g["home"]
    h["broken"] = None  # mended overnight
    if h["n"] >= TIDY_SAMPLES:
        if h["tidy"] / h["n"] >= TIDY_SHARE and h["chores"] > 0:
            h["tidy_days"] += 1
            for need, thing in DECOR:
                if h["tidy_days"] == need:
                    line = NEW.format(me=characters.current().name, thing=thing)
                    engine._say(g, line)
                    out.append(line)
        if h["dry"] == 0 and h["grown"] < 3:
            h["buds"] += 1
            if h["buds"] >= BUDS:
                h["grown"], h["buds"] = h["grown"] + 1, 0
    h.update(n=0, tidy=0, dry=0, chores=0, by={})


def ate(g: dict[str, Any]) -> None:
    """After a meal: every few leave something behind."""
    h = g["home"]
    h["meals"] += 1
    if h["meals"] >= EVERY_MEALS:
        h["meals"] = 0
        _drop(g)


# --- a tap -----------------------------------------------------------------------------------------------------------------------------------


WATERED = " 💧 And the plant got a drink."


def tidy_as(g: dict[str, Any]) -> str | None:
    """What a 🧹 Tidy does right now: pick up rubbish, else water a thirsty plant, else nothing."""
    h = g["home"]
    return "clean" if h["trash"] > 0 else "water" if h["water"] < THIRSTY else None


def todo(g: dict[str, Any]) -> list[str]:
    """The chores there are to do now."""
    h = g["home"]
    return [c for c, yes in (("clean", h["trash"] > 0), ("water", h["water"] < THIRSTY), ("fix", h["broken"] is not None)) if yes]


def act(g: dict[str, Any], p: dict[str, Any], uid: str, name: str, chore: str, now: float, rnd: random.Random) -> dict[str, Any]:
    """One tap. {ok, toast, points, announce}."""
    h, who = g["home"], characters.current().key
    no = {"ok": False, "points": 0, "announce": []}
    if g["dead"]:
        return {**no, "toast": "Housework can wait. He needs reviving first."}
    if chore == "tidy":
        chore = tidy_as(g) or "tidy"
        if chore == "tidy":
            return {**no, "toast": {"gummy": "It's spotless already. GUMMY is polishing the polish.", "baked": "It's tidy already. BAKED is worried."}[who]}
    if chore not in todo(g):
        return {**no, "toast": {"clean": "It's clean already!", "water": "The plant has had enough.", "fix": "Nothing is broken."}[chore]}
    last = (p.get("last") or {}).get(chore)
    if last is not None and now - last < WAIT[chore]:
        return {**no, "toast": f"Again in {math.ceil((WAIT[chore] - (now - last)) / 60)} min. Somebody else can do it now."}
    announce: list[str] = []
    bonus = ""
    n = need = 0
    thing = ""
    watered = False
    if chore == "clean":
        if h["water"] < THIRSTY:  # tidying waters the plant too
            h["water"], watered = min(100.0, h["water"] + 50), True
        h["trash"] -= 1
        if h["trash"] < FLIES:
            h["mouse"] = False
        if h["trash"] == 0:
            engine._apply(g, {"happy": 4})
            bonus = SPOTLESS[who]
        else:
            engine._apply(g, {"happy": 1})
    elif chore == "water":
        h["water"] = min(100.0, h["water"] + 50)
    else:
        b = h["broken"]
        thing, need = BREAKS[b["kind"]][1], needed(g)
        if any(x[0] == uid for x in b["by"]):
            return {**no, "toast": f"You've done your part ({len(b['by'])}/{need}). Somebody else has to help!"}
        b["by"].append([uid, name])
        n = len(b["by"])
        if n >= need:
            h["broken"] = None
            engine._apply(g, {"happy": 6})
            bonus = MENDED.format(names=", ".join(x[1] for x in b["by"]), thing=thing)
    line = rnd.choice(DID[chore][who]).format(name=name, thing=thing, n=n, need=need) + (WATERED if watered else "")
    engine._say(g, line)
    if bonus:
        engine._say(g, bonus)
    h["chores"] += 1
    h["by"][uid] = [name, (h["by"].get(uid) or [name, 0])[1] + 1]
    p["counts"][chore] = p["counts"].get(chore, 0) + 1
    p["last"][chore] = now
    if watered:
        p["counts"]["water"] = p["counts"].get("water", 0) + 1
    got = engine._award(p, POINTS[chore], now)
    engine._xp(g, got * engine.RULES["xp_per_point"], announce)
    if g.get("pet"):
        from app.gummy_game import pet

        g["pet"]["react"] = {"k": "cheer" if bonus else REACT[chore], "until": now + pet.REACT_SECONDS}
    return {"ok": True, "toast": line + (f" {bonus}" if bonus else ""), "points": got, "announce": announce, "chore": chore}


# --- what people see ----------------------------------------------------------------------------------------------------------------------------


def buttons(g: dict[str, Any], prefix: str) -> list[dict[str, str]]:
    """One row, only what needs doing: 🧹 Tidy (rubbish and the plant) and 🔧 Fix."""
    out = [tidy_button(g, prefix)] if tidy_as(g) else []
    if g["home"]["broken"]:
        out.append(fix_button(g, prefix))
    return out


def tidy_button(g: dict[str, Any], prefix: str, wanted: bool = False) -> dict[str, str]:
    """Always in the group's care row: red while the room is filthy or the plant wilting, green when it's what he wants most."""
    h = g["home"]
    hot = h["trash"] >= FILTHY or h["water"] < WILTED
    style = "danger" if hot else "success" if wanted else ""
    return {"text": LABEL["tidy"], "callback_data": prefix + "tidy", **({"style": style} if style else {})}


def fix_button(g: dict[str, Any], prefix: str) -> dict[str, str]:
    return {"text": f"{LABEL['fix']} {len(g['home']['broken']['by'])}/{needed(g)}", "callback_data": prefix + "fix", "style": "danger"}


def line(g: dict[str, Any]) -> str:
    """His room in one line of the game message."""
    h = g["home"]
    bits = [f"🗑 {h['trash']}" + (" 🐭" if h["mouse"] else " 🪰" if h["trash"] >= FLIES else "")] if h["trash"] else []
    if h["water"] < THIRSTY:
        bits.append("🥀 wilting" if h["water"] < WILTED else "🪴 thirsty")
    if h["broken"]:
        e, thing = BREAKS[h["broken"]["kind"]]
        bits.append(f"{e} {thing} {len(h['broken']['by'])}/{needed(g)}")
    return "🏠 " + (" · ".join(bits) if bits else "Spotless ✨")


def page(g: dict[str, Any], me: str) -> str:
    """The private menu's room page."""
    h, esc = g["home"], engine._esc
    nxt = next(((n, t) for n, t in DECOR if n > h["tidy_days"]), None)
    have = [t for n, t in DECOR if n <= h["tidy_days"]]
    top = sorted(h["by"].items(), key=lambda kv: -kv[1][1])[:3]
    out = [f"🏠 <b>{me}'s room</b>", line(g), "",
           "🪴 Plant: " + ("seedling", "leafy", "in bud", "in flower")[h["grown"]] + f" · water {engine.r0(h['water'])}%",
           f"✨ Tidy days: {h['tidy_days']}" + (f" · next at {nxt[0]}: {nxt[1]}" if nxt else " · fully decorated")]
    if have:
        out.append("🎀 " + ", ".join(have))
    if top:
        out += ["", "🧹 Today: " + " · ".join(f"{esc(n)} {c}" for _, (n, c) in top)]
    return "\n".join([*out, "", "Keep it tidy for most of the day and it counts. A repair takes a few different people."])


def code(g: dict[str, Any], now: float) -> str:
    """What the picture shows: rubbish, its mix, mouse, plant size, plant thirst, what's broken, decorations."""
    h = g["home"]
    thirst = 2 if h["water"] < WILTED else 1 if h["water"] < THIRSTY else 0
    decor = sum(1 for n, _ in DECOR if n <= h["tidy_days"])
    return f"{h['trash']}{engine.day_key(now) % 3}{'m' if h['mouse'] else '-'}{h['grown']}{thirst}{h['broken']['kind'][0] if h['broken'] else '-'}{decor}"


def public(g: dict[str, Any]) -> dict[str, Any]:
    """For the website: numbers and words only, nobody's id."""
    h = g["home"]
    return {"rubbish": h["trash"], "mouse": h["mouse"], "plant": ("seedling", "leafy", "in bud", "in flower")[h["grown"]], "water": round(h["water"]),
            "broken": BREAKS[h["broken"]["kind"]][1] if h["broken"] else None, "tidy_days": h["tidy_days"],
            "decorations": [t for n, t in DECOR if n <= h["tidy_days"]]}
