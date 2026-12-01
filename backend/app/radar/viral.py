"""R6 of the Intelligence Radar: the Viral Radar (owner, 2026-12-01).

Find viral and rapidly accelerating price-related posts on X (crypto, stocks, commodities, macro), including from small accounts, and rank
them by engagement velocity, relative account performance, financial relevance, originality and discussion activity. The owner's PC
extracts the story and the checkable claims; Terminal verifies claims only against on-the-record sources, connects posts to narratives,
and prepares original news drafts with attribution. Verified news, opinions, predictions and rumours are kept apart. Virality never
establishes accuracy: an unconfirmed post stays "unverified" however far it spreads.

Where posts come from (shadow, owner 2026-12-01: "Estimate API costs and coverage before expanding reads"):
- free: X posts Terminal already reads and stores (the X Intelligence watchlist in tt_signals, ingested posts in social_posts);
- discovery (VIRAL_RADAR_READS=on, off by default): topical searches across the four sectors with author follower counts, plus same-day
  re-reads of the leading posts for their velocity; capped by VIRAL_RADAR_DAILY_USD, the account's X budget and the posting reserve
  (app/terminal/xintel.protect_posting) like every other paid read.
Never publishes; drafts are internal. Never writes the AI editor's tables or touches the X experiment.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.radar import RdEarly, RdItem, RdNarrative, RdThread, RdViral
from app.radar import entities as ent
from app.radar import pc

WINDOW = timedelta(hours=48)
KEEP = timedelta(days=30)
SMALL = 10_000  # followers: a small account
DRAFT_MIN = 55.0
PC_MIN = 45.0
PC_PER_TICK = 3
MAX_SNAPSHOTS = 24
SECTORS = ("crypto", "stocks", "commodities", "macro")
# discovery queries: one sector per pass, price talk, originals only (no retweets or replies), English
QUERIES = {
    "crypto": "(bitcoin OR $BTC OR ethereum OR $ETH OR solana OR $SOL OR crypto) (price OR pump OR dump OR breakout OR liquidated OR ETF) -is:retweet -is:reply lang:en",
    "stocks": "($SPY OR $QQQ OR $NVDA OR $TSLA OR stocks OR nasdaq OR earnings) (price OR surge OR plunge OR guidance OR beat OR miss) -is:retweet -is:reply lang:en",
    "commodities": "(gold OR silver OR oil OR crude OR brent OR copper OR $GLD) (price OR record OR surge OR plunge OR supply) -is:retweet -is:reply lang:en",
    "macro": "(fed OR powell OR CPI OR inflation OR yields OR treasury OR tariffs OR dollar) (rates OR cut OR hike OR surprise OR markets) -is:retweet -is:reply lang:en",
}
FIN_WORDS = re.compile(r"\b(price|prices|rall(y|ies)|crash\w*|pump\w*|dump\w*|surge\w*|plunge\w*|breakout|liquidat\w*|earnings|guidance|rate cut|rate hike|"
                       r"inflation|cpi|yields?|etf|record high|all-time high|ath|market cap|short squeeze|bull\w*|bear\w*|\d+(\.\d+)?%|\$\d)", re.I)
PREDICT = re.compile(r"\b(will (hit|reach|go|break|rally|crash|dump|pump|explode|flip)|going to|gonna|to (hit|reach) \$?\d|price target|"
                     r"by (end of )?20\d\d|expect\w*|predict\w*|forecast\w*|incoming|imminent)\b", re.I)
OPINION = re.compile(r"\b(i think|imo|imho|in my (view|opinion)|i believe|feels like|looks like|should|bullish|bearish|my take|unpopular opinion|thread)\b", re.I)
RUMOUR = re.compile(r"^\s*hearing\b|\b(rumou?r\w*|reportedly|unconfirmed|hearing that|i'?m hearing|sources say|allegedly|leak\w*|insiders?|word is|apparently)\b|\?", re.I)
# a small account's own work: figures, charts, on-chain data, flows, a thread of analysis (owner: "valuable research and observations")
RESEARCH = re.compile(r"\b(chart|data|on-?chain|flows?|wallets?|addresses|filings?|13f|order ?book|open interest|funding|basis|spread|ratio|"
                      r"backtest|model|analysis|thread)\b|\d+(\.\d+)?%|\$\d[\d,.]*[kmb]?\b", re.I)
DENIAL = re.compile(r"\b(denies|denied|false|fake|not true|debunk\w*|retract\w*)\b", re.I)
URL = re.compile(r"(https?://|www\.)\S*", re.I)


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def engagement(m: dict[str, Any]) -> float:
    return float(m.get("like_count", 0)) + 2 * float(m.get("retweet_count", 0)) + float(m.get("reply_count", 0)) + 2 * float(m.get("quote_count", 0))


# ------------------------------------------------------------------ collecting (free: posts Terminal already reads)

def _snap(v: RdViral, at: datetime, m: dict[str, Any]) -> bool:
    row = [at.isoformat(), int(m.get("like_count", 0)), int(m.get("retweet_count", 0)), int(m.get("reply_count", 0)), int(m.get("quote_count", 0)),
           int(m.get("impression_count", 0) or 0)]
    snaps = list(v.snapshots or [])
    if snaps and snaps[-1][1:5] == row[1:5]:
        return False
    if snaps and sum(row[1:5]) < sum(snaps[-1][1:5]):
        # a stale copy (the watchlist signal keeps the counts from when it was first read; production 2026-12-01: CENTCOM 167 -> 9,462 -> 167
        # likes made the post look dead). Engagement only grows, so a lower reading is never newer
        return False
    v.snapshots = (snaps + [row])[-MAX_SNAPSHOTS:]
    return True


def upsert(db: Session, now: datetime, *, post_id: str, handle: str, text: str, url: str, posted_at: datetime | None, metrics: dict[str, Any],
           source: str, followers: int | None = None, tier: str = "", quoted: str | None = None, author_id: str | None = None) -> RdViral:
    v = db.scalar(select(RdViral).where(RdViral.post_id == post_id))
    if v is None:
        keys = ent.entities_of(text)
        v = RdViral(post_id=post_id, handle=handle[:64], author_id=author_id, text=URL.sub("", text).strip()[:300], url=url[:300], posted_at=posted_at or now,
                    first_seen=now, last_seen=now, source=source, tier=tier, sector=_sector(keys, text), entities=keys,
                    cashtags=sorted(set(re.findall(r"\$([A-Z]{2,6})\b", text)))[:8], quoted_id=quoted, snapshots=[], scores={}, score=0.0,
                    kind="unclassified", claims=[], verification={"status": "pending"}, draft={}, followers=followers)
        db.add(v)
        db.flush()
    v.last_seen = now
    if followers is not None:
        v.followers = followers
    _snap(v, now, metrics)
    return v


def _sector(keys: list[str], text: str) -> str:
    s = ent.sector_of(keys)
    return {"geo": "macro", "other": "macro" if re.search(r"\b(fed|cpi|inflation|yields?|rates?)\b", text, re.I) else "crypto" if "$" in text else "other"}.get(s, s)


def collect(db: Session, now: datetime) -> dict[str, int]:
    from app.models.social import SocialPost
    from app.models.trending import TtSignal

    n = Counter()
    for sg in db.scalars(select(TtSignal).where(TtSignal.source == "x_accounts", TtSignal.last_seen >= now - WINDOW)):
        x = sg.extra or {}
        if not x.get("post_id"):
            continue
        upsert(db, now, post_id=str(x["post_id"]), handle=str(x.get("handle") or ""), text=sg.title, url=sg.url, posted_at=_utc(sg.published_at),
               metrics=x.get("metrics") or {}, source="watchlist", tier=str(x.get("tier") or ""), quoted=x.get("quoted"))
        n["watchlist"] += 1
    try:
        from app.models.enums import Platform

        rows = db.scalars(select(SocialPost).where(SocialPost.platform == Platform.X, SocialPost.is_own.is_(False), SocialPost.posted_at >= now - WINDOW))
        for p in rows:
            if not p.external_id or not p.text:
                continue
            upsert(db, now, post_id=str(p.external_id), handle=str(p.author_handle or ""), text=p.text, url=p.url or f"https://x.com/i/status/{p.external_id}",
                   posted_at=_utc(p.posted_at), metrics=p.metrics or {}, source="social")
            n["social"] += 1
    except Exception:  # noqa: BLE001 - the social tables are optional for the radar
        db.rollback()
    db.commit()
    return dict(n)


# ------------------------------------------------------------------ ranking

def velocity(v: RdViral, now: datetime) -> tuple[float, float | None]:
    """(engagement per hour now, the rate before that) from snapshots; with one snapshot, since posting."""
    snaps = v.snapshots or []
    def eng(r: list[Any]) -> float:
        return r[1] + 2 * r[2] + r[3] + 2 * r[4]
    if len(snaps) >= 2:
        (t1, *_), (t2, *_) = snaps[-2], snaps[-1]
        dt = (datetime.fromisoformat(t2) - datetime.fromisoformat(t1)).total_seconds() / 3600
        if dt >= 1 / 6:
            cur = max(0.0, (eng(snaps[-1]) - eng(snaps[-2])) / dt)
            prev = None
            if len(snaps) >= 3:
                dt0 = (datetime.fromisoformat(t1) - datetime.fromisoformat(snaps[-3][0])).total_seconds() / 3600
                prev = max(0.0, (eng(snaps[-2]) - eng(snaps[-3])) / dt0) if dt0 > 0 else None
            return cur, prev
    age = max(0.5, (now - _utc(v.posted_at)).total_seconds() / 3600)  # type: ignore[operator]
    return (eng(snaps[-1]) / age if snaps else 0.0), None


def relevance(v: RdViral) -> float:
    strong = ent.strong(v.entities or [])
    score = 0.35 * min(1, len(strong)) + 0.25 * min(1, len(v.cashtags or [])) + 0.4 * min(1, len(FIN_WORDS.findall(v.text)) / 2)
    return round(min(1.0, score), 3)


def classify(text: str, tier: str = "") -> str:
    if RUMOUR.search(text):
        return "rumour"
    if PREDICT.search(text):
        return "prediction"
    if OPINION.search(text):
        return "opinion"
    return "news"


def rank(db: Session, now: datetime) -> dict[str, int]:
    from app.terminal.edmemory import lexical

    rows = list(db.scalars(select(RdViral).where(RdViral.last_seen >= now - WINDOW)))
    by_author: dict[str, list[float]] = defaultdict(list)
    for v in rows:
        if v.snapshots:
            s = v.snapshots[-1]
            by_author[v.handle.lower()].append(s[1] + 2 * s[2] + s[3] + 2 * s[4])
    earlier = sorted(rows, key=lambda v: _utc(v.posted_at))  # type: ignore[arg-type,return-value]
    for v in rows:
        if not v.snapshots:
            continue
        s = v.snapshots[-1]
        eng = s[1] + 2 * s[2] + s[3] + 2 * s[4]
        vel, prev = velocity(v, now)
        accel = (vel / prev) if prev else None
        if v.followers:
            rel = (eng + 1) / (v.followers / 100 + 10)  # engagement per 100 followers, softened for tiny accounts
        else:
            past = [x for x in by_author[v.handle.lower()] if x != eng]
            rel = (eng + 1) / ((statistics.median(past) if len(past) >= 3 else 50) + 1)
        relv = relevance(v)
        dup = next((o for o in earlier if o.id != v.id and _utc(o.posted_at) < _utc(v.posted_at) and o.handle.lower() != v.handle.lower()  # type: ignore[operator]
                    and lexical(o.text, v.text) >= 0.8), None)
        orig = 0.3 if dup else 0.6 if v.quoted_id else 1.0
        disc = min(1.0, (s[3] + s[4]) / (eng + 1) * 3)
        vnorm = min(1.0, math.log1p(vel) / math.log1p(2000))
        rnorm = min(1.0, math.log1p(rel) / math.log1p(50))
        score = 100 * (0.35 * vnorm + 0.20 * rnorm + 0.20 * relv + 0.10 * orig + 0.15 * disc)
        if relv < 0.3:
            score *= 0.3  # not about prices: never ranks high, however viral
        small = bool(v.followers is not None and v.followers < SMALL)
        research = small and orig == 1.0 and relv >= 0.5 and len(v.text) >= 80 and bool(RESEARCH.search(v.text)) and rel >= 2
        v.scores = {"velocity_per_h": round(vel, 1), "research": research, "acceleration": round(accel, 2) if accel else None, "relative": round(rel, 2), "relevance": relv,
                    "originality": orig, "copy_of": dup.post_id if dup else None, "discussion": round(disc, 3), "engagement": eng,
                    "small_account": bool(v.followers is not None and v.followers < SMALL), "accelerating": bool(accel and accel >= 1.5)}
        v.score = round(score, 1)
        if v.kind == "unclassified" or not v.story:
            v.kind = classify(v.text, v.tier)
    db.commit()
    return {"ranked": len(rows)}


# ------------------------------------------------------------------ the PC: story and claims; verification; narratives; drafts

VIRAL_SYSTEM = ("You read one post from X about markets. Say in one neutral sentence what it reports or argues (the story), what kind of post it "
                "is, and list up to four claims in it that could be checked against news sources. kind: news (reports an event as fact), opinion "
                "(the author's view), prediction (what will happen), rumour (unconfirmed, hearsay, 'reportedly', 'hearing that'). Never add facts "
                "that aren't in the post, and never say whether a claim is true: the post's popularity is not evidence. Answer in JSON.")
VIRAL_SCHEMA: dict[str, Any] = {"type": "object", "additionalProperties": False, "required": ["story", "kind", "claims"],
                                "properties": {"story": {"type": "string", "maxLength": 240},
                                               "kind": {"type": "string", "enum": ["news", "opinion", "prediction", "rumour"]},
                                               "claims": {"type": "array", "maxItems": 4, "items": {"type": "string", "maxLength": 160}}}}


def validate(output: dict[str, Any]) -> dict[str, Any]:
    """app.radar.pc.validate for a viral post's reading."""
    kind = output.get("kind")
    if kind not in ("news", "opinion", "prediction", "rumour"):
        raise ValueError("kind must be news | opinion | prediction | rumour")
    story = URL.sub("", str(output.get("story") or "")).strip()[:240]
    if not story:
        raise ValueError("a story is needed")
    claims = [URL.sub("", str(c)).strip()[:160] for c in (output.get("claims") or []) if str(c).strip()][:4]
    return {"story": story, "kind": kind, "claims": claims, "viral": True}


