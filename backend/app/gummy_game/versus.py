"""GUMMY vs BAKED, every day (owner, 2026-12-02): who looked after their bear better? VERSUS_MODE: off | live. Uses the games' own records and
nothing else: no battles, no bets, no prizes, nothing about trading.

Four rounds of 25 points, Dubai day (midnight to midnight):
  health and happiness   his average while awake, read every minute
  balanced care          how evenly people did the different kinds of care (entropy; full marks need MIN_CARE taps), so feeding him all day isn't a plan
  people                 different caretakers per 1,000 members of his group, against the better of the two: the smaller group has the same chance
Each bear's own job says his side of it in his own chat: a line or two during the day (the game message and ticker), and at 09:00 the winner of
yesterday in both groups. State: the daily averages in each game's document, the results in ex_settings "gg_versus"."""

from __future__ import annotations

import math
import time
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, duo, engine

KEY = "gg_versus"
MIN_CARE = 12
CARE = ("feed", "heal", "wash", "cuddle", "rest", "slap", "educate", "exercise")
ROUNDS = ("health", "happy", "balance", "people")
ICON = {"health": "❤️", "happy": "😊", "balance": "⚖️", "people": "👥"}
WORD = {"health": "health", "happy": "happiness", "balance": "balanced care", "people": "people per 1,000"}
TROLL_HOURS = (13, 18)
RESULT_HOUR = 9

LEAD = {
    "gummy": {"health": "BAKED's health is {them}. Mine is {me}. One of us is on life support and it's not the one with the drip.",
              "happy": "I'm {me}% happy, BAKED is {them}%. I can be sad AND win.", "balance": "My people do a bit of everything ({me}). BAKED's people do a bit of nothing ({them}).",
              "people": "{me} people per 1,000 came to see me. {them} went to see BAKED. He may not have noticed."},
    "baked": {"health": "I'm at {me} health. GUMMY's at {them} with a whole hospital. I have a couch.", "happy": "{me}% happy, lying down. GUMMY's at {them}% with a soundtrack.",
              "balance": "Balanced care: me {me}, GUMMY {them}. I didn't do anything. That's the balance.",
              "people": "{me} people per 1,000 dropped by. GUMMY got {them}, and he invited them by fainting."},
}
TRAIL = {
    "gummy": {"health": "BAKED is healthier than me ({them} to {me}). He's a cushion. I'm calling my lawyer.", "happy": "BAKED is happier ({them} to {me}). I'd like everyone to look at my face.",
              "balance": "BAKED's care is more balanced ({them} to {me}). Stop feeding me. No. Keep going. But also hug me.",
              "people": "BAKED has more visitors ({them} to {me} per 1,000). I've started fainting near the door."},
    "baked": {"health": "GUMMY's healthier ({them} to {me}). He's been dying since birth. Awkward.", "happy": "GUMMY's happier ({them} to {me}). He'll ruin it by himself. Give him an hour.",
              "balance": "GUMMY's care is more balanced ({them} to {me}). Somebody wash me, I guess.", "people": "GUMMY has more visitors ({them} to {me} per 1,000). Mine are just quieter."},
}
WIN = {"gummy": "BAKED, I'd like this framed above your couch.", "baked": "GUMMY, you can have the trophy. I'm not getting up for it."}
LOSE = {"gummy": "I was robbed. I was also napping. But mostly robbed.", "baked": "Second place comes with the same couch. I'm fine."}


def mode(settings: Any = None) -> str:
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    return "live" if str(getattr(settings, "versus_mode", "off")) == "live" else "off"


def sample(v: dict[str, Any], now: float) -> None:
    """His health and happiness this minute (daytime), kept as daily sums in his own document."""
    if engine.is_night(now):
        return
    d = v.setdefault("derby", {}).setdefault(str(engine.day_key(now)), [0, 0.0, 0.0])
    g = v["game"]
    d[0] += 1
    d[1] = round(d[1] + (0 if g["dead"] else g["stats"]["health"]), 2)
    d[2] = round(d[2] + (0 if g["dead"] else g["stats"]["happy"]), 2)
    for k in sorted(v["derby"], key=int)[:-10]:
        v["derby"].pop(k)


def balance(actions: dict[str, int]) -> float:
    """0 to 100: how evenly the care was spread over the kinds of care there are."""
    n = [int(actions.get(a) or 0) for a in CARE]
    total = sum(n)
    if not total:
        return 0.0
    ent = -sum(x / total * math.log(x / total) for x in n if x) / math.log(len(CARE))
    return round(100 * ent * min(1.0, total / MIN_CARE), 1)


def day_facts(v: dict[str, Any], members: int, day: int) -> dict[str, float]:
    n, h, p = (v.get("derby") or {}).get(str(day)) or [0, 0.0, 0.0]
    d = (v.get("daily") or {}).get(str(day)) or {}
    people = len(d.get("players") or [])
    return {"health": round(h / n, 1) if n else 0.0, "happy": round(p / n, 1) if n else 0.0, "balance": balance(d.get("actions") or {}),
            "people": round(1000 * people / members, 4) if members else 0.0, "caretakers": people, "members": members}


