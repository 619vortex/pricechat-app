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
Results are kept for good (table gg_league). The personal daily goals and their fixed 1 token have nothing to do with who wins.

LEAGUE_STRATEGY (off | preview | live, strategy.py) adds the strategic rules (owner, 2026-12-03): team-wide freshness, energy as the budget,
useful care, a daily plan voted by each team, a new 100 (wellbeing 30, balance 15, teamwork 25, taking part 10, challenge 20) and equal bears.
Off, everything here is as it was.

G2 (owner, 2026-12-05: "One simple daily care score. Weekly community competition with a visible trophy. Equal underlying rules for both
characters."), while SIMPLE is True: what players see is one care score per bear per day, 0 to 100, the same rules for both bears:
  care 60       his four needs (food, fun, clean, love), averaged minute by minute while he's awake
  together 40   different people who looked after him that day, against his own group's usual day (TOGETHER_SHARE of the median of the three
                days before, at least TOGETHER_MIN); one person counts once however often they tap, and every group is measured against itself
The higher score wins the day (equal whole numbers: a draw). Monday to Sunday, most days won holds the trophy for the next week (equal days:
more points; still equal: shared). The machinery (records, crown, champion outfit, Passport trophy) is the same; the six rounds and the
weekday challenges are kept in the code but no longer scored."""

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
from app.gummy_game import characters, duo, engine, strategy, versus

log = logging.getLogger(__name__)
KEY = "gg_league"
VOTES_KEY = "gg_league_votes"  # the daily plan votes (strategy), apart from KEY so the minute job never writes over a vote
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
SIMPLE = True  # G2: one care score a day (simple_facts, simple_score); False brings the six rounds back
SIMPLE_ROUNDS: dict[str, tuple[int, str, str]] = {"care": (60, "💗", "care"), "together": (40, "🤝", "together")}
NEEDS4 = ("food", "happy", "hygiene", "affection")
TOGETHER_SHARE, TOGETHER_MIN, TOGETHER_NEW = 0.8, 2, 3  # a full "together": 80% of a usual day, at least 2 people (3 before there's a usual day)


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


def sample(v: dict[str, Any], now: float, strat: bool = False) -> None:
    """Once a minute while he's awake: his needs (dead counts as nothing). strat: also the hourly wellbeing (strategy)."""
    if engine.is_night(now):
        return
    g, r = v["game"], _rec(v, engine.day_key(now))
    st = {k: (0.0 if g["dead"] else float(g["stats"].get(k, 0))) for k in STATS}
    r["n"] += 1
    for k in STATS:
        r["sum"][k] = round(r["sum"][k] + st[k], 1)
    r["weak"] = round(r["weak"] + min(st.values()), 1)
    r["steady"] += 1 if 50 <= st["food"] <= 90 else 0
    if strat:
        strategy.sample(r, g["stats"], g["dead"], now)


def done_today(v: dict[str, Any], uid: str, action: str, now: float) -> int:
    """How often this person did this kind of care today (before this tap)."""
    r = (v.get("league") or {}).get(str(engine.day_key(now))) or {}
    return int(((r.get("care") or {}).get(uid) or {}).get(action) or 0)


def soften(g: dict[str, Any], before: dict[str, float], times: int, action: str, extra: float = 1.0, strategic: bool = False) -> None:
    """After a tap the engine accepted: what it gave him shrinks with every repeat (diminishing returns), and it costs him something.
    extra: the strategic factor (team freshness, too tired, not sleepy), on top of the person's own repeats.
    strategic: the strategic League is live; its energy costs (strategy.ENERGY_COST) replace the energy trade-offs here (owner, 2026-12-03:
    "Cuddles should cost one energy in total")."""
    f = GAIN[min(times, len(GAIN) - 1)] * extra
    for k, was in before.items():
        d = g["stats"].get(k, 0) - was
        if d > 0 and f < 1:
            g["stats"][k] = engine.r2(was + d * f)
    for k, d in TRADEOFF.get(action, {}).items():
        if strategic and k == "energy":
            continue
        was = g["stats"][k]
        g["stats"][k] = engine.r2(max(min(was, engine.GENTLE_FLOOR), was + d))  # a cost never takes a need below the gentle floor


def on_care(v: dict[str, Any], uid: str, action: str, now: float, useful: bool | None = None, show: bool = False) -> list[str]:
    """A care tap that counted. Returns what to say (a team moment).
    useful: the strategic verdict (None while LEAGUE_STRATEGY is off); only useful taps make the strategic team moments.
    show: strategy is live, so its team moments are the ones announced."""
    if action not in CARE or engine.is_night(now):
        return []
    r = _rec(v, engine.day_key(now))
    mine = r["care"].setdefault(uid, {})
    mine[action] = mine.get(action, 0) + 1
    said: list[str] = []
    if useful is not None:
        strategy.record(r, uid, action, now, useful)
        if useful and mine[action] <= len(WEIGHT):
            n, people = _moment(r.setdefault("s", {"window": [], "moments": 0, "inm": {}}), uid, action, now)
            if n and n <= strategy.TEAM_FULL:
                said = [f"🤝 Team moment {n}/{strategy.TEAM_FULL}: {people} people, useful care, one bear."]
    if mine[action] > len(WEIGHT):
        return said if show else []
    n, people = _moment(r, uid, action, now)
    if show:
        return said
    if not n or n > TEAM_FULL:
        return []
    return [f"🤝 Team moment {n}/{TEAM_FULL}: {people} people, different care, one bear."]