def think(db: Session, now: datetime, settings: Any) -> dict[str, int]:
    applied = asked = 0
    for v in db.scalars(select(RdViral).where(RdViral.pc_job.isnot(None))):
        how, out = pc.answer(db, v.pc_job)
        if how == "pending":
            continue
        v.pc_job = None
        if how == "pc" and isinstance(out, dict) and out.get("story"):
            v.story, v.claims = out["story"], out.get("claims") or []
            v.kind = "rumour" if RUMOUR.search(v.text) and out["kind"] == "news" else out["kind"]  # the words win over the reading
            v.read_by = "pc"
            applied += 1
    db.commit()
    if pc.may_queue(db, now, settings):
        room = min(PC_PER_TICK, pc.MAX_THINK_IN_FLIGHT - pc.in_flight(db, "radar.think"))
        for v in db.scalars(select(RdViral).where(RdViral.read_by.is_(None), RdViral.pc_job.is_(None), RdViral.score >= PC_MIN,
                                                  RdViral.last_seen >= now - WINDOW).order_by(RdViral.score.desc()).limit(10)):
            if room <= 0:
                break
            job = pc.think(db, f"rd:x:{v.id}", VIRAL_SYSTEM, f"Post by @{v.handle} ({_utc(v.posted_at):%Y-%m-%d %H:%M} UTC): {v.text}", VIRAL_SCHEMA,  # type: ignore[str-format]
                           "viral", now, settings)
            if job is None:
                break
            v.pc_job = job.id
            asked += 1
            room -= 1
        db.commit()
    return {"applied": applied, "asked": asked}


