"""Two newsrooms side by side over the same hours (owner, 2026-12-21): what each would put out, how fast, how much of it is its own
finding, how often it repeats itself, and the events both told, with who was first. For the shadow trial and the newsroom page.

Read only: both databases are opened read-only and nothing is written. Counted from t0, by each source's own time, so a backlog never counts.
- out: verified, a publishable licence and, where the newsroom has a desk, a lead or run decision (what would go out)
- speed: drafted - event, for stories found live (the newsroom was watching when the event happened)
- head to head: the same event (same company or subject and similar words, or very similar words; events within 6 hours)
- originality: one wording test for both, and the newsroom's own measure where it has one
- repeats: stories that would go out on the same subject within 24 hours in similar words
- sample: every tenth story that would go out, for checking against its source by hand"""

from __future__ import annotations

import json
import re
import sqlite3
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ORIGINAL = re.compile(r"(?i)\b(lowest|highest|first time|fastest|slowest|the most since|largest .{0,40}since|least bullish|most bearish|"
                      r"since (?:at least )?(?:\w+ )?\d{4}|in at least \d+ years|within \d+ days|first (?:since|in at least))\b")
STOP = set("the a an of to in on for and or as at by with from its it is are was be than that this since reports report company shares".split())


def when(s):
    if not s:
        return None
    t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def words(s):
    return {w.rstrip(".") for w in re.findall(r"[a-z0-9][a-z0-9.%$-]+", s.lower().replace(",", "")) if w.rstrip(".") not in STOP}


def similar(a, b):
    x, y = words(a), words(b)
    return len(x & y) / max(1, min(len(x), len(y)))


def stories(db: str | Path, t0: datetime) -> list[dict[str, Any]]:
    """The verified stories of one newsroom's database whose event came at or after t0. The database is opened read-only."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = []
    for h, m, lic, trig, png in c.execute("select d.headline, d.chart_meta, d.licence, k.trigger, d.chart_png is not null from inv_drafts d "
                                         "join inv_cases k on k.id = d.case_id where k.status = 'verified'"):
        m, t = json.loads(m or "{}"), json.loads(trig or "{}")
        ev = when(m.get("event_at") or t.get("at"))
        if not ev or ev < t0:
            continue
        desk = m.get("desk") or {}
        out.append({"headline": h, "event": ev, "drafted": when(m.get("drafted_at")), "live": bool(m.get("live")), "picture": bool(png),
                    "who": str(t.get("ticker") or t.get("subject") or "").replace("8k:", "").upper(), "licence": lic,
                    "out": lic == "publishable" and desk.get("decision", "run") in ("lead", "run"), "decision": desk.get("decision"),
                    "originality": ((desk.get("measures") or {}).get("originality") or {}).get("value")})
    return out


def minutes(xs):
    xs = sorted(xs)
    return {"n": len(xs), "median": round(statistics.median(xs), 1), "p90": round(xs[int(0.9 * (len(xs) - 1))], 1)} if xs else {"n": 0}


def summary(s: list[dict[str, Any]]) -> dict[str, Any]:
    out = [x for x in s if x["out"]]
    live = [(x["drafted"] - x["event"]).total_seconds() / 60 for x in out if x["live"] and x["drafted"]]
    dup = sum(1 for i, a in enumerate(out) for b in out[:i]
              if a["who"] and a["who"] == b["who"] and abs(a["event"] - b["event"]) <= timedelta(hours=24) and similar(a["headline"], b["headline"]) >= 0.6)
    return {"verified": len(s), "out": len(out), "original_by_wording": sum(bool(ORIGINAL.search(x["headline"])) for x in out),
            "original_by_own_measure": sum((x["originality"] or 0) >= 60 for x in out) if any(x["originality"] is not None for x in out) else None,
            "with_picture": sum(x["picture"] for x in out), "duplicates": dup, "minutes_to_story_live": minutes(live),
            "sample_for_accuracy": [x["headline"] for x in out[::10]]}


def head_to_head(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> dict[str, Any]:
    pairs, used = [], set()
    for a in (x for x in old if x["out"]):
        best = None
        for j, b in enumerate(new):
            if j in used or not b["out"] or abs(a["event"] - b["event"]) > timedelta(hours=6):
                continue
            same = a["who"] and a["who"] == b["who"]
            sc = similar(a["headline"], b["headline"])
            if (same and sc >= 0.3) or sc >= 0.6:
                best = max(best or (0, j), (sc + (1 if same else 0), j))
        if best:
            used.add(best[1])
            b = new[best[1]]
            timed = a["live"] and b["live"] and a["drafted"] and b["drafted"]  # a backlog read later says nothing about speed
            pairs.append({"old": a["headline"][:90], "new": b["headline"][:90],
                          "new_minus_old_min": round((b["drafted"] - a["drafted"]).total_seconds() / 60, 1) if timed else None})
    d = [p["new_minus_old_min"] for p in pairs if p["new_minus_old_min"] is not None]
    return {"both_told": len(pairs), "both_live": len(d), "new_first": sum(x < 0 for x in d), "old_first": sum(x > 0 for x in d),
            "median_new_minus_old_min": round(statistics.median(d), 1) if d else None,
            "only_old": sum(x["out"] for x in old) - len(pairs), "only_new": sum(x["out"] for x in new) - len(pairs), "pairs": pairs[:40]}


def build(old_db: str | Path, new_db: str | Path, t0: datetime, now: datetime | None = None) -> dict[str, Any]:
    old, new = stories(old_db, t0), stories(new_db, t0)
    now = now or datetime.now(timezone.utc)
    return {"t0": t0.isoformat(), "measured_at": now.isoformat(timespec="seconds"), "hours": round((now - t0).total_seconds() / 3600, 1),
            "old": summary(old), "new": summary(new), "head_to_head": head_to_head(old, new)}
