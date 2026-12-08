"""The compact market readout under every chart: price, trend, the three main indicators (RSI, MACD, EMA 20/50), support /
resistance, the signal, one Kiwi Take and the update time. Every value is computed from the market's real candles (closed candles for the indicators) and its live
price; nothing is estimated.

Signal: on a Hyperliquid perpetual it is the published signal rules (signals.analyze, the same answer /signal gives); on
other markets those rules can't run (they need Hyperliquid's book, funding and volume), so the candle-only part of the
same rules decides and the line says "chart rules". WAIT means no setup passes every rule right now, with the first reason.

Kiwi Take: one observation picked by code from the numbers (no language model), never a recommendation.

/chart terminal (owner, 2026-12-05): an ACTIVE signal is the rules' own setup (signals.analyze passed) whose risk/reward,
recomputed from its reference entry (the middle of the stated entry zone, never the price now) with the same fees and
spread the rules charge, still meets the minimum. Anything else is WAIT, with at most a WATCH idea (lower conviction, never
traded or published). The signal rules and thresholds are untouched: this only decides how a result is shown."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any

from app.tradingos import indicators as ind
from app.tradingos.market import Candle, MarketData, MarketError, fmt_price
from app.tradingos.signals import closed

MIN_CANDLES = 60  # for EMA 50 + RSI 14
RULE_CANDLES = 120  # what the signal rules need
MIN_RR = 1.6  # signals.analyze's default minimum (TsSettings.min_rr when settings are given)


@dataclass
class Readout:
    price: float
    change_24h: float | None
    trend: str  # Bullish | Bearish | Neutral
    rsi: float | None
    support: float | None
    resistance: float | None
    signal: str  # LONG | SHORT | WAIT
    signal_note: str  # why WAIT, or the setup in a few words
    rules: str  # "signal rules" | "chart rules"
    take: str
    updated: datetime
    indicators: tuple[str, ...] = ()  # the three main indicators in words (indicators.main_three_lines)
    plan: Any = None  # signals.Watch: the rules' setup (full) or the most promising idea; drawn on the chart and in the caption
    market: list[str] = field(default_factory=list)  # funding / OI / volume, when known
    short: str = ""  # the three indicators on one line (indicators.main_three_short), for the compact caption
    active: bool = False  # an active signal: the rules' setup, R/R from its reference entry at least min_rr
    rr: float | None = None  # the plan's risk/reward from its reference entry, after fees and spread (rr_from_entry)
    min_rr: float = MIN_RR
    funding: float | None = None  # hourly funding rate (Hyperliquid perps only); None = not known, shown "n/a"
    oi_usd: float | None = None  # open interest in USD (Hyperliquid perps only)
    volume_24h: float | None = None

    @property
    def status(self) -> str:
        """LONG / SHORT (an active signal), WATCH (no signal, an idea to watch) or WAIT (no signal, no idea)."""
        if self.active and self.plan is not None:
            return self.plan.side
        return "WATCH" if self.plan is not None else "WAIT"


def rr_from_entry(plan: Any, spread_bps: float = 0.0) -> float:
    """Risk/reward measured from the plan's reference entry (the middle of its entry zone), with the costs signals.analyze
    charges (taker fee both ways + the spread). 0 when the stop or the target is on the wrong side of the entry."""
    from app.tradingos.signals import TAKER_FEE

    mid = (plan.entry[0] + plan.entry[1]) / 2
    sign = 1 if plan.side == "LONG" else -1
    if mid <= 0 or sign * (plan.target - mid) <= 0 or sign * (mid - plan.stop) <= 0:
        return 0.0
    cost = mid * (2 * TAKER_FEE) + mid * max(spread_bps, 0.0) / 10_000
    return (abs(plan.target - mid) - cost) / (abs(mid - plan.stop) + cost)


def validate(plan: Any, signal: str, spread_bps: float, min_rr: float) -> tuple[Any, float | None, bool]:
    """(plan as shown, its R/R from the reference entry, active?). Active only for the rules' own setup (plan.full) on the
    side the rules decided, with R/R from the reference entry at least min_rr; a full plan that fails is shown as a watch."""
    if plan is None:
        return None, None, False
    rr = rr_from_entry(plan, spread_bps)
    active = bool(plan.full and signal in ("LONG", "SHORT") and plan.side == signal and rr + 1e-9 >= min_rr)
    if plan.full and not active:
        plan = replace(plan, full=False, idea=f"the rules' setup, R/R {rr:.2f} from its entry is below {min_rr:g}")
    return replace(plan, rr=round(rr, 2)), rr, active


def _trend(closes: list[float]) -> tuple[str, list[float], list[float]]:
    e20, e50 = ind.ema(closes, 20), ind.ema(closes, 50)
    if not (e20 and e50 and len(e50) > 6):
        return "Neutral", e20, e50
    price = closes[-1]
    if e20[-1] > e50[-1] and e50[-1] > e50[-6] and price > e50[-1]:
        return "Bullish", e20, e50
    if e20[-1] < e50[-1] and e50[-1] < e50[-6] and price < e50[-1]:
        return "Bearish", e20, e50
    return "Neutral", e20, e50


def chart_rules(c: list[Candle]) -> tuple[str, str]:
    """The candle-only checks of signals.analyze (trend, pullback, RSI, MACD, room to the next level). The market checks it
    can't make here (volume, spread, depth, funding, BTC, costs) are left out, which the caption's "chart rules" says."""
    if len(c) < RULE_CANDLES:
        return "WAIT", "not enough price history"
    closes, highs, lows = [x.c for x in c], [x.h for x in c], [x.l for x in c]
    trend, e20, e50 = _trend(closes)
    rsi, macd, atr, prev = ind.rsi(closes), ind.macd(closes), ind.atr(highs, lows, closes), ind.macd(closes[:-1])
    if not (rsi is not None and macd and atr):
        return "WAIT", "indicators unavailable"
    side = {"Bullish": "LONG", "Bearish": "SHORT"}.get(trend)
    if side is None:
        return "WAIT", "no clear trend"
    price = closes[-1]
    if abs(price - e20[-1]) / atr > 0.6:
        return "WAIT", "price stretched away from EMA20"
    lo, hi = (40, 65) if side == "LONG" else (35, 60)
    if not lo <= rsi <= hi:
        return "WAIT", f"RSI {rsi:.0f} out of range for a {side.lower()}"
    turning = prev is not None and ((side == "LONG" and macd[2] > prev[2]) or (side == "SHORT" and macd[2] < prev[2]))
    if not (turning or (side == "LONG" and macd[2] > 0) or (side == "SHORT" and macd[2] < 0)):
        return "WAIT", "momentum against the trend"
    support, resistance = ind.swing_levels(highs[:-1], lows[:-1], 48)
    sign = 1 if side == "LONG" else -1
    wall = resistance if side == "LONG" else support
    if 0 < sign * (wall - price) < 0.5 * atr:
        return "WAIT", f"{'resistance' if side == 'LONG' else 'support'} right ahead at {fmt_price(wall)}"
    return side, f"{'up' if side == 'LONG' else 'down'}trend pullback to EMA20"


def kiwi_take(price: float, trend: str, rsi: float | None, support: float | None, resistance: float | None, atr: float | None,
              e20: float | None, change_24h: float | None) -> str:
    """One short observation from the numbers, most notable first."""
    from app.tradingos.signalcard import px

    def _px(v: float) -> str:  # 60,812 (signalcard.px) · 40 · 0.8123 (no trailing zeros)
        return px(v) if abs(v) >= 1000 else fmt_price(v)

    near = 0.5 * atr if atr else price * 0.004
    if resistance and 0 <= resistance - price <= near:
        return f"Pressing resistance at {_px(resistance)}" + (f" with RSI {rsi:.0f}: momentum is stretched." if rsi and rsi >= 65 else ".")
    if support and 0 <= price - support <= near:
        return f"Sitting on support at {_px(support)}" + (f" with RSI {rsi:.0f}: selling looks stretched." if rsi and rsi <= 35 else ".")
    if rsi is not None and rsi >= 70:
        return f"RSI {rsi:.0f}: overbought on this timeframe after the run-up."
    if rsi is not None and rsi <= 30:
        return f"RSI {rsi:.0f}: oversold on this timeframe after the drop."
    if e20 and atr and trend != "Neutral" and abs(price - e20) / atr <= 0.6:
        return f"{'Uptrend' if trend == 'Bullish' else 'Downtrend'} intact; price is back near the 20 EMA."
    if e20 and atr and trend != "Neutral":
        return f"{'Uptrend' if trend == 'Bullish' else 'Downtrend'} intact, {abs(price - e20) / atr:.1f} ATR from the 20 EMA."
    if change_24h is not None and abs(change_24h) >= 8:
        return f"{change_24h:+.1f}% in 24 hours: a big move for one day."
    if support and resistance:
        return f"Ranging between {_px(support)} and {_px(resistance)}."
    return "No clear direction on this timeframe."


def read(listing: Any, candles: list[Candle], tf: str, md: MarketData | None = None, settings: Any = None,
         signal: bool = True) -> Readout:
    """The readout for one market. `listing` is a venues.Listing; on Hyperliquid the signal comes from signals.analyze.
    `signal=False` ("fc"): the chart read only. The signal rules, chart rules and best plan are never run (signal "", plan None)."""
    c = closed(candles, tf)
    closes, highs, lows = [x.c for x in c], [x.h for x in c], [x.l for x in c]
    trend, e20, e50 = _trend(closes) if len(c) >= MIN_CANDLES else ("Neutral", [], [])
    rsi = ind.rsi(closes) if len(c) >= 15 else None
    atr = ind.atr(highs, lows, closes) if len(c) >= 15 else None
    support, resistance = ind.swing_levels(highs, lows, 48) if c else (None, None)
    from app.tradingos import signals

    price = listing.price or (candles[-1].c if candles else 0.0)
    market: list[str] = []
    funding = oi_usd = None
    volume = listing.volume_24h
    if listing.venue == "hyperliquid" and md is not None:
        try:
            m = md.market(listing.symbol)
            market = [f"funding {m.funding * 100:+.4f}%/h", f"OI {usd_short(m.oi_usd)}", f"24h vol {usd_short(m.day_volume)}"]
            funding, oi_usd, volume = m.funding, m.oi_usd, m.day_volume
        except MarketError:
            pass
    elif listing.volume_24h:
        market = [f"24h vol {usd_short(listing.volume_24h)}"]
    take = kiwi_take(price, trend, rsi, support, resistance, atr, e20[-1] if e20 else None, listing.change_24h)
    if not signal:
        return Readout(price=price, change_24h=listing.change_24h, trend=trend, rsi=round(rsi, 1) if rsi is not None else None, support=support,
                       resistance=resistance, signal="", signal_note="", rules="", take=take, updated=datetime.now(timezone.utc),
                       indicators=tuple(ind.main_three_lines(ind.main_three(closes))), plan=None, market=market,
                       short=ind.main_three_short(ind.main_three(closes)), funding=funding, oi_usd=oi_usd, volume_24h=volume)
    a = signals.Analysis(coin=listing.tag, decision="NO TRADE")
    if listing.venue == "hyperliquid" and md is not None:
        try:
            kw = {} if settings is None else {"min_volume": settings.min_volume_usd, "max_spread_bps": settings.max_spread_bps, "min_rr": settings.min_rr}
            a = signals.analyze(md, listing.symbol, tf, **kw)
            sig, note = ("WAIT", a.reasons[0] if a.reasons else "no setup") if a.decision == "NO TRADE" else (a.decision, "setup passes every rule")
            if a.indicators.get("support") is not None:  # the same levels the rules used
                support, resistance = a.indicators["support"], a.indicators["resistance"]
        except MarketError as e:
            sig, note = "WAIT", f"signal rules unavailable ({e})"
        rules = "signal rules"
    else:
        sig, note = chart_rules(c)
        rules = "chart rules"
    a.indicators = {**signals.chart_indicators(candles, tf), **a.indicators}
    plan = signals.best_plan(a)
    spread = max(float(a.indicators.get("spread_bps") or 0), float(a.indicators.get("impact_spread_bps") or 0))
    min_rr = float(getattr(settings, "min_rr", None) or MIN_RR)
    plan, rr, active = validate(plan, sig, spread, min_rr)
    take = kiwi_take(price, trend, rsi, support, resistance, atr, e20[-1] if e20 else None, listing.change_24h)  # the rules' levels
    return Readout(price=price, change_24h=listing.change_24h, trend=trend, rsi=round(rsi, 1) if rsi is not None else None, support=support,
                   resistance=resistance, signal=sig, signal_note=note, rules=rules, take=take, updated=datetime.now(timezone.utc),
                   indicators=tuple(ind.main_three_lines(ind.main_three(closes))), plan=plan, market=market,
                   short=ind.main_three_short(ind.main_three(closes)), active=active, rr=rr, min_rr=min_rr, funding=funding,
                   oi_usd=oi_usd, volume_24h=volume)


def tf_label(tf: str) -> str:
    return tf.upper() if tf[-1] in "hdw" else tf  # 4H, 1D, 15m (TradingView style: minutes stay lowercase)


TREND_WORD = {"Bullish": "trend up", "Bearish": "trend down"}  # else "sideways"


def caption(listing: Any, tf: str, r: Readout, brief: bool = False) -> str:
    """The chart caption, Telegram HTML (bot declutter, 2026-12-01: same rules as the compact /signal card): the answer first,
    about 7 short lines, prices without needless decimals (signalcard.px), two emoji markers at most. Title; price, 24h move and
    trend; the three main indicators on one line; support and resistance; the signal (WAIT says "no trade") and the plan or the
    idea being watched; one Kiwi Take; funding / OI / volume and the time last.
    `brief` ("fc sui"): the chart and the read only; the signal and plan are left to /signal, which the caption points to."""
    from app.tradingos.bot import esc
    from app.tradingos.signalcard import _zone, px

    chg = f" · {r.change_24h:+.1f}% 24h" if r.change_24h is not None else ""
    lines = [f"📊 <b>{esc(listing.tag)}</b> | {tf_label(tf)} | {esc(listing.label)}",
             f"<b>{px(r.price)}</b> {listing.quote}{chg} · {TREND_WORD.get(r.trend, 'sideways')}"]
    if not brief:  # the answer right under the price: WAIT says "no trade"; a setup only when every rule passes
        if r.signal == "WAIT":
            lines.append(f"<b>WAIT</b> · no trade · {esc(r.signal_note)} ({r.rules})")
        else:
            lines.append(f"<b>{r.signal}</b> · passes every rule ({r.rules})")
        p = r.plan
        if p is not None:
            lo, hi = p.entry
            head = f"Plan: {p.side}" if p.full else f"Watching: {p.side} {esc(p.idea)}"
            lines.append(f"{head} · Entry {_zone(lo, hi)} · Stop {px(p.stop)} · Target {px(p.target)} · R/R {p.rr:.1f}")
    if r.short:
        lines.append(esc(r.short))
    elif r.rsi is not None:
        lines.append(f"RSI {r.rsi:.0f}")
    lines += [f"Support {px(r.support) if r.support else 'n/a'} · Resistance {px(r.resistance) if r.resistance else 'n/a'}",
              f"🥝 {esc(r.take)}", " · ".join([*r.market, f"{r.updated:%H:%M} UTC"])]
    if brief:  # "fc": the chart read only. No signal, side, entry, stop, target or R/R ever (that's /signal)
        lines.append(f"Trade analysis: /signal {esc(listing.symbol if listing.venue == 'hyperliquid' else listing.tag.lstrip('$'))}")
    return "\n".join(lines)


def _funding(r: Readout) -> str:
    return f"{r.funding * 100:+.4f}%/h" if r.funding is not None else "n/a"


def _status_line(r: Readout) -> str:
    """The answer, one line. Active: LONG / SHORT. Otherwise WAIT and why (the rules' first reason, shortened)."""
    from app.tradingos.bot import esc

    if r.active and r.plan is not None:
        return f"{'🟢' if r.plan.side == 'LONG' else '🔴'} <b>{r.plan.side}</b> · active signal"
    if r.rules == "chart rules" and r.signal in ("LONG", "SHORT"):
        why = f"chart rules lean {r.signal.lower()} (candle checks only)"
    elif r.signal in ("LONG", "SHORT"):  # the rules passed but the plan failed the R/R check from its entry
        why = f"R/R {r.rr:.2f} from entry below {r.min_rr:g}" if r.rr is not None else "no valid plan"
    else:
        why = r.signal_note or "no setup"
    why = why if len(why) <= 70 else why[:67].rstrip(" ,(") + "…"
    return f"⏸ <b>WAIT</b> · no active signal · {esc(why)}"


def compact_caption(listing: Any, tf: str, r: Readout) -> str:
    """/chart's caption (owner, 2026-12-05): price, 24h change, trend, the signal status, the potential setup, RSI, OI and
    funding. Short lines for a phone, Telegram HTML, no links (the Trade button carries the sign-up link). The indicator
    reasoning, levels and notes are behind Full Analysis (full_analysis)."""
    from app.tradingos.bot import esc
    from app.tradingos.signalcard import _zone, px

    chg = f" · {r.change_24h:+.1f}% 24h" if r.change_24h is not None else ""
    lines = [f"📊 <b>{esc(listing.tag)}</b> | {tf_label(tf)} | {esc(listing.label)}",
             f"<b>{px(r.price)}</b> {esc(listing.quote)}{chg} · {TREND_WORD.get(r.trend, 'sideways')}", _status_line(r)]
    p = r.plan
    if p is not None:
        lo, hi = p.entry
        # an active signal's R/R is at least the minimum, rounded as on the /signal card; a watch idea's is rounded down, so
        # one just under the minimum never reads as meeting it
        shown = (round(r.rr, 1) if r.active else math.floor(r.rr * 10) / 10) if r.rr is not None else None
        levels = f"Entry {_zone(lo, hi)} · Stop {px(p.stop)} · Target {px(p.target)} · R/R {shown:.1f}" if shown is not None else ""
        if r.active:
            lines.append(levels)
        else:
            lines += [f"👀 Watch {p.side.lower()}: {esc(p.idea)}", levels]
    rsi = f"RSI {r.rsi:.0f}" if r.rsi is not None else "RSI n/a"
    lines.append(f"{rsi} · OI {usd_short(r.oi_usd) if r.oi_usd else 'n/a'} · Funding {_funding(r)}")
    return "\n".join(x for x in lines if x)


def full_analysis(listing: Any, tf: str, r: Readout) -> str:
    """Full Analysis (the button under /chart): the signal and why, the setup with exact prices and how its R/R is measured,
    the three main indicators in words, support / resistance, the market numbers, the Kiwi Take and when it was read."""
    from app.tradingos.bot import esc

    out = [f"📊 <b>{esc(listing.tag)} · {tf_label(tf)} · full analysis</b>", esc(listing.label), ""]
    if r.active and r.plan is not None:
        out.append(f"<b>Signal</b> {r.plan.side}: passes every rule ({r.rules})")
    else:
        out.append(f"<b>Signal</b> WAIT, no active signal: {esc(r.signal_note or 'no setup')} ({r.rules})")
        if r.rules == "chart rules":
            out.append("Chart rules are the candle checks only (trend, pullback, RSI, MACD, room to the next level); "
                       "the volume, spread, depth, funding and BTC checks of the full rules don't run on this market.")
    p = r.plan
    if p is not None:
        mid = (p.entry[0] + p.entry[1]) / 2
        out += ["", f"<b>{'Setup' if r.active else 'Watch idea'}</b> {p.side}" + ("" if r.active else f": {esc(p.idea)}"),
                "<code>"
                f"Entry  {fmt_price(p.entry[0])}–{fmt_price(p.entry[1])}\n"
                f"Stop   {fmt_price(p.stop)}\n"
                f"Target {fmt_price(p.target)}\n"
                f"R/R    {r.rr:.2f} (min {r.min_rr:g})</code>",
                f"R/R is measured from the reference entry {fmt_price(mid)} (the middle of the entry zone), after fees and spread, "
                "not from the price now."]
        if not r.active:
            out.append("A watch idea is not a signal: it is never published or traded.")
    out += ["", "<b>Indicators</b>", *(esc(x) for x in r.indicators)] if r.indicators else []
    out.append(f"<b>Levels</b> Support {fmt_price(r.support) if r.support else 'n/a'} · "
               f"Resistance {fmt_price(r.resistance) if r.resistance else 'n/a'} (48-candle swing)")
    out.append(f"<b>Market</b> funding {_funding(r)} · OI {usd_short(r.oi_usd) if r.oi_usd else 'n/a'} · "
               f"24h vol {usd_short(r.volume_24h) if r.volume_24h else 'n/a'}")
    out += [f"🥝 {esc(r.take)}", f"Read {r.updated:%H:%M} UTC on closed {tf_label(tf)} candles", "<i>Not financial advice.</i>"]
    return "\n".join(out)


def usd_short(x: float | None) -> str:
    """$6.56B · $312K · $940 (volumes and liquidity at a glance; prices keep fmt_price)."""
    if x is None:
        return "n/a"
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(x) >= div:
            return f"${x / div:,.2f}{unit}" if abs(x) < 100 * div else f"${x / div:,.0f}{unit}"
    return f"${x:,.0f}"
