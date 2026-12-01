"""What makes Price Chat's X posts get engagement (owner, 2026-12-02), and an engagement-learning layer for the AI editor.

Read only, stored data only: every own X post with its metric curve (app/social/x_history.curves: snapshots at 1 h, 6 h, 24 h, 72 h, 7 d
taken inside that collector's own cap) plus what the News Desk / Trending records say about it. No X reads, no AI calls, nothing spent.

The analysis
- Features per post: lane (News Desk, Trending, Original, reply, other), topic and asset, headline structure, the named person /
  company, discussion potential (an attributed claim, a prediction, a dispute), historical / numerical significance (records, "first
  since", big round figures), picture type, posting time.
- Fair comparison: a post is measured at the same age as its peers (the 24 h snapshot; a post too young or never read at 24 h is
  compared at 6 h with posts measured at 6 h, and only counts in the 6 h tables).
- Distribution vs content: reach is impressions at the checkpoint compared with the median of posts of the same lane published in the
  same 7 days (the account grew, so absolute numbers mislead); content is engagement per impression (likes + replies + reposts +
  quotes + bookmarks) and discussion is replies per impression, both shrunk toward the overall rate (a 3-impression post with one
  like isn't a "33 % engagement" winner). A post is "low reach" when reach < 0.6x its peers, "weak content" when its shrunk rate is
  under 0.6x the overall rate.
- Top / bottom 10 by shrunk engagement rate among posts with at least MIN_IMPRESSIONS at their checkpoint.

The learning layer (shadow: it never changes what is published)
- learn(): per feature, the shrunk lift on reach and on engagement with its sample size; a pattern only counts with MIN_SAMPLES posts.
- assess(text, facts): for a candidate post, which learned patterns it has, a reach / engagement expectation, and framing suggestions
  that only use facts the post already has (name the person who said it, lead with the verified number). Clickbait never scores:
  BREAKING on a non-breaking post, a bare question, all caps, hype words, and anything the facts don't support are flagged, not rewarded.
- Run by the job newsdesk.x_learning (X_LEARNING_REPORT=on): logs the analysis as JSON lines ("x learning part i/n") and keeps the
  learned weights in ex_settings "x_learning" for Admin. Publishing rules stay as they are until the owner decides.
"""

from __future__ import annotations

import json
import logging
import math
import re
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow

logger = logging.getLogger(__name__)
KEY = "x_learning"
MIN_IMPRESSIONS = 15
MIN_SAMPLES = 6
PRIOR_IMPRESSIONS = 150.0  # shrinkage strength: a post's rate counts as much as 150 impressions at the overall rate
ENGAGE = ("likes", "replies", "reposts", "quotes", "bookmarks")
DUBAI = timezone(timedelta(hours=4))

ASSETS = {
    "BTC": r"\b(bitcoin|btc)\b", "ETH": r"\b(ethereum|eth|ether)\b", "SOL": r"\b(solana|sol)\b", "XRP": r"\b(xrp|ripple)\b",
    "stablecoins": r"\b(usdt|usdc|tether|stablecoins?)\b", "altcoins": r"\b(altcoins?|memecoins?|doge|bnb|hype|sui|ton|ada|pepe)\b",
    "gold/silver": r"\b(gold|silver|xau|xag|bullion)\b", "oil/energy": r"\b(oil|brent|wti|opec|gas prices?|natural gas)\b",
    "stocks": r"\b(s&p|nasdaq|dow|stocks?|shares|nvidia|tesla|apple|microsoft|equities)\b",
    "rates/macro": r"\b(fed|fomc|rates?|inflation|cpi|jobs report|payrolls|treasur(y|ies)|yields?|recession|gdp|powell|ecb)\b",
}
TOPICS = {
    "regulation/policy": r"\b(sec|cftc|regulat\w*|law|bill|senate|congress|ban(s|ned)?|lawsuit|sues?|court|etf approval|tax(es)?)\b",
    "geopolitics": r"\b(war|iran|israel|russia|ukraine|china|tariffs?|sanctions?|missile|strike|attack)\b",
    "company/business": r"\b(ceo|earnings|revenue|acquisition|acquires?|ipo|layoffs?|partnership|launch(es|ed)?)\b",
    "market move": r"\b(surges?|soars?|jumps?|rall(y|ies)|plunges?|crash(es|ed)?|drops?|falls?|dumps?|pumps?|liquidat\w*|record high|all-time high|ath)\b",
    "hack/crime": r"\b(hack(ed|er|s)?|exploit|scam|fraud|stolen|arrest(ed)?|charged)\b",
}
PEOPLE = r"\b(trump|musk|elon|powell|saylor|cz|changpeng|armstrong|brian armstrong|larry fink|fink|dimon|buffett|vitalik|gensler|atkins|" \
         r"bessent|yellen|lagarde|cathie wood|novogratz|hoskinson|garlinghouse|sun|justin sun|bukele|milei|putin|xi|netanyahu|zelensky)\b"
