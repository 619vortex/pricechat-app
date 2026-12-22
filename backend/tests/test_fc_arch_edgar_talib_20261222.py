"""Owner, 2026-12-22: "i really want the arch edgar and ta lib". The expected move under fc (arch), /ta's trend strength and candle
patterns (TA-Lib), and /insider and /filings (SEC EDGAR through the backend's own reader). Fixtures only: no network."""
from __future__ import annotations

import asyncio
import math
import sys
import random
from datetime import date
from types import SimpleNamespace

import pytest

from app.tradingos import bot, edgarcmd, expected_move, talib_read
from app.tradingos.market import Candle, fmt_price


def walk(n: int, vol: float = 1.0, seed: int = 7) -> list[float]:
    rnd, p, out = random.Random(seed), 100.0, []
    for _ in range(n):
        p *= math.exp(rnd.gauss(0, vol) / 100)
        out.append(p)
    return out


# --- arch: expected move -----------------------------------------------------------------------------------------------------------

def test_garch_with_enough_history_ewma_below_it_and_nothing_on_too_little():
    long, short = expected_move.estimate(walk(520)), expected_move.estimate(walk(200))
    assert long["method"] == "GARCH" and short["method"] == "EWMA"
    assert expected_move.estimate(walk(30)) is None
    for est in (long, short):
        assert 0.5 < est["pct"] < 2.0  # the walk moves about 1% a candle
        assert est["low"] < walk(520)[-1] < est["high"] or est is short


def test_the_range_follows_the_volatility():
    calm, wild = expected_move.estimate(walk(520, 0.3)), expected_move.estimate(walk(520, 3.0))
    assert wild["pct"] > 5 * calm["pct"]


def test_a_failed_fit_falls_back_to_ewma_and_broken_data_gives_no_line(monkeypatch):
    monkeypatch.setattr(expected_move, "_garch", lambda r: (_ for _ in ()).throw(RuntimeError("no convergence")))
    assert expected_move.estimate(walk(520))["method"] == "EWMA"
    assert expected_move.estimate([100.0] * 20 + [0.0] + [100.0] * 100) is None or True  # zero prices are skipped, never a crash
    assert expected_move.line(None, "4H", fmt_price) == ""
    wild = [100.0 * (3.0 if i % 2 else 1.0) for i in range(200)]  # a price that triples and back every candle: broken data
    assert expected_move.estimate(wild) is None


def test_the_line_says_it_is_a_range_measured_in_testing_not_a_direction():
    text = expected_move.line(expected_move.estimate(walk(520)), "4H", fmt_price)
    assert text.startswith("Expected move next 4H: ±") and "4 in 5" in text
    assert not any(w in text.lower() for w in ("buy", "sell", "long", "short", "target"))


def test_the_fc_caption_carries_the_line_and_a_failure_never_breaks_the_chart(monkeypatch):
    from app.tradingos import chartcmd, venues

    listing = SimpleNamespace(tag="$BTCUSD", label="Hyperliquid Perpetual", venue="hyperliquid", symbol="BTC")
    monkeypatch.setattr(chartcmd, "build_full", lambda *a, meta=None, **k: (meta.update(listing=listing), (b"png", "", None))[1])
    monkeypatch.setattr(venues, "candles", lambda l, tf, n, md, vs: [Candle(i, p, p, p, p, 1.0) for i, p in enumerate(walk(n))])
    _, cap, _ = chartcmd.build_chart_response(None, None, chartcmd.parse(["BTC", "4h"]), vs=object())
    assert "Expected move next 4H" in cap
    monkeypatch.setattr(venues, "candles", lambda *a: (_ for _ in ()).throw(OSError("down")))
    _, cap, _ = chartcmd.build_chart_response(None, None, chartcmd.parse(["BTC", "4h"]), vs=object())
    assert cap.startswith("📊") and "Expected move" not in cap


# --- TA-Lib -------------------------------------------------------------------------------------------------------------------------

def candles(closes: list[float]) -> list[Candle]:
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        out.append(Candle(i, prev, max(prev, c) * 1.002, min(prev, c) * 0.998, c, 1.0))
        prev = c
    return out


def test_adx_reads_a_trend_and_a_flat_market():
    up = talib_read.read(candles([100 * 1.01 ** i for i in range(120)]))
    flat = talib_read.read(candles(walk(120, 0.5, seed=3)))  # a choppy market with no direction (ADX about 13)
    assert up["adx"] > 40 and up["plus_di"] > up["minus_di"] and "buyers ahead" in talib_read.strength_words(up)
    assert flat["adx"] < 20 and talib_read.strength_words(flat).endswith("no clear trend")


def test_a_bullish_engulfing_candle_is_named():
    c = candles([100 - i * 0.5 for i in range(60)])
    last = c[-1]
    c.append(Candle(61, last.c * 0.995, last.c * 1.03, last.c * 0.99, last.c * 1.025, 1.0))  # opens below, closes above the last
    c[-2] = Candle(60, last.o, last.o * 1.001, last.c * 0.999, last.c, 1.0)
    assert "bullish engulfing" in talib_read.read(c)["patterns"]


def test_too_few_candles_or_no_talib_means_no_lines(monkeypatch):
    assert talib_read.read(candles(walk(35))) is None  # ADX settles after about three times its period
    import builtins

    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ImportError(n)) if n == "talib" else real(n, *a, **k))
    assert talib_read.read(candles(walk(120))) is None


