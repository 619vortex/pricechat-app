"""Owner, 2026-12-21: stop publishing Yahoo-derived prices. While the licence pause is on (TERMINAL_UNCLEARED_MARKET_DATA=paused), a
news story may still be confirmed against Yahoo's prices, but nothing measured from them reaches a post: no price tag, sparkline or chart."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.config.settings import get_settings
from app.newsdesk import chaos, events, headline, moves

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def story(monkeypatch):
    claim = SimpleNamespace(symbol="BTC-USD", asset="BTC", at=0, direction=-1)
    monkeypatch.setattr(chaos, "claim_of", lambda t: claim)
    monkeypatch.setattr(chaos, "verify", lambda c, q, p: ("confirmed", ""))
    monkeypatch.setattr(moves, "biggest", lambda q, g, p: ("1h", -3.2, 2.0))
    monkeypatch.setattr(moves, "spark", lambda q, p: [1.0, 0.9, 0.8])
    t0 = (NOW - timedelta(minutes=10)).timestamp()
    bars = [(int(t0 - 86000 + i * 600), 100.0 - i * 0.1, 1.0) for i in range(140)]
    quotes = {"BTC-USD": SimpleNamespace(bars=bars)}
    s = SimpleNamespace(id=1, title="Bitcoin falls after exchange outage", summary="", source="Reuters", published_at=NOW - timedelta(minutes=10))
    v = SimpleNamespace(story=s, brief=SimpleNamespace(topic="markets", tickers=["BTC"], flag="", alleged=False, falling=True), others=[], importance=None,
                        evidence="one outlet", price_check="confirmed")
    return v, quotes


def test_a_confirmed_move_is_tagged_when_the_pause_is_off(story, monkeypatch):
    monkeypatch.setattr(get_settings(), "terminal_uncleared_market_data", "live")
    _, facts, head = events.score_story(*story, NOW, {})
    assert facts["price_tag"] and facts["spark"] and facts.get("data_source") == "Yahoo Finance"


def test_no_yahoo_figure_tag_or_chart_while_the_pause_is_on(story, monkeypatch):
    monkeypatch.setattr(get_settings(), "terminal_uncleared_market_data", "paused")
    _, facts, head = events.score_story(*story, NOW, {})
    assert facts["price_tag"] == "" and facts["spark"] == [] and "points" not in facts and "data_source" not in facts
    assert facts["price_check"] == "confirmed"  # Yahoo still confirms the outlet's claim
    assert head == headline.news("Bitcoin falls after exchange outage", tag="")
