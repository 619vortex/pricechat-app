"""Owner, 2026-12-04 (URGENT): "The restoration is not good enough. Look at the actual channel." and the mandatory rule "NO IMAGE = NO
PUBLICATION" on Telegram and X, breaking news included.

What the channel showed (t.me/s/Pricechatupdates, 12-03 20:00 -> 12-04 07:00 UTC): 275 "Bitcoin plunges 12.5% in 24 hours" (the morning
crash again), 276 and 277 two Ukraine strike stories four hours apart, both TEXT ONLY, 278 "Bitcoin plunges 12.1%" (the crash a third time).
Causes fixed here, each against the real case:
- pictures: the branded format (TERMINAL_TG_NEWS_RULES, 11-30) blanked the article's own preview, and since 12-01 the gap went out as
  text. 11-23..11-30 every news post had a picture, 17 of them the article's preview. Now: photo, chart or the article's preview, else held.
- the market lane retold one 24-hour fall after each 6-hour cooldown (majors skip the per-asset day cap).
- one war's strike wave read as two events because the headlines named different targets; one headline wasn't read as conflict at all.
- an outlet's reported story ("Bitcoin plunges on encryption warnings", NYT, PUBLISH/major) was held by the licence pause meant for our
  own Yahoo-built posts.
"""

from __future__ import annotations

import pathlib
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.models.newsdesk import NdEvent
from app.newsdesk import marketlane, newsworthy
from app.newsdesk import telegram as lane

APP = pathlib.Path(__file__).resolve().parents[1] / "app"
NOW = datetime(2026, 12, 4, 2, 34, tzinfo=timezone.utc)


# --- NO IMAGE = NO PUBLICATION ---------------------------------------------------------------------------------------------------


def test_text_ok_no_longer_counts_as_a_picture() -> None:
    assert lane.has_picture({"text_ok": True}) is False
    assert lane.has_picture({"card": b"png"}) is True
    assert lane.has_picture({"preview": "https://www.aljazeera.com/news/x"}) is False  # owner, 2026-12-04: a preview is not a picture


class _Tg:
    def __init__(self, refuse_photo: bool = False) -> None:
        self.refuse_photo, self.sent = refuse_photo, []

    async def send_photo(self, chat: Any, photo: bytes, **kw: Any) -> dict[str, Any]:
        from app.telegram.client import TelegramRequestError

        if self.refuse_photo:
            raise TelegramRequestError("Bad Request: IMAGE_PROCESS_FAILED")
        self.sent.append({"photo": photo, **kw})
        return {"message_id": 1}

    async def send_message(self, chat: Any, text: str, **kw: Any) -> dict[str, Any]:
        self.sent.append({"text": text, **kw})
        return {"message_id": 2}


async def test_nothing_is_sent_without_a_picture_or_preview() -> None:
    tg = _Tg()
    with pytest.raises(lane.NoPicture):
        await lane._deliver(tg, -100, {"html": "Words alone", "text_ok": True})
    assert tg.sent == []


async def test_a_refused_photo_never_falls_back_to_the_words_alone() -> None:
    tg = _Tg(refuse_photo=True)
    with pytest.raises(lane.NoPicture):
        await lane._deliver(tg, -100, {"html": "Caption", "card": b"png"})
    assert tg.sent == []
    tg = _Tg(refuse_photo=True)  # owner, 2026-12-04: with the article's preview as well, still nothing (previews are not pictures)
    with pytest.raises(lane.NoPicture):
        await lane._deliver(tg, -100, {"html": "Caption", "card": b"png", "preview": "https://www.bbc.co.uk/news/articles/x"})
    assert tg.sent == []


def test_no_text_only_fallback_is_left_in_the_publishing_code() -> None:
    banned = ('"text_ok": True', "text_ok = True", 'action == "text"', "goes as text only", "the words go alone", "Send without picture")
    paths = [APP / "newsdesk" / "telegram.py", APP / "newsdesk" / "engine.py", APP / "trending" / "engine.py", APP / "terminal" / "feed.py",
             APP / "terminal" / "pictures.py"]
    hits = [f"{p.name}: {b}" for p in paths for b in banned if b in p.read_text(encoding="utf-8")]
    assert hits == []


def test_the_branded_format_keeps_the_article_preview() -> None:
    src = (APP / "newsdesk" / "telegram.py").read_text(encoding="utf-8")
    assert 'message["preview"] = v2[0], v2[1], ""' not in src  # 11-30: the line that turned 253, 258, 259, 276, 277 into text posts


def test_trending_cannot_release_a_tweet_as_words_alone() -> None:
    from app.models.trending import TtPost
    from app.trending import engine as tt

    post = TtPost(id=1, topic_id=1, category="crypto", status="held", text="t", hold_reason=f"{tt.NO_PICTURE}: none")
    with pytest.raises(ValueError):
        tt.release_held(None, post, "text")  # type: ignore[arg-type]


# --- the market lane never retells one move -------------------------------------------------------------------------------------


def _move(pct: float, price: float, window: str = "24h") -> marketlane.Move:
    btc = marketlane.INSTRUMENTS["BTC"]
    m = marketlane.Move(btc, window, pct, price, price / (1 + pct / 100), NOW - timedelta(hours=24), 5.0, None)
    m.major = m.ratio >= marketlane.MAJOR_MULTIPLE
    return m


def _state(at: datetime, pct: float, price: float | None) -> dict[str, Any]:
    last = {"at": marketlane._ts(at), "pct": pct, "window": "24h", **({"price": price} if price else {})}
    return {"last": {"BTC": last}, "posted": {"BTC": [marketlane._ts(at)]}}


