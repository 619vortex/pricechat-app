"""Independent market data with automatic fallback (owner, 2026-12-19). One Router over several venues, so a venue that is down, blocked or
unresolvable no longer blinds detection, and a move is news only when a second venue shows it too.

    hyperliquid  crypto, stocks, commodities, currencies   the desk's own source, cleared to publish
    gmx          crypto, metals, oil, gas, SPY, QQQ        oracle prices, no volume
    coinbase     crypto spot, and US-listed perpetuals on crypto, single stocks and stock indexes
    bitstamp     EUR/USD and GBP/USD traded on an exchange, and four coins with the longest daily history

Markets keep the engine's own names ("BTC", "xyz:GOLD"), so app.intel.watch's detectors read a Router like the context they always had. Every
row and candle set says which venue it came from, and nothing here calls one venue's price another's.

Licences (terms read 2026-12-19, app/growth/sources.py): only Hyperliquid is cleared. Coinbase's terms allow internal research, forbid showing
its data or anything derived from it outside the organisation, and forbid using it to operate AI systems: NO_AI sources never reach a model
(app.intel.wire refuses). Binance, OKX, Bybit and Kraken are refused even for internal reading (registry.INTERNAL_BLOCKED) and are not here."""

from __future__ import annotations

import logging
import socket
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from app.intel.watch import HL_API

log = logging.getLogger(__name__)
MIN = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}
COOLDOWN = 600.0  # seconds a venue that failed is left alone
NO_AI = frozenset({"coinbase"})
AGREE_PTS, AGREE_SHARE = 0.6, 0.25  # two venues agree on a move within this many points, or this share of it

GMX_API = "https://arbitrum-api.gmxinfra.io/prices"
CB_SPOT = "https://api.exchange.coinbase.com"
CB_PERP = "https://api.coinbase.com/api/v3/brokerage/market/products"
BITSTAMP = "https://www.bitstamp.net/api/v2/ohlc"

GMX = {"xyz:GOLD": "GOLD", "xyz:SILVER": "SILVER", "xyz:COPPER": "COPPER", "xyz:PLATINUM": "PLATINUM", "xyz:PALLADIUM": "PALLADIUM", "xyz:CL": "WTIOIL",
       "xyz:BRENTOIL": "BRENTOIL", "xyz:NATGAS": "NATGAS", "xyz:SP500": "SPY", "xyz:XYZ100": "QQQ"}
GMX_CRYPTO = ("BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "LTC", "LINK", "AVAX", "ADA", "SUI", "NEAR", "UNI", "AAVE", "XLM", "BCH", "DOT", "HBAR", "ZEC", "HYPE", "XMR",
              "TAO", "ICP", "ALGO", "ATOM", "TRX")
BITSTAMP_PAIRS = {"xyz:EUR": "eurusd", "xyz:GBP": "gbpusd", "BTC": "btcusd", "ETH": "ethusd", "XRP": "xrpusd", "LTC": "ltcusd"}
# Coinbase's US perpetuals on indexes and gold, by contract code; single stocks are matched by their own ticker
CB_CODES = {"US5": "xyz:SP500", "TEK": "xyz:XYZ100"}
# dated futures: the most traded contract, good for a day's second opinion, never for a history (each contract is weeks old)
CB_DATED = {"GOL": "xyz:GOLD", "SLR": "xyz:SILVER", "NOL": "xyz:CL", "NGS": "xyz:NATGAS", "CU": "xyz:COPPER", "PT": "xyz:PLATINUM"}
CB_STOCKS = frozenset({"AAPL", "ABBV", "AMAT", "AMD", "AMZN", "AVGO", "BA", "BAC", "BRKB", "COP", "CRM", "CSCO", "CVX", "DIS", "GOOGL", "HD", "IBM", "INTC", "JPM", "KO", "LLY",
                       "MCD", "META", "MRK", "MRVL", "MSFT", "MU", "NFLX", "NVDA", "ORCL", "PANW", "PFE", "PG", "PLTR", "QCOM", "SBUX", "SNDK", "TSLA", "TXN", "UNH", "VZ",
                       "WMT", "XOM"})
# the instrument a venue's price really is, for a caption that has to be exact
TRACKER = {("gmx", "xyz:SP500"): "SPY", ("gmx", "xyz:XYZ100"): "QQQ", ("coinbase", "xyz:SP500"): "US 500 perpetual", ("coinbase", "xyz:XYZ100"): "tech index perpetual"}


class VenueDown(Exception):
    pass


