"""/chart with options: "/chart BTC 15m bb oi funding", "/chart ETH 1h macd volume", "/chart BTC 1m depth oi wide".

The words can come in any order (a coin, a timeframe, any options). Every panel is drawn from real data only:
Hyperliquid candles (price, volume and the indicators computed from them), Hyperliquid funding history, Hyperliquid's
order book (depth), and Price Chat's own open-interest history (Hyperliquid publishes only the current value; see oi.py).
Market-structure options (cvd, aggoi, liq, zones, heatmap, walls, twap) come from structure.py; the caption labels each as
observed, aggregated, model estimate or inferred.
When a panel's data isn't available, the caption says why instead of drawing something made up."""

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.tradingos import chart, oi, readout, tickers, venues
from app.tradingos.market import INTERVALS, MarketData, MarketError, fmt_price
from app.tradingos.tickers import Symbol

OPTIONS = {  # what members type -> the panel
    "rsi": "rsi", "bb": "bb", "boll": "bb", "bollinger": "bb", "bands": "bb", "macd": "macd",
    "ma": "ma", "mas": "ma", "ema": "ma", "sma": "ma", "vol": "volume", "volume": "volume",
    "oi": "oi", "openinterest": "oi", "funding": "funding", "fund": "funding", "fr": "funding",
    "depth": "depth", "book": "depth", "ob": "depth", "orderbook": "depth", "wide": "wide",  # no 1-letter words: W is a coin
    "cvd": "cvd", "delta": "cvd", "flow": "cvd", "orderflow": "cvd", "aggoi": "aggoi", "oiall": "aggoi", "oiagg": "aggoi",
    "liq": "liq", "liqs": "liq", "liquidations": "liq", "rekt": "liq", "zones": "zones", "liqmap": "zones", "liqzones": "zones",
    "heatmap": "heatmap", "heat": "heatmap", "walls": "walls", "wall": "walls", "twap": "twap", "algo": "twap",
    "structure": "structure", "pro": "structure",
    "indicator": "indicators", "indicators": "indicators", "inds": "indicators",  # not "ind" / "ta": tickers people chart
}
STRUCTURE = {"cvd", "aggoi", "liq", "walls"}  # what "structure" turns on
INDICATORS = {"rsi", "macd", "ma"}  # what "indicators" turns on: the three main ones (RSI, MACD, EMA 20/50 on price)
NUMERIC_TF = {"1": "1m", "5": "5m", "15": "15m", "30": "30m", "60": "1h", "240": "4h", "1440": "1d"}
WORD_TF = {"h": "1h", "1h": "1h", "60m": "1h", "4h": "4h", "d": "1d", "1d": "1d", "daily": "1d", "day": "1d",
           "hourly": "1h", "weekly": "1w", "week": "1w",
           "h1": "1h", "h4": "4h", "d1": "1d", "w1": "1w"}  # never a bare "w" or "m": W and M are coins. h4/d1: the trading-terminal spelling
# "15min", "15MIN", "15 mins", "1hr", "4hours", "1day", "1wk", "60m", "24h", "7d": a number and a unit, accepted whenever the
# length is a timeframe we chart (so "2h" or "3d" stay unknown words instead of becoming a different chart)
_TF_WORD = re.compile(r"(\d{1,4})(m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks)")
_UNIT_S = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
FC_TIMEFRAMES = ("1m", "5m", "15m", "1h", "4h", "1d", "1w")  # the buttons under an "fc" chart
CHART_TIMEFRAMES = ("15m", "1h", "4h", "1d")  # the buttons under a /chart (owner, 2026-12-05)
TERMINAL_SHOW = 80  # candles on a /chart (wide: TERMINAL_SHOW_WIDE): fewer, larger candles for a phone screen
TERMINAL_SHOW_WIDE = 140
USAGE = ("Usage: /chart BTC 15m [options]\n"
         "Timeframes: 1m 5m 15m 30m 1h 4h 1d 1w\n"
         "Options: indicators (RSI + MACD + EMAs) · rsi · bb · macd · ma · volume · oi · funding · depth · wide\n"
         "Market structure: cvd · aggoi · liq · zones · heatmap · walls · twap · structure (= cvd aggoi liq walls)\n"
         "e.g. fc BTC indicators · /chart BTC 15m bb oi funding · /chart ETH 1h macd volume · /chart BTC 15m cvd liq heatmap")
