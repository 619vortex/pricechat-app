"""X follower-conversion audit (owner, 2026-11-30: "engagement and likes are increasing, but followers aren't"). Read only: it reuses the
Originals performance report (app/growth/performance.report: stored metric curves and hourly follower snapshots, no X reads) and adds the
conversion funnel: impressions -> profile visits -> follows, by content group and format, posting hour and post features, plus the daily
follower change. One X read (users/me with bio and pinned post, about $0.01, inside the app's X budget guard) shows the profile as it stands.

Nothing here posts, edits the profile or changes the growth experiment. Job newsdesk.x_conversion_report (switch X_CONVERSION_REPORT=on) logs
the result as JSON lines ("x conversion report part i/n: ...") so it can be read from the production logs; Admin can call report() too.
"""

from __future__ import annotations

import json
import logging
import re
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow

logger = logging.getLogger(__name__)
PROFILE_FIELDS = "description,pinned_tweet_id,public_metrics,created_at,url,verified,name,username"


def _rate(num: float, den: float, per: float = 1000.0) -> float | None:
    return round(num / den * per, 2) if den else None


def _funnel(rows: list[dict[str, Any]]) -> dict[str, Any]:
    m = [r for r in rows if r.get("at_24h")]
    imp = sum(int(r["at_24h"].get("impressions") or 0) for r in m)
    pv = sum(int(r["at_24h"].get("profile_visits") or 0) for r in m)
    eng = sum(int(r["at_24h"].get("engagement") or 0) for r in m)
    likes = sum(int(r["at_24h"].get("likes") or 0) for r in m)
    reposts = sum(int(r["at_24h"].get("reposts") or 0) for r in m)
    fol = [r["followers_est"] for r in m if r.get("followers_est") is not None]
    f_sum = round(sum(fol), 1) if fol else None
    return {"posts": len(rows), "measured_24h": len(m), "impressions_24h": imp, "median_impressions_24h": statistics.median(
                [int(r["at_24h"].get("impressions") or 0) for r in m]) if m else None,
            "engagement_per_1k": _rate(eng, imp), "likes_per_1k": _rate(likes, imp), "reposts_per_1k": _rate(reposts, imp),
            "profile_visits_24h": pv, "profile_visits_per_1k": _rate(pv, imp), "followers_est": f_sum,
            "followers_per_1k_impressions": _rate(f_sum or 0, imp) if f_sum is not None else None,
            "followers_per_100_profile_visits": _rate(f_sum or 0, pv, 100) if f_sum is not None else None}


def _features(text: str) -> dict[str, Any]:
    t = text or ""
    return {"link": bool(re.search(r"https?://", t)), "cashtag": bool(re.search(r"\$[A-Z]{2,6}\b", t)), "question": "?" in t,
            "label": (re.match(r"^\W*(BREAKING|JUST IN|UPDATE)\b", t, re.I).group(1).upper() if re.match(r"^\W*(BREAKING|JUST IN|UPDATE)\b", t, re.I) else "none"),
            "length": "short (<120)" if len(t) < 120 else "medium (120-220)" if len(t) <= 220 else "long (>220)",
            "mentions_price_chat": bool(re.search(r"price ?chat", t, re.I))}


