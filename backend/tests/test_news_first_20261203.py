"""Owner, 2026-12-03 URGENT: "Restore the previous news-first editorial approach. Disable MARKET_FIRST. Restore broad, interesting news
coverage. Limit routine market alerts to approximately three per day. Combine correlated movements. Publish significant verified breaking
news on both Telegram and X. Keep the V4 graphics." These pin the restored policy."""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.newsdesk import NdTelegramPost, NdTelegramSettings
from app.newsdesk import events, marketlane as ml, telegram as tgl, tgformat
from tests.test_market_first_20261129 import TUE, Bot, FakeReader, _run
from tests.test_newsdesk_hardblock import BETWEEN, _desk, _news  # noqa: F401 - the fixture


# --- the switches ----------------------------------------------------------------------------------------------------------------------------


def test_market_alerts_have_their_own_switch_apart_from_market_first() -> None:
    s = SimpleNamespace(terminal_market_first="off", terminal_market_alerts="live")
    assert ml.mode(s) == "live" and tgformat.mode(s) == "off"  # alerts on the channel, market-first's news rules and format off
    assert ml.mode(SimpleNamespace(terminal_market_first="live", terminal_market_alerts="")) == "live"  # unset: as before
    assert ml.mode(SimpleNamespace(terminal_market_first="live", terminal_market_alerts="off")) == "off"


# --- about three routine market alerts a day, correlated moves together ------------------------------------------------------------------------


def _st(posts: list[tuple[float, bool]], last: float | None = None) -> dict[str, Any]:
    return {"lane_posts": [[t, m] for t, m in posts], **({"last_post_at": last} if last else {})}


def test_three_routine_alerts_a_day_two_hours_apart_and_two_majors_more() -> None:
    now = TUE
    t = now.timestamp()
    assert ml._budget(_st([]), now, False) == ""
    assert "hours ago" in ml._budget(_st([(t - 3600, False)], t - 3600), now, False)  # under two hours since the last alert
    three = [(t - 20 * 3600, False), (t - 12 * 3600, False), (t - 5 * 3600, False)]
    assert "3 routine market alerts in 24 hours" in ml._budget(_st(three, t - 5 * 3600), now, False)
    assert ml._budget(_st(three, t - 5 * 3600), now, True) == ""  # a major move is still told
    majors = three + [(t - 4 * 3600, True), (t - 3 * 3600, True)]
    assert "2 major market alerts" in ml._budget(_st(majors, t - 3 * 3600), now, True)
    assert "minutes ago" in ml._budget(_st(three, t - 600), now, True)  # 45 minutes after any alert, even for a major


def test_the_lanes_post_times_so_far_count_after_the_change() -> None:
    t = TUE.timestamp()
    state = {"posted": {"BTC": [t - 3600 * 5, t - 3600 * 3], "ETH": [t - 3600 * 4]}}
    assert "3 routine" in ml._budget(state, TUE, False)
    assert len(state["lane_posts"]) == 3


def test_a_move_back_within_twelve_hours_is_not_posted_unless_major_and_bigger() -> None:
    btc = ml.INSTRUMENTS["BTC"]

    def mv(pct: float, major: bool = False) -> ml.Move:
        return ml.Move(btc, "4h", pct, 60000, 60000, TUE, 2.5, None, major=major)

    state = {"last": {"BTC": {"at": (TUE - timedelta(hours=4)).timestamp(), "pct": -10.7, "window": "4h"}}}
    keep, drop = ml.screen(state, [mv(+8.4, major=True)], TUE)
    assert not keep and "move back" in drop[0][1]  # Ether -10.7% then +8.4% (messages 264 and 270)
    keep, _ = ml.screen(state, [mv(+11.0, major=True)], TUE)
    assert keep


@pytest.fixture
def live(db: Session, monkeypatch: pytest.MonkeyPatch) -> Any:
    s = get_settings()
    monkeypatch.setattr(s, "terminal_market_first", "off")
    monkeypatch.setattr(s, "terminal_market_alerts", "preview")
    monkeypatch.setattr(s, "terminal_levels_format", "off")
    from app import alerts

    monkeypatch.setattr(alerts, "owner_chat", lambda db: "6359691272")
    return s