def verify(db: Session, v: RdViral, now: datetime) -> dict[str, Any]:
    """Only on-the-record sources settle a claim: a major outlet or official source in the radar's memory about the same subject, within a
    day of the post, saying the same thing. An official account (tier A on the watchlist) speaking for itself is a primary source. Likes,
    reposts and views never count."""
    from app.terminal.edmemory import lexical

    if v.tier == "A" and v.kind == "news":
        return {"status": "verified", "why": f"@{v.handle} is an official / primary account on the watchlist", "sources": [{"name": f"@{v.handle}", "url": v.url}]}
    strong = set(ent.strong(v.entities or []))
    if not strong:
        return {"status": "unverified", "why": "no named subject to check it against", "sources": []}
    posted = _utc(v.posted_at)
    text = v.story or v.text
    near = list(db.scalars(select(RdItem).where(RdItem.at >= posted - timedelta(hours=24), RdItem.at <= posted + timedelta(hours=24), RdItem.tier <= 1)))  # type: ignore[operator]
    same = [i for i in near if strong & set(i.entities or []) and max([lexical(text, i.title)] + [lexical(c, i.title) for c in v.claims or []]) >= 0.3]
    deny = [i for i in same if DENIAL.search(i.title)]
    if deny:
        return {"status": "disputed", "why": f"{deny[0].source} reports a denial: {deny[0].title}", "sources": [{"name": i.source, "url": i.url, "key": i.key} for i in deny[:3]]}
    if same:
        return {"status": "verified", "why": f"reported on the record by {', '.join(sorted({i.source for i in same})[:3])}",
                "sources": [{"name": i.source, "url": i.url, "key": i.key, "title": i.title} for i in same[:4]]}
    return {"status": "unverified", "why": "no major outlet or official source reports it (its reach is not evidence)", "sources": []}


