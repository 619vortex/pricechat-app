"""The deeper Tamagotchi (owner, 2026-12-02: "the best multiplayer Tamagotchi games inside Telegram"), for both characters, on the same
engine. Behind GUMMY_PET_MODE / BAKED_PET_MODE (off | live). Plain functions over the game's own document (no database, no Telegram).

What it adds: three more needs (clean, energy, affection) and three more care actions (wash, cuddle, rest); evolutions that branch by how the
community looks after him; tastes to discover; naps, dreams, small illnesses that people cure together; a relationship with every caretaker;
a personality; birthdays and generations; a wardrobe the community unlocks; a reaction animation for every tap.

Rules: nothing he needs can kill him or make him worse off for good (the gentle floor); nothing falls at night; no penalty for being away; no
new messages of its own (the one game message changes; big moments use the existing capped ones); nothing is linked to trading; nothing can
be bought. The engine (which the preview copies line by line) stays as it was, apart from the gentle floor."""

from __future__ import annotations

import math
import random
from typing import Any

from app.gummy_game import characters, engine
from app.gummy_game import pet_words as W

NEEDS = ("hygiene", "energy", "affection")
START = {"hygiene": 80, "energy": 80, "affection": 50}
CARE = ("feed", "heal", "wash", "cuddle", "rest", "slap", "educate", "exercise")  # the order buttons keep
DECAY = {"gummy": {"hygiene": 2.5, "energy": 3.0, "affection": 1.0}, "baked": {"hygiene": 2.0, "energy": 4.0, "affection": 0.8}}
FLOOR = {"hygiene": 10, "energy": 10, "affection": 30}  # time alone never takes them lower
COST = {"feed": {"hygiene": -3}, "exercise": {"energy": -10, "hygiene": -6}, "slap": {"energy": -4}, "educate": {"energy": -5}, "wash": {"energy": -3}}
BRANCH_OF = {"feed": "foodie", "educate": "scholar", "exercise": "athlete", "slap": "rascal", "cuddle": "sweetheart", "wash": "sweetheart",
             "heal": "sweetheart", "rest": "dreamer"}
BRANCHES = ("foodie", "scholar", "athlete", "rascal", "sweetheart", "dreamer")
REACT_SECONDS, NAP_SECONDS, SNACK_SECONDS = 40, 1500, 1800
REACT = {"feed": "eat", "slap": "play", "heal": "heal", "educate": "read", "exercise": "gym", "wash": "wash", "cuddle": "cuddle", "rest": "nap",
         "revive": "zap", "dress": "pose"}
BOND = {"cuddle": 2, "wash": 2, "rest": 2, "heal": 2}
# affection, the fourth need (owner, 2026-12-04): Play fills it most, Feed and Wash a little (attention); any other care 1, as before
AFFECTION = {"slap": 8, "feed": 3, "wash": 3}
BUTTONS = ("feed", "slap", "wash")  # the group's care row, then 🧹 Tidy (home.py); the other kinds of care only come through 💊 Cure
HUG_BELOW = 40  # Play turns into a cuddle when his affection is below this
BOND_DAY_CAP, BOND_HELLO = 15, 3
BOND_LEVELS = ((0, "a new face"), (10, "a familiar face"), (30, "a friend"), (80, "a best friend"), (200, "family"))
ILL_HOURS = 6
BIRTHDAY_DAYS = 7
GEN_DAYS, GEN_VOTES, GEN_WINDOW = 14, 7, 48 * 3600
DRESS_GAP, WORN_SECONDS = 600, 2 * 3600
IDLE_HOURS = (1.5, 3.0)
# G2 (owner, 2026-12-05): "Neglected pets can become seriously ill and need community care. Recovery should feel like an achievement. No
# permanent death or irreversible loss. No punishment for sleeping overnight or being offline." With health at the gentle floor and his food or
# mood empty for CRITICAL_HOURS awake hours (never the night, never time the server was down), he becomes critical: nothing he has is lost,
# and at least two (three once three people are around today) different people nurse him back.
CRITICAL_HOURS = 3.0
EMPTY = 5  # food or mood at or below this is empty
OUTAGE = 900  # a pet tick more than this after the last one: the job wasn't running, and that time never counts towards illness
RECOVER_HEALTH, RECOVER_HAPPY = 60, 50
MOMENT_SECONDS = 90  # the recovery and trophy moments stay on the picture a little longer than a tap's reaction
# Equal bears (G2: "Equal underlying rules for both characters"): one drain for both while the pet is on (the strategic League's numbers, and IQ)
EQUAL_DECAY = {"food": 6.5, "happy": 3.5, "hygiene": 2.25, "energy": 3.5, "affection": 0.9, "iq": 0.55}


def on(g: dict[str, Any]) -> bool:
    return bool((g.get("pet") or {}).get("on"))


def _who() -> str:
    return characters.current().key


def ensure(g: dict[str, Any], enabled: bool, now: float, counts: dict[str, int] | None = None) -> None:
    """Switch the layer on (its state is made the first time; GUMMY keeps his stage, XP, age and history) or off (nothing is lost)."""
    p = g.get("pet")
    if not enabled:
        if p:
            p["on"] = False
        g["gentle"] = False
        return
    if p is None:
        care = {k: int((counts or {}).get(k) or 0) for k in CARE}
        p = g["pet"] = {"on": True, "t": now, "gen": 1, "care": care, "since": dict(care), "branch": "", "known": {}, "favs": {}, "wardrobe": [],
                        "worn": "", "worn_at": 0, "ill": None, "nap_until": 0, "dream": None, "bday": None, "hall": [], "votes": [], "cures": 0,
                        "bosses": 0, "react": None, "idle_at": now + 3600, "ill_at": 0, "stage": g["stage"]}
        if g["stage"] >= 2:
            p["branch"] = leaning(p)
    upgrade(g, now)
    p["on"] = True
    g["gentle"] = True
    for k in NEEDS:
        g["stats"].setdefault(k, START[k])