COMPANIES = r"\b(coinbase|binance|blackrock|microstrategy|strategy inc|metaplanet|tesla|nvidia|apple|jpmorgan|goldman|fidelity|grayscale|" \
            r"tether|circle|ripple|kraken|robinhood|bybit|okx|hyperliquid|openai|google|meta|amazon|microsoft|sec|fed|imf|opec)\b"
TITLE = r"\b(ceo|founder|chairman|president|minister|governor|billionaire|chief)\b"
CLAIM = r"\b(says?|said|predicts?|warns?|calls?|claims?|believes?|expects?|thinks?|bets?|forecasts?|according to)\b"
CONTEST = r"\b(bottom(ed|s|ing)?|top(ped|s)?|bubble|crash(ed|es)?|ponzi|scam|dead|over|wrong|slams?|blasts?|denies|vs\.?|versus|disagree|bear(ish)?|bull(ish)?)\b"
RECORD = r"\b(record|all-time|ath|highest|lowest|first time|since (19|20)\d\d|in \d+ (years|months|weeks)|biggest|largest|never before)\b"
BIGNUM = r"\$\s?\d[\d,.]*\s?(b|bn|billion|t|tn|trillion)\b|\b\d[\d,.]*\s?(billion|trillion)\b"
HYPE = r"\b(insane|crazy|huge|massive|shocking|you won't believe|must see|explodes?|skyrocket\w*|moon(ing)?|wow)\b"


def _has(p: str, t: str) -> bool:
    return re.search(p, t, re.I) is not None


