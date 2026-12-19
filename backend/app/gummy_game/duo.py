"""GUMMY and BAKED together (owner, 2026-12-02: "GUMMY and BAKED can become friends, argue and visit each other. Weekly friendly community
competitions. Shared achievements for playing both games").

- Once a day something happens between them: a visit (the visitor is drawn on the host's picture for two hours), an argument, or making up.
  Each character's OWN job says his side in his own chat (the ticker and the game message): nothing here writes the other one's state.
- Their friendship (0-100) only moves with those events. They can stop speaking for a day; they always make up.
- The weekly match, Monday to Sunday: three rounds, all from the games' own daily records. Care (caretaker-days per 1,000 group members, so
  the bigger group has no advantage), bosses beaten and missions done. Two rounds win it; otherwise it's a draw. Bragging rights only: no
  prizes, no points, nothing to buy.
- Playing both games (the same Telegram account) unlocks the shared achievements in both.
Runs only while both games are live and neither has the duo switched off. State: ex_settings "gg_duo"."""

from __future__ import annotations

import copy
import random
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, engine

KEY = "gg_duo"
HOUR_OF_EVENT = 15.0
VISIT_HOURS = 2
LEVELS = ((0, "suspicious neighbours"), (25, "on nodding terms"), (45, "friends"), (70, "best friends"), (90, "inseparable (they deny it)"))

# (GUMMY's chat, BAKED's chat) for each kind
VISIT_BAKED_HOST = [
    ("🚪 GUMMY went to visit BAKED. He brought his IV pole. It has its own seat.", "🚪 GUMMY is visiting. He has diagnosed the couch with three things."),
    ("🚪 GUMMY is at BAKED's place. He's afraid of how comfortable it is.", "🚪 GUMMY came over and panicked about the dust. The dust lives here, GUMMY."),
    ("🚪 GUMMY is visiting BAKED to 'check his pulse'. It's very slow. It's always very slow.", "🚪 GUMMY is here. He's talking. BAKED is nodding in his sleep.")]
VISIT_GUMMY_HOST = [
    ("🚪 BAKED is visiting the ward. He's in GUMMY's bed. GUMMY is in the chair.", "🚪 BAKED left the couch to visit GUMMY. Historians have been informed."),
    ("🚪 BAKED came to visit. He ate the hospital jelly and rated it 'fine'.", "🚪 BAKED is at the hospital. He likes it. They bring food to the bed."),
    ("🚪 BAKED dropped by. He unplugged GUMMY's monitor to charge his phone.", "🚪 BAKED is visiting GUMMY. Someone asked if he's a patient. He said 'spiritually'.")]
ARGUE = [
    ("💢 GUMMY and BAKED had a row. GUMMY says BAKED never calls. BAKED put him on speaker and fell asleep.",
     "💢 BAKED and GUMMY had a row. GUMMY brought notes. BAKED brought a pillow."),
    ("💢 GUMMY is furious: BAKED called his heart monitor 'a vibe'.", "💢 GUMMY is furious with BAKED. BAKED will find out on Thursday."),
    ("💢 GUMMY accused BAKED of being a cushion. BAKED hasn't denied it.", "💢 GUMMY called BAKED a cushion. BAKED took it as a compliment, which made it worse."),
    ("💢 GUMMY and BAKED argued about who's more ill. GUMMY has charts. BAKED has crumbs.", "💢 They argued about who's more ill. BAKED won by not turning up.")]
MAKE_UP = [
    ("🤝 GUMMY and BAKED made up. GUMMY cried. BAKED blinked, which for him is crying.", "🤝 BAKED and GUMMY made up. BAKED said 'we good'. It took him all morning."),
    ("🤝 They've made up. GUMMY wrote a four-page apology. BAKED used it as a coaster, fondly.", "🤝 Made up with GUMMY. He hugged BAKED for an hour. BAKED slept through most of it.")]


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY, populate_existing=True)
    if row is None:
        row = ExSetting(key=KEY, value={"friendship": 20, "history": []}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def state(db: Session) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY, populate_existing=True)
    return copy.deepcopy(dict(row.value or {})) if row is not None else {"friendship": 20, "history": []}


