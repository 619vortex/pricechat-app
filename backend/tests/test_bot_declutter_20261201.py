"""Bot declutter (owner, 2026-12-01): "Audit every bot command for unnecessary information and visual clutter. Make interactions faster,
simpler and more entertaining." The same rules as the compact /signal card: the answer first, short replies, prices without needless
decimals (signalcard.px), no repeated information, emojis only as markers, one footer line, /help short and grouped (the trading
commands one tap away). Presentation only: no engine, decision or trading limit changes. Measured before/after numbers are in
docs/telegram/bot-audit-2026-12-01.md. No network: the fake Hyperliquid from the trading tests."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.tradingos import bot, indicators as ind, market, weekly
from tests.test_bot_commands import StudyMD
from tests.test_trading_os import FakeTG, flat, kiwi, uptrend_pullback

EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")  # pictographs (arrows and ▲▼ markers are not counted)
FOOTER_LINK = "4% off Hyperliquid fees: https://api.pricechat.live/api/r/footer?src=tg"


def visible(t: str) -> str:
    return re.sub(r"<[^>]+>", "", t).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")


def body(t: str) -> str:
    """The reply without its footer (the footer is measured on its own)."""
    return t.split("\n\n📢 Signals:")[0].split("\n\n🤖 Price Chat bot:")[0]


def lines(t: str) -> list[str]:
    return [x for x in visible(t).splitlines() if x.strip()]


@pytest.fixture
def md(monkeypatch: pytest.MonkeyPatch) -> StudyMD:
    f = StudyMD({"BTC": uptrend_pullback(400, 60000.0), "ETH": uptrend_pullback(400, 3000.0), "SOL": uptrend_pullback(400, 150.0), "FLAT": flat(400)})
    monkeypatch.setattr(market, "_shared", f)
    monkeypatch.setattr(weekly, "coingecko_global", lambda http=None: None)
    weekly._cache.clear()
    return f


@pytest.fixture
def ref(db: Session) -> None:
    from app.tradingbot.service import settings as earn_settings

    earn_settings(db).referral_url = "https://app.hyperliquid.xyz/join/KIWI"
    db.commit()


def ask(db: Session, text: str, group: bool = False, uid: int = 9) -> list[tuple]:
    tg = FakeTG()
    asyncio.run(bot.handle_command(db, tg, -100 if group else uid, uid, bot.fc_command(text) or text, group=group, reply_to=5 if group else None))
    return tg.sent


# measured 2026-12-01 with these fakes (visible characters, footer included): before → budget (after + a little room)
# /help 850 -> 880 (2026-12-08): the Market Battles section, /aiwithdraw and the open-trades line were added, the trading line went
# /help 880 -> 935 (2026-12-22): the owner asked for /insider and /filings (SEC EDGAR); one line under Charts.
# /help 935 -> 960 (2026-12-22): "/TSLA · buttons for any ticker", the owner's one-tap menu.
BUDGET = {"/help": (2005, 960), "/start": (718, 500), "/markets": (353, 320), "/chart BTC 1h": (684, 600), "/record": (411, 400),
          "/connect": (596, 470), "/idea BTC long tp 70000 inv 50000 breakout soon": (285, 270), "/indicator BTC": (232, 230),
          "/price BTC": (126, 125), "/markets weekly": (1096, 960)}


@pytest.mark.parametrize("cmd", list(BUDGET))
def test_every_reply_is_shorter_than_before(db: Session, md: StudyMD, ref: None, cmd: str) -> None:
    before, budget = BUDGET[cmd]
    sent = ask(db, cmd)
    text = "\n\n".join(visible(x[2]) for x in sent)
    assert len(text) <= budget < before, (cmd, len(text), text)


def test_help_is_short_grouped_and_the_trading_commands_are_one_tap_away(db: Session, md: StudyMD, ref: None) -> None:
    text = ask(db, "/help")[-1][2]
    assert len(lines(text)) <= 26 and len(EMOJI.findall(body(text))) <= 3  # was 49 lines and 12 emojis
    for head in ("Market data", "Charts", "Technical analysis", "AI committee", "Market Battles", "Alerts and ideas"):
        assert f"<b>{head}</b>" in text
    # owner, 2026-12-08: trading isn't promoted: no trading section, no Hyperliquid pitch (was once, at the top)
    assert "Trading bot" not in text and "4% off Hyperliquid fees" not in text
    assert "/warn" not in text and "mute" not in text  # admin tools aren't listed (the bot never mutes since 2026-11-10)
    trading = ask(db, "/help trading")[-1][2]  # still answered when asked for
    for c in ("/status", "/connect", "/positions", "/pnl", "/long", "/short", "/close", "/closeall", "/sl", "/tp", "/pause", "/mainnet"):
        assert c in trading, c
    assert "nothing trades without your Confirm" in trading


def test_one_footer_line_under_command_replies_and_none_on_the_signal_card(db: Session, md: StudyMD, ref: None) -> None:
    for cmd, group in (("/price BTC", True), ("/markets", True), ("/indicator BTC", True), ("/record", True), ("/moon", False)):
        text = ask(db, cmd, group=group)[-1][2]
        foot = text[len(body(text)):]
        assert foot == f"\n\n📢 Signals: @botpricechat · {FOOTER_LINK}", (cmd, foot)  # owner rule: channel + referral, now one line
    fc = ask(db, "fc btc", group=True)[-1][2]
    # owner, 2026-12-22 ("do the 1/2/3 ... arch"): the title, then the expected move (expected_move.py), then the footer
    assert fc.endswith(f"🤖 Price Chat bot: @botpricechat · {FOOTER_LINK}") and len(lines(fc)) == 3
    assert lines(fc)[1].startswith("Expected move next 4H: ±"), fc
    card = ask(db, "/signal FLAT", group=True)[-1][2]
    assert "@botpricechat" not in card and "4% off" not in card  # owner, 2026-11-12: the card carries no promotional footer


def test_prices_have_no_needless_decimals(db: Session, md: StudyMD, ref: None) -> None:
    price = body(ask(db, "/price BTC")[-1][2])
    assert re.fullmatch(r"<b>\$BTC</b>  \d{2},\d{3}  (▲ |▼ )?\d+\.\d% 24h", price), price  # 60,044 (was 60,044.5)
    for cmd in ("/markets", "/chart BTC 1h", "/market BTC"):
        text = visible(body(ask(db, cmd)[-1][2]))
        assert not re.search(r"\b\d{1,3},\d{3}\.\d\b", text), (cmd, text)  # no "60,044.5"
        assert "$60,044,490,000" not in text
    assert "target 70,000 · invalid below 50,000" in ask(db, "/idea BTC long tp 70000 inv 50000 breakout soon")[-1][2]


def test_the_chart_caption_leads_with_the_answer(db: Session, md: StudyMD, ref: None) -> None:
    cap = body(next(x for x in ask(db, "/chart BTC 1h", group=True) if x[0] == "photo")[2])
    rows = cap.splitlines()
    assert len(rows) <= 8 and len(EMOJI.findall(cap)) <= 2, cap  # was 17 lines with 14 emojis (before the footer)
    assert rows[0].startswith("📊 <b>$BTCUSD</b> | 1H | Hyperliquid Perpetual")
    # the answer right under the price (the /chart terminal, owner 2026-12-05: WAIT says "no active signal")
    assert re.match(r"(⏸ <b>WAIT</b> · no active signal|🟢 <b>LONG</b> · active signal|🔴 <b>SHORT</b> · active signal)", rows[2]), rows[2]
    for gone in ("Price:", "Trend:", "Updated:", "🧱", "🧭", "💵", "⛽", "🎯", "Quick take:", "🥝", "Support ", " UTC"):  # levels, take, time: Full Analysis
        assert gone not in cap, gone
    assert "RSI " in cap and " · OI " in cap and " · Funding " in cap


def test_markets_and_record_are_a_glance(db: Session, md: StudyMD, ref: None) -> None:
    m = body(ask(db, "/markets")[-1][2])
    assert len(lines(m)) <= 8 and "/chart" not in m and "/price" not in m  # no command hints (they're in /help)
    w = body(ask(db, "/markets weekly")[-1][2])
    assert len(lines(w)) <= 12 and w.count("Biggest shift") == 0 and "Not financial advice" in w
    r = body(ask(db, "/record")[-1][2])
    assert len(lines(r)) <= 5 and "every card, nothing removed" in r and "/record ideas" in r and "Not financial advice" in r


def test_start_is_short_and_keeps_the_safety_line(db: Session, md: StudyMD, ref: None) -> None:
    unlinked = body(ask(db, "/start", uid=991)[-1][2])
    assert len(lines(unlinked)) <= 6 and "Never share a private key" in unlinked and "link this Telegram" in unlinked
    assert "4% off Hyperliquid fees" not in unlinked  # owner, 2026-12-08: no trading pitch on /start (was once, at the top)
    kiwi(db, 4, "992")
    member = body(ask(db, "/start", uid=992)[-1][2])
    assert len(lines(member)) <= 7 and "Your setup" not in member and "ENTER" not in member and "/predict" in member
    assert "Never share a private key" in member


def test_account_replies_are_compact_and_money_reads_naturally(db: Session, md: StudyMD, ref: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.tradingos import tgtrade

    monkeypatch.setattr(tgtrade, "entry_gate", lambda db, m: None)
    kiwi(db, 4, "993")
    status = body(ask(db, "/status", uid=993)[-1][2])
    assert len(lines(status)) == 2 and "Price Chat Rank 4" in status and "Mode PAPER" in status
    risk = body(ask(db, "/risk", uid=993)[-1][2])
    assert len(lines(risk)) <= 6 and "Max leverage" in risk and "Daily loss limit" in risk and "$+" not in risk
    trades = body(ask(db, "/trades", uid=993)[-1][2])
    assert "net $0" in trades and "$+" not in trades
    assert bot.usd(12.3) == "+$12.30" and bot.usd(-4) == "-$4.00" and bot.usd(0.001) == "$0"


def test_unknown_commands_and_errors_are_friendly(db: Session, md: StudyMD) -> None:
    assert "🤔 I don't know /moon yet. /help lists what I do." in ask(db, "/moon")[-1][2]
    assert ask(db, "/ban", group=True) == []  # another bot's command in a group: still silence


def test_indicators_on_one_line() -> None:
    d = {"price": 110.0, "rsi": 58.24, "macd": 1, "macd_signal": 0.5, "macd_hist": 0.5, "macd_hist_prev": 0.2, "ema20": 105.0, "ema50": 100.0}
    assert ind.main_three_short(d) == "RSI 58 neutral · MACD buyers ahead, gaining · above EMA 20/50 (uptrend)"
    assert ind.main_three_short(None) == ""


def test_a_narrow_entry_zone_is_never_shown_backwards() -> None:
    from app.tradingos.signalcard import _zone

    assert _zone(60044.1, 60044.5) in ("60,044–60,044", "60,044–60,045")  # rounding inward would have shown 60,045–60,044
    assert _zone(1695.5, 1702.5) == "1,696–1,702"  # the usual case: rounded inward, never wider than the real zone


# ---------------------------------------------------------------- speed (presentation layer only: the same reads, at the same time)
class SlowMD(StudyMD):
    """TEST FIXTURE: every candle and funding read takes 0.1 s, and the most reads at once are counted."""

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.now, self.peak, self.lock = 0, 0, threading.Lock()

    def _slow(self) -> None:
        with self.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)
        time.sleep(0.1)
        with self.lock:
            self.now -= 1

    def candles(self, coin: str, interval: str, count: int = 200) -> Any:
        self._slow()
        return super().candles(coin, interval, count)

    def funding_history(self, coin: str, hours: int = 168) -> Any:
        self._slow()
        return super().funding_history(coin, hours)


def test_markets_weekly_reads_in_parallel_with_the_same_result(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    coins = {f"C{i}": uptrend_pullback(400, 10.0 + i) for i in range(8)}
    slow = SlowMD(coins)
    monkeypatch.setattr(weekly, "coingecko_global", lambda http=None: None)
    t0 = time.perf_counter()
    moves = weekly.week_moves(slow, list(coins))
    took = time.perf_counter() - t0
    assert list(moves) == list(coins)  # same coins, same order
    assert 1 < slow.peak <= weekly.WORKERS and took < 0.8 * len(coins) * 0.1  # 8 reads were 0.8 s one after another
    slow.peak = 0
    assert set(weekly.funding_weeks(slow, list(coins))) == set(coins) and 1 < slow.peak <= weekly.WORKERS
