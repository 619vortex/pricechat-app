"""The strategic League (owner, 2026-12-03: "approve all"). LEAGUE_STRATEGY: off | preview | live, and only while LEAGUE_MODE is live.

off: nothing here runs. preview: what the new rules would do is counted next to the real game and shown to the owner only (his private
/league, his own care taps); the game and the groups are unchanged. live: the rules below are the game.

  1 Team-wide freshness: each kind of care has full effect 3 times in any rolling hour (the whole team, one bear); then 60%, 35%, 20%, 10%.
    It stacks with the per-person repeat shrink (league.GAIN). Awake hours only.
  2 Energy is the shared budget: feed costs 2 energy, heal 3, cuddle 1 (never below the gentle floor). Under 25 energy every care but tuck-in
    gives half ("too tired"). A tuck-in above 70 energy gives 30%.
  3 A wasted tap gives nothing extra and is not punished: stale (freshness under 0.6), too tired, overfed, healthy already, not sleepy, or the
    need it is for already above 95.
  4 A daily plan, voted by each team for tomorrow from the 09:00 results to midnight: Spa, Feast, Study, Training. Its two kinds of care get 4
    full taps an hour, and the challenge counts x1.1 (at most 100) when a third of the team's useful care was in them.
  5 A day out of 100: wellbeing 30 (best 10 awake hours), balanced care 15, teamwork 25 (useful care only, 4 moments), taking part 10 (care or
    a vote, per 1,000 members), challenge 20.
  6 Equal bears: the same drain for both (personality stays in words and pictures).
Plain functions over plain dicts; league.py does the database and Telegram parts."""

from __future__ import annotations

from typing import Any

from app.gummy_game import engine

FRESH_WINDOW, FRESH_FULL, FRESH_PLAN_FULL = 3600, 3, 4
FRESH_STEPS = (0.6, 0.35, 0.2, 0.1)
STALE_BELOW = 0.6
ENERGY_COST = {"feed": 2, "heal": 3, "cuddle": 1}
TIRED_BELOW, TIRED_FACTOR = 25, 0.5
SLEEPY_ABOVE, AWAKE_FACTOR = 70, 0.3
FULL_ABOVE = 95
# the need each kind of care is for (educate is for IQ, which is not a need: it is never "full")
MAIN = {"feed": "food", "heal": "health", "wash": "hygiene", "cuddle": "affection", "rest": "energy", "slap": "happy", "exercise": "health"}
FIXES = {"food": "feed", "hygiene": "wash", "affection": "cuddle", "energy": "rest", "happy": "slap", "health": "heal"}
NEED_WORD = {"food": "food", "health": "health", "hygiene": "cleanliness", "affection": "affection", "energy": "energy", "happy": "happiness", "iq": "IQ"}
KIND_WORD = {"feed": "snacks", "heal": "medicine", "wash": "washes", "cuddle": "cuddles", "rest": "bedtimes", "slap": "play", "educate": "lessons",
             "exercise": "workouts"}
PLAN_ORDER = ("spa", "feast", "study", "training")
PLANS: dict[str, dict[str, Any]] = {
    "spa": {"name": "Spa", "emoji": "🛁", "kinds": ("wash", "heal"), "words": "wash and heal"},
    "feast": {"name": "Feast", "emoji": "🍽️", "kinds": ("feed", "cuddle"), "words": "feed and cuddle"},
    "study": {"name": "Study", "emoji": "📚", "kinds": ("educate", "slap"), "words": "lessons and play"},
    "training": {"name": "Training", "emoji": "🏋️", "kinds": ("exercise", "rest"), "words": "workouts and tuck-ins"},
}
SUITS = {"clean": "spa", "steady": "feast", "school": "study", "hugs": "feast", "pace": "training", "house": "spa", "weak": "spa"}
PLAN_BONUS, PLAN_SHARE = 1.1, 1 / 3
VOTE_FROM = 9  # the results hour (versus.RESULT_HOUR): votes for tomorrow open then and close at midnight
BEST_HOURS = 10
# the League drain for both bears (per hour, awake): food and happy replace rules.json decay_per_hour, the rest pet.DECAY
EQUAL_DECAY = {"food": 6.5, "happy": 3.5, "hygiene": 2.25, "energy": 3.5, "affection": 0.9}
TEAM_FULL = 4
ROUNDS: dict[str, tuple[int, str, str]] = {"wellbeing": (30, "💖", "wellbeing"), "balance": (15, "⚖️", "balanced care"), "team": (25, "🤝", "teamwork"),
                                           "people": (10, "👥", "taking part"), "challenge": (20, "🎯", "challenge")}