def _save(db: Session, st: dict[str, Any]) -> None:
    row = _row(db)
    row.value, row.updated_at = {**st}, utcnow()
    db.flush()


def friendship_label(n: int) -> str:
    return [name for floor, name in LEVELS if n >= floor][-1]


def mark_player(db: Session, uid: int, p: dict[str, Any], now: float) -> None:
    """Does this caretaker look after both bears? Read from the other game's record (never written)."""
    with characters.use(characters.other()):
        row = db.scalar(select(characters.player_model()).where(characters.player_model().tg_user_id == int(uid)))
    if row is None or int(row.points or 0) <= 0:
        return
    today = engine.day_key(now)
    mine = set(p.get("days") or []) | {today}
    p["both"] = 1
    p["both_days"] = len(mine & set((row.data or {}).get("days") or []))


def active(db: Session, settings: Any) -> bool:
    """Both games live, both messages posted, neither switched off."""
    from app.gummy_game import service
    from app.models.exchange import ExSetting

    for c in characters.ALL.values():
        with characters.use(c):
            row = db.get(ExSetting, c.state_key)
            ctl = service.controls(db)
            if service.mode(settings) != "live" or ctl["paused"] or not ctl["duo"] or row is None or not ((row.value or {}).get("msg") or {}).get("id"):
                return False
    return True


def _plan(st: dict[str, Any], day: int) -> None:
    if (st.get("event") or {}).get("day") == day:
        return
    rnd = random.Random(day * 7919)
    f = int(st.get("friendship", 20))
    if (st.get("event") or {}).get("kind") == "argue":
        kind, pair, delta = "make_up", rnd.choice(MAKE_UP), 8
    else:
        kind = rnd.choices(["visit", "argue"], weights=[70, 30])[0]
        if kind == "argue":
            pair, delta = rnd.choice(ARGUE), -5
        else:
            kind = "visit_gummy" if day % 2 else "visit_baked"
            pair, delta = rnd.choice(VISIT_GUMMY_HOST if day % 2 else VISIT_BAKED_HOST), 4
    st["event"] = {"day": day, "kind": kind, "gummy": pair[0], "baked": pair[1], "said": []}
    st["friendship"] = max(0, min(100, f + delta))
    st["history"] = (st.get("history") or [])[-29:] + [{"day": day, "kind": kind, "friendship": st["friendship"]}]


# --- the weekly match -----------------------------------------------------------------------------------------------------------------