logger = logging.getLogger(__name__)

DEFAULT_TF = "1h"


class ChartUsageError(ValueError):
    """The command couldn't be understood; the message says how to write it."""


@dataclass
class ChartRequest:
    coin: str  # the asset ("BTC"); the full market as asked is `sym`
    tf: str = DEFAULT_TF
    opts: set[str] = field(default_factory=set)
    sym: Symbol | None = None

    @property
    def wide(self) -> bool:
        return "wide" in self.opts

    @property
    def symbol(self) -> Symbol:
        return self.sym or Symbol(base=self.coin)


def _timeframe(word: str) -> str | None:
    w = word.lower().strip()
    if w in INTERVALS:
        return w
    hit = NUMERIC_TF.get(w) or WORD_TF.get(w)
    if hit:
        return hit
    m = _TF_WORD.fullmatch(w)
    if m:
        unit = "m" if m.group(2).startswith("min") else m.group(2)[0]
        seconds = int(m.group(1)) * _UNIT_S[unit]
        return next((k for k, v in INTERVALS.items() if v == seconds), None)
    return None


def parse(args: list[str], markets: set[str] | None = None) -> ChartRequest:
    """Words in any order: a market (BTC, $BTC, BTCUSDT, $BTCUSDT, BTC/USDT, BTCUSDT.P, a contract address), a timeframe,
    options, and optionally an exchange / market type / chain ("binance", "spot", "perp", "dex", "eth"). Raises
    ChartUsageError with a helpful message (never guesses between two coins). With `markets` (the listed coins), a second
    word is only "another coin" when it really is one; otherwise it's an unknown word."""
    tf, opts, rest = None, set(), []
    for raw in args:
        low = raw.lower().strip(",")
        if not low:
            continue
        if low in OPTIONS:
            opts |= STRUCTURE if OPTIONS[low] == "structure" else INDICATORS if OPTIONS[low] == "indicators" else {OPTIONS[low]}
            continue
        t = _timeframe(low)
        if t:
            if tf and tf != t:
                raise ChartUsageError(f"Two timeframes ({tf} and {t}): pick one.\n\n{USAGE}")
            tf = t
            continue
        rest.append(raw)
    quals, words = tickers.qualifiers(rest)
    sym, unknown = None, []
    for raw in words:
        s = tickers.parse_symbol(raw)
        if s is not None and sym is None:
            sym = s
            continue
        if s is not None and sym is not None and (markets is None or s.base in markets):
            raise ChartUsageError(f"Two coins ({sym.display} and {s.display}): one chart shows one market.\n\n{USAGE}")
        unknown.append(raw)
    if unknown:
        raise ChartUsageError(f"I didn't understand: {', '.join(w.lower() for w in unknown[:5])}.\n\n{USAGE}")
    if sym is None and quals.get("venue") == "hyperliquid" and any(w.lower().strip(",") == "hyperliquid" for w in rest):
        sym = tickers.parse_symbol("hyperliquid")  # "fc hyperliquid": the coin (HYPE), not the exchange with no coin
        quals.pop("venue")
    if sym is None:
        raise ChartUsageError(USAGE)
    try:
        sym = tickers.with_qualifiers(sym, quals)
    except ValueError as e:
        raise ChartUsageError(str(e)) from None
    return ChartRequest(sym.base or tickers.short_address(sym.address or ""), tf or DEFAULT_TF, opts, sym)


