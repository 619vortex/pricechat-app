"""Candlestick charts (2026-12-18, owner: "actual candlestick charts for significant market movements"). The spec refuses a candle that
is not a real one; a move's chart is real hourly OHLC with the move's window shaded, and falls back to the line chart when candles can't
be read. TEST FIXTURES only; nothing reaches the network."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.growth import graphics
from app.growth.chart_spec import Annotation, ChartSpec, Series, SpecError, validate
from app.growth.findings import Finding, chart, n
from app.intel import investigate as INV

END = datetime(2026, 12, 17, 23, 0, tzinfo=timezone.utc)


def _rows(n_: int = 72, jump_at: int = 60, jump: float = 0.01) -> list[dict[str, Any]]:
    out, px = [], 30.0
    for i in range(n_):
        o = px
        c = o * (1 + (jump if jump_at <= i < jump_at + 4 else (0.002 if i % 2 else -0.002)))
        t = int((END - timedelta(hours=n_ - i)).timestamp() * 1000)
        out.append({"t": t, "T": t + 3_599_999, "o": o, "h": max(o, c) * 1.001, "l": min(o, c) * 0.999, "c": c, "v": 100 + i, "n": 50})
        px = c
    return out


class Ctx:
    def __init__(self, rows: list[dict[str, Any]] | None) -> None:
        self.rows, self.asked = rows, []

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        self.asked.append((coin, interval))
        if self.rows is None:
            raise OSError("unreachable")
        return [r for r in self.rows if start.timestamp() * 1000 <= r["t"] < end.timestamp() * 1000]

    def series(self, key: str) -> list:
        return []


def _spec(rows: list[list[float]], closes: list[float] | None = None) -> ChartSpec:
    xs = [(END - timedelta(hours=len(rows) - i)).isoformat() for i in range(len(rows))]
    return ChartSpec(kind="candles", headline="h", source="Data: Hyperliquid", series=[Series(name="s", values=closes or [r[3] for r in rows], x=xs)],
                     y_format="price", options={"ohlc": rows, "interval": "1h"})


def test_the_spec_refuses_a_candle_that_is_not_a_real_one() -> None:
    good = [[10, 11, 9, 10.5]] * 6
    validate(_spec(good))
    with pytest.raises(SpecError, match="low/high"):
        validate(_spec(good[:5] + [[10, 10.2, 9, 10.5]]))  # the close is above the high
    with pytest.raises(SpecError, match="plotted value"):
        validate(_spec(good, closes=[10.5] * 5 + [11.0]))
    with pytest.raises(SpecError, match="one .open, high, low, close. per point"):
        validate(dataclasses.replace(_spec(good), options={"ohlc": good[:5]}))
    with pytest.raises(SpecError, match="at least 5"):
        validate(_spec(good[:4]))


def _move_finding() -> Finding:
    return Finding(key="lane:x", format="extremes", detector="market_lane", subject="SILVER", headline="h",
                   numbers={"pct": n(4.1, "4.1%", "change"), "hrs": n(4, "4", "hours")}, words={"name": "Silver"}, templates=["{name} rose {pct}."],
                   window="", series=[], sources=["hyperliquid"], as_of=END.date(), calculation="", rarity=0.5,
                   chart=chart("series_with_marker", "Silver", "Unusual move", [], sources=["hyperliquid"], as_of=END.date(), hero="pct",
                               headline="in {hrs} hours", dek="Hyperliquid's Silver perpetual, hourly", y_format="num"))


def _case() -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(trigger={"kind": "move", "coin": "xyz:SILVER", "name": "Silver", "hours": 4,
                                    "start": (END - timedelta(hours=12)).isoformat(), "t_move": (END - timedelta(hours=8)).isoformat()})


def test_a_move_is_drawn_as_real_hourly_candles_with_its_window_shaded() -> None:
    ctx = Ctx(_rows())
    f = INV._chart_points(ctx, _move_finding(), _case())
    ch = f.chart
    assert ch["kind"] == "candles" and ctx.asked[0] == ("xyz:SILVER", "1h")
    assert len(ch["options"]["ohlc"]) == len(ch["series"][0]["points"]) and all(r[1] >= max(r[0], r[3]) for r in ch["options"]["ohlc"])
    band = next(a for a in ch["annotations"] if a["type"] == "xband")
    assert band["x"] == (END - timedelta(hours=12)).isoformat() and band["x2"] == (END - timedelta(hours=9)).isoformat()  # the 4 hourly candles
    t_move = END - timedelta(hours=8)
    assert all(datetime.fromisoformat(x) < t_move for x, _ in ch["series"][0]["points"])  # nothing after the move's own as-of
    png, meta = graphics.render_graphic(ch, "x", f)
    assert png[:4] == b"\x89PNG" and meta.get("label_overlaps", 0) == 0


def test_no_candles_keeps_the_line_chart() -> None:
    f = INV._chart_points(Ctx(None), _move_finding(), _case())
    assert f.chart["kind"] == "series_with_marker"
