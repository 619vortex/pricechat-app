"""Admin › GUMMY Brain (owner, 2026-12-02): what GUMMY remembers, what he decided today, what he'll do next, what the PC wrote for him
(accepted or refused, and why), and manual overrides. Behind the owner login (/api/gummy-brain...). Nothing here posts anything: an
override only changes what he does at his next scheduled step."""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.gummy_game import characters, engine, service, story, wallet

SCHEDULE = [(6.5, "diary_ask", "Asks the PC for his diary"), (7, "diary", "Wakes up: diary, ambition, goals, a mission proposal"),
            (9, "work", "Goes to work (outfit) + the day's poll + a free challenge"), (12, "vote", "Vote result: the afternoon's adventure"),
            (14, "event0", "Adventure, part 1"), (15.5, "event1", "Adventure, part 2"), (17, "event2", "Adventure, part 3"),
            (17.5, "finance_ask", "Asks the PC for his money report"), (18, "finance", "Money report (paper wallet)"),
            (21, "goals", "Goals verdict + favourites with the leaderboard"), (23, "bed", "Goes to bed")]
OVERRIDABLE = {"diary": "his next diary line", "finance": "his next money report", "job": "his next job (key)", "adventure": "his next adventure (key)"}


def _ai(db: Session, limit: int = 20) -> list[dict[str, Any]]:
    from app.models.intel import IntelJob

    rows = db.scalars(select(IntelJob).where(IntelJob.key.like(characters.current().prefix + "%")).order_by(IntelJob.id.desc()).limit(limit)).all()
    out = []
    for j in rows:
        raw = ((j.result or {}).get("output") or {}).get("text") if isinstance((j.result or {}).get("output"), dict) else None
        accepted = story.accept((j.result or {}).get("output"), j.payload or {}) if raw else None
        out.append({"id": j.id, "key": j.key, "kind": (j.payload or {}).get("gummy"), "status": j.status, "by": j.result_by, "raw": raw,
                    "accepted": accepted, "refused": bool(raw) and accepted is None, "at": j.created_at.isoformat() if j.created_at else None})
    return out


def overview(db: Session, settings: Any) -> dict[str, Any]:
    _, v, _ = service.load(db)
    g, st = v["game"], v.get("story") or {}
    now = time.time()
    h = engine.hour_of(now)
    done = st.get("done") or []
    upcoming = [{"at": f"{int(t):02d}:{int((t % 1) * 60):02d}", "step": k, "what": w, "done": k in done, "next": (not k in done and t > h)}
                for t, k, w in SCHEDULE]
    return {"modes": {"game": service.mode(settings), "story": story.mode(settings), "wallet": wallet.mode(settings)},
            "paused": bool(st.get("paused")), "now_dubai": f"{int(h):02d}:{int((h % 1) * 60):02d}",
            "game": {"stage": engine.RULES["evolutions"][g["stage"]]["name"], "condition": engine.condition(g, now),
                     "stats": {k: round(g["stats"][k]) for k in engine.STATS}, "deaths": g["deaths"], "revives": g["revives"], "feed": g["feed"]},
            "today": {"job": st.get("job"), "adventure": st.get("adventure"), "vote": st.get("vote"), "goals": st.get("goals"),
                      "challenge": st.get("challenge"), "done": done},
            "upcoming": upcoming, "ambition": st.get("ambition"), "ambitions_done": st.get("ambitions_done", []),
            "memory": st.get("memory", []), "diary": st.get("diary", []), "shadow_log": st.get("shadow_log", []),
            "proposals": [{"i": i, **p} for i, p in enumerate(st.get("proposals", []))],
            "overrides": st.get("overrides", {}), "overridable": OVERRIDABLE,
            "jobs": [j["key"] for j in story._w("JOBS")], "adventures": [a["key"] for a in story._w("ADVENTURES")],
            "friends": story.friends(db), "ai": _ai(db), "wallet": wallet.view(db, settings), "tips": _tips(db, settings),
            **_extras(db, settings)}


CONTROLS = {"paused": "the whole game", "trades": "buy and sell posts", "duo": "visits, arguments and the weekly match", "comedy": "the comedy desk"}


def _extras(db: Session, settings: Any) -> dict[str, Any]:
    """The character's own switches and analytics, the launch check, the two bears and the comedy desk."""
    from app.gummy_game import comedy, duo, goals, league, preflight, x_life
    from app.members import gummy_passport
    from app.models.exchange import ExSetting

    c = characters.current()
    tr = db.get(ExSetting, c.trades_key)
    return {"character": {"key": c.key, "name": c.name, "page": c.site_path, "mint": c.mint}, "controls": service.controls(db), "stats": service.stats(db),
            "launch_check": preflight.last(db) or None, "duo": duo.view(db), "comedy": comedy.view(db, settings), "goals": goals.view(db, settings), "league": league.view(db), "x": x_life.view(db, settings),
            "trades_posted": int(((tr.value or {}) if tr is not None else {}).get("posted") or 0), "passport": gummy_passport.admin_status(db, settings)}


def set_control(db: Session, name: str, on: bool) -> None:
    """Admin: one of this character's own switches ("paused" True = stopped; the others False = off)."""
    if name not in CONTROLS:
        raise ValueError("unknown switch")
    row, v, rnd = service.load(db)
    v["controls"] = {**(v.get("controls") or {}), name: bool(on)}
    service.save(db, row, v, rnd)
    db.commit()


def _tips(db: Session, settings: Any) -> dict[str, Any]:
    from app.gummy_game import tips

    return tips.view(db, settings)


def _edit(db: Session, fn: Any) -> None:
    row, v, rnd = service.load(db)
    st = v.setdefault("story", {"day": None, "done": [], "diary": [], "memory": [], "ambition": None, "friends": {}, "jobs": []})
    fn(st)
    service.save(db, row, v, rnd)
    db.commit()


def set_override(db: Session, kind: str, value: str | None) -> None:
    if kind not in OVERRIDABLE:
        raise ValueError(f"unknown override {kind}")
    value = (value or "").strip()
    if kind == "job" and value and value not in [j["key"] for j in story._w("JOBS")]:
        raise ValueError("unknown job")
    if kind == "adventure" and value and value not in [a["key"] for a in story._w("ADVENTURES")]:
        raise ValueError("unknown adventure")
    if kind in ("diary", "finance") and value and story.accept({"text": value}, {}) is None:
        raise ValueError("that line breaks the character's rules (digits, links, @mentions, advice words) or isn't 10-220 characters")

    def apply(st: dict[str, Any]) -> None:
        ov = st.setdefault("overrides", {})
        if value:
            ov[kind] = value[:220]
        else:
            ov.pop(kind, None)
    _edit(db, apply)


def decide_proposal(db: Session, index: int, approve: bool) -> None:
    def apply(st: dict[str, Any]) -> None:
        props = st.get("proposals", [])
        if not 0 <= index < len(props) or props[index].get("status") != "proposed":
            raise ValueError("no such open proposal")
        props[index]["status"] = "approved" if approve else "rejected"
    _edit(db, apply)


def memory(db: Session, add: str | None = None, remove: int | None = None) -> None:
    def apply(st: dict[str, Any]) -> None:
        mem = st.setdefault("memory", [])
        if add and add.strip():
            mem.append(add.strip()[:120])
            del mem[:-30]
        if remove is not None and 0 <= remove < len(mem):
            mem.pop(remove)
    _edit(db, apply)


def pause(db: Session, paused: bool) -> None:
    _edit(db, lambda st: st.update(paused=bool(paused)))
