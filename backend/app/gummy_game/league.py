"""The GUMMY VS BAKED Tamagotchi League (owner, 2026-12-02). LEAGUE_MODE: off | live. It replaces the simple daily match (versus.py) and the old
weekly match (duo.py) while it's on. It is the same game: the score is read from care in the two Tamagotchis. No bets, no prizes, nothing that
can be bought, nothing about trading, nothing at night.

A day is 100 points, Dubai time, counted only while the bears are awake (07:00 to midnight):
  health 15, happiness 15   his average, read every minute
  balanced care 20          how evenly the different kinds of care were spread (effective care, below)
  teamwork 20               team moments: 3 people doing 3 different kinds of care within 20 minutes (8 moments = full marks)
  people 10                 caretakers who did 2 kinds of care, per 1,000 members of the group, against the better of the two
  challenge 20              today's challenge, a different one each weekday (CHALLENGES)

Effective care (no button spam): a person's 1st tap of a kind in a day counts 1, the 2nd 1/2, the 3rd 1/4, later ones nothing; what the tap
gives him shrinks too. Every kind of care also costs him something. Nobody can be in more than 3 team moments a day.
Sizes are fair: averages and team moments don't grow with a group, people are per 1,000 members.

Monday to Sunday is a season: most days won is champion; equal days, more points; equal points, a draw. The bears keep everything between
seasons. A day's winner wears the crown until the next result. A champion gets an outfit only champions have, and a trophy on his Passport.
Results are kept for good (table gg_league). The personal daily goals and their fixed 1 token have nothing to do with who wins."""

from __future__ import annotations

import logging
import math
import re
import time
from datetime import timedelta
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, duo, engine, versus

log = logging.getLogger(__name__)
KEY = "gg_league"
PREFIX = "lg:"
CARE = versus.CARE
WEIGHT = (1.0, 0.5, 0.25)
GAIN = (1.0, 0.6, 0.35, 0.2)
# what each kind of care costs him on top of the game's own costs (pet.COST, rules.json)
TRADEOFF: dict[str, dict[str, float]] = {"heal": {"happy": -3}, "cuddle": {"energy": -3}, "rest": {"food": -4}, "wash": {"happy": -2}}
MIN_CARE = 12
TEAM_PEOPLE, TEAM_KINDS, TEAM_SECONDS, TEAM_FULL, TEAM_MAX_EACH = 3, 3, 1200, 8, 3
KIND_PEOPLE = 3
ROUNDS: dict[str, tuple[int, str, str]] = {"health": (15, "❤️", "health"), "happy": (15, "😊", "happiness"), "balance": (20, "⚖️", "balanced care"),
                                           "team": (20, "🤝", "teamwork"), "people": (10, "👥", "people"), "challenge": (20, "🎯", "challenge")}
STATS = ("health", "happy", "food", "hygiene", "energy", "affection")
# by weekday, Monday first: the rule people see, and the best plan
CHALLENGES: tuple[dict[str, str], ...] = (
    {"key": "clean", "name": "Spring Clean", "emoji": "🧼", "rule": "His average cleanliness today.",
     "plan": "Wash little and often. Feeding and workouts make him dirty, so follow them with a wash."},
    {"key": "steady", "name": "Steady Tummy", "emoji": "🍽️", "rule": "The share of the day his food is between 50 and 90. Overfeeding loses.",
     "plan": "Small snacks, spread out. Stop above 80. Bedtimes and workouts make him hungrier."},
    {"key": "school", "name": "School Day", "emoji": "📚", "rule": "Lessons (effective care, up to 10) times his average happiness. Lessons sadden him.",
     "plan": "Ten lessons from different people, each followed by play or a cuddle."},
    {"key": "hugs", "name": "Group Therapy", "emoji": "🫂", "rule": "His average affection.",
     "plan": "Cuddles from many different people. The same person's third is worth little."},
    {"key": "pace", "name": "Gym and Nap", "emoji": "🏋️", "rule": "Workouts and bedtimes in pairs (effective care, 6 pairs = full marks).",
     "plan": "For every workout, somebody else tucks him in. One without the other scores nothing."},
    {"key": "house", "name": "Full House", "emoji": "🏠", "rule": f"How many of the 8 kinds of care were done by {KIND_PEOPLE} different people.",
     "plan": "Find the kind that's missing people and do that one. The favourite is already covered."},
    {"key": "weak", "name": "Weakest Link", "emoji": "🩹", "rule": "The average of his lowest need, minute by minute.",
     "plan": "Always do whatever is lowest. One empty bar sinks the day."},
)
CHAMPION_OUTFITS = ("champ_belt", "champ_laurel", "champ_medal", "champ_robe")  # season 1, 2, 3, 4, then from the first one again
RESULT_HOUR = versus.RESULT_HOUR
SAY_HOURS = versus.TROLL_HOURS
NAMES = {"gummy": "🍬 GUMMY", "baked": "BAKED 💚"}


def mode(settings: Any = None) -> str:
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    return "live" if str(getattr(settings, "league_mode", "off")) == "live" else "off"


