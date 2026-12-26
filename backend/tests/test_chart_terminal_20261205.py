"""/chart as a compact, mobile-first market terminal (owner, 2026-12-05): the short caption (price, 24h, trend, signal status,
the setup, RSI, OI, funding), the buttons (15m / 1h / 4h / 1d, Full Analysis, Set Alert, Trade), a timeframe press editing
the same message, the reasoning behind Full Analysis, R/R validated from the reference entry, WAIT / watch clearly apart from
an active signal, and no raw affiliate links. TEST FIXTURES only (StudyMD, FakeExchanges); no network."""

import asyncio
import re
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tradingos import TsPriceAlert
from app.tradingos import bot, chart, chartcmd, readout, signals, venues
from tests.test_bot_commands import StudyMD, md  # noqa: F401 - the shared market fixture
from tests.test_trading_os import FakeTG

URL = re.compile(r"https?://|www\.|t\.me/|/api/r/")


class EditTG(FakeTG):
    """FakeTG plus editMessageMedia (a timeframe press replaces the picture, caption and buttons in place)."""

    async def edit_photo(self, chat_id: Any, message_id: int, png: bytes, caption: str, buttons: Any = None, html: bool = False) -> None:
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        self.sent.append(("edit_photo", (chat_id, message_id), caption, buttons))


@pytest.fixture
def links(db: Session) -> None:
    from app.tradingbot.service import settings as earn_settings

    earn_settings(db).referral_url = "https://app.hyperliquid.xyz/join/KIWI"
    db.commit()


def _chart(db: Session, tg: FakeTG, text: str) -> tuple:
    asyncio.run(bot.handle_command(db, tg, -5, 9, text, group=True, reply_to=1))
    return next(s for s in reversed(tg.sent) if s[0] == "photo")


def _press(db: Session, tg: FakeTG, msg: tuple, label: str, mid: int = 501) -> Any:
    data = next(b["callback_data"] for row in msg[3] for b in row if label in b["text"] and "callback_data" in b)
    cq = {"id": "q", "from": {"id": 9}, "data": data,
          "message": {"chat": {"id": -5, "type": "supergroup"}, "message_id": mid, "reply_markup": {"inline_keyboard": msg[3]}}}
    asyncio.run(bot.handle_callback(db, tg, cq))
    return data


def _u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


# ---------------------------------------------------------------- the caption
def test_caption_is_short_and_has_exactly_what_the_owner_listed(db: Session, md: StudyMD, links: None) -> None:  # noqa: F811
    tg = FakeTG()
    for text in ("/chart BTC 1h", "/chart BTC 4h", "/chart FLAT 1h", "/chart ETH 15m rsi macd bb volume"):
        photo = _chart(db, tg, text)
        cap = photo[2]
        lines = cap.split("\n")
        assert lines[0].startswith("📊 <b>$") and " | Hyperliquid Perpetual" in lines[0]
        assert re.search(r"^<b>[\d,.]+</b> USD · [+-]\d+\.\d% 24h · (trend up|trend down|sideways)$", lines[1]), lines[1]
        assert re.search(r"<b>(LONG|SHORT|WAIT)</b> · (active signal|no active signal)", lines[2]), lines[2]
        assert re.search(r"^RSI \d+ · OI \$[\d.,]+[KMB] · Funding [+-]\d\.\d{4}%/h$", lines[-1]), lines[-1]
        assert "Entry " in cap and "Stop " in cap and "Target " in cap and "R/R " in cap  # the setup or the watch idea
        for word in ("MACD bull", "MACD bear", "EMA 20/50", "Support", "Resistance", "🥝", "Kiwi", "Layers:", "UTC", "Signals:"):
            assert word not in cap, (word, cap)  # indicator reasoning, levels and notes are behind Full Analysis
        assert len(lines) <= 7 and _u16(cap) <= 1024 and max(len(x) for x in lines) <= 110
        assert not URL.search(cap), cap  # no raw referral (or any) links
    assert len(tg.sent) == 4  # one message per chart: no follow-up details message, no footer message


def test_off_hyperliquid_funding_and_oi_say_na_never_a_number(db: Session, md: Any, ex: Any) -> None:
    tg = FakeTG()
    photo = _chart(db, tg, "/chart $KAS bybit 1h")
    assert photo[2].split("\n")[-1].endswith("· OI n/a · Funding n/a")
    labels = [b["text"] for row in photo[3] for b in row]
    assert "🔔 Set Alert" not in labels and not any("Trade" in t for t in labels)  # alerts and Trade are Hyperliquid perps only
    assert "📊 Full Analysis" in labels


