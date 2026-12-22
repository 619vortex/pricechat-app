"""/ta <coin> (2026-12-01): a basic 4H technical analysis. One chart, plain text, no trade plan."""

from __future__ import annotations

import io
import math
import re

import pytest
from PIL import Image
from sqlalchemy.orm import Session

from app.tradingos import bot, ta
from app.tradingos.market import Candle, MarketError
from tests.test_bot_commands import StudyMD
from tests.test_bot_declutter_20261201 import EMOJI, ask, body, md, ref, visible  # noqa: F401 - fixtures

H4 = 14_400_000
TRADE_WORDS = re.compile(r"\b(entry|entries|enter|stop|stop[- ]loss|sl|tp\d?|take[- ]profit|target|targets|buy|sell|long|short|leverage|r/r)\b", re.I)


def zigzag(n: int = 330, base: float = 100.0, drift: float = 0.3, amp: float = 3.0, period: int = 24) -> list[Candle]:
    """A rising (drift > 0) or falling zigzag: clean swing highs and lows every half period."""
    out, t0 = [], 1_700_000_000_000
    for i in range(n):
        mid = base + drift * i + amp * math.sin(2 * math.pi * i / period)
        nxt = base + drift * (i + 1) + amp * math.sin(2 * math.pi * (i + 1) / period)
        o, c = mid, nxt
        out.append(Candle(t0 + i * H4, o, max(o, c) + 0.2, min(o, c) - 0.2, c, 1000.0 + (i % 7) * 50))
    return out


def test_uptrend_reads_as_higher_highs_and_higher_lows_with_levels_and_a_rising_line() -> None:
    t = ta.analyze(zigzag(), "4h", 2.0)
    assert t.trend == "up"
    assert t.structure == "higher highs and higher lows"
    assert t.supports and all(lv.price < t.price for lv in t.supports)
    assert all(lv.price > t.price for lv in t.resistances)
    rising = [ln for ln in t.lines if ln.support]
    assert rising and rising[0].slope > 0 and rising[0].touches >= 2
    assert "Uptrend" in ta.summary(t) or "resistance" in ta.summary(t) or "support" in ta.summary(t)


def test_downtrend_mirrors() -> None:
    t = ta.analyze(zigzag(321, drift=-0.3, base=200.0), "4h")  # ends near a swing high, so near the falling line
    assert t.trend == "down" and t.structure == "lower highs and lower lows"
    assert any(not ln.support and ln.slope < 0 for ln in t.lines)


def test_levels_are_clustered_and_spaced_by_an_atr() -> None:
    piv = [ta.Pivot(i, px, False) for i, px in enumerate([90.0, 90.3, 90.1, 85.0, 84.9, 80.0])]
    sup, res = ta.cluster_levels(piv, 100.0, 2.0)
    assert [round(lv.price, 1) for lv in sup] == [90.1, 85.0]  # 90/90.3/90.1 merge; nearest first
    assert sup[0].touches == 3 and res == []


def test_a_trendline_the_price_closed_through_is_broken() -> None:
    c = zigzag(200)
    c = c[:-3] + [Candle(x.t, x.o * 0.85, x.h * 0.85, x.l * 0.85, x.c * 0.85, x.v) for x in c[-3:]]  # a sudden drop
    t = ta.analyze(c, "4h")
    assert any(ln.support and ln.broken for ln in t.lines) or not any(ln.support for ln in t.lines)


def test_too_little_history_is_a_clear_message() -> None:
    with pytest.raises(MarketError, match="Not enough"):
        ta.analyze(zigzag(30), "4h")


def test_caption_is_simple_text_without_trade_words_and_one_emoji() -> None:
    class L:
        tag, label, quote = "$BTCUSD", "Hyperliquid Perpetual", "USD"

    for c in (zigzag(), zigzag(drift=-0.3, base=200.0), zigzag(drift=0.0)):
        cap = ta.caption(L(), ta.analyze(c, "4h", 1.5))
        text = visible(cap)
        assert len(EMOJI.findall(text)) <= 2, text  # the title and the read's colour
        assert not TRADE_WORDS.search(text), TRADE_WORDS.search(text)
        # owner, 2026-12-22: "a very basic text, support, resistance, and opinion ... no bullshit texts"
        assert "Support" in text and "Resistance" in text and re.search(r"(Looks|Leans) (bullish|bearish)|Mixed, no clear side", text)
        assert not re.search(r"Momentum|Structure|Trendlines|Volume|Summary", text)
        assert len(cap.splitlines()) <= 7 and len(cap) <= 420


def test_chart_renders_a_png_with_and_without_a_forming_candle() -> None:
    c = zigzag()
    t = ta.analyze(c[:-1], "4h", 1.0, live=c[-1].c)
    for forming in (None, c[-1]):
        png = ta.render(c[:-1], t, "$BTCUSD · 4H", "Technical analysis · Hyperliquid Perpetual", "Hyperliquid Perpetual", forming=forming)
        im = Image.open(io.BytesIO(png))
        assert im.format == "PNG" and im.size[0] == ta.W


def test_clip_and_spread_helpers() -> None:
    runs = ta._clip([(0, -50), (10, 50), (20, 150)], 0, 100)
    assert runs == [[(5.0, 0), (10, 50), (15.0, 100)]]
    ys = ta._spread([50.0, 52.0, 54.0], 20, 0, 200)
    assert all(b - a >= 19.9 for a, b in zip(sorted(ys), sorted(ys)[1:]))
    assert ta.nice_ticks(58_123, 75_900)[:2] == [60_000, 62_500] or ta.nice_ticks(58_123, 75_900)[0] % 1000 == 0


def test_ta_command_sends_one_chart_with_the_analysis(db: Session, md: StudyMD, ref: None) -> None:  # noqa: F811
    sent = ask(db, "/ta BTC", group=True)
    photos = [x for x in sent if x[0] == "photo"]
    assert len(photos) == 1 and len(sent) == 1
    cap = visible(body(photos[0][2]))
    assert "4H technical analysis" in cap and not TRADE_WORDS.search(cap)


def test_ta_usage_and_timeframe(db: Session, md: StudyMD) -> None:  # noqa: F811
    assert "Usage: /ta BTC" in ask(db, "/ta")[0][2]
    sent = ask(db, "/ta ETH 1d")
    assert any(x[0] == "photo" and "1D technical analysis" in x[2] for x in sent)


def test_ta_is_listed_and_throttled() -> None:
    assert "/ta" in bot.PUBLIC and "/ta" in bot.THROTTLED and "/ta" in bot.HEAVY and "/ta BTC" in bot.HELP
    assert any(c == "ta" for c, _ in bot.MENU_GROUP)  # the private menu was cut to the essentials (2026-12-08); /ta is in /help


def test_plain_ta_without_the_slash() -> None:
    f = bot.fc_command
    assert f("TA BTC") == "/ta BTC" and f("ta btc") == "/ta btc" and f("Ta $wif 1h") == "/ta wif 1h" and f("TA KAS") == "/ta KAS"
    assert f("ta gold") == "/ta gold"
    for chat in ("ta", "ta mate", "ta for that", "TA BTC looks good today", "ta btc please", "data BTC"):
        assert f(chat) is None, chat
