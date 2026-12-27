"""Terminal original findings (owner, 2026-11-30: "an original financial intelligence source, not another news aggregator"; approved as an
exception to the freeze). One approval queue (tm_findings) for what Price Chat measured itself, built only from infrastructure that already runs:

- unexplained  a verified Hyperliquid move (the editor's market/anomaly signals, app/terminal/signals) that no story in our feeds explains:
               no item in nd_stories names the asset (or its class, or an official macro release) from an hour before the move to now.
               Worded "no confirmed catalyst identified" (owner), never "nobody knows why".
- anomaly      an isolated or extreme move (signals) that a story does explain: the measurement is ours, the catalyst is credited.
- record       highest/lowest close since a date (signals records and the lane's statistics).
- divergence   two assets that usually move together split; cross: risk-on/off across classes (signals cross).
- flow         funding extremes and streaks, open interest building while price stands still (the Growth detectors Growth keeps out of its
               own drafts), and liquidation imbalance (exchange feeds: NOT cleared, so internal only).
- narrative    clusters of primary announcements: one token listed on several exchanges, a delisting wave, several watched companies filing
               the same 8-K item (signals exchange/filing rows).
- original     the Growth Engine's pending drafts, mirrored read-only (gr_drafts and the X experiment are never changed here).
- radar        Community Radar, internal: rising topics and recurring questions in Price Chat's own groups. Never publishable.

Untouched by design: the AI editor's evaluation (ed_signals is only READ; nothing writes ed_decisions, labels, the benchmark or its matching),
and X (findings publish to the Telegram channel only, after the owner approves each one, and only from licence-cleared data).

Originality score (separate from the editor's labels): of the findings published and older than a day, how many no benchmark desk carried
within 24 hours, plus counts by kind and outcome.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.findings import TmFinding

logger = logging.getLogger(__name__)

KINDS = ("unexplained", "anomaly", "record", "divergence", "cross", "flow", "narrative", "weekly", "original", "radar", "outcome", "research")  # outcome: a settled claim (app/radar/claims, 2026-12-01); research: an answered question (app/radar/research)
# owner, 2026-11-30: recognisable recurring series (a label, an emoji, a running number per series, the same look every time)
SERIES = {"unexplained": ("Unexplained", "🔍"), "record": ("Record Watch", "📈"), "divergence": ("The Split", "↔️"), "cross": ("The Split", "↔️"),
          "flow": ("Crowded Trade", "🧲"), "weekly": ("Week in Numbers", "📊"), "listing": ("Listing Watch", "🏷️"), "filing": ("On File", "📄")}
X_HANDLE = "@pricechat"
GRACE = timedelta(minutes=30)        # a move waits this long for outlets to explain it before it can be called unexplained
LOOKBACK = timedelta(minutes=60)     # stories from this long before the move count as its catalyst
JUDGE_WITHIN = timedelta(hours=3)    # a move is judged once, within this long of the signal
SIGNAL_WINDOW = timedelta(hours=6)
NARRATIVE_WINDOW = timedelta(hours=48)
MAX_AGE = {"weekly": timedelta(hours=36), "unexplained": timedelta(hours=6), "anomaly": timedelta(hours=6), "divergence": timedelta(hours=8), "cross": timedelta(hours=8),
           "record": timedelta(hours=24), "flow": timedelta(hours=48), "narrative": timedelta(hours=48), "original": timedelta(hours=72),
           "outcome": timedelta(hours=72)}
LIQ_MIN_USD = 5_000_000
LIQ_SIDE_SHARE = 0.75
NOT_ADVICE = "Market data, not financial advice."
SIGN = "@thepricechat"

# words that tie a story to an asset (word boundaries, any case); the class words below explain a move of any asset in that class
ALIASES: dict[str, tuple[str, ...]] = {
    "BTC": ("bitcoin", "btc"), "ETH": ("ether", "ethereum", "eth"), "SOL": ("solana", "sol"), "XRP": ("xrp", "ripple"),
    "GOLD": ("gold", "bullion"), "SILVER": ("silver",), "COPPER": ("copper",), "SPX": ("s&p", "s&p 500", "sp500", "wall street", "stocks", "equities"),
    "NVDA": ("nvidia", "nvda"), "TSLA": ("tesla", "tsla"), "AAPL": ("apple", "aapl"), "MSFT": ("microsoft", "msft"), "META": ("meta", "facebook"),
    "GOOGL": ("google", "alphabet", "googl"), "AMZN": ("amazon", "amzn"), "AMD": ("amd",), "COIN": ("coinbase",), "MSTR": ("strategy", "microstrategy", "mstr", "saylor"),
    "WTI": ("oil", "crude", "wti", "opec"), "BRENT": ("oil", "crude", "brent", "opec"), "NATGAS": ("natural gas", "natgas", "lng"),
    "EUR": ("euro", "ecb", "eur"), "JPY": ("yen", "boj", "bank of japan", "jpy"), "GBP": ("pound", "sterling", "bank of england", "gbp"),
}
CLASS_WORDS: dict[str, tuple[str, ...]] = {
    "crypto": ("crypto", "cryptocurrency", "digital assets"), "metals": ("metals", "precious metals"), "equity": ("stocks", "wall street", "nasdaq", "s&p"),
    "energy": ("oil", "energy"), "fx": ("dollar", "currency", "fx", "forex"),
}
MACRO = re.compile(r"\b(fed|federal reserve|fomc|powell|rate (cut|hike|decision)|cpi|inflation|payrolls|jobs report|gdp|tariff|ecb|boj|treasury)\b", re.I)


def _utc(d: datetime | None) -> datetime | None:
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _words(asset: str, name: str = "") -> tuple[str, ...]:
    base = ALIASES.get(asset.upper(), ())
    return tuple(dict.fromkeys(base + ((name.lower(),) if name else ())))


def _hit(text: str, words: tuple[str, ...]) -> str:
    for w in words:
        if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", text, re.I):
            return w
    return ""


# ------------------------------------------------------------------ catalysts (does any story explain this move?)


def catalyst(db: Session, asset: str, name: str, cls: str, start: datetime, end: datetime) -> dict[str, Any] | None:
    """The first story in our feeds from `start` to `end` that names the asset, its class, or is an official macro release. None = no confirmed
    catalyst identified. Deliberately generous: a story only loosely about the asset still counts, so "unexplained" stays conservative."""
    from app.models.newsdesk import NdStory

    words = _words(asset, name)
    cwords = CLASS_WORDS.get(cls, ())
    when = func.coalesce(NdStory.published_at, NdStory.created_at)
    rows = db.scalars(select(NdStory).where(when >= start, when <= end).order_by(when).limit(3000))
    for s in rows:
        text = f"{s.title} {s.summary or ''}"
        why = _hit(text, words) or _hit(text, cwords)
        if not why and (2 if s.tier is None else int(s.tier)) == 0 and MACRO.search(text):  # tier 0 = official (0 is falsy: no `or`)
            why = "official macro release"
        if why:
            return {"title": s.title[:200], "source": s.source, "link": s.link, "at": (_utc(s.published_at) or _utc(s.created_at)).isoformat(), "matched": why}
    return None


# ------------------------------------------------------------------ the queue


def _add(db: Session, key: str, kind: str, headline: str, body: str, *, subject: str = "", facts: dict[str, Any] | None = None,
         sources: list[str] | None = None, origin: str = "", cleared: bool = True, score: float = 0.0, found_at: datetime | None = None,
         status: str = "pending") -> TmFinding | None:
    if db.scalar(select(TmFinding.id).where(TmFinding.key == key[:200])) is not None:
        return None
    row = TmFinding(key=key[:200], kind=kind, subject=subject[:80], headline=headline[:300], body=body, facts=facts or {}, sources=sources or [],
                    origin=origin[:60], cleared=cleared, score=score, status=status if cleared or status != "pending" else "internal",
                    found_at=found_at or utcnow(), note="" if cleared or status != "pending" else "internal: a data source isn't cleared for publication")
    db.add(row)
    db.flush()
    return row


def _pct(v: float) -> str:
    return f"{abs(v):.1f}%".replace(".0%", "%") if abs(v) >= 10 else f"{abs(v):.1f}%"


def _window(w: str) -> str:
    return {"1h": "in an hour", "24h": "in 24 hours"}.get(w, f"in {w}")


def from_signals(db: Session, now: datetime) -> dict[str, int]:
    """Moves, anomalies, records and cross-asset patterns from the editor's signals (read only)."""
    from app.models.benchmark import EdSignal

    out = {"unexplained": 0, "anomaly": 0, "explained": 0, "record": 0, "divergence": 0, "cross": 0}
    rows = db.scalars(select(EdSignal).where(EdSignal.at >= now - SIGNAL_WINDOW, EdSignal.kind.in_(("market", "anomaly", "record", "cross")))
                      .order_by(EdSignal.at))
    for s in rows:
        f = s.facts or {}
        at = _utc(s.at) or now
        key = f"sig:{s.key}"
        if db.scalar(select(TmFinding.id).where(TmFinding.key == key)) is not None:
            continue
        if s.kind in ("market", "anomaly"):
            if now - at < GRACE or now - at > JUDGE_WITHIN:
                continue
            asset, name, cls = str(f.get("asset") or ""), str(f.get("name") or s.title.split(" ")[0]), str(f.get("cls") or "")
            pct, w = float(f.get("pct") or 0.0), str(f.get("window") or "1h")
            verb = "rose" if pct > 0 else "fell"
            cat = catalyst(db, asset, name, cls, at - LOOKBACK, now)
            extra = []
            if f.get("isolated"):
                extra.append("while the rest of its market stayed calm")
            if f.get("extreme"):
                extra.append(f"{float(f.get('ratio') or 0):.1f} times its usual {w} move")
            base_facts = {**f, "signal": s.id, "signal_at": at.isoformat(), "checked_until": now.isoformat()}
            if cat is None:
                head = f"{name} {verb} {_pct(pct)} {_window(w)}: no confirmed catalyst identified"
                body = (f"{name} {verb} {_pct(pct)} {_window(w)} on Hyperliquid{(', ' + ' and '.join(extra)) if extra else ''}. "
                        f"No confirmed catalyst identified in the news we track as of {now:%H:%M} UTC.")
                if _add(db, key, "unexplained", head, body, subject=asset, facts={**base_facts, "catalyst": None}, sources=["hyperliquid"],
                        origin=f"ed_signal:{s.id}", score=70 + min(30, 10 * float(f.get("ratio") or 1)), found_at=now):
                    out["unexplained"] += 1
            elif s.kind == "anomaly":
                head = f"{name} {verb} {_pct(pct)} {_window(w)}" + (f", {extra[0]}" if extra else "")
                body = f"{name} {verb} {_pct(pct)} {_window(w)} on Hyperliquid{(', ' + ' and '.join(extra)) if extra else ''}. Reported around the move: {cat['title']} ({cat['source']})."
                if _add(db, key, "anomaly", head, body, subject=asset, facts={**base_facts, "catalyst": cat}, sources=["hyperliquid"],
                        origin=f"ed_signal:{s.id}", score=55 + min(30, 10 * float(f.get("ratio") or 1)), found_at=now):
                    out["anomaly"] += 1
            else:  # a routine move with a story behind it is news, not a finding: kept for the audit, never shown as pending
                _add(db, key, "anomaly", s.title, "", subject=asset, facts={**base_facts, "catalyst": cat}, sources=["hyperliquid"],
                     origin=f"ed_signal:{s.id}", found_at=now, status="explained")
                out["explained"] += 1
        elif s.kind == "record":
            statement = str(f.get("statement") or s.title)
            if _add(db, key, "record", s.title, statement.rstrip(".") + ".", subject=str(f.get("asset") or ""), facts={**f, "signal": s.id},
                    sources=["hyperliquid"], origin=f"ed_signal:{s.id}", score=60 + min(30, float(f.get("days_back") or 0) / 12), found_at=at):
                out["record"] += 1
        elif s.kind == "cross":
            div = f.get("pattern") == "divergence"
            kind = "divergence" if div else "cross"
            assets = ", ".join(f"{a.get('asset')} {float(a.get('pct') or 0):+.1f}%" for a in (f.get("assets") or [])[:5])
            body = s.title.rstrip(".") + f" ({assets}), on Hyperliquid." if assets else s.title
            if _add(db, key, kind, s.title, body, subject=",".join(str(a.get("asset")) for a in (f.get("assets") or [])[:3]), facts={**f, "signal": s.id},
                    sources=["hyperliquid"], origin=f"ed_signal:{s.id}", score=65 if div else 60, found_at=at):
                out[kind] += 1
    return out


