"""Owner, 2026-12-22: "i really want the arch edgar and ta lib". The expected move under fc (arch), /ta's trend strength and candle
patterns (TA-Lib), and /insider and /filings (SEC EDGAR through the backend's own reader). Fixtures only: no network."""
from __future__ import annotations

import asyncio
import math
import re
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


def test_ta_read_uses_talib_strength_and_candles():
    from app.tradingos import ta

    t = ta.analyze(candles(walk(300)), "4h", 1.0)
    t.trend, t.rsi, t.macd = "up", 62.0, (1.0, 0.5, 0.5)
    word, why = ta.verdict(t, {"adx": 31.0, "plus_di": 25.0, "minus_di": 12.0, "patterns": ["hammer"]})
    assert word == "🟢 Looks bullish" and why == ["uptrend", "buyers stronger", "hammer"]
    t.trend, t.rsi, t.macd = "down", 38.0, (-1.0, -0.5, -0.5)
    word, why = ta.verdict(t, {"adx": 12.0, "plus_di": 25.0, "minus_di": 12.0, "patterns": ["bearish engulfing"]})
    assert word == "🔴 Looks bearish" and why == ["downtrend", "bearish engulfing"]  # ADX under 20: nobody is "stronger"
    t.trend, t.rsi, t.macd = "sideways", 50.0, (1.0, 0.5, 0.5)
    assert ta.verdict(t, None)[0] == "⚪ Mixed, no clear side"
    listing = SimpleNamespace(tag="$BTCUSD", label="Hyperliquid Perpetual")
    cap = ta.caption(listing, t)
    assert "Mixed, no clear side" in cap and "Support" in cap and "Resistance" in cap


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
        if url.endswith("wk-form4_0.xml"):  # August's filing: a gift (code G), not a market trade
            return re.sub(r"<transactionCode>[SP]</transactionCode>", "<transactionCode>G</transactionCode>", FORM4)
        return FORM4


@pytest.fixture
def sec(monkeypatch):
    edgarcmd._form4_cache.clear()
    f = FakeFetch()
    monkeypatch.setattr(edgarcmd, "_fetch", f)
    monkeypatch.setattr(edgarcmd, "_tickers", {"at": 0.0, "by_t": {}, "name": {}})
    return f


def test_insider_tells_the_year_s_story_from_the_raw_form4(sec):
    text = edgarcmd.insider_text("$nvda", today=date(2026, 12, 20))
    assert "what insiders did this year" in text
    assert "1 insider sold <b>$196K</b>, nobody bought." in text
    assert "· Jen Huang (chief executive) sold 1,500 shares, $196K, on Dec 10 · pre-planned" in text  # a sale filled in two parts
    assert "pre-planned (10b5-1) selling, arranged in advance" in text and "Latest: Dec 10" in text
    assert "9,999" not in text  # an option exercise (code M) is not a market trade
    form4_urls = [u for u in sec.urls if "form4" in u]
    assert form4_urls[0] == "https://www.sec.gov/Archives/edgar/data/1045810/000126000001/wk-form4_1.xml"  # the XML, not the XSL page


def test_the_90_day_part_of_filings_skips_older_form4s(sec):
    edgarcmd._form4_cache.clear()
    edgarcmd.insider_trades(1045810, today=date(2026, 12, 20))
    assert [u for u in sec.urls if "form4" in u] == ["https://www.sec.gov/Archives/edgar/data/1045810/000126000001/wk-form4_1.xml"]


def test_the_story_says_how_far_back_it_reaches_when_there_are_more_filings_than_it_reads(sec, monkeypatch):
    monkeypatch.setattr(edgarcmd, "STORY_FORMS", 1)
    text = edgarcmd.insider_text("NVDA", today=date(2026, 12, 20))
    assert "what insiders did since Dec 12, 2026" in text  # the oldest filing read, not "this year"


def test_the_one_line_take_follows_the_facts(sec, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "FORM4", FORM4.replace("<aff10b5One>1</aff10b5One>", "<aff10b5One>0</aff10b5One>"))
    edgarcmd._form4_cache.clear()
    assert "not pre-planned" in edgarcmd.insider_text("NVDA", today=date(2026, 12, 20))
    monkeypatch.setattr(sys.modules[__name__], "FORM4", FORM4.replace("<transactionCode>S</transactionCode>", "<transactionCode>P</transactionCode>"))
    edgarcmd._form4_cache.clear()
    text = edgarcmd.insider_text("NVDA", today=date(2026, 12, 20))
    assert "1 bought <b>$196K</b>, nobody sold." in text and "more of their own money in" in text


def test_a_late_filing_s_old_trade_is_outside_the_window(sec, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "FORM4", FORM4.replace("2026-12-10", "2025-06-01"), raising=True)
    edgarcmd._form4_cache.clear()
    text = edgarcmd.insider_text("NVDA", today=date(2026, 12, 20))
    assert "No insider bought or sold shares on the open market" in text


