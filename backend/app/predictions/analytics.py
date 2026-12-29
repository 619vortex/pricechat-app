"""Predictions analytics for Admin (2026-11-29, owner: "daily unique players and returning players; participation by asset and platform;
Telegram-to-Passport conversions; voting activity and retention over time").

Read-only, from the votes table. Definitions (shown in Admin next to the numbers):
- a player is a person: a Passport (member) when the vote belongs to one, else the Telegram account, so a linked person counts once;
- only counted votes (a vote that lost to an earlier one when two identities merged is "duplicate" and left out);
- a player's day is the UTC day of their first vote on a call (voted_at); changing a call later doesn't add a day;
- new on a day = their first vote ever was that day; returning = they had voted on an earlier day;
- a Telegram player converted when their Telegram account is linked to a Passport (pred_tg_users.note "linked:<member>"), dated by
  the link (linked_identities.verified_at);
- retention: of the players whose first day is D, the share who voted again on D+1 (1-day), within D+1..D+7 (7-day), within D+1..D+30
  (30-day), and in the last 7 days; a cohort counts towards a figure only once that many days have passed. The summary is weighted by
  cohort size over the cohorts that are due.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.members import LinkedIdentity
from app.models.predictions import PredQuestion, PredTgUser, PredVote


def _who(member_id: int | None, tg_user_id: int | None, voter_key: str) -> str:
    if member_id:
        return f"m:{member_id}"
    if tg_user_id:
        return f"t:{tg_user_id}"
    return voter_key


def _day(t: datetime | None) -> date | None:
    return t.date() if t is not None else None


def compute(db: Session, now: datetime, days: int = 30) -> dict[str, Any]:
    start = now.date() - timedelta(days=days - 1)
    rows = db.execute(select(PredVote.member_id, PredVote.tg_user_id, PredVote.voter_key, PredVote.via, PredVote.voted_at, PredVote.changes,
                             PredQuestion.asset, PredQuestion.kind)
                      .join(PredQuestion, PredQuestion.id == PredVote.question_id)
                      .where(PredVote.status == "counted")).all()
    first_day: dict[str, date] = {}
    days_of: dict[str, set[date]] = defaultdict(set)
    tg_players: set[str] = set()
    tg_ids_by_player: dict[str, int] = {}
    for m, tg, key, via, at, _ch, _asset, _kind in rows:
        d = _day(at)
        if d is None:
            continue
        p = _who(m, tg, key)
        days_of[p].add(d)
        first_day[p] = min(first_day.get(p, d), d)
        if via == "telegram" or tg:
            tg_players.add(p)
            if tg:
                tg_ids_by_player[p] = int(tg)

    # --- daily: unique, new, returning, votes, by platform ---------------------------------------------------------------------------
    span = [start + timedelta(days=i) for i in range(days)]
    daily = {d: {"day": d.isoformat(), "players": set(), "votes": 0, "changes": 0, "telegram": 0, "web": 0} for d in span}
    by_asset: dict[str, dict[str, Any]] = defaultdict(lambda: {"votes": 0, "players": set(), "telegram": 0, "web": 0})
    by_platform: dict[str, dict[str, Any]] = defaultdict(lambda: {"votes": 0, "players": set()})
    for m, tg, key, via, at, changes, asset, kind in rows:
        d = _day(at)
        if d is None or d < start or d > now.date():
            continue
        p = _who(m, tg, key)
        row = daily[d]
        row["players"].add(p)
        row["votes"] += 1
        row["changes"] += int(changes or 0)
        row[via if via in ("telegram", "web") else "web"] += 1
        a = by_asset[f"{asset}" + ("" if kind == "daily" else " (weekly)")]
        a["votes"] += 1
        a["players"].add(p)
        a[via if via in ("telegram", "web") else "web"] += 1
        by_platform[via]["votes"] += 1
        by_platform[via]["players"].add(p)
    out_daily = []
    for d in span:
        r = daily[d]
        new = sum(1 for p in r["players"] if first_day.get(p) == d)
        out_daily.append({"day": r["day"], "players": len(r["players"]), "new": new, "returning": len(r["players"]) - new,
                          "votes": r["votes"], "changes": r["changes"], "telegram": r["telegram"], "web": r["web"]})

    # --- conversions ------------------------------------------------------------------------------------------------------------------
    linked_tg = {int(u.tg_user_id): u.note.split(":", 1)[1] for u in db.scalars(select(PredTgUser).where(PredTgUser.note.like("linked:%")))}
    link_day: dict[int, date] = {}
    if linked_tg:
        for pid, at in db.execute(select(LinkedIdentity.platform_user_id, LinkedIdentity.verified_at)
                                  .where(LinkedIdentity.platform == "telegram")):
            try:
                tid = int(pid)
            except (TypeError, ValueError):
                continue
            if tid in linked_tg and at is not None:
                link_day[tid] = at.date()
    tg_people = {tg_ids_by_player.get(p) for p in tg_players} - {None}
    converted = [t for t in tg_people if t in linked_tg]
    conv_daily = defaultdict(int)
    for t in converted:
        if t in link_day and start <= link_day[t] <= now.date():
            conv_daily[link_day[t]] += 1
    conversions = {"telegram_players": len(tg_people), "linked": len(converted),
                   "rate": round(len(converted) / len(tg_people), 4) if tg_people else None,
                   "daily": [{"day": d.isoformat(), "linked": conv_daily.get(d, 0)} for d in span]}

    # --- retention by first-day cohort --------------------------------------------------------------------------------------------
    cohorts: dict[date, list[str]] = defaultdict(list)
    for p, d in first_day.items():
        if start <= d <= now.date():
            cohorts[d].append(p)
    last7 = {now.date() - timedelta(days=i) for i in range(7)}
    retention = []
    for d in span:
        members = cohorts.get(d, [])
        n = len(members)
        d1_due = d + timedelta(days=1) <= now.date()
        w_due = d + timedelta(days=7) <= now.date()
        d1 = sum(1 for p in members if d + timedelta(days=1) in days_of[p])
        w = sum(1 for p in members if any(d + timedelta(days=k) in days_of[p] for k in range(1, 8)))
        m30 = sum(1 for p in members if any(d + timedelta(days=k) in days_of[p] for k in range(1, 31)))
        m_due = d + timedelta(days=30) <= now.date()
        act = sum(1 for p in members if days_of[p] & last7 and max(days_of[p]) > d)
        retention.append({"cohort": d.isoformat(), "size": n,
                          "d1": round(d1 / n, 4) if n and d1_due else None,
                          "week": round(w / n, 4) if n and w_due else None,
                          "week_partial": round(w / n, 4) if n and not w_due else None,  # still inside its first week
                          "d7": round(w / n, 4) if n and w_due else None,
                          "d30": round(m30 / n, 4) if n and m_due else None,
                          "d30_partial": round(m30 / n, 4) if n and not m_due else None,
                          "_counts": (n, d1 if d1_due else None, w if w_due else None, m30 if m_due else None),
                          "active_last_7": round(act / n, 4) if n else None})

    summary: dict[str, Any] = {}
    for k, idx in (("d1", 1), ("d7", 2), ("d30", 3)):
        due = [r["_counts"] for r in retention if r["_counts"][idx] is not None and r["_counts"][0]]
        size = sum(c[0] for c in due)
        summary[k] = round(sum(c[idx] for c in due) / size, 4) if size else None
        summary[f"{k}_players"] = size
    for r in retention:
        r.pop("_counts", None)
    total_players = {p for p, ds in days_of.items() if any(start <= d <= now.date() for d in ds)}
    return {
        "window": {"start": start.isoformat(), "end": now.date().isoformat(), "days": days},
        "totals": {"players": len(total_players), "votes": sum(r["votes"] for r in out_daily),
                   "new": sum(r["new"] for r in out_daily),
                   "returning_players": sum(1 for p in total_players if len([d for d in days_of[p]]) > 1),
                   "today": out_daily[-1] if out_daily else None},
        "daily": out_daily,
        "by_asset": sorted(({"asset": k, "votes": v["votes"], "players": len(v["players"]), "telegram": v["telegram"], "web": v["web"]}
                            for k, v in by_asset.items()), key=lambda r: -r["votes"]),
        "by_platform": sorted(({"platform": k, "votes": v["votes"], "players": len(v["players"])} for k, v in by_platform.items()),
                              key=lambda r: -r["votes"]),
        "conversions": conversions,
        "retention": retention,
        "retention_summary": summary,
        "definitions": __doc__.split("Definitions (shown in Admin next to the numbers):", 1)[1].strip(),
    }
