"""Terminal Intelligence Radar, v0 (owner, 2026-12-01): the scanning radar at the bottom of the Terminal.

Read only. It plots what Terminal already knows from the last seven days: News Desk events (and their follow-ups), the AI editor's primary
signals, findings and Community Radar topics. Each item is placed by market sector (the angle) and age (the distance from the centre: the
last hour in the middle, a week at the rim), and sized by its own score.

It also groups items that share a subject (a ticker, an asset, a named theme) across time into *threads*: the first, on-the-fly sketch of
the persistent "developing story" memory proposed in docs/intel-radar/PROPOSAL.md. Nothing here is stored, published or sent to a model,
so the AI editor's evaluation and the X experiment are untouched.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import EdSignal
from app.models.community import CommunityTopic
from app.models.enums import TopicStatus
from app.models.findings import TmFinding
from app.models.newsdesk import NdEvent

SECTORS: list[tuple[str, str]] = [("crypto", "Crypto"), ("stocks", "Stocks"), ("macro", "Macro & rates"), ("commodities", "Commodities"),
                                  ("geo", "Geopolitics"), ("other", "Other")]
RINGS_H = [1, 6, 24, 168]  # ring edges in hours: the last hour, six hours, a day, a week
WINDOW_H = RINGS_H[-1]

# Subject words: a few names that headlines use instead of tickers. Kept small on purpose; tickers in the facts do the heavy lifting.
NAMES: dict[str, str] = {
    "bitcoin": "BTC", "btc": "BTC", "ether": "ETH", "ethereum": "ETH", "eth": "ETH", "solana": "SOL", "xrp": "XRP", "ripple": "XRP",
    "binance": "Binance", "coinbase": "Coinbase", "hyperliquid": "Hyperliquid", "tether": "Tether", "usdt": "Tether", "stablecoin": "Stablecoins",
    "gold": "GOLD", "silver": "SILVER", "oil": "OIL", "crude": "OIL", "brent": "OIL", "opec": "OIL", "copper": "COPPER", "natural gas": "NATGAS",
    "nvidia": "NVDA", "tesla": "TSLA", "apple": "AAPL", "microsoft": "MSFT", "nasdaq": "Nasdaq", "s&p 500": "S&P 500", "dow": "Dow",
    "fed": "Fed", "powell": "Fed", "fomc": "Fed", "ecb": "ECB", "inflation": "Inflation", "cpi": "Inflation", "jobs report": "US jobs",
    "payrolls": "US jobs", "tariff": "Tariffs", "tariffs": "Tariffs", "treasury": "Treasuries", "yields": "Treasuries", "dollar": "USD",
    "china": "China", "russia": "Russia", "ukraine": "Ukraine", "iran": "Iran", "israel": "Israel", "sec": "SEC", "etf": "ETFs",
}
NAME_RE = re.compile(r"(?<![A-Za-z])(" + "|".join(sorted((re.escape(k) for k in NAMES), key=len, reverse=True)) + r")(?![A-Za-z])", re.I)
CASHTAG = re.compile(r"\$([A-Z]{2,6})\b")

SECTOR_OF_SUBJECT: dict[str, str] = {
    "BTC": "crypto", "ETH": "crypto", "SOL": "crypto", "XRP": "crypto", "Binance": "crypto", "Coinbase": "crypto", "Hyperliquid": "crypto",
    "Tether": "crypto", "Stablecoins": "crypto", "GOLD": "commodities", "SILVER": "commodities", "OIL": "commodities", "COPPER": "commodities",
    "NATGAS": "commodities", "NVDA": "stocks", "TSLA": "stocks", "AAPL": "stocks", "MSFT": "stocks", "Nasdaq": "stocks", "S&P 500": "stocks",
    "Dow": "stocks", "Fed": "macro", "ECB": "macro", "Inflation": "macro", "US jobs": "macro", "Treasuries": "macro", "USD": "macro",
    "Tariffs": "macro", "China": "geo", "Russia": "geo", "Ukraine": "geo", "Iran": "geo", "Israel": "geo", "SEC": "stocks", "ETFs": "crypto",
}
CATEGORY_SECTOR = {"crypto": "crypto", "stocks": "stocks", "commodities": "commodities", "economics": "macro", "politics": "geo",
                   "metals": "commodities", "energy": "commodities", "fx": "macro", "rates": "macro", "macro": "macro", "geopolitics": "geo",
                   "etf": "crypto", "flows": "crypto", "hack": "crypto", "liquidations": "crypto", "structure": "crypto", "corporate": "stocks"}

KIND_LABEL = {"story": "News", "update": "Follow-up", "signal": "Primary signal", "finding": "Finding", "community": "Community"}


def _utc(t: datetime | None) -> datetime | None:
    if t is None:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def subjects_of(text: str, facts: dict[str, Any] | None = None) -> list[str]:
    """The subjects an item is about: tickers and assets in its facts first, then names and cashtags in its words."""
    f = facts or {}
    out: list[str] = []
    for k in ("asset", "ticker", "coin", "subject"):
        v = f.get(k)
        if isinstance(v, str) and v.strip():
            out.append(v.strip())
    for k in ("tickers", "assets"):
        for v in f.get(k) or []:
            if isinstance(v, dict):
                v = v.get("asset")
            if isinstance(v, str) and v.strip() and not v.startswith("LIQ:"):
                out.append(v.strip())
    out += [NAMES[m.group(1).lower()] for m in NAME_RE.finditer(text or "")]
    out += CASHTAG.findall(text or "")
    seen: dict[str, str] = {}
    for s in out:
        s = s.removeprefix("xyz:")
        canon = NAMES.get(s.lower()) or (s.upper() if len(s) <= 6 and s.isalpha() else s)
        seen.setdefault(canon.upper(), canon)
    return list(seen.values())[:4]


def sector_of(category: str | None, subjects: list[str], cls: str | None = None) -> str:
    for c in (cls, category):
        if c and c.lower() in CATEGORY_SECTOR:
            return CATEGORY_SECTOR[c.lower()]
    for s in subjects:
        if s in SECTOR_OF_SUBJECT:
            return SECTOR_OF_SUBJECT[s]
    return "other"


def _radius(age_h: float) -> float:
    """0..1 from the centre: each ring is an equal band, so the last hour gets as much room as the whole week's tail."""
    age_h = max(0.0, min(float(WINDOW_H), age_h))
    lo = 0.0
    for i, edge in enumerate(RINGS_H):
        if age_h <= edge:
            frac = (age_h - lo) / (edge - lo) if edge > lo else 0.0
            return round(0.06 + 0.94 * (i + frac) / len(RINGS_H), 4)
        lo = edge
    return 1.0


