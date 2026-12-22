"""TA-Lib readings for /ta (owner, 2026-12-22: "i really want the ... ta lib"): trend strength (ADX with +DI/-DI) and the candle
pattern of the last closed candle, from a short list of well-known patterns. Descriptive only, like RSI and MACD: no entries, stops
or targets (that's /signal). TA-Lib (BSD-2-Clause, PyPI wheel with its C library inside) is imported only when /ta asks; without it,
or on too few candles, the lines are simply left out."""
from __future__ import annotations

from typing import Any

ADX_N = 14
# TA-Lib function -> (bullish name, bearish name); TA-Lib answers +100 / -100 on the candle where the pattern completes
PATTERNS = {
    "CDLENGULFING": ("bullish engulfing", "bearish engulfing"),
    "CDLHAMMER": ("hammer", None),
    "CDLSHOOTINGSTAR": (None, "shooting star"),
    "CDLMORNINGSTAR": ("morning star", None),
    "CDLEVENINGSTAR": (None, "evening star"),
    "CDL3WHITESOLDIERS": ("three white soldiers", None),
    "CDL3BLACKCROWS": (None, "three black crows"),
    "CDLPIERCING": ("piercing line", None),
    "CDLDARKCLOUDCOVER": (None, "dark cloud cover"),
    "CDLHARAMI": ("bullish harami", "bearish harami"),
    "CDLDOJI": ("doji (indecision)", "doji (indecision)"),
}


def _arrays(candles: list[Any]) -> tuple[Any, Any, Any, Any]:
    import numpy as np

    return (np.array([c.o for c in candles], float), np.array([c.h for c in candles], float),
            np.array([c.l for c in candles], float), np.array([c.c for c in candles], float))


def read(candles: list[Any]) -> dict[str, Any] | None:
    """{"adx", "plus_di", "minus_di", "patterns": [names on the last closed candle]} or None (no TA-Lib, too few candles)."""
    if len(candles) < 3 * ADX_N:
        return None
    try:
        import numpy as np
        import talib
    except ImportError:
        return None
    o, h, lo, c = _arrays(candles)
    adx, pdi, mdi = (float(talib.ADX(h, lo, c, ADX_N)[-1]), float(talib.PLUS_DI(h, lo, c, ADX_N)[-1]),
                     float(talib.MINUS_DI(h, lo, c, ADX_N)[-1]))
    if not all(np.isfinite(x) for x in (adx, pdi, mdi)):
        return None
    found = []
    for fn, (bull, bear) in PATTERNS.items():
        v = int(getattr(talib, fn)(o, h, lo, c)[-1])
        name = bull if v > 0 else bear if v < 0 else None
        if name and name not in found:
            found.append(name)
    if len(found) > 1 and "doji (indecision)" in found:  # a named pattern says more than the doji inside it
        found.remove("doji (indecision)")
    return {"adx": adx, "plus_di": pdi, "minus_di": mdi, "patterns": found[:2]}


def strength_words(r: dict[str, Any]) -> str:
    """ADX: under 20 no trend, 20-25 forming, 25-40 strong, over 40 very strong (Wilder's reading)."""
    a = r["adx"]
    level = "no clear trend" if a < 20 else "a trend forming" if a < 25 else "a strong trend" if a < 40 else "a very strong trend"
    side = "buyers ahead" if r["plus_di"] > r["minus_di"] else "sellers ahead"
    return f"ADX {a:.0f}, {level}" + ("" if a < 20 else f", {side} (+DI {r['plus_di']:.0f} / −DI {r['minus_di']:.0f})")


def pattern_words(r: dict[str, Any]) -> str:
    return " and ".join(r["patterns"]) + " on the last closed candle" if r["patterns"] else ""