def _row(t: int, step: int, o: Any, h: Any, l: Any, c: Any, v: Any = 0.0) -> dict[str, Any]:  # noqa: E741 - the market's own letter
    return {"t": t * 1000, "T": (t + step) * 1000 - 1, "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float(v or 0), "n": 1}


def _merge(rows: list[dict[str, Any]], minutes: int) -> list[dict[str, Any]]:
    """Whole longer candles from short ones, aligned to UTC."""
    ms, out = minutes * 60_000, {}
    for r in rows:
        k = r["t"] // ms * ms
        b = out.get(k)
        if b is None:
            out[k] = {**r, "t": k, "T": k + ms - 1}
        else:
            b.update(h=max(b["h"], r["h"]), l=min(b["l"], r["l"]), c=r["c"], v=b["v"] + r["v"])
    return [out[k] for k in sorted(out)]


class Router:
    """candles() and snapshot() in the engine's shapes, from the first venue that has the market and answers."""

    ORDER = ("hyperliquid", "gmx", "coinbase", "bitstamp")

    def __init__(self, fetch: Any, *, resolve: Callable[[str], Any] | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.fetch, self.clock = fetch, clock
        self.resolve = resolve or (lambda h: socket.getaddrinfo(h, 443))
        self.down: dict[str, tuple[float, str]] = {}
        self._names: set[str] = set()
        self._perps: dict[str, dict[str, Any]] = {}
        self._memo: dict[Any, tuple[float, Any]] = {}

    # --- health -------------------------------------------------------------------------------------------------------------------

    def _json(self, venue: str, url: str) -> Any:
        host = url.split("/")[2]
        if host not in self._names:
            try:
                self.resolve(host)
            except OSError as e:  # a name that doesn't resolve: no point in the fetcher's 20 seconds of retries
                raise VenueDown(f"{host} does not resolve") from e
            self._names.add(host)
        return self.fetch.json(url)

    def _hl(self, body: dict[str, Any]) -> Any:
        host = HL_API.split("/")[2]
        if host not in self._names:
            try:
                self.resolve(host)
            except OSError as e:
                raise VenueDown(f"{host} does not resolve") from e
            self._names.add(host)
        return self.fetch.post(HL_API, body)

    def up(self, venue: str) -> bool:
        return venue not in self.down or self.clock() - self.down[venue][0] >= COOLDOWN

    def _fail(self, venue: str, e: Exception) -> None:
        self.down[venue] = (self.clock(), f"{type(e).__name__}: {e}"[:160])
        log.warning("markets: %s unavailable: %s", venue, e)

    def status(self) -> dict[str, str]:
        return {v: ("ok" if self.up(v) else self.down[v][1]) for v in self.ORDER}

    # --- candles ------------------------------------------------------------------------------------------------------------------

    def venues_of(self, coin: str) -> list[str]:
        has = {"hyperliquid": True, "gmx": coin in GMX or coin in GMX_CRYPTO, "bitstamp": coin in BITSTAMP_PAIRS,
               "coinbase": not coin.startswith("xyz:") or coin[4:] in CB_STOCKS or coin in CB_CODES.values() or coin in CB_DATED.values()}
        return [v for v in self.ORDER if has[v]]

    def candles_from(self, venue: str, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        rows = getattr(self, f"_{venue}_candles")(coin, interval, start, end)
        a, b = start.timestamp() * 1000 - MIN[interval] * 60_000, end.timestamp() * 1000
        return sorted((r for r in rows if a < r["t"] < b and 0 < r["l"] <= min(r["o"], r["c"]) and max(r["o"], r["c"]) <= r["h"]), key=lambda r: r["t"])

    def candles_with_venue(self, coin: str, interval: str, start: datetime, end: datetime, *, prefer: str = "", skip: tuple[str, ...] = ()) -> tuple[str, list[dict[str, Any]]]:
        order = sorted(self.venues_of(coin), key=lambda v: v != prefer)
        for v in order:
            if v in skip or not self.up(v):
                continue
            key = (v, coin, interval, int(start.timestamp()) // 60, int(end.timestamp()) // 60)
            hit = self._memo.get(key)
            if hit and self.clock() - hit[0] < 50:
                return v, hit[1]
            try:
                rows = self.candles_from(v, coin, interval, start, end)
            except Exception as e:  # noqa: BLE001 - the next venue answers instead
                if not str(e).startswith("HTTP 4") or "429" in str(e):  # a 404 is one market this venue lacks, not a dead venue
                    self._fail(v, e)
                continue
            if rows:
                if len(self._memo) > 600:
                    self._memo.clear()
                self._memo[key] = (self.clock(), rows)
                return v, rows
        return "", []

    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        return self.candles_with_venue(coin, interval, start, end)[1]

    def _hyperliquid_candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        raw = self._hl({"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": int(start.timestamp() * 1000), "endTime": int(end.timestamp() * 1000)}})
        return [_row(int(k["t"]) // 1000, MIN[interval] * 60, k["o"], k["h"], k["l"], k["c"], k.get("v")) for k in raw or [] if int(k.get("n") or 0) > 0]

    def _gmx_candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        step = MIN[interval] * 60
        n = min(1000, int((datetime.now(timezone.utc) - start).total_seconds() // step) + 2)
        raw = self._json("gmx", f"{GMX_API}/candles?tokenSymbol={GMX.get(coin, coin)}&period={interval}&limit={n}")
        return [_row(int(k[0]), step, *k[1:5]) for k in raw["candles"]]

    def _bitstamp_candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        step, a, out = MIN[interval] * 60, int(start.timestamp()), []
        while a < int(end.timestamp()) and len(out) < 8000:
            raw = self._json("bitstamp", f"{BITSTAMP}/{BITSTAMP_PAIRS[coin]}/?step={step}&limit=1000&start={a}&end={int(end.timestamp())}")["data"]["ohlc"]
            out += [_row(int(k["timestamp"]), step, k["open"], k["high"], k["low"], k["close"], k["volume"]) for k in raw if float(k["volume"]) > 0]
            if len(raw) < 1000:
                break
            a = int(raw[-1]["timestamp"]) + step
        return out

    def _coinbase_candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        base = "1h" if interval == "4h" else interval
        step, out, a = MIN[base] * 60, [], int(start.timestamp())
        perp = self.perps().get(coin, {}).get("id") if coin.startswith("xyz:") else None
        if coin.startswith("xyz:") and not perp:
            return []
        last = int(end.timestamp())  # whole seconds: a fraction left over would ask for the same page for ever
        while a < last:
            b = min(last, a + step * 290)
            if perp:
                g = {"5m": "FIVE_MINUTE", "15m": "FIFTEEN_MINUTE", "1h": "ONE_HOUR", "1d": "ONE_DAY"}[base]
                raw = self._json("coinbase", f"{CB_PERP}/{perp}/candles?granularity={g}&start={a}&end={b}")["candles"]
                out += [_row(int(k["start"]), step, k["open"], k["high"], k["low"], k["close"], k["volume"]) for k in raw]
            else:
                raw = self._json("coinbase", f"{CB_SPOT}/products/{coin}-USD/candles?granularity={step}&start={a}&end={b}")
                out += [_row(int(k[0]), step, k[3], k[2], k[1], k[4], k[5]) for k in raw]
            a = b
        out = list({r["t"]: r for r in out}.values())
        return _merge(sorted(out, key=lambda r: r["t"]), 240) if interval == "4h" else out

    # --- the whole board ----------------------------------------------------------------------------------------------------------

    def perps(self) -> dict[str, dict[str, Any]]:
        """Coinbase's US perpetuals on stocks, indexes and gold: {engine coin: {id, price, pct, vol}}."""
        hit = self._memo.get("perps")
        if hit and self.clock() - hit[0] < 50:
            return hit[1]
        out: dict[str, dict[str, Any]] = {}
        for p in self._json("coinbase", f"{CB_PERP}?product_type=FUTURE&limit=500")["products"]:
            d = p.get("future_product_details") or {}
            code = str(d.get("contract_code") or "")
            coin = CB_CODES.get(code) or CB_DATED.get(code) or (f"xyz:{code}" if code in CB_STOCKS else "")
            if not coin or not p.get("price") or (code not in CB_DATED and not str(d.get("contract_expiry") or "").startswith("2089")):
                continue
            if float(p.get("approximate_quote_24h_volume") or 0) < out.get(coin, {}).get("vol", -1.0):
                continue
            out[coin] = {"id": p["product_id"], "price": float(p["price"]), "pct": float(p.get("price_percentage_change_24h") or 0),
                         "vol": float(p.get("approximate_quote_24h_volume") or 0)}
        self._memo["perps"] = (self.clock(), out)
        return out

    def snapshot(self) -> list[dict[str, Any]]:
        """watch.snapshot's rows, each with its `venue`. Hyperliquid's whole universe when it answers; otherwise every other venue's markets,
        one row per market (Coinbase first, whose rows carry real volume)."""
        from app.intel import watch as W

        if self.up("hyperliquid"):
            try:
                self._hl({"type": "perpDexs"})
                rows = W.snapshot(self.fetch)
                if rows:
                    return [{**r, "venue": "hyperliquid"} for r in rows]
            except Exception as e:  # noqa: BLE001
                self._fail("hyperliquid", e)
        out: dict[str, dict[str, Any]] = {}

        def add(coin: str, venue: str, mark: float, prev: float, vol: float) -> None:
            if coin not in out and mark > 0 and prev > 0:
                out[coin] = {"coin": coin, "dex": "xyz" if coin.startswith("xyz:") else "", "mark": mark, "prev": prev, "vol": vol, "oi_usd": 0.0, "funding_apr": 0.0,
                             "venue": venue}

        def coinbase() -> None:
            for pid, s in self._json("coinbase", f"{CB_SPOT}/products/stats").items():
                d = s.get("stats_24hour") or {}
                if pid.endswith("-USD") and pid[:-4] not in STABLE and float(d.get("open") or 0) > 0:
                    add(pid[:-4], "coinbase", float(d["last"]), float(d["open"]), float(d.get("volume") or 0) * float(d["last"]))
            for coin, p in self.perps().items():
                if coin in GMX:  # gold and the indexes: GMX follows the market itself, for longer
                    continue
                add(coin, "coinbase", p["price"], p["price"] / (1 + p["pct"] / 100), p["vol"])

        def gmx() -> None:
            rows = {r["tokenSymbol"]: r for r in self._json("gmx", f"{GMX_API}/24h")}
            for coin, sym in {**{c: c for c in GMX_CRYPTO}, **GMX}.items():
                if sym in rows:
                    add(coin, "gmx", float(rows[sym]["close"]), float(rows[sym]["open"]), W.SWEEP_MIN_VOLUME["xyz"] if coin in GMX else 0.0)

        for venue, read in (("coinbase", coinbase), ("gmx", gmx)):
            if self.up(venue):
                try:
                    read()
                except Exception as e:  # noqa: BLE001
                    self._fail(venue, e)
        return list(out.values())

    # --- a second opinion ---------------------------------------------------------------------------------------------------------

    def moves(self, coin: str, hours: tuple[int, ...], now: datetime, *, skip: tuple[str, ...] = ()) -> tuple[str, list[dict[str, Any]], dict[int, dict[str, float]]]:
        """(venue, the 5-minute candles, {hours: {pct, price, ref, before}}) from ONE read. `before` is the same window's move half an hour
        ago: a move already past its line then is not news that just came in."""
        v, rows = self.candles_with_venue(coin, "5m", now - timedelta(hours=max(hours), minutes=75), now, skip=skip)
        if not rows or now.timestamp() * 1000 - rows[-1]["t"] > 20 * 60_000:
            return v, [], {}

        def at(ms: float) -> float | None:
            past = [r for r in rows if r["T"] <= ms]
            return past[-1]["c"] if past and ms - past[-1]["T"] <= 35 * 60_000 else None

        out, ms, half = {}, now.timestamp() * 1000, 30 * 60_000
        for h in hours:
            ref, then, was = at(ms - h * 3_600_000), at(ms - h * 3_600_000 - half), at(ms - half)
            if ref and then and was:
                out[h] = {"pct": (rows[-1]["c"] / ref - 1) * 100, "price": rows[-1]["c"], "ref": ref, "before": (was / then - 1) * 100}
        return v, rows, out

    def change(self, coin: str, start: datetime, end: datetime, *, venue: str = "", skip: tuple[str, ...] = ()) -> dict[str, Any] | None:
        """The move over this window from one venue's 5-minute closes: {venue, pct, price, ref}. None when no venue has both ends."""
        v, rows = self.candles_with_venue(coin, "5m", start - timedelta(minutes=40), end, prefer=venue, skip=skip)
        if not rows:
            return None
        a = [r for r in rows if r["T"] <= start.timestamp() * 1000]
        if not a or start.timestamp() * 1000 - a[-1]["T"] > 35 * 60_000 or end.timestamp() * 1000 - rows[-1]["t"] > 20 * 60_000:
            return None
        ref, px = a[-1]["c"], rows[-1]["c"]
        return {"venue": v, "pct": (px / ref - 1) * 100, "price": px, "ref": ref, "high": max(r["h"] for r in rows if r["T"] > start.timestamp() * 1000),
                "low": min(r["l"] for r in rows if r["T"] > start.timestamp() * 1000)}

    def confirm(self, coin: str, first: dict[str, Any], start: datetime, end: datetime) -> dict[str, Any] | None:
        """The same move on a venue other than `first`'s, or None: nobody else shows it, or they disagree."""
        other = self.change(coin, start, end, skip=(first["venue"],))
        if other is None or (other["pct"] > 0) != (first["pct"] > 0):
            return None
        return other if abs(other["pct"] - first["pct"]) <= max(AGREE_PTS, AGREE_SHARE * abs(first["pct"])) else None


STABLE = frozenset({"USDT", "USDC", "DAI", "PYUSD", "USDS", "EURC", "USD1", "GUSD", "PAX", "PAXG", "CBETH", "WBTC", "CBBTC", "MSOL", "LSETH", "JITOSOL", "RLUSD", "USDG", "FDUSD",
                    "TUSD", "EURCV", "AUDD", "XAUT"})

__all__ = ["NO_AI", "Router", "TRACKER", "VenueDown"]