def _moment(box: dict[str, Any], uid: str, action: str, now: float) -> tuple[int, int]:
    """(the team moment this tap completed, 0 if none; how many people were in it). box: window, moments, inm."""
    if box["inm"].get(uid, 0) >= TEAM_MAX_EACH:
        return 0, 0
    box["window"] = [x for x in box["window"] if now - x[0] <= TEAM_SECONDS] + [[now, uid, action]]
    if not _matched(box["window"]):
        return 0, 0
    people = {x[1] for x in box["window"]}
    for u in people:
        box["inm"][u] = box["inm"].get(u, 0) + 1
    box["window"] = []
    box["moments"] += 1
    return box["moments"], len(people)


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


def day_facts_s(v: dict[str, Any], members: int, day: int, plan: str | None, voters: set[str] | list[str]) -> dict[str, Any]:
    """The strategic day (strategy.py): wellbeing, balance, useful-only team moments, taking part (care or a vote), challenge with the plan bonus."""
    r = (v.get("league") or {}).get(str(day)) or _empty()
    eff = effective(r["care"])
    s = r.get("s") or {"moments": 0}
    people = len(set(r["care"]) | {str(u) for u in voters})
    return {"wellbeing": strategy.wellbeing(r), "balance": balance(eff), "moments": s["moments"], "team_full": strategy.TEAM_FULL,
            "team": round(100 * min(s["moments"], strategy.TEAM_FULL) / strategy.TEAM_FULL, 1),
            "people": round(1000 * people / members, 4) if members else 0.0, "caretakers": people, "anyone": len(r["care"]), "voters": len(voters),
            "members": members, "challenge": strategy.with_bonus(challenge_value(challenge(day)["key"], r, eff), r, plan), "plan": plan,
            "useful": sum((r.get("useful") or {}).values()), "helpers": len(r.get("useful_by") or {}), "taps": int(r.get("taps") or 0),
            "eff": {a: round(x, 2) for a, x in eff.items()}, "samples": r["n"]}


def rounds_of(x: dict[str, Any]) -> dict[str, tuple[int, str, str]]:
    """The rounds a score (or a day's facts) is made of: the strategic ones carry wellbeing, G2's simple one "together"."""
    if "together" in x:
        return SIMPLE_ROUNDS
    return strategy.ROUNDS if "wellbeing" in x else ROUNDS


# --- G2: one simple daily care score ------------------------------------------------------------------------------------------------------------


def typical(v: dict[str, Any], day: int) -> float | None:
    """People who looked after him on a usual day before this one: the middle of the three days before (a day nobody came counts 0; days
    before the game's records began don't count). None while there are no records yet."""
    from statistics import median

    daily = v.get("daily") or {}
    first = min((int(k) for k in daily), default=day)
    seen = [len((daily.get(str(d)) or {}).get("players") or []) for d in range(max(first, day - 3), day)]
    return float(median(seen)) if seen else None


def target(usual: float | None) -> int:
    """Different people for a full "together" on a day: 80% of his group's usual day, at least 2 (3 before there's a usual day)."""
    return TOGETHER_NEW if usual is None else max(TOGETHER_MIN, math.ceil(TOGETHER_SHARE * usual - 1e-9))


def simple_facts(v: dict[str, Any], day: int) -> dict[str, Any]:
    """One bear's day: his four needs averaged over the awake minutes the job read (league.sample), and the different people who looked after
    him (each counts once), against his group's own usual day."""
    r = (v.get("league") or {}).get(str(day)) or _empty()
    n = r["n"]
    care = round(sum(r["sum"].get(k, 0.0) for k in NEEDS4) / (len(NEEDS4) * n), 1) if n else 0.0
    carers = len(((v.get("daily") or {}).get(str(day)) or {}).get("players") or [])
    usual = typical(v, day)
    need = target(usual)
    return {"care": care, "carers": carers, "usual": usual, "target": need, "together": round(100 * min(1.0, carers / need), 1),
            "samples": n, "anyone": carers}


def simple_score(facts_: dict[str, dict[str, Any]]) -> dict[str, dict[str, float]]:
    """{bear: {care, together (their points), total (a whole number, 0 to 100)}}: the same sum for both bears."""
    out = {}
    for who, f in facts_.items():
        pts = {k: round(w * f[k] / 100, 1) for k, (w, _, _) in SIMPLE_ROUNDS.items()}
        out[who] = {**pts, "total": engine.r0(sum(w * f[k] / 100 for k, (w, _, _) in SIMPLE_ROUNDS.items()))}
    return out


def score(facts_: dict[str, dict[str, Any]]) -> dict[str, dict[str, float]]:
    if all("together" in f for f in facts_.values()):
        return simple_score(facts_)
    best = max(f["people"] for f in facts_.values()) or 1.0
    out = {}
    for who, f in facts_.items():
        pts = {k: round(w * (f["people"] / best if k == "people" else f[k] / 100), 1) for k, (w, _, _) in rounds_of(f).items()}
        out[who] = {**pts, "total": round(sum(pts.values()), 1)}
    return out


# --- the daily plan (strategy) ------------------------------------------------------------------------------------------------------------------


def votes(db: Session) -> dict[str, Any]:
    """{plan day: {team: {Telegram id: plan}}}: the votes cast the day before it."""
    return _state(db, VOTES_KEY)


def plan_of(vs: dict[str, Any], who: str, day: int) -> str:
    return strategy.winner((vs.get(str(day)) or {}).get(who), day, challenge(day)["key"])


