"""GUMMY Life Support: the game itself, as pure functions over plain JSON state. No database, no Telegram, no clock: callers pass
`now` (unix seconds) and a Rnd. tools/gummy-life-preview/engine.js is a line-by-line copy for the interactive preview, and
tests/test_gummy_life_*.py replays one scripted session through both and compares every result (the parity test).

Everything tunable, and every line of text, is in rules.json. Design rules from the owner (2026-12-02): genuinely funny, social,
extremely simple; one editable message; no payments, wagering or token prizes of chance; no pressure to play overnight (GUMMY
sleeps from 00:00 to 07:00 Dubai time: nothing decays, nothing dies)."""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from typing import Any

from app.gummy_game import characters


class _Rules(Mapping[str, Any]):
    """The current character's rules.json (characters.use); GUMMY's when none is selected."""

    def __getitem__(self, k: str) -> Any:
        return characters.rules()[k]

    def __iter__(self) -> Iterator[str]:
        return iter(characters.rules())

    def __len__(self) -> int:
        return len(characters.rules())


RULES: Mapping[str, Any] = _Rules()


def text(key: str, default: str) -> str:
    """A line the original game has in the code; another character's rules replace it under "text"."""
    return (RULES.get("text") or {}).get(key, default)


STATS = ("health", "food", "happy", "iq")
DAY = 86400
HOUR = 3600
GENTLE_FLOOR = 15
# Boss battles are paused (owner, 2026-12-04: "a living pet, not a dashboard"). The service sets the game's "no_bosses" flag from this, so no
# boss spawns and one already there leaves quietly (nothing stolen). True brings them back; stored boss_wins are kept either way.
BOSSES = False


class Rnd:
    """mulberry32: the same numbers in Python and JavaScript for the same seed (the parity test depends on it)."""

    def __init__(self, seed: int) -> None:
        self.a = seed & 0xFFFFFFFF

    def next(self) -> float:
        self.a = (self.a + 0x6D2B79F5) & 0xFFFFFFFF
        t = self.a
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    def int(self, lo: int, hi: int) -> int:
        """lo..hi inclusive."""
        return lo + math.floor(self.next() * (hi - lo + 1))

    def pick(self, items: list[Any]) -> Any:
        return items[math.floor(self.next() * len(items))]


# --- time -----------------------------------------------------------------------------------------------------------------------


def local(now: float) -> float:
    return now + RULES["night"]["tz_offset_hours"] * HOUR


def day_key(now: float) -> int:
    return math.floor(local(now) / DAY)


def week_key(now: float) -> int:
    return math.floor((day_key(now) + 3) / 7)  # weeks start on Monday (1970-01-01 was a Thursday)


def hour_of(now: float) -> float:
    return (local(now) % DAY) / HOUR


def is_night(now: float) -> bool:
    n = RULES["night"]
    h = hour_of(now)
    return n["from_hour"] <= h < n["to_hour"]


def day_start(now: float) -> float:
    return day_key(now) * DAY - RULES["night"]["tz_offset_hours"] * HOUR


# --- state ----------------------------------------------------------------------------------------------------------------------


def new_state(now: float, rnd: Rnd) -> dict[str, Any]:
    s: dict[str, Any] = {"born_at": now, "stats": dict(RULES["start"]), "dead": False, "died_at": None, "cause": None, "deaths": 0,
                         "revives": 0, "revive_votes": [], "evo_xp": 0, "stage": 0, "last_tick": now, "next_event_at": None,
                         "boss": None, "boss_plan": None, "mission": None, "feed": [], "rev": 0}
    _plan_event(s, now, rnd)
    return s


def new_player(name: str) -> dict[str, Any]:
    return {"name": name, "points": 0, "day": None, "day_points": 0, "week": None, "week_points": 0, "counts": {}, "last": {},
            "achievements": [], "boss_wins": 0}


def r2(v: float) -> float:
    """Half-up to 2 decimals, the same as the JavaScript copy (Python's round() is half-to-even)."""
    return math.floor(v * 100 + 0.5) / 100


def r0(v: float) -> int:
    return math.floor(v + 0.5)


