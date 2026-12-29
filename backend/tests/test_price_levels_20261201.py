"""Price levels in the Watcher Guru style (owner, 2026-12-01): the grid, two readings and the buffer, no flip-flop, words only the history
proves (reclaims / again / crashes / first time since / all-time high), bundling, per-asset caps, off by default, perps never presented as
official prices, and the lane's preview path. MADE-UP prices."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.newsdesk import NdEvent, NdTelegramPost
from app.newsdesk import events, marketlane as ml, pricelevels as pl

UTC = timezone.utc
TUE = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)  # Tuesday 10:00 New York: every market open
BTC, ETH, SOL, XRP, GOLD, SPX = (ml.INSTRUMENTS[k] for k in ("BTC", "ETH", "SOL", "XRP", "GOLD", "SPX"))


def _hours(at: datetime, closes: list[float]) -> list[tuple[float, float]]:
    """Hourly closes ending just before `at`, oldest first."""
    n = len(closes)
    return [((at - timedelta(hours=n - i)).timestamp(), c) for i, c in enumerate(closes)]


def _days(at: datetime, rows: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """Daily (high, low) rows ending yesterday, oldest first."""
    d0 = at.replace(hour=0, minute=0, second=0, microsecond=0)
    n = len(rows)
    return [((d0 - timedelta(days=n - i)).timestamp(), hi, lo) for i, (hi, lo) in enumerate(rows)]


# --- the grid -------------------------------------------------------------------------------------------------------------------------------


def test_grid_levels_per_instrument() -> None:
    assert pl.STEPS["BTC"] == 1000 and pl.STEPS["ETH"] == 100 and pl.STEPS["SOL"] == 5 and pl.STEPS["GOLD"] == 20 and pl.STEPS["SPX"] == 100
    assert pl.grid_cross(60500, 59700, 1000) == (60000, False)
    assert pl.grid_cross(59700, 60300, 1000) == (60000, True)
    assert pl.grid_cross(60500, 59960, 1000) is None  # only 0.07% under: inside the buffer
    assert pl.grid_cross(60500, 60400, 1000) is None
    assert pl.grid_cross(62300, 60500, 1000) == (61000, False)  # two levels in one jump: the furthest
    assert pl.grid_cross(62300, 59700, 1000) == (60000, False)  # a multiple of five steps wins
    assert pl.grid_cross(1720, 1690, 100) == (1700, False)
    assert pl.grid_cross(0.97, 0.94, 0.05) == (0.95, False)
    assert pl.money(BTC, 60000, 1000) == "$60,000" and pl.money(ETH, 1700, 100) == "$1,700" and pl.money(XRP, 0.95, 0.05) == "$0.95"
    assert pl.money(SPX, 7000, 100) == "7,000"  # an index level has no dollar sign


def test_a_cross_needs_two_readings_beyond_the_level() -> None:
    lv: dict[str, Any] = {}
    assert pl.first_reading(lv, {"BTC": 60500}, ["BTC"]) == []  # first sight only settles
    c = pl.first_reading(lv, {"BTC": 59700}, ["BTC"])
    assert c == [("BTC", 60000, False)]
    assert pl.second_reading(lv, c, {"BTC": 59960}) == []  # back inside the buffer: not held, not counted
    assert lv["assets"]["BTC"]["settled"] == 60500
    c = pl.first_reading(lv, {"BTC": 59700}, ["BTC"])
    assert pl.second_reading(lv, c, {"BTC": 59650}) == [("BTC", 60000, False, 59650)]
    assert lv["assets"]["BTC"]["settled"] == 59650


def _cross(lv: dict[str, Any], key: str, p1: float, p2: float | None, now: datetime) -> list[tuple[str, float, bool, float]]:
    c = pl.first_reading(lv, {key: p1}, [key])
    return pl.second_reading(lv, c, {key: p2 if p2 is not None else p1}) if c else []


def test_hovering_at_a_level_never_flip_flops() -> None:
    lv: dict[str, Any] = {}
    t = TUE
    posts = []
    for px in [60500, 59700, 60300, 59700, 60300, 59950, 60050, 59700, 60400]:
        t += timedelta(minutes=10)
        for key, level, up, p in _cross(lv, "BTC", px, px, t):
            if not pl.screen(lv, key, level, t):
                g = [pl.item(BTC, level, up, p, -1.0, pl.Context(), t)]
                pl.mark_posted(lv, g, t)
                posts.append((level, up))
    assert posts == [(60000, False)]  # under, then back and forth across 60,000: no "reclaims", no "under again" for 12 hours
    later = t + pl.QUIET + timedelta(minutes=1)
    assert _cross(lv, "BTC", 59700, 59700, later) == [("BTC", 60000, False, 59700)]
    assert pl.screen(lv, "BTC", 60000, later) == ""  # half a day on: a real move again


def test_per_asset_daily_cap() -> None:
    lv: dict[str, Any] = {}
    t = TUE
    for i, lvl in enumerate((62000, 61000, 60000)):
        pl.mark_posted(lv, [{"key": "BTC", "level": lvl, "up": False}], t + timedelta(hours=i))
    why = pl.screen(lv, "BTC", 59000, t + timedelta(hours=3))
    assert why.startswith(f"{ml.MAX_PER_ASSET_DAY} level posts")
    assert pl.screen(lv, "ETH", 1600, t + timedelta(hours=3)) == ""  # per asset
    assert pl.screen(lv, "BTC", 59000, t + timedelta(hours=24, minutes=1)) == ""


# --- words -------------------------------------------------------------------------------------------------------------------------------------


def test_words_only_what_the_history_proves() -> None:
    at = TUE
    flat_days = _days(at, [(61000, 60100)] * 60)  # never under 60,000 for two months
    # plain: above all week, no record of being under
    ctx = pl.context("BTC", 60000, False, 59700, at, _hours(at, [60800] * 100), flat_days)
    assert pl.phrase(BTC, 60000, False, 59700, -1.2, ctx, at) == "Bitcoin falls below $60,000"
    # owner, 2026-12-06: "below"; a 5.5% day is a fall, "crashes" only at twice the 24-hour line (Bitcoin 10%)
    assert pl.phrase(BTC, 60000, False, 59700, -5.5, ctx, at) == "Bitcoin falls below $60,000"
    assert pl.phrase(BTC, 60000, False, 59700, -10.5, ctx, at) == "Bitcoin crashes below $60,000"
    # under it three days ago: again (the readings of this move itself don't count)
    h = _hours(at, [60800] * 40 + [59500] * 10 + [60800] * 40 + [59900, 59800])
    ctx = pl.context("BTC", 60000, False, 59700, at, h, flat_days)
    assert ctx.again and pl.phrase(BTC, 60000, False, 59700, -5.5, ctx, at) == "Bitcoin falls below $60,000 again"
    ctx = pl.context("BTC", 60000, False, 59700, at, _hours(at, [60800] * 90 + [59900, 59800]), flat_days)
    assert not ctx.again  # only this move's own readings are under: not "again"
    # reclaims: above it within 7 days
    h = _hours(at, [61500] * 50 + [59000] * 40 + [60050])
    ctx = pl.context("BTC", 61000, True, 61300, at, h, _days(at, [(62000, 60000)] * 60))
    assert ctx.reclaims and pl.phrase(BTC, 61000, True, 61300, 2.0, ctx, at) == "Bitcoin reclaims $61,000"
    # never above it this week: breaks above
    ctx = pl.context("BTC", 61000, True, 61300, at, _hours(at, [59000] * 100), _days(at, [(60500, 58000)] * 20))
    assert pl.phrase(BTC, 61000, True, 61300, 2.0, ctx, at) == "Bitcoin breaks above $61,000"
    # first time since: last under 58,000 on a day 45 days back, not since
    rows = [(60000, 57000)] + [(61000, 58500)] * 44
    ctx = pl.context("BTC", 58000, False, 57800, at, _hours(at, [58600] * 100), _days(at, rows))
    day = datetime.fromtimestamp(_days(at, rows)[0][0], UTC)
    assert ctx.since == day.date().isoformat()
    assert pl.phrase(BTC, 58000, False, 57800, -3.0, ctx, at) == f"Bitcoin falls below $58,000 for the first time since {day:%B} {day.day}"
    # 20 days back is not worth saying
    rows = [(60000, 57000)] + [(61000, 58500)] * 19
    assert pl.context("BTC", 58000, False, 57800, at, _hours(at, [58600] * 100), _days(at, rows)).since is None
    # not in the history at all: nothing claimed
    assert pl.context("BTC", 58000, False, 57800, at, _hours(at, [58600] * 100), _days(at, [(61000, 58500)] * 100)).since is None


def test_all_time_high_only_when_proven() -> None:
    at = TUE
    year = _days(at, [(126000 if i == 100 else 90000, 85000) for i in range(400)])  # Hyperliquid's history includes the 2021 record and beyond
    ctx = pl.context("BTC", 127000, True, 127500, at, _hours(at, [126500] * 100), year)
    assert ctx.ath and pl.phrase(BTC, 127000, True, 127500, 1.5, ctx, at) == "Bitcoin hits a new all-time high of $127,500"
    short = _days(at, [(126000, 85000)] * 100)  # not a year of history: no claim
    assert not pl.context("BTC", 127000, True, 127500, at, _hours(at, [126500] * 100), short).ath
    low = _days(at, [(60000, 50000)] * 400)  # history never reached the 2021 record ($69,000): its top isn't the all-time high
    ctx = pl.context("BTC", 61000, True, 61300, at, _hours(at, [60500] * 100), low)
    assert not ctx.ath and pl.phrase(BTC, 61000, True, 61300, 1.0, ctx, at) == "Bitcoin breaks above $61,000"
    xrp = _days(at, [(3.6, 2.0)] * 400)  # XRP's 2018 record is above anything on Hyperliquid
    assert not pl.context("XRP", 3.7, True, 3.72, at, _hours(at, [3.65] * 100), xrp).ath


# --- the post ------------------------------------------------------------------------------------------------------------------------------------


def _it(inst: ml.Inst, level: float, up: bool, px: float, chg: float, at: datetime = TUE) -> dict[str, Any]:
    return pl.item(inst, level, up, px, chg, pl.Context(), at)


def test_single_pair_and_bundle() -> None:
    htm, plain = pl.compose([_it(BTC, 60000, False, 59700, -2.3)])
    # owner, 2026-12-06: one sentence, no "JUST IN:", no 24-hour line (the card has the figures)
    assert plain == "Bitcoin falls below $60,000.\n\n@thepricechat"
    assert htm.startswith("Bitcoin falls below $60,000.") and "<b>" not in htm
    _, plain = pl.compose([_it(BTC, 60000, False, 59700, -5.5), _it(ETH, 1700, False, 1690, -4.0)])
    assert plain.split("\n")[0] == "Bitcoin falls below $60,000 as Ethereum falls below $1,700."
    _, plain = pl.compose([_it(BTC, 58000, False, 57800, -3), _it(ETH, 1600, False, 1590, -3), _it(SOL, 70, False, 69.5, -3)])
    assert plain.split("\n")[0] == "Bitcoin falls below $58,000 as crypto sells off."  # the others are in the card's footer
    for words in ("moved", "%  an hour", "🚀", "moon", "will "):
        assert words not in plain


def test_the_hold_bundles_three_and_waits_for_company() -> None:
    lv: dict[str, Any] = {}
    t = TUE
    pl.enqueue(lv, _it(BTC, 60000, False, 59700, -2, t))
    assert pl.due(lv, t + timedelta(minutes=1)) == []  # waits for company
    pl.enqueue(lv, _it(ETH, 1700, False, 1690, -2, t + timedelta(minutes=2)))
    assert pl.due(lv, t + timedelta(minutes=3)) == []
    pl.enqueue(lv, _it(SOL, 70, False, 69.6, -2, t + timedelta(minutes=3)))
    assert pl.due(lv, t + timedelta(minutes=4)) == []
    g = pl.due(lv, t + timedelta(minutes=5))  # the hold is over: one post for the three
    assert len(g) == 1 and [x["key"] for x in g[0]] == ["BTC", "ETH", "SOL"] and lv["queue"] == []
    pl.mark_posted(lv, g[0], t + timedelta(minutes=5))
    pl.enqueue(lv, _it(XRP, 0.90, False, 0.897, -4, t + timedelta(minutes=8)))  # the cascade goes on: gathered until 15 min after the post
    assert pl.due(lv, t + timedelta(minutes=19)) == [] and pl.next_due(lv) == (t + timedelta(minutes=20)).timestamp()
    assert [x["key"] for x in pl.due(lv, t + timedelta(minutes=20))[0]] == ["XRP"]
    pl.enqueue(lv, _it(BTC, 59000, False, 58700, -3, t + timedelta(minutes=40)))
    assert pl.due(lv, t + timedelta(minutes=44)) == []
    assert [x["key"] for x in pl.due(lv, t + timedelta(minutes=45))[0]] == ["BTC"]  # alone after the hold
    # back across the same level while held: neither goes out
    pl.enqueue(lv, _it(ETH, 1600, False, 1590, -2, t + timedelta(minutes=30)))
    assert pl.enqueue(lv, _it(ETH, 1600, True, 1606, -1, t + timedelta(minutes=32))) == "cancelled"
    assert pl.due(lv, t + timedelta(hours=1)) == []


def test_a_sideways_market_never_posts_alone_but_rides_along() -> None:
    assert pl.weak(BTC, False, -0.1) and pl.weak(BTC, False, +2.0) and pl.weak(BTC, True, None)
    assert pl.weak(BTC, False, -1.3) == "" and pl.weak(SOL, False, -1.3) and pl.weak(SOL, False, -1.8) == ""  # Solana's line is wider
    lv: dict[str, Any] = {}
    t = TUE
    pl.enqueue(lv, pl.item(ETH, 1700, False, 1695, -0.5, pl.Context(), t, weak=True))
    assert pl.due(lv, t + timedelta(minutes=30)) == [] and pl.next_due(lv) is None  # never alone
    pl.enqueue(lv, pl.item(BTC, 60000, False, 59800, -2.5, pl.Context(again=True), t + timedelta(minutes=50)))
    g = pl.due(lv, t + timedelta(minutes=55))
    assert [x["key"] for x in g[0]] == ["BTC", "ETH"]
    assert pl.compose(g[0])[1].split("\n")[0] == "Bitcoin falls below $60,000 again as Ethereum falls below $1,700."
    pl.enqueue(lv, pl.item(SOL, 70, False, 69.7, -0.4, pl.Context(), t + timedelta(hours=2), weak=True))
    assert pl.due(lv, t + timedelta(hours=3, minutes=1)) == [] and lv["queue"] == []  # a companion that found none expires


def test_perps_are_named_as_perps_never_as_the_official_price() -> None:
    # owner, 2026-12-03: perps identified clearly without long captions: "... on Hyperliquid", once, like every market alert
    _, plain = pl.compose([_it(GOLD, 3460, False, 3449, -1.2)])
    assert plain.startswith("Gold falls below $3,460 on Hyperliquid.\n") and "perp" not in plain and "official" not in plain
    _, plain = pl.compose([_it(SPX, 7000, False, 6975, -1.0)])
    assert plain.startswith("S&P 500 falls below 7,000 on Hyperliquid.\n")
    _, plain = pl.compose([_it(GOLD, 3460, False, 3449, -1.2), _it(SPX, 7000, False, 6975, -1.0), _it(BTC, 58000, False, 57800, -3)])
    assert plain.startswith("Gold falls below $3,460 on Hyperliquid as markets sell off.")
    _, plain = pl.compose([_it(BTC, 60000, False, 59700, -2.3)])
    assert "Hyperliquid" not in plain
    s = get_settings()
    assert pl.keys_for(s) == ["BTC", "ETH", "SOL", "XRP"]  # perps are off by default: crypto only
    assert all(ml.perp(ml.INSTRUMENTS[k]) for k in pl.PERPS) and not any(ml.perp(ml.INSTRUMENTS[k]) for k in pl.CRYPTO)


# --- in the lane ---------------------------------------------------------------------------------------------------------------------------------


class Reader:
    """Hyperliquid, faked: ctxs() returns the next of `readings` (coin -> price; oracle = mark); candles are flat at `base`."""

    def __init__(self, readings: list[dict[str, float]], base: dict[str, float]) -> None:
        self.readings, self.base = list(readings), base

    def ctxs(self) -> dict[str, dict[str, float]]:
        px = self.readings.pop(0) if self.readings else {}
        return {c: {"oracle": v, "mark": v} for c, v in px.items()}

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        step = {"5m": 300, "1h": 3600, "4h": 14400, "1d": 86400}[interval]
        b = self.base.get(coin)
        if b is None:
            return []
        out, t = [], int(start.timestamp()) // step * step
        while t + step <= end.timestamp() + 1 and len(out) < 30:
            out.append({"t": t * 1000, "T": (t + step) * 1000 - 1, "c": b, "o": b, "h": b, "l": b, "n": 10})
            t += step
        return out


class Bot:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_photo(self, chat: Any, png: bytes, caption: str = "", **kw: Any) -> dict[str, Any]:
        assert png[:4] == b"\x89PNG"
        self.sent.append({"chat": chat, "caption": caption, **kw})
        return {"message_id": 900 + len(self.sent), "chat": {"id": -100123}}


async def _nosleep(_: float) -> None:
    return None


def _tick(db: Session, s: Any, reader: Reader, now: datetime, bot: Bot) -> dict[str, Any]:
    return asyncio.run(ml.tick(db, s, bot, now, reader=reader, sleep=_nosleep))


@pytest.fixture
def lane_preview(db: Session, monkeypatch: pytest.MonkeyPatch) -> Any:
    s = get_settings()
    monkeypatch.setattr(s, "terminal_market_first", "preview")
    from app import alerts

    monkeypatch.setattr(alerts, "owner_chat", lambda db: "6359691272")
    return s


def test_off_by_default(db: Session, lane_preview: Any) -> None:
    assert pl.mode(get_settings()) == "off" and not pl.perps_on(get_settings()) and not pl.channel(get_settings())
    bot = Bot()
    _tick(db, lane_preview, Reader([{"BTC": 60500}], {"BTC": 60500}), TUE, bot)
    out = _tick(db, lane_preview, Reader([{"BTC": 59700}, {"BTC": 59650}], {"BTC": 60500}), TUE + timedelta(minutes=2), bot)
    assert "levels" not in out and bot.sent == [] and "lv" not in (ml.state_row(db).state or {})


def test_preview_sends_the_level_to_the_owner_only(db: Session, lane_preview: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lane_preview, "terminal_levels_format", "live")  # live levels, lane in preview: still only a preview
    assert not pl.channel(lane_preview)
    bot = Bot()
    _tick(db, lane_preview, Reader([{"BTC": 60500}], {"BTC": 60500}), TUE, bot)
    out = _tick(db, lane_preview, Reader([{"BTC": 59700}, {"BTC": 59650}], {"BTC": 60500}), TUE + timedelta(minutes=2), bot)
    assert out["levels"]["crossed"] == ["Bitcoin falls below $60,000"] and bot.sent == []  # held for company
    out = _tick(db, lane_preview, Reader([{"BTC": 59600}], {"BTC": 60500}), TUE + timedelta(minutes=8), bot)
    assert len(bot.sent) == 1 and bot.sent[0]["chat"] == "6359691272"
    cap = bot.sent[0]["caption"]
    assert cap.startswith("🔎 PREVIEW") and "Bitcoin falls below $60,000." in cap and "24 hours" not in cap
    ev = db.scalars(select(NdEvent).where(NdEvent.topic == "lane")).one()
    assert ev.facts["format"] == "levels" and ev.x_status == "tg_only" and ev.tg_status == "preview"
    assert events.pending(db, "x", TUE) == [] and events.pending(db, "telegram", TUE) == []
    assert db.scalars(select(NdTelegramPost)).all() == []  # nothing on the channel
    # back over 60,000 half an hour later: no post (the level is quiet for 12 hours)
    _tick(db, lane_preview, Reader([{"BTC": 60300}, {"BTC": 60320}], {"BTC": 60500}), TUE + timedelta(minutes=40), bot)
    _tick(db, lane_preview, Reader([{"BTC": 60320}], {"BTC": 60500}), TUE + timedelta(minutes=50), bot)
    assert len(bot.sent) == 1
    assert any(x["what"] == "level repeat" for x in ml.state_row(db).state["log"])


def test_perps_stay_out_unless_switched_on(db: Session, lane_preview: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lane_preview, "terminal_levels_format", "preview")
    bot = Bot()
    _tick(db, lane_preview, Reader([{"xyz:GOLD": 3480}], {"xyz:GOLD": 3480}), TUE, bot)
    _tick(db, lane_preview, Reader([{"xyz:GOLD": 3455}, {"xyz:GOLD": 3454}], {"xyz:GOLD": 3480}), TUE + timedelta(minutes=2), bot)
    assert "GOLD" not in (ml.state_row(db).state.get("lv") or {}).get("assets", {})
    monkeypatch.setattr(lane_preview, "terminal_levels_perps", "on")
    _tick(db, lane_preview, Reader([{"xyz:GOLD": 3480}], {"xyz:GOLD": 3480}), TUE + timedelta(minutes=4), bot)
    _tick(db, lane_preview, Reader([{"xyz:GOLD": 3455}, {"xyz:GOLD": 3454}], {"xyz:GOLD": 3480}), TUE + timedelta(minutes=6), bot)
    _tick(db, lane_preview, Reader([{"xyz:GOLD": 3454}], {"xyz:GOLD": 3480}), TUE + timedelta(minutes=12), bot)
    assert len(bot.sent) == 1 and "Gold falls below $3,460 on Hyperliquid." in bot.sent[0]["caption"]
    assert "official" not in bot.sent[0]["caption"]  # owner, 2026-12-03: "on Hyperliquid" names a perp; no long tracking sentence


def test_live_levels_replace_non_major_percent_posts_on_their_markets(db: Session, lane_preview: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    bot = Bot()
    _tick(db, lane_preview, Reader([{"BTC": 58200}, {"BTC": 58200}], {"BTC": 60000}), TUE, bot)  # -3% in an hour: a percent post today
    assert len(bot.sent) == 1 and "Bitcoin " in bot.sent[0]["caption"] and "$60,000" not in bot.sent[0]["caption"]
    monkeypatch.setattr(lane_preview, "terminal_levels_format", "live")
    _tick(db, lane_preview, Reader([{"ETH": 1552}, {"ETH": 1552}], {"ETH": 1600}), TUE + timedelta(hours=1), bot)  # -3%: not as a percent
    assert len(bot.sent) == 1
    assert any(x["what"] == "levels format" and x["asset"] == "ETH" for x in ml.state_row(db).state["log"])



import pytest as _pt_budget


@_pt_budget.fixture(autouse=True)
def _pre_news_first_budget(monkeypatch):
    """These tests check the lane's detection, pauses, previews and grouping under the limits they were written for; the news-first budget
    (owner, 2026-12-03: ~3 routine alerts a day, gathered, no quick reversals) is tested in test_news_first_20261203.py."""
    from datetime import timedelta as _td

    from app.newsdesk import marketlane as _ml

    monkeypatch.setattr(_ml, "GATHER", _td(0))
    monkeypatch.setattr(_ml, "ROUTINE_PER_DAY", 999)
    monkeypatch.setattr(_ml, "MAJOR_EXTRA_PER_DAY", 999)
    monkeypatch.setattr(_ml, "ROUTINE_GAP", _ml.LANE_GAP)
    monkeypatch.setattr(_ml, "MAJOR_GAP", _td(0))
    # owner, 2026-12-04 ("Keep market alerts limited, consolidated and accurate"): the channel share and the class rules (one story per
    # class and direction) are tested in test_market_recovery_20261204.py; off here like the rest of the budget
    monkeypatch.setattr(_ml, "CHANNEL_SHARE", 1.0)
    monkeypatch.setattr(_ml, "CORRELATED", _td(0))
    monkeypatch.setattr(_ml, "REBOUND", _td(0))
    monkeypatch.setattr(_ml, "MAX_PER_ASSET_DAY", 3)
    monkeypatch.setattr(_ml, "REVERSAL_QUIET", _td(0))