# ---------------------------------------------------------------- the buttons
def test_buttons_timeframes_full_analysis_alert_and_a_trade_url(db: Session, md: StudyMD, links: None) -> None:  # noqa: F811
    tg = FakeTG()
    photo = _chart(db, tg, "/chart BTC 1h")
    rows = photo[3]
    assert [b["text"] for b in rows[0]] == ["15m", "• 1h •", "4h", "1d"]
    assert [b["callback_data"] for b in rows[0]] == ["ch:t:15m:BTC", "ch:t:1h:BTC", "ch:t:4h:BTC", "ch:t:1d:BTC"]
    assert [b["text"] for b in rows[1]] == ["📊 Full Analysis", "🔔 Set Alert"]
    assert rows[1][0]["callback_data"] == "ch:f:1h:BTC"
    assert rows[2] == [{"text": "⚡ Trade on Hyperliquid", "url": "https://api.pricechat.live/api/r/chart?src=tg"}]  # tracked, then 302
    for b in (b for row in rows for b in row if "callback_data" in b):
        assert len(b["callback_data"].encode()) <= 64 and b["callback_data"][:3] in ("ch:", "pa:")


def test_long_words_drop_buttons_that_would_not_fit_64_bytes(db: Session, md: StudyMD) -> None:  # noqa: F811
    words = ["BTC", "rsi", "macd", "volume", "funding", "depth", "wide", "cvd", "aggoi", "liq", "walls"]
    assert bot.chart_buttons(words, "1h", None, None, None) is None
    short = bot.chart_buttons(["BTC", "rsi"], "5m", None, None, None)
    assert short and [b["text"] for b in short[0]] == ["15m", "1h", "4h", "1d"]  # 5m isn't a button: none marked


def test_no_trade_button_without_a_referral_link(db: Session, md: StudyMD) -> None:  # noqa: F811
    from app.tradingbot.service import settings as earn_settings

    earn_settings(db).referral_url = ""
    db.commit()
    photo = _chart(db, FakeTG(), "/chart BTC 1h")
    assert not any("url" in b for row in photo[3] for b in row)


# ---------------------------------------------------------------- a timeframe press edits the same message
def test_timeframe_press_edits_the_same_message(db: Session, md: StudyMD, links: None) -> None:  # noqa: F811
    tg = EditTG()
    photo = _chart(db, tg, "/chart BTC 1h")
    n = len(tg.sent)
    _press(db, tg, photo, "4h", mid=777)
    edits = [s for s in tg.sent[n:] if s[0] == "edit_photo"]
    assert len(edits) == 1 and edits[0][1] == (-5, 777)  # the same chat and message: editMessageMedia, not a new photo
    assert not [s for s in tg.sent[n:] if s[0] in ("photo", "msg")]
    cap, rows = edits[0][2], edits[0][3]
    assert "| 4H |" in cap and [b["text"] for b in rows[0]] == ["15m", "1h", "• 4h •", "1d"] and rows[1][0]["callback_data"] == "ch:f:4h:BTC"
    m = len(tg.sent)
    _press(db, tg, ("photo", None, cap, rows), "4h", mid=777)  # the one on show
    assert tg.sent[m:] == [("answer", "q", "Already showing 4h.")]