def _clamp(s: dict[str, Any], k: str) -> None:
    v = s["stats"][k]
    s["stats"][k] = r2(max(0, min(RULES["max"][k], v)))


def _apply(s: dict[str, Any], effects: dict[str, float]) -> None:
    for k, v in effects.items():
        if k in s["stats"]:
            s["stats"][k] += v
            _clamp(s, k)


def _say(s: dict[str, Any], line: str) -> None:
    s["feed"] = ([line] + s["feed"])[:3]
    s["rev"] += 1


def _plan_event(s: dict[str, Any], now: float, rnd: Rnd) -> None:
    lo, hi = RULES["events"]["every_minutes"]
    s["next_event_at"] = now + rnd.int(lo, hi) * 60


def stage_for(xp: float) -> int:
    return max(e["stage"] for e in RULES["evolutions"] if xp >= e["xp"])


def _xp(s: dict[str, Any], amount: float, out: list[str], levelled: bool = False) -> None:
    """The bear's XP. With the shared levels on (levels.py, BEAR_LEVELS_MODE) it is his lifetime XP: his form comes from this generation's part,
    and a new level announces itself (levelled: the amount already went through levels.add and its daily cap)."""
    lv = s.get("levels") or {}
    if lv.get("on"):
        from app.gummy_game import levels

        if not levelled:
            levels.counted(s, amount)
        s["evo_xp"] = round(s["evo_xp"] + amount, 2)
        stage = levels.stage_for(s)
        grew = stage > s["stage"]
        if grew:
            s["stage"] = stage
        said = len(out)
        levels.after_xp(s, out)
        if grew and not any(x.startswith("🌟") for x in out[said:]):  # a new form without a new level (a later generation growing up)
            line = RULES["evolve_line"].format(name=RULES["evolutions"][stage]["name"])
            _say(s, line)
            out.append(line)
        return
    s["evo_xp"] += amount
    stage = stage_for(s["evo_xp"])
    if stage > s["stage"]:
        s["stage"] = stage
        line = RULES["evolve_line"].format(name=RULES["evolutions"][stage]["name"])
        _say(s, line)
        out.append(line)


def points_xp(s: dict[str, Any], got: float, out: list[str]) -> None:
    """Personal points used to be the bear's XP too; with the shared levels on, his XP comes from the need a tap filled instead (levels.py)."""
    if not (s.get("levels") or {}).get("on"):
        _xp(s, got * RULES["xp_per_point"], out)


def _die(s: dict[str, Any], now: float, cause: str, out: list[str], boss: str = "") -> None:
    s["dead"], s["died_at"], s["revive_votes"] = True, now, []
    s["deaths"] += 1
    s["cause"] = RULES["death_causes"][cause].format(boss=boss)
    s["stats"]["health"] = 0
    line = RULES["death_lines"][0].format(cause=s["cause"], needed=RULES["revive"]["needed"])
    _say(s, line)
    out.append(line)


def scaled(full: int, kind: str, crowd: float | None) -> int:
    """A target for the people who really come (crowd: a typical recent day's caretakers; None = not known yet, the full target). Never above the
    full one, so it grows back with the group. Kinds: people, care (a number of actions), boss (hit points)."""
    if crowd is None:
        return full
    want = {"people": max(3, math.ceil(0.8 * crowd)), "pairs": max(2, math.ceil(0.5 * crowd)), "care": max(6, math.ceil(2 * crowd)),
            "boss": max(60, math.ceil(16 * crowd))}[kind]
    return min(full, want)


MISSION_SCALE = {"*people": "people", "*pairs": "pairs", "*trio": None}  # *trio is always 3 people: never scaled
# G2 (owner, 2026-12-05: "equal underlying rules for both characters"): with s["equal"] set (the pet layer is on) both bears' missions have
# the same full goals; their rules files differ (GUMMY 6 and 4, BAKED 5 and 3).
EQUAL_MISSION_GOALS = {"carers": 5, "pairs": 3}