NEEDS = ("health", "happy", "food", "hygiene", "energy", "affection")
LEAD = {"gummy": {"wellbeing": "My wellbeing is {me}. BAKED's is {them}. I'm thriving, medically speaking."},
        "baked": {"wellbeing": "Wellbeing: me {me}, GUMMY {them}. Lying down is a wellness routine."}}
TRAIL = {"gummy": {"wellbeing": "BAKED feels better than me ({them} to {me}). I'd like a second opinion and a blanket."},
         "baked": {"wellbeing": "GUMMY's wellbeing is {them}, mine {me}. He has a whole team of nurses. I have a couch."}}


def mode(settings: Any = None) -> str:
    """off unless the League itself is live."""
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    if str(getattr(settings, "league_mode", "off")) != "live":
        return "off"
    m = str(getattr(settings, "league_strategy", "off"))
    return m if m in ("preview", "live") else "off"


# --- the plans --------------------------------------------------------------------------------------------------------------------------------


def suited(challenge_key: str) -> str:
    return SUITS.get(challenge_key, "spa")


def offered(day: int, challenge_key: str) -> list[str]:
    """The three plans on offer for this day: always the one that suits its challenge, one of the other three left out by the day."""
    best = suited(challenge_key)
    others = [p for p in PLAN_ORDER if p != best]
    out = others[day % len(others)]
    return [p for p in PLAN_ORDER if p != out]


def tally(votes: dict[str, str], offer: list[str]) -> dict[str, int]:
    out = dict.fromkeys(offer, 0)
    for p in votes.values():
        if p in out:
            out[p] += 1
    return out


def winner(votes: dict[str, str] | None, day: int, challenge_key: str) -> str:
    """Most votes wins; a tie, or no votes, is the plan that suits the challenge."""
    t = tally(votes or {}, offered(day, challenge_key))
    top = max(t.values(), default=0)
    best = [p for p, n in t.items() if n == top]
    return best[0] if top > 0 and len(best) == 1 else suited(challenge_key)


def vote_open(now: float) -> bool:
    return not engine.is_night(now) and engine.hour_of(now) >= VOTE_FROM


def plan_kinds(plan: str | None) -> tuple[str, ...]:
    return tuple(PLANS[plan]["kinds"]) if plan in PLANS else ()


# --- a tap ------------------------------------------------------------------------------------------------------------------------------------


def fresh(r: dict[str, Any], action: str, now: float, plan: str | None = None) -> float:
    """What this kind of care is worth for the team right now (before the tap)."""
    n = sum(1 for t, a in r.get("fresh") or [] if a == action and 0 <= now - t < FRESH_WINDOW)
    full = FRESH_PLAN_FULL if action in plan_kinds(plan) else FRESH_FULL
    return 1.0 if n < full else FRESH_STEPS[min(n - full, len(FRESH_STEPS) - 1)]


def _wasted(stats: dict[str, float], action: str, f: float) -> str | None:
    a = engine.RULES["actions"].get(action) or {}
    energy = stats.get("energy")
    if energy is not None and energy < TIRED_BELOW and action != "rest":
        return "tired"
    if f < STALE_BELOW:
        return "stale"
    if action == "feed" and stats.get("food", 0) >= a.get("overfed_at", 90):
        return "full"
    if action == "heal" and stats.get("health", 0) >= a.get("useless_above", 90):
        return "healthy"
    if action == "rest" and energy is not None and energy > SLEEPY_ABOVE:
        return "awake"
    main = MAIN.get(action)
    if main and stats.get(main, 0) > FULL_ABOVE:
        return "maxed"
    return None


def look(r: dict[str, Any], stats: dict[str, float], action: str, now: float, plan: str | None = None) -> dict[str, Any]:
    """Before the tap: its worth (factor, times the league's own repeat shrink), and whether it is useful."""
    f = fresh(r, action, now, plan)
    energy = stats.get("energy")
    factor = f
    if energy is not None and energy < TIRED_BELOW and action != "rest":
        factor *= TIRED_FACTOR
    if action == "rest" and energy is not None and energy > SLEEPY_ABOVE:
        factor *= AWAKE_FACTOR
    why = _wasted(stats, action, f)
    return {"factor": round(factor, 4), "fresh": f, "useful": why is None, "why": why, "plan": plan}


def unpunish(g: dict[str, Any], before: dict[str, float], seen: dict[str, Any]) -> None:
    """A wasted tap is not punished: the engine's overfed and useless-medicine losses are given back (live only, before league.soften)."""
    if seen["why"] not in ("full", "healthy"):
        return
    for k in ("health", "happy"):
        if k in before and g["stats"].get(k, 0) < before[k]:
            g["stats"][k] = before[k]


