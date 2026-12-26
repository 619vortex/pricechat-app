"""12-03: the morning's preview alerts (owner DM only) blocked the BTC crash on the channel as "already posted"."""
from datetime import datetime, timedelta, timezone

from app.newsdesk import marketlane as ml

NOW = datetime(2026, 12, 3, 12, 30, tzinfo=timezone.utc)


def _move(pct: float) -> ml.Move:
    return ml.Move(ml.INSTRUMENTS["BTC"], "24h", pct, 52000.0, 60000.0, NOW - timedelta(hours=24), 4.0, None)


def test_a_preview_alert_does_not_block_the_first_channel_post() -> None:
    preview_at = (NOW - timedelta(hours=2)).timestamp()
    state = {"last": {"BTC": {"at": preview_at, "pct": -9.5, "window": "24h"}}, "posted": {"BTC": [preview_at] * 3},
             "live_since": (NOW - timedelta(hours=1)).timestamp()}
    keep, drop = ml.screen(state, [_move(-13.0)], NOW)
    assert len(keep) == 1 and not drop and not keep[0].extension


def test_a_channel_post_still_blocks_a_repeat() -> None:
    posted_at = (NOW - timedelta(minutes=30)).timestamp()
    state = {"last": {"BTC": {"at": posted_at, "pct": -11.0, "window": "24h"}}, "posted": {"BTC": [posted_at]},
             "live_since": (NOW - timedelta(hours=1)).timestamp()}
    keep, drop = ml.screen(state, [_move(-13.0)], NOW)
    assert not keep and "the same move" in drop[0][1]  # owner, 2026-12-04: one move is told once a day unless it goes a fresh leg



import pytest as _pt_budget


@_pt_budget.fixture(autouse=True)
def _pre_news_first_budget(monkeypatch):
    """These tests check the lane's detection, pauses, previews and grouping under the limits they were written for; the news-first budget
    (owner, 2026-12-03: ~3 routine alerts a day, gathered, no quick reversals) is tested in test_news_first_20261203.py."""
    from datetime import timedelta as _td

    from app.newsdesk import marketlane as _ml

    monkeypatch.setattr(_ml, "GATHER", _td(0))
    monkeypatch.setattr(_ml, "ROUTINE_PER_DAY", 999)
    monkeypatch.setattr(_ml, "MAJOR_EXTRA_PER_DAY", 999)
    monkeypatch.setattr(_ml, "ROUTINE_GAP", _ml.LANE_GAP)
    monkeypatch.setattr(_ml, "MAJOR_GAP", _td(0))
    # owner, 2026-12-04 ("Keep market alerts limited, consolidated and accurate"): the channel share and the class rules (one story per
    # class and direction) are tested in test_market_recovery_20261204.py; off here like the rest of the budget
    monkeypatch.setattr(_ml, "CHANNEL_SHARE", 1.0)
    monkeypatch.setattr(_ml, "CORRELATED", _td(0))
    monkeypatch.setattr(_ml, "REBOUND", _td(0))
    monkeypatch.setattr(_ml, "MAX_PER_ASSET_DAY", 3)
    monkeypatch.setattr(_ml, "REVERSAL_QUIET", _td(0))