def test_telegram_278_the_same_fall_six_hours_later_is_not_posted() -> None:
    """275 posted -12.46% at 20:22 (price ~$52,301); 278 posted -12.1% at 02:34 ($52,248): a major move, past the 6-hour cooldown."""
    keep, drop = marketlane.screen(_state(NOW - timedelta(hours=6, minutes=12), -12.46, 52301.0), [_move(-12.1, 52248.0)], NOW)
    assert keep == [] and "the same move" in drop[0][1]


def test_telegram_275_against_the_morning_post_without_a_stored_price() -> None:
    """265 posted -13.3% at 12:31 (older record: no price kept); 275 came 7.8 h later at -12.5%."""
    at = NOW - timedelta(hours=7, minutes=51)
    keep, drop = marketlane.screen(_state(at, -13.3, None), [_move(-12.5, 52301.0)], at + timedelta(hours=7, minutes=51))
    assert keep == [] and "no fresh leg" in drop[0][1]


def test_a_fresh_leg_down_is_still_news() -> None:
    """Posted -12.5% at $52,301; the price then falls a further 7% (half the move told is 6.25%): a new post, marked as an extension."""
    keep, _ = marketlane.screen(_state(NOW - timedelta(hours=7), -12.5, 52301.0), [_move(-18.0, 52301.0 * 0.93)], NOW)
    assert len(keep) == 1 and keep[0].extension


def test_after_a_day_the_asset_can_be_told_again() -> None:
    keep, _ = marketlane.screen(_state(NOW - timedelta(hours=25), -12.5, 52301.0), [_move(-6.0, 49000.0)], NOW)
    assert len(keep) == 1


# --- one war's strike wave is one event --------------------------------------------------------------------------------------------


def test_telegram_276_and_277_are_one_event() -> None:
    a = newsworthy.event_of("Russian drone attacks across Ukraine kill dozens")
    b = newsworthy.event_of("Russia kills Ukrainian civilians in shopping mall and opera attacks")
    assert newsworthy._war(b)  # read as plain news before: it escaped the conflict repeat check
    assert b.kin() == "news"  # and whether it is worth a post is judged as before (identity only)
    assert newsworthy.same_event(a, b, 4.2)
    assert newsworthy.development(b, [a], "Russia has killed dozens of Ukrainian civilians in the past few days") == ""


def test_telegram_258_and_259_are_one_event() -> None:
    a = newsworthy.event_of("Russia’s gasoline output fell by a quarter in November as Ukrainian drone attacks bring back fuel shortages")
    b = newsworthy.event_of("Journalists identify one of the pilots killed in Ukraine’s drone attack on the port of Ust-Luga")
    assert newsworthy.same_event(a, b, 4.0)


def test_a_development_still_goes_out() -> None:
    a = newsworthy.event_of("Russian drone attacks across Ukraine kill 12")
    b = newsworthy.event_of("Russian missile strike on Kyiv kills 40")
    assert newsworthy.same_event(a, b, 3.0)
    assert newsworthy.development(b, [a], "Russian missile strike on Kyiv kills 40") != ""


def test_a_war_a_day_later_without_a_shared_target_is_another_event() -> None:
    a = newsworthy.event_of("Russian drone attacks across Ukraine kill dozens")
    b = newsworthy.event_of("Russia strikes Odesa port")
    assert not newsworthy.same_event(a, b, 30.0)


def test_another_war_is_another_event() -> None:
    a = newsworthy.event_of("Russian drone attacks across Ukraine kill dozens")
    b = newsworthy.event_of("Naval chief was killed during Saudi exercise, Syria says, as Houthis claim attack")
    assert newsworthy._war(b) and not newsworthy.same_event(a, b, 2.0)


# --- the licence pause holds our own data, not an outlet's story -------------------------------------------------------------------


def _held(kind: str, monkeypatch: pytest.MonkeyPatch, db: Any) -> str:
    from app.config.settings import get_settings
    from app.newsdesk import events

    monkeypatch.setattr(get_settings(), "terminal_uncleared_market_data", "paused")
    monkeypatch.setattr(events, "market_paused", lambda db: False)
    ev = NdEvent(key=f"k:{kind}", kind=kind, title="Bitcoin plunges on encryption warnings", headline="Bitcoin plunges on encryption warnings",
                 summary="", topic="crypto", category="crypto", status="candidate", virality=66.0, label="", parts={}, evidence="price data",
                 facts={"symbol": "BTC"}, sources=[{"name": "New York Times", "url": "https://www.nytimes.com/x"}], first_seen=NOW)
    return events.held_market(db, ev)


def test_an_outlets_story_is_not_held_by_the_licence_pause(monkeypatch: pytest.MonkeyPatch, db: Any) -> None:
    assert "licence pause" not in _held("news", monkeypatch, db)


def test_our_own_measured_move_is_still_held_by_the_licence_pause(monkeypatch: pytest.MonkeyPatch, db: Any) -> None:
    assert "licence pause" in _held("market", monkeypatch, db)


async def test_no_yahoo_chart_while_the_licence_pause_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import get_settings
    from app.newsdesk import clean

    monkeypatch.setattr(get_settings(), "terminal_uncleared_market_data", "paused")

    class NoNetwork:
        async def get(self, *a: Any, **k: Any) -> Any:
            raise AssertionError("Yahoo was called during the licence pause")

    assert await clean.fetch_bars(NoNetwork(), "BTC-USD", NOW) == []  # type: ignore[arg-type]