def _stamp(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


CAPTION_LIMIT = 1024 - 160  # Telegram's photo-caption limit with room to spare (a note on top, emoji counted twice)
DETAILS_LIMIT = 3600  # the follow-up message, well inside Telegram's 4096
HL_ONLY = {"funding": "Funding", "oi": "OI history", "depth": "Order book depth"}  # Hyperliquid panels


def build(db: Session | None, md: MarketData, req: ChartRequest, vs: Any = None) -> tuple[bytes, str]:
    """(PNG, caption with any details). Blocking: call it in a thread."""
    png, caption, details = build_full(db, md, req, vs)
    return png, caption + (f"\n\n{details}" if details else "")


def build_full(db: Session | None, md: MarketData, req: ChartRequest, vs: Any = None, settings: Any = None,
               brief: bool = False, meta: dict[str, Any] | None = None) -> tuple[bytes, str, str | None]:
    """(PNG, caption, details). /chart (owner, 2026-12-05: compact, mobile-first): the caption is readout.compact_caption
    (price, 24h, trend, signal status, the setup or watch idea, RSI, OI, funding) plus any note about a requested panel that
    couldn't be drawn when it fits; `details` is the Full Analysis text (readout.full_analysis, then the layer list, the
    data-basis lines, every note and the market's other venues: nothing is cut off). With `meta`, meta["listing"] and
    meta["readout"] are what was charted (the bot builds the buttons from them).
    `brief` ("fc sui"): no signal or plan on the chart or in the caption (/signal gives those); details as before.
    Raises venues.NotFound / venues.Ambiguous / MarketError. Blocking: call it in a thread."""
    from app.tradingos.bot import esc

    vs = vs or venues.client()
    listing = venues.resolve(req.symbol, md, vs)
    if meta is not None:  # the market charted (fc's title line)
        meta["listing"] = listing
    hl = listing.venue == "hyperliquid"
    m = md.market(listing.symbol) if hl else None
    if hl:  # owner, 2026-12-05 (/chart speed): the independent reads at once, warming the cache the steps below read from
        _warm(md, listing.symbol, req.tf, brief)
    show = (200 if req.wide else 120) if brief else (TERMINAL_SHOW_WIDE if req.wide else TERMINAL_SHOW)
    warm = 210 if "ma" in req.opts else 60  # extra candles so the indicators (EMA 200 with "ma") are settled at the left edge
    candles = venues.candles(listing, req.tf, show + warm, md, vs)
    if len(candles) < 2:
        raise MarketError(f"Not enough {req.tf} candles for {listing.tag}.")
    notes: list[str] = []
    panels: list[tuple[str, Any]] = []
    start_ms = candles[-show:][0].t if len(candles) > show else candles[0].t
    end_ms = candles[-1].t + INTERVALS[req.tf] * 1000
    for p in ("volume", "rsi", "macd"):
        if p in req.opts:
            panels.append((p, None))
    if not hl:
        for opt, name in HL_ONLY.items():
            if opt in req.opts:
                notes.append(f"{name}: not available for {listing.label}")
    if hl and "funding" in req.opts:
        hours = max(2, min(480, int((end_ms - start_ms) / 3_600_000) + 2))
        try:
            fh = [(t, r) for t, r in md.funding_history(m.coin, hours) if t >= start_ms - 3_600_000]
        except MarketError as e:
            fh = []
            notes.append(f"Funding history unavailable: {e}")
        if fh:
            panels.append(("funding", fh))
            if fh[0][0] > start_ms + 3_600_000:
                notes.append(f"Funding: last {hours} h (Hyperliquid funding is hourly)")
        elif not notes or not notes[-1].startswith("Funding"):
            notes.append("Funding: no funding payments in this window (funding is hourly)")
    if hl and "oi" in req.opts:
        hist = oi.history(db, m.coin, datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)) if db is not None else []
        if len(hist) >= 3:
            panels.append(("oi", [(t * 1000, v) for t, v in hist]))
        else:
            notes.append(f"OI now ${m.oi_usd / 1e6:,.0f}M. No OI chart yet: Hyperliquid has no OI history, Price Chat records it every "
                         "15 min (needs at least 3 snapshots in this window)")
    depth = None
    if hl and "depth" in req.opts:
        try:
            depth = md.levels(m.coin, 5 if req.tf in ("1m", "5m") else 4)
        except MarketError as e:
            notes.append(f"Order book unavailable: {e}")
    # market-structure layers are cross-exchange perpetual data for the asset (structure.py names its venues on each line)
    structure_coin = m.coin if m else _hl_coin(md, req.symbol.base) or req.symbol.base
    layers, basis = {}, []
    if req.opts & set(STRUCTURE_ORDER):
        if listing.venue == "dex":
            notes.append("Market-structure layers come from exchange perpetuals; there are none for a DEX token")
        else:
            layers, basis = _structure(db, structure_coin, req, candles[-show:], start_ms, panels, notes)
    layers["sources"] = [b.split(" ", 1)[1] for b in basis]
    title = f"{listing.tag} · {req.tf} · {listing.label}"
    if m:
        sub = (f"Last {fmt_price(m.mark)} · funding {m.funding * 100:+.4f}%/h · OI {readout.usd_short(m.oi_usd)} · "
               f"24h vol {readout.usd_short(m.day_volume)}")  # the 24h move is the badge after the title
    else:
        sub = f"Last {fmt_price(listing.price)}" + (f" · 24h vol {readout.usd_short(listing.volume_24h)}" if listing.volume_24h else "")
    r = readout.read(listing, candles, req.tf, md, settings, signal=not brief)  # fc never runs the signal rules
    busy = bool(layers.get("zones") or layers.get("walls"))  # structure levels already crowd the price panel
    change = m.change_24h if m else listing.change_24h
    if meta is not None:
        meta["readout"] = r
    terminal = {} if brief else {"terminal": True, "status": r.status}
    png = chart.render_study(candles, title, sub, show=show, interval_ms=INTERVALS[req.tf] * 1000, wide=req.wide,
                             ma="ma" in req.opts, bb="bb" in req.opts, panels=panels, depth=depth, source=listing.label,
                             levels=None if busy else (r.support, r.resistance), plan=None if brief else r.plan, change=change,
                             **terminal, **layers)
    drawn = {k for k, _ in panels} | {k for k in ("zones", "walls", "twap") if layers.get(k)} | ({"heatmap"} if layers.get("heat") else set())
    shown = [o for o in ("rsi", "bb", "macd", "ma", "volume", "funding", "oi", "depth", *STRUCTURE_ORDER) if o in req.opts
             and (o not in ("funding", "oi", *STRUCTURE_ORDER) or o in drawn) and (o != "depth" or depth)]
    extra = ([f"Layers: {' · '.join(shown)}"] if shown else []) + [esc(b) for b in basis] + [f"ℹ️ {esc(n)}" for n in notes]
    if listing.alternatives:
        extra.append(f"Also trades on: {esc(', '.join(listing.alternatives))}")
    if listing.venue == "dex":
        extra.append(f"Pool {esc(listing.pool_name or '')} · token <code>{esc(listing.token_address or '')}</code> · liquidity {readout.usd_short(listing.liquidity)}")
    if not brief:
        return png, _terminal_caption(listing, req.tf, r, notes), _analysis(listing, req.tf, r, extra)
    caption = readout.caption(listing, req.tf, r, brief)
    if not extra:
        return png, caption, None
    together = caption + "\n\n" + "\n".join(extra)
    if len(together) <= CAPTION_LIMIT:
        return png, together, None
    kept, size = [], 0
    for i, line in enumerate(extra):  # whole lines only: a cut inside an HTML tag would make Telegram refuse the message
        if size + len(line) > DETAILS_LIMIT:
            kept.append(f"… and {len(extra) - i} more notes")
            break
        kept.append(line)
        size += len(line) + 1
    return png, caption, f"<b>{esc(listing.tag)}</b> {readout.tf_label(req.tf)} · chart details\n" + "\n".join(kept)