def _mission_for(day: int, crowd: float | None = None, equal: bool = False) -> dict[str, Any]:
    m = RULES["missions"]["list"][day % len(RULES["missions"]["list"])]
    kind = MISSION_SCALE.get(m["action"], "care")
    full = EQUAL_MISSION_GOALS.get(m["key"], m["goal"]) if equal else m["goal"]
    goal = scaled(full, kind, crowd) if kind else full
    return {"day": day, "key": m["key"], "action": m["action"], "goal": goal, "text": m["text"].format(goal=goal),
            "progress": 0, "people": [], "done": False}


def _new_day(s: dict[str, Any], now: float, rnd: Rnd) -> None:
    d = day_key(now)
    if not s["mission"] or s["mission"]["day"] != d:
        s["mission"] = _mission_for(d, s.get("crowd"), bool(s.get("equal")))
    if not s["boss_plan"] or s["boss_plan"]["day"] != d:
        lo, hi = RULES["boss"]["spawn_hour"]
        b = rnd.pick(RULES["boss"]["list"])
        s["boss_plan"] = {"day": d, "at": day_start(now) + rnd.int(lo * 60, hi * 60) * 60, "key": b["key"], "spawned": False}


def _boss_def(key: str) -> dict[str, Any]:
    return next(b for b in RULES["boss"]["list"] if b["key"] == key)


def tick(s: dict[str, Any], now: float, rnd: Rnd, market: str | None = None) -> list[str]:
    """Bring the state up to `now`: hourly decay in steps (skipping the night), random events, the day's mission and boss.
    Returns the announcements made (also in the feed)."""
    out: list[str] = []
    if s.get("no_bosses"):
        s["boss"] = None
    t = s["last_tick"]
    was_night = is_night(t)
    while t < now:
        step = min(600.0, now - t)
        mid = t + step / 2
        t += step
        _new_day(s, t, rnd)
        if is_night(mid) or s["dead"]:
            was_night = is_night(mid)
            continue
        if was_night:  # the first daytime step after the night: he wakes up
            line = rnd.pick(RULES["wake_lines"])
            _say(s, line)
            out.append(line)
        was_night = False
        h = step / HOUR
        st = s["stats"]
        before = st["health"]
        equal = s.get("equal_decay") or {}  # the strategic League's equal bears (strategy.py); never set outside it
        for k, per in RULES["decay_per_hour"].items():
            st[k] -= equal.get(k, per) * h
            _clamp(s, k)
        if st["food"] <= 0:
            st["health"] -= RULES["starving_health_per_hour"] * h
        if st["happy"] <= 0:
            st["health"] -= RULES["miserable_health_per_hour"] * h
        if st["food"] > 60 and st["happy"] > 60:
            st["health"] += RULES["thriving_health_per_hour"] * h
        _clamp(s, "health")
        if s.get("gentle"):  # the deeper Tamagotchi (pet.py): being left alone makes him poorly, never dead
            st["health"] = max(st["health"], min(before, GENTLE_FLOOR))
        if st["health"] <= 0:
            _die(s, t, "food" if st["food"] <= 0 else "happy" if st["happy"] <= 0 else "health", out)
            continue
        if s["next_event_at"] is not None and t >= s["next_event_at"]:
            ev = RULES["events"]["market_" + market] if market in ("partying", "asleep") and rnd.next() < 0.5 else rnd.pick(RULES["events"]["list"])
            before = s["stats"]["health"]
            if not s.get("equal"):  # G2: the bears' events differ in numbers, so with equal rules they are words only
                _apply(s, ev["effects"])
            if s.get("gentle"):
                s["stats"]["health"] = max(s["stats"]["health"], min(before, GENTLE_FLOOR))
            _say(s, "📰 " + ev["text"])
            out.append("📰 " + ev["text"])
            _plan_event(s, t, rnd)
            if s["stats"]["health"] <= 0:
                _die(s, t, "health", out)
                continue
        plan = s["boss_plan"]
        if s.get("no_bosses"):  # paused: one already here leaves without taking anything
            s["boss"] = None
            continue
        if plan and not plan["spawned"] and t >= plan["at"] and not s["boss"]:
            b = _boss_def(plan["key"])
            plan["spawned"] = True
            hp = scaled(b["hp"], "boss", s.get("crowd"))
            s["boss"] = {"key": b["key"], "hp": hp, "max": hp, "ends_at": t + RULES["boss"]["duration_hours"] * HOUR, "hits": {}}
            line = f"{b['emoji']} BOSS: {b['name']}! {b['intro']}"
            _say(s, line)
            out.append(line)
        if s["boss"] and t >= s["boss"]["ends_at"]:
            b = _boss_def(s["boss"]["key"])
            before = s["stats"]["health"]
            _apply(s, b["steal"])
            if s.get("gentle"):
                s["stats"]["health"] = max(s["stats"]["health"], min(before, GENTLE_FLOOR))
            stole = ", ".join(f"took {abs(v)} {k}" for k, v in b["steal"].items())
            line = RULES["boss"]["lose_line"].format(boss=b["name"], stole=stole)
            s["boss"] = None
            _say(s, line)
            out.append(line)
            if s["stats"]["health"] <= 0:
                _die(s, t, "boss", out, b["name"])
    _new_day(s, now, rnd)  # today's mission and boss plan exist even before any time has passed
    s["last_tick"] = now
    if (s.get("levels") or {}).get("on"):  # the shared levels' good day (levels.py)
        from app.gummy_game import levels

        levels.tick(s, now, out)
    return out