# --- who he is -----------------------------------------------------------------------------------------------------------------------------


def leaning(p: dict[str, Any]) -> str:
    """The branch the community's care since his last evolution points to."""
    score = dict.fromkeys(BRANCHES, 0.0)
    for a, n in p["since"].items():
        score[BRANCH_OF[a]] += n / (3 if BRANCH_OF[a] == "sweetheart" else 1)  # three kinds of care share that branch
    for b in p.get("blood") or []:
        score[b] += 5  # what runs in the family
    best = max(BRANCHES, key=lambda b: (score[b], -BRANCHES.index(b)))
    return best


def stage_name(g: dict[str, Any]) -> str:
    p = g["pet"]
    if g["stage"] >= 2 and p["branch"]:
        return W.BRANCH_NAMES[_who()][p["branch"]][g["stage"] - 2]
    return engine.RULES["evolutions"][g["stage"]]["name"]


def personality(p: dict[str, Any]) -> list[str]:
    """Two or three words: his own, and what the community made of him."""
    out = [W.BASE[_who()]]
    top = sorted(((n, a) for a, n in p["care"].items() if n > 0), reverse=True)[:2]
    return out + [W.TRAITS[a] for _, a in top]


def tastes(p: dict[str, Any]) -> dict[str, str]:
    """This generation's likes: {food key: "love" | "yuck"} (two loves, two dislikes; everything else is fine)."""
    rnd = random.Random(f"{_who()}:{p['gen']}:tastes")
    keys = sorted(W.FOODS)
    rnd.shuffle(keys)
    return {keys[0]: "love", keys[1]: "love", keys[2]: "yuck", keys[3]: "yuck"}


def snack(now: float) -> str:
    """What's on the menu this half hour (the same for everybody)."""
    keys = sorted(W.FOODS)
    n = math.floor(now / SNACK_SECONDS)
    day = n // 48
    order = list(keys)
    random.Random(f"{_who()}:{day}").shuffle(order)
    return order[n % len(order)]


def age_years(g: dict[str, Any], now: float) -> int:
    """A gummy year is a week."""
    return engine.age_days(g, now) // BIRTHDAY_DAYS


def birthday(g: dict[str, Any], now: float) -> bool:
    d = engine.age_days(g, now)
    return d > 0 and d % BIRTHDAY_DAYS == 0


def napping(g: dict[str, Any], now: float) -> bool:
    return now < float(g["pet"].get("nap_until") or 0) and not g["dead"]


# --- time ------------------------------------------------------------------------------------------------------------------------------------


def _add(g: dict[str, Any], k: str, v: float, floor: float = 0) -> None:
    cur = g["stats"][k]
    new = max(floor if cur >= floor else cur, cur + v) if v < 0 else min(100, cur + v)
    g["stats"][k] = engine.r2(new)


def tick(g: dict[str, Any], now: float, rnd: random.Random) -> list[str]:
    """Time passes (daytime only for needs). Returns big moments; everything else goes to the feed."""
    out: list[str] = []
    p = g["pet"]
    t = float(p.get("t") or now)
    live = now - t <= OUTAGE  # the job ran a moment ago (not catching up after the server was down)
    if now - t > 3 * engine.DAY:  # after a long pause: pick up from here
        t = now - engine.DAY
    while t < now:
        step = min(600.0, now - t)
        mid, t = t + step / 2, t + step
        h = step / engine.HOUR
        if g["dead"]:
            continue
        if engine.is_night(mid):
            _add(g, "energy", 12 * h)
            if not p.get("dream") or mid - float(p["dream"]["at"]) > 5400:
                _dream(g, mid, rnd)
            continue
        if mid < float(p.get("nap_until") or 0):
            _add(g, "energy", 40 * h)
        else:
            equal = g.get("equal_decay") or {}  # the strategic League's equal bears (strategy.py)
            for k, d in DECAY[_who()].items():
                _add(g, k, -equal.get(k, d) * h, FLOOR[k])
        _neglect(g, mid, h, live, out)
        if p["ill"] and mid >= p["ill"]["until"]:
            engine._say(g, W.SLEPT_OFF[_who()].format(ill=W.ILLNESS[p["ill"]["key"]]["name"]))
            p["ill"] = None
        st = g["stats"]
        if not p["ill"] and not p.get("critical") and mid - float(p.get("ill_at") or 0) > 10 * engine.HOUR and not napping(g, mid):
            chance = (0.12 if st["hygiene"] < 25 else 0.012) * h
            if rnd.random() < chance:
                _fall_ill(g, "sticky" if st["hygiene"] < 25 else rnd.choice(["hiccups", "sniffles", "wobble"]), mid)
        if st["energy"] <= 15 and not napping(g, mid):
            p["nap_until"] = mid + NAP_SECONDS
            engine._say(g, rnd.choice(W.NAPS[_who()]))
            _dream(g, mid, rnd)
        if mid >= float(p.get("idle_at") or 0):
            p["idle_at"] = mid + rnd.uniform(*IDLE_HOURS) * engine.HOUR
            if not g["boss"] and not p["ill"] and not p.get("critical") and not napping(g, mid):
                kind, line = rnd.choice(W.IDLE[_who()])
                engine._say(g, line)
                p["react"] = {"k": kind, "until": now + REACT_SECONDS}
    p["t"] = now
    if p.get("dream") and not engine.is_night(now) and not napping(g, now):
        d, p["dream"] = p["dream"], None
        if not g["dead"]:
            engine._say(g, "💭 " + W.DREAM_TOLD[_who()].format(dream=W.DREAMS[d["key"]]["text"]))
    _evolved(g, out)
    if not g["dead"] and birthday(g, now) and p.get("bday") != engine.day_key(now) and not engine.is_night(now):
        p["bday"] = engine.day_key(now)
        n = age_years(g, now)
        line = W.BIRTHDAY[_who()].format(n=n, years="year" if n == 1 else "years")
        engine._say(g, line)
        out.append(line)
        _unlock(g, "party", out)
        if n == 1:
            _unlock(g, "wizard", out)
    return out