def report(db: Session, days: int = 30, now: datetime | None = None) -> dict[str, Any]:
    from app.growth import performance

    now = now or utcnow()
    rep = performance.report(db, days=days, now=now, include_posts=True)
    allp: list[dict[str, Any]] = rep.get("posts") or []
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_format: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_hour: dict[int, list[dict[str, Any]]] = defaultdict(list)
    by_feat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in allp:
        by_group[p["group"]].append(p)
        by_format[f"{p['group']}:{p['format']}"].append(p)
        t = datetime.fromisoformat(p["published_at"]) if p.get("published_at") else None
        if t:
            by_hour[t.astimezone(timezone.utc).hour].append(p)
        for k, v in _features(p.get("text") or "").items():
            by_feat[f"{k}={v}"].append(p)
        by_feat[f"picture={bool(p.get('has_image'))}"].append(p)
    # the account's follower change per UTC day against that day's published impressions and profile visits
    snaps = performance._followers(db, now - timedelta(days=days))  # noqa: SLF001 - the same snapshots the dashboard uses
    last_per_day: dict[str, int] = {}
    for t, f in snaps:
        last_per_day[t.date().isoformat()] = f
    days_sorted = sorted(last_per_day)
    daily = []
    for i, d in enumerate(days_sorted[1:], 1):
        rows = [p for p in allp if (p.get("published_at") or "")[:10] == d and p.get("at_24h")]
        imp = sum(int(p["at_24h"].get("impressions") or 0) for p in rows)
        pv = sum(int(p["at_24h"].get("profile_visits") or 0) for p in rows)
        likes = sum(int(p["at_24h"].get("likes") or 0) for p in rows)
        daily.append({"day": d, "followers": last_per_day[d], "net_follows": last_per_day[d] - last_per_day[days_sorted[i - 1]], "posts": len(rows),
                      "impressions_24h": imp, "likes_24h": likes, "profile_visits_24h": pv})
    top_pv = sorted([p for p in allp if p.get("at_24h")], key=lambda p: -int(p["at_24h"].get("profile_visits") or 0))[:10]
    top_likes = sorted([p for p in allp if p.get("at_24h")], key=lambda p: -int(p["at_24h"].get("likes") or 0))[:10]

    def brief(p: dict[str, Any]) -> dict[str, Any]:
        a = p["at_24h"] or {}
        return {"x_id": p["x_id"], "at": p.get("published_at"), "group": p["group"], "format": p["format"], "text": (p.get("text") or "")[:140],
                "impressions": a.get("impressions"), "likes": a.get("likes"), "reposts": a.get("reposts"), "profile_visits": a.get("profile_visits"),
                "followers_est": p.get("followers_est")}

    return {"days": days, "as_of": now.isoformat(), "followers_now": rep.get("followers_now"),
            "overall": _funnel(allp), "groups": {g: _funnel(v) for g, v in sorted(by_group.items())},
            "formats": {f: _funnel(v) for f, v in sorted(by_format.items()) if len(v) >= 2},
            "hours_utc": {h: _funnel(v) for h, v in sorted(by_hour.items())},
            "features": {k: _funnel(v) for k, v in sorted(by_feat.items())},
            "daily": daily, "top_by_profile_visits": [brief(p) for p in top_pv], "top_by_likes": [brief(p) for p in top_likes],
            "experiment": rep.get("experiment"), "originals_vs_news": rep.get("originals_vs_news"), "method": rep.get("method")}


async def profile(db: Session, settings: Any, runtime: Any) -> dict[str, Any]:
    """The account as X shows it: name, bio, link, pinned post (with its metrics). One user read, through the X budget guard."""
    from app.social.x_service import make_x_client

    client = make_x_client(db, settings, runtime)
    try:
        body = await client._get("/2/users/me", {"user.fields": PROFILE_FIELDS, "expansions": "pinned_tweet_id",  # noqa: SLF001
                                                  "tweet.fields": "created_at,public_metrics,text"}, est_cost=0.015, endpoint="users/me", user=True)
    finally:
        await client.aclose()
    data = body.get("data") or {}
    pinned = ((body.get("includes") or {}).get("tweets") or [None])[0]
    return {"username": data.get("username"), "name": data.get("name"), "bio": data.get("description"), "url": data.get("url"),
            "verified": data.get("verified"), "created_at": data.get("created_at"), "public_metrics": data.get("public_metrics"),
            "pinned": {"id": pinned.get("id"), "text": pinned.get("text"), "created_at": pinned.get("created_at"),
                       "public_metrics": pinned.get("public_metrics")} if pinned else None}


def log_report(payload: dict[str, Any], chunk: int = 3500) -> int:
    """The report as JSON lines in the log (each under `chunk` characters), so it can be read from the production logs."""
    text = json.dumps(payload, default=str, separators=(",", ":"))
    parts = [text[i:i + chunk] for i in range(0, len(text), chunk)]
    for i, p in enumerate(parts, 1):
        logger.warning("x conversion report part %d/%d: %s", i, len(parts), p)
    return len(parts)