def voters_of(vs: dict[str, Any], who: str, day: int) -> set[str]:
    """Who voted on this day (for tomorrow's plan)."""
    return set(((vs.get(str(day + 1)) or {}).get(who) or {}).keys())


def vote(db: Session, settings: Any, uid: int, plan: str, now: float) -> str:
    """🗳️ a vote for tomorrow's plan, for the voter's own team: one per Telegram account, changeable until midnight Dubai."""
    from app.gummy_game import teams

    sm = strategy.mode(settings)
    if sm == "off" or (sm == "preview" and not _owner(db, uid)):
        return "Not yet."
    if not strategy.vote_open(now):
        return "🗳️ Voting for tomorrow's plan opens at 09:00 Dubai, after the results."
    side = teams.team(db, uid)
    if side not in characters.ALL:
        return "🗳️ Look after your bear once to join a team, then vote for its plan."
    day = engine.day_key(now) + 1
    offer = strategy.offered(day, challenge(day)["key"])
    if plan not in offer:
        return "That plan isn't on offer tomorrow."
    vs = votes(db)
    box = vs.setdefault(str(day), {}).setdefault(side, {})
    was = box.get(str(uid))
    box[str(uid)] = plan
    for k in [k for k in vs if int(k) < day - 3]:
        vs.pop(k)
    _save(db, vs, VOTES_KEY)
    db.commit()
    p, t = strategy.PLANS[plan], strategy.tally(box, offer)
    so_far = ", ".join(f"{strategy.PLANS[x]['name']} {n}" for x, n in t.items())
    verb = "You changed your vote to" if was and was != plan else "You voted"
    return f"🗳️ TEAM {side.upper()}: {verb} {p['emoji']} {p['name']} for tomorrow ({so_far}). You can change it until midnight."[:200]


def _owner(db: Session, tg_id: Any) -> bool:
    from app.members.gummy_welcome import is_owner_tg

    try:
        return int(tg_id or 0) > 0 and is_owner_tg(db, int(tg_id))
    except Exception:  # noqa: BLE001 - no owner chat linked: nobody sees the preview
        return False


def look(db: Session, v: dict[str, Any], stats: dict[str, float], action: str, now: float) -> dict[str, Any]:
    """Before a care tap (strategy preview or live): its worth and whether it's useful, with today's plan for this bear."""
    day = engine.day_key(now)
    return strategy.look(_rec(v, day), stats, action, now, plan_of(votes(db), characters.current().key, day))


