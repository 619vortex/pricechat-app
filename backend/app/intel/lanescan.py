"""The market lane's detection over a past window (the shadow runner and historical replays): the lane's own instruments, its calibrated
lines (newsdesk.marketlane.calibrate: each asset's percentile of its own history, never below the class floor) and its market hours, applied
to Hyperliquid's hourly closes. One trigger per asset and direction per 24 hours (the lane's SAME_MOVE rule): the hour that passed its
line by the most. Detection only: nothing here posts, and the live lane is untouched (it calls investigate.offer_lane_moves itself).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.intel import investigate as INV
from app.newsdesk import marketlane as ML


class _Reader:
    """marketlane's Reader interface (candles) over the tools' Fetch (paced; a research run may cache it)."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        try:
            return self.ctx.candles(coin, interval, start, end)
        except Exception:  # noqa: BLE001 - one market unreadable: skipped, like the lane
            return []


def scan(ctx: Any, since: datetime, until: datetime, *, keys: list[str] | None = None) -> list[dict[str, Any]]:
    reader = _Reader(ctx)
    found: list[tuple[Any, str, float, datetime, datetime, float, float, float, int, int]] = []
    for key in keys or list(ML.INSTRUMENTS):
        inst = ML.INSTRUMENTS[key]
        cal = ML.calibrate(reader, inst, since)  # the lines as the lane had them when the window opened
        rows = [r for r in reader.candles(inst.coin, "1h", since - timedelta(days=4), until) if r["n"] > 0]
        if len(rows) < 30:
            continue
        by_open = {r["t"]: r for r in rows}
        for i, r in enumerate(rows):
            t_close = datetime.fromtimestamp(r["T"] / 1000 + 0.001, tz=timezone.utc)
            if not (since <= t_close <= until) or not ML.is_open(inst, t_close - timedelta(minutes=1)):
                continue
            for w in inst.windows:
                if w == "day":
                    ref_at = ML.previous_close(inst, t_close)
                else:
                    ref_at = ML.last_open_at(inst, t_close - ML.WSPAN[w])
                    if ref_at is None:
                        continue
                ref_open = int((ref_at.timestamp() // 3600) * 3600 * 1000) - 3_600_000  # the hourly candle that closed at / before ref_at
                ref = by_open.get(ref_open)
                if ref is None or ref["c"] <= 0:
                    continue
                pct = (r["c"] / ref["c"] - 1) * 100
                line = float(cal["lines"].get(w) or inst.floors.get(ML.WKEY[w], 0.0))
                if line <= 0 or abs(pct) < line:
                    continue
                hours = max(1, round((r["t"] - ref_open) / 3_600_000))
                found.append((inst, w, pct, datetime.fromtimestamp(ref["T"] / 1000 + 0.001, tz=timezone.utc), t_close, r["c"], ref["c"], line, hours, r["t"]))
    # one per asset and direction per 24 h: the biggest ratio to its line
    found.sort(key=lambda x: (x[0].key, x[2] > 0, x[4]))
    out: list[dict[str, Any]] = []
    cluster: list[Any] = []

    def flush() -> None:
        if cluster:
            best = max(cluster, key=lambda x: abs(x[2]) / x[7])
            inst, w, pct, t0, t1, px, ref, line, hours, t_end = best
            trig = INV.lane_trigger(inst, pct=pct, hours=hours, t_start=t0, t_move=t1, price=px, ref=ref, line=line, t_end_ms=t_end)
            trig["t_end"] = datetime.fromtimestamp(t_end / 1000, tz=timezone.utc).isoformat()
            trig["window"] = w
            trig["major"] = abs(pct) >= line * ML.MAJOR_MULTIPLE
            out.append(trig)
            cluster.clear()

    for x in found:
        if cluster and (cluster[-1][0].key != x[0].key or (cluster[-1][2] > 0) != (x[2] > 0) or x[4] - cluster[0][4] > ML.SAME_MOVE):
            flush()
        cluster.append(x)
    flush()
    return sorted(out, key=lambda t: t["t_move"])