def daily_summary(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """The daily follower-acquisition numbers (owner, 2026-11-30: "measure follower growth, profile visits, reposts and conversion daily, not
    just likes"): followers and their change over 1 and 7 days; for posts published in the last 7 days, measured at 24 h: impressions,
    profile visits, reposts, likes, and the conversion rates, overall and by group. Stored data only (no X read)."""
    from app.growth import performance

    now = now or utcnow()
    rep = performance.report(db, days=8, now=now, include_posts=True)
    posts = [p for p in (rep.get("posts") or []) if p.get("at_24h")]
    snaps = performance._followers(db, now - timedelta(days=8))  # noqa: SLF001

    def at(t: datetime) -> int | None:
        before = [f for s, f in snaps if s <= t]
        return before[-1] if before else None

    f_now = snaps[-1][1] if snaps else None
    f_1d, f_7d = at(now - timedelta(days=1)), at(now - timedelta(days=7))
    week = [p for p in posts if datetime.fromisoformat(p["published_at"]) >= now - timedelta(days=7)]
    day = [p for p in posts if datetime.fromisoformat(p["published_at"]) >= now - timedelta(days=2)]

    def tot(rows: list[dict[str, Any]], k: str) -> int:
        return sum(int(p["at_24h"].get(k) or 0) for p in rows)

    def block(rows: list[dict[str, Any]], follows: int | None) -> dict[str, Any]:
        imp, pv = tot(rows, "impressions"), tot(rows, "profile_visits")
        return {"posts": len(rows), "impressions": imp, "profile_visits": pv, "reposts": tot(rows, "reposts"), "likes": tot(rows, "likes"),
                "profile_visits_per_1k": _rate(pv, imp), "follows": follows, "follows_per_1k_impressions": _rate(follows or 0, imp) if follows is not None else None,
                "follows_per_100_visits": _rate(follows or 0, pv, 100) if follows is not None and pv else None}

    groups = {g: block([p for p in week if p["group"] == g], None) for g in sorted({p["group"] for p in week})}
    return {"as_of": now.isoformat(), "followers": f_now, "change_1d": (f_now - f_1d) if f_now is not None and f_1d is not None else None,
            "change_7d": (f_now - f_7d) if f_now is not None and f_7d is not None else None,
            "last_48h_posts": block(day, (f_now - f_1d) if f_now is not None and f_1d is not None else None),
            "last_7d": block(week, (f_now - f_7d) if f_now is not None and f_7d is not None else None), "by_group_7d": groups}


def daily_message(d: dict[str, Any]) -> str:
    w, y = d["last_7d"], d["last_48h_posts"]

    def sign(v: Any) -> str:
        return "—" if v is None else f"{v:+d}"

    lines = [f"📊 X growth, {d['as_of'][:10]}: {d['followers']} followers ({sign(d['change_1d'])} today, {sign(d['change_7d'])} this week)",
             f"Last 7 days: {w['posts']} posts measured, {w['impressions']:,} impressions, {w['profile_visits']} profile visits, {w['reposts']} reposts, "
             f"{w['likes']} likes",
             f"Conversion: {w['profile_visits_per_1k'] if w['profile_visits_per_1k'] is not None else '—'} profile visits per 1,000 impressions; "
             f"{w['follows_per_100_visits'] if w['follows_per_100_visits'] is not None else '—'} follows per 100 visits",
             "By type (7 days): " + "; ".join(f"{g} {b['posts']} posts / {b['impressions']:,} imp / {b['profile_visits']} visits / {b['reposts']} reposts"
                                              for g, b in d["by_group_7d"].items())]
    e = d.get("engagement")
    if e:
        lines.append(f"Conversation (7 days): {e['replies']} replies, {e['replies_per_1k'] if e['replies_per_1k'] is not None else '—'} per 1,000 impressions; "
                     f"{e['unique_commenters']} people commented, {e['returning_commenters']} came back; "
                     f"{e['likes_without_replies']['likes_no_replies']} of {e['likes_without_replies']['measured']} posts got likes but no replies")
    return "\n".join(lines)


async def send_daily(db: Session, settings: Any, now: datetime | None = None) -> bool:
    """Once a day after 07:00 UTC, to the owner's Telegram."""
    from app import alerts

    now = now or utcnow()
    if now.hour < 7 or alerts.executive(settings):  # owner, 2026-12-27: growth is in the executive report; the detail in Admin › Terminal › Reports
        return False
    d = daily_summary(db, now)
    if str(getattr(settings, "x_engagement_read", "off")) == "on":
        from app.social import x_engagement

        d["engagement"] = x_engagement.engagement_summary(db, now, 7)
    return await alerts.notify_owner(db, f"xgrowth:{now.date().isoformat()}", daily_message(d), settings=settings, now=now,
                                     cooldown=timedelta(hours=20))