def _angle(sector: str, key: str) -> float:
    """Degrees, clockwise from north. Each sector owns an equal slice; an item's place inside it is fixed by its key, so a blip never jumps."""
    idx = [s for s, _ in SECTORS].index(sector)
    width = 360.0 / len(SECTORS)
    h = 0
    for ch in key:
        h = (h * 131 + ord(ch)) % 1_000_003
    return round(idx * width + width * (0.12 + 0.76 * (h % 1000) / 1000), 2)


def _item(kind: str, ref: str, title: str, at: datetime | None, now: datetime, weight: float, sector: str, subjects: list[str],
          extra: dict[str, Any] | None = None) -> dict[str, Any] | None:
    at = _utc(at)
    if at is None:
        return None
    age_h = (now - at).total_seconds() / 3600
    if age_h < -0.1 or age_h > WINDOW_H:
        return None
    return {"id": ref, "kind": kind, "title": title[:200], "at": at.isoformat(), "age_h": round(max(0.0, age_h), 2), "sector": sector,
            "subjects": subjects, "weight": round(max(0.05, min(1.0, weight)), 3), "r": _radius(age_h), "angle": _angle(sector, ref), **(extra or {})}


def collect(db: Session, now: datetime) -> list[dict[str, Any]]:
    since = now - timedelta(hours=WINDOW_H)
    items: list[dict[str, Any] | None] = []
    for ev in db.scalars(select(NdEvent).where(NdEvent.first_seen >= since, NdEvent.status.in_(("released", "candidate", "missed")))
                         .order_by(NdEvent.first_seen.desc()).limit(400)):
        subj = subjects_of(f"{ev.headline} {ev.title}", ev.facts)
        kind = "update" if ev.kind == "update" or ev.parent_id else "story"
        items.append(_item(kind, f"event:{ev.id}", ev.headline or ev.title, ev.first_seen, now, (ev.virality or 0) / 100,
                           sector_of(ev.topic if ev.topic in CATEGORY_SECTOR else ev.category, subj), subj,
                           {"status": ev.status, "parent": f"event:{ev.parent_id}" if ev.parent_id else None, "lane": ev.kind}))
    for s in db.scalars(select(EdSignal).where(EdSignal.at >= since).order_by(EdSignal.at.desc()).limit(400)):
        f = s.facts or {}
        subj = subjects_of(s.title, f)
        sector = "stocks" if s.kind == "filing" else "crypto" if s.kind == "exchange" else sector_of(None, subj, f.get("cls"))
        weight = 0.55 if s.kind in ("filing", "exchange") else min(1.0, 0.35 + abs(float(f.get("ratio") or 0)) / 6)
        items.append(_item("signal", f"signal:{s.id}", s.title, s.at, now, weight, sector, subj, {"lane": s.kind, "url": s.url}))
    for fd in db.scalars(select(TmFinding).where(TmFinding.found_at >= since, TmFinding.status != "rejected")
                         .order_by(TmFinding.found_at.desc()).limit(200)):
        subj = subjects_of(f"{fd.subject} {fd.headline}", {"subject": fd.subject, **(fd.facts or {})})
        items.append(_item("finding", f"finding:{fd.id}", fd.headline, fd.found_at, now, (fd.score or 0) / 100 if fd.score > 1 else fd.score or 0.4,
                           sector_of((fd.facts or {}).get("cls"), subj), subj, {"lane": fd.kind, "status": fd.status}))
    for t in db.scalars(select(CommunityTopic).where(CommunityTopic.last_seen_at >= since, CommunityTopic.canonical_id.is_(None),
                                                     CommunityTopic.status == TopicStatus.ACTIVE).order_by(CommunityTopic.last_seen_at.desc()).limit(60)):
        subj = subjects_of(f"{t.name} {' '.join(t.keywords or [])}")
        items.append(_item("community", f"community:{t.id}", t.name, t.last_seen_at, now, max(t.importance or 0, 0.2),
                           sector_of(None, subj), subj, {"lane": str(t.trend), "count_24h": t.count_24h}))
    return [i for i in items if i]