TICKER = re.compile(r"\(([A-Z0-9]{2,10})\)|\b([A-Z][A-Z0-9]{1,9})(?:/USDT|/KRW|-USD|USDT)?\b")
STOP_TICKERS = {"USDT", "USD", "KRW", "USDC", "THE", "AND", "FOR", "NEW", "SEC", "ETF", "API", "UTC", "WILL", "LIST", "DELIST"}


def _tickers(s: Any) -> list[str]:
    f = s.facts or {}
    got = [str(t).upper() for t in (f.get("tickers") or [])]
    if not got:
        for a, b in TICKER.findall(s.title or ""):
            t = (a or b).upper()
            if t not in STOP_TICKERS:
                got.append(t)
    return list(dict.fromkeys(got))[:4]


def narratives(db: Session, now: datetime) -> dict[str, int]:
    """Clusters of primary announcements in the last 48 hours (exchange notices, SEC 8-Ks), from the editor's signals (read only)."""
    from app.models.benchmark import EdSignal

    out = {"multi_listing": 0, "delisting_wave": 0, "filing_theme": 0}
    rows = list(db.scalars(select(EdSignal).where(EdSignal.at >= now - NARRATIVE_WINDOW, EdSignal.kind.in_(("exchange", "filing")))))
    listings: dict[str, list[Any]] = {}
    delist = []
    for s in rows:
        f = s.facts or {}
        typ = str(f.get("type") or "").lower()
        if s.kind == "exchange" and "delist" in (typ + " " + s.title.lower()):
            delist.append(s)
        elif s.kind == "exchange" and ("list" in typ or "listing" in s.title.lower() or s.source in ("coinbase", "hyperliquid")):
            for t in _tickers(s):
                listings.setdefault(t, []).append(s)
    day = now.strftime("%Y%m%d")
    for t, ss in listings.items():
        venues = sorted({str((x.facts or {}).get("exchange") or x.source).title() for x in ss})
        if len(venues) >= 2:
            span = (max(_utc(x.at) for x in ss) - min(_utc(x.at) for x in ss)).total_seconds() / 3600
            head = f"{t} listed by {len(venues)} exchanges within {max(1, round(span))} hours: {', '.join(venues)}"
            body = (f"{t} was announced for trading by {', '.join(venues[:-1])} and {venues[-1]} within {max(1, round(span))} hours, "
                    "according to the exchanges' own announcements.")
            if _add(db, f"nar:list:{t}:{day}", "narrative", head, body, subject=t, facts={"venues": venues, "signals": [x.id for x in ss], "hours": round(span, 1)},
                    sources=["exchange announcements"], origin="ed_signals", score=60 + 8 * len(venues), found_at=now):
                out["multi_listing"] += 1
    dvenues = sorted({str((x.facts or {}).get("exchange") or x.source).title() for x in delist})
    if len(delist) >= 3 and len(dvenues) >= 2:
        toks = list(dict.fromkeys(t for x in delist for t in _tickers(x)))[:8]
        head = f"Delisting wave: {len(delist)} delisting notices from {len(dvenues)} exchanges in 48 hours"
        body = f"{', '.join(dvenues)} announced {len(delist)} delistings in 48 hours" + (f", including {', '.join(toks)}." if toks else ".")
        if _add(db, f"nar:delist:{day}", "narrative", head, body, subject="delistings", facts={"venues": dvenues, "tokens": toks, "signals": [x.id for x in delist]},
                sources=["exchange announcements"], origin="ed_signals", score=60 + 3 * len(delist), found_at=now):
            out["delisting_wave"] += 1
    by_item: dict[str, list[Any]] = {}
    for s in rows:
        if s.kind == "filing":
            for it in ((s.facts or {}).get("items") or []):
                by_item.setdefault(str(it), []).append(s)
    for it, ss in by_item.items():
        names = sorted({str((x.facts or {}).get("name") or (x.facts or {}).get("company")) for x in ss})
        if len(names) >= 3:
            head = f"{len(names)} watched companies filed 8-K item {it} in 48 hours"
            body = f"{', '.join(names[:5])} each filed an 8-K with item {it} with the SEC in the last 48 hours."
            if _add(db, f"nar:8k:{it}:{day}", "narrative", head, body, subject=f"8-K {it}", facts={"companies": names, "signals": [x.id for x in ss]},
                    sources=["SEC EDGAR"], origin="ed_signals", score=58 + 4 * len(names), found_at=now):
                out["filing_theme"] += 1
    return out


