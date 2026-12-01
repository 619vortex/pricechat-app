"""Predictions retention (owner, 2026-12-01): a player's week, personal bests and achievements, read in Telegram; the weekly board's
best predictors, longest streaks and biggest climbers.

Read-only and display-only. Nothing here writes XP, changes a rule or awards anything that pays:
- achievements are the existing ones (rules.BADGES), worked out with the same events the XP ledger uses (service.events_for), so a
  Telegram player who hasn't linked a Passport sees what they have earned too; a Passport still gets its badges from the ledger as before;
- leaderboard positions are the existing points board (service.leaderboard: points, not XP; the same minimum calls);
- weeks are calendar weeks, Monday to Sunday UTC, as everywhere in Predictions.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.predictions import PredQuestion, PredVote
from app.predictions import rules, service

BADGE_BY_EVENT = {str(b["criteria"]["event_type"]): b for b in rules.BADGES}
MAX_WEEKS = 12  # personal best rank: the last 12 weeks a player took part in


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def achievements(db: Session, voter_key: str) -> list[dict[str, Any]]:
    """The achievements this player has earned, in the order earned: [{key, name, description, day}]."""
    pairs = service._settled_votes(db, voter_key)
    got: dict[str, dict[str, Any]] = {}
    for i, (v, q) in enumerate(pairs):
        for event_type, _ref in service.events_for(db, v, q, pairs[: i + 1]):
            b = BADGE_BY_EVENT.get(event_type)
            if b is not None and b["key"] not in got:
                got[b["key"]] = {"key": b["key"], "name": b["name"], "description": b["description"], "day": q.settle_day.isoformat(),
                                 "question_id": q.id}
    return list(got.values())


def earned_on(db: Session, qs: list[PredQuestion]) -> list[tuple[int | None, str, str]]:
    """Achievements first earned by a vote on these calls: [(tg_user_id, voter_key, badge name)], for the day's results message."""
    ids = {q.id for q in qs}
    keys = {v.voter_key: v.tg_user_id for v in db.scalars(select(PredVote).where(PredVote.question_id.in_(ids), PredVote.status == "counted"))}
    out = []
    for key, tg in keys.items():
        for a in achievements(db, key):
            if a["question_id"] in ids:
                out.append((tg, key, a["name"]))
    return out


def week_of(db: Session, voter_key: str, now: datetime, assets: Any = None) -> dict[str, Any]:
    """This calendar week so far: settled calls right / decided, accuracy, points-board position and the number of players on it."""
    start = monday(now.date())
    right = decided = 0
    for v, q in service._settled_votes(db, voter_key):
        if q.settle_day < start or q.outcome == "tie" or (assets is not None and q.asset not in assets):
            continue
        decided += 1
        right += int(v.option == q.outcome)
    board = service.leaderboard(db, "week", now, limit=10_000, assets=assets)
    pos = next((r["position"] for r in board["rows"] if r["voter_key"] == voter_key), None)
    return {"right": right, "decided": decided, "accuracy": round(right / decided, 4) if decided else None, "position": pos,
            "players": board["players"], "min_calls": board["min_calls"]}


def personal_bests(db: Session, voter_key: str, now: datetime, assets: Any = None) -> dict[str, Any]:
    """Best streak, best week (most points, then accuracy) and best weekly finish (finished weeks only)."""
    pairs = service._settled_votes(db, voter_key)
    _cur, best_streak, _ = service.right_streak(pairs)
    weeks: dict[date, dict[str, int]] = {}
    for v, q in pairs:
        if assets is not None and q.asset not in assets:
            continue
        w = weeks.setdefault(monday(q.settle_day), {"points": 0, "right": 0, "decided": 0})
        if q.outcome == "tie":
            continue
        w["decided"] += 1
        if v.option == q.outcome:  # the same points as the board (service.leaderboard), crowd bonus included
            w["right"] += 1
            w["points"] += rules.POINTS["daily_right"] if q.kind == "daily" else rules.POINTS["weekly_right"]
            share = service.share_for(db, q)
            if share is not None and share < rules.CONTRARIAN_SHARE:
                w["points"] += rules.POINTS["contrarian"]
    best_week = None
    if weeks:
        start, w = max(weeks.items(), key=lambda kv: (kv[1]["points"], kv[1]["right"] / max(1, kv[1]["decided"])))
        best_week = {"week": start.isoformat(), **w}
    this_monday = monday(now.date())
    best_rank = None
    for start in sorted((d for d in weeks if d < this_monday), reverse=True)[:MAX_WEEKS]:
        board = service.leaderboard(db, "week", now, limit=10_000, start=start, end=start + timedelta(days=6), assets=assets)
        pos = next((r["position"] for r in board["rows"] if r["voter_key"] == voter_key), None)
        if pos is not None and (best_rank is None or pos < best_rank["position"]):
            best_rank = {"week": start.isoformat(), "position": pos, "players": board["players"]}
    return {"best_streak": best_streak, "best_week": best_week, "best_rank": best_rank}


def weekly_highlights(db: Session, now: datetime, assets: Any = None) -> dict[str, Any]:
    """For the Sunday board: this week's points board so far, the best accuracy, the longest current streaks and the biggest climbers
    against last week's final board."""
    start = monday(now.date())
    board = service.leaderboard(db, "week", now, limit=10_000, start=start, end=start + timedelta(days=6), assets=assets)
    last = service.leaderboard(db, "week", now, limit=10_000, start=start - timedelta(days=7), end=start - timedelta(days=1), assets=assets)
    before = {r["voter_key"]: r["position"] for r in last["rows"]}
    rows = board["rows"]
    accurate = sorted((r for r in rows if r["decided"] >= board["min_calls"]), key=lambda r: (-r["accuracy"], -r["decided"], r["position"]))
    streaks = []
    for r in rows:
        cur, _best, _ = service.right_streak(service._settled_votes(db, r["voter_key"]))
        if cur >= 3:
            streaks.append((cur, r))
    streaks.sort(key=lambda x: (-x[0], x[1]["position"]))
    climbers = sorted(((before[r["voter_key"]] - r["position"], r) for r in rows if r["voter_key"] in before
                       and before[r["voter_key"]] - r["position"] >= 2), key=lambda x: (-x[0], x[1]["position"]))
    return {"week_start": start.isoformat(), "rows": rows, "players": board["players"], "best_accuracy": accurate[:1],
            "streaks": streaks[:3], "climbers": [(n, r, before[r["voter_key"]]) for n, r in climbers[:3]]}