# --- players --------------------------------------------------------------------------------------------------------------------


def _roll_player(p: dict[str, Any], now: float) -> None:
    if p["day"] != day_key(now):
        p["day"], p["day_points"] = day_key(now), 0
    if p["week"] != week_key(now):
        p["week"], p["week_points"] = week_key(now), 0


def _award(p: dict[str, Any], points: int, now: float) -> int:
    _roll_player(p, now)
    days = p.setdefault("days", [])
    if day_key(now) not in days:
        days.append(day_key(now))  # the days they played (returning players), last 60 kept
        del days[:-60]
    room = max(0, RULES["daily_point_cap"] - p["day_points"])
    got = min(points, room)
    p["points"] += got
    p["day_points"] += got
    p["week_points"] += got
    return got


def _need(p: dict[str, Any], k: str) -> int:
    if k in ("both", "both_days"):  # playing both games (set by the service: duo.py); the same achievement in GUMMY and BAKED
        return int(p.get(k) or 0)
    if k == "points":
        return p["points"]
    if k == "boss_wins":
        return p["boss_wins"]
    if k == "member":  # a linked Kiwi Passport (set by the service on every tap): the Passport-only badges
        return 1 if p.get("member") else 0
    if k == "days":
        return len(p.get("days") or [])
    return p["counts"].get(k, 0)


def achievements_due(p: dict[str, Any]) -> list[str]:
    have = []
    for key, a in RULES["achievements"].items():
        if key in p["achievements"]:
            continue
        ok = all(_need(p, k) >= n for k, n in a["need"].items())
        if ok:
            have.append(key)
    return have


def level_of(points: int) -> int:
    return sum(1 for x in RULES["levels"] if points >= x)


def title_of(p: dict[str, Any]) -> str | None:
    """The most recent achievement's title (shown on the leaderboard and the Passport)."""
    return RULES["achievements"][p["achievements"][-1]]["title"] if p["achievements"] else None


def cooldown(action: str) -> float:
    """How long one person waits before the same kind of care again (everybody else can do it meanwhile). Reviving never waits."""
    return 0.0 if action == "revive" else float((RULES.get("cooldowns") or {}).get(action, RULES["cooldown_minutes"])) * 60


def waiting(p: dict[str, Any] | None, action: str, now: float) -> float:
    """Seconds this person still waits for this kind of care (0: ready)."""
    last = ((p or {}).get("last") or {}).get(action)
    return 0.0 if last is None else max(0.0, cooldown(action) - (now - last))


def left(seconds: float) -> str:
    s = math.ceil(seconds)
    return f"{s // 60}:{s % 60:02d} min" if s >= 60 else f"{s} s"


def ready(p: dict[str, Any] | None, actions: list[str], now: float) -> str:
    """Three things they can do right now, as icons with names."""
    acts = RULES["actions"]
    return " · ".join([f"{acts[a]['emoji']} {acts[a]['label']}" for a in actions if not waiting(p, a, now)][:3])