def neglected(st: dict[str, float]) -> bool:
    return st["health"] <= engine.GENTLE_FLOOR + 0.01 and (st["food"] <= EMPTY or st["happy"] <= EMPTY)


def _neglect(g: dict[str, Any], now: float, h: float, live: bool, out: list[str]) -> None:
    """One awake step: the hours he has been left at the floor grow (only while the job is really running), and reaching CRITICAL_HOURS makes him
    critical. Any care that lifts him off the floor, or fills his food or mood, starts the count again."""
    p = g["pet"]
    if p.get("critical"):
        return
    if not neglected(g["stats"]):
        p["neglect"] = 0.0
        return
    if not live:
        return
    p["neglect"] = round(float(p.get("neglect") or 0) + h, 4)
    if p["neglect"] >= CRITICAL_HOURS - 1e-6:
        critical(g, now, out)


def critical(g: dict[str, Any], now: float, out: list[str] | None = None) -> None:
    """He becomes seriously ill: a small illness gives way to it; his stage, outfits, bonds and XP are untouched."""
    from app.gummy_game import g2_words as G

    p = g["pet"]
    p.update(critical={"at": now, "uids": [], "by": []}, neglect=0.0, ill=None, nap_until=0)
    p["criticals"] = int(p.get("criticals") or 0) + 1
    line = G.CRITICAL[_who()].format(n=nurses_needed(g, now))
    engine._say(g, line)
    if out is not None:
        out.append(line)


def nurses_needed(g: dict[str, Any], now: float) -> int:
    """Different people it takes to nurse him back: 3, or 2 while fewer than three people have played today (the service keeps g["today_n"])."""
    t = g.get("today_n") or {}
    n = int(t.get("n") or 0) if t.get("day") == engine.day_key(now) else 0
    return max(2, min(3, n))


def nursing(g: dict[str, Any], now: float) -> tuple[int, int] | None:
    """(people nursing him so far, people needed) while he's critical; None otherwise."""
    c = g["pet"].get("critical")
    if not c:
        return None
    return len(c["uids"]), max(nurses_needed(g, now), len(c["uids"]))


def upgrade(g: dict[str, Any], now: float) -> None:
    """A saved game from before G2 loads as it was (nothing removed); the new keys get their defaults. A bear the old rules left dead (only
    possible before the pet layer) is no longer dead while the pet is on: he is critical instead, and people nurse him back."""
    p = g.get("pet")
    if not p:
        return
    p.setdefault("critical", None)
    p.setdefault("neglect", 0.0)
    p.setdefault("saved", 0)
    if p.get("on") and g.get("dead"):
        g.update(dead=False, died_at=None, cause=None, revive_votes=[])
        g["stats"]["health"] = max(float(g["stats"].get("health") or 0), engine.GENTLE_FLOOR)
        if not p["critical"]:
            p.update(critical={"at": now, "uids": [], "by": []}, ill=None)


def _nurse(g: dict[str, Any], uid: str, name: str, now: float, out: dict[str, Any]) -> None:
    """A care tap while he's critical: every different person counts once; enough of them and he pulls through."""
    from app.gummy_game import g2_words as G

    c = g["pet"]["critical"]
    if uid in c["uids"]:
        k, n = nursing(g, now) or (0, 0)
        out["nurse"] = G.ALREADY.format(k=k, n=n)
        if g.get("simple"):
            from app.gummy_game import simple

            out["nurse"] = simple.NURSE_AGAIN
        return
    c["uids"].append(uid)
    c["by"].append(name)
    k, n = nursing(g, now) or (0, 0)
    if k < n:
        out["nurse"] = G.STEP.format(k=k, n=n, more=G.MORE_ONE if n - k == 1 else G.MORE.format(left=n - k))
        if g.get("simple"):
            from app.gummy_game import simple

            out["nurse"] = simple.NURSE
        return
    p = g["pet"]
    p["critical"] = None
    p["saved"] = int(p.get("saved") or 0) + 1
    st = g["stats"]
    st["health"] = max(st["health"], RECOVER_HEALTH)
    st["happy"] = max(st["happy"], RECOVER_HAPPY)
    p["react"] = {"k": "recover", "until": now + MOMENT_SECONDS}
    names = c["by"][:5]
    who = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    line = G.SAVED[_who()].format(names=who)
    engine._say(g, line)
    out["announce"].append(line)
    out["cured"] = line
    out["saved_by"] = list(c["uids"])


def _dream(g: dict[str, Any], now: float, rnd: random.Random) -> None:
    """He dreams of what people did with him most lately, or of something silly."""
    p = g["pet"]
    top = max(p["since"], key=lambda a: p["since"][a]) if any(p["since"].values()) else ""
    key = W.DREAM_OF.get(top) if rnd.random() < 0.5 else None
    p["dream"] = {"key": key or rnd.choice(sorted(W.DREAMS)), "at": now}


def _fall_ill(g: dict[str, Any], key: str, now: float) -> None:
    p = g["pet"]
    p["ill"] = {"key": key, "until": now + ILL_HOURS * engine.HOUR, "done": {}, "by": []}
    p["ill_at"] = now
    engine._say(g, W.ILLNESS[key][_who()])


def _evolved(g: dict[str, Any], out: list[str]) -> None:
    """The engine moved him to a new stage: from the third on, his branch is what the community's care made of him."""
    p = g["pet"]
    if g["stage"] <= p.get("stage", 0):
        p["stage"] = g["stage"]
        return
    p["stage"] = g["stage"]
    if g["stage"] >= 2:
        p["branch"] = leaning(p)
        line = W.BRANCHED[p["branch"]].format(me=characters.current().name, name=stage_name(g))
        engine._say(g, line)
        out.append(line)
    p["since"] = dict.fromkeys(CARE, 0)


