"""X follower-conversion audit (2026-11-30): the funnel (impressions -> profile visits -> follows) by group, format, hour and features, and the
daily follower change. Read only: the performance report and follower snapshots are faked."""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.growth import performance
from app.social import x_conversion

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def post(x_id: str, group: str, fmt: str, at: datetime, imp: int, pv: int, likes: int, fol: float | None, text: str = "Gold at a record") -> dict[str, Any]:
    return {"x_id": x_id, "group": group, "format": fmt, "published_at": at.isoformat(), "text": text, "has_image": True,
            "at_24h": {"impressions": imp, "profile_visits": pv, "likes": likes, "reposts": 1, "engagement": likes + 1}, "followers_est": fol}


def test_funnel_by_group_and_daily_follows(monkeypatch: pytest.MonkeyPatch) -> None:
    d1, d2 = NOW - timedelta(days=2), NOW - timedelta(days=1)
    posts = [post("1", "news", "News", d1.replace(hour=9), 1000, 4, 20, 0.5, "BREAKING: Fed cuts rates https://x.test"),
             post("2", "news", "News", d1.replace(hour=15), 3000, 6, 60, 1.5),
             post("3", "original", "Market extremes", d2.replace(hour=9), 2000, 30, 10, 3.0, "$BTC: rarest 30-day move since 2023?")]
    monkeypatch.setattr(performance, "report", lambda db, days=30, now=None, include_posts=False: {"posts": posts, "followers_now": 1203,
                        "experiment": {"day": 4}, "originals_vs_news": {}, "method": {}})
    snaps = [(d1 - timedelta(days=1), 1190), (d1.replace(hour=23), 1192), (d2.replace(hour=23), 1200)]
    monkeypatch.setattr(performance, "_followers", lambda db, since: snaps)
    r = x_conversion.report(None, 30, NOW)  # type: ignore[arg-type]
    news, orig = r["groups"]["news"], r["groups"]["original"]
    assert (news["impressions_24h"], news["profile_visits_24h"], news["profile_visits_per_1k"]) == (4000, 10, 2.5)
    assert news["likes_per_1k"] == 20.0 and orig["likes_per_1k"] == 5.0  # news gets the likes...
    assert orig["profile_visits_per_1k"] == 15.0 and orig["followers_per_1k_impressions"] == 1.5  # ...originals bring the visits and follows
    assert news["followers_per_100_profile_visits"] == 20.0
    assert [(d["day"], d["net_follows"]) for d in r["daily"]] == [(d1.date().isoformat(), 2), (d2.date().isoformat(), 8)]
    assert r["features"]["label=BREAKING"]["posts"] == 1 and r["features"]["cashtag=True"]["posts"] == 1
    assert r["top_by_profile_visits"][0]["x_id"] == "3" and r["top_by_likes"][0]["x_id"] == "2"
    assert x_conversion.log_report({"report": r}, chunk=200) > 1