def act(s: dict[str, Any], players: dict[str, dict[str, Any]], uid: str, name: str, action: str, now: float, rnd: Rnd,
        effects: dict[str, float] | None = None) -> dict[str, Any]:
    """One button press. Returns {ok, toast, points, announce: [..], new_achievements: [..]}. Ticks first.
    effects: a care menu choice's own effects (care.py) in place of the action's."""
    announce = tick(s, now, rnd)
    p = players.setdefault(uid, new_player(name))
    p["name"] = name
    a = RULES["actions"].get(action)
    if a is None:
        return {"ok": False, "toast": "?", "points": 0, "announce": announce, "new_achievements": []}
    if s["dead"] and action != "revive":
        return {"ok": False, "toast": rnd.pick(RULES["dead_lines"]), "points": 0, "announce": announce, "new_achievements": []}
    if not s["dead"] and action == "revive":
        return {"ok": False, "toast": text("alive", "GUMMY is alive. Please don't defibrillate the living."), "points": 0, "announce": announce, "new_achievements": []}
    wait = waiting(p, action, now)
    if wait:
        return {"ok": False, "toast": RULES["cooldown_line"].format(action=a["label"].lower(), left=left(wait)), "points": 0,
                "announce": announce, "new_achievements": [], "wait": wait}
    who = name
    points = a["points"]
    if action == "revive":
        votes = [v for v in s["revive_votes"] if now - v["at"] <= RULES["revive"]["window_minutes"] * 60]
        if any(v["uid"] == uid for v in votes):
            return {"ok": False, "toast": "You're already doing CPR. Someone else has to help!", "points": 0, "announce": announce,
                    "new_achievements": []}
        votes.append({"uid": uid, "name": name, "at": now})
        s["revive_votes"] = votes
        line = rnd.pick(a["lines"]).format(name=who) + f" ({len(votes)}/{RULES['revive']['needed']})"
        if len(votes) >= RULES["revive"]["needed"]:
            r = RULES["revive"]
            s["dead"], s["died_at"], s["cause"] = False, None, None
            s["stats"].update(health=r["health"], food=r["food"], happy=r["happy"])
            s["stats"]["iq"] = max(0, s["stats"]["iq"] - r["iq_penalty"])
            s["revives"] += 1
            names = ", ".join(v["name"] for v in votes)
            s["revive_votes"] = []
            line = RULES["revived_line"].format(names=names, iq=r["iq_penalty"])
            announce.append(line)
            _plan_event(s, now, rnd)
        _say(s, line)
        toast = line
    else:
        st = s["stats"]
        health_before = st["health"]
        if effects is not None:
            _apply(s, effects)
            line = rnd.pick(a["night_lines"] if is_night(now) and a.get("night_lines") else a["lines"]).format(name=who)
        elif action == "feed" and st["food"] >= a["overfed_at"]:
            _apply(s, a["effects"])
            _apply(s, a["overfed_effects"])
            s["stats"]["health"] = max(s["stats"]["health"], min(a["overfed_floor"], health_before))  # bloated, never killed by snacks
            line = rnd.pick(a["overfed_lines"]).format(name=who)
        elif action == "heal" and st["health"] >= a["useless_above"]:
            _apply(s, a["useless_effects"])
            line = rnd.pick(a["useless_lines"]).format(name=who)
            points = 0
        else:
            _apply(s, a["effects"])
            if action == "slap":
                lo, hi = a["happy_range"]
                _apply(s, {"happy": rnd.int(lo, hi)})
            line = rnd.pick(a["night_lines"] if is_night(now) and a.get("night_lines") else a["lines"]).format(name=who)  # he sleeps, the game doesn't
        _say(s, line)
        toast = line
        if s["boss"] and a["boss_damage"]:
            b = s["boss"]
            b["hp"] = max(0, b["hp"] - a["boss_damage"])
            b["hits"][uid] = b["hits"].get(uid, 0) + a["boss_damage"]
            points += 1
            if b["hp"] <= 0:
                bd = _boss_def(b["key"])
                hitters = list(b["hits"].keys())
                for h in hitters:
                    if h in players:
                        players[h]["boss_wins"] += 1
                        if h != uid:
                            players[h]["achievements"] += achievements_due(players[h])  # Boss Slayer for everyone who hit it
                line = RULES["boss"]["win_line"].format(boss=bd["name"], count=len(hitters), xp=RULES["boss"]["win_xp"])
                s["boss"] = None
                _say(s, line)
                announce.append(line)
                _xp(s, RULES["boss"]["win_xp"], announce)
        if s["stats"]["health"] <= 0:
            _die(s, now, "health", announce)
    p["counts"][action] = p["counts"].get(action, 0) + 1
    p["last"][action] = now
    g = RULES["group_hug"]
    recent = [r for r in s.get("recent", []) if now - r[1] <= g["minutes"] * 60 and r[0] != uid] + [[uid, now]]
    s["recent"] = recent
    if len(recent) >= g["people"] and now - (s.get("hug_at") or 0) >= g["cooldown_minutes"] * 60 and not s["dead"]:
        s["hug_at"] = now
        _apply(s, g["effects"])
        line = g["line"].format(count=len(recent))
        _say(s, line)
        announce.append(line)
    got = _award(p, points, now)
    points_xp(s, got, announce)
    m = s["mission"]
    if m and not m["done"] and m["day"] == day_key(now):
        if m["action"] == "*people":
            if uid not in m["people"]:
                m["people"].append(uid)
            m["progress"] = len(m["people"])
        elif m["action"] == action:
            m["progress"] += 1
        if m["progress"] >= m["goal"]:
            m["done"] = True
            line = RULES["missions"]["win_line"].format(mission=m["text"], xp=RULES["missions"]["win_xp"])
            _say(s, line)
            announce.append(line)
            _xp(s, RULES["missions"]["win_xp"], announce)
    new = achievements_due(p)
    p["achievements"] += new
    return {"ok": True, "toast": toast, "points": got, "announce": announce, "new_achievements": new}


