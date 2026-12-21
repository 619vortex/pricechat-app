"""The fast wire in shadow (2026-12-19): venue fallback and the second opinion, liquidations, records, official captions, labels. No network:
every venue here is a small fake that answers in the real one's shape."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.datasources import licence, registry
from app.intel import liquidations as LQ
from app.intel import markets as MK
from app.intel import official as OF
from app.intel import records as RC
from app.intel import wire as W
from app.models.investigations import InvCase, InvDraft
from app.newsdesk import marketlane as ml

NOW = datetime.now(timezone.utc).replace(second=0, microsecond=0)


class Venues:
    """GMX and Coinbase answering with a price path each; `dead` hosts raise."""

    def __init__(self, gmx: Any, coinbase: Any, dead: tuple[str, ...] = ()) -> None:
        self.paths, self.dead, self.calls = {"gmx": gmx, "coinbase": coinbase}, dead, []

    def json(self, url: str) -> Any:
        self.calls.append(url)
        host = url.split("/")[2]
        if any(d in host for d in self.dead):
            raise OSError("down")
        if "gmxinfra" in host and "/candles" in url:
            q = dict(x.split("=") for x in url.split("?")[1].split("&"))
            step = MK.MIN[q["period"]] * 60
            last = int(NOW.timestamp()) // step * step
            return {"candles": [[t, *self._bar("gmx", t, step)] for t in range(last, last - step * min(int(q["limit"]), 400), -step)]}
        if "exchange.coinbase" in host and "/candles" in url:
            q = dict(x.split("=") for x in url.split("?")[1].split("&"))
            step, a, b = int(q["granularity"]), int(q["start"]), int(q["end"])
            return [[t, *(self._bar("coinbase", t, step)[i] for i in (2, 1, 0, 3)), 5.0] for t in range(-(-a // step) * step, b, step)]
        raise ValueError("HTTP 404 for " + url)

    def _bar(self, venue: str, t: int, step: int) -> list[float]:
        o, c = self.paths[venue](t), self.paths[venue](t + step)
        return [o, max(o, c), min(o, c), c]

    def post(self, url: str, body: Any) -> Any:
        raise AssertionError("an unresolvable venue is never called")


def router(gmx: Any, coinbase: Any, dead: tuple[str, ...] = ()) -> MK.Router:
    def resolve(host: str) -> None:
        if "hyperliquid" in host:
            raise OSError("NXDOMAIN")

    return MK.Router(Venues(gmx, coinbase, dead), resolve=resolve)


def step_up(at: datetime, pct: float, base: float = 40_100.0) -> Any:
    return lambda t: base * (1 + pct / 100) if t >= at.timestamp() else base


# --- venues -----------------------------------------------------------------------------------------------------------------------------


def test_a_venue_that_does_not_resolve_is_skipped_at_once_and_the_next_answers() -> None:
    r = router(lambda t: 100.0, lambda t: 100.0)
    v, rows = r.candles_with_venue("BTC", "5m", NOW - timedelta(hours=2), NOW)
    assert v == "gmx" and len(rows) >= 22 and "does not resolve" in r.status()["hyperliquid"]
    r2 = router(lambda t: 100.0, lambda t: 101.0, dead=("gmxinfra",))
    v, rows = r2.candles_with_venue("BTC", "5m", NOW - timedelta(hours=2, seconds=-0.5), NOW + timedelta(microseconds=7))  # fractions of a second end the paging
    assert v == "coinbase" and rows[-1]["c"] == 101.0
    n = len(r2.fetch.calls)
    r2.candles_with_venue("ETH", "5m", NOW - timedelta(hours=2), NOW)
    assert not any("gmxinfra" in u for u in r2.fetch.calls[n:])  # a dead venue is left alone for a while


def test_no_venue_the_registry_bars_is_ever_read() -> None:
    assert not set(MK.Router.ORDER) & registry.INTERNAL_BLOCKED and not set(LQ.NAMES) & registry.INTERNAL_BLOCKED
    assert all(licence.allowed(v, "internal", SimpleNamespace(is_production=False)) for v in (*MK.Router.ORDER, *LQ.NAMES))
    assert [v for v in (*MK.Router.ORDER, *LQ.NAMES) if licence._terms_and_flags(v)[0] == registry.COMMERCIAL_OK] == ["hyperliquid"]


def test_a_move_needs_a_second_venue_that_agrees() -> None:
    at = NOW - timedelta(minutes=10)
    got = W.market_finds(router(step_up(at, -6), step_up(at, -6.2)), NOW, ["BTC"])
    assert len(got) == 1 and got[0]["fresh"] and got[0]["evidence"]["second"]["venue"] == "coinbase"
    assert W.market_finds(router(step_up(at, -6), lambda t: 40_100.0), NOW, ["BTC"]) == []  # only one venue shows it
    assert W.market_finds(router(step_up(at, -6), step_up(at, 6)), NOW, ["BTC"]) == []
    small = router(step_up(at, 0.3), step_up(at, -0.2))  # close in size, opposite in direction
    assert small.confirm("BTC", {"venue": "gmx", "pct": 0.3}, NOW - timedelta(hours=1), NOW) is None
    assert W.market_finds(router(step_up(at, -6), step_up(at, -6), dead=("coinbase",)), NOW, ["BTC"]) == []  # nobody to ask


def test_a_move_already_past_its_line_half_an_hour_ago_did_not_just_come_in() -> None:
    old = NOW - timedelta(hours=3)
    f = W.market_finds(router(step_up(old, -6), step_up(old, -6)), NOW, ["BTC"])[0]
    assert not f["fresh"] and W.label(f["at"], NOW, f["major"], fresh=f["fresh"]) == ""


# --- words ------------------------------------------------------------------------------------------------------------------------------


def test_a_level_is_crossed_only_when_the_price_went_through_it() -> None:
    assert W.crossed(47_100, 44_900) == 47_000 and W.crossed(41_900, 48_600) == 42_000 and W.crossed(1_564, 1_430) == 1_500
    assert W.crossed(47_100, 47_050) is None and W.crossed(46_990, 46_950) is None
    at = NOW - timedelta(minutes=20)
    f = W.market_finds(router(step_up(at, -6, 44_000), step_up(at, -6, 44_000)), NOW, ["BTC"])[0]
    assert f["text"] == "Bitcoin falls below $42,000, down 6.0% in an hour."
    long_ago = NOW - timedelta(hours=10)
    f = W.market_finds(router(step_up(long_ago, -6, 44_000), step_up(long_ago, -6, 44_000)), NOW, ["BTC"])[0]
    assert f["text"] .startswith("Bitcoin falls 6.0% in 24 hours to $41,360")  # the crossing is old news: no "falls below"


@pytest.mark.parametrize(("age", "major", "fresh", "want"), [(5, True, True, "BREAKING"), (5, False, True, "JUST IN"), (31, True, True, ""), (5, True, False, ""), (-5, True, True, "")])
def test_labels_are_earned_by_the_events_own_time(age: int, major: bool, fresh: bool, want: str) -> None:
    assert W.label(NOW - timedelta(minutes=age), NOW, major, fresh=fresh) == want


def test_the_caption_has_its_source_and_signature() -> None:
    assert W.caption("JUST IN", "Gold rises 2.0% in 24 hours to $3,700.", ["GMX"]) == "JUST IN: Gold rises 2.0% in 24 hours to $3,700.\nSource: GMX\n\n@thepricechat"
    assert W.caption("", "x", ["SEC"]).startswith("x\n")


# --- liquidations -----------------------------------------------------------------------------------------------------------------------


def test_whose_position_was_closed_is_read_from_the_venues_own_marks() -> None:
    t = {"trade_id": "1", "timestamp": 5, "instrument_name": "BTC-PERPETUAL", "amount": 100.0}
    side = lambda d, m: [e["side"] for e in LQ.parse_deribit([{**t, "direction": d, "liquidation": m}], "BTC")]  # noqa: E731
    assert side("sell", "T") == ["long"] and side("buy", "T") == ["short"] and side("sell", "M") == ["short"] and side("buy", "MT") == ["short", "long"]
    assert LQ.parse_deribit([{**t, "direction": "sell"}], "BTC") == []
    d = LQ.parse_dydx([{"id": "a", "type": "LIQUIDATED", "side": "SELL", "size": "2", "price": "50", "createdAt": "2026-12-19T06:00:00.000Z"}, {"id": "b", "type": "LIMIT", "side": "SELL", "size": "9", "price": "50", "createdAt": "2026-12-19T06:00:00.000Z"}], "BTC")
    assert [(e["side"], e["usd"]) for e in d] == [("long", 100.0)]
    b = LQ.parse_bitfinex([[["pos", 1, 5, None, "tBTCUSD", -0.5, 1.0, None, 1, 1, None, 40_000]], [["pos", 1, 4, None, "tBTCUSD", -0.5, 1.0, None, 0, 1, None, 40_000]]])
    assert [(e["side"], e["usd"]) for e in b] == [("short", 20_000.0)]  # the trigger row isn't a second liquidation


class Trades:
    def __init__(self, deribit: Any) -> None:
        self.deribit, self.urls = deribit, []

    def json(self, url: str) -> Any:
        self.urls.append(url)
        if "deribit" in url:
            return {"result": self.deribit(url)}
        return {"trades": []} if "dydx" in url else []


def _forced(ms: int, usd: float) -> dict[str, Any]:
    return {"trade_id": f"{ms}", "timestamp": ms, "instrument_name": "BTC-PERPETUAL", "direction": "sell", "liquidation": "T", "amount": usd}


def test_an_hour_of_forced_closures_names_its_venues_and_its_side() -> None:
    ms = int((NOW - timedelta(minutes=30)).timestamp() * 1000)
    f = Trades(lambda u: {"trades": [_forced(ms, 12_000_000.0)] if "currency=BTC" in u else [{**_forced(ms, 5.0), "instrument_name": "ETH-PERPETUAL"}], "has_more": False})
    t = LQ.Tape(f, now=NOW, back=timedelta(minutes=62))
    t.poll(NOW)
    assert any("history.deribit.com" in u for u in f.urls)  # old trades are only there
    got = W.liquidation_finds(t, NOW)
    assert [g["text"] for g in got] == ["$12.0 million in Bitcoin positions liquidated in one hour on Deribit, 100% of it longs."] and len(got[0]["trigger"]["bars"]) == 60
    assert t.poll(NOW) == 0 and t.hour("BTC", NOW)["long"] == 12_000_000.0  # the same trades read twice count once


def test_a_venue_that_answers_with_nothing_or_fell_behind_is_left_out_never_counted_as_quiet() -> None:
    t = LQ.Tape(Trades(lambda u: {"trades": [], "has_more": False}), now=NOW, back=timedelta(minutes=62))
    t.poll(NOW)
    assert "no trades at all" in t.errors["deribit:BTC"] and "deribit" not in t.hour("BTC", NOW)["venues"]
    n = iter(range(10**6))
    busy = LQ.Tape(Trades(lambda u: {"trades": [_forced(int((NOW - timedelta(minutes=50)).timestamp() * 1000) + next(n), 1e6)], "has_more": True}), now=NOW, back=timedelta(minutes=62))
    busy.poll(NOW)
    assert "deribit" not in busy.hour("BTC", NOW)["venues"]


# --- records ----------------------------------------------------------------------------------------------------------------------------


def _days(values: list[float], end: date) -> list[tuple[date, float, float]]:
    return [(end - timedelta(days=len(values) - i), v, v) for i, v in enumerate(values)]


def test_a_record_names_the_last_day_that_was_beyond_it() -> None:
    d = date(2026, 12, 18)
    h = _days([9.0] + [5.0] * 60, d)
    r = RC.extreme(8.0, h, d)
    assert r and r["high"] and r["since"] == h[0][0] and RC.words(r) == f"highest since {h[0][0].day} {h[0][0]:%B %Y}"
    r = RC.extreme(9.5, h, d)
    assert r and r["since"] is None and "in records going back to" in RC.words(r)
    assert RC.extreme(8.0, _days([9.0] + [5.0] * 20, d), d) is None  # three weeks is not a record
    assert RC.extreme(8.0, [x for i, x in enumerate(h) if not 20 < i < 40], d) is None  # a hole in the data could hide a higher day
    assert RC.extreme(8.0, _days([9.0] + [5.0] * 60, d - timedelta(days=10)), d) is None  # stale history


# --- official announcements ---------------------------------------------------------------------------------------------------------------

DOC = ("The Policy Board of the Example Bank decided, by a 7-2 majority vote, to raise its policy interest rate by 25 basis points to 1.5 percent, effective 21 December 2026. "
       "Consumer prices rose 2.9% in the year to November.") * 3
FEED = OF.Feed("boj", "Bank of Japan", "https://x", "rss:bank-of-japan", "🇯🇵", "boj")
ITEM = {"at": NOW, "title": "Change in the Guideline for Money Market Operations", "url": "https://x/1", "feed": FEED, "summary": ""}


@pytest.mark.parametrize(("cap", "why"), [
    ("Policy Board raises interest rate by 25 basis points to 1.5 percent in a 7-2 vote.", ""),
    ("Policy Board raises interest rate by 50 basis points to 1.5 percent in a 7-2 vote.", "figures"),
    ("Policy Board and Christine Lagarde raise the interest rate to 1.5 percent.", "names"),
    ("Policy Board cuts interest rate by 25 basis points to 1.5 percent in a 7-2 vote.", "direction"),
    ("Policy Board stuns markets and raises interest rate to 1.5 percent.", "not plain"),
    ("Policy Board raises interest rate to 1.5 percent because of inflation.", "guess")])
def test_a_caption_stands_only_on_its_document(cap: str, why: str) -> None:
    got = "; ".join(OF.caption_problems(cap, DOC))
    assert (why in got) if why else got == ""


def test_the_model_gets_one_repair_and_a_second_reading_then_the_title_stands() -> None:
    good = "Policy Board raises interest rate by 25 basis points to 1.5 percent in a 7-2 vote."
    answers = iter([{"caption": good.replace("25", "75"), "importance": 10}, {"caption": good, "importance": 10}, {"supported": True, "why": ""}])
    c = OF.caption(ITEM, DOC, lambda *a: next(answers))
    assert c["text"] == good and "75" in c["problems"][0]
    c = OF.caption(ITEM, DOC, lambda s, u, sch: {"supported": False, "why": "reversed"} if "supported" in sch["properties"] else {"caption": good, "importance": 10})
    assert c["text"] == "" or c["by"] == "the institution's own title"
    assert c["importance"] is None and any("second reading" in p for p in c["problems"])


def test_a_rate_decision_is_never_filtered_out_and_routine_notices_are() -> None:
    it = lambda t, f=FEED: {**ITEM, "title": t, "feed": f}  # noqa: E731
    assert OF.worth_reading(it("Bank Rate maintained at 4% - December 2026 Monetary Policy Summary and Minutes"))
    assert OF.worth_reading(it("Monetary policy decisions"))
    assert not OF.worth_reading(it("Minutes of the Wholesale Markets Committee")) and not OF.worth_reading(it("Speech by the Governor"))


def test_a_feed_is_read_with_its_times_in_utc() -> None:
    x = "<rss><item><title>U.S. Trade &amp;amp; Goods</title><link>https://x/a</link><pubDate>Tue, 08 Dec 2026 08:30:00 EST</pubDate></item><item><title>No date</title><link>https://x/b</link></item></rss>"
    got = OF.parse_feed(x, FEED)
    assert [(g["title"], g["at"]) for g in got] == [("U.S. Trade & Goods", datetime(2026, 12, 8, 13, 30, tzinfo=timezone.utc))]


def test_filing_figures_come_from_that_filing_and_the_same_quarter_a_year_earlier() -> None:
    row = lambda v, s, e, a="A1": {"val": v, "start": s, "end": e, "accn": a, "form": "10-Q"}  # noqa: E731
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [row(99, "2026-09-01", "2026-11-30", "OLD"), row(50, "2026-09-01", "2026-11-30"), row(140, "2026-03-01", "2026-11-30"), row(40, "2025-09-01", "2025-11-30")]}}}}}
    assert OF.period_pair(facts, ("Revenues",), "A1", "10-Q") == (50.0, 40.0, "2026-11-30", "2026-09-01")         # value, a year earlier, period end, period start
    assert OF.period_pair(facts, ("Revenues",), "A1", "10-K") is None


def test_official_news_is_kept_to_markets_and_told_once(monkeypatch: pytest.MonkeyPatch) -> None:
    wh = OF.Feed("whitehouse", "The White House", "https://w", "rss:white-house", "🇺🇸")
    items = [{"at": NOW - timedelta(minutes=m), "title": t, "url": f"https://x/{m}", "feed": f, "summary": ""} for m, t, f in (
        (5, "Statement on monetary policy", FEED), (10, "President signs a bill on schools", wh), (12, "President sets tariff on steel", wh), (40, "Change in the guideline", FEED))]
    caps = {"https://x/5": "Bank of Japan raises interest rates to 1.5 percent.", "https://x/40": "Bank of Japan raises rates by 25 basis points to 1.5 percent.",
            "https://x/10": "White House says President signs a bill on school meals.", "https://x/12": "White House sets a 10% tariff on steel imports."}
    monkeypatch.setattr(OF, "poll", lambda *a, **k: (items, {}))
    monkeypatch.setattr(OF, "read_document", lambda f, it: "")
    monkeypatch.setattr(OF, "caption", lambda it, text, ask: {"text": caps[it["url"]], "by": "t", "importance": 8, "problems": []})
    got, left, _ = W.official_finds(None, NOW, lambda *a: None, back=timedelta(hours=1), seen=set())
    assert [g["text"] for g in got] == [caps["https://x/40"], caps["https://x/12"]] and got[0]["major"] and not got[1]["major"]  # the first paper tells the decision
    assert sorted(x["why"][0] for x in left) == ["no link to a market", "the same decision, told already"]


# --- storing ----------------------------------------------------------------------------------------------------------------------------


def _find(**kw: Any) -> dict[str, Any]:
    return {"key": "move:BTC:down", "size": 6.0, "kind": "move", "at": NOW, "fresh": True, "major": False, "text": "Bitcoin falls below $42,000, down 6.0% in an hour.", "sources": ["GMX"],
            "licences": ["gmx", "coinbase"], "url": "", "evidence": {}, "trigger": {"kind": "move", "subject": "BTC", "name": "Bitcoin", "coin": "BTC", "cls": "crypto", "venue": "gmx",
                                                                                   "start": (NOW - timedelta(hours=1)).isoformat(), "t_move": NOW.isoformat()}, **kw}


def test_a_find_is_stored_once_with_its_chart_and_what_blocks_it(db: Session) -> None:
    r = router(step_up(NOW - timedelta(minutes=20), -6), step_up(NOW - timedelta(minutes=20), -6))
    d = W.store(db, _find(), r, NOW)
    assert d and d.chart_png and d.chart_meta["kind"] == "candles" and d.licence == "blocked" and d.blocked_by == ["gmx", "coinbase"] and d.body.startswith("JUST IN: Bitcoin falls")
    assert W.store(db, _find(size=7.0), r, NOW + timedelta(hours=1)) is None  # the same move
    assert W.store(db, _find(size=9.5), r, NOW + timedelta(hours=1)) is not None  # it grew by half
    c = db.scalar(select(InvCase).where(InvCase.origin == "wire"))
    assert c and c.status == "verified" and c.pending == {} and len(list(db.scalars(select(InvDraft)))) == 2


def test_the_wire_cannot_publish_and_market_data_never_reaches_a_model() -> None:
    import inspect

    src = inspect.getsource(W) + inspect.getsource(MK) + inspect.getsource(LQ) + inspect.getsource(RC)
    for word in ("sendMessage", "sendPhoto", "telegram_client", "tgsend", "edpublish"):
        assert word not in src
    for f in (W.market_finds, W.board_finds, W.us_close_find, W.liquidation_finds, W.record_finds, W.filing_finds, W.official_record_finds):
        assert "ask" not in inspect.signature(f).parameters  # only official text has a way to the caption model
    assert "coinbase" in MK.NO_AI and ml.INSTRUMENTS["BTC"].coin == "BTC"


def test_a_crypto_venues_price_of_gas_or_an_index_says_where_it_comes_from() -> None:
    """21 December: "Natural gas falls to $3.06" was GMX's perpetual contract, told and charted as natural gas itself."""
    assert W.market_name("Natural gas", "commodity", "gmx", "xyz:NATGAS") == "Natural gas on GMX"
    assert W.market_name("Bitcoin", "crypto", "gmx", "BTC") == "Bitcoin"                  # a crypto-asset trades there for real
    assert W.market_name("Gold", "commodity", "bitstamp", "PAXG") == "Gold"                  # a spot venue is not a perpetual one
    assert W.market_name("S&P 500", "index", "gmx", "xyz:SP500").endswith(" on GMX")