def challenge(day: int) -> dict[str, str]:
    return CHALLENGES[(day + 3) % 7]


def week_of(day: int) -> int:
    return (day + 3) // 7


def _other(who: str) -> str:
    return "baked" if who == "gummy" else "gummy"


# --- what is counted ---------------------------------------------------------------------------------------------------------------------------


def _empty() -> dict[str, Any]:
    return {"n": 0, "sum": dict.fromkeys(STATS, 0.0), "weak": 0.0, "steady": 0, "care": {}, "moments": 0, "window": [], "inm": {}}


def _rec(v: dict[str, Any], day: int) -> dict[str, Any]:
    days = v.setdefault("league", {})
    if str(day) not in days:
        days[str(day)] = _empty()
        for k in sorted(days, key=int)[:-3]:
            days.pop(k)
    return days[str(day)]


def sample(v: dict[str, Any], now: float) -> None:
    """Once a minute while he's awake: his needs (dead counts as nothing)."""
    if engine.is_night(now):
        return
    g, r = v["game"], _rec(v, engine.day_key(now))
    st = {k: (0.0 if g["dead"] else float(g["stats"].get(k, 0))) for k in STATS}
    r["n"] += 1
    for k in STATS:
        r["sum"][k] = round(r["sum"][k] + st[k], 1)
    r["weak"] = round(r["weak"] + min(st.values()), 1)
    r["steady"] += 1 if 50 <= st["food"] <= 90 else 0


def done_today(v: dict[str, Any], uid: str, action: str, now: float) -> int:
    """How often this person did this kind of care today (before this tap)."""
    r = (v.get("league") or {}).get(str(engine.day_key(now))) or {}
    return int(((r.get("care") or {}).get(uid) or {}).get(action) or 0)


def soften(g: dict[str, Any], before: dict[str, float], times: int, action: str) -> None:
    """After a tap the engine accepted: what it gave him shrinks with every repeat (diminishing returns), and it costs him something."""
    f = GAIN[min(times, len(GAIN) - 1)]
    for k, was in before.items():
        d = g["stats"].get(k, 0) - was
        if d > 0 and f < 1:
            g["stats"][k] = engine.r2(was + d * f)
    for k, d in TRADEOFF.get(action, {}).items():
        was = g["stats"][k]
        g["stats"][k] = engine.r2(max(min(was, engine.GENTLE_FLOOR), was + d))  # a cost never takes a need below the gentle floor


def on_care(v: dict[str, Any], uid: str, action: str, now: float) -> list[str]:
    """A care tap that counted. Returns what to say (a team moment)."""
    if action not in CARE or engine.is_night(now):
        return []
    r = _rec(v, engine.day_key(now))
    mine = r["care"].setdefault(uid, {})
    mine[action] = mine.get(action, 0) + 1
    if mine[action] > len(WEIGHT) or r["inm"].get(uid, 0) >= TEAM_MAX_EACH:
        return []
    r["window"] = [x for x in r["window"] if now - x[0] <= TEAM_SECONDS] + [[now, uid, action]]
    if not _matched(r["window"]):
        return []
    people = {x[1] for x in r["window"]}
    for u in people:
        r["inm"][u] = r["inm"].get(u, 0) + 1
    r["window"] = []
    r["moments"] += 1
    if r["moments"] > TEAM_FULL:
        return []
    return [f"🤝 Team moment {r['moments']}/{TEAM_FULL}: {len(people)} people, different care, one bear."]


def _matched(window: list[list[Any]]) -> bool:
    """Three different people, each with a kind of care of their own (not one person doing three while two watch)."""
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

    return sum(give(u, set()) for u in kinds) >= TEAM_PEOPLE


def effective(care: dict[str, dict[str, int]]) -> dict[str, float]:
    out = dict.fromkeys(CARE, 0.0)
    for kinds in care.values():
        for a, n in kinds.items():
            out[a] += sum(WEIGHT[: min(n, len(WEIGHT))])
    return out


def balance(eff: dict[str, float]) -> float:
    total = sum(eff.values())
    if not total:
        return 0.0
    ent = -sum(x / total * math.log(x / total) for x in eff.values() if x) / math.log(len(CARE))
    return round(100 * ent * min(1.0, total / MIN_CARE), 1)


def challenge_value(key: str, r: dict[str, Any], eff: dict[str, float]) -> float:
    """0 to 100."""
    n = r["n"] or 1
    avg = {k: r["sum"][k] / n for k in STATS}
    if key == "clean":
        x = avg["hygiene"]
    elif key == "steady":
        x = 100 * r["steady"] / n
    elif key == "school":
        x = min(1.0, eff["educate"] / 10) * avg["happy"]
    elif key == "hugs":
        x = avg["affection"]
    elif key == "pace":
        x = 100 * min(1.0, min(eff["exercise"], eff["rest"]) / 6)
    elif key == "house":
        x = 100 * sum(sum(1 for kinds in r["care"].values() if kinds.get(a)) >= KIND_PEOPLE for a in CARE) / len(CARE)
    else:
        x = r["weak"] / n
    return round(x, 1)


