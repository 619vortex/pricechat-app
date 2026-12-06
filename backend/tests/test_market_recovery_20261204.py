"""Owner, 2026-12-04: "Keep market alerts limited, consolidated and accurate." / "Fix delivery failures, stuck events, permission alerts
and retry storms."

Production 12-03: 13 of the channel's 18 posts were market alerts (gold twice, ETH then BTC+SOL then ETH and SOL apart, rebounds, two
Bitcoin price levels outside the lane's budget). From 18:07 to 20:09 UTC the bot had no right to post: the lane made a new event about
every 2 minutes (33 'held'), event 1774 stayed in 'sending', and the owner was never told. MADE-UP prices."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent, NdTelegramPost
from app.newsdesk import marketlane as ml
from app.telegram.errors import TelegramUnavailableError
from tests.test_market_first_20261129 import FakeReader

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)  # after the lane went live (LIVE_SINCE_FIRST)
BTC, ETH, SOL = ml.INSTRUMENTS["BTC"], ml.INSTRUMENTS["ETH"], ml.INSTRUMENTS["SOL"]


async def _nosleep(_: float) -> None:
    return None


def _post(db: Session, i: int, writer: str, at: datetime) -> None:
    db.add(NdTelegramPost(story_link=f"x:{writer}:{i}", title="t", headline="h", text="", source="s", sources=[], fingerprint=f"{writer}{i}",
                          status="delivered", writer=writer, chat="@c", message_id=500 + i, created_at=at, updated_at=at))


# --- one budget, a channel share ---------------------------------------------------------------------------------------------------------


def test_market_alerts_are_never_more_than_about_30_percent_of_the_channel() -> None:
    assert ml._budget({}, NOW, False, (0, 0)) == ""  # a quiet news day still gets one market alert
    assert "over 30% of the channel" in ml._budget({}, NOW, False, (0, 1))
    assert ml._budget({}, NOW, False, (6, 2)) == ""  # the third with six news posts: 3 of 9
    assert "over 30% of the channel" in ml._budget({}, NOW, False, (6, 3))
    assert "over 30% of the channel" in ml._budget({}, NOW, True, (6, 3))  # majors too
    # the lane's own record counts when the channel's rows don't show them (preview)
    t = NOW.timestamp()
    assert "over 30%" in ml._budget({"lane_posts": [[t - 9 * 3600, False], [t - 6 * 3600, False]]}, NOW, False, (3, 0))


def test_channel_counts_split_news_from_market_alerts(db: Session) -> None:
    for i in range(5):
        _post(db, i, "clean", NOW - timedelta(hours=i + 1))
    _post(db, 10, "market-lane", NOW - timedelta(hours=2))
    _post(db, 11, "market-lane-levels", NOW - timedelta(hours=3))
    _post(db, 12, "clean", NOW - timedelta(hours=30))  # older than a day
    db.commit()
    assert ml.channel_counts(db, NOW) == (5, 2)


# --- correlated moves are one story ---------------------------------------------------------------------------------------------------------


def _mv(inst: ml.Inst, pct: float, major: bool = False, price: float = 100.0) -> ml.Move:
    return ml.Move(inst, "24h", pct, price, 100.0, NOW - timedelta(hours=24), 5.0, None, major=major)


def test_after_a_crypto_post_followers_and_rebounds_are_not_posted_unless_major() -> None:
    posted = (NOW - timedelta(hours=2)).timestamp()
    state = {"class_last": {"crypto": {"at": posted, "up": False, "major": False, "assets": ["ETH"]}}}
    keep, drop = ml.screen(state, [_mv(BTC, -6.0), _mv(SOL, -8.0)], NOW)  # 12-03: ETH, then BTC+SOL as another post
    assert not keep and all("part of the Crypto fall posted 120 min ago" in why for _, why in drop)
    keep, drop = ml.screen(state, [_mv(BTC, +5.5)], NOW)  # a rebound two hours after the fall
    assert not keep and "move back within 6 h" in drop[0][1]
    keep, _ = ml.screen(state, [_mv(BTC, -12.0, major=True), _mv(SOL, +15.0, major=True)], NOW)
    assert len(keep) == 2  # a major move is still told (the budget decides)
    state["class_last"]["crypto"]["at"] = (NOW - timedelta(hours=7)).timestamp()
    keep, _ = ml.screen(state, [_mv(BTC, -6.0)], NOW)
    assert len(keep) == 1


def test_a_market_in_the_post_is_judged_by_its_own_fresh_leg() -> None:
    posted = (NOW - timedelta(hours=2)).timestamp()
    state = {"class_last": {"crypto": {"at": posted, "up": False, "major": False, "assets": ["BTC"]}},
             "last": {"BTC": {"at": posted, "pct": -6.0, "window": "24h", "price": 56400.0}}}
    keep, drop = ml.screen(state, [_mv(BTC, -6.5, price=56000.0)], NOW)
    assert not keep and "no fresh leg" in drop[0][1]  # the same crash again is never posted


@pytest.fixture
def lane(db: Session, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(ml, "GATHER", timedelta(0))
    from app import alerts
    from app.members import telegram_missions

    told: list[tuple[str, str]] = []

    async def notify(db: Session, key: str, text: str, **kw: Any) -> bool:
        told.append((key, text))
        if kw.get("open_") is not None:
            row = alerts.OwnerAlert(key=key, sent_count=1, open=bool(kw["open_"]))
            db.merge(row)
            db.commit()
        return True

    monkeypatch.setattr(alerts, "notify_owner", notify)
    monkeypatch.setattr(alerts, "owner_chat", lambda db: "6359691272")
    monkeypatch.setattr(telegram_missions, "channel_handle", lambda db: "@thepricechat")
    return SimpleNamespace(terminal_market_first="off", terminal_market_alerts="live", terminal_levels_format="off", terminal_levels_perps="off",
                           told=told)


class Channel:
    """Telegram, faked: rights as given; send_photo answers, raises `fail`, or (fail=None) delivers."""

    def __init__(self, status: str = "administrator", fail: Exception | None = None, rights_error: Exception | None = None) -> None:
        self.status, self.fail, self.rights_error, self.sent = status, fail, rights_error, []

    async def get_me(self) -> dict[str, Any]:
        if self.rights_error:
            raise self.rights_error
        return {"id": 77, "username": "Cryptopricechatbot"}

    async def get_chat(self, handle: str) -> dict[str, Any]:
        return {"id": -100123, "type": "channel", "title": "Price Chat"}

    async def get_chat_member(self, chat_id: int, user_id: int) -> dict[str, Any]:
        return {"status": self.status, "can_post_messages": True}

    async def send_photo(self, chat: Any, png: bytes, caption: str = "", **kw: Any) -> dict[str, Any]:
        if self.fail:
            raise self.fail
        self.sent.append(caption)
        return {"message_id": 900 + len(self.sent), "chat": {"id": -100123}}


def _tick(db: Session, s: Any, client: Any, now: datetime) -> dict[str, Any]:
    reader = FakeReader({"BTC": 60000.0}, {"BTC": 56000.0}, now=now)  # -6.7% in 24 hours, past Bitcoin's 5% line
    return asyncio.run(ml.tick(db, s, client, now, reader=reader, sleep=_nosleep))


def _lane_events(db: Session) -> list[NdEvent]:
    db.expire_all()
    return list(db.scalars(select(NdEvent).where(NdEvent.topic == "lane").order_by(NdEvent.id)))


# --- delivery failures: back off, one event, one alert, one recovery ---------------------------------------------------------------------------


def test_no_right_to_post_backs_off_without_new_events_and_tells_the_owner_once(db: Session, lane: Any) -> None:
    refused = Channel(status="member")
    _tick(db, lane, refused, NOW)
    [ev] = _lane_events(db)
    assert ev.tg_status == "failed" and "no right to post" in ev.tg_note
    assert [k for k, _ in lane.told] == [ml.DELIVERY_ALERT] and "no right to post" in lane.told[0][1]  # at once: only the owner can fix it
    for minutes in (2, 4, 6, 20):  # 12-03: a new event every pass; now the move waits
        out = _tick(db, lane, refused, NOW + timedelta(minutes=minutes))
        assert out["sent"] == []
    assert len(_lane_events(db)) == 1
    assert any(x["what"] == "delivery backoff" for x in ml.state_row(db).state["log"])
    _tick(db, lane, refused, NOW + timedelta(minutes=31))  # the retry: the same event, the backoff doubles
    [ev] = _lane_events(db)
    d = ml.state_row(db).state["delivery"]
    assert d["fails"] == 2 and d["until"] == pytest.approx((NOW + timedelta(minutes=91)).timestamp())
    assert len(lane.told) == 1  # still one alert
    ok = Channel()
    out = _tick(db, lane, ok, NOW + timedelta(minutes=92))
    assert len(ok.sent) == 1 and out["sent"]
    [ev] = _lane_events(db)
    assert ev.tg_status == "delivered" and ev.tg_message_id == 901
    assert [k for k, _ in lane.told] == [ml.DELIVERY_ALERT, f"{ml.DELIVERY_ALERT}:recovered"]
    assert "delivery" not in ml.state_row(db).state


def test_the_backoff_doubles_to_four_hours() -> None:
    state: dict[str, Any] = {}
    waits = []
    for _ in range(6):
        ml._delivery_failed(state, NOW, "refused", rights=False)
        waits.append(round((state["delivery"]["until"] - NOW.timestamp()) / 60))
    assert waits == [30, 60, 120, 240, 240, 240]


def test_a_rights_check_that_raises_never_leaves_an_event_sending(db: Session, lane: Any) -> None:
    down = Channel(rights_error=RuntimeError("connection reset"))
    _tick(db, lane, down, NOW)
    [ev] = _lane_events(db)
    assert ev.tg_status == "failed" and "rights check failed" in ev.tg_note
    assert lane.told == []  # a network blip: told only when it repeats
    _tick(db, lane, down, NOW + timedelta(minutes=31))
    assert len(_lane_events(db)) == 1 and [k for k, _ in lane.told] == [ml.DELIVERY_ALERT]


def test_an_unconfirmed_send_is_uncertain_counted_as_posted_and_never_resent(db: Session, lane: Any) -> None:
    flaky = Channel(fail=TelegramUnavailableError("timeout"))
    out = _tick(db, lane, flaky, NOW)
    [ev] = _lane_events(db)
    assert ev.tg_status == "uncertain" and "never resent" in ev.tg_note and out["sent"][0]["uncertain"]
    state = ml.state_row(db).state
    assert "BTC" in state["last"] and state["lane_posts"]  # counted: the same move is not tried again
    ok = Channel()
    _tick(db, lane, ok, NOW + timedelta(hours=5))
    assert ok.sent == [] and len(_lane_events(db)) == 1


def test_an_event_stuck_sending_becomes_uncertain_and_is_told(db: Session, lane: Any) -> None:
    def ev(key: str, minutes: int) -> NdEvent:
        e = NdEvent(key=key, kind="market", title="BTC", headline=f"Bitcoin falls ({key})", summary="", topic="lane", status="lane",
                    first_seen=NOW - timedelta(minutes=minutes), released_at=NOW - timedelta(minutes=minutes), x_status="tg_only", tg_status="sending",
                    facts={}, sources=[])
        db.add(e)
        db.commit()
        return e

    stuck, fresh, out_already = ev("a", 40), ev("b", 5), ev("c", 30)
    db.add(NdTelegramPost(story_link=f"lane:{out_already.id}", title="t", headline="h", text="", source="Hyperliquid", sources=[], fingerprint="c",
                          status="delivered", writer="market-lane", chat="@c", message_id=777, created_at=NOW, updated_at=NOW))
    db.commit()
    got = ml.sweep_stuck(db, NOW)
    assert [e.id for e in got] == [stuck.id]
    db.expire_all()
    assert db.get(NdEvent, stuck.id).tg_status == "uncertain" and db.get(NdEvent, fresh.id).tg_status == "sending"
    assert db.get(NdEvent, out_already.id).tg_status == "delivered" and db.get(NdEvent, out_already.id).tg_message_id == 777
    out = _tick(db, lane, Channel(), NOW + timedelta(minutes=20))
    assert out["stuck"] == [fresh.id] and any(k.startswith("newsdesk:market-lane:uncertain:") for k, _ in lane.told)


def test_the_delivery_alert_is_not_a_digest_kind() -> None:
    from app import alerts

    assert not alerts.is_digest(ml.DELIVERY_ALERT) and not alerts.is_digest("newsdesk:market-lane:uncertain:1774")


# --- price levels share the budget and the class rules -------------------------------------------------------------------------------------------


def test_a_level_post_counts_against_the_budget_and_a_percent_post_absorbs_the_levels(db: Session, lane: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_price_levels_20261201 import Reader

    monkeypatch.setattr(lane, "terminal_market_alerts", "preview")
    monkeypatch.setattr(lane, "terminal_levels_format", "preview")
    bot = Channel()

    def tick(readings: list[dict[str, float]], at: datetime) -> dict[str, Any]:
        return asyncio.run(ml.tick(db, lane, bot, at, reader=Reader(readings, {"BTC": 60500, "ETH": 1620}), sleep=_nosleep))

    tick([{"BTC": 60500}], NOW)
    tick([{"BTC": 59700}, {"BTC": 59650}], NOW + timedelta(minutes=2))
    tick([{"BTC": 59600}], NOW + timedelta(minutes=8))
    assert len(bot.sent) == 1 and "Bitcoin falls below $60,000" in bot.sent[0]
    state = ml.state_row(db).state
    assert state["last_post_at"] == (NOW + timedelta(minutes=8)).timestamp() and len(state["lane_posts"]) == 1  # 12-03: levels didn't count
    assert state["class_last"]["crypto"]["up"] is False
    # Ether under $1,600 an hour later: the same crypto fall, consolidated (not a second post)
    tick([{"ETH": 1640}], NOW + timedelta(minutes=60))
    tick([{"ETH": 1590}, {"ETH": 1588}], NOW + timedelta(minutes=62))
    tick([{"ETH": 1587}], NOW + timedelta(minutes=70))
    assert len(bot.sent) == 1
    assert any(x["what"] == "level consolidated" and x["asset"] == "ETH" for x in ml.state_row(db).state["log"])


def test_a_level_waits_for_the_budget(db: Session, lane: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_price_levels_20261201 import Reader

    monkeypatch.setattr(lane, "terminal_market_alerts", "preview")
    monkeypatch.setattr(lane, "terminal_levels_format", "preview")
    row = ml.state_row(db)
    t = NOW.timestamp()
    row.state = {"lane_posts": [[t - 1800, False]], "last_post_at": t - 1800}  # a market alert half an hour ago
    db.commit()
    bot = Channel()
    for readings, minutes in (([{"BTC": 60500}], 0), ([{"BTC": 59700}, {"BTC": 59650}], 2), ([{"BTC": 59600}], 8)):
        asyncio.run(ml.tick(db, lane, bot, NOW + timedelta(minutes=minutes), reader=Reader(readings, {"BTC": 61500}), sleep=_nosleep))
    assert bot.sent == [] and any(x["what"] == "level budget" for x in ml.state_row(db).state["log"])


def test_a_percent_post_and_a_level_in_the_same_fall_are_one_post(db: Session, lane: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_price_levels_20261201 import Reader

    monkeypatch.setattr(lane, "terminal_market_alerts", "preview")
    monkeypatch.setattr(lane, "terminal_levels_format", "preview")
    bot = Channel()
    for readings, minutes in (([{"BTC": 60500}], 0), ([{"BTC": 59700}, {"BTC": 59650}], 2), ([{"BTC": 59600}], 8)):
        asyncio.run(ml.tick(db, lane, bot, NOW + timedelta(minutes=minutes), reader=Reader(readings, {"BTC": 61500}), sleep=_nosleep))
    assert len(bot.sent) == 1 and bot.sent[0].split(chr(10))[1].startswith("Bitcoin ")  # the percent post (-3% in an hour) ...
    assert any(x["what"] == "level consolidated" and x["asset"] == "BTC" for x in ml.state_row(db).state["log"])  # ... carries the level


# --- accuracy: the window a post names is the window its two prices span -----------------------------------------------------------------------


def test_a_reference_price_is_never_older_than_ten_minutes_before_the_window_start() -> None:
    at = NOW - timedelta(hours=1)

    class Thin:
        def __init__(self, ends_min_before: int) -> None:
            self.end = at - timedelta(minutes=ends_min_before)

        def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
            t = int(self.end.timestamp() * 1000)
            return [{"t": t - 300_000, "T": t - 1, "c": 100.0, "o": 100.0, "n": 3}]

    assert ml.from_candles(Thin(5), BTC, at) == 100.0
    assert ml.from_candles(Thin(25), BTC, at) is None  # "in an hour" would have been 85 minutes