def matched(window: list[list[Any]]) -> int:
    """How many different people each brought a kind of care of their own (one person doing three kinds counts once)."""
    kinds: dict[str, list[str]] = {}
    for _, u, a in window:
        if a not in kinds.setdefault(u, []):
            kinds[u].append(a)
    took: dict[str, str] = {}

    def give(u: str, seen: set[str]) -> bool:
        for a in kinds[u]:
            if a not in seen:
                seen.add(a)
                if a not in took or give(took[a], seen):
                    took[a] = u
                    return True
        return False

    return sum(give(u, set()) for u in kinds)


def coop(s: dict[str, Any], uid: str, action: str, now: float) -> list[str]:
    """Today's cooperation mission (owner, 2026-12-04: missions about people together, not one button many times), for what act() doesn't
    count: "*trio" (3 people, 3 kinds of care, within an hour), "*pairs" (people who each gave 2 kinds today), and "*people" for room chores.
    The service calls it after every tap that counted (idempotent for "*people"); the preview's engine has no such taps. Returns the
    announcement, the same win line and XP as before."""
    m = s.get("mission")
    if not m or m["done"] or m["day"] != day_key(now) or s["dead"]:
        return []
    if m["action"] == "*people":
        if uid not in m["people"]:
            m["people"].append(uid)
        m["progress"] = len(m["people"])
    elif m["action"] == "*pairs":
        mine = m.setdefault("kinds", {}).setdefault(uid, [])
        if action not in mine:
            mine.append(action)
        m["progress"] = sum(1 for k in m["kinds"].values() if len(k) >= 2)
    elif m["action"] == "*trio":
        m["window"] = [x for x in m.get("window") or [] if now - x[0] <= HOUR] + [[now, uid, action]]
        m["progress"] = max(m["progress"], min(m["goal"], matched(m["window"])))
    else:
        return []
    if m["progress"] < m["goal"]:
        return []
    m["done"] = True
    m["window"] = []
    out: list[str] = []
    line = RULES["missions"]["win_line"].format(mission=m["text"], xp=RULES["missions"]["win_xp"])
    _say(s, line)
    out.append(line)
    _xp(s, RULES["missions"]["win_xp"], out)
    return out