def connect(db: Session, v: RdViral, now: datetime) -> None:
    strong = ent.strong(v.entities or [])
    if not strong:
        return
    for n in db.scalars(select(RdNarrative).where(RdNarrative.state != "fading").order_by(RdNarrative.confidence.desc())):
        if strong[0] in (n.entities or []):
            v.narrative_id = n.id
            break
    from app.terminal.edmemory import lexical

    best = None
    for th in db.scalars(select(RdThread).where(RdThread.last_at >= now - timedelta(days=7), RdThread.state != "dormant").limit(300)):
        if strong[0] in (th.entities or []) and lexical(v.story or v.text, th.title) >= 0.25:
            best = th
            break
    v.thread_id = best.id if best else None


def draft(v: RdViral) -> dict[str, Any]:
    """An original post with attribution, worded by its verification and kind. Never states an unverified claim as fact."""
    story = (v.story or v.text).rstrip(".")
    who = f"@{v.handle}" if v.handle else "a post on X"
    st = (v.verification or {}).get("status")
    srcs = [s["name"] for s in (v.verification or {}).get("sources") or [] if not str(s.get("name", "")).startswith("@")]
    if v.kind == "news" and st == "verified":
        text = f"{story}." + (f" Reported by {', '.join(srcs[:2])}." if srcs else "") + f" First flagged on X by {who}."
        label = "verified news"
    elif v.kind == "prediction":
        text = f"Prediction from {who} on X: {story}. A forecast, not a fact."
        label = "prediction"
    elif v.kind == "opinion":
        text = f"{who} on X: {story}. Opinion, not reporting."
        label = "opinion"
    elif st == "disputed":
        text = f"Disputed: {who} on X says {story}. {((v.verification or {}).get('why') or '').rstrip('.')}."
        label = "disputed"
    else:
        text = f"Unverified: {who} on X says {story}. No major outlet or official source has confirmed it."
        label = "rumour" if v.kind == "rumour" else "unverified"
    return {"text": text[:400], "label": label, "attribution": {"handle": v.handle, "url": v.url, "posted_at": _utc(v.posted_at).isoformat()},  # type: ignore[union-attr]
            "status": "draft", "why": "internal draft: nothing posts from the Viral Radar"}