# --- a tap -----------------------------------------------------------------------------------------------------------------------------------


def after_act(g: dict[str, Any], player: dict[str, Any], uid: str, name: str, action: str, now: float, announced: list[str],
              rnd: random.Random, said: str = "", option: str = "") -> dict[str, Any]:
    """After engine.act accepted a tap (said: the engine's line for it): needs, taste, cures, the relationship, unlocks and the reaction.
    {"toast": [...], "announce": [...], "line": the one line people see for this tap (popup and ticker) when it isn't the engine's own}."""
    p = g["pet"]
    who = _who()
    out: dict[str, Any] = {"toast": [], "announce": [], "line": "", "said": said}
    if action not in REACT:
        return out
    p["react"] = {"k": REACT[action], "until": now + REACT_SECONDS}
    p["bosses"] += sum(1 for x in announced if x.startswith("🏆"))
    grew = len(out["announce"])
    _evolved(g, out["announce"])
    if len(out["announce"]) > grew:
        p["react"]["k"] = "cheer"
    if action in CARE and not g["dead"]:
        p["care"][action] += 1
        p["since"][action] += 1
        if option:  # a choice from a care menu (care.py): its own effects were the tap's, its own picture and line
            from app.gummy_game import care

            care.after(g, option, name, now, out)
            hug = False
        else:
            for k, d in COST.get(action, {}).items():
                _add(g, k, d, FLOOR[k])
            hug = action == "slap" and g["stats"]["affection"] < HUG_BELOW and not engine.is_night(now)
            _add(g, "affection", AFFECTION.get(action, 1))
            like = 0 if g.get("equal") else W.LIKES[who].get(action)  # G2: the same numbers for both bears (his tastes stay in words)
            if like:
                engine._apply(g, {"happy": like})
        if option:
            from app.gummy_game import home

            if action == "feed" and home.on(g):
                home.ate(g)
        elif action == "feed":
            _feed(g, name, now, out, rnd)
            from app.gummy_game import home

            if home.on(g):
                home.ate(g)
        elif hug:  # he needed love more than a game
            p["react"]["k"] = "cuddle"
            _replace_line(g, out, rnd.choice(W.PLAY_HUG[who]).format(name=name))
        if action == "rest":
            p["nap_until"] = max(float(p.get("nap_until") or 0), now + NAP_SECONDS) if g["stats"]["energy"] < 90 else p["nap_until"]
        elif napping(g, now) and not engine.is_night(now):
            p["nap_until"] = 0
            out["toast"].append(W.WOKEN[who])
        _cure(g, name, action, now, out, rnd)
        if p.get("critical"):
            _nurse(g, uid, name, now, out)
    _bond(g, player, action, now, out)
    _unlocks(g, out["announce"])
    if birthday(g, now) and player.get("bday_guest") != engine.day_key(now):
        player["bday_guest"] = engine.day_key(now)
        player["bdays"] = int(player.get("bdays") or 0) + 1
        out["toast"].append("🎂 Thanks for coming to the party!")
    return out


def _replace_line(g: dict[str, Any], out: dict[str, Any], line: str) -> None:
    """This tap's line replaces the engine's (already said as the newest line of the feed), so the feed and the popup say the same thing."""
    old = out.get("line") or out.get("said") or ""
    if old in g["feed"]:
        g["feed"][g["feed"].index(old)] = line
    out["line"] = line


def _feed(g: dict[str, Any], name: str, now: float, out: dict[str, Any], rnd: random.Random) -> None:
    """One food per tap (owner, 2026-12-04): the food of the half hour, named once, in the feed, the ticker and the popup alike."""
    p, who, me = g["pet"], _who(), characters.current().name
    food = snack(now)
    emoji = W.FOODS[food][0]
    feel = tastes(p).get(food, "fine")
    served = f"{name} fed {me} {W.SERVED[food]}."
    if feel == "love":
        engine._apply(g, {"happy": 8})
        p["react"]["k"] = "yum-" + food
        line = f"😍 {served} {rnd.choice(W.LOVES[who])}"
    elif feel == "yuck":
        engine._apply(g, {"happy": -2})
        p["react"]["k"] = "yuck-" + food
        line = f"🤢 {served} {rnd.choice(W.HATES[who])}"
    else:
        p["react"]["k"] = "eat-" + food
        line = f"{emoji} {served} {W.FOOD_LINES[who][food]}"
    if engine.is_night(now):
        line += " (In his sleep.)"
    _replace_line(g, out, line)
    if feel != "fine" and food not in p["known"]:
        p["known"][food] = {"feel": feel, "by": name}
        engine._say(g, f"🔎 {name} found out: {me} {'LOVES' if feel == 'love' else 'cannot stand'} {W.FOODS[food][1]}!")
        if feel == "love":
            _unlock(g, "chefhat", out["announce"])
    if g["stats"]["food"] >= 99 and not p["ill"] and now - float(p.get("ill_at") or 0) > 6 * engine.HOUR and rnd.random() < 0.2:
        _fall_ill(g, "sugar", now)


def full(g: dict[str, Any], name: str, now: float, rnd: random.Random) -> str:
    """Feeding a bear who is already full (food >= the overfed mark) changes nothing: no mood, no points, no care counted. He says so."""
    p, who = g["pet"], _who()
    p["react"] = {"k": "full-" + snack(now), "until": now + REACT_SECONDS}  # the full-belly animation, with the food he turns down
    line = f"🙅 {name} offered {characters.current().name} more food. {rnd.choice(W.FULL[who])}"
    engine._say(g, line)
    return line