def threads(items: list[dict[str, Any]], now: datetime, top: int = 8) -> list[dict[str, Any]]:
    """Subjects seen again and again: at least three items, or two kinds of item, spread over at least two hours. Ranked by how many
    kinds of evidence agree (news + a primary signal + a finding beats ten headlines), then by recent pace."""
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        for s in it["subjects"]:
            by[s].append(it)
    out = []
    for subj, its in by.items():
        kinds = {i["kind"] for i in its}
        ages = [i["age_h"] for i in its]
        span = max(ages) - min(ages)
        if span < 2 or (len(its) < 3 and len(kinds) < 2):
            continue
        last24 = sum(1 for a in ages if a <= 24)
        prev = sum(1 for a in ages if 24 < a <= 72) / 2  # per-day pace over the two days before
        pace = "accelerating" if last24 >= 2 and last24 > 1.5 * max(prev, 0.5) else "fading" if last24 == 0 else "steady"
        state = "developing" if min(ages) <= 6 and span >= 6 else "emerging" if max(ages) <= 24 else "ongoing"
        score = len(kinds) * 2 + math.log1p(len(its)) + (1.5 if pace == "accelerating" else 0) - (1 if pace == "fading" else 0)
        sectors = defaultdict(int)
        for i in its:
            sectors[i["sector"]] += 1
        ordered = sorted(its, key=lambda i: i["age_h"])
        out.append({"subject": subj, "count": len(its), "kinds": sorted(kinds), "first_h": round(max(ages), 1), "last_h": round(min(ages), 1),
                    "span_h": round(span, 1), "pace": pace, "state": state, "score": round(score, 2), "sector": max(sectors, key=sectors.__getitem__),
                    "latest": ordered[0]["title"], "ids": [i["id"] for i in ordered[:24]]})
    out.sort(key=lambda t: (-t["score"], t["last_h"]))
    return out[:top]


def view(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """From the radar's memory (app/radar, R1) once it holds the week; the on-the-fly preview until then."""
    now = _utc(now) or datetime.now(timezone.utc)
    from app.radar import view as memory

    if memory.has_memory(db, now, 24):
        return memory.memory_view(db, now)
    items = collect(db, now)
    items.sort(key=lambda i: i["age_h"])
    th = threads(items, now)
    on_thread = {i for t in th for i in t["ids"]}
    for it in items:
        it["thread"] = it["id"] in on_thread
    counts: dict[str, int] = defaultdict(int)
    for it in items:
        counts[it["kind"]] += 1
    return {"now": now.isoformat(), "window_h": WINDOW_H, "rings_h": RINGS_H, "sectors": [{"key": k, "label": v} for k, v in SECTORS],
            "kinds": KIND_LABEL, "blips": items[:300], "total": len(items), "counts": dict(counts), "threads": th,
            "last_hour": sum(1 for i in items if i["age_h"] <= 1), "mode": "v0"}