def finish(db: Session, now: datetime) -> dict[str, int]:
    n = Counter()
    for v in db.scalars(select(RdViral).where(RdViral.last_seen >= now - WINDOW, RdViral.score >= PC_MIN)):
        v.verification = verify(db, v, now)
        connect(db, v, now)
        if v.score >= DRAFT_MIN and v.scores.get("relevance", 0) >= 0.3:
            v.draft = draft(v)
            n["drafts"] += 1
        n[v.verification["status"]] += 1
    db.commit()
    return dict(n)


# ------------------------------------------------------------------ topics, costs, the view

def topics(db: Session, now: datetime) -> list[dict[str, Any]]:
    rows = [v for v in db.scalars(select(RdViral).where(RdViral.last_seen >= now - timedelta(hours=24))) if (v.scores or {}).get("relevance", 0) >= 0.3]
    by: dict[str, list[RdViral]] = defaultdict(list)
    for v in rows:
        for k in (ent.strong(v.entities or [])[:2] or [f"asset:{c}" for c in (v.cashtags or [])[:1]]):
            by[k].append(v)
    out = []
    for k, vs in by.items():
        if len(vs) < 2:
            continue
        recent = sum(1 for v in vs if now - _utc(v.posted_at) <= timedelta(hours=6))  # type: ignore[operator]
        before = sum(1 for v in vs if timedelta(hours=6) < now - _utc(v.posted_at) <= timedelta(hours=12))  # type: ignore[operator]
        out.append({"subject": ent.name_of(k), "key": k, "posts": len(vs), "accounts": len({v.handle.lower() for v in vs}),
                    "velocity_per_h": round(sum((v.scores or {}).get("velocity_per_h", 0) for v in vs), 1), "last_6h": recent, "prev_6h": before,
                    "growing": recent > max(1, before) * 1.5, "small_accounts": sum(1 for v in vs if (v.scores or {}).get("small_account")),
                    "verified": sum(1 for v in vs if (v.verification or {}).get("status") == "verified")})
    out.sort(key=lambda t: (-t["velocity_per_h"], -t["posts"]))
    return out[:12]


