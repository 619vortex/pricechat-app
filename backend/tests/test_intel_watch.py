"""The continuous detection pass (app/intel/watch.py, 2026-12-18): the live Hyperliquid sweep against each market's own history, crowded
positioning, the Terminal's real-time signals from a cursor, releases the same day, batch discovery only on new data, newsworthiness
ordering, and the investigator's tick running it every pass. TEST FIXTURES only: a fake snapshot and fake candles; nothing reaches the
network."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.intel import investigate as INV
from app.intel import watch as W
from app.models.benchmark import EdSignal
from app.models.investigations import InvCase

NOW = datetime(2026, 12, 18, 15, 7, tzinfo=timezone.utc)


def ctx_row(name: str, mark: float, prev: float, vol: float = 5e7, oi: float = 1e6, funding: float = 0.0000125) -> tuple[dict, dict]:
    return {"name": name}, {"markPx": str(mark), "oraclePx": str(mark), "prevDayPx": str(prev), "dayNtlVlm": str(vol),
                            "openInterest": str(oi), "funding": str(funding)}


class FakeFetch:
    def __init__(self, main: list[tuple[dict, dict]], xyz: list[tuple[dict, dict]] | None = None, fail: bool = False) -> None:
        self.main, self.xyz, self.fail, self.posts = main, xyz or [], fail, []

    def post(self, url: str, body: dict[str, Any]) -> Any:
        self.posts.append(body)
        if self.fail:
            raise OSError("down")
        rows = self.xyz if body.get("dex") == "xyz" else self.main
        return [{"universe": [u for u, _ in rows]}, [c for _, c in rows]]


class FakeCtx:
    """Daily candles: a calm market moving `sd` percent a day, alternating sign (so its own daily standard deviation is `sd`)."""

    def __init__(self, fetch: FakeFetch, sd: dict[str, float] | None = None, big_day: dict[str, float] | None = None, cal: list | None = None) -> None:
        self.fetch, self.sd, self.big_day, self.cal, self.reads = fetch, sd or {}, big_day or {}, cal or [], []
        self.resolver = SimpleNamespace(calendar=lambda name, a, b: [e for e in self.cal if e["cal"] == name], unavailable={})

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        self.reads.append((coin, interval))
        sd, out, c = self.sd.get(coin, 1.0), [], 100.0
        day0 = (end - timedelta(days=150)).replace(hour=0, minute=0, second=0, microsecond=0)
        for i in range(150):
            c *= 1 + (sd / 100) * (1 if i % 2 else -1)
            if i == 75 and coin in self.big_day:
                c *= 1 + self.big_day[coin] / 100
            t = int((day0 + timedelta(days=i)).timestamp() * 1000)
            out.append({"t": t, "T": t + 86_399_999, "o": c, "h": c, "l": c, "c": c, "n": 10, "v": 1e7})  # about $1bn a day
        return out

    def tickers(self) -> tuple[dict, dict, dict]:
        return {"NVDA": 1045810}, {}, {1045810: "NVIDIA CORP"}


def _state() -> dict[str, Any]:
    return {}


def test_a_market_moving_far_outside_its_own_history_is_found_and_a_noisy_one_is_not() -> None:
    fetch = FakeFetch([ctx_row("HYPE", 112, 100), ctx_row("WILD", 112, 100), ctx_row("TINY", 150, 100, vol=1e5)])
    ctx = FakeCtx(fetch, sd={"HYPE": 1.0, "WILD": 6.0})
    trigs = W.sweep(ctx, W.snapshot(fetch), _state(), NOW)
    moves = [t for t in trigs if t["kind"] == "move"]
    assert [t["subject"] for t in moves] == ["HYPE"]  # +12% is 12 sd for a 1%-a-day market, 2 sd for a 6%-a-day one; TINY is illiquid
    t = moves[0]
    assert t["detector"] == "universe_sweep" and t["z"] >= 10 and t["direction"] == "up" and t["hours"] == 24 and t["cls"] == "crypto"
    assert 0 < t["score"] <= 100 and INV.case_key(t).startswith("move:HYPE:")


def test_a_rarer_but_smaller_move_counts_when_nothing_bigger_happened_for_half_a_year() -> None:
    fetch = FakeFetch([ctx_row("AAA", 102.7, 100)])
    st = W.move_stats(2.7, FakeCtx(fetch).candles("AAA", "1d", NOW - timedelta(days=200), NOW))
    assert 2.5 <= st["z"] < 3.0 and st["days_since_bigger"] >= 149
    assert [t["subject"] for t in W.sweep(FakeCtx(fetch), W.snapshot(fetch), _state(), NOW) if t["kind"] == "move"] == ["AAA"]
    st2 = W.move_stats(2.7, FakeCtx(fetch, big_day={"AAA": 9.0}).candles("AAA", "1d", NOW - timedelta(days=200), NOW))
    assert st2["days_since_bigger"] < 180  # a bigger day 75 days ago: no longer rare


def test_stock_and_commodity_perps_get_their_names_and_classes() -> None:
    fetch = FakeFetch([], xyz=[ctx_row("xyz:NVDA", 112, 100, vol=3e6), ctx_row("xyz:GOLD", 108, 100, vol=3e6)])
    moves = {t["subject"]: t for t in W.sweep(FakeCtx(fetch, sd={"xyz:NVDA": 1.0, "xyz:GOLD": 0.8}), W.snapshot(fetch), _state(), NOW)}
    assert moves["NVDA"]["cls"] == "stock" and moves["NVDA"]["coin"] == "xyz:NVDA"
    assert moves["GOLD"]["cls"] == "metals" and moves["GOLD"]["name"] == "Gold"


def test_crowded_positioning_funding_extreme_and_an_open_interest_jump_within_a_day() -> None:
    state: dict[str, Any] = {}
    f1 = FakeFetch([ctx_row("PUMP", 100, 100, oi=100_000, funding=0.00015)])  # 0.015%/h = 131% a year; OI $10m
    trigs = W.sweep(FakeCtx(f1), W.snapshot(f1), state, NOW - timedelta(hours=24))
    assert [t["detector"] for t in trigs] == ["funding_extreme"] and trigs[0]["side"] == "longs pay" and trigs[0]["funding_apr"] > 100
    f2 = FakeFetch([ctx_row("PUMP", 100, 100, oi=150_000)])  # +50% open interest a day later
    jump = [t for t in W.sweep(FakeCtx(f2), W.snapshot(f2), state, NOW) if t["detector"] == "oi_jump"]
    assert len(jump) == 1 and math.isclose(jump[0]["oi_change"], 0.5) and INV.case_key(jump[0]) == f"crowd:PUMP:{NOW.date()}:oi_jump"


def test_a_snapshot_failure_is_no_detection_and_no_crash() -> None:
    fetch = FakeFetch([], fail=True)
    assert W.snapshot(fetch) == [] and W.sweep(FakeCtx(fetch), [], _state(), NOW) == []


def _sig(db: Session, key: str, kind: str, facts: dict[str, Any], title: str = "t") -> EdSignal:
    s = EdSignal(key=key, kind=kind, source="test", title=title, at=NOW, tier=0, facts=facts, url="https://www.sec.gov/x")
    db.add(s)
    db.commit()
    return s


def test_signals_are_read_once_from_a_cursor_that_starts_now(db: Session) -> None:
    state: dict[str, Any] = {}
    _sig(db, "old", "filing", {"cik": "1045810", "name": "Nvidia", "items": {"2.02": "Results"}, "accession": "0-1"})
    assert W.new_signals(db, state) == [] and state["signal_id"] > 0  # history is never replayed
    _sig(db, "sec:0-2", "filing", {"cik": "1045810", "name": "Nvidia", "company": "NVIDIA CORP", "form": "8-K",
                                   "items": {"1.01": "Entry into a Material Definitive Agreement"}, "accession": "0-2"})
    _sig(db, "ex:1", "exchange", {"ticker": "ABC"})
    got = W.new_signals(db, state)
    assert [s.key for s in got] == ["sec:0-2"] and W.new_signals(db, state) == []
    t = W.signal_trigger(got[0], {1045810: "NVDA"})
    assert t["kind"] == "filing" and t["ticker"] == "NVDA" and INV.case_key(t) == "filing:0-2" and t["score"] >= 60


def test_a_lane_anomaly_signal_becomes_a_move_case_sharing_the_lane_key(db: Session) -> None:
    s = _sig(db, "anomaly:GOLD", "anomaly", {"asset": "GOLD", "window": "1h", "pct": -2.4, "price": 4000.0, "line": 0.8, "ratio": 3.0,
                                              "isolated": True})
    t = W.signal_trigger(s)
    assert t["kind"] == "move" and t["detector"] == "signal_anomaly" and t["hours"] == 1 and t["isolated"] is True
    assert INV.case_key(t) == f"move:GOLD:{NOW.date()}:down"


def test_the_pass_opens_the_most_newsworthy_first_and_is_idempotent(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    fetch = FakeFetch([ctx_row("BTC", 109, 100, vol=1e9), ctx_row("SMOL", 115, 100, vol=3e6)])
    ctx = FakeCtx(fetch, sd={"BTC": 1.5, "SMOL": 2.0},
                  cal=[{"cal": "fed", "title": "FOMC statement", "url": "https://www.federalreserve.gov/x", "at": NOW - timedelta(minutes=40)}])
    monkeypatch.setattr(W, "MAX_OPEN_PER_PASS", 2)
    out = W.watch(db, ctx, SimpleNamespace(), NOW)
    cases = {c.id: c for c in db.scalars(select(InvCase))}
    assert out["sweep"] + out["releases"] == 2 and len(cases) == 2
    first = cases[out["opened"][0]]
    assert first.subject == "BTC" and first.origin == "watch:sweep"  # the major's shock outranks a small coin and the release
    monkeypatch.setattr(W, "MAX_OPEN_PER_PASS", 12)
    again = W.watch(db, ctx, SimpleNamespace(), NOW + timedelta(minutes=5))
    assert len(list(db.scalars(select(InvCase)))) == 3 and again["opened"] and all(c not in out["opened"] for c in again["opened"])
    assert W.watch(db, ctx, SimpleNamespace(), NOW + timedelta(minutes=10))["opened"] == []  # the same detections attach, nothing new


def test_a_release_opens_its_case_after_the_wait_the_same_day(db: Session) -> None:
    ev = {"cal": "bls", "title": "Consumer Price Index for November 2026", "url": "https://www.bls.gov/x", "at": NOW - timedelta(minutes=10)}
    ctx = FakeCtx(FakeFetch([]), cal=[ev])
    assert W.watch(db, ctx, SimpleNamespace(), NOW)["releases"] == 0  # 10 minutes after: markets have not reacted yet
    assert W.watch(db, ctx, SimpleNamespace(), NOW + timedelta(minutes=15))["releases"] == 1


def test_batch_detection_runs_only_when_market_memory_has_new_rows(db: Session) -> None:
    from app.models.market_memory import MmSeries

    state: dict[str, Any] = {}
    assert W.batch_due(db, state, NOW) is False  # nothing collected yet
    db.add(MmSeries(series="px:BTC:close", day=NOW.date(), value=1.0, source="hyperliquid", fetched_at=NOW))
    db.commit()
    assert W.batch_due(db, state, NOW) is True and W.batch_due(db, state, NOW + timedelta(hours=2)) is False  # no newer rows
    db.add(MmSeries(series="px:ETH:close", day=NOW.date(), value=1.0, source="hyperliquid", fetched_at=NOW + timedelta(hours=3)))
    db.commit()
    assert W.batch_due(db, state, NOW + timedelta(minutes=30)) is False  # too soon after the last run
    assert W.batch_due(db, state, NOW + timedelta(hours=4)) is True


def test_open_cases_are_advanced_by_newsworthiness_then_age(db: Session) -> None:
    for i, (subj, score) in enumerate((("A", 20.0), ("B", 90.0), ("C", 55.0))):
        db.add(InvCase(key=f"k{i}", origin="t", trigger={"kind": "move", "score": score}, subject=subj, asset_class="crypto", question="q",
                       status="open", stage="detect", stages={}, hypotheses=[], catalyst={}, budget={}, finding={}, pending={},
                       opened_at=NOW + timedelta(minutes=i), next_at=NOW))
    db.commit()
    assert [c.subject for c in INV.next_cases(db, 2)] == ["B", "C"]


def test_new_case_kinds_plan_their_own_evidence() -> None:
    filing = {"kind": "filing", "ticker": "NVDA", "name": "Nvidia", "at": NOW.isoformat(), "items": {"1.01": "x"}, "accession": "a", "cls": "stock"}
    crowd = {"kind": "crowding", "detector": "funding_extreme", "subject": "PUMP", "coin": "PUMP", "name": "PUMP", "cls": "crypto",
             "at": NOW.isoformat(), "day": NOW.date().isoformat()}
    for t, want in ((filing, {"sec.filings", "market_memory.candles", "sec.companyfacts", "edgar.search"}),
                    (crowd, {"calc.window_history", "market_memory.candles"})):
        c = SimpleNamespace(trigger=t, asset_class=t["cls"])
        tools = {name for name, _ in INV.plan(c)}
        assert want <= tools
        for name, args in INV.plan(c):
            spec = next(s for s in INV.TA.list_tools("investigate") if s["name"] == name)
            assert INV.TA.check_args(spec, args) == "", (name, args)


def test_volume_far_above_the_market_s_own_normal_is_found_with_the_move() -> None:
    fetch = FakeFetch([ctx_row("LOUD", 104, 100, vol=6e9)])  # $6bn against about $1bn a day
    trigs = W.sweep(FakeCtx(fetch, sd={"LOUD": 3.0}), W.snapshot(fetch), _state(), NOW)
    spike = [t for t in trigs if t.get("detector") == "volume_spike"]
    assert len(spike) == 1 and spike[0]["volume_ratio"] >= 5 and not [t for t in trigs if t["kind"] == "move"]  # +4% is ordinary for it