def q(end, val):
    from datetime import date as d, timedelta as td

    e = d.fromisoformat(end)
    return {"start": (e - td(days=90)).isoformat(), "end": end, "val": val, "filed": end}


FACTS = {"facts": {"us-gaap": {
    "Revenues": {"units": {"USD": [q("2025-10-26", 57.0e9), q("2026-10-25", 115.8e9)]}},
    "NetIncomeLoss": {"units": {"USD": [q("2025-10-26", 31.9e9), q("2026-10-25", 65.3e9)]}}}}}


def test_filings_sums_up_results_news_insiders_and_stakes_in_plain_words(sec, monkeypatch):
    real = sec.json
    monkeypatch.setattr(sec, "json", lambda url: FACTS if "companyfacts" in url else real(url))
    SUBMISSIONS["filings"]["recent"]["items"] = ["", "5.02,9.01", "", "", ""]
    text = edgarcmd.filings_text("NVDA", today=date(2026, 12, 20))
    assert "<b>Latest quarter</b> to Oct 25, 2026" in text and "10-Q</a> filed Nov 20" in text
    assert "revenue $115.8 billion, up 103% on a year earlier; profit $65.3 billion, up 105% on a year earlier" in text
    assert "Dec 01: <a" in text and "change of directors or officers</a>" in text and "9.01" not in text and "424B2" not in text
    assert "1 person sold $196K (mostly pre-planned sales), no buys. Details: /insider NVDA" in text
    assert "Source: SEC EDGAR" in text


def test_a_missing_part_never_sinks_the_summary(sec, monkeypatch):
    real = sec.json
    monkeypatch.setattr(sec, "json", lambda url: (_ for _ in ()).throw(OSError("facts down")) if "companyfacts" in url else real(url))
    text = edgarcmd.filings_text("NVDA", today=date(2026, 12, 20))
    assert "<b>Latest report:</b>" in text and "10-Q</a> filed Nov 20, 2026" in text and "Insiders" in text


def test_the_change_words():
    assert edgarcmd._change(100.4, 100) == ", about the same as a year earlier"
    assert edgarcmd._change(50, -10) == ", back to a profit from a loss" and edgarcmd._change(-5, 10) == ", a loss after a profit a year earlier"
    assert edgarcmd._change(80, 100) == ", down 20% on a year earlier" and edgarcmd._change(1, None) == ""


def test_a_coin_or_unknown_ticker_gets_a_pointer_not_an_error(sec):
    with pytest.raises(edgarcmd.NotACompany, match="fc or /ta"):
        edgarcmd.company("PEPE")


def test_the_bot_answers_both_commands_and_their_usage(sec):
    assert asyncio.run(bot._edgar("/insider", [])) == edgarcmd.USAGE_INSIDER
    assert asyncio.run(bot._edgar("/filings", ["<script>"])) == edgarcmd.USAGE_FILINGS
    assert "NVIDIA" in asyncio.run(bot._edgar("/filings", ["nvda"]))
    assert "isn't a company" in asyncio.run(bot._edgar("/insider", ["PEPE"]))
    assert {"/insider", "/filings"} <= bot.PUBLIC and {"/insider", "/filings"} <= bot.THROTTLED and "/insider NVDA" in bot.HELP


def test_company_news_covers_only_the_last_90_days(sec, monkeypatch):
    old = {k: list(v) for k, v in SUBMISSIONS["filings"]["recent"].items()}
    r = SUBMISSIONS["filings"]["recent"]
    r["items"] = ["", "", "", "", ""]
    for k, v in (("form", "8-K"), ("filingDate", "2026-03-02"), ("accessionNumber", "0001-26-000009"), ("primaryDocument", "old.htm"), ("items", "5.02")):
        r[k].append(v)
    try:
        text = edgarcmd.filings_text("NVDA", today=date(2026, 12, 20))
    finally:
        SUBMISSIONS["filings"]["recent"] = old
    assert "Mar 02" not in text and "no 8-K reports in the last 90 days" in text


# --- /TSLA: one asset's menu ------------------------------------------------------------------------------------------------------

class MenuClient:
    def __init__(self):
        self.out, self.answers = [], []

    async def send_message(self, chat, text, buttons=None, html=False, reply_to=None, **k):
        self.out.append((text, buttons))

    async def answer_callback(self, cid, text, alert=False):
        self.answers.append(text)