def flow(db: Session, now: datetime, *, growth: bool = True) -> dict[str, int]:
    """Flow intelligence: the Growth detectors Growth keeps out of its drafts (funding extremes, funding streaks, OI build-up), run here
    once a day without creating drafts; and liquidation imbalance from the exchange feeds (internal only: not cleared)."""
    out = {"growth_flow": 0, "liq_imbalance": 0}
    if growth:
        try:
            from app.growth import detectors
            from app.growth import sources as gsrc
            from app.growth.drafts import EXCLUDED
            from app.growth.memory import Memory

            found, _errors = detectors.run_all(Memory.from_db(db), None, only=sorted(EXCLUDED))
            for f in found:
                cleared = gsrc.publish_ok(list(f.sources))
                try:
                    body = f.text() if f.templates else f.headline
                except Exception:  # noqa: BLE001 - a template that can't be filled: the headline alone
                    body = f.headline
                if _add(db, f"flow:{f.key}", "flow", f.headline, body, subject=f.subject, facts={"numbers": f.numbers, "calculation": f.calculation,
                        "detector": f.detector, "rarity": f.rarity}, sources=list(f.sources), origin=f"growth:{f.detector}", cleared=cleared,
                        score=50 + 40 * float(f.rarity or 0), found_at=now):
                    out["growth_flow"] += 1
        except Exception as e:  # noqa: BLE001 - one source failing never stops the rest
            logger.info("findings: growth flow detectors: %s", type(e).__name__)
    from app.models.tradingos import TsLiquidation

    if True:  # liquidation imbalance: exchange feeds, not cleared -> internal only
        since_ms = int((now - timedelta(hours=1)).timestamp() * 1000)
        rows = db.execute(select(TsLiquidation.coin, TsLiquidation.side, func.sum(TsLiquidation.usd)).where(TsLiquidation.t >= since_ms)
                          .group_by(TsLiquidation.coin, TsLiquidation.side)).all()
        per: dict[str, dict[str, float]] = {}
        for coin, side, usd in rows:
            per.setdefault(str(coin), {})[str(side)] = float(usd or 0)
        for coin, sides in per.items():
            total = sum(sides.values())
            if total < LIQ_MIN_USD:
                continue
            side, usd = max(sides.items(), key=lambda kv: kv[1])
            if usd / total < LIQ_SIDE_SHARE:
                continue
            head = f"{coin}: {usd / total:.0%} of ${total / 1e6:.1f}M liquidated in the last hour were {side}s"
            if _add(db, f"liq:{coin}:{now:%Y%m%d%H}", "flow", head, head + ".", subject=coin, facts={"sides": sides, "total": total},
                    sources=["liquidations"], origin="liquidations", cleared=False, score=50, found_at=now):
                out["liq_imbalance"] += 1
    return out