def cure_todo(g: dict[str, Any]) -> dict[str, int]:
    """What the illness still needs: {kind of care: how many more}. {} when he's well."""
    ill = g["pet"].get("ill")
    if not ill:
        return {}
    return {a: n - ill["done"].get(a, 0) for a, n in W.ILLNESS[ill["key"]]["cure"].items() if ill["done"].get(a, 0) < n}


def cure_action(g: dict[str, Any]) -> str | None:
    """The 💊 Cure button: the kind of care the illness needs that has no button of its own (medicine, rest, a cuddle, a walk); medicine while
    he's critical."""
    if g["pet"].get("critical"):
        return "heal"
    return next((a for a in cure_todo(g) if a not in BUTTONS), None)


def _cure(g: dict[str, Any], name: str, action: str, now: float, out: dict[str, Any], rnd: random.Random | None = None) -> None:
    ill = g["pet"]["ill"]
    if not ill:
        return
    cure = W.ILLNESS[ill["key"]]["cure"]
    if ill["done"].get(action, 0) >= cure.get(action, 0):
        return
    ill["done"][action] = ill["done"].get(action, 0) + 1
    if name not in ill["by"]:
        ill["by"].append(name)
    left = sum(max(0, n - ill["done"].get(a, 0)) for a, n in cure.items())
    if left:
        out["toast"].append(f"🩹 That helps! {left} more to cure the {W.ILLNESS[ill['key']]['name']}.")
        if action not in BUTTONS:  # it came through 💊 Cure: a nursing line, not the old button's (which may call him "perfectly healthy")
            step = (rnd or random.Random(now)).choice(W.CURE_STEP[_who()])
            if g.get("simple"):  # simple mode: no counts
                step = step.replace(" {left} more to go.", "")
            _replace_line(g, out, step.format(name=name, left=left))
            g["pet"]["react"]["k"] = "cure"  # the medicine animation, whatever kind of care the cure needed
        return
    g["pet"]["ill"] = None
    g["pet"]["cures"] += 1
    g["pet"]["react"] = {"k": "cure", "until": now + REACT_SECONDS}  # cured: the medicine and the triumphant finish
    engine._apply(g, {"health": 8, "happy": 8})
    line = W.CURED[_who()].format(names=", ".join(ill["by"][:5]), ill=W.ILLNESS[ill["key"]]["name"])
    engine._say(g, line)
    out["announce"].append(line)
    out["cured"] = line


def bond_level(n: int) -> str:
    return [name for floor, name in BOND_LEVELS if n >= floor][-1]


def _bond(g: dict[str, Any], player: dict[str, Any], action: str, now: float, out: dict[str, list[str]]) -> None:
    """He remembers everybody: it only ever grows (nothing is lost by being away), a little every day."""
    today = engine.day_key(now)
    b = player.setdefault("bond", {"n": 0, "day": None, "today": 0, "last": None})
    first = b["day"] != today
    if first:
        away = today - b["last"] if b["last"] is not None else 0
        b.update(day=today, today=0)
        if away >= 3:
            out["toast"].append(W.WELCOME_BACK[_who()])
        elif b["n"] >= 30:
            out["toast"].append(W.HELLO[_who()])
    b["last"] = today
    gain = min(BOND_DAY_CAP - b["today"], BOND.get(action, 1) + (BOND_HELLO if first else 0))
    if gain <= 0:
        return
    before = bond_level(b["n"])
    b["n"] += gain
    b["today"] += gain
    if bond_level(b["n"]) != before:
        out["toast"].append(f"💗 You're now {bond_level(b['n'])} to {characters.current().name}!")


def thinks(player: dict[str, Any]) -> str:
    """What he'd say about this caretaker."""
    counts = {a: int(n) for a, n in (player.get("counts") or {}).items() if a in CARE}
    if not counts:
        return W.THINKS_NEW[_who()]
    return W.THINKS[_who()][max(counts, key=lambda a: counts[a])]


def me_text(g: dict[str, Any], player: dict[str, Any] | None, now: float) -> str:
    """The 🤝 popup (200 characters)."""
    name, p = characters.current().name, g["pet"]
    b = (player or {}).get("bond") or {"n": 0}
    favs = " ".join(W.FOODS[f][0] for f, x in p["known"].items() if x["feel"] == "love")
    return (f"You are {bond_level(b['n'])} to {name} (💗 {b['n']}).\n“{thinks(player or {})}”\n"
            f"He's {', '.join(personality(p))}. Age {age_years(g, now)}, generation {p['gen']}."
            + (f" Loves {favs}" if favs else ""))[:200]


# --- the wardrobe ------------------------------------------------------------------------------------------------------------------------------


def _unlock(g: dict[str, Any], key: str, out: list[str]) -> None:
    p = g["pet"]
    if key not in p["wardrobe"]:
        p["wardrobe"].append(key)
        line = f"🎉 New outfit unlocked for {characters.current().name}: {W.OUTFITS[key]['name']}!"
        engine._say(g, line)
        out.append(line)


def _unlocks(g: dict[str, Any], out: list[str]) -> None:
    p = g["pet"]
    for key, o in W.OUTFITS.items():
        need = o.get("need")
        if need and key not in p["wardrobe"] and all(_tally(p, k) >= n for k, n in need.items()):
            _unlock(g, key, out)


def _tally(p: dict[str, Any], k: str) -> int:
    return int(p["care"].get(k, 0)) if k in CARE else int(p.get(k) or 0)


def dress(g: dict[str, Any], name: str, now: float) -> tuple[bool, str]:
    """The 👗 button: the next outfit in the wardrobe, for everyone to see. (changed?, toast)"""
    p = g["pet"]
    if not p["wardrobe"]:
        return False, "The wardrobe is empty. The community unlocks outfits by looking after him."
    if now - float(p.get("worn_at") or 0) < DRESS_GAP:
        return False, f"He just got changed. Again in {math.ceil((DRESS_GAP - (now - p['worn_at'])) / 60)} min."
    opts = [*p["wardrobe"], ""]
    i = opts.index(p["worn"]) if p["worn"] in opts else -1
    return wear(g, name, opts[(i + 1) % len(opts)], now)