def test_correlated_moves_wait_ten_minutes_and_go_out_as_one_post(db: Session, live: Any) -> None:
    r = {"BTC": 60000.0, "ETH": 1700.0}
    later = {"BTC": 56000.0, "ETH": 1560.0}
    bot = Bot()
    _run(db, live, FakeReader(r, {"BTC": later["BTC"], "ETH": 1700.0}, now=TUE), bot=bot)  # Bitcoin first
    assert bot.sent == []  # gathering
    t2 = TUE + timedelta(minutes=11)
    _run(db, live, FakeReader(r, later, now=t2), now=t2, bot=bot)  # Ether has followed
    assert len(bot.sent) == 1 and "Ethereum and Bitcoin plunge" in bot.sent[0]["caption"]  # the bigger move leads; Bitcoin is on the same card
    row = ml.state_row(db)
    assert {"BTC", "ETH"} <= set((row.state or {}).get("last", {}))  # both told in the one post


# --- news first ------------------------------------------------------------------------------------------------------------------------------


def test_market_alerts_never_use_up_the_news_count(db: Session) -> None:
    now = TUE
    for i in range(10):
        db.add(NdTelegramPost(story_link=f"lane:{i}", title="t", headline="h", text="", source="Hyperliquid", sources=[], fingerprint=f"f{i}",
                              status="delivered", writer="market-lane", chat="@c", message_id=300 + i, created_at=now - timedelta(minutes=30 + i),
                              updated_at=now))
    db.commit()
    s = NdTelegramSettings(id=1, enabled=True, max_per_day=6, gap_minutes=45, state={})
    assert tgl.over_limit(db, s, now) is None  # ten market alerts, no news yet: the news lane may post


def test_war_news_is_in_scope_and_gossip_is_not() -> None:
    def ev(h: str) -> SimpleNamespace:
        return SimpleNamespace(headline=h, title=h, summary="", category="politics", facts={}, evidence="two outlets", label="",
                               sources=[{"name": "X", "url": "https://example.com/a"}], first_seen=TUE, kind="news")

    for h in ("German embassy in Kyiv damaged as eight killed in Russian drone attacks, Ukraine says",
              "Four hurt in Saudi Arabia as debris from Houthi missile hits Riyadh tower",
              "Russian missile strike on Kharkiv bus station kills at least 6"):
        assert tgformat.news_problem(None, ev(h), TUE) == "", h
    assert "outside the channel's news scope" in tgformat.news_problem(None, ev("Hippo escapes zoo and wanders through town"), TUE)


@pytest.mark.parametrize("title,topic", [
    ("US imposes sweeping sanctions on Russian oil exports", "geopolitics"),
    ("Binance halts withdrawals after $400 million hack", "hack"),
])
def test_significant_verified_news_breaks_when_switched_on(db: Session, monkeypatch: pytest.MonkeyPatch, title: str, topic: str) -> None:
    monkeypatch.setattr(get_settings(), "newsdesk_significant_breaking", "on")
    ev = _news(db, "s1", title, 74, ["Financial Times", "Bloomberg"], age_min=20, now=BETWEEN, topic=topic)
    got = events.release(db, BETWEEN, events.policy({}))
    assert got is not None and got.id == ev.id and got.slot == "breaking" and ev.facts["editor"]["tier"] in ("significant", "major"), title


def test_a_single_outlet_still_waits_for_the_slot(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "newsdesk_significant_breaking", "on")
    ev = _news(db, "s2", "US imposes sweeping sanctions on Russian oil exports", 74, ["Bloomberg"], age_min=20, now=BETWEEN,
               evidence="one outlet")
    got = events.release(db, BETWEEN, events.policy({}))
    assert got is None or got.slot != "breaking" or got.id != ev.id