def weekly(db: Session, now: datetime) -> int:
    """Week in Numbers (Sundays from 18:00 UTC, once a week): the week's official announcements, counted. Official sources only, so it
    can be published before any market-data rights are confirmed."""
    from app.models.benchmark import EdSignal

    if now.weekday() != 6 or now.hour < 18:
        return 0
    week = now.strftime("%G-W%V")
    since = now - timedelta(days=7)
    sig = list(db.scalars(select(EdSignal).where(EdSignal.at >= since, EdSignal.kind.in_(("exchange", "filing")))))
    if not sig:
        return 0
    listings = [x for x in sig if x.kind == "exchange" and "delist" not in (str((x.facts or {}).get("type") or "") + x.title.lower())]
    delist = [x for x in sig if x.kind == "exchange" and x not in listings]
    filings = [x for x in sig if x.kind == "filing"]
    venues = sorted({str((x.facts or {}).get("exchange") or x.source).title() for x in listings})
    multi = list(db.scalars(select(TmFinding).where(TmFinding.kind == "narrative", TmFinding.found_at >= since, TmFinding.key.like("nar:list:%"))))
    lines = [f"{len(listings)} new listings announced by {len(venues)} exchanges" + (f" ({', '.join(venues[:5])})" if venues else ""),
             f"{len(delist)} delisting notices", f"{len(filings)} SEC 8-K filings from the companies we watch"]
    if multi:
        lines.append("Listed on more than one exchange: " + ", ".join(m.subject for m in multi[:5]))
    head = f"The week in numbers: {len(listings)} listings, {len(delist)} delistings, {len(filings)} 8-K filings"
    body = ". ".join(lines) + ". From the exchanges' and the SEC's own announcements."
    return 1 if _add(db, f"weekly:{week}", "weekly", head, body, subject=week, facts={"listings": len(listings), "delistings": len(delist),
                                                                                       "filings": len(filings), "venues": venues},
                     sources=["exchange announcements", "SEC EDGAR"], origin="ed_signals", score=75, found_at=now) else 0