def estimate(db: Session, settings: Any, now: datetime) -> dict[str, Any]:
    """What X costs today, what is covered for free, and what each discovery plan would cost (posts $0.005, user lookups $0.010, from
    app/connectors/x/client.py; X bills a resource once per UTC day, counted here as if every read were new)."""
    from app.connectors.x.client import PRICE_POST_READ, PRICE_USER_READ
    from app.models.trending import TtSignal
    from app.social.budget import PlatformBudget
    from app.terminal.xintel import WRITE_RESERVE_DAY, protect_posting

    b = PlatformBudget(db, settings)
    lim = b.limits()
    today, month = float(b.today()["cost"]), float(b.month()["cost"])
    head_day = max(0.0, float(lim["daily_usd"]) - WRITE_RESERVE_DAY - today)
    seen = db.scalar(select(TtSignal.id).where(TtSignal.source == "x_accounts", TtSignal.last_seen >= now - timedelta(hours=24)).limit(1)) is not None
    seen_n = len(list(db.scalars(select(TtSignal.id).where(TtSignal.source == "x_accounts", TtSignal.first_seen >= now - timedelta(hours=24))))) if seen else 0

    def plan(name: str, queries_per_day: int, per_query: int, authors_share: float, rereads: int, note: str) -> dict[str, Any]:
        posts = queries_per_day * per_query + rereads
        users = int(queries_per_day * per_query * authors_share)
        day = posts * PRICE_POST_READ + users * PRICE_USER_READ
        return {"name": name, "posts_per_day": posts, "users_per_day": users, "usd_day": round(day, 2), "usd_month": round(day * 30, 2),
                "fits_today": day <= head_day + 1e-9, "note": note}

    plans = [
        {"name": "Shadow (now)", "posts_per_day": seen_n, "users_per_day": 0, "usd_day": 0.0, "usd_month": 0.0, "fits_today": True,
         "note": "posts Terminal already reads (the X Intelligence watchlist and ingested posts): no new cost, no small-account discovery"},
        {"name": "Targeted (recommended)", "posts_per_day": 3 * 10 + 3, "users_per_day": 9,
         "usd_day": round(33 * PRICE_POST_READ + 9 * PRICE_USER_READ, 2), "usd_month": round(30 * (33 * PRICE_POST_READ + 9 * PRICE_USER_READ), 2),
         "fits_today": 33 * PRICE_POST_READ + 9 * PRICE_USER_READ <= head_day + 1e-9,
         "note": "up to 3 searches a day, only on the radar's most valuable live subjects (value 55+), authors only for the top 3 posts, a same-day "
                 "re-read of the leader; own cap $8/month and $10 of the month always left for the X experiment and posting"},
        plan("Light discovery", 12, 10, 0.8, 0, "one sector search every 2 hours, 10 posts each, with author follower counts"),
        plan("Hourly discovery", 24, 10, 0.8, 24, "one sector search an hour, plus an hourly re-read of the leading post for its velocity"),
        plan("Wide discovery", 96, 25, 0.7, 200, "a sector search every 15 minutes and re-reads of the top 20: beyond the owner's caps"),
    ]
    reads = str(getattr(settings, "viral_radar_reads", "off"))
    cap = float(getattr(settings, "viral_radar_daily_usd", 0.5))
    return {"mode": str(getattr(settings, "viral_radar_mode", "targeted")), "monthly_cap_usd": float(getattr(settings, "viral_radar_monthly_usd", 8.0)),
            "spent_month": round(_spent_month(db, now), 2), "account_month_reserve": ACCOUNT_MONTH_RESERVE, "targets": targets(db, now)[:5],
            "x_budget": {"daily_usd": float(lim["daily_usd"]), "monthly_usd": float(lim["monthly_usd"]), "spent_today": round(today, 2), "spent_month": round(month, 2),
                         "posting_reserve_day": WRITE_RESERVE_DAY, "headroom_today": round(head_day, 2), "refusal_now": protect_posting(db, settings, now, extra=0.05)},
            "reads": reads, "cap_usd_day": cap, "plans": plans, "spent_today": round(_spent(db, now), 2),
            "coverage": {"watchlist_posts_24h": seen_n, "sectors": list(SECTORS),
                         "small_accounts": "only with discovery on: the watchlist is fixed accounts"}}


def _spend_state(db: Session, now: datetime) -> tuple[Any, dict[str, Any]]:
    from app.radar import memory

    st, s = memory._state(db, now)
    return st, s


def _spent(db: Session, now: datetime) -> float:
    _, s = _spend_state(db, now)
    return float((s.get("viral_spend") or {}).get(now.strftime("%Y-%m-%d"), 0.0))


def refusal(db: Session, settings: Any, now: datetime, cost: float) -> str | None:
    """Why a discovery read must not happen: off, its own daily cap, the posting reserve, or the account's X budget."""
    from app.connectors.x.errors import XBudgetExceededError
    from app.social.budget import PlatformBudget
    from app.terminal.xintel import protect_posting

    if str(getattr(settings, "viral_radar_reads", "off")) != "on":
        return "Viral Radar reads are off (VIRAL_RADAR_READS)"
    cap = float(getattr(settings, "viral_radar_daily_usd", 0.5))
    if _spent(db, now) + cost > cap + 1e-9:
        return f"the Viral Radar's own cap of ${cap:.2f} a day is reached"
    mcap = float(getattr(settings, "viral_radar_monthly_usd", 8.0))
    if _spent_month(db, now) + cost > mcap + 1e-9:
        return f"the Viral Radar's own cap of ${mcap:.2f} a month is reached"
    from app.social.budget import PlatformBudget as _PB

    pb = _PB(db, settings)
    room = float(pb.limits()["monthly_usd"]) - ACCOUNT_MONTH_RESERVE - float(pb.month()["cost"])
    if cost > room + 1e-9:  # the X experiment and posting keep their share of the month, whatever the Viral Radar wants
        return f"keeps ${ACCOUNT_MONTH_RESERVE:.0f} of the month's X budget for the experiment and posting"
    if (why := protect_posting(db, settings, now, extra=cost)):
        return f"posting reserve: {why}"
    try:
        PlatformBudget(db, settings).check(cost)
    except XBudgetExceededError as e:
        return str(e)
    return None


def _spent_month(db: Session, now: datetime) -> float:
    _, s = _spend_state(db, now)
    return float(sum(v for k, v in (s.get("viral_spend") or {}).items() if k.startswith(now.strftime("%Y-%m"))))