def day_facts(v: dict[str, Any], members: int, day: int) -> dict[str, Any]:
    r = (v.get("league") or {}).get(str(day)) or _empty()
    n, eff = r["n"] or 1, effective(r["care"])
    people = sum(1 for kinds in r["care"].values() if len(kinds) >= 2)
    return {"health": round(r["sum"]["health"] / n, 1), "happy": round(r["sum"]["happy"] / n, 1), "balance": balance(eff), "moments": r["moments"],
            "team": round(100 * min(r["moments"], TEAM_FULL) / TEAM_FULL, 1), "people": round(1000 * people / members, 4) if members else 0.0,
            "caretakers": people, "anyone": len(r["care"]), "members": members, "challenge": challenge_value(challenge(day)["key"], r, eff),
            "eff": {a: round(x, 2) for a, x in eff.items()}, "samples": r["n"]}


def score(facts_: dict[str, dict[str, Any]]) -> dict[str, dict[str, float]]:
    best = max(f["people"] for f in facts_.values()) or 1.0
    out = {}
    for who, f in facts_.items():
        pts = {k: round(w * (f["people"] / best if k == "people" else f[k] / 100), 1) for k, (w, _, _) in ROUNDS.items()}
        out[who] = {**pts, "total": round(sum(pts.values()), 1)}
    return out


def facts(db: Session, day: int, mine: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    from app.models.exchange import ExSetting

    members = duo.state(db).get("members") or {}
    out = {}
    for c in characters.ALL.values():
        if mine is not None and c.key == characters.current().key:
            v = mine
        else:
            row = db.get(ExSetting, c.state_key)
            v = dict(row.value or {}) if row is not None else {}
        out[c.key] = day_facts(v, int(members.get(c.key) or 0), day)
    return out


def live(db: Session, now: float | None = None, mine: dict[str, Any] | None = None) -> dict[str, Any]:
    day = engine.day_key(now or time.time())
    f = facts(db, day, mine)
    return {"day": day, "challenge": challenge(day), "facts": f, "score": score(f)}


# --- the records -------------------------------------------------------------------------------------------------------------------------------


def _state(db: Session) -> dict[str, Any]:
    import copy

    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY, populate_existing=True)
    return copy.deepcopy(dict(row.value or {})) if row is not None else {}


def _save(db: Session, st: dict[str, Any]) -> None:
    from app.models.exchange import ExSetting

    db.merge(ExSetting(key=KEY, value=st, updated_at=utcnow()))
    db.flush()


def rows(db: Session, kind: str) -> list[Any]:
    from app.models.gummy_life import GgLeague

    return list(db.scalars(select(GgLeague).where(GgLeague.kind == kind).order_by(GgLeague.ref)))


def _record(db: Session, kind: str, ref: int, winner: str | None, data: dict[str, Any]) -> None:
    """Once, for good (nothing ever changes or removes a result)."""
    from sqlalchemy.exc import IntegrityError

    from app.models.gummy_life import GgLeague

    try:
        with db.begin_nested():
            db.add(GgLeague(kind=kind, ref=ref, winner=winner, data=data))
    except IntegrityError:
        pass