def originals(db: Session, now: datetime) -> int:
    """The Growth Engine's pending drafts, mirrored read only (the X experiment and gr_drafts are never touched)."""
    from app.growth import sources as gsrc
    from app.models.market_memory import GrDraft

    n = 0
    for d in db.scalars(select(GrDraft).where(GrDraft.status == "pending", GrDraft.created_at >= now - timedelta(hours=72))):
        names = [str(x.get("name") if isinstance(x, dict) else x) for x in (d.sources or [])]
        cleared = gsrc.publish_ok(names)  # the one licence gate: a draft from an unconfirmed source (Hyperliquid) is internal, not pending
        head = str((d.finding or {}).get("headline") or d.text.split("\n")[0])[:300]
        ver = (d.finding or {}).get("verification") or {}
        disc = ver.get("by") == "discovery"
        if disc:  # an originals-discovery draft: the post's own first line is the headline; its fact check and routing travel with it
            head = d.text.split("\n")[0][:300]
        extra = {"discovery": True, "routing": ver.get("routing") or {}, "fact_check_ok": bool((ver.get("fact_check") or {}).get("ok")),
                 "series_name": ver.get("series")} if disc else {}
        if _add(db, f"gr:{d.id}:v{d.version}", "original", head, d.text, subject=str((d.finding or {}).get("subject") or ""),
                facts={"draft": d.id, "calculation": d.calculation, "format": d.format, **extra}, sources=names, origin=f"gr_draft:{d.id}", cleared=cleared,
                score=float(d.score or 0) * 100 if (d.score or 0) <= 1 else float(d.score or 0), found_at=_utc(d.created_at) or now):
            n += 1
    return n


def radar(db: Session, now: datetime) -> int:
    """Community Radar (internal): rising topics and recurring questions in Price Chat's own groups. Never publishable."""
    from app.community import ai_consent
    from app.models.community import CommunityQuestion, CommunityTopic

    if not ai_consent.reuse_on():  # Telegram topics and members' questions leave Community only with COMMUNITY_AI_REUSE=on
        return 0
    n = 0
    day = now.strftime("%Y%m%d")
    for t in db.scalars(select(CommunityTopic).where(CommunityTopic.last_seen_at >= now - timedelta(hours=24), CommunityTopic.count_24h >= 5)
                        .order_by(CommunityTopic.count_24h.desc()).limit(20)):
        prev = int(t.count_prev_24h or 0)
        rising = int(t.count_24h or 0) >= max(5, 2 * prev)
        if not rising:
            continue
        head = f"Rising in the community: {t.name} ({t.count_24h} messages in 24 h, {prev} the day before)"
        if _add(db, f"radar:topic:{t.id}:{day}", "radar", head, t.description or "", subject=t.name, facts={"topic": t.id, "count_24h": t.count_24h,
                "count_prev_24h": prev, "participants": t.participant_count, "keywords": t.keywords[:8]}, sources=["community"], origin="community",
                cleared=False, status="internal", found_at=now):
            n += 1
    for q in db.scalars(select(CommunityQuestion).where(CommunityQuestion.last_asked_at >= now - timedelta(hours=48), CommunityQuestion.ask_count >= 3)
                        .order_by(CommunityQuestion.ask_count.desc()).limit(20)):
        head = f"Asked {q.ask_count} times by {q.asker_count} members: {q.text[:200]}"
        if _add(db, f"radar:q:{q.id}:{day}", "radar", head, "", subject="question", facts={"question": q.id, "asks": q.ask_count, "askers": q.asker_count},
                sources=["community"], origin="community", cleared=False, status="internal", found_at=now):
            n += 1
    return n


def expire(db: Session, now: datetime) -> int:
    n = 0
    for r in db.scalars(select(TmFinding).where(TmFinding.status.in_(("pending",)))):
        if now - (_utc(r.found_at) or now) > MAX_AGE.get(r.kind, timedelta(hours=24)):
            r.status, r.note = "expired", "too old to publish"
            n += 1
    return n


def tick(db: Session, now: datetime | None = None, *, growth_flow: bool | None = None) -> dict[str, Any]:
    """One collection pass (job newsdesk.findings). Growth's flow detectors run once a UTC day (they read daily series)."""
    from app.models.newsdesk import NdSettings

    now = now or utcnow()
    out: dict[str, Any] = {}
    for name, fn in (("signals", from_signals), ("narratives", narratives)):
        try:
            out[name] = fn(db, now)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            out[name] = f"failed: {type(e).__name__}"
            logger.warning("findings: %s failed: %s", name, e)
    if growth_flow is None:
        st = db.get(NdSettings, 1)
        last = ((st.state or {}).get("findings_flow_day") if st is not None else None)
        growth_flow = last != now.date().isoformat() and now.hour >= 1
    for name, fn in (("flow", lambda d, n: flow(d, n, growth=bool(growth_flow))), ("weekly", weekly), ("originals", originals), ("radar", radar)):
        try:
            out[name] = fn(db, now)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            out[name] = f"failed: {type(e).__name__}"
            logger.warning("findings: %s failed: %s", name, e)
    if growth_flow:
        st = db.get(NdSettings, 1)
        if st is not None:
            st.state = {**(st.state or {}), "findings_flow_day": now.date().isoformat()}
    out["expired"] = expire(db, now)
    db.commit()
    logger.info("findings pass: %s", {k: v for k, v in out.items()})
    return out


# ------------------------------------------------------------------ approval and publication


def series_of(r: TmFinding) -> tuple[str, str] | None:
    """(name, emoji) of the recurring series this finding belongs to, or None (Growth originals keep their own families)."""
    if r.kind == "narrative":
        return SERIES["filing"] if r.key.startswith("nar:8k") else SERIES["listing"]
    return SERIES.get(r.kind)


def series_number(db: Session, name: str) -> int:
    """The next number in a series: published ones so far + 1."""
    n = 0
    for f in db.scalars(select(TmFinding.facts).where(TmFinding.status == "published")):
        if (f or {}).get("series") == name:
            n += 1
    return n + 1