def wear(g: dict[str, Any], name: str, key: str, now: float) -> tuple[bool, str]:
    """One outfit from the wardrobe ("" = none), for everyone to see. (changed?, toast)"""
    p = g["pet"]
    if key and key not in p["wardrobe"]:
        return False, "That one isn't unlocked yet."
    if key == p["worn"]:
        return False, "He's wearing that already." if key else "He isn't wearing anything."
    if now - float(p.get("worn_at") or 0) < DRESS_GAP:
        return False, f"He just got changed. Again in {math.ceil((DRESS_GAP - (now - p['worn_at'])) / 60)} min."
    p["worn"], p["worn_at"] = key, now
    p["react"] = {"k": "pose", "until": now + REACT_SECONDS}
    me = characters.current().name
    line = f"👗 {name} dressed {me} in {W.OUTFITS[p['worn']]['name']}." if p["worn"] else f"👗 {name} undressed {me}. He's a bear. It's fine."
    engine._say(g, line)
    return True, line


# --- generations -------------------------------------------------------------------------------------------------------------------------------


def egg_ready(g: dict[str, Any], now: float) -> bool:
    return g["stage"] >= 4 and engine.age_days(g, now) >= GEN_DAYS and not g["dead"]


def egg_vote(g: dict[str, Any], uid: str, name: str, now: float) -> tuple[bool, str, list[str]]:
    """The 🥚 button, only when he's fully grown: GEN_VOTES different caretakers decide together. (ok, toast, big moments)"""
    p = g["pet"]
    if not egg_ready(g, now):
        return False, "Not yet.", []
    votes = [x for x in p["votes"] if now - x[2] <= GEN_WINDOW]
    if any(x[0] == uid for x in votes):
        return False, f"You've said yes already ({len(votes)}/{GEN_VOTES}).", []
    votes.append([uid, name, now])
    p["votes"] = votes
    if len(votes) < GEN_VOTES:
        line = f"🥚 {name} thinks it's time for a new generation ({len(votes)}/{GEN_VOTES})."
        engine._say(g, line)
        return True, line, []
    me = characters.current().name
    p["hall"] = (p["hall"] + [{"gen": p["gen"], "name": stage_name(g), "branch": p["branch"], "days": engine.age_days(g, now) + 1,
                               "personality": personality(p)}])[-12:]
    blood = [p["branch"]] if p["branch"] else []
    old = stage_name(g)
    p.update(gen=p["gen"] + 1, branch="", blood=blood, votes=[], known={}, since=dict.fromkeys(CARE, 0), ill=None, nap_until=0, dream=None, stage=0,
             bday=None)
    if (g.get("levels") or {}).get("on"):  # the shared levels: his level stays, his forms start again from here (levels.py)
        g["levels"]["hatch"] = g["evo_xp"]
        g.update(stage=0, born_at=now)
    else:
        g.update(stage=0, evo_xp=0, born_at=now)
    g["stats"].update({**dict(engine.RULES["start"]), **START})
    out: list[str] = []
    line = f"🎉 GENERATION {p['gen']}! {old} retires to the Hall of Fame, and the egg hatches: a new {me}, with the family eyebrows."
    engine._say(g, line)
    out.append(line)
    _unlock(g, "crown", out)  # the family heirloom
    return True, line, out


# --- what people see ----------------------------------------------------------------------------------------------------------------------------


