"""Head to head: Terminal against the other financial desks on speed, relevance, originality and accuracy (owner, 2026-12-01: "Build a
competitive intelligence dashboard"). It extends the existing Terminal Benchmark (app/terminal/benchmark: their public posts, matched to
ours) instead of duplicating it, adding what the benchmark did not measure:

- relevance:   the share of each desk's posts with medium or higher value to traders (app/radar/value), and the same for ours;
- speed:       besides our published posts (the benchmark's lead/delay), when the RADAR first had the story, against the desk's post;
- originality: our own stories no desk carried, split into genuine exclusives (value to traders) and stories desks ignored as not market
               news (the out-of-sample replay showed the old "only us" list mixed the two);
- accuracy:    posts each desk deleted or edited after publishing (seen in the public channel), against ours; nothing is inferred about
               why: a deletion is a fact, not a judgement.
Read only. Nothing here posts, quotes or republishes another desk.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.models.radar import RdItem
from app.radar import entities as ent
from app.radar import value


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _pct(a: int, b: int) -> float | None:
    return round(100 * a / b, 1) if b else None


def _radar_first(db: Session, headline: str, at: datetime, cache: list[RdItem]) -> datetime | None:
    """The earliest radar item about the same story within 24 h before the desk's post (same strong subject, similar words)."""
    from app.terminal.edmemory import lexical

    keys = set(ent.strong(ent.entities_of(headline)))
    if not keys:
        return None
    best = None
    for it in cache:
        t = _utc(it.at)
        if t is None or t > at + timedelta(hours=2) or t < at - timedelta(hours=24):
            continue
        if keys & set(it.entities or []) and lexical(ent.without_names(it.title), ent.without_names(headline)) >= 0.25:
            best = t if best is None or t < best else best
    return best


def head_to_head(db: Session, now: datetime, days: int = 7) -> dict[str, Any]:
    from app.terminal import benchmark as bench

    since = now - timedelta(days=days)
    if not bench.reads_on():  # paused (Telegram's terms): the desks' posts are Telegram data and stop at the pause; never shown as current
        ours = bench.published(db, since, now)
        ovals = [value.score(o["titles"][0])["score"] for o in ours]
        return {"days": days, "paused": bench.PAUSED, "desks": [],
                "ours": {"posts": len(ours), "relevant_pct": _pct(sum(1 for v in ovals if v >= 40), len(ovals)),
                         "value_median": round(statistics.median(ovals), 1) if ovals else None},
                "originality": {"exclusives": [], "ignored_by_desks": [], "exclusive_n": 0, "ignored_n": 0},
                "notes": ["Head to head compares the Telegram desks' own posts: paused with the Telegram reads (TELEGRAM_PREVIEW_READS=off). "
                          "Coverage, speed and accuracy against independent outlets are in the Benchmark above."]}
    rows = list(db.scalars(select(TbPost).where(TbPost.posted_at >= since).order_by(TbPost.posted_at)))
    cache = list(db.scalars(select(RdItem).where(RdItem.at >= since - timedelta(days=1), RdItem.kind.in_(("news", "update", "signal")))))
    by: dict[str, list[TbPost]] = defaultdict(list)
    for r in rows:
        by[r.source].append(r)
    desks = []
    for ch, meta in bench.COMPETITORS.items():
        rs = by.get(ch, [])
        vals = [value.score(r.headline)["score"] for r in rs]
        leads = []
        for r in rs:
            first = _radar_first(db, r.headline, _utc(r.posted_at), cache)  # type: ignore[arg-type]
            if first is not None:
                leads.append(round((_utc(r.posted_at) - first).total_seconds() / 60, 1))  # type: ignore[operator]
        desks.append({"channel": ch, "name": meta["name"], "posts": len(rs),
                      "relevant_pct": _pct(sum(1 for v in vals if v >= 40), len(vals)), "value_median": round(statistics.median(vals), 1) if vals else None,
                      "radar_had_it_pct": _pct(len(leads), len(rs)), "radar_lead_median_min": round(statistics.median(leads), 1) if leads else None,
                      "radar_ahead_pct": _pct(sum(1 for x in leads if x > 0), len(leads)),
                      "deleted": sum(1 for r in rs if r.removed_at), "edited": sum(1 for r in rs if (r.features or {}).get("edited")),
                      "corrections_pct": _pct(sum(1 for r in rs if r.removed_at or (r.features or {}).get("edited")), len(rs))})
    ours = bench.published(db, since, now)
    ovals = [value.score(o["titles"][0])["score"] for o in ours]
    only = bench.only_us(ours, rows)
    excl, ignored = [], []
    for o in only:
        t = o["title"]
        v = value.score(t)
        (excl if v["level"] != "low" and "no clear market channel" not in v["reasons"] else ignored).append(
            {"title": t, "at": o["at"], "url": o.get("url"), "value": v["score"], "why": v["reasons"][:2]})
    return {"days": days, "desks": desks,
            "ours": {"posts": len(ours), "relevant_pct": _pct(sum(1 for v in ovals if v >= 40), len(ovals)),
                     "value_median": round(statistics.median(ovals), 1) if ovals else None},
            "originality": {"exclusives": sorted(excl, key=lambda x: -x["value"])[:10], "ignored_by_desks": ignored[:10],
                            "exclusive_n": len(excl), "ignored_n": len(ignored)},
            "notes": ["Relevance uses one value score for every desk and for us (app/radar/value).",
                      "Radar speed compares when Terminal's radar first had the story with the desk's post; publishing speed is the benchmark's lead/delay.",
                      "Deleted and edited posts are counted as seen in the public channel; why is never inferred."]}
