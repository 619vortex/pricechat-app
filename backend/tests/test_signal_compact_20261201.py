"""The compact /signal card (owner, 2026-12-01): 60-70% shorter; WAIT unmistakably not a trade; the Kiwi Take never contradicts the
rules; everything else behind Full analysis. The engine (signals.analyze, signalcard.read/store) is unchanged."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest

from app.db.base import utcnow
from app.models.tradingos import TsSignalCard
from app.tradingos import signalcard as sc


def _plan(side: str, lo: float, hi: float, stop: float, tp1: float, hours: float = 20) -> dict:
    return {"side": side, "lo": lo, "hi": hi, "stop": stop, "tp1": tp1, "tp2": tp1 + (tp1 - (lo + hi) / 2) * 0.5, "rr1": 1.8, "rr2": 2.8,
            "lev": [3, 5], "expires": (utcnow() + timedelta(hours=hours)).isoformat()}


INDS = {"rsi": 57.2, "hist": 1.2, "hist_prev": 1.5, "ema20": 1690.1, "ema50": 1675.4, "atr": 12.3, "vol_ratio": 1.2, "support": 1650.2,
        "resistance": 1712.8, "funding": 0.0000125, "volume_24h": 2.1e9, "oi_usd": 1.4e9, "spread": 0.8, "depth": 950000}


def card(verdict: str, price: float, plan: dict | None = None, **data: object) -> TsSignalCard:
    d = {"label": "Hyperliquid Perpetual", "change_24h": 3.27, "tfs": {"15m": "up", "1h": "up", "4h": "flat"}, "inds": INDS, "checks": [],
         "agree": 2, "rules": [13, 13], **data}
    return TsSignalCard(id=7, venue="hyperliquid", coin="ETH", tag="$ETHUSD", timeframe="1h", verdict=verdict, price=price,
                        confidence="Medium" if plan else "", plan=plan, data=d)


def visible(s: str) -> int:
    return len(re.sub(r"<[^>]+>", "", s))


LONG = card("LONG", 1688.2, _plan("LONG", 1695.5, 1702.5, 1672.7, 1751.7))
SHORT = card("SHORT", 1690.0, _plan("SHORT", 1695.5, 1702.5, 1724.9, 1640.1))
WAIT = card("WAIT", 60721.4, None, met={"LONG": [10, 11], "SHORT": [6, 11]},
            triggers={"LONG": ["price back into 60,142.9–60,813.8 (EMA20 ±0.6 ATR, now 0.9 ATR away)"], "SHORT": ["EMA20 below EMA50"]},
            sides={"LONG": [[False, "price back into 60,142.9–60,813.8"]], "SHORT": [[False, "EMA20 below EMA50"]]}, blockers=[])


@pytest.mark.parametrize("c, old", [(LONG, 505), (SHORT, 505), (WAIT, 416)])  # production cards of 1 Dec (ETH 1h LONG, BTC 1h WAIT)
def test_the_card_is_60_to_70_percent_shorter(c: TsSignalCard, old: int) -> None:
    assert visible(sc.text(None, c)) <= old * 0.42


def test_a_trade_card_has_only_the_essentials() -> None:
    t = sc.text(None, LONG)
    assert t.startswith("🟢 <b>LONG ETH 1h</b> · 1,688 · +3.3%") and "Trend up · medium confidence" in t
    assert "Entry  1,696–1,702" in t and "Target 1,752 · Stop 1,673 · R/R 1.8" in t  # zone edges rounded inward, never wider
    for gone in ("RSI", "MACD", "EMA", "funding", "OI", "Vol", "Support", "TP2", "Lev", "Hyperliquid"):
        assert gone not in t, gone
    assert sc.text(None, SHORT).startswith("🔴 <b>SHORT ETH 1h</b>")


def test_wait_is_unmistakably_not_a_trade() -> None:
    t = sc.text(None, WAIT)
    assert t.startswith("⏸ <b>WAIT BTC 1h</b> · no trade".replace("BTC", "ETH")) and "🥝 No trade." in t
    for banned in ("Entry", "Target", "Stop", "R/R", "🟢", "🔴", "onfidence"):
        assert banned not in t, banned
    assert "60,143–60,814" in t and "ATR" not in t  # the condition in plain numbers; the technical bracket is in Full analysis


@pytest.mark.parametrize("c", [LONG, SHORT])
def test_the_kiwi_take_on_a_trade_never_contradicts_it(c: TsSignalCard) -> None:
    take = sc.kiwi_take(c)
    assert "Void after" in take and "No trade" not in take and "wait" not in take.lower()
    other = "short" if c.verdict == "LONG" else "long"
    assert other not in take.lower()
    inside = card(c.verdict, (c.plan["lo"] + c.plan["hi"]) / 2, c.plan)
    assert sc.kiwi_take(inside).startswith("In the entry zone now.") and sc.kiwi_take(c).startswith("Not in the entry zone yet")


@pytest.mark.parametrize("data, start", [
    ({"met": {"LONG": [10, 11], "SHORT": [6, 11]}, "triggers": {"LONG": ["RSI above 50"], "SHORT": []}}, "No trade. Long needs RSI above 50"),
    ({"blockers": ["24h volume $500M (needs $1B)"]}, "No trade either way: 24h volume $500M."),
    ({"note": "the setup rules don't run on this market"}, "No trade: chart read only"),
    ({"met": {"LONG": [11, 12], "SHORT": [3, 12]}, "triggers": {"LONG": ["plan check: resistance at 100.50 within 0.5 ATR"]}},
     "No trade. The long setup fails its plan check: resistance at 100.50 within 0.5 ATR."),
])
def test_the_kiwi_take_on_a_wait_is_always_no_trade(data: dict, start: str) -> None:
    take = sc.kiwi_take(card("WAIT", 100.0, None, **data))
    assert take.startswith(start) and "mACD" not in take and not re.search(r"\b(enter|buy|sell|go long|go short)\b", take, re.I)


def test_full_analysis_has_everything_the_card_dropped() -> None:
    full = sc.details(LONG)
    for part in ("RSI 57", "MACD", "EMA20", "funding", "OI $1,400M", "24h vol", "Support 1,650", "Resistance 1,713", "TP2", "Lev    3–5x", "Entry  1,695.5–1,702.5",
                 "Invalid if price trades", "Trend</b> <code>15m ▲ │ 1h ▲ │ 4h ▬</code>"):
        assert part in full, part
    assert "Setup: LONG 10/11" in sc.details(WAIT)


def test_buttons_full_analysis_and_trade_only_on_a_live_plan() -> None:
    labels = lambda c: [b["text"] for r in sc.buttons(c) for b in r]  # noqa: E731
    assert "📊 Full analysis" in labels(LONG) and "⚡ Trade" in labels(LONG)
    assert "📊 Full analysis" in labels(WAIT) and "⚡ Trade" not in labels(WAIT)


def test_prices_without_needless_decimals() -> None:
    assert [sc.px(v) for v in (60812.44, 1688.2, 23.4123, 0.81234)] == ["60,812", "1,688", "23.41", "0.81234"]
    assert (sc.px(1695.5, "up"), sc.px(1702.5, "down")) == ("1,696", "1,702")