# ---------------------------------------------------------------- Full Analysis
def test_full_analysis_holds_the_reasoning_as_a_reply(db: Session, md: StudyMD, links: None,  # noqa: F811
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    tg = FakeTG()
    photo = _chart(db, tg, "/chart BTC 1h")  # FakeTG: message 101

    async def no_second_read(*a: Any, **k: Any) -> Any:
        raise AssertionError("Full Analysis of a remembered chart must not read the market again")
    monkeypatch.setattr(bot, "_chart_build", no_second_read)
    _press(db, tg, photo, "Full Analysis", mid=101)  # the analysis read with that caption, not a newer one
    msg = next(s for s in reversed(tg.sent) if s[0] == "msg")
    text = msg[2]
    assert text.startswith("📊 <b>$BTCUSD · 1H · full analysis</b>")
    for want in ("<b>Signal</b> LONG: passes every rule (signal rules)", "RSI ", "MACD", "20 and 50 EMAs", "Support ", "Resistance ",
                 "💡 ", "R/R is measured from the reference entry", "Not financial advice"):
        assert want in text, want
    assert not URL.search(text) and len(text) <= 4096
    n = len(tg.sent)
    _press(db, tg, photo, "Full Analysis", mid=101)  # a second tap right after: no duplicate message
    assert [s[0] for s in tg.sent[n:]] == ["answer"]


# ---------------------------------------------------------------- R/R from the reference entry
def _plan(**kw: Any) -> signals.Watch:
    base = dict(side="LONG", entry=(99.0, 101.0), stop=97.0, target=106.0, rr=2.0, idea="passes every rule", full=True)
    return signals.Watch(**{**base, **kw})


def test_rr_is_measured_from_the_reference_entry_not_the_price_now() -> None:
    p = _plan()
    assert readout.rr_from_entry(p) == pytest.approx((6 - 100 * 2 * signals.TAKER_FEE) / (3 + 100 * 2 * signals.TAKER_FEE))
    assert readout.rr_from_entry(p, spread_bps=10) < readout.rr_from_entry(p)  # the spread is a cost, as in signals.analyze
    assert readout.rr_from_entry(_plan(side="SHORT", stop=103.0, target=94.0)) == pytest.approx(readout.rr_from_entry(p))
    assert readout.rr_from_entry(_plan(stop=102.0)) == 0.0  # a stop on the wrong side of the entry: no valid plan
    shown, rr, active = readout.validate(p, "LONG", 0.0, 1.6)
    assert active and shown.full and rr == pytest.approx(readout.rr_from_entry(p))
    # the plan's own R/R claimed 2.0, but from its stated entry it's ~1.2: never shown as active
    weak = _plan(target=103.6, rr=2.0)
    shown, rr, active = readout.validate(weak, "LONG", 0.0, 1.6)
    assert not active and not shown.full and rr < 1.6 and "below 1.6" in shown.idea and shown.rr == round(rr, 2)
    assert not readout.validate(p, "SHORT", 0.0, 1.6)[2]  # a plan on the other side than the rules decided: not active
    assert not readout.validate(replace(p, full=False), "LONG", 0.0, 1.6)[2]  # a watch idea is never active


def test_a_setup_failing_rr_from_its_entry_is_shown_as_wait_and_watch(db: Session, md: StudyMD, links: None,  # noqa: F811
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    real = signals.analyze

    def shifted(*a: Any, **k: Any) -> signals.Analysis:
        out = real(*a, **k)
        if out.decision == "LONG":  # the rules passed (R/R measured from the price then), but the stated target is closer
            mid = sum(out.entry) / 2
            out.target = mid + (out.target - mid) * 0.5
        return out
    monkeypatch.setattr(signals, "analyze", shifted)
    drawn: list[dict[str, Any]] = []
    render = chart.render_study
    monkeypatch.setattr(chart, "render_study", lambda *a, **k: drawn.append(k) or render(*a, **k))
    photo = _chart(db, FakeTG(), "/chart BTC 1h")
    cap = photo[2]
    assert "⏸ <b>WAIT</b> · no active signal · R/R " in cap and "from entry below 1.6" in cap and "👀 Watch long" in cap
    assert "active signal" not in cap.replace("no active signal", "")
    assert drawn[-1]["status"] == "WATCH" and drawn[-1]["plan"].full is False  # muted dashed zones under a WATCH badge
    alert = next(b["callback_data"] for row in photo[3] for b in row if b["text"] == "🔔 Set Alert")
    assert alert == "ch:a:1h:BTC"  # not the entry-zone alert of an active setup


# ---------------------------------------------------------------- WAIT / watch vs an active signal
def test_wait_and_active_look_different_in_caption_and_picture(db: Session, md: StudyMD, links: None,  # noqa: F811
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    drawn: list[dict[str, Any]] = []
    render = chart.render_study
    monkeypatch.setattr(chart, "render_study", lambda *a, **k: drawn.append(k) or render(*a, **k))
    tg = FakeTG()
    active, wait = _chart(db, tg, "/chart BTC 1h"), _chart(db, tg, "/chart BTC 4h")
    assert "🟢 <b>LONG</b> · active signal" in active[2] and "👀" not in active[2]
    assert "⏸ <b>WAIT</b> · no active signal" in wait[2] and "👀 Watch " in wait[2] and "🟢" not in wait[2]
    a, w = drawn
    assert a["terminal"] and a["status"] == "LONG" and a["plan"].full and w["status"] == "WATCH" and not w["plan"].full
    assert a["show"] == chartcmd.TERMINAL_SHOW < 120  # fewer, larger candles than before
    assert next(b["callback_data"] for row in active[3] for b in row if b["text"] == "🔔 Set Alert").startswith("pa:BTC:L1h:")


def test_terminal_render_differs_for_active_watch_and_wait() -> None:
    from tests.test_trading_os import uptrend_pullback

    cs = uptrend_pullback(200)
    px = cs[-1].c
    p = _plan(entry=(px - 0.2, px + 0.2), stop=px - 1.5, target=px + 3.0)
    kw = dict(show=80, interval_ms=3_600_000, levels=(px - 2.5, px + 1.2), terminal=True)
    on = chart.render_study(cs, "$BTCUSD · 1h", "sub", plan=p, status="LONG", **kw)
    watch = chart.render_study(cs, "$BTCUSD · 1h", "sub", plan=replace(p, full=False), status="WATCH", **kw)
    wait = chart.render_study(cs, "$BTCUSD · 1h", "sub", plan=None, status="WAIT", **kw)
    assert len({on, watch, wait}) == 3 and all(x[:4] == b"\x89PNG" for x in (on, watch, wait))
    assert chart._spread([100, 105, 110], 0, 1000, 30) == [100, 130, 160]  # labels pushed apart, never overlapping
    assert chart._spread([990, 995], 0, 1000, 30) == [970, 1000]


# ---------------------------------------------------------------- Set Alert reuses the alert flows
def test_set_alert_on_a_wait_watches_for_a_valid_setup(db: Session, md: StudyMD, links: None) -> None:  # noqa: F811
    tg = FakeTG()
    photo = _chart(db, tg, "/chart BTC 4h")
    _press(db, tg, photo, "Set Alert")
    a = db.scalar(select(TsPriceAlert).where(TsPriceAlert.telegram_user_id == 9))
    assert a is not None and a.kind == "setup" and a.coin == "BTC" and (a.plan or {}).get("tf") == "4h"
    assert any(s[0] == "msg" and s[1] == 9 and "valid LONG or SHORT setup" in s[2] for s in tg.sent)  # confirmed privately


def test_set_alert_on_an_active_signal_is_the_entry_zone_alert(db: Session, md: StudyMD, links: None) -> None:  # noqa: F811
    tg = FakeTG()
    photo = _chart(db, tg, "/chart BTC 1h")
    _press(db, tg, photo, "Set Alert")
    a = db.scalar(select(TsPriceAlert).where(TsPriceAlert.telegram_user_id == 9))
    assert a is not None and a.kind == "zone" and (a.plan or {}).get("side") == "LONG"


# ---------------------------------------------------------------- fc and /signal stay as they were
def test_fc_is_unchanged_by_the_terminal(db: Session, md: StudyMD, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    drawn: list[dict[str, Any]] = []
    render = chart.render_study
    monkeypatch.setattr(chart, "render_study", lambda *a, **k: drawn.append(k) or render(*a, **k))
    tg = FakeTG()
    asyncio.run(bot.handle_command(db, tg, -5, 9, "/fc BTC", group=True, reply_to=1))
    assert "terminal" not in drawn[-1] and drawn[-1]["show"] == 120 and tg.sent[-1][3][0][0]["callback_data"].startswith("fc:")


def test_build_keeps_the_details_for_callers_that_want_one_text(db: Session, md: StudyMD) -> None:  # noqa: F811
    png, text = chartcmd.build(db, md, chartcmd.parse(["BTC", "1H", "OI"]))
    assert png[:4] == b"\x89PNG" and "full analysis</b>" in text and "No OI chart yet" in text


@pytest.fixture
def ex(monkeypatch: pytest.MonkeyPatch) -> Any:
    """TEST FIXTURE: the fake exchanges of test_cashtags (Binance region-blocked, Bybit and OKX answering)."""
    from app.tradingos.structure import Venues
    from tests.test_cashtags import FakeExchanges

    fake = FakeExchanges()
    monkeypatch.setattr(venues, "_shared", Venues(transport=fake.transport()))
    monkeypatch.setattr(venues, "_blocked", {})
    return fake