def week_scores(db: Session, members: dict[str, int], week: int) -> dict[str, dict[str, float]]:
    from app.models.exchange import ExSetting

    out: dict[str, dict[str, float]] = {}
    for c in characters.ALL.values():
        row = db.get(ExSetting, c.state_key)
        daily = ((row.value or {}).get("daily") or {}) if row is not None else {}
        days = [d for k, d in daily.items() if str(k).isdigit() and (int(k) + 3) // 7 == week]
        care = sum(len(d.get("players") or []) for d in days)
        n = int(members.get(c.key) or 0)
        out[c.key] = {"care_days": care, "members": n, "care": round(1000 * care / n, 2) if n else 0.0,
                      "bosses": sum(int((d.get("moments") or {}).get("bosses_beaten") or 0) for d in days),
                      "missions": sum(int((d.get("moments") or {}).get("missions") or 0) for d in days)}
    return out


def decide(scores: dict[str, dict[str, float]]) -> tuple[str | None, dict[str, int]]:
    """(winner key or None for a draw, rounds won by each)."""
    won = {"gummy": 0, "baked": 0}
    for k in ("care", "bosses", "missions"):
        a, b = scores["gummy"][k], scores["baked"][k]
        if a != b:
            won["gummy" if a > b else "baked"] += 1
    if won["gummy"] == won["baked"]:
        return None, won
    return max(won, key=lambda k: won[k]), won


def _result_line(week: dict[str, Any]) -> str:
    g, b, w = week["scores"]["gummy"], week["scores"]["baked"], week["winner"]
    head = {"gummy": "GUMMY's ward wins the week! BAKED is 'happy for them' (asleep).",
            "baked": "BAKED's couch wins the week! GUMMY has demanded a recount and a blanket.",
            None: "It's a draw. Both bears claim victory. Neither stood up."}[w]
    return (f"🏆 GUMMY vs BAKED: {head} Care per 1,000 members {g['care']:g} v {b['care']:g} · bosses {g['bosses']:g} v {b['bosses']:g} · "
            f"missions {g['missions']:g} v {b['missions']:g}. New week, new match.")


async def count_members(db: Session, client: Any) -> None:
    """Once a day: how many people are in each group (the match is per 1,000 members)."""
    from app.models.exchange import ExSetting

    day = engine.day_key(time.time())
    st = state(db)
    if client is None or (st.get("members_day") == day and all((st.get("members") or {}).get(k) for k in characters.ALL)):
        return
    if time.time() - float(st.get("members_try") or 0) < 3600:  # a group that couldn't be counted is tried again in an hour
        return
    got: dict[str, int] = {}
    for c in characters.ALL.values():
        row = db.get(ExSetting, c.state_key)
        chat = (((row.value or {}).get("msg")) or {}).get("chat") if row is not None else None
        if chat:
            try:
                got[c.key] = int(await client.get_chat_member_count(chat))
            except Exception:  # noqa: BLE001 - yesterday's number stands
                pass
    st = state(db)  # read again after the awaits
    st["members"], st["members_try"] = {**(st.get("members") or {}), **got}, time.time()
    if len(got) == len(characters.ALL):
        st["members_day"] = day
    _save(db, st)


def tick(db: Session, settings: Any, v: dict[str, Any], now: float | None = None) -> dict[str, list[str]]:
    """This character's side of today's event and of last week's result. Mutates v (the visitor on his picture); the caller saves v."""
    out: dict[str, list[str]] = {"feed": [], "big": []}
    if not active(db, settings):
        return out
    now = now or time.time()
    me = characters.current().key
    day, week, h = engine.day_key(now), engine.week_key(now), engine.hour_of(now)
    st = state(db)
    before = copy.deepcopy(st)
    if st.get("week") is None:
        st["week"] = week  # the first match starts with the first full week it sees; a part week is played too
    elif st["week"] < week and h >= 10:
        last = st["week"]
        scores = week_scores(db, st.get("members") or {}, last)
        winner, won = decide(scores)
        st["last_week"] = {"week": last, "scores": scores, "winner": winner, "won": won, "said": []}
        st["weeks"] = (st.get("weeks") or [])[-25:] + [{"week": last, "winner": winner}]
        st["week"] = week
    lw = st.get("last_week")
    from app.gummy_game import league

    if lw and me not in lw["said"] and h >= 10:
        lw["said"].append(me)
        if league.mode(settings) != "live":  # the League has its own champion: one weekly result, not two
            out["big"].append(_result_line(lw))
    if h >= HOUR_OF_EVENT and h < 23:
        _plan(st, day)
        ev = st["event"]
        if me not in ev["said"]:
            ev["said"].append(me)
            out["feed"].append(ev[me])
            if ev["kind"] == f"visit_{me}":
                v["game"]["visitor_until"] = now + VISIT_HOURS * 3600
    if st != before:
        _save(db, st)
    return out


def view(db: Session) -> dict[str, Any]:
    """Public: their friendship, today's event, this week's score so far and the past results."""
    st = state(db)
    f = int(st.get("friendship", 20))
    week = st.get("week")
    ev = st.get("event") or {}
    scores = week_scores(db, st.get("members") or {}, week) if week is not None else None
    wins = {k: sum(1 for w in st.get("weeks") or [] if w["winner"] == k) for k in ("gummy", "baked")}
    return {"friendship": f, "label": "not speaking" if ev.get("kind") == "argue" else friendship_label(f),
            "today": {k: ev[k] for k in ("kind", "gummy", "baked")} if ev.get("day") == engine.day_key(time.time()) else None,
            "week": {"scores": scores, "rounds": decide(scores)[1]} if scores else None, "wins": wins,
            "draws": sum(1 for w in st.get("weeks") or [] if w["winner"] is None)}