def score(facts: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    """Points per round (0 to 25) and the total for each bear."""
    best = max(f["people"] for f in facts.values()) or 1.0
    out = {}
    for who, f in facts.items():
        pts = {"health": f["health"] / 4, "happy": f["happy"] / 4, "balance": f["balance"] / 4, "people": 25 * f["people"] / best}
        pts = {k: round(x, 1) for k, x in pts.items()}
        out[who] = {**pts, "total": round(sum(pts.values()), 1)}
    return out


def facts(db: Session, day: int, mine: dict[str, Any] | None = None) -> dict[str, dict[str, float]]:
    from app.models.exchange import ExSetting

    members = duo.state(db).get("members") or {}
    out = {}
    for c in characters.ALL.values():
        row = db.get(ExSetting, c.state_key)
        v = mine if mine is not None and c.key == characters.current().key else dict(row.value or {}) if row is not None else {}
        out[c.key] = day_facts(v, int(members.get(c.key) or 0), day)
    return out


def live(db: Session, now: float | None = None) -> dict[str, Any]:
    f = facts(db, engine.day_key(now or time.time()))
    return {"facts": f, "score": score(f)}


def board(db: Session, now: float | None = None) -> str:
    """Today's match so far, for a message (Telegram HTML)."""
    x = live(db, now)
    g, b, s = x["facts"]["gummy"], x["facts"]["baked"], x["score"]
    rows = [f"{ICON[k]} {round(g[k], 1):g} v {round(b[k], 1):g} {WORD[k]}" for k in ROUNDS]
    return f"⚔️ <b>Today: 🍬 GUMMY {s['gummy']['total']:g} v {s['baked']['total']:g} BAKED 💚</b>\n" + "\n".join(rows)


def _state(db: Session) -> dict[str, Any]:
    import copy

    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY, populate_existing=True)
    return copy.deepcopy(dict(row.value or {})) if row is not None else {}


def _save(db: Session, st: dict[str, Any]) -> None:
    from app.models.exchange import ExSetting

    db.merge(ExSetting(key=KEY, value=st, updated_at=utcnow()))
    db.flush()


def troll(me: str, x: dict[str, Any]) -> str | None:
    """His line about the round with the biggest gap (real numbers)."""
    them = "baked" if me == "gummy" else "gummy"
    gap = {k: x["score"][me][k] - x["score"][them][k] for k in ROUNDS}
    k = max(gap, key=lambda r: abs(gap[r]))
    if abs(gap[k]) < 1:
        return None
    words = (LEAD if gap[k] > 0 else TRAIL)[me][k]
    return "😏 " + words.format(me=f"{round(x['facts'][me][k], 1):g}", them=f"{round(x['facts'][them][k], 1):g}")


def result_line(me: str, r: dict[str, Any]) -> str:
    s = r["score"]
    head = f"🍬 GUMMY {s['gummy']['total']:g} v {s['baked']['total']:g} BAKED 💚"
    if r["winner"] is None:
        return f"🏆 Yesterday was a draw. {head}. Nobody won, so both of them are unbearable."
    name = r["winner"].upper()
    return f"🏆 {name} won the day! {head}. {'“' + (WIN if r['winner'] == me else LOSE)[me] + '”'}"


def tick(db: Session, settings: Any, v: dict[str, Any], now: float | None = None) -> dict[str, list[str]]:
    """Every minute, for this bear: sample, his trolling, yesterday's result once. Mutates v (the caller saves it)."""
    out: dict[str, list[str]] = {"feed": [], "big": []}
    if mode(settings) != "live":
        return out
    now = now or time.time()
    sample(v, now)
    if not duo.active(db, settings):
        return out
    me, day, h = characters.current().key, engine.day_key(now), engine.hour_of(now)
    hour = next((x for x in reversed(TROLL_HOURS) if h >= x), None)
    if hour is not None and h < 23 and v.get("trolled") != [day, hour]:
        v["trolled"] = [day, hour]
        line = troll(me, (lambda f: {"facts": f, "score": score(f)})(facts(db, day, v)))
        if line:
            out["feed"].append(line)
    if h >= RESULT_HOUR:
        st = _state(db)
        r = st.get("last")
        if not r or r["day"] != day - 1:
            f = facts(db, day - 1, v)
            if not any(x["caretakers"] for x in f.values()) or not all(str(day - 1) in (dv or {}) for dv in _derbies(db, v)):
                return out  # the match wasn't running yesterday
            s = score(f)
            a, b = s["gummy"]["total"], s["baked"]["total"]
            r = {"day": day - 1, "facts": f, "score": s, "winner": None if a == b else "gummy" if a > b else "baked", "said": []}
            st["days"] = (st.get("days") or [])[-59:] + [{"day": day - 1, "winner": r["winner"], "gummy": a, "baked": b}]
        if me not in r["said"]:
            r["said"].append(me)
            out["big"].append(result_line(me, r))
            st["last"] = r
            _save(db, st)
    return out


def _derbies(db: Session, v: dict[str, Any]) -> list[dict[str, Any]]:
    from app.models.exchange import ExSetting

    out = []
    for c in characters.ALL.values():
        row = db.get(ExSetting, c.state_key)
        out.append((v if c.key == characters.current().key else (row.value or {}) if row is not None else {}).get("derby") or {})
    return out


def view(db: Session) -> dict[str, Any]:
    st = _state(db)
    days = st.get("days") or []
    return {**live(db), "wins": {w: sum(1 for d in days if d["winner"] == w) for w in ("gummy", "baked")}, "draws": sum(1 for d in days if d["winner"] is None),
            "last": st.get("last"), "days": days[-14:]}