# --- fair rankings ----------------------------------------------------------------------------------------------------------------


def standing(p: dict[str, Any], day: int) -> tuple[int, int, float]:
    """How a caretaker's day ranks (owner, 2026-12-04: never by name or Telegram id): points, then how many kinds of care they gave that
    day, then who reached that score first. The service keeps p["tie"] = {day, kinds, at}; without it the last two are unknown (equal)."""
    pts = p["day_points"] if p.get("day") == day else 0
    tie = p.get("tie") or {}
    same = tie.get("day") == day
    at = tie.get("at") if same else None
    return pts, len(tie.get("kinds") or []) if same else 0, -float(at) if at else float("-inf")


def ranked(items: list[tuple[Any, str, str]]) -> list[tuple[int, Any, str, str]]:
    """[(key, name, uid)] -> [(place, key, name, uid)], best first. Equal keys share a place; inside a shared place they're listed by name,
    which decides nothing."""
    out: list[tuple[int, Any, str, str]] = []
    for i, (k, nm, uid) in enumerate(sorted(sorted(items, key=lambda x: x[1]), key=lambda x: x[0], reverse=True)):
        out.append((out[-1][0] if out and out[-1][1] == k else i + 1, k, nm, uid))
    return out


# --- what people see ------------------------------------------------------------------------------------------------------------


def chain_buy(s: dict[str, Any], usd: float, now: float, rnd: Rnd) -> str | None:
    """An on-chain GUMMY purchase is shown in the feed and changes nothing in the game (owner, 2026-12-02: market activity is kept
    apart from game progression). At most hour_cap lines an hour; nothing while he's dead or asleep. Returns the line."""
    tick(s, now, rnd)
    if s["dead"] or usd <= 0:  # shown day and night
        return None
    c = RULES["chain_buy"]
    hour = math.floor(now / HOUR)
    if s.get("chain_hour") != hour:
        s["chain_hour"], s["chain_lines"] = hour, 0
    if s.get("chain_lines", 0) >= c["hour_cap"]:
        return None
    s["chain_lines"] = s.get("chain_lines", 0) + 1
    line = rnd.pick(c["lines"]).format(usd=f"{math.floor(usd + 0.5):,}")  # half-up, as in the JavaScript copy
    _say(s, line)
    return line


def crown(s: dict[str, Any], players: dict[str, dict[str, Any]], day: int) -> str | None:
    """Yesterday's head caretaker (standing(): points, then kinds of care, then who got there first), announced once in the message. A
    complete tie crowns everyone in it. None when nobody played."""
    if s.get("crowned") == day:
        return None
    s["crowned"] = day
    best = ranked([(standing(p, day), p["name"], k) for k, p in players.items() if p.get("day") == day and p["day_points"] > 0])
    if not best:
        return None
    line = RULES["crown_line"].format(name=" & ".join(x[2] for x in best if x[0] == 1), points=best[0][1][0])
    _say(s, line)
    return line


def condition(s: dict[str, Any], now: float) -> str:
    st = s["stats"]
    if s["dead"]:
        return "dead"
    if is_night(now):
        return "sleeping"
    if s["boss"]:
        return "boss"
    if st["health"] < 30:
        return "sick"
    if st["food"] < 25:
        return "hungry"
    if st["happy"] < 30:
        return "sad"
    if st["happy"] > 75 and st["health"] > 60:
        return "happy"
    return "ok"


def bar(v: float, top: float = 100) -> str:
    n = max(0, min(8, r0(v / top * 8)))
    return "▰" * n + "▱" * (8 - n)


def a_revive() -> str:
    return str(RULES["actions"]["revive"]["label"])