def charge(g: dict[str, Any], action: str) -> None:
    """The energy a kind of care costs (live only); a cost never takes a need below the gentle floor."""
    d = ENERGY_COST.get(action)
    if not d or "energy" not in g["stats"]:
        return
    was = g["stats"]["energy"]
    g["stats"]["energy"] = engine.r2(max(min(was, engine.GENTLE_FLOOR), was - d))


def record(r: dict[str, Any], uid: str, action: str, now: float, useful: bool) -> None:
    """The team's taps of the last hour (freshness), and the useful ones of the day."""
    r["fresh"] = [x for x in r.get("fresh") or [] if 0 <= now - x[0] < FRESH_WINDOW] + [[now, action]]
    r["taps"] = int(r.get("taps") or 0) + 1
    if useful:
        u = r.setdefault("useful", {})
        u[action] = u.get(action, 0) + 1
        by = r.setdefault("useful_by", {})
        by[uid] = by.get(uid, 0) + 1


def equalize(g: dict[str, Any], on: bool) -> None:
    """Equal bears: the game's document carries the League drain while strategy is live (engine.tick and pet.tick read it)."""
    if on:
        g["equal_decay"] = dict(EQUAL_DECAY)
    else:
        g.pop("equal_decay", None)


# --- the day ----------------------------------------------------------------------------------------------------------------------------------


def sample(r: dict[str, Any], stats: dict[str, float], dead: bool, now: float) -> None:
    """Once a minute while he's awake: the mean of his health, his happiness and his lowest need, by hour."""
    st = {k: (0.0 if dead else float(stats.get(k, 0))) for k in NEEDS if k in stats or k in ("health", "happy")}
    x = (st["health"] + st["happy"] + min(st.values())) / 3
    h = r.setdefault("hours", {}).setdefault(str(int(engine.hour_of(now))), [0, 0.0])
    h[0] += 1
    h[1] = round(h[1] + x, 2)


def wellbeing(r: dict[str, Any]) -> float:
    """0 to 100: the best BEST_HOURS awake hours (an hour not played counts nothing)."""
    means = sorted((s / n for n, s in (r.get("hours") or {}).values() if n), reverse=True)
    return round(sum(means[:BEST_HOURS]) / BEST_HOURS, 1)


def plan_share(r: dict[str, Any], plan: str | None) -> float:
    u = r.get("useful") or {}
    total = sum(u.values())
    return sum(u.get(a, 0) for a in plan_kinds(plan)) / total if total else 0.0


def with_bonus(value: float, r: dict[str, Any], plan: str | None) -> float:
    return round(min(100.0, value * PLAN_BONUS), 1) if plan and plan_share(r, plan) >= PLAN_SHARE - 1e-9 else value


# --- words ------------------------------------------------------------------------------------------------------------------------------------


def _care(a: str) -> str:
    x = engine.RULES["actions"][a]
    return f"{x['emoji']} {x['label']}"


def suggest(r: dict[str, Any], stats: dict[str, float], now: float, plan: str | None, not_this: str) -> str | None:
    """The care for his lowest need that is still fresh and useful."""
    for need in sorted((k for k in FIXES if k in stats), key=lambda k: (stats[k], k)):
        a = FIXES[need]
        if a != not_this and look(r, stats, a, now, plan)["useful"] and fresh(r, a, now, plan) == 1.0:
            return a
    return None


def feedback(r: dict[str, Any], before: dict[str, float], after: dict[str, float], action: str, seen: dict[str, Any], now: float) -> str:
    """The short private answer to a care tap."""
    if seen["useful"]:
        k = MAIN.get(action) or ("iq" if action == "educate" else None)
        if k and k in before and k in after:
            return f"✅ Useful: {NEED_WORD[k]} {engine.r0(before[k])} → {engine.r0(after[k])}"
        return "✅ Useful."
    if seen["why"] == "tired":
        return f"😴 Too tired. {_care('rest')} first."
    tip = suggest(r, after, now, seen.get("plan"), action)
    tip = f" Try {_care(tip)}." if tip else ""
    head = {"stale": f"He's had enough {KIND_WORD.get(action, 'of that')} this hour.", "full": "He's full.", "healthy": "He's healthy already.",
            "awake": "He isn't sleepy yet.", "maxed": f"His {NEED_WORD.get(MAIN.get(action, ''), 'need')} is already full."}[seen["why"]]
    return f"💤 {head}{tip}" if seen["why"] == "awake" else f"🙅 {head}{tip}"


def plan_line(plan: str) -> str:
    p = PLANS[plan]
    return f"{p['emoji']} {p['name']} ({p['words']})"