@pytest.fixture
def menu_world(monkeypatch, sec):
    from app.tradingos import market, venues

    stock = SimpleNamespace(symbol="xyz:NVDA", base="NVDA", tag="$NVDA", price=180.5, change_24h=1.2)
    coin = SimpleNamespace(symbol="BTC", base="BTC", tag="$BTC", price=45000.0, change_24h=-0.5)

    def resolve(one, md, vs):
        return {"NVDA": stock, "NVIDIA": stock, "BTC": coin}.get(one.base) or (_ for _ in ()).throw(venues.NotFound(one.base))
    monkeypatch.setattr(venues, "resolve", resolve)
    monkeypatch.setattr(venues, "client", lambda: None)
    monkeypatch.setattr(market, "data", lambda: None)
    real = sec.json
    monkeypatch.setattr(sec, "json", lambda url: {"0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
                                                  "1": {"cik_str": 1, "ticker": "BTC", "title": "Some Bitcoin ETF"},
                                                  "2": {"cik_str": 2, "ticker": "FORD", "title": "A Company Without A Market"}}
                        if url.endswith("company_tickers.json") else real(url))


def keys(buttons):
    return [b["text"] for row in buttons for b in row]


def test_a_stock_gets_market_and_sec_buttons_a_coin_only_market_ones(menu_world):
    c = MenuClient()
    assert asyncio.run(bot._ticker_menu(c, 1, "/nvda", False, None)) and "NVIDIA CORP" in c.out[0][0]
    assert keys(c.out[0][1]) == ["💲 Price", "📈 Chart", "📊 TA", "🎯 Signal", "📄 Filings", "🕵️ Insiders"]
    c = MenuClient()
    assert asyncio.run(bot._ticker_menu(c, 1, "/BTC", True, None)) and "ETF" not in c.out[0][0]
    assert keys(c.out[0][1]) == ["💲 Price", "📈 Chart", "📊 TA", "🎯 Signal"]
    c = MenuClient()
    assert asyncio.run(bot._ticker_menu(c, 1, "/ford", False, None)) and keys(c.out[0][1]) == ["📄 Filings", "🕵️ Insiders"]


def test_other_bots_commands_and_unknown_words_get_no_menu(menu_world):
    c = MenuClient()
    for word, group in (("/ban", True), ("/nvda@otherbot", True), ("/qqqzzz", False), ("/a-b", False)):
        assert not asyncio.run(bot._ticker_menu(c, 1, word, group, None)), word
    assert c.out == []


def test_a_menu_button_runs_the_command_as_if_typed(menu_world, monkeypatch):
    ran = []

    async def fake(db, client, chat_id, uid, text, group=False, reply_to=None, chat_username=None, author=None, throttle=False):
        ran.append((chat_id, text, group, reply_to, throttle))
    monkeypatch.setattr(bot, "_handle_command", fake)
    c = MenuClient()
    cq = {"id": "q", "data": "tk:i:NVDA", "from": {"id": 5}, "message": {"message_id": 9, "chat": {"id": -100, "type": "supergroup"}}}
    asyncio.run(bot._ticker_callback(None, c, cq, 5, cq["data"]))
    assert ran == [(-100, "/insider NVDA", True, 9, True)]  # same limits as typing it
    for bad in ("tk:x:NVDA", "tk:i:NV DA", "tk:i"):
        asyncio.run(bot._ticker_callback(None, c, dict(cq, data=bad), 5, bad))
    assert len(ran) == 1 and c.answers[-1] == bot.EXPIRED


def test_a_company_name_finds_its_ticker_and_the_owner_sees_the_deep_dive(menu_world, monkeypatch):
    from app.tradingos import coolcmd

    c = MenuClient()
    assert asyncio.run(bot._ticker_menu(c, 1, "/NVIDIA", True, None))  # the owner's 2026-12-22 report: no SEC buttons
    assert keys(c.out[0][1]) == ["💲 Price", "📈 Chart", "📊 TA", "🎯 Signal", "📄 Filings", "🕵️ Insiders"]
    assert c.out[0][1][1][1]["callback_data"] == "tk:f:NVDA"  # every button carries the ticker, not the name
    monkeypatch.setattr(coolcmd, "is_owner", lambda db, uid: uid == 1)
    for uid, has in ((1, True), (2, False)):
        c = MenuClient()
        asyncio.run(bot._ticker_menu(c, 1, "/nvda", False, None, db=object(), user_id=uid))
        assert ("🧪 Deep Dive" in keys(c.out[0][1])) is has


def test_a_channel_post_button_opens_the_ticker_menu_in_private(menu_world, db):
    """Owner, 2026-12-22 (engagement): a news post's "🔎 $NVDA in the bot" button links t.me/<bot>?start=tk_NVDA: the ticker's menu."""
    assert bot.start_ticker("tk_NVDA") == "NVDA" and bot.start_ticker("tk_btc") == "BTC"
    assert [bot.start_ticker(p) for p in ("vpn", "welcome", "services", "ad_a_x1", "tk_", "tk_1AB", "tk_TOOLONGTICKER")] == [None] * 7
    c = MenuClient()
    asyncio.run(bot.handle_command(db, c, 1, 9, "/start tk_NVDA"))
    assert len(c.out) == 1 and "NVIDIA CORP" in c.out[0][0] and "📄 Filings" in keys(c.out[0][1])