def facts(db: Session, day: int, mine: dict[str, Any] | None = None, vs: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """vs (the plan votes): the strategic day; None: the day as it was."""
    from app.models.exchange import ExSetting

    members = duo.state(db).get("members") or {}
    out = {}
    for c in characters.ALL.values():
        if mine is not None and c.key == characters.current().key:
            v = mine
        else:
            row = db.get(ExSetting, c.state_key)
            v = dict(row.value or {}) if row is not None else {}
        if SIMPLE and vs is None:
            out[c.key] = simple_facts(v, day)
        elif vs is None:
            out[c.key] = day_facts(v, int(members.get(c.key) or 0), day)
        else:
            out[c.key] = day_facts_s(v, int(members.get(c.key) or 0), day, plan_of(vs, c.key, day), voters_of(vs, c.key, day))
    return out


def live(db: Session, now: float | None = None, mine: dict[str, Any] | None = None, settings: Any = None) -> dict[str, Any]:
    """Today's score. While strategy is live it is the strategic one; in preview the strategic one is beside it, under "preview"."""
    day = engine.day_key(now or time.time())
    sm = strategy.mode(settings)
    vs = votes(db) if sm != "off" else None
    f = facts(db, day, mine, vs if sm == "live" else None)
    x: dict[str, Any] = {"day": day, "challenge": challenge(day), "facts": f, "score": score(f), "strategy": sm}
    if vs is not None:
        x["plans"] = {w: plan_of(vs, w, day) for w in NAMES}
        x["tomorrow"] = {w: strategy.tally(((vs.get(str(day + 1)) or {}).get(w)) or {}, strategy.offered(day + 1, challenge(day + 1)["key"])) for w in NAMES}
    if sm == "preview":
        pf = facts(db, day, mine, vs)
        x["preview"] = {"facts": pf, "score": score(pf)}
    return x


# --- the records -------------------------------------------------------------------------------------------------------------------------------


def _state(db: Session, key: str = KEY) -> dict[str, Any]:
    import copy

    from app.models.exchange import ExSetting

    row = db.get(ExSetting, key, populate_existing=True)
    return copy.deepcopy(dict(row.value or {})) if row is not None else {}


def _save(db: Session, st: dict[str, Any], key: str = KEY) -> None:
    from app.models.exchange import ExSetting

    db.merge(ExSetting(key=key, value=st, updated_at=utcnow()))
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
    R, strat = rounds_of(s), "wellbeing" in s
    if "together" in s:  # G2: the part with the most points left
        from app.gummy_game import g2_words as G

        if f["anyone"] == 0:
            return "together", G.ADVICE["nobody"]
        k = max(R, key=lambda r: (R[r][0] - s[r], r == "together"))
        return k, G.ADVICE[k].format(n=f["carers"], t=f["target"])
    if f["anyone"] == 0:
        return "people", ("Nobody has looked after him yet today. Any care, or a vote for tomorrow's plan, counts you in." if strat else
                          "Nobody has looked after him yet today. Two different kinds of care count you in.")
    room = {k: R[k][0] - s[k] for k in R}
    k = max(room, key=lambda r: room[r])
    if k == "challenge":
        plan = f.get("plan")
        return k, x["challenge"]["plan"] + (f" Today's plan is {strategy.PLANS[plan]['name']}: {strategy.PLANS[plan]['words']} work fully four times an hour."
                                             if strat and plan in strategy.PLANS else "")
    if k == "balance":
        low = min(CARE, key=lambda a: (f["eff"][a], CARE.index(a)))
        with characters.use(who):
            return k, f"{engine.RULES['actions'][low]['label']} is the care he's had least of today. Do that one."
    if k == "team":
        left = max(0, f.get("team_full", TEAM_FULL) - f["moments"])
        kinds = "different useful kinds of care" if strat else "different kinds of care"
        return k, f"Three people, three {kinds}, within twenty minutes. Agree who does what: {left} team moments left to win."
    if k == "people":
        return k, ("Bring one more caretaker. Any care, or a vote for tomorrow's plan, counts them in." if strat else
                   "Bring one more caretaker. Two different kinds of care count them in.")
    if k == "wellbeing":
        return k, "Keep every bar up, hour after hour: his best ten hours count. Fix the lowest one first."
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
    gap = {k: x["score"][me][k] - x["score"][_other(me)][k] for k in rounds_of(x["score"][me])}
    k = max(gap, key=lambda r: abs(gap[r]))
    return k, gap[k]


def troll(me: str, x: dict[str, Any]) -> str | None:
    k, gap = gap_round(me, x)
    if abs(gap) < 1:
        return None
    from app.gummy_game import g2_words as G

    words = {**(versus.LEAD if gap > 0 else versus.TRAIL)[me], **(LEAD if gap > 0 else TRAIL)[me],
             **(strategy.LEAD if gap > 0 else strategy.TRAIL)[me], **(G.LEAD if gap > 0 else G.TRAIL)[me]}[k]
    return "😏 " + words.format(me=f"{round(x['facts'][me][k], 1):g}", them=f"{round(x['facts'][_other(me)][k], 1):g}")


SEASON_WIN = {"gummy": "I'd like to thank my drip.", "baked": "I won in my sleep. Literally."}
SEASON_LOSE = {"gummy": "I demand a recount and a blanket.", "baked": "Congratulations. I'm still on the couch, so who really won."}


def day_line(me: str, d: Any, plan: str | None = None) -> str:
    """plan: today's plan for this bear (strategy live): said in the same line, with yesterday's useful care (never raw taps)."""
    s = d.data["score"]
    head = f"{NAMES['gummy']} {s['gummy']['total']:g} v {s['baked']['total']:g} {NAMES['baked']}"
    if d.winner is None:
        line = f"🏆 League: yesterday was a draw. {head}. Nobody wears the crown, and they're both looking at it."
    else:
        line = f"🏆 League: {d.winner.upper()} won the day and wears the crown! {head}. “{(versus.WIN if d.winner == me else versus.LOSE)[me]}”"
    f = d.data.get("facts") or {}
    if all("useful" in (f.get(w) or {}) for w in NAMES):
        line += " ✅ Useful care: " + " v ".join(f"{NAMES[w]} {f[w]['useful']} from {f[w]['helpers']} {'person' if f[w]['helpers'] == 1 else 'people'}" for w in NAMES) + "."
    if plan in strategy.PLANS:
        line += f" 🗳️ Today's plan for {me.upper()}: {strategy.plan_line(plan)}. Vote for tomorrow's in /league until midnight."
    return line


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
        f"{{v1}} = {me.upper()}'s score, {{v2}} = {them.upper()}'s score, {{v3}} = {me.upper()}'s {rounds_of(x['score'][me])[k][2]}, "
        f"{{v4}} = {them.upper()}'s {rounds_of(x['score'][me])[k][2]}.",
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
    sm = strategy.mode(settings)
    sample(v, now, sm != "off")
    if not duo.active(db, settings):
        return out
    me, day, h = characters.current().key, engine.day_key(now), engine.hour_of(now)
    try:  # today's care score of both bears, for the game message's third line (pet.score_line)
        x = live(db, now, v, settings)
        v["game"]["league_today"] = {"day": day, **{w: round(x["score"][w]["total"]) for w in NAMES}, "week": week_so_far(db, day)}
    except Exception as exc:  # noqa: BLE001 - the message just shows no score line
        log.info("league score for the caption skipped (%s)", type(exc).__name__)
    st = _state(db)
    before = repr(st)
    if st.get("first_week") is None:
        st["first_week"] = week_of(day) + (0 if (day + 3) % 7 == 0 else 1)  # season 1 starts on a Monday; until then it's the pre-season
    from app.gummy_game import simple

    if simple.mode(settings) == "live":  # simple mode: no daily lines or result post; the week ends the night Sunday does (simple.py)
        _results(db, st, v, me, day, out, sm, now, simple=True)
        if repr(st) != before:
            _save(db, st)
        return out
    for slot in SAY_HOURS:
        if slot - 1 <= h < slot:  # an hour ahead: his line is asked of the PC
            ask(db, st, me, live(db, now, v, settings), f"{day}:{slot}")
    hour = next((x for x in reversed(SAY_HOURS) if h >= x), None)
    if hour is not None and h < 23 and v.get("league_said") != [day, hour]:
        v["league_said"] = [day, hour]
        x = live(db, now, v, settings)
        if any(f["anyone"] for f in x["facts"].values()):
            line, dig = ai_line(db, st, f"{day}:{hour}:{me}"), troll(me, x)
            out["feed"] += ["😏 " + line] if line else ([dig] if dig else []) + ["🧠 " + advice(me, x)[1]]
    if h >= RESULT_HOUR:
        _results(db, st, v, me, day, out, sm, now)
    if repr(st) != before:
        _save(db, st)
    return out


def _results(db: Session, st: dict[str, Any], v: dict[str, Any], me: str, day: int, out: dict[str, list[str]], sm: str = "off",
             now: float | None = None, simple: bool = False) -> None:
    """sm: LEAGUE_STRATEGY; live: yesterday is scored by the strategic rules, and today's plan is said with the result.
    simple (GAME_SIMPLE): scored the same, as soon as the day is over (midnight Dubai); no day result is said, and the week's result is
    one picture post of the winner with his words (simple_trophy)."""
    last = st.get("last") or {}
    vs = votes(db) if sm == "live" else None
    if last.get("day") != day - 1:
        f = facts(db, day - 1, v, vs)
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
        if simple:
            pass  # simple mode: no daily result post (the crown is still on his picture)
        elif SIMPLE and vs is None:
            wk = week_of(d.ref)
            so_far = season_now(db, d.ref) if st.get("first_week") is not None and wk >= st["first_week"] else None
            out["big"].append(simple_day_line(me, d, so_far["wins"] if so_far and so_far["n"] else None))
        else:
            out["big"].append(day_line(me, d, plan_of(vs, me, day) if vs is not None else None))
    s = next((x for x in rows(db, "season") if x.ref == last["season"]), None) if last.get("season") is not None else None
    if s is not None:
        if simple:
            if s.winner in (me, None):
                trophy(g, s.ref, engine.DAY * (day + 7) + (RESULT_HOUR - engine.RULES["night"]["tz_offset_hours"]) * engine.HOUR, now)
            out["big"].append(simple_trophy(db, v, me, s, now))
        elif SIMPLE:
            out["big"].append(week_line(me, s))
            if s.winner in (me, None):  # the trophy, his until the next week's result (a perfect tie: both hold it)
                trophy(g, s.ref, engine.DAY * (day + 7) + (RESULT_HOUR - engine.RULES["night"]["tz_offset_hours"]) * engine.HOUR, now)
        else:
            out["big"].append(season_line(me, s))
        if s.winner == me:
            _prize(db, g, s)


def simple_trophy(db: Session, v: dict[str, Any], me: str, s: Any, now: float | None = None) -> str:
    """Simple mode's weekly result: the winner's words (g2_words.WEEK_QUOTE), no numbers, and his picture for the post (v["trophy_pic"],
    read by chat.simple_announce)."""
    from app.gummy_game import g2_words as G
    from app.gummy_game import simple

    if s.winner is None:
        return simple.TROPHY_SHARED
    try:
        from app.gummy_game import service

        if s.winner == me:
            v["trophy_pic"] = {"who": me, "look": service.look(v["game"], now or time.time())}
        else:
            with characters.use(s.winner):
                _, wv, _ = service.load(db)
                v["trophy_pic"] = {"who": s.winner, "look": service.look(wv["game"], now or time.time())}
    except Exception as exc:  # noqa: BLE001 - the post then shows his own picture
        log.info("trophy picture skipped (%s)", type(exc).__name__)
    if s.winner == me:
        return simple.TROPHY_WIN[me].format(quote=G.WEEK_QUOTE[me]["win"])
    return simple.TROPHY_LOSE[me].format(quote=G.WEEK_QUOTE[me]["lose"])


def trophy(g: dict[str, Any], week: int, until: float, now: float | None = None) -> None:
    """He holds the week's trophy: the "T" on his picture until `until`, and the trophy moment on it now."""
    from app.gummy_game import pet

    now = now or time.time()
    g["trophy"] = {"week": week, "until": until}
    if pet.on(g):
        g["pet"]["react"] = {"k": "trophy", "until": now + pet.MOMENT_SECONDS}


def simple_day_line(me: str, d: Any, week: dict[str, int] | None) -> str:
    """The 09:00 result (G2): yesterday's two care scores, who won the day, and the week so far."""
    from app.gummy_game import g2_words as G

    s = d.data["score"]
    nums = {w: f"{s[w]['total']:g}" for w in NAMES}
    if d.winner is None:
        line = G.DAY_DRAW.format(**nums)
    else:
        line = G.DAY_WIN.format(winner=d.winner.upper(), quote=(versus.WIN if d.winner == me else versus.LOSE)[me], **nums)
    if week:
        line += G.WEEK_SO_FAR.format(**week)
    return line


def week_line(me: str, s: Any) -> str:
    """The week's result (G2), said in both groups the Monday after."""
    from app.gummy_game import g2_words as G

    w, pts = s.data["standings"]["wins"], s.data["standings"]["points"]
    days = lambda n: f"{n} day" if n == 1 else f"{n} days"  # noqa: E731
    if s.winner is None:
        return G.WEEK_SHARED.format(a=days(w["gummy"]), pa=f"{pts['gummy']:g}")
    other = _other(s.winner)
    quote = G.WEEK_QUOTE[me]["win" if s.winner == me else "lose"]
    if w[s.winner] == w[other]:
        return G.WEEK_WIN_POINTS.format(a=days(w["gummy"]), winner=s.winner.upper(), pa=f"{pts[s.winner]:g}", pb=f"{pts[other]:g}", quote=quote)
    return G.WEEK_WIN.format(winner=s.winner.upper(), a=w[s.winner], b=w[other], quote=quote)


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


def week_so_far(db: Session, day: int) -> dict[str, int] | None:
    """Days won this season week so far ({gummy, baked}), once at least one day of a season has been decided; None before."""
    n = season_now(db, day)
    if not n["n"] or not n["played"]:
        return None
    return dict(n["wins"])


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
    if "together" in s["gummy"]:
        return (f"⚔️ {n['name']}: days won 🍬 {n['wins']['gummy']}-{n['wins']['baked']} 💚\nToday 🍬 {s['gummy']['total']:g} v {s['baked']['total']:g} 💚 "
                f"(care score, 0-100)\n🧠 {advice(me, x)[1]}")[:200]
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


def _rows(s: dict[str, Any], c: dict[str, str]) -> list[str]:
    return [f"{icon} {s['gummy'][k]:g} v {s['baked'][k]:g} <i>of {w}</i> · {c['name'] if k == 'challenge' else word}" for k, (w, icon, word) in rounds_of(s["gummy"]).items()]


def _plans_lines(x: dict[str, Any], now: float) -> list[str]:
    """Today's plan for each team and, from the results to midnight, the votes for tomorrow's (strategy)."""
    out = ["🗳️ Today's plan: " + " · ".join(f"{NAMES[w]} {strategy.PLANS[x['plans'][w]]['emoji']} {strategy.PLANS[x['plans'][w]]['name']}" for w in NAMES)]
    if strategy.vote_open(now):
        out.append("Tomorrow's plan, votes so far: " + " | ".join(
            f"{NAMES[w]} " + ", ".join(f"{strategy.PLANS[p]['name']} {n}" for p, n in x["tomorrow"][w].items()) for w in NAMES))
    return out


def board(db: Session, now: float | None = None, settings: Any = None, owner: bool = False) -> str:
    """The shared scoreboard (Telegram HTML), the same everywhere. owner: the owner's private view, with the strategy preview."""
    now = now or time.time()
    x = live(db, now, settings=settings)
    s, f, n, c = x["score"], x["facts"], season_now(db, x["day"]), x["challenge"]
    out = [f"⚔️ <b>GUMMY VS BAKED · {n['name']}</b>", f"Days won: 🍬 <b>{n['wins']['gummy']}</b> – <b>{n['wins']['baked']}</b> 💚",
           f"<b>Today: {s['gummy']['total']:g} v {s['baked']['total']:g}</b> of 100 · {_left(now)} left", ""]
    if "together" in s["gummy"]:  # G2: one care score each, the same rules for both
        from app.gummy_game import teams

        size = teams.sizes(db, now)
        out[1] = f"🏆 Days won this week: 🍬 <b>{n['wins']['gummy']}</b> – <b>{n['wins']['baked']}</b> 💚"
        out += [f"💗 Care: {f['gummy']['care']:g} v {f['baked']['care']:g} <i>(his four needs, averaged while awake)</i>",
                f"🤝 Together: {f['gummy']['carers']} of {f['gummy']['target']} v {f['baked']['carers']} of {f['baked']['target']} people "
                f"<i>(against each group's usual day)</i>", "", f"🚩 Teams this season: 🍬 {size['gummy']} – {size['baked']} 💚"]
        if x["strategy"] == "preview" and owner:
            out += ["", *preview_lines(x, now)]
        return "\n".join(out)
    out += _rows(s, c)
    from app.gummy_game import teams

    size = teams.sizes(db, now)
    full = f["gummy"].get("team_full", TEAM_FULL)
    out += ["", f"🚩 Teams this season: 🍬 {size['gummy']} – {size['baked']} 💚",
            f"{c['emoji']} <b>{c['name']}</b>: {c['rule']}",
            f"🤝 Team moments {min(f['gummy']['moments'], full)} v {min(f['baked']['moments'], full)} of {full}"]
    if x["strategy"] == "live":
        out += [*_plans_lines(x, now), "✅ Useful care today: " + " v ".join(f"{NAMES[w]} {f[w]['useful']}" for w in NAMES)]
    elif x["strategy"] == "preview" and owner:
        out += ["", *preview_lines(x, now)]
    return "\n".join(out)


def preview_lines(x: dict[str, Any], now: float) -> list[str]:
    """What the owner alone sees while LEAGUE_STRATEGY is preview: today under the strategic rules, counted beside the real game."""
    p, pf, c = x["preview"]["score"], x["preview"]["facts"], x["challenge"]
    return ["🧪 <b>Strategy preview</b> (only you see this; the game and the groups are unchanged)",
            f"<b>New score: {p['gummy']['total']:g} v {p['baked']['total']:g}</b> of 100", *_rows(p, c),
            f"🤝 Useful team moments {min(pf['gummy']['moments'], strategy.TEAM_FULL)} v {min(pf['baked']['moments'], strategy.TEAM_FULL)} of {strategy.TEAM_FULL}",
            "✅ Useful care: " + " v ".join(f"{NAMES[w]} {pf[w]['useful']} of {pf[w]['taps']} taps" for w in NAMES),
            "👥 Taking part: " + " v ".join(f"{NAMES[w]} {pf[w]['caretakers']} ({pf[w]['voters']} voted)" for w in NAMES),
            *_plans_lines(x, now)]


def compact(db: Session, now: float | None = None) -> str:
    """The board under a picture (the ads onboarding)."""
    x = live(db, now)
    s, n = x["score"], season_now(db, x["day"])
    R = rounds_of(s["gummy"])
    if R is SIMPLE_ROUNDS:
        f = x["facts"]
        return "\n".join([f"⚔️ <b>{n['name']}: 🍬 {n['wins']['gummy']} – {n['wins']['baked']} 💚 · today {s['gummy']['total']:g} v {s['baked']['total']:g}</b>",
                          f"💗 care {f['gummy']['care']:g} v {f['baked']['care']:g} · 🤝 people {f['gummy']['carers']} v {f['baked']['carers']}"])
    lines = [f"⚔️ <b>{n['name']}: 🍬 {n['wins']['gummy']} – {n['wins']['baked']} 💚 · today {s['gummy']['total']:g} v {s['baked']['total']:g}</b>"]
    groups = (("wellbeing", "balance", "team"), ("people", "challenge")) if R is strategy.ROUNDS else (("health", "happy", "balance"), ("team", "people", "challenge"))
    lines += [" · ".join(f"{R[k][1]} {s['gummy'][k]:g} v {s['baked'][k]:g}" for k in ks) for ks in groups]
    return "\n".join([*lines, f"{x['challenge']['emoji']} Today: {x['challenge']['name']}"])


SEASON_RULES = ("<b>One team each.</b> Tap Join to pick your side, GUMMY or BAKED: you play for that team until the season ends on Sunday. On Monday you are asked again, so you can stay or change sides.\n")
END_RULES = ("Most days won Monday to Sunday is champion (then points). The day's winner wears the crown. The champion gets an outfit and a Passport trophy. "
             "The bears keep everything between seasons.\nYour own daily goals and their fixed reward don't depend on who wins. Nothing can be bought, bet or traded for points.")


def rules_text(strategic: bool | None = None) -> str:
    """strategic: the rules while LEAGUE_STRATEGY is live (None: read the setting)."""
    if strategic is None:
        strategic = strategy.mode() == "live"
    if SIMPLE and not strategic:
        from app.gummy_game import g2_words as G

        return (G.RULES.format(care=SIMPLE_ROUNDS["care"][0], together=SIMPLE_ROUNDS["together"][0], nurses="two or three") + SEASON_RULES + "\n"
                + G.END)
    if strategic:
        return strategy_rules() + "\n\n" + SEASON_RULES + "\n" + END_RULES
    return ("📜 <b>How the League is scored</b>\n\nA day is 100 points, counted 07:00 to midnight Dubai, while the bears are awake.\n"
            "❤️ 15 average health · 😊 15 average happiness\n⚖️ 20 balanced care: the 8 kinds, spread evenly\n"
            "🤝 20 teamwork: 3 people doing 3 different kinds within 20 minutes is a team moment. 8 are full marks, at most 3 per person.\n"
            "👥 10 people: caretakers who did 2 kinds, per 1,000 members, so a small group has the same chance\n🎯 20 the day's challenge\n\n"
            + SEASON_RULES +
            "<b>No button spam.</b> Your 1st tap of a kind counts 1, the 2nd a half, the 3rd a quarter, then nothing. What it gives him shrinks too.\n"
            "<b>Every care costs.</b> Snacks make him dirty, workouts tire him, play and lessons wear him out, medicine and baths annoy him, cuddles take energy, "
            "bedtimes make him hungry.\n\n" + END_RULES)


def strategy_rules() -> str:
    """The strategic rules in plain words (strategy.py)."""
    plans = ", ".join(f"{p['emoji']} {p['name']} ({p['words']})" for p in strategy.PLANS.values())
    return ("📜 <b>How the League is scored</b>\n\nA day is 100 points, counted 07:00 to midnight Dubai, while the bears are awake.\n"
            "💖 30 wellbeing: his health, happiness and lowest need, hour by hour. His best 10 hours count.\n"
            "⚖️ 15 balanced care: the 8 kinds, spread evenly\n"
            "🤝 25 teamwork: 3 people doing 3 different useful kinds within 20 minutes. 4 are full marks, at most 3 per person.\n"
            "👥 10 taking part: everyone who gave care or voted, per 1,000 members\n🎯 20 the day's challenge\n\n"
            "<b>Fresh care works best.</b> Each kind works fully 3 times an hour for the whole team, then 60%, 35%, 20%, 10%. "
            "Your own repeats shrink too.\n"
            "<b>Energy is the budget.</b> Snacks, medicine and cuddles cost energy. Under 25 energy he's too tired: care gives half until "
            "somebody tucks him in. A tuck-in when he isn't sleepy (above 70) does little.\n"
            "<b>Useful care counts.</b> A tap that does nothing (stale, too tired, full, not sleepy) isn't punished, but it isn't useful. "
            "Your private reply says which, and what to do instead.\n"
            f"<b>Pick tomorrow's plan.</b> After the 09:00 results, vote until midnight: {plans}. One vote each, change it any time. "
            "Most votes wins; a tie goes to the plan that suits the challenge. The plan's two kinds work fully 4 times an hour, and the challenge "
            "counts 10% more if a third of the useful care was in them.\n"
            "<b>Equal bears.</b> Both get hungry, bored, dirty and tired at the same speed.\n"
            "<b>Every care costs.</b> Snacks make him dirty, workouts tire him, play and lessons wear him out, medicine and baths annoy him, bedtimes make him hungry.")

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


def advice_text(db: Session, now: float, settings: Any = None) -> str:
    x, st = live(db, now, settings=settings), _state(db)
    slot = next((h for h in reversed(SAY_HOURS) if engine.hour_of(now) >= h), None)
    out = ["🧠 <b>Next best move</b>"]
    for w in ("gummy", "baked"):
        k, t = advice(w, x)
        R = rounds_of(x["score"][w])
        line = ai_line(db, st, f"{x['day']}:{slot}:{w}") if slot else None
        out += ["", f"<b>{NAMES[w]}</b> · most to win: {R[k][1]} {x['challenge']['name'] if k == 'challenge' else R[k][2]}", escape(t, quote=False)]
        said = line or (troll(w, x) or "").removeprefix("😏 ")
        if said:
            out.append(f"<i>“{escape(said, quote=False)}”</i>")
    return "\n".join(out)


TABS = {"board": "🔄 Score", "advice": "🧠 Advice", "rules": "📜 Rules", "plan": "📅 Challenges", "past": "🏛️ Records"}


def tabs() -> dict[str, str]:
    """The tabs under the scoreboard: no weekday challenges while the score is G2's simple one."""
    return {k: t for k, t in TABS.items() if not (SIMPLE and k == "plan")}


def keyboard(db: Session, vote_day: int | None = None) -> list[list[dict[str, str]]]:
    """vote_day: the day the plan vote is for (strategy): a row of its three plans first."""
    from app.models.exchange import ExSetting

    play = []
    for c in characters.ALL.values():
        row = db.get(ExSetting, c.state_key)
        link = ((row.value or {}).get("msg") or {}).get("link") if row is not None else None
        play.append({"text": f"{c.emoji} TEAM {c.name}", "url": link or c.links["telegram"], "style": "danger" if c.key == "gummy" else "success"})
    b = [{"text": t, "callback_data": PREFIX + k} for k, t in tabs().items()]
    vote_row = [[{"text": f"🗳️ {strategy.PLANS[p]['emoji']} {strategy.PLANS[p]['name']}", "callback_data": f"{PREFIX}vote:{p}"}
                 for p in strategy.offered(vote_day, challenge(vote_day)["key"])]] if vote_day is not None else []
    return [*vote_row, b[:2], b[2:], play]


def _vote_day(db: Session, settings: Any, chat_id: Any, now: float) -> int | None:
    """Tomorrow, when this chat gets the plan vote buttons: everywhere while strategy is live, the owner's private chat in preview."""
    sm = strategy.mode(settings)
    if not strategy.vote_open(now) or sm == "off" or (sm == "preview" and not _owner(db, chat_id)):
        return None
    return engine.day_key(now) + 1


def page(db: Session, tab: str, now: float, settings: Any = None, owner: bool = False) -> str:
    """owner: the owner's private chat (the strategy preview is shown there only)."""
    sm = strategy.mode(settings)
    if tab == "rules":
        if sm == "preview" and owner:
            return rules_text(False) + "\n\n🧪 <b>Preview, only you see this: the strategic rules</b>\n\n" + strategy_rules()
        return rules_text(sm == "live")
    if tab == "plan":
        return schedule_text(engine.day_key(now))
    if tab == "past":
        return history_text(db)
    return advice_text(db, now, settings) if tab == "advice" else board(db, now, settings, owner)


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

        owner = strategy.mode(settings) == "preview" and _owner(db, chat_id)
        mine, free = teams.team(db, chat_id), teams.can_choose(db, chat_id, now)
        text = board(db, now, settings, owner) + ("\n\n🚩 <b>Choose your team.</b> You can only play for one, until Sunday." if free else f"\n\n{teams.ICON[mine or 'gummy']} You're TEAM {(mine or '').upper()}.")
        pick = [[{"text": f"🚩 {c.emoji} I'm TEAM {c.name}", "callback_data": f"{PREFIX}join:{c.key}", "style": "danger" if c.key == "gummy" else "success"}
                 for c in characters.ALL.values()]] if free else []
        await client.send_message(chat_id, text, [*pick, *keyboard(db, _vote_day(db, settings, chat_id, now))], html=True)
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
        sent = await client.send_message(chat_id, board(db, now, settings), keyboard(db, _vote_day(db, settings, chat_id, now)), html=True, silent=True, reply_to=reply_to)
    if (sent or {}).get("message_id"):
        db.add(TsAutoDelete(chat_id=int(chat_id), message_id=int(sent["message_id"]), delete_at=utcnow() + timedelta(minutes=GROUP_LIFE)))
        db.commit()
    return True


async def handle_callback(db: Session, client: Any, settings: Any, cq: dict[str, Any]) -> None:
    tab, msg = str(cq.get("data") or "")[len(PREFIX):], cq.get("message") or {}
    if tab.startswith("join:") or tab.startswith("vote:"):
        from app.gummy_game import teams

        uid = int((cq.get("from") or {}).get("id") or 0)
        said = (teams.choose(db, settings, uid, tab[5:], time.time()) if tab.startswith("join:") else vote(db, settings, uid, tab[5:], time.time())) if uid else ""
        await client.answer_callback(cq.get("id"), said, alert=True)
        if not uid or not msg:
            return
        tab = "board"
    else:
        await client.answer_callback(cq.get("id"), "")
    if mode(settings) != "live" or tab not in tabs() or not msg:
        return
    now, chat = time.time(), msg["chat"]["id"]
    owner = strategy.mode(settings) == "preview" and _owner(db, chat)
    try:
        await client.edit_message_text(chat, msg["message_id"], page(db, tab, now, settings, owner), html=True, buttons=keyboard(db, _vote_day(db, settings, chat, now)))
    except Exception:  # noqa: BLE001 - nothing new to show
        pass

def view(db: Session) -> dict[str, Any]:
    x = live(db)
    return {"challenge": x["challenge"], "score": x["score"], "season": season_now(db, x["day"]), "history": history(db)}
