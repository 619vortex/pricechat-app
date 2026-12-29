"""Real-time liquidation detection from the venues that mark a forced trade as one in their public data (2026-12-19).

    deribit   every public trade; `liquidation` says whose order was forced: T the taker's, M the maker's, MT both
    dydx      every trade; type LIQUIDATED is the liquidation order itself, so its side is the side that was closed
    bitfinex  its liquidation history; rows with IS_MATCH = 1 are the executions

Each poll reads only what is new (a cursor per venue and market) and keeps one hour-and-a-half of events, so the hour's total is always from
recorded trades, never an estimate. It is the total on THESE venues, and the caption says so: no public feed covers the whole market.
OKX, Bybit and Binance publish liquidations too, but their terms bar this desk from reading them (registry.INTERNAL_BLOCKED)."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

log = logging.getLogger(__name__)
COINS = ("BTC", "ETH", "SOL")
KEEP = timedelta(minutes=90)
LINE = {"BTC": 10e6, "ETH": 8e6, "SOL": 4e6}  # USD closed by force in an hour, on these venues together
MAJOR = 100e6
NAMES = {"deribit": "Deribit", "dydx": "dYdX", "bitfinex": "Bitfinex"}
DERIBIT = "https://{host}.deribit.com/api/v2/public/get_last_trades_by_currency_and_time"
RECENT = 10 * 60_000  # ms: the live host answers "no trades" for anything old, so older reads go to the history host
DYDX = "https://indexer.dydx.trade/v4/trades/perpetualMarket"
BITFINEX = "https://api-pub.bitfinex.com/v2/liquidations/hist"
PAGES = 60  # Deribit pages of 1,000 trades a poll may read: enough for minutes of a crash; a longer gap is reported, never papered over


def parse_deribit(trades: list[dict[str, Any]], coin: str) -> list[dict[str, Any]]:
    out = []
    for t in trades:
        mark = str(t.get("liquidation") or "")
        if not mark or not str(t.get("instrument_name") or "").startswith(f"{coin}-"):
            continue
        taker_sold = t["direction"] == "sell"
        sides = ([("long" if taker_sold else "short")] if "T" in mark else []) + ([("short" if taker_sold else "long")] if "M" in mark else [])
        for s in sides:  # inverse contracts: the amount is already US dollars
            out.append({"id": f"deribit:{coin}:{t['trade_id']}:{s}", "venue": "deribit", "coin": coin, "t": int(t["timestamp"]), "side": s, "usd": float(t["amount"])})
    return out


def parse_dydx(trades: list[dict[str, Any]], coin: str) -> list[dict[str, Any]]:
    return [{"id": f"dydx:{coin}:{t['id']}", "venue": "dydx", "coin": coin, "t": int(datetime.fromisoformat(t["createdAt"].replace("Z", "+00:00")).timestamp() * 1000),
             "side": "long" if t["side"] == "SELL" else "short", "usd": float(t["size"]) * float(t["price"])} for t in trades if t.get("type") == "LIQUIDATED"]


def parse_bitfinex(rows: list[Any]) -> list[dict[str, Any]]:
    out = []
    for i, r in enumerate(x[0] if x and isinstance(x[0], list) else x for x in rows):
        sym, amount, matched, price = str(r[4]), float(r[5] or 0), r[8] == 1, r[11]
        coin = next((c for c in COINS if sym in (f"t{c}USD", f"t{c}F0:USTF0", f"t{c}UST")), "")
        if coin and matched and price and amount:
            out.append({"id": f"bitfinex:{r[1]}:{r[2]}:{amount}", "venue": "bitfinex", "coin": coin, "t": int(r[2]), "side": "long" if amount > 0 else "short",
                        "usd": abs(amount) * float(price)})
    return out


class Tape:
    """The last KEEP of forced trades, filled by poll()."""

    def __init__(self, fetch: Any, *, now: datetime | None = None, back: timedelta = timedelta(minutes=5)) -> None:
        self.fetch = fetch
        self.events: dict[str, dict[str, Any]] = {}
        self.start = int(((now or datetime.now(timezone.utc)) - back).timestamp() * 1000)
        self.cursor: dict[str, int] = {}
        self.since: dict[str, int] = {}  # how far back each venue has been read without a gap
        self.errors: dict[str, str] = {}

    def poll(self, now: datetime) -> int:
        end, before = int(now.timestamp() * 1000), len(self.events)
        for venue in NAMES:
            for coin in (COINS if venue != "bitfinex" else ("*",)):
                if venue == "deribit" and coin == "SOL":  # its Solana contracts are in another currency bucket and thin
                    continue
                k = f"{venue}:{coin}"
                if venue == "bitfinex" and k in self.cursor and end - self.cursor[k] < 60_000:  # it allows few requests a minute
                    continue
                try:
                    got = getattr(self, f"_{venue}")(coin, self.cursor.get(k, self.start), end)
                    self.since.setdefault(k, self.start)
                    self.errors.pop(k, None)
                    self.cursor[k] = end
                    self.events.update({e["id"]: e for e in got})
                except Exception as e:  # noqa: BLE001 - this venue is missing from the total until it is read again from the same cursor
                    self.errors[k] = f"{type(e).__name__}: {e}"[:160]
        floor = end - int(KEEP.total_seconds() * 1000)
        self.events = {i: e for i, e in self.events.items() if e["t"] >= floor}
        return len(self.events) - before

    def _deribit(self, coin: str, start: int, end: int) -> list[dict[str, Any]]:
        out, a, seen = [], start, 0
        for _ in range(PAGES):
            old = datetime.now(timezone.utc).timestamp() * 1000 - a > RECENT
            url = DERIBIT.format(host="history" if old else "www")
            r = self.fetch.json(f"{url}?currency={coin}&kind=future&start_timestamp={a}&end_timestamp={end}&count={10000 if old else 1000}&sorting=asc")["result"]
            out += parse_deribit(r["trades"], coin)
            seen += len(r["trades"])
            if not seen and end - start > 5 * 60_000:  # these contracts always trade: silence is a failed read, never "no liquidations"
                raise ValueError("no trades at all")
            if not r.get("has_more") or not r["trades"]:
                return out
            last = int(r["trades"][-1]["timestamp"])
            a = last if last > a else last + 1
        self.since[f"deribit:{coin}"] = end  # fell behind: the hour is not whole, so hour() leaves this venue out
        return out

    def _dydx(self, coin: str, start: int, end: int) -> list[dict[str, Any]]:
        t = self.fetch.json(f"{DYDX}/{coin}-USD?limit=1000")["trades"]
        return [e for e in parse_dydx(t, coin) if e["t"] >= start]

    def _bitfinex(self, coin: str, start: int, end: int) -> list[dict[str, Any]]:
        return parse_bitfinex(self.fetch.json(f"{BITFINEX}?start={start}&end={end}&limit=500&sort=1"))

    def hour(self, coin: str, now: datetime) -> dict[str, Any]:
        """The last 60 minutes on the venues read for all of it: totals per side, per venue and per minute."""
        end = int(now.timestamp() * 1000)
        a = end - 3_600_000
        whole = [v for v in NAMES if self.since.get(f"{v}:{'*' if v == 'bitfinex' else coin}", end) <= a + 60_000 and f"{v}:{'*' if v == 'bitfinex' else coin}" not in self.errors]
        ev = [e for e in self.events.values() if e["coin"] == coin and a <= e["t"] <= end and e["venue"] in whole]
        mins: dict[int, dict[str, float]] = defaultdict(lambda: {"long": 0.0, "short": 0.0})
        per: dict[str, float] = defaultdict(float)
        for e in ev:
            mins[(e["t"] - a) // 60_000][e["side"]] += e["usd"]
            per[e["venue"]] += e["usd"]
        t0 = datetime.fromtimestamp(a / 1000, tz=timezone.utc)
        bars = [(t0 + timedelta(minutes=i), mins[i]["long"], mins[i]["short"]) for i in range(60)] if ev else []
        return {"coin": coin, "long": sum(b[1] for b in bars), "short": sum(b[2] for b in bars), "venues": whole, "per": dict(per), "bars": bars, "trades": len(ev)}


__all__ = ["COINS", "LINE", "MAJOR", "NAMES", "Tape", "parse_bitfinex", "parse_deribit", "parse_dydx"]