ACCOUNT_MONTH_RESERVE = 10.0  # of the $30 month: November's whole account spend was $5.96 (reads $4.63, posting $1.33)
TARGETED_PER_DAY = 3  # searches a day; each: 10 posts ($0.05) + the top 3 authors ($0.03) + a same-day re-read of the leader ($0.005)
TARGET_MIN_VALUE = 55.0
_STOP = {"the", "and", "for", "with", "from", "after", "over", "into", "says", "said", "amid", "as", "its", "his", "her", "their", "this", "that",
         "new", "first", "more", "than", "will", "could", "would", "about", "report", "reports", "shares", "stock", "stocks"}


def targets(db: Session, now: datetime) -> list[dict[str, Any]]:
    """What is worth an X search right now: the radar's most valuable live subjects (exclusives, developments, early signals, narratives),
    never a broad scan. Query: the subject's names (and cashtag) plus up to two distinctive words of its headline."""
    from app.radar import briefing, top

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    gaps = [m for m in briefing.competitors_missing(db, now) if m["class"] == "exclusive"]
    for r in top.rank(db, now, gaps, limit=15):
        if r["value"] < TARGET_MIN_VALUE or r["kind"] not in ("exclusive", "development", "early", "narrative"):
            continue
        o = r.get("open") or {}
        keys: list[str] = []
        if o.get("thread"):
            th = db.get(RdThread, o["thread"])
            keys = ent.strong((th.entities or []) if th else [])
        elif o.get("signal"):
            w = db.get(RdEarly, o["signal"])
            keys = list((w.subject or []) if w else [])
        elif o.get("narrative"):
            n = db.get(RdNarrative, o["narrative"])
            keys = list((n.entities or []) if n else [])
        keys = [k for k in keys if ent.type_of(k) != "theme"][:2] or keys[:1]
        if not keys or "|".join(keys) in seen:
            continue
        seen.add("|".join(keys))
        names = []
        for k in keys:
            nm = ent.name_of(k)
            names.append(f'"{nm}"' if " " in nm else nm)
            if k.startswith("asset:"):
                names.append("$" + k.split(":", 1)[1])
        words = [w for w in re.findall(r"[A-Za-z][A-Za-z-]{3,}", r["title"]) if w.lower() not in _STOP and w.lower() not in " ".join(names).lower()][:2]
        q = "(" + " OR ".join(names) + ")" + (f" ({' OR '.join(words)})" if words else "") + " -is:retweet -is:reply lang:en"
        out.append({"subject": "|".join(keys), "query": q[:480], "value": r["value"], "kind": r["kind"], "title": r["title"]})
    return out


def _record(db: Session, now: datetime, cost: float) -> None:
    from app.radar import memory

    st, s = _spend_state(db, now)
    spend = dict(s.get("viral_spend") or {})
    day = now.strftime("%Y-%m-%d")
    spend[day] = round(float(spend.get(day, 0.0)) + cost, 4)
    s["viral_spend"] = dict(sorted(spend.items())[-40:])
    memory._save(st, s, now)