def _warm(md: MarketData, coin: str, tf: str, brief: bool) -> None:
    """Fetch the chart's candles, the order book and BTC's candles (the signal rules' market filter) in parallel. A failure here is
    ignored: the step that needs the data fetches it again and reports its own error."""
    from concurrent.futures import ThreadPoolExecutor

    jobs = [lambda: md.candles(coin, tf, 201), lambda: md.book(coin)]
    if not brief and coin.upper() != "BTC":
        jobs.append(lambda: md.candles("BTC", tf, 121))
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        for f in [pool.submit(j) for j in jobs]:
            try:
                f.result(timeout=20)
            except Exception:  # noqa: BLE001 - warming only
                pass


def _terminal_caption(listing: Any, tf: str, r: Any, notes: list[str]) -> str:
    """The compact caption, then the notes about requested panels that couldn't be drawn, whole lines, while they fit."""
    from app.tradingos.bot import esc

    caption = readout.compact_caption(listing, tf, r)
    for n in notes:
        line = f"\nℹ️ {esc(n)}"
        if len(caption) + len(line) > CAPTION_LIMIT:
            break
        caption += line
    return caption


def _analysis(listing: Any, tf: str, r: Any, extra: list[str]) -> str:
    """Full Analysis: the readout's reasoning, then every layer / basis / note line (whole lines; past DETAILS_LIMIT the rest
    is counted, never cut mid-tag)."""
    head = readout.full_analysis(listing, tf, r)
    if not extra:
        return head
    kept, size = [], len(head) + 2
    for i, line in enumerate(extra):
        if size + len(line) > DETAILS_LIMIT:
            kept.append(f"… and {len(extra) - i} more notes")
            break
        kept.append(line)
        size += len(line) + 1
    return head + "\n\n" + "\n".join(kept)


