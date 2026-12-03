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
    assert not keep and "already posted" in drop[0][1]