def confirmed_sources(settings: Any) -> set[str]:
    """The owner-confirmed sources (CONFIRMED_DATA_SOURCES + Admin › Data Sources confirmations): app.datasources.licence."""
    from app.datasources import licence

    return licence.effective_confirmed(settings)


def rights_missing(r: TmFinding, settings: Any) -> list[str]:
    """The sources behind it without confirmed redistribution rights (owner, 2026-11-30: none may be published until they are). The one
    licence gate (app.datasources.licence, use "publish"): terms cleared AND owner-confirmed, strictest wins; "SEC EDGAR" and "sec_edgar"
    are the same source."""
    from app.datasources import licence

    return licence.rights_missing([str(x) for x in (r.sources or [])], settings)


def _stop(head: str) -> str:
    """The headline with its closing stop. One that introduces a list ("..., profit over the past 12 months:") or ends in its own mark keeps it:
    never "months:."."""
    head = head.strip().rstrip(".")
    return head if head.endswith((":", "?", "!")) else head + "."


def x_text(r: TmFinding, number: int | None = None) -> str:
    """The same finding for X, for the owner to post in the experiment's slots: the series tag first, a follow line last, under 280."""
    ser = series_of(r)
    tag = f"{ser[1]} {ser[0]}{f' #{number}' if number else ''}: " if ser else ""
    follow = f"\n\nFollow {X_HANDLE} for every {ser[0]}." if ser else ""
    body = _stop(r.headline)
    extra = r.body.strip()
    if extra.lower().startswith(r.headline.strip().lower()):
        extra = extra[len(r.headline.strip()):].lstrip(" .:").strip()
    text = tag + body + (f" {extra}" if extra else "") + follow
    if len(text) > 280:
        text = tag + body + follow
    return text[:280]


MOVE_KINDS = ("unexplained", "anomaly", "record", "divergence", "cross")
SPAN_HOURS = {"1h": 3.0, "4h": 8.0, "24h": 24.0, "day": 24.0}


def move_of(r: TmFinding, now: datetime) -> tuple[str, bool | None, datetime, float] | None:
    """The move a finding measured itself, for its V4 chart: (instrument, up, end, hours). A Hyperliquid move ends where the signal fired
    and shows the hours around it; a liquidation flow shows the coin's last 24 hours. None for a finding with no market series."""
    from app.newsdesk import marketlane as ml

    f = r.facts or {}
    asset = str(f.get("asset") or r.subject or "").split(",")[0].strip().upper()
    if asset not in ml.INSTRUMENTS:
        return None
    if r.kind in MOVE_KINDS and f.get("pct") is not None:
        at = datetime.fromisoformat(str(f["signal_at"])) if f.get("signal_at") else now
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        return asset, float(f["pct"]) > 0, min(now, at + timedelta(minutes=15)), SPAN_HOURS.get(str(f.get("window") or "1h"), 6.0)
    if r.kind == "flow" and f.get("sides"):
        return asset, None, now, 24.0
    return None


async def picture(db: Session, r: TmFinding, now: datetime, *, transport: Any = None, reader: Any = None) -> Any:
    """The finding's picture from the News Desk's own pipeline (app/newsdesk/lanepictures): its own measured move as a V4 chart, else a
    licensed photograph of its subject. Findings carry no article, so there is no link preview: nothing means it is held."""
    from app.newsdesk import lanepictures

    move = move_of(r, now)
    title = r.headline or ""
    return await lanepictures.for_story(title, r.body or "", [], "markets" if move else "news", platform="telegram", db=db, now=now,
                                        transport=transport, reader=reader, key=f"finding:{r.id}", move=move)


async def discovery_picture(db: Session, r: TmFinding) -> Any:
    """A discovery original's picture is its own data chart (growth.graphics, the Finding's figures), never a photo or a headline card."""
    from types import SimpleNamespace

    from app.growth import graphics
    from app.models.market_memory import GrDraft

    d = db.get(GrDraft, int((r.facts or {}).get("draft") or 0))
    if d is None or not d.chart:
        return SimpleNamespace(ok=False, why="the draft's chart is missing", image=None, credit="", kind="", meta={}, preview=None)
    try:
        png, meta = graphics.render_graphic(d.chart, "x", d.finding)
    except Exception as e:  # noqa: BLE001 - a chart that can't be drawn honestly is no picture
        return SimpleNamespace(ok=False, why=f"chart: {type(e).__name__}", image=None, credit="", kind="", meta={}, preview=None)
    return SimpleNamespace(ok=True, why="", image=png, credit="Price Chat", kind="chart", meta={"kind": "discovery_chart", **{k: v for k, v in meta.items()
                           if isinstance(v, (str, int, float, bool))}}, preview=None)


def _caption(r: TmFinding) -> tuple[str, str]:
    """The channel post: a bold headline, the finding, where the data comes from, not-advice, @thepricechat."""
    import html

    from app.growth import sources as gsrc

    attrib = []
    for name in r.sources or []:
        src = gsrc.get(str(name))
        attrib.append(src.attribution if src and src.attribution else (f"Source: {name}" if name not in ("community",) else ""))
    attrib_line = " · ".join(dict.fromkeys(a for a in attrib if a))
    head = r.headline.strip().rstrip(".")
    body = r.body.strip()
    if body.lower().startswith(head.lower()):
        body = body[len(head):].lstrip(" .:").strip()
    ser, no = (r.facts or {}).get("series"), (r.facts or {}).get("series_no")
    top = [f"{(series_of(r) or ('', ''))[1]} {str(ser).upper()}{f' #{no}' if no else ''}".strip()] if ser else []
    foot = f"{attrib_line} · {NOT_ADVICE}" if attrib_line else NOT_ADVICE
    plain = "\n\n".join(top + [_stop(head)] + ([body] if body else []) + [foot, SIGN])
    htm = "\n\n".join([html.escape(t) for t in top] + [f"<b>{html.escape(_stop(head))}</b>"] + ([html.escape(body)] if body else []) +
                      [html.escape(foot), SIGN])
    return htm, plain