def build_chart_response(db: Session | None, md: MarketData, req: ChartRequest, vs: Any = None, settings: Any = None) -> tuple[bytes, str, str | None]:
    """"fc btc": the chart only (owner's rule, 2026-11-07). The caption is one title line: no readout, no details, never a
    signal (the signal rules don't run and no plan is drawn). /signal BTC is the trade analysis (bot._send_signal). The bot
    adds the timeframe buttons, the Price Chat bot link and the referral link (bot.fc_footer, bot.fc_buttons)."""
    from app.tradingos.bot import esc

    meta: dict[str, Any] = {}
    png, _caption, _details = build_full(db, md, req, vs, settings, brief=True, meta=meta)
    listing = meta["listing"]
    caption = f"📊 <b>{esc(listing.tag)}</b> | {readout.tf_label(req.tf)} | {esc(listing.label)}"
    move = _expected_move(listing, req.tf, md, vs or venues.client())  # owner 2026-12-22: arch's volatility forecast (expected_move.py)
    return png, caption + (f"\n{esc(move)}" if move else ""), None


def _expected_move(listing: Any, tf: str, md: MarketData, vs: Any) -> str:
    """The expected-move line for an fc chart, or "" (never fails the chart)."""
    from app.tradingos import expected_move

    try:
        closes = [c.c for c in venues.candles(listing, tf, expected_move.CANDLES_WANTED, md, vs)]
        return expected_move.line(expected_move.estimate(closes), readout.tf_label(tf), fmt_price)
    except Exception:  # noqa: BLE001 - a missing line is better than a missing chart
        logger.info("expected move unavailable for %s %s", getattr(listing, "tag", "?"), tf, exc_info=True)
        return ""


def fc_words(args: list[str]) -> list[str]:
    """What redraws an "fc" chart on another timeframe: every word typed except the timeframe."""
    return [a for a in args if not _timeframe(a.lower())]


def _hl_coin(md: MarketData, base: str) -> str | None:
    try:
        hit = venues.hl_listing(md, base)
    except MarketError:
        return None
    return hit.symbol if hit else None


STRUCTURE_ORDER = ("cvd", "aggoi", "liq", "zones", "heatmap", "walls", "twap")