def standings(days: list[Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"wins": {"gummy": 0, "baked": 0}, "points": {"gummy": 0.0, "baked": 0.0}, "draws": 0, "played": len(days)}
    for d in days:
        if d.winner:
            out["wins"][d.winner] += 1
        else:
            out["draws"] += 1
        for w in out["points"]:
            out["points"][w] = round(out["points"][w] + d.data["score"][w]["total"], 1)
    return out


def champion(s: dict[str, Any]) -> str | None:
    for t in (s["wins"], s["points"]):
        if t["gummy"] != t["baked"]:
            return max(t, key=lambda w: t[w])
    return None


def history(db: Session) -> dict[str, Any]:
    """Every result ever, summed up."""
    days, seasons = rows(db, "day"), rows(db, "season")
    best = max(((d.data["score"][w]["total"], w, d.ref) for d in days for w in ("gummy", "baked")), default=None)
    gap = max(((round(abs(d.data["score"]["gummy"]["total"] - d.data["score"]["baked"]["total"]), 1), d.winner, d.ref) for d in days if d.winner), default=None)
    who, run, top = None, 0, (None, 0)
    for d in days:
        run = run + 1 if d.winner and d.winner == who else 1 if d.winner else 0
        who = d.winner
        if run > top[1]:
            top = (who, run)
    return {"days": standings(days), "titles": {w: sum(1 for s in seasons if s.winner == w) for w in ("gummy", "baked")},
            "season_draws": sum(1 for s in seasons if s.winner is None), "best": best, "gap": gap, "streak": top,
            "seasons": [{"n": s.data["n"], "winner": s.winner, "wins": s.data["standings"]["wins"], "points": s.data["standings"]["points"]} for s in seasons[-12:]],
            "recent": [{"day": d.ref, "winner": d.winner, "gummy": d.data["score"]["gummy"]["total"], "baked": d.data["score"]["baked"]["total"],
                        "challenge": d.data["challenge"]} for d in days[-14:]]}


def season_now(db: Session, day: int) -> dict[str, Any]:
    first, wk = _state(db).get("first_week"), week_of(day)
    n = wk - first + 1 if first is not None and wk >= first else 0
    return {"n": n, "name": f"Season {n}" if n else "Pre-season", **standings([d for d in rows(db, "day") if week_of(d.ref) == wk])}


def trophies(db: Session, who: str) -> list[dict[str, Any]]:
    """His championships, for his Passport profile."""
    return [{"n": s.data["n"], "wins": s.data["standings"]["wins"][who], "points": s.data["standings"]["points"][who], "outfit": s.data["outfit"]}
            for s in rows(db, "season") if s.winner == who]


# --- words (real numbers only) ------------------------------------------------------------------------------------------------------------------


def advice(who: str, x: dict[str, Any]) -> tuple[str, str]:
    """(round, the next best move): the round with the most points left for him, read from today's real numbers."""
    f, s = x["facts"][who], x["score"][who]
    if f["anyone"] == 0:
        return "people", "Nobody has looked after him yet today. Two different kinds of care count you in."
    room = {k: ROUNDS[k][0] - s[k] for k in ROUNDS}
    k = max(room, key=lambda r: room[r])
    if k == "challenge":
        return k, x["challenge"]["plan"]
    if k == "balance":
        low = min(CARE, key=lambda a: (f["eff"][a], CARE.index(a)))
        with characters.use(who):
            return k, f"{engine.RULES['actions'][low]['label']} is the care he's had least of today. Do that one."
    if k == "team":
        left = max(0, TEAM_FULL - f["moments"])
        return k, f"Three people, three different kinds of care, within twenty minutes. Agree who does what: {left} team moments left to win."
    if k == "people":
        return k, "Bring one more caretaker. Two different kinds of care count them in."
    return k, ("Find his lowest bar and fix it: health is read every minute." if k == "health" else
               "Favourite foods, play and cuddles: his mood is read every minute.")


LEAD = {
    "gummy": {"team": "My people work as a team ({me} v {them}). BAKED's people work as a pile.",
              "challenge": "Today's challenge: me {me}, BAKED {them}. I practised being alive for this."},
    "baked": {"team": "Teamwork: me {me}, GUMMY {them}. We coordinate by not moving.", "challenge": "Challenge: {me} to {them}. I didn't know it had started."},
}
TRAIL = {
    "gummy": {"team": "BAKED's people are coordinating ({them} to {me}). It's sinister. Mine are individually lovely.",
              "challenge": "BAKED leads today's challenge {them} to {me}. I'd like to see his homework."},
    "baked": {"team": "GUMMY's people have a schedule ({them} to {me}). Who makes a schedule.",
              "challenge": "GUMMY leads the challenge {them} to {me}. He's sweating on the trophy."},
}


def gap_round(me: str, x: dict[str, Any]) -> tuple[str, float]:
    gap = {k: x["score"][me][k] - x["score"][_other(me)][k] for k in ROUNDS}
    k = max(gap, key=lambda r: abs(gap[r]))
    return k, gap[k]


def troll(me: str, x: dict[str, Any]) -> str | None:
    k, gap = gap_round(me, x)
    if abs(gap) < 1:
        return None
    words = {**(versus.LEAD if gap > 0 else versus.TRAIL)[me], **(LEAD if gap > 0 else TRAIL)[me]}[k]
    return "😏 " + words.format(me=f"{round(x['facts'][me][k], 1):g}", them=f"{round(x['facts'][_other(me)][k], 1):g}")


SEASON_WIN = {"gummy": "I'd like to thank my drip.", "baked": "I won in my sleep. Literally."}
SEASON_LOSE = {"gummy": "I demand a recount and a blanket.", "baked": "Congratulations. I'm still on the couch, so who really won."}


def day_line(me: str, d: Any) -> str:
    s = d.data["score"]
    head = f"{NAMES['gummy']} {s['gummy']['total']:g} v {s['baked']['total']:g} {NAMES['baked']}"
    if d.winner is None:
        return f"🏆 League: yesterday was a draw. {head}. Nobody wears the crown, and they're both looking at it."
    return f"🏆 League: {d.winner.upper()} won the day and wears the crown! {head}. “{(versus.WIN if d.winner == me else versus.LOSE)[me]}”"


def season_line(me: str, s: Any) -> str:
    from app.gummy_game import pet_words as W

    w = s.data["standings"]["wins"]
    if s.winner is None:
        return f"🏆 Season {s.data['n']} is a draw, {w['gummy']} days each. The trophy stays in the fridge."
    return (f"👑 SEASON {s.data['n']} CHAMPION: {s.winner.upper()}, {w[s.winner]} days to {w[_other(s.winner)]}! He gets "
            f"{W.OUTFITS[s.data['outfit']]['name']} and a trophy on his Passport. “{(SEASON_WIN if s.winner == me else SEASON_LOSE)[me]}”")


# --- the AI's lines (the owner's PC only; no PC, or a line that breaks a rule: the written ones stand) ---------------------------------------------

VOICE = {"gummy": "You write for GUMMY, a pink, dramatic gummy bear on life support.",
         "baked": "You write for BAKED, a green, lazy, sarcastic gummy bear on a couch ('baked' means oven-baked or relaxed, never drugs)."}
RULES = ("Deadpan, kind, short. English only. No digits (only the placeholders), no emojis, hashtags, links or mentions. Nobody real, no money, prices, "
         "tokens, trading, drugs, alcohol or cruelty. Never tell anyone to stay up, hurry or buy anything. Answer with JSON: {\"text\": \"...\"}")


def build(me: str, x: dict[str, Any]) -> dict[str, Any]:
    from app.gummy_game import story

    them = _other(me)
    k, _ = gap_round(me, x)
    a, b = x["score"][me]["total"], x["score"][them]["total"]
    user = "\n".join([
        f"{me.upper()} is {'ahead of' if a > b else 'behind' if a < b else 'level with'} {them.upper()} in today's care match.",
        f"{{v1}} = {me.upper()}'s score, {{v2}} = {them.upper()}'s score, {{v3}} = {me.upper()}'s {ROUNDS[k][2]}, {{v4}} = {them.upper()}'s {ROUNDS[k][2]}.",
        f"What his caretakers should do next (true, keep its meaning): {re.sub(r": [0-9]+ team moments left to win", "", advice(me, x)[1])}",
        "Write two short sentences in his voice: first a friendly dig at the other bear about the score, using one or two placeholders; then that advice, said his way."])
    return {"system": f"{VOICE[me]} {RULES}", "user": user, "schema": story.SCHEMA, "text": user, "pc_only": True, "league": True,
            "vmap": {"v1": a, "v2": b, "v3": x["facts"][me][k], "v4": x["facts"][them][k]}, "nmap": {}}


def ask(db: Session, st: dict[str, Any], me: str, x: dict[str, Any], slot: str) -> None:
    from app.gummy_game import story
    from app.intel import router

    key = f"{slot}:{me}"
    ids = st.setdefault("ai", {})
    if key in ids:
        return
    try:
        job = router.enqueue(db, story.PC_KIND, build(me, x), priority="bulk", key=f"lg:{key}")
        ids[key] = job.id if job is not None else -1
    except Exception as exc:  # noqa: BLE001 - no PC: the written line stands
        log.info("league line not asked of the PC (%s)", type(exc).__name__)
        ids[key] = -1
    for old in list(ids)[:-6]:
        ids.pop(old)


def accept(output: Any, payload: dict[str, Any]) -> str | None:
    """The PC's line under the story's rules and the comedy desk's forbidden words, with at least one real number in it."""
    from app.gummy_game import comedy, story

    raw = (output or {}).get("text") if isinstance(output, dict) else output
    if not isinstance(raw, str) or not any(f"{{{p}}}" in raw for p in payload.get("vmap") or {}) or comedy.FORBIDDEN.search(raw):
        return None
    line = story.accept(output, payload)
    return line.replace(".00", "") if line else None


def ai_line(db: Session, st: dict[str, Any], key: str) -> str | None:
    from app.models.intel import IntelJob

    jid = (st.get("ai") or {}).get(key)
    if not jid or jid < 0:
        return None
    job = db.get(IntelJob, jid)
    if job is None or job.result_by != "pc" or not job.result:
        return None
    return accept((job.result or {}).get("output"), job.payload or {})


# --- every minute -------------------------------------------------------------------------------------------------------------------------------


def tick(db: Session, settings: Any, v: dict[str, Any], now: float | None = None) -> dict[str, list[str]]:
    """This bear's side. Mutates v (the caller saves it)."""
    out: dict[str, list[str]] = {"feed": [], "big": []}
    now = now or time.time()
    sample(v, now)
    if not duo.active(db, settings):
        return out
    me, day, h = characters.current().key, engine.day_key(now), engine.hour_of(now)
    st = _state(db)
    before = repr(st)
    if st.get("first_week") is None:
        st["first_week"] = week_of(day) + (0 if (day + 3) % 7 == 0 else 1)  # season 1 starts on a Monday; until then it's the pre-season
    for slot in SAY_HOURS:
        if slot - 1 <= h < slot:  # an hour ahead: his line is asked of the PC
            ask(db, st, me, live(db, now, v), f"{day}:{slot}")
    hour = next((x for x in reversed(SAY_HOURS) if h >= x), None)
    if hour is not None and h < 23 and v.get("league_said") != [day, hour]:
        v["league_said"] = [day, hour]
        x = live(db, now, v)
        if any(f["anyone"] for f in x["facts"].values()):
            line, dig = ai_line(db, st, f"{day}:{hour}:{me}"), troll(me, x)
            out["feed"] += ["😏 " + line] if line else ([dig] if dig else []) + ["🧠 " + advice(me, x)[1]]
    if h >= RESULT_HOUR:
        _results(db, st, v, me, day, out)
    if repr(st) != before:
        _save(db, st)
    return out


def _results(db: Session, st: dict[str, Any], v: dict[str, Any], me: str, day: int, out: dict[str, list[str]]) -> None:
    last = st.get("last") or {}
    if last.get("day") != day - 1:
        f = facts(db, day - 1, v)
        if not all(x["samples"] for x in f.values()) or not any(x["anyone"] for x in f.values()):
            last = {"day": day - 1, "said": []}  # it wasn't running yesterday, or nobody played: no result to say
        else:
            s = score(f)
            a, b = s["gummy"]["total"], s["baked"]["total"]
            keep = {w: {k: y for k, y in z.items() if k != "eff"} for w, z in f.items()}
            _record(db, "day", day - 1, None if a == b else "gummy" if a > b else "baked", {"score": s, "facts": keep, "challenge": challenge(day - 1)["key"]})
            last = {"day": day - 1, "said": []}
        wk = week_of(day - 1)
        if week_of(day) != wk and wk >= st["first_week"]:
            days = [d for d in rows(db, "day") if week_of(d.ref) == wk]
            if days:
                n = wk - st["first_week"] + 1
                table = standings(days)
                _record(db, "season", wk, champion(table), {"n": n, "standings": table, "outfit": CHAMPION_OUTFITS[(n - 1) % len(CHAMPION_OUTFITS)]})
                last["season"] = wk
        st["last"] = last
    if me in last["said"]:
        return
    last["said"].append(me)
    g = v["game"]
    d = next((x for x in rows(db, "day") if x.ref == last["day"]), None)
    if d is not None:
        until = engine.DAY * (day + 1) + (RESULT_HOUR - engine.RULES["night"]["tz_offset_hours"]) * engine.HOUR  # until the next result
        g["league_crown"] = until if d.winner == me else 0
        out["big"].append(day_line(me, d))
    s = next((x for x in rows(db, "season") if x.ref == last["season"]), None) if last.get("season") is not None else None
    if s is not None:
        out["big"].append(season_line(me, s))
        if s.winner == me:
            _prize(db, g, s)


def _prize(db: Session, g: dict[str, Any], s: Any) -> None:
    """The champion's outfit (his for good) and the Passport trophy."""
    from app.gummy_game import pet, pet_words as W
    from app.members import badges, gummy_passport

    if pet.on(g) and s.data["outfit"] not in g["pet"]["wardrobe"]:
        g["pet"]["wardrobe"].append(s.data["outfit"])
        engine._say(g, f"🎉 {characters.current().name} won {W.OUTFITS[s.data['outfit']]['name']}. Only champions have it.")
    try:
        with db.begin_nested():
            a = gummy_passport.account(db)
            if a is not None:
                _badge(db)
                badges.give_badge(db, a, "league_champion", actor="system", reason=f"Season {s.data['n']}")
    except ValueError:  # his first title gave it; every title is listed on his profile
        pass
    except Exception as exc:  # noqa: BLE001 - the result stands whatever the Passport says
        log.warning("league trophy not given (%s)", type(exc).__name__)


def _badge(db: Session) -> None:
    from app.models.members import Badge

    if db.scalar(select(Badge.id).where(Badge.key == "league_champion")) is None:
        db.add(Badge(key="league_champion", name="League Champion", kind="manual", criteria={"league": "season"},
                     description="Won a season of the GUMMY VS BAKED Tamagotchi League. Only the two bears can."))
        db.flush()


def crowned(g: dict[str, Any], now: float) -> bool:
    return now < float(g.get("league_crown") or 0) and not g["dead"]


# --- what people see ------------------------------------------------------------------------------------------------------------------------------


def _left(now: float) -> str:
    m = max(0, math.ceil((engine.day_start(now) + engine.DAY - now) / 60))
    return f"{m // 60} h" if m >= 60 else f"{m} min"


def popup(db: Session, me: str, now: float) -> str:
    """The ⚔️ button in a group (Telegram shows 200 characters)."""
    x = live(db, now)
    s, n = x["score"], season_now(db, x["day"])
    return (f"⚔️ {n['name']}: days {n['wins']['gummy']}-{n['wins']['baked']}\nToday 🍬 {s['gummy']['total']:g} v {s['baked']['total']:g} 💚\n"
            f"{x['challenge']['emoji']} {x['challenge']['name']} {s['gummy']['challenge']:g} v {s['baked']['challenge']:g}\n🧠 {advice(me, x)[1]}")[:200]


def short(db: Session, now: float | None = None) -> str:
    """One line, for the choose-your-side screen."""
    x = live(db, now)
    n, s = season_now(db, x["day"]), x["score"]
    return f"⚔️ {n['name']}: 🍬 {n['wins']['gummy']} – {n['wins']['baked']} 💚 · today {s['gummy']['total']:g} v {s['baked']['total']:g}"


def lead(db: Session, now: float | None = None) -> str:
    """Today's score and who's ahead, in words."""
    x = live(db, now)
    a, b = x["score"]["gummy"]["total"], x["score"]["baked"]["total"]
    who = "level" if abs(a - b) < 0.05 else f"{'GUMMY' if a > b else 'BAKED'} leads by {abs(a - b):.1f}"
    return f"⚔️ Today: GUMMY {a:g}, BAKED {b:g} · {who}"


def board(db: Session, now: float | None = None) -> str:
    """The shared scoreboard (Telegram HTML), the same everywhere."""
    now = now or time.time()
    x = live(db, now)
    s, f, n, c = x["score"], x["facts"], season_now(db, x["day"]), x["challenge"]
    out = [f"⚔️ <b>GUMMY VS BAKED · {n['name']}</b>", f"Days won: 🍬 <b>{n['wins']['gummy']}</b> – <b>{n['wins']['baked']}</b> 💚",
           f"<b>Today: {s['gummy']['total']:g} v {s['baked']['total']:g}</b> of 100 · {_left(now)} left", ""]
    out += [f"{icon} {s['gummy'][k]:g} v {s['baked'][k]:g} <i>of {w}</i> · {c['name'] if k == 'challenge' else word}" for k, (w, icon, word) in ROUNDS.items()]
    from app.gummy_game import teams

    size = teams.sizes(db, now)
    out += ["", f"🚩 Teams this season: 🍬 {size['gummy']} – {size['baked']} 💚",
            f"{c['emoji']} <b>{c['name']}</b>: {c['rule']}",
            f"🤝 Team moments {min(f['gummy']['moments'], TEAM_FULL)} v {min(f['baked']['moments'], TEAM_FULL)} of {TEAM_FULL}"]
    return "\n".join(out)


def compact(db: Session, now: float | None = None) -> str:
    """The board under a picture (the ads onboarding)."""
    x = live(db, now)
    s, n = x["score"], season_now(db, x["day"])
    lines = [f"⚔️ <b>{n['name']}: 🍬 {n['wins']['gummy']} – {n['wins']['baked']} 💚 · today {s['gummy']['total']:g} v {s['baked']['total']:g}</b>"]
    lines += [" · ".join(f"{ROUNDS[k][1]} {s['gummy'][k]:g} v {s['baked'][k]:g}" for k in ks) for ks in (("health", "happy", "balance"), ("team", "people", "challenge"))]
    return "\n".join([*lines, f"{x['challenge']['emoji']} Today: {x['challenge']['name']}"])


def rules_text() -> str:
    return ("📜 <b>How the League is scored</b>\n\nA day is 100 points, counted 07:00 to midnight Dubai, while the bears are awake.\n"
            "❤️ 15 average health · 😊 15 average happiness\n⚖️ 20 balanced care: the 8 kinds, spread evenly\n"
            "🤝 20 teamwork: 3 people doing 3 different kinds within 20 minutes is a team moment. 8 are full marks, at most 3 per person.\n"
            "👥 10 people: caretakers who did 2 kinds, per 1,000 members, so a small group has the same chance\n🎯 20 the day's challenge\n\n"
            "<b>One team each.</b> Your first care picks your side, GUMMY or BAKED, until the season ends on Sunday. On Monday you may change sides before your first care.\n"
            "<b>No button spam.</b> Your 1st tap of a kind counts 1, the 2nd a half, the 3rd a quarter, then nothing. What it gives him shrinks too.\n"
            "<b>Every care costs.</b> Snacks make him dirty, workouts tire him, play and lessons wear him out, medicine and baths annoy him, cuddles take energy, "
            "bedtimes make him hungry.\n\n"
            "Most days won Monday to Sunday is champion (then points). The day's winner wears the crown. The champion gets an outfit and a Passport trophy. "
            "The bears keep everything between seasons.\nYour own daily goals and their fixed reward don't depend on who wins. Nothing can be bought, bet or traded for points.")


def schedule_text(day: int) -> str:
    names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    return "📅 <b>Challenges, the same every week</b>\n\n" + "\n".join(
        f"{'👉 ' if i == (day + 3) % 7 else ''}<b>{names[i]}</b> {c['emoji']} {c['name']}: {c['rule']}" for i, c in enumerate(CHALLENGES))


def history_text(db: Session) -> str:
    h = history(db)
    d = h["days"]
    if not d["played"]:
        return "🏛️ <b>Records</b>\n\nThe first day isn't finished yet. Results are kept for good."
    out = ["🏛️ <b>Records</b>", "", f"Titles: 🍬 {h['titles']['gummy']} – {h['titles']['baked']} 💚",
           f"Days: 🍬 {d['wins']['gummy']} – {d['wins']['baked']} 💚" + (f", {d['draws']} drawn" if d["draws"] else ""),
           f"Highest score: {h['best'][1].upper()} {h['best'][0]:g}"]
    if h["gap"]:
        out.append(f"Biggest win: {h['gap'][1].upper()} by {h['gap'][0]:g}")
    if h["streak"][0]:
        out.append(f"Longest run: {h['streak'][0].upper()}, {h['streak'][1]} day{'' if h['streak'][1] == 1 else 's'}")
    out += [""] + [f"Season {s['n']}: {('👑 ' + s['winner'].upper()) if s['winner'] else 'a draw'} (🍬 {s['wins']['gummy']}–{s['wins']['baked']} 💚)" for s in reversed(h["seasons"])]
    return "\n".join(out)


def advice_text(db: Session, now: float) -> str:
    x, st = live(db, now), _state(db)
    slot = next((h for h in reversed(SAY_HOURS) if engine.hour_of(now) >= h), None)
    out = ["🧠 <b>Next best move</b>"]
    for w in ("gummy", "baked"):
        k, t = advice(w, x)
        line = ai_line(db, st, f"{x['day']}:{slot}:{w}") if slot else None
        out += ["", f"<b>{NAMES[w]}</b> · most to win: {ROUNDS[k][1]} {x['challenge']['name'] if k == 'challenge' else ROUNDS[k][2]}", escape(t, quote=False)]
        said = line or (troll(w, x) or "").removeprefix("😏 ")
        if said:
            out.append(f"<i>“{escape(said, quote=False)}”</i>")
    return "\n".join(out)


TABS = {"board": "🔄 Score", "advice": "🧠 Advice", "rules": "📜 Rules", "plan": "📅 Challenges", "past": "🏛️ Records"}


def keyboard(db: Session) -> list[list[dict[str, str]]]:
    from app.models.exchange import ExSetting

    play = []
    for c in characters.ALL.values():
        row = db.get(ExSetting, c.state_key)
        link = ((row.value or {}).get("msg") or {}).get("link") if row is not None else None
        play.append({"text": f"{c.emoji} TEAM {c.name}", "url": link or c.links["telegram"], "style": "danger" if c.key == "gummy" else "success"})
    b = [{"text": t, "callback_data": PREFIX + k} for k, t in TABS.items()]
    return [b[:2], b[2:], play]


def page(db: Session, tab: str, now: float) -> str:
    if tab == "rules":
        return rules_text()
    if tab == "plan":
        return schedule_text(engine.day_key(now))
    if tab == "past":
        return history_text(db)
    return advice_text(db, now) if tab == "advice" else board(db, now)


GROUP_GAP, GROUP_LIFE = 300, 15  # /league in a group: at most every 5 minutes per group, and it deletes itself after 15


def is_ours(text: str) -> bool:
    return bool(text.strip()) and text.strip().split()[0].split("@")[0].lower() == "/league"


def bears_group(db: Session, chat_id: int) -> bool:
    from app.models.exchange import ExSetting

    for c in characters.ALL.values():
        row = db.get(ExSetting, c.state_key)
        if row is not None and ((row.value or {}).get("msg") or {}).get("chat") == chat_id:
            return True
    return False


async def command(db: Session, client: Any, settings: Any, chat_id: int, group: bool, reply_to: int | None = None, now: float | None = None) -> bool:
    """/league in either group or in the private bot (and t.me/<bot>?start=league)."""
    if mode(settings) != "live":
        return False
    now = now or time.time()
    if not group:
        from app.gummy_game import teams  # in a private chat the chat is the person

        mine, free = teams.team(db, chat_id), teams.can_choose(db, chat_id, now)
        text = board(db, now) + ("\n\n🚩 <b>Choose your team.</b> You can only play for one, until Sunday." if free else f"\n\n{teams.ICON[mine or 'gummy']} You're TEAM {(mine or '').upper()}.")
        pick = [[{"text": f"🚩 {c.emoji} I'm TEAM {c.name}", "callback_data": f"{PREFIX}join:{c.key}", "style": "danger" if c.key == "gummy" else "success"}
                 for c in characters.ALL.values()]] if free else []
        await client.send_message(chat_id, text, [*pick, *keyboard(db)], html=True)
        return True
    st = _state(db)
    if not bears_group(db, chat_id) or now - float((st.get("shown") or {}).get(str(chat_id)) or 0) < GROUP_GAP:
        return True
    st.setdefault("shown", {})[str(chat_id)] = now
    _save(db, st)
    db.commit()
    from app.models.tradingos import TsAutoDelete
    from app.tradingos import autodelete

    with autodelete.keep():  # our own clean-up time
        sent = await client.send_message(chat_id, board(db, now), keyboard(db), html=True, silent=True, reply_to=reply_to)
    if (sent or {}).get("message_id"):
        db.add(TsAutoDelete(chat_id=int(chat_id), message_id=int(sent["message_id"]), delete_at=utcnow() + timedelta(minutes=GROUP_LIFE)))
        db.commit()
    return True


async def handle_callback(db: Session, client: Any, settings: Any, cq: dict[str, Any]) -> None:
    tab, msg = str(cq.get("data") or "")[len(PREFIX):], cq.get("message") or {}
    if tab.startswith("join:"):
        from app.gummy_game import teams

        uid = int((cq.get("from") or {}).get("id") or 0)
        await client.answer_callback(cq.get("id"), teams.choose(db, settings, uid, tab[5:], time.time()) if uid else "", alert=True)
        if not uid or not msg:
            return
        tab = "board"
    else:
        await client.answer_callback(cq.get("id"), "")
    if mode(settings) != "live" or tab not in TABS or not msg:
        return
    try:
        await client.edit_message_text(msg["chat"]["id"], msg["message_id"], page(db, tab, time.time()), html=True, buttons=keyboard(db))
    except Exception:  # noqa: BLE001 - nothing new to show
        pass


def view(db: Session) -> dict[str, Any]:
    x = live(db)
    return {"challenge": x["challenge"], "score": x["score"], "season": season_now(db, x["day"]), "history": history(db)}
