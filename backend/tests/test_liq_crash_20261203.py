"""12-03 BTC crash: real $213M/$348M liquidation hours were held against a quiet week's $0.96M median hour."""
from app.newsdesk import safety

QUIET_WEEK = [960_000.0] * 100


def test_crash_hour_inside_venue_trading_is_believed():
    market = {"range_ratio": 1.5, "volume_ratio": 2.0, "volume_usd": 1_200_000_000.0, "venue": "OKX"}
    assert safety.liquidation_problem("BTC", 348_300_000.0, QUIET_WEEK, market) == ""


def test_calm_hour_still_held():
    market = {"range_ratio": 1.0, "volume_ratio": 1.0, "volume_usd": 1_200_000_000.0, "venue": "OKX"}
    assert "typical recorded hour" in safety.liquidation_problem("BTC", 348_300_000.0, QUIET_WEEK, market)


def test_unit_error_above_trading_still_held():
    market = {"range_ratio": 2.0, "volume_ratio": 2.0, "volume_usd": 100_000_000.0, "venue": "OKX"}
    assert safety.liquidation_problem("BTC", 400_000_000.0, QUIET_WEEK, market) != ""
