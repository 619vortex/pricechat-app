"""2026-11-29 reliability pass: the News Desk feed back-off can't overflow and one bad feed is isolated; repetitive owner alerts go
to one daily health digest while critical ones stay immediate."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app import alerts
from app.models.alerts import OwnerAlert
from app.newsdesk import engine

NOW = datetime(2026, 11, 29, 6, 30, tzinfo=timezone.utc)


def test_the_feed_back_off_never_overflows_and_tops_out_at_an_hour() -> None:
    assert engine.feed_rest(3) == engine.FEED_REST_FIRST
    assert engine.feed_rest(4) == engine.FEED_REST_FIRST * 2
    for fails in (40, 1000, 10**9):  # 2026-11-29: days=1908874353 took every News Desk tick down
        assert engine.feed_rest(fails) == engine.FEED_REST_MAX
    assert engine.feed_resting({"fails": 10**9, "checked": (NOW - timedelta(minutes=5)).isoformat()}, NOW) is True
    assert engine.feed_resting({"fails": 10**9, "checked": (NOW - timedelta(hours=2)).isoformat()}, NOW) is False


@pytest.mark.parametrize("record", [None, "garbage", 7, {"fails": "x", "checked": "y"}, {"fails": 9, "checked": "not a date"}, {"fails": 9}])
def test_a_malformed_feed_health_record_means_the_feed_is_simply_read(record: Any) -> None:
    assert engine.feed_resting(record, NOW) is False  # type: ignore[arg-type]


@pytest.mark.parametrize("key,digest", [
    ("ops:slow_jobs", True), ("ops:slow_jobs:recovered", True), ("job:newsdesk.trending", True), ("newsdesk:slot:2026-11-29T08", True),
    ("validation:image:5", True), ("trending:source:reddit", True), ("vpn:traffic:3:2026-11:80", True),
    ("job:system.backup", False), ("job:predictions.tick", False), ("job:vpn.health", False), ("ops:silence:backup", False),
    ("backup:stale", False), ("ops:http_errors", False), ("ops:stalled_jobs", False), ("trading:unprotected:5", False),
    ("vpn:offline:2", False), ("vpn.support", False), ("newsdesk:safety:stop", False), ("terminal:x:44", False), ("invites.paused.1", False)])
def test_only_repetitive_alerts_wait_for_the_digest(key: str, digest: bool) -> None:
    assert alerts.is_digest(key) is digest


class Transport:
    def __init__(self) -> None:
        self.sent: list[str] = []


async def _sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    out: list[str] = []

    async def fake_send(settings: Any, chat: str, text: str, transport: Any = None) -> None:
        out.append(text)

    monkeypatch.setattr(alerts, "send_text", fake_send)
    monkeypatch.setattr(alerts, "owner_chat", lambda db: "6359691272")
    return out


def test_digest_alerts_are_queued_then_sent_once_a_day_and_critical_ones_go_at_once(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = asyncio.run(_sent(monkeypatch))
    from app.config.settings import get_settings
    monkeypatch.setattr(get_settings(), "owner_alert_digest", True)
    assert asyncio.run(alerts.notify_owner(db, "ops:slow_jobs", "Slow jobs: newsdesk.tick took 140 s", now=NOW)) is True
    assert asyncio.run(alerts.notify_owner(db, "ops:slow_jobs:recovered", "Jobs are fast again", now=NOW, cooldown=False)) is True
    assert asyncio.run(alerts.notify_owner(db, "job:newsdesk.trending", "Trending failed 3 times", now=NOW)) is True
    assert sent == []  # nothing immediate
    assert asyncio.run(alerts.notify_owner(db, "backup:stale", "The newest backup is 30 h old", now=NOW)) is True
    assert sent == ["The newest backup is 30 h old"]  # critical: at once
    # before 05:00 UTC nothing; at 05:00 the next day one digest with everything, grouped; then nothing again that day
    assert asyncio.run(alerts.send_digest(db, now=NOW.replace(hour=4))) == 0
    nxt = (NOW + timedelta(days=1)).replace(hour=5, minute=2)
    assert asyncio.run(alerts.send_digest(db, now=nxt)) == 3
    assert len(sent) == 2 and sent[1].startswith("Price Chat daily health digest: 3 item(s)") and "Server and jobs" in sent[1]
    assert asyncio.run(alerts.send_digest(db, now=nxt + timedelta(hours=3))) == 0
    assert all(not r.open for r in db.query(OwnerAlert).filter(OwnerAlert.key.like("digest:ops%")))


# --- BLS freshness, liquidation mapping, Emerging on X, slow-job recovery ----------------------------------------------------------

def test_bls_is_judged_on_its_release_cycle_not_the_7_day_rule() -> None:
    from app.newsdesk import sources

    assert sources.stale_after({"url": "https://www.bls.gov/feed/bls_latest.rss"}) == timedelta(days=35)
    assert sources.stale_after({"url": "https://example.com/rss"}) == sources.STALE_AFTER


@pytest.mark.parametrize("symbol,coin,mult", [
    ("BTC-USDT-SWAP", "BTC", 1), ("BTCUSDT", "BTC", 1), ("1000PEPEUSDT", "PEPE", 1000), ("SHIB1000USDT", "SHIB", 1000),
    ("1MBABYDOGEUSDT", "BABYDOGE", 1_000_000), ("BTCPERP", "BTC", 1), ("BTCUSD_PERP", "BTC", 1), ("1INCHUSDT", "1INCH", 1),
    ("10000LADYSUSDT", "LADYS", 10_000), ("1000000MOGUSDT", "MOG", 1_000_000), ("ETHUSDC", "ETH", 1)])
def test_liquidation_symbols_map_to_the_coin_and_its_unit(symbol: str, coin: str, mult: int) -> None:
    from app.tradingos import liqtape

    assert liqtape.base_and_mult(symbol) == (coin, mult)


def test_a_multiplier_contract_is_stored_per_coin() -> None:
    from app.tradingos.liqtape import LiqTape

    t = LiqTape()
    t.push("binance", "1000PEPEUSDT", 1, "long", 0.012, 50_000, 600.0)
    row = t.drain()[0]
    assert (row["coin"], round(row["px"], 9), row["qty"], row["usd"]) == ("PEPE", 0.000012, 50_000_000, 600.0)


def _topic(title: str, first_seen: datetime) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(title=title, first_seen=first_seen)


def _xs(n: int, minutes_ago: float) -> list[dict[str, Any]]:
    return [{"source": "x_accounts", "outlet": f"acct{i}", "at": (NOW - timedelta(minutes=minutes_ago)).isoformat()} for i in range(n)]


def test_emerging_on_x_needs_a_young_concentrated_consequential_story() -> None:
    from app.terminal import feed

    fluff = "U.S. Army UH-60 Black Hawk pilots land on the flight deck of U.S. Navy destroyer"
    # 2026-11-29: alerted 16 h after the first post, three accounts over a day, no consequence
    assert feed.x_alert_ok(_topic(fluff, NOW - timedelta(hours=16)), _xs(3, 600), {}, NOW) is False
    assert feed.x_alert_ok(_topic(fluff, NOW - timedelta(minutes=40)), _xs(3, 20), {}, NOW) is False  # young, but no consequence
    assert feed.x_alert_ok(_topic(fluff, NOW - timedelta(minutes=40)), _xs(3, 300), {}, NOW) is False  # posts not concentrated
    # loud on X: breaking before anyone writes the consequence
    assert feed.x_alert_ok(_topic(fluff, NOW - timedelta(minutes=20)), _xs(5, 10), {}, NOW) is True
    assert feed.x_alert_ok(_topic(fluff, NOW - timedelta(minutes=20)), _xs(3, 10), {"viral": {"score": 90}}, NOW) is True


def test_a_slow_job_recovers_only_after_several_normal_runs() -> None:
    from app.scheduler import scheduler as sch

    s = sch.Scheduler.__new__(sch.Scheduler)
    s.durations, s.slow = {}, {}
    for _ in range(10):
        s.note_duration("j", 1000)
    for _ in range(sch.SLOW_RUNS):
        s.note_duration("j", 10_000)
    assert "j" in s.slow_jobs()
    for _ in range(sch.SLOW_CLEAR_RUNS - 1):
        s.note_duration("j", 1000)
    assert "j" in s.slow_jobs()  # not "recovered" after one normal run
    s.note_duration("j", 1000)
    assert "j" not in s.slow_jobs()