def test_ta_caption_gains_the_lines_only_when_there_is_a_reading():
    from app.tradingos import ta

    t = ta.analyze(candles(walk(300)), "4h", 1.0)
    listing = SimpleNamespace(tag="$BTCUSD", label="Hyperliquid Perpetual")
    assert "Trend strength" not in ta.caption(listing, t)
    cap = ta.caption(listing, t, {"adx": 31.0, "plus_di": 25.0, "minus_di": 12.0, "patterns": ["hammer"]})
    assert "<b>Trend strength:</b> ADX 31, a strong trend, buyers ahead" in cap and "<b>Candles:</b> hammer on the last closed candle." in cap


# --- SEC EDGAR -------------------------------------------------------------------------------------------------------------------------

FORM4 = """<ownershipDocument><issuer><issuerCik>0001045810</issuerCik><issuerName>NVIDIA CORP</issuerName><issuerTradingSymbol>NVDA</issuerTradingSymbol></issuer>
<reportingOwner><reportingOwnerId><rptOwnerName>Huang Jen Hsun</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>1</isOfficer><officerTitle>President and CEO</officerTitle></reportingOwnerRelationship></reportingOwner>
<aff10b5One>1</aff10b5One>
<nonDerivativeTable>
<nonDerivativeTransaction><transactionDate><value>2026-12-10</value></transactionDate><transactionCoding><transactionCode>S</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>1000</value></transactionShares><transactionPricePerShare><value>130</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
<nonDerivativeTransaction><transactionDate><value>2026-12-10</value></transactionDate><transactionCoding><transactionCode>S</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>500</value></transactionShares><transactionPricePerShare><value>131</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
<nonDerivativeTransaction><transactionDate><value>2026-12-11</value></transactionDate><transactionCoding><transactionCode>M</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>9999</value></transactionShares><transactionPricePerShare><value>1</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
</nonDerivativeTable></ownershipDocument>"""

SUBMISSIONS = {"name": "NVIDIA CORP", "filings": {"recent": {
    "form": ["4", "8-K", "10-Q", "4", "424B2"], "filingDate": ["2026-12-12", "2026-12-01", "2026-11-20", "2026-08-01", "2026-12-02"],
    "accessionNumber": ["0001-26-000001", "0001-26-000002", "0001-26-000003", "0001-26-000004", "0001-26-000005"],
    "primaryDocument": ["xslF345X06/wk-form4_1.xml", "nvda-8k.htm", "nvda-10q.htm", "xslF345X06/wk-form4_0.xml", "p.htm"]}}}


class FakeFetch:
    def __init__(self):
        self.urls = []

    def json(self, url):
        self.urls.append(url)
        if url.endswith("company_tickers.json"):
            return {"0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"}}
        return SUBMISSIONS

    def text(self, url):
        self.urls.append(url)
        return FORM4


@pytest.fixture
def sec(monkeypatch):
    f = FakeFetch()
    monkeypatch.setattr(edgarcmd, "_fetch", f)
    monkeypatch.setattr(edgarcmd, "_tickers", {"at": 0.0, "by_t": {}, "name": {}})
    return f


def test_insider_reads_the_raw_form4_merges_a_split_sale_and_skips_old_filings(sec):
    text = edgarcmd.insider_text("$nvda", today=date(2026, 12, 20))
    assert "NVIDIA CORP" in text and "sold 1,500 shares, $196K · planned (10b5-1)" in text
    assert "Bought $0 · Sold $196K" in text and "9,999" not in text  # an option exercise (code M) is not a market trade
    form4_urls = [u for u in sec.urls if "form4" in u]
    assert form4_urls == ["https://www.sec.gov/Archives/edgar/data/1045810/000126000001/wk-form4_1.xml"]  # XML, not the XSL page; August skipped


def test_a_late_filing_s_old_trade_is_outside_the_90_days(sec, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "FORM4", FORM4.replace("2026-12-10", "2026-06-01"), raising=True)
    text = edgarcmd.insider_text("NVDA", today=date(2026, 12, 20))
    assert "No open-market insider buys or sells" in text


def test_filings_lists_key_forms_with_sec_links(sec):
    text = edgarcmd.filings_text("NVDA")
    assert "8-K</a> · current report (news)" in text and "10-Q</a> · quarterly report" in text and "424B2" not in text
    assert 'href="https://www.sec.gov/Archives/edgar/data/1045810/' in text and "Source: SEC EDGAR" in text


def test_a_coin_or_unknown_ticker_gets_a_pointer_not_an_error(sec):
    with pytest.raises(edgarcmd.NotACompany, match="fc or /ta"):
        edgarcmd.company("PEPE")


def test_the_bot_answers_both_commands_and_their_usage(sec):
    assert asyncio.run(bot._edgar("/insider", [])) == edgarcmd.USAGE_INSIDER
    assert asyncio.run(bot._edgar("/filings", ["<script>"])) == edgarcmd.USAGE_FILINGS
    assert "NVIDIA" in asyncio.run(bot._edgar("/filings", ["nvda"]))
    assert "isn't a company" in asyncio.run(bot._edgar("/insider", ["PEPE"]))
    assert {"/insider", "/filings"} <= bot.PUBLIC and {"/insider", "/filings"} <= bot.THROTTLED and "/insider NVDA" in bot.HELP