def _structure(db: Session | None, coin: str, req: ChartRequest, vis: list[Any], start_ms: int, panels: list[tuple[str, Any]],
               notes: list[str]) -> tuple[dict[str, Any], list[str]]:
    """The market-structure layers asked for (structure.py), each labelled with what kind of data it is. A layer whose data
    isn't available is left out and the caption says why."""
    from app.tradingos import structure as ms

    layers: dict[str, Any] = {}
    basis: list[str] = []
    tf = req.tf
    n = len(vis)

    def why(name: str, e: Exception) -> None:
        notes.append(f"{name} unavailable: {e}")

    if "cvd" in req.opts:
        try:
            c = ms.cvd(coin, tf, n + 2)
            panels.append(("cvd", c))
            basis.append(f"📊 CVD: {c['basis_label'].lower()}, {' + '.join(c['venues'])} perp taker volume")
            if c["skipped"]:
                notes.append("CVD without " + ", ".join(f"{v} ({w})" for v, w in c["skipped"].items()))
        except ms.StructureError as e:
            why("CVD", e)
    if "aggoi" in req.opts:
        try:
            o = ms.open_interest(coin, tf, n + 2)
            if len(o["history"]) >= 3:
                panels.append(("aggoi", o))
            else:
                notes.append("Aggregated OI history: no venue history for this market (" + ", ".join(f"{v} {w}" for v, w in o["history_skipped"].items()) + ")")
            basis.append(f"📊 OI: aggregated history {' + '.join(o['history_venues']) or '-'} ({o['period']}); now {' + '.join(o['venues'])}")
        except ms.StructureError as e:
            why("Aggregated OI", e)
    if "liq" in req.opts:
        try:
            lq = ms.reported_liquidations(coin, start_ms, db)
            panels.append(("liq", lq))
            basis.append(f"📊 Liquidations: reported by {' + '.join(lq['venues']) or 'no exchange'}"
                         + (f"; missing {', '.join(lq['skipped'])}" if lq["skipped"] else ""))
            if lq["first"] and lq["first"] > start_ms + INTERVALS[tf] * 1000 * 3:
                notes.append(f"Liquidation record starts {_stamp(lq['first'])}")
        except ms.StructureError as e:
            why("Liquidations", e)
    if "zones" in req.opts:
        try:
            z = ms.liquidation_zones(coin, tf)
            layers["zones"] = z["bins"]
            basis.append(f"🧮 Liquidation zones: MODEL ESTIMATE from {z['venues'][0]} OI changes, not confirmed positions (leverage mix "
                         + ", ".join(f"{lev}x" for lev, _ in ms.LEVERAGE_MIX) + " assumed)")
        except (ms.StructureError, KeyError) as e:
            why("Liquidation zones", e)
    if "heatmap" in req.opts:
        hm = ms.heatmap(db, coin, datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)) if db is not None else None
        if hm and len(hm["snapshots"]) >= 3:
            layers["heat"] = hm["snapshots"]
            basis.append(f"📊 Heatmap: resting liquidity recorded every 2 min ({' + '.join(hm['venues'])}); " + "; ".join(hm["notes"][:-1]))
        else:
            notes.append(f"No liquidity heatmap yet: Price Chat records books for {', '.join(ms.HEATMAP_COINS)} every 2 minutes"
                         if coin.upper() in ms.HEATMAP_COINS else f"Liquidity heatmaps are recorded for {', '.join(ms.HEATMAP_COINS)} only")
    if "walls" in req.opts:
        try:
            b = ms.books(coin)
            layers["walls"] = b["walls"][:4]
            imb = next(iter(b["imbalance"].items()), None)
            basis.append("📊 Walls: observed single book levels ≥10x the venue's median level · "
                         + (f"bid/ask imbalance within ±{imb[0]}: {imb[1]['imbalance'] * 100:+.0f}%" if imb else "")
                         + f" ({' + '.join(b['venues'])})")
            if not b["walls"]:
                notes.append("No book level stands out (≥10x the median) right now")
        except ms.StructureError as e:
            why("Order book walls", e)
    if "twap" in req.opts:
        minutes = max(10, min(60, int((vis[-1].t - vis[0].t) / 60_000) + INTERVALS[tf] // 60))
        try:
            tw = ms.twap_patterns(coin, minutes)
            layers["twap"] = tw["patterns"]
            basis.append(f"🔎 TWAP-like: INFERRED from {tw['trades']:,} {' + '.join(tw['venues'])} trades (last {minutes} min); not proof of who traded")
            if not tw["patterns"]:
                notes.append(f"No TWAP-like run (≥{ms.TWAP_MIN_PRINTS} same-size prints at regular intervals) in the last {minutes} min")
        except ms.StructureError as e:
            why("TWAP scan", e)
    return layers, basis