def age_days(s: dict[str, Any], now: float) -> int:
    return int((now - s["born_at"]) // DAY)


def caption(s: dict[str, Any], now: float) -> str:
    """The game message's text (Telegram HTML, under 1024 characters)."""
    st = s["stats"]
    stage = RULES["evolutions"][s["stage"]]["name"]
    lines = [f"{text('title', '🍬 <b>GUMMY Life Support</b>')} · {stage} · day {age_days(s, now) + 1}"]
    if s["dead"]:
        lines.append(f"{text('dead', '💀 <b>DEAD</b>')}: {s['cause']}. {a_revive()} {len(s['revive_votes'])}/{RULES['revive']['needed']}")
    elif is_night(now):
        lines.append(text("asleep", "💤 GUMMY is asleep (he still feels everything). Every button works: tap away."))
    lines += [f"❤️ Health {bar(st['health'])} {r0(st['health'])}",
              f"🍔 Food   {bar(st['food'])} {r0(st['food'])}",
              f"😊 Mood   {bar(st['happy'])} {r0(st['happy'])}",
              f"🧠 IQ {r0(st['iq'])} · ☠️ died {s['deaths']}x · ⚡ revived {s['revives']}x"]
    if s["boss"]:
        b = s["boss"]
        bd = _boss_def(b["key"])
        left = max(0, math.ceil((b["ends_at"] - now) / 60))
        lines.append(f"{bd['emoji']} <b>{bd['name']}</b> {bar(b['hp'], b['max'])} {b['hp']}/{b['max']} HP · {left // 60}h{left % 60:02d} left")
    m = s["mission"]
    if m:
        progress = "done ✅" if m["done"] else f"{m['progress']}/{m['goal']}"
        lines.append(f"🎯 {m['text']}: {progress}")
    nxt = next((e for e in RULES["evolutions"] if e["xp"] > s["evo_xp"]), None)
    lines.append(f"✨ Evolution {math.floor(s['evo_xp'])}" + (f"/{nxt['xp']} → {nxt['name']}" if nxt else " (final form)"))
    if s["feed"]:
        lines.append("")
        lines += [_esc(x) for x in s["feed"]]
    return "\n".join(lines)


def _esc(t: str) -> str:
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def buttons(s: dict[str, Any], prefix: str = "gg:") -> list[list[dict[str, str]]]:
    a = RULES["actions"]
    if s["dead"]:
        return [[{"text": f"{a['revive']['emoji']} {a['revive']['label']} ({len(s['revive_votes'])}/{RULES['revive']['needed']})", "callback_data": prefix + "revive"}],
                [{"text": "🏆 Top", "callback_data": prefix + "top"}, {"text": "❓ How", "callback_data": prefix + "help"}]]
    row1 = [{"text": f"{a[k]['emoji']} {a[k]['label']}", "callback_data": prefix + k} for k in ("feed", "slap", "heal")]
    row2 = [{"text": f"{a[k]['emoji']} {a[k]['label']}", "callback_data": prefix + k} for k in ("educate", "exercise")]
    return [row1, row2 + [{"text": "🏆 Top", "callback_data": prefix + "top"}]]


def leaderboard(players: dict[str, dict[str, Any]], now: float, uid: str | None = None, n: int = 5) -> str:
    """The 🏆 popup (Telegram allows 200 characters in an alert): today's and this week's top caretakers, and your place."""
    d, w = day_key(now), week_key(now)
    today = ranked([(standing(p, d), p["name"], k) for k, p in players.items() if standing(p, d)[0] > 0])[:n]
    week = ranked([((p["week_points"] if p["week"] == w else 0,), p["name"], k) for k, p in players.items()
                   if (p["week_points"] if p["week"] == w else 0) > 0])[:3]
    out = ["Today: " + (" · ".join(f"{x[0]}.{x[2][:10]} {x[1][0]}" for x in today) or "nobody yet"),
           "Week: " + (" · ".join(f"{x[0]}.{x[2][:10]} {x[1][0]}" for x in week) or "nobody yet")]
    if uid and uid in players:
        p = players[uid]
        out.append(f"You: {p['day_points'] if p['day'] == d else 0} today, level {level_of(p['points'])}")
    return "\n".join(out)[:200]


def help_text() -> str:
    return text("help", HELP)[:200]


HELP = ("Keep GUMMY alive together. Tap a button: 🍬 food, 💉 health, 🏋️ health (costs food), 📚 IQ (he hates it), 👋 mood (risky). "
        "Dead? 3 people tap Revive. He naps 00-07 Dubai but plays 24/7.")[:200]
