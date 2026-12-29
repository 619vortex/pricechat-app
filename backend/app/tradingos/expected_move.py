"""The expected move under an "fc" chart: how far the next candle is likely to go, from the market's own recent volatility.

Owner, 2026-12-22: "i really want the arch". Measured before it was shown (Hyperliquid candles, 12 markets x 1h/4h/1d, the last 250
candles of each forecast one step ahead from the past only, scored by QLIKE):
  * GARCH(1,1), Student t, on 500 candles (the `arch` library): better than the 20-candle average in 30 of 31 series, and level with
    RiskMetrics EWMA (better in 17 of 31; mean QLIKE 1.988 against 1.999).
  * On 180 candles GARCH was worse than EWMA (13 of 34), so GARCH is used only with at least GARCH_MIN returns; below that, EWMA.
  * The +-1 sigma range held about 79% of the next candles (fat tails: most candles are small), hence "about 4 in 5".
Nothing here is a direction call. Any failure means no line (the chart is answered as before)."""
from __future__ import annotations

import math
import warnings
from typing import Any

GARCH_MIN = 400  # returns: below this, EWMA (as good or better in the measurement)
WINDOW = 500  # returns GARCH is fitted on
EWMA_MIN = 60
LAMBDA = 0.94  # RiskMetrics
CANDLES_WANTED = WINDOW + 1


def _returns(closes: list[float]) -> list[float]:
    return [100.0 * math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]


def _ewma(r: list[float]) -> float:
    v = sum(x * x for x in r[:30]) / 30
    for x in r[30:]:
        v = LAMBDA * v + (1 - LAMBDA) * x * x
    return v


def _garch(r: list[float]) -> float:
    from arch import arch_model  # heavy (scipy, pandas, statsmodels): imported only when an fc chart asks

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = arch_model(r[-WINDOW:], mean="Zero", vol="GARCH", p=1, q=1, dist="t", rescale=False).fit(disp="off", show_warning=False)
        v = float(res.forecast(horizon=1, reindex=False).variance.values[-1, 0])
    return v


def estimate(closes: list[float]) -> dict[str, Any] | None:
    """{"pct": one-sigma move in %, "low", "high": the price range, "method": "GARCH" | "EWMA", "n": returns used}, or None."""
    r = _returns(closes)
    if len(r) < EWMA_MIN or not closes or closes[-1] <= 0:
        return None
    method, var = "EWMA", _ewma(r)
    if len(r) >= GARCH_MIN:
        try:
            g = _garch(r)
            if math.isfinite(g) and g > 0:
                method, var = "GARCH", g
        except Exception:  # noqa: BLE001 - an unfitted model is not a reason to fail the chart: EWMA stands
            pass
    sigma = math.sqrt(var)
    if not math.isfinite(sigma) or sigma <= 0 or sigma > 50:  # a 50% one-sigma candle is broken data, not a forecast
        return None
    last = closes[-1]
    return {"pct": sigma, "low": last * math.exp(-sigma / 100), "high": last * math.exp(sigma / 100), "method": method,
            "n": min(len(r), WINDOW if method == "GARCH" else len(r))}


def line(est: dict[str, Any] | None, tf_label: str, fmt_price: Any) -> str:
    """One caption line, or "" without an estimate."""
    if not est:
        return ""
    return (f"Expected move next {tf_label}: ±{est['pct']:.1f}% ({fmt_price(est['low'])} – {fmt_price(est['high'])}); "
            "in testing about 4 in 5 candles stayed inside")