def need(g: dict[str, Any], now: float) -> tuple[str, str]:
    """(the button for what he wants most: feed | slap | wash | tidy | cure | "", what he's thinking). Four needs: food, fun, clean and love
    (Play fills fun and love); energy and IQ are never a task."""
    p, st, who = g["pet"], g["stats"], _who()
    if p.get("critical"):
        from app.gummy_game import g2_words as G

        lines = G.THOUGHT[who]
        return "cure", lines[int(now // engine.HOUR) % len(lines)]
    if p["ill"]:
        todo = cure_todo(g)
        first = next(iter(todo), "heal")
        return (first if first in BUTTONS else "cure"), W.WANT_CURE[who].format(ill=W.ILLNESS[p["ill"]["key"]]["name"])
    low = {"feed": st["food"], "wash": st["hygiene"], "slap": st["happy"] + 5, "cuddle": st["affection"] + 10}
    a = min(low, key=lambda k: low[k])
    from app.gummy_game import home

    if home.on(g) and g["home"]["trash"] >= home.FILTHY and low[a] >= 25:
        return "tidy", home.WANT[who]
    if low[a] >= 50:
        return "", W.CONTENT[who]
    return ("slap" if a == "cuddle" else a), W.WANTS[who][a]


def actions(g: dict[str, Any], now: float) -> list[str]:
    """The six care buttons that fit this moment, always in the same order (the private menu's old care page and the ads welcome)."""
    p, st = g["pet"], g["stats"]
    score = {"feed": 100 - st["food"] + 15, "heal": max(0, 75 - st["health"]) * 2, "wash": 100 - st["hygiene"], "cuddle": 105 - st["affection"],
             "rest": 100 - st["energy"], "slap": 100 - st["happy"], "educate": 30, "exercise": 30 if st["energy"] > 35 else 0}
    if engine.is_night(now):
        score["rest"] += 60
        score["cuddle"] += 30
        score["exercise"] = 0
    if p["ill"]:
        for a, n in W.ILLNESS[p["ill"]["key"]]["cure"].items():
            if p["ill"]["done"].get(a, 0) < n:
                score[a] += 300
    m = g.get("mission")
    if m and not m["done"] and m["action"] in score:
        score[m["action"]] += 250  # today's mission can always be done
    hour = math.floor(now / engine.HOUR)
    for i, a in enumerate(CARE):  # a little rotation, so every kind of care comes round
        score[a] += 18 * ((hour + i * 3) % 5 == 0)
    best = sorted(CARE, key=lambda a: (-score[a], CARE.index(a)))[:6]
    return [a for a in CARE if a in best]


def buttons(g: dict[str, Any], now: float, prefix: str) -> list[list[dict[str, str]]]:
    """The group's buttons (owner, 2026-12-04: "a living pet, not a dashboard"): one row Feed · Play · Wash · Tidy, then only what's needed
    right now (💊 Cure while an illness needs medicine, 🔧 Fix while something is broken, 🥚 when it's time for a new generation), then
    ❓ How to play · ☰ More. The colour shows what he wants most."""
    if g["dead"]:
        return engine.buttons(g, prefix)
    if g.get("simple"):  # simple mode (simple.py): Feed · Play · Wash · Hug, then only what's needed
        from app.gummy_game import simple

        return simple.buttons(g, now, prefix)
    from app.gummy_game import care, levels

    lv_on = levels.on(g)
    if lv_on and care.menu_open(g, now):  # a care menu is open on the shared message (care.py)
        return care.keyboard(g, care.menu_open(g, now), now, prefix)
    want = need(g, now)[0]
    row = [button(g, a, now, prefix, want) for a in BUTTONS]
    from app.gummy_game import home

    if home.on(g):
        row.append(home.tidy_button(g, prefix, want == "tidy"))
    if lv_on:
        row = care.main_row(row, prefix)
    rows = [row]
    extra = []
    if cure_action(g):
        extra.append({"text": "💊 Cure", "callback_data": prefix + "cure", **({"style": "success"} if want == "cure" else {})})
    if home.on(g) and g["home"]["broken"]:
        extra.append(home.fix_button(g, prefix))
    if extra:
        rows.append(extra)
    if egg_ready(g, now):
        n = len([x for x in g["pet"]["votes"] if now - x[2] <= GEN_WINDOW])
        rows.append([{"text": f"🥚 New egg {n}/{GEN_VOTES}", "callback_data": prefix + "egg", "style": "primary"}])
    return [*rows, [{"text": "❓ How to play", "callback_data": prefix + "help"}, {"text": "☰ More", "callback_data": prefix + "menu"}]]


def button(g: dict[str, Any], a: str, now: float, prefix: str, want: str = "", me: dict[str, Any] | None = None) -> dict[str, str]:
    """me: the person looking (private screens only): a kind of care that rests for them shows how long. One care button: green is what he
    wants most (Telegram colours; older apps show them plain). Feed shows the food of the half hour; the word always says what it does."""
    r = engine.RULES["actions"][a]
    emoji, label = (W.FOODS[snack(now)][0] if a == "feed" else r["emoji"]), r["label"]
    style = "success" if a == want else ""
    wait = engine.waiting(me, a, now)
    if wait:
        return {"text": f"⏳ {math.ceil(wait / 60)}m {label}", "callback_data": prefix + a}
    return {"text": f"{emoji} {label}", "callback_data": prefix + a, **({"style": style} if style else {})}


NEED_BARS = (("🍔", "food"), ("😊", "happy"), ("🧼", "hygiene"), ("💗", "affection"))


def bars(st: dict[str, float]) -> str:
    """His four needs (food, fun, clean, love), two to a line; an empty one is marked. Health, energy and IQ are kept but not shown."""
    def one(icon: str, k: str) -> str:
        n = max(0, min(5, engine.r0(st[k] / 100 * 5)))
        return f"{icon} <code>{'▰' * n}{'▱' * (5 - n)}</code>{'❗' if st[k] < 25 else ' '}"

    return "\n".join(f"{one(*NEED_BARS[i])} {one(*NEED_BARS[i + 1])}" for i in (0, 2))


WORD = {"feed": "Feed", "slap": "Play", "wash": "Wash"}


def together(g: dict[str, Any], now: float) -> str:
    """What the group can do together right now: cure him, mend what broke, or today's mission. "" when there's nothing."""
    from app.gummy_game import home

    if g["dead"]:
        return ""
    nurse = nursing(g, now)
    if nurse:
        from app.gummy_game import g2_words as G

        return G.TOGETHER.format(k=nurse[0], n=nurse[1])
    todo = cure_todo(g)
    if todo:
        ill = W.ILLNESS[g["pet"]["ill"]["key"]]
        need_: dict[str, int] = {}
        for a, n in todo.items():
            w = WORD.get(a, "Cure")
            need_[w] = need_.get(w, 0) + n
        icon = {"Feed": W.FOODS[snack(now)][0], "Play": engine.RULES["actions"]["slap"]["emoji"], "Wash": engine.RULES["actions"]["wash"]["emoji"], "Cure": "💊"}
        helped = len(g["pet"]["ill"]["by"])
        return (f"{ill['emoji']} <b>{ill['name'].capitalize()}</b>! Cure him together: " + " · ".join(f"{icon[w]} {w} ×{n}" for w, n in need_.items())
                + (f" ({helped} helped)" if helped else ""))
    if home.on(g) and g["home"]["broken"]:
        e, thing = home.BREAKS[g["home"]["broken"]["kind"]]
        n, need_n = len(g["home"]["broken"]["by"]), home.needed(g)
        return f"{e} {thing.capitalize()} broke! 🔧 Fix it: {need_n} different people ({n}/{need_n})"
    m = g.get("mission")
    if m and not m["done"] and m["day"] == engine.day_key(now):
        return f"🎯 {engine._esc(m['text'])}: {m['progress']}/{m['goal']}"
    return ""


def caption(g: dict[str, Any], now: float, score: str = "") -> str:
    """The game message's text (Telegram HTML), at most three short lines (owner, 2026-12-04): what he feels or wants, in his own voice; what
    the group can do together right now (if anything); today's care score for both bears (score, from the League while it's on)."""
    p = g["pet"]
    who = characters.current()
    cake = " 🎂" if birthday(g, now) and not g["dead"] else ""
    if g["dead"]:
        r = engine.RULES["revive"]["needed"]
        first = f"{engine.text('dead', '💀 <b>DEAD</b>')}: {engine._esc(g['cause'] or '')}. {engine.a_revive()} {len(g['revive_votes'])}/{r}"
    elif p.get("critical"):  # seriously ill: day and night, until people nurse him back
        first = f"🏥 <b>{who.name}</b>: “{engine._esc(need(g, now)[1])}”"
    elif engine.is_night(now) or napping(g, now):
        d = p.get("dream")
        first = f"💤 <b>{who.name}</b> is asleep" + (f", dreaming of {W.DREAMS[d['key']]['text']}" if d else ". " + W.ASLEEP[who.key].split(". ", 1)[-1])
    else:
        first = f"{who.emoji} <b>{who.name}</b>: “{engine._esc(need(g, now)[1])}”"
    from app.gummy_game import care, levels

    if g.get("simple"):  # simple mode (simple.py): thought, what just happened, sometimes a call to help
        from app.gummy_game import simple

        return simple.caption(g, now, first, cake)
    if levels.on(g) and not g["dead"] and care.menu_open(g, now):
        first = care.caption_first(g, now)
    return "\n".join(x for x in (first + cake, together(g, now), score or score_line(g, now)) if x)


def score_line(g: dict[str, Any], now: float) -> str:
    """Today's care score of both bears (one number each, 0 to 100), which league.tick keeps in the game while the League is on, and this week's
    days won once a day of the season has been decided."""
    from app.gummy_game import g2_words as G

    x = g.get("league_today") or {}
    if x.get("day") != engine.day_key(now) or not (x.get("gummy") or x.get("baked")):
        return ""
    line = G.SCORE_LINE.format(gummy=f"{x['gummy']:g}", baked=f"{x['baked']:g}")
    w = x.get("week") or {}
    if w.get("gummy") or w.get("baked"):
        line += G.WEEK_TAIL.format(gummy=w.get("gummy", 0), baked=w.get("baked", 0))
    return line


def has_trophy(g: dict[str, Any], now: float) -> bool:
    """He holds this week's trophy (won last week, or shared it)."""
    return now < float((g.get("trophy") or {}).get("until") or 0)


def look(g: dict[str, Any], now: float) -> str:
    """What the picture shows: p/stage/condition/kiwi/outfit/visitor/branch/reaction/marks, and /room while home.py is on."""
    p = g["pet"]
    cond = engine.condition(g, now)
    react = ""
    if not g["dead"]:
        r = p.get("react")
        if r and now < float(r["until"]):
            react = r["k"]
        elif p.get("critical"):
            cond = "critical"  # seriously ill, day and night (G2)
        elif p["ill"] and cond != "sleeping":
            cond = "sick"
        elif napping(g, now) and cond not in ("boss", "sleeping"):
            cond = "napping"
    night = engine.is_night(now)
    worn = p["worn"] if p["worn"] and now - float(p.get("worn_at") or 0) < WORN_SECONDS else ""
    outfit = worn or (str(g.get("outfit") or "") if not night else "") or p["worn"] or ""
    marks = ""
    if not g["dead"]:
        if p["ill"] and not react:
            marks += W.ILLNESS[p["ill"]["key"]]["mark"]
        if g["stats"]["hygiene"] < 25:
            marks += "d"
        if birthday(g, now) and not night:
            marks += "c"
        if now < float(g.get("league_crown") or 0):
            marks += "K"  # won yesterday's League day
        if has_trophy(g, now):
            marks += "T"  # holds this week's trophy (G2)
        if p.get("dream") and (night or napping(g, now)) and not react:
            marks += W.DREAMS[p["dream"]["key"]]["mark"]
    if not night:
        h = int(engine.hour_of(now))
        marks += "m" if h < 10 else "e" if h >= 17 else ""  # the light in the room (Dubai time)
        if (engine.day_key(now) * 7 + h // 4 * 3) % 11 == 0:
            marks += "r"  # a little rain
    kiwi = "k" if now < float(g.get("kiwi_until") or 0) and not g["dead"] else ""
    vis = "v" if now < float(g.get("visitor_until") or 0) and not night and not g["dead"] else ""
    from app.gummy_game import home

    room = [home.code(g, now)] if home.on(g) else []
    return "/".join(["p", str(g["stage"]), cond, kiwi, outfit if not g["dead"] else "", vis, p["branch"] if g["stage"] >= 2 else "", react, marks, *room])


def public(g: dict[str, Any], now: float) -> dict[str, Any]:
    """For the website and the Passport profile."""
    p = g["pet"]
    from app.gummy_game import home

    return {"home": home.public(g) if home.on(g) else None, "stage_name": stage_name(g), "branch": p["branch"] or None, "generation": p["gen"], "age": age_years(g, now), "birthday": birthday(g, now),
            "personality": personality(p), "needs": {k: round(g["stats"][k]) for k in NEEDS}, "napping": napping(g, now),
            "dream": W.DREAMS[p["dream"]["key"]]["text"] if p.get("dream") else None, "ill": W.ILLNESS[p["ill"]["key"]]["name"] if p["ill"] else None,
            "critical": bool(p.get("critical")), "trophy": has_trophy(g, now),
            "loves": [W.FOODS[f][1] for f, x in p["known"].items() if x["feel"] == "love"],
            "hates": [W.FOODS[f][1] for f, x in p["known"].items() if x["feel"] == "yuck"],
            "wardrobe": [W.OUTFITS[k]["name"] for k in p["wardrobe"]], "wardrobe_total": len(W.OUTFITS), "wearing": W.OUTFITS[p["worn"]]["name"] if p["worn"] else None,
            "hall": p["hall"], "thought": need(g, now)[1]}