async def discover(db: Session, now: datetime, settings: Any, client: Any) -> dict[str, Any]:
    """One discovery pass (only with VIRAL_RADAR_READS=on): the next sector's search, 10 posts with their authors, and a same-day re-read of
    the leading post for its velocity. Every read is checked first; a refused read costs nothing."""
    from app.connectors.x.client import PRICE_POST_READ, PRICE_USER_READ
    from app.radar import memory

    if str(getattr(settings, "viral_radar_reads", "off")) != "on":
        return {"skipped": "Viral Radar reads are off (VIRAL_RADAR_READS)"}
    st, s = memory._state(db, now)
    targeted = str(getattr(settings, "viral_radar_mode", "targeted")) == "targeted"
    sector, target = SECTORS[int(s.get("viral_next", 0)) % len(SECTORS)], None
    if targeted:
        day = now.strftime("%Y-%m-%d")
        done = {k: v for k, v in (s.get("viral_searched") or {}).items() if v >= (now - timedelta(hours=12)).isoformat()}
        if sum(1 for v in (s.get("viral_searched") or {}).values() if v.startswith(day)) >= TARGETED_PER_DAY:
            return {"skipped": f"{TARGETED_PER_DAY} targeted searches today already"}
        target = next((t for t in targets(db, now) if t["subject"] not in done), None)
        if target is None:
            return {"skipped": "nothing valuable enough to search for right now (no search, no cost)"}
        cost = 10 * PRICE_POST_READ + 3 * PRICE_USER_READ
    else:
        cost = 10 * PRICE_POST_READ + 10 * PRICE_USER_READ
    if (why := refusal(db, settings, now, cost)):
        return {"skipped": why}
    if targeted:
        body = await client.search_recent(target["query"], max_results=10, authors=False)  # type: ignore[index]
        top3 = sorted(body.get("data") or [], key=lambda p: -sum((p.get("public_metrics") or {}).get(k, 0) for k in ("like_count", "retweet_count", "reply_count", "quote_count")))[:3]
        ub = await client.users_by_ids([str(p.get("author_id") or "") for p in top3]) if top3 else {}
        body = {**body, "includes": {"users": ub.get("data") or []}}
        _record(db, now, 10 * PRICE_POST_READ + len(ub.get("data") or []) * PRICE_USER_READ)
        st, s = memory._state(db, now)
        searched = {k: v for k, v in (s.get("viral_searched") or {}).items() if v >= (now - timedelta(days=2)).isoformat()}
        searched[target["subject"]] = now.isoformat()  # type: ignore[index]
        s["viral_searched"] = searched
        memory._save(st, s, now)
    else:
        body = await client.search_recent(QUERIES[sector], max_results=10, authors=True)
        _record(db, now, cost)
    users = {u["id"]: u for u in ((body.get("includes") or {}).get("users") or []) if u.get("id")}
    got = 0
    for p in body.get("data") or []:
        u = users.get(p.get("author_id") or "") or {}
        handle = str(u.get("username") or "")
        refs = [r for r in p.get("referenced_tweets") or [] if isinstance(r, dict)]
        try:
            at = datetime.fromisoformat(str(p.get("created_at")).replace("Z", "+00:00")) if p.get("created_at") else None
        except ValueError:
            at = None
        upsert(db, now, post_id=str(p.get("id")), handle=handle, text=str(p.get("text") or ""), url=f"https://x.com/{handle or 'i'}/status/{p.get('id')}",
               posted_at=at, metrics=p.get("public_metrics") or {}, source="discovery", author_id=str(p.get("author_id") or "") or None,
               followers=int((u.get("public_metrics") or {}).get("followers_count", 0)) if u else None,
               quoted=next((str(r.get("id")) for r in refs if r.get("type") == "quoted"), None))
        got += 1
    st, s = memory._state(db, now)  # re-read: _record() saved the spend into the same state since
    s["viral_next"] = int(s.get("viral_next", 0)) + 1
    memory._save(st, s, now)
    db.commit()
    reread = None
    lead = db.scalar(select(RdViral).where(RdViral.last_seen >= now - timedelta(hours=12)).order_by(RdViral.score.desc()).limit(1))
    if lead is not None and not refusal(db, settings, now, PRICE_POST_READ):
        b2 = await client.public_posts([lead.post_id])
        _record(db, now, PRICE_POST_READ)
        for p in b2.get("data") or []:
            if str(p.get("id")) == lead.post_id:
                _snap(lead, now, p.get("public_metrics") or {})
                reread = lead.post_id
        db.commit()
    return {"mode": "targeted" if targeted else "sectors", "target": target, "sector": None if targeted else sector, "posts": got, "reread": reread,
            "spent_today": round(_spent(db, now), 3), "spent_month": round(_spent_month(db, now), 3)}


def out(v: RdViral) -> dict[str, Any]:
    return {"id": v.id, "post_id": v.post_id, "handle": v.handle, "followers": v.followers, "url": v.url, "text": v.text, "posted_at": _utc(v.posted_at).isoformat(),  # type: ignore[union-attr]
            "source": v.source, "tier": v.tier, "sector": v.sector, "entities": [ent.name_of(k) for k in v.entities or []], "cashtags": v.cashtags,
            "score": v.score, "scores": v.scores, "kind": v.kind, "story": v.story, "claims": v.claims, "verification": v.verification,
            "narrative_id": v.narrative_id, "thread_id": v.thread_id, "draft": v.draft, "read_by": v.read_by,
            "growth": [[r[0], r[1] + 2 * r[2] + r[3] + 2 * r[4]] for r in v.snapshots or []]}


def view(db: Session, settings: Any, now: datetime) -> dict[str, Any]:
    rows = list(db.scalars(select(RdViral).where(RdViral.last_seen >= now - WINDOW).order_by(RdViral.score.desc()).limit(200)))
    ranked = [v for v in rows if (v.scores or {}).get("relevance", 0) >= 0.3]
    return {"posts": [out(v) for v in ranked[:40]], "small_accounts": [out(v) for v in ranked if (v.scores or {}).get("small_account")][:10],
            "research": [out(v) for v in ranked if (v.scores or {}).get("research")][:10],
            "ready": [out(v) for v in ranked if (v.draft or {}).get("label") == "verified news"][:10],
            "drafts": [out(v) for v in ranked if (v.draft or {}).get("text")][:20], "topics": topics(db, now), "costs": estimate(db, settings, now),
            "counts": dict(Counter(v.kind for v in ranked)), "verification": dict(Counter((v.verification or {}).get("status", "pending") for v in ranked))}


def prune(db: Session, now: datetime) -> int:
    old = list(db.scalars(select(RdViral).where(RdViral.last_seen < now - KEEP)))
    for v in old:
        db.delete(v)
    db.commit()
    return len(old)