def features(text: str, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything the analysis groups posts by, from the post's text (and what the desk recorded about it, `base`)."""
    base = base or {}
    t = text or ""
    first = t.strip().split("\n", 1)[0]
    low = t.lower()
    assets = [a for a, p in ASSETS.items() if _has(p, low)] or ([m.upper() for m in re.findall(r"\$([A-Za-z]{2,6})\b", t)][:1])
    topics = [k for k, p in TOPICS.items() if _has(p, low)]
    person = re.search(PEOPLE, low, re.I)
    company = re.search(COMPANIES, low, re.I)
    label = (re.match(r"^\W*(BREAKING|JUST IN|UPDATE|ALERT)\b", t, re.I) or [None, None])[1]
    if first.strip().startswith("@"):
        structure = "reply"
    elif label:
        structure = "label: " + label.upper()
    elif re.search(r"^[\W]*[\d$€£]", first):
        structure = "number first"
    elif re.search(r"[\"“”']", first) or _has(r"^\W*[\w .'-]{2,40}:\s", first):
        structure = "quote / speaker first"
    elif re.search(r"\?\W*$", first.rstrip()):
        structure = "question"
    elif person or company:
        structure = "name first" if re.match(r"^\W*(" + PEOPLE[2:-2] + "|" + COMPANIES[2:-2] + ")", first.lower()) else "statement"
    else:
        structure = "statement"
    claim = _has(CLAIM, low) and bool(person or company or _has(TITLE, low))
    contest = _has(CONTEST, low)
    discussion = int(claim) + int(contest) + int(_has(r"\?", t))
    record = _has(RECORD, low)
    bignum = _has(BIGNUM, low)
    numbers = len(re.findall(r"\d", t)) > 0
    image = base.get("has_image")
    style = str(base.get("style") or "")
    return {
        "lane": base.get("lane_group") or "other", "category": str(base.get("category") or ""),
        "asset": assets[0] if assets else "none", "topic": topics[0] if topics else "other",
        "structure": structure, "named": "person" if person else "company" if company else ("title only" if _has(TITLE, low) else "none"),
        "who": (person.group(0) if person else company.group(0) if company else "").lower(),
        "attributed_claim": claim, "contested": contest, "discussion": "high" if discussion >= 2 else "some" if discussion == 1 else "none",
        "record_or_history": record, "big_number": bignum, "has_number": numbers,
        "image": ("photo" if style in ("photo", "news_photo") else style or "picture") if image else ("none" if image is False else "unknown"),
        "hour_utc": base.get("hour"), "slot": _slot(base.get("published_at")), "weekday": base.get("weekday"),
        "length": "short" if len(t) < 120 else "medium" if len(t) <= 220 else "long", "link": "https://" in t,
        "hype": _has(HYPE, low), "caps": sum(1 for w in re.findall(r"\b[A-Z]{4,}\b", t) if w not in ("BREAKING", "JUST", "UPDATE", "ALERT")) >= 2,
    }


def _slot(published_at: str | None) -> str:
    if not published_at:
        return "unknown"
    h = datetime.fromisoformat(published_at).astimezone(DUBAI).hour
    return "night 00-06" if h < 6 else "morning 06-12" if h < 12 else "afternoon 12-18" if h < 18 else "evening 18-24"


# --- measurement --------------------------------------------------------------------------------------------------------------------


def _at(points: list[dict[str, Any]], lo: float, hi: float, target: float) -> dict[str, Any] | None:
    near = [p for p in points if p.get("age_hours") is not None and lo <= p["age_hours"] <= hi and p.get("impressions")]
    return min(near, key=lambda p: abs(p["age_hours"] - target)) if near else None


def measure(points: list[dict[str, Any]]) -> tuple[str | None, dict[str, Any] | None]:
    """(checkpoint, snapshot): 24 h when there is one (18-36 h), else 6 h (4-9 h). Never the latest number of an older post."""
    p = _at(points, 18, 36, 24)
    if p:
        return "24h", p
    p = _at(points, 4, 9, 6)
    return ("6h", p) if p else (None, None)


def _eng(m: dict[str, Any]) -> int:
    return sum(int(m.get(k) or 0) for k in ENGAGE)


def _shrunk(eng: float, imp: float, base: float) -> float:
    return (eng + base * PRIOR_IMPRESSIONS) / (imp + PRIOR_IMPRESSIONS)


def dataset(db: Session, days: int = 400, now: datetime | None = None) -> list[dict[str, Any]]:
    from app.growth import performance
    from app.social import x_history

    now = now or utcnow()
    curves = x_history.curves(db, days=days, now=now)
    linked = {performance.posted_of(d)["x_id"]: d for d in performance._linked(db)}  # type: ignore[index]
    rows = []
    for c in curves:
        f0 = dict(c.get("features") or {})
        text = c.get("text") or ""
        lane = "original" if c["x_id"] in linked else {"newsdesk": "news", "trending": "trend"}.get(str(f0.get("lane")), "reply" if text.lstrip().startswith("@") else "other")
        f0.update(lane_group=lane, published_at=c["published_at"])
        cp, snap = measure(c.get("points") or [])
        latest = c.get("latest") or {}
        age = (now - datetime.fromisoformat(c["published_at"])).total_seconds() / 3600
        row = {"x_id": c["x_id"], "url": c["url"], "published_at": c["published_at"], "text": text[:280], "age_h": round(age, 1),
               "f": features(text, f0), "checkpoint": cp, "m": None,
               "latest": {k: latest.get(k) for k in ("impressions", "likes", "replies", "reposts", "quotes", "bookmarks")}}
        if snap:
            imp = int(snap.get("impressions") or 0)
            row["m"] = {"impressions": imp, **{k: int(snap.get(k) or 0) for k in ENGAGE}, "engagement": _eng(snap),
                        "rate": round(_eng(snap) / imp, 4) if imp else None, "profile_visits": snap.get("profile_visits")}
        rows.append(row)
    return rows


def analyse(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Distribution vs content per post, top / bottom 10, feature lifts at the same age. Pure: tests feed it rows."""
    out: dict[str, Any] = {"posts": len(rows), "measured": {}, "checkpoints": {}}
    for cp in ("24h", "6h"):
        ms = [r for r in rows if r["checkpoint"] == cp and r["m"] and r["m"]["impressions"]]
        if not ms:
            continue
        imp = sum(r["m"]["impressions"] for r in ms)
        base = sum(r["m"]["engagement"] for r in ms) / imp if imp else 0.0
        base_rep = sum(r["m"]["replies"] for r in ms) / imp if imp else 0.0
        # reach: impressions vs same-lane posts published within 3.5 days either side (the account's reach changes over time)
        for r in ms:
            t = datetime.fromisoformat(r["published_at"])
            peers = [q["m"]["impressions"] for q in ms if q["f"]["lane"] == r["f"]["lane"]
                     and abs((datetime.fromisoformat(q["published_at"]) - t).total_seconds()) <= 3.5 * 86400]
            med = statistics.median(peers) if peers else None
            r["reach_vs_peers"] = round(r["m"]["impressions"] / med, 2) if med else None
            r["shrunk_rate"] = round(_shrunk(r["m"]["engagement"], r["m"]["impressions"], base), 4)
            r["shrunk_reply_rate"] = round(_shrunk(r["m"]["replies"], r["m"]["impressions"], base_rep), 5)
            low_reach = r["reach_vs_peers"] is not None and r["reach_vs_peers"] < 0.6
            weak = r["shrunk_rate"] < 0.6 * base if base else False
            r["diagnosis"] = ("both" if low_reach and weak else "distribution" if low_reach else "content" if weak else "ok")
        eligible = [r for r in ms if r["m"]["impressions"] >= MIN_IMPRESSIONS]
        ranked = sorted(eligible, key=lambda r: (-r["shrunk_rate"], -r["m"]["replies"], -r["m"]["impressions"]))
        def brief(r: dict[str, Any]) -> dict[str, Any]:
            return {"x_id": r["x_id"], "at": r["published_at"], "text": r["text"][:180], "lane": r["f"]["lane"], "imp": r["m"]["impressions"],
                    "likes": r["m"]["likes"], "replies": r["m"]["replies"], "reposts": r["m"]["reposts"], "rate": r["m"]["rate"],
                    "shrunk": r["shrunk_rate"], "reach_vs_peers": r["reach_vs_peers"], "diagnosis": r["diagnosis"],
                    "f": {k: r["f"][k] for k in ("asset", "topic", "structure", "named", "who", "discussion", "record_or_history", "big_number", "image", "slot")}}
        lifts: dict[str, list[dict[str, Any]]] = {}
        for feat in ("lane", "asset", "topic", "structure", "named", "discussion", "attributed_claim", "contested", "record_or_history",
                     "big_number", "has_number", "image", "slot", "length", "link", "hype"):
            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for r in ms:
                groups[str(r["f"][feat])].append(r)
            table = []
            for val, g in groups.items():
                gi = sum(r["m"]["impressions"] for r in g)
                ge = sum(r["m"]["engagement"] for r in g)
                gr = sum(r["m"]["replies"] for r in g)
                reach = [r["reach_vs_peers"] for r in g if r.get("reach_vs_peers") is not None]
                table.append({"value": val, "n": len(g), "median_impressions": statistics.median(r["m"]["impressions"] for r in g),
                              "reach_vs_peers": round(statistics.median(reach), 2) if reach else None,
                              "engagement_rate": round(ge / gi, 4) if gi else None,
                              "engagement_lift": round(_shrunk(ge, gi, base) / base, 2) if base else None,
                              "reply_lift": round(_shrunk(gr, gi, base_rep) / base_rep, 2) if base_rep else None,
                              "enough": len(g) >= MIN_SAMPLES})
            lifts[feat] = sorted(table, key=lambda x: -x["n"])
        diag = defaultdict(int)
        for r in ms:
            diag[r["diagnosis"]] += 1
        out["checkpoints"][cp] = {"measured": len(ms), "impressions": imp, "engagement_rate": round(base, 4), "reply_rate": round(base_rep, 5),
                                  "diagnosis": dict(diag), "top10": [brief(r) for r in ranked[:10]], "bottom10": [brief(r) for r in ranked[-10:][::-1]],
                                  "top_discussion": [brief(r) for r in sorted(eligible, key=lambda r: (-r["m"]["replies"], -r["shrunk_reply_rate"]))[:10]],
                                  "lifts": lifts}
        out["measured"][cp] = len(ms)
    out["unmeasured"] = sum(1 for r in rows if r["checkpoint"] is None)
    out["unmeasured_by_lane"] = dict(sorted(((k, sum(1 for r in rows if r["checkpoint"] is None and r["f"]["lane"] == k))
                                             for k in {r["f"]["lane"] for r in rows}), key=lambda x: -x[1]))
    return out


# --- the learning layer (shadow) ------------------------------------------------------------------------------------------------------

USE = ("asset", "topic", "structure", "named", "discussion", "record_or_history", "big_number", "image", "slot")
NEVER_REWARD = {("structure", "question"), ("hype", "True"), ("caps", "True")}


def learn(analysis: dict[str, Any]) -> dict[str, Any]:
    """Pattern weights from the 24 h tables (6 h when there's no 24 h data yet): log-lift on reach and engagement, only for values with
    MIN_SAMPLES posts. Clickbait-shaped values are never given a positive weight."""
    cp = "24h" if "24h" in analysis.get("checkpoints", {}) else "6h" if "6h" in analysis.get("checkpoints", {}) else None
    if cp is None:
        return {"checkpoint": None, "weights": {}, "n": 0}
    lifts = analysis["checkpoints"][cp]["lifts"]
    weights: dict[str, dict[str, Any]] = {}
    for feat in USE:
        for row in lifts.get(feat, []):
            if not row["enough"]:
                continue
            e = math.log(row["engagement_lift"]) if row.get("engagement_lift") else 0.0
            rch = math.log(row["reach_vs_peers"]) if row.get("reach_vs_peers") else 0.0
            if (feat, row["value"]) in NEVER_REWARD:
                e, rch = min(e, 0.0), min(rch, 0.0)
            weights[f"{feat}={row['value']}"] = {"engagement": round(e, 3), "reach": round(rch, 3), "n": row["n"], "reply_lift": row.get("reply_lift")}
    return {"checkpoint": cp, "weights": weights, "n": analysis["checkpoints"][cp]["measured"], "learned_at": utcnow().isoformat()}


def assess(text: str, model: dict[str, Any], facts: dict[str, Any] | None = None, breaking: bool = False) -> dict[str, Any]:
    """A candidate post, scored by what has worked before (advisory, never a gate). Suggestions only use what the post's verified facts
    already contain; clickbait shapes are flagged."""
    f = features(text, {})
    w = model.get("weights") or {}
    hits = [(k, w[k]) for k in (f"{feat}={f[feat]}" for feat in USE) if k in w]
    eng = sum(v["engagement"] for _, v in hits)
    reach = sum(v["reach"] for _, v in hits)
    flags = []
    if f["structure"].startswith("label") and not breaking:
        flags.append("BREAKING/JUST IN on a post that isn't breaking")
    if f["structure"] == "question":
        flags.append("a bare question as the headline (engagement bait)")
    if f["hype"]:
        flags.append("hype words")
    if f["caps"]:
        flags.append("shouting in capitals")
    facts = facts or {}
    blob = json.dumps(facts).lower()
    tips = []
    if f["named"] == "none" and (re.search(PEOPLE, blob) or re.search(COMPANIES, blob)):
        tips.append("the facts name who said or did it: put the name in the headline")
    if not f["has_number"] and re.search(r"\d", json.dumps(facts.get("figures") or facts.get("numbers") or "")):
        tips.append("lead with the verified figure")
    if not f["record_or_history"] and re.search(RECORD, blob):
        tips.append("the facts say it's a record / first since: say so")
    return {"engagement_expect": round(math.exp(eng), 2), "reach_expect": round(math.exp(reach), 2),
            "patterns": [{"pattern": k, **v} for k, v in hits], "flags": flags, "suggestions": tips, "advisory": True}


def report(db: Session, now: datetime | None = None) -> dict[str, Any]:
    rows = dataset(db, now=now)
    a = analyse(rows)
    model = learn(a)
    coinbase = [r for r in rows if re.search(r"coinbase", r["text"], re.I) and re.search(r"\bbottom", r["text"], re.I)]
    a["reference_post"] = [{"x_id": r["x_id"], "text": r["text"][:200], "checkpoint": r["checkpoint"], "m": r["m"], "latest": r["latest"],
                            "diagnosis": r.get("diagnosis"), "reach_vs_peers": r.get("reach_vs_peers"), "f": r["f"]} for r in coinbase]
    a["model"] = model
    a["rows"] = [{"x_id": r["x_id"], "at": r["published_at"], "t": r["text"][:140], "cp": r["checkpoint"], "m": r["m"], "latest": r["latest"],
                  "dx": r.get("diagnosis"), "rvp": r.get("reach_vs_peers"), "sr": r.get("shrunk_rate"),
                  "f": {k: r["f"][k] for k in ("lane", "asset", "topic", "structure", "named", "who", "discussion", "record_or_history",
                                                 "big_number", "image", "slot", "hour_utc", "length", "link", "hype")}} for r in rows]
    return a


def run(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """The job: compute, keep the learned weights, log everything as JSON parts for the owner's report."""
    from app.models.exchange import ExSetting

    a = report(db, now)
    row = db.get(ExSetting, KEY)
    value = {"model": a["model"], "summary": {cp: {k: v for k, v in s.items() if k not in ("lifts",)} for cp, s in a["checkpoints"].items()},
             "posts": a["posts"], "at": utcnow().isoformat()}
    if row is None:
        db.add(ExSetting(key=KEY, value=value, updated_at=utcnow()))
    else:
        row.value, row.updated_at = value, utcnow()
    db.commit()
    blob = json.dumps(a, default=str, separators=(",", ":"))
    parts = [blob[i:i + 9000] for i in range(0, len(blob), 9000)]
    for i, p in enumerate(parts):
        logger.warning("x learning part %d/%d: %s", i + 1, len(parts), p)
    return {"posts": a["posts"], "measured": a["measured"], "parts": len(parts)}