def recheck(db: Session, r: TmFinding, now: datetime) -> str:
    """Why it can't be published now ("" = it can): too old, or for an unexplained move, a story has explained it since."""
    if now - (_utc(r.found_at) or now) > MAX_AGE.get(r.kind, timedelta(hours=24)):
        return "too old to publish"
    if r.kind == "unexplained":
        f = r.facts or {}
        at = datetime.fromisoformat(str(f.get("signal_at"))) if f.get("signal_at") else (_utc(r.found_at) or now)
        cat = catalyst(db, str(f.get("asset") or r.subject), str(f.get("name") or ""), str(f.get("cls") or ""), _utc(at) - LOOKBACK, now)
        if cat is not None:
            return f"a catalyst has been reported since: {cat['title']} ({cat['source']})"
    return ""


def _owner_who(who: str) -> str:
    return (who or "owner").strip()[:80] or "owner"


async def approve(db: Session, settings: Any, client: Any, finding_id: int, who: str, text: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """The owner approved a finding: re-check it, then post it on the Telegram channel (never X)."""
    from app.members.telegram_missions import channel_handle
    from app.newsdesk import engine
    from app.newsdesk import telegram as tgl

    now = now or utcnow()
    r = db.get(TmFinding, finding_id)
    if r is None:
        return {"ok": False, "why": "not found"}
    if r.status != "pending":
        return {"ok": False, "why": f"not waiting for approval ({r.status})"}
    if not r.cleared:
        return {"ok": False, "why": "a data source behind it isn't cleared for publication"}
    if str(getattr(settings, "terminal_findings_publish", "off")) != "telegram":
        return {"ok": False, "why": "publishing findings is off (TERMINAL_FINDINGS_PUBLISH)"}
    disc = (r.facts or {}).get("discovery") is True
    if disc:  # originals discovery (owner, 2026-12-17): its own routing flag, off by default, and only an eligible, fact-checked draft
        if str(getattr(settings, "originals_price_updates", "off")) != "approved":
            return {"ok": False, "why": "routing discovery originals to Price Updates is off (ORIGINALS_PRICE_UPDATES)"}
        pu = ((r.facts or {}).get("routing") or {}).get("price_updates") or {}
        if not (r.facts or {}).get("fact_check_ok") or not pu.get("eligible"):
            return {"ok": False, "why": "not eligible for Price Updates: " + (", ".join(pu.get("why_not") or []) or "figures not recomputed from source")}
    if (stop := engine.emergency_stop(db)):
        return {"ok": False, "why": stop}
    if (why := recheck(db, r, now)):
        r.status, r.note, r.decided_at, r.decided_by = "expired", why[:500], now, _owner_who(who)
        db.commit()
        return {"ok": False, "why": why}
    if (missing := rights_missing(r, settings)):
        return {"ok": False, "why": f"waiting for confirmed redistribution rights: {', '.join(missing)} (owner, 2026-11-30)"}
    if text and text.strip():
        r.body = text.strip()
    if (ser := series_of(r)) is not None:
        r.facts = {**(r.facts or {}), "series": ser[0], "series_no": series_number(db, ser[0])}
    htm, plain = _caption(r)
    handle = channel_handle(db)
    rights, problem = await tgl.bot_rights(client, handle) if handle else (None, "no announcement channel")
    if rights is None:
        return {"ok": False, "why": problem}
    s = tgl.settings_row(db)
    pic = await (discovery_picture(db, r) if disc else picture(db, r, now))  # owner, 2026-12-04 (mandatory): no image, no publication. Never a headline card (owner, 2026-12-01)
    if not pic.ok:
        return {"ok": False, "why": f"no picture: {pic.why} (owner, 2026-12-04: no image, no publication)"}
    if pic.image and pic.credit:
        line = f"{'Chart' if pic.kind == 'chart' else 'Photo'}: {pic.credit}"
        import html as _h

        htm, plain = f"{htm}\n<i>{_h.escape(line)}</i>", f"{plain}\n{line}"
    message = {"link": f"finding:{r.id}", "title": r.headline, "headline": r.headline, "plain": plain, "html": htm, "source": "Price Chat", "sources": [],
               "fingerprint": f"finding:{r.key}"[:64], "writer": f"finding-{r.kind}", "card": pic.image or None, "preview": pic.preview}
    r.facts = {**(r.facts or {}), "picture": {k: v for k, v in pic.meta.items() if isinstance(v, (str, int, float, bool))}}
    post = await tgl.send(db, s, client, message, handle, rights, now)
    if post is None:
        return {"ok": False, "why": (s.state or {}).get("problem") or "not delivered"}
    r.status, r.message_id, r.decided_at, r.decided_by, r.note = "published", post.message_id, now, _owner_who(who), "approved by the owner"
    db.commit()
    return {"ok": True, "message": post.message_id}


def reject(db: Session, finding_id: int, who: str, reason: str = "", now: datetime | None = None) -> dict[str, Any]:
    r = db.get(TmFinding, finding_id)
    if r is None:
        return {"ok": False, "why": "not found"}
    if r.status not in ("pending", "internal"):
        return {"ok": False, "why": f"already {r.status}"}
    r.status, r.decided_at, r.decided_by, r.note = "rejected", now or utcnow(), _owner_who(who), (reason or "rejected by the owner")[:500]
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ originality score (separate from the editor's evaluation)


def settle_exclusive(db: Session, now: datetime) -> int:
    """A published finding older than a day is exclusive when no benchmark desk carried its subject within 24 h of it (read only)."""
    from app.models.benchmark import TbPost

    n = 0
    for r in db.scalars(select(TmFinding).where(TmFinding.status == "published", TmFinding.exclusive.is_(None))):
        at = _utc(r.decided_at) or _utc(r.found_at) or now
        if now - at < timedelta(hours=24):
            continue
        from app.terminal import benchmark as bench

        if bench.desks_unknown(db, at + timedelta(hours=24)):  # Telegram reads paused: left unsettled, never "exclusive" by default
            continue
        words = _words(r.subject.split(",")[0], "") or tuple(w.lower() for w in re.findall(r"[A-Za-z]{4,}", r.headline)[:3])
        posts = db.scalars(select(TbPost).where(TbPost.posted_at >= at - timedelta(hours=24), TbPost.posted_at <= at + timedelta(hours=24)))
        r.exclusive = not any(_hit(p.headline or p.text or "", words) for p in posts)
        n += 1
    db.commit()
    return n


def originality(db: Session, now: datetime | None = None, days: int = 7) -> dict[str, Any]:
    now = now or utcnow()
    since = now - timedelta(days=days)
    rows = list(db.scalars(select(TmFinding).where(TmFinding.found_at >= since)))
    by: dict[str, dict[str, int]] = {}
    for r in rows:
        by.setdefault(r.kind, {}).setdefault(r.status, 0)
        by[r.kind][r.status] += 1
    pub = [r for r in rows if r.status == "published"]
    settled = [r for r in pub if r.exclusive is not None]
    excl = sum(1 for r in settled if r.exclusive)
    daily: dict[str, dict[str, int]] = {}
    for r in rows:
        d = (_utc(r.found_at) or now).date().isoformat()
        x = daily.setdefault(d, {"found": 0, "published": 0, "exclusive": 0, "unexplained": 0})
        if r.status not in ("explained",):
            x["found"] += 1
        if r.status == "published":
            x["published"] += 1
            x["exclusive"] += int(bool(r.exclusive))
        if r.kind == "unexplained":
            x["unexplained"] += 1
    from app.terminal import benchmark as bench

    until = bench.desks_until(db)
    return {"days": days, "by_kind": by, "published": len(pub), "settled": len(settled), "exclusive": excl,
            "paused": f"{bench.PAUSED}: findings after {until:%d %b %H:%M} UTC stay unsettled" if until else None,
            "score": round(excl / len(settled), 3) if settled else None, "daily": [{"day": k, **v} for k, v in sorted(daily.items(), reverse=True)],
            "note": "Exclusive = no benchmark desk (Watcher.Guru, Whale Alert, Wu Blockchain, Cointelegraph) carried the subject within 24 h. "
                    "Separate from the AI editor's labels, which it never changes."}


def out(r: TmFinding, settings: Any = None) -> dict[str, Any]:
    from app.config.settings import get_settings

    ser = series_of(r)
    missing = rights_missing(r, settings or get_settings())
    from app.social import x_engagement

    s_ = settings or get_settings()
    xv = x_engagement.variants(r, (r.facts or {}).get("series_no"), str(getattr(s_, "x_engagement_test", "off")) == "on")
    return {"series": ser[0] if ser else None, "x_text": xv[0]["text"], "x_variants": xv, "rights_missing": missing,
            "publishable": r.cleared and not missing,"id": r.id, "kind": r.kind, "subject": r.subject, "headline": r.headline, "body": r.body, "facts": r.facts, "sources": r.sources,
            "origin": r.origin, "cleared": r.cleared, "score": round(float(r.score or 0), 1), "status": r.status,
            "found_at": (_utc(r.found_at) or utcnow()).isoformat(), "decided_at": _utc(r.decided_at).isoformat() if r.decided_at else None,
            "decided_by": r.decided_by, "note": r.note, "message_id": r.message_id, "exclusive": r.exclusive, "preview": _caption(r)[1]}


def queue(db: Session, status: str = "pending", kind: str = "", limit: int = 100) -> list[dict[str, Any]]:
    q = select(TmFinding)
    if status:
        q = q.where(TmFinding.status == status)
    if kind:
        q = q.where(TmFinding.kind == kind)
    return [out(r) for r in db.scalars(q.order_by(TmFinding.score.desc(), TmFinding.found_at.desc()).limit(limit))]


# ------------------------------------------------------------------ the owner's daily digest


async def daily_digest(db: Session, settings: Any, now: datetime | None = None) -> bool:
    """Once a day (07:00 UTC): the findings waiting for approval and yesterday's originality, to the owner's Telegram."""
    from app import alerts

    now = now or utcnow()
    if now.hour < 7 or alerts.executive(settings):  # owner, 2026-12-27: the count and top headlines are in the executive report; the queue in Terminal › Findings
        return False
    pend = queue(db, "pending", limit=8)
    o = originality(db, now, 1)
    lines = [f"🧭 Original findings ready for approval: {len(queue(db, 'pending', limit=500))}"]
    for i, f in enumerate(pend, 1):
        lines.append(f"{i}. [{f['kind']}] {f['headline']}")
    if not pend:
        lines.append("None waiting right now.")
    lines.append(f"Last 24 h: {o['published']} published, {o['exclusive']} exclusive of {o['settled']} settled.")
    lines.append("Approve or reject in Terminal › Findings.")
    return await alerts.notify_owner(db, f"findings:digest:{now.date().isoformat()}", "\n".join(lines), settings=settings, now=now,
                                     cooldown=timedelta(hours=20))
