"""The originals fact gate's recompute step (owner, 2026-12-17: every number in a post is recomputed from the source before it may queue).

Three checks, all on a FRESH read of the official source (a Fetch without the research cache):

1. recompute: a number may carry a recipe ("check"): how to rebuild it from raw observations, e.g.
       {"op": "div", "a": {"src": "fred", "id": "APU0000708111", "date": "2026-11-01"}, "b": {...}, "k": 60}
   The recipe is evaluated against the re-fetched source by a separate, deliberately simple code path (exact period lookups, no ranking,
   no detector logic) and must equal the number the post shows within 0.1%. A number that appears in the post text without a recipe
   can still be checked by re-running its detector on the fresh read (mode "rerun", research runs); otherwise it is "unverified" and
   the candidate fails.
2. text: the figure as written ("$90.71B", "+58.0%", "10.6 minutes") must mean the value it stands for, to its displayed precision.
3. plausibility (SEC XBRL): a reported value is refused when it is more than 10x the filer's total assets (the Tigo Energy $103.5B
   "revenue"), or more than 5x / less than a fifth of the same concept a year earlier (a thousands-vs-units tagging slip), or when a
   single quarter is bigger than the whole fiscal year that contains it.

Pure apart from the Fetch it is given. Sources: FRED (public-domain series only), U.S. Treasury Fiscal Data, SEC EDGAR companyfacts and
frames. Nothing here publishes.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.growth.findings import Finding

TOL = 0.001  # recomputed vs shown value
DATE_LIKE = re.compile(r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2},\s+)?)?(?:19|20)\d\d$|^Q[1-4] (?:19|20)\d\d$|"
                       r"^(?:13F|Form 4)$|^(?:19|20)\d\d$", re.I)


# --- recipes (what the detectors attach to a number) ----------------------------------------------------------------------------


def fred(sid: str, d: date | str) -> dict[str, Any]:
    return {"src": "fred", "id": sid, "date": str(d)[:10]}


def xbrl(cik: int, concept: str, start: date | str | None, end: date | str, unit: str = "USD") -> dict[str, Any]:
    return {"src": "xbrl", "cik": int(cik), "concept": concept, "start": str(start)[:10] if start else None, "end": str(end)[:10], "unit": unit}


def mts(fy: int, line: str) -> dict[str, Any]:
    return {"src": "mts", "fy": int(fy), "line": line}


def tsy_debt(d: date | str) -> dict[str, Any]:
    return {"src": "tsy_debt", "date": str(d)[:10]}


def tsy_rate(d: date | str) -> dict[str, Any]:
    return {"src": "tsy_rate", "date": str(d)[:10]}


def obs(key: str, d: date | str) -> dict[str, Any]:
    """One observation of a registered official collector's series ("ecb:EXR.D.USD.EUR.SP00.A", "eia:PET.RWTC.D", "cot:088691:net"...)."""
    return {"src": "obs", "key": key, "date": str(d)[:10]}


def hl(coin: str, d: date | str) -> dict[str, Any]:
    """A Hyperliquid daily close (the UTC day's candle). Recomputable, still blocked for publication until the owner confirms Hyperliquid."""
    return {"src": "hl", "coin": coin, "date": str(d)[:10]}


def move_z(key: str, d: date | str, n: int = 90) -> dict[str, Any]:
    """A day's % change divided by the standard deviation of the n daily % changes before it (newsdesk.urgency's z, from a fresh read)."""
    return {"src": "move_z", "key": key, "date": str(d)[:10], "n": int(n)}


def move_share(key: str, d: date | str, years: int = 10) -> dict[str, Any]:
    """The share (%) of daily moves in the `years` before day d (d excluded) at least as big, either way, as the move on d (fresh read)."""
    return {"src": "move_share", "key": key, "date": str(d)[:10], "years": int(years)}


def move_same(key: str, other: str, d0: date | str, n: int = 250) -> dict[str, Any]:
    """Of the last n daily moves of `key` ending on or before d0 (so the move being explained is never in its own baseline), the share (%)
    in which `other` moved the same way between the same two days. Days on which either did not change are left out."""
    return {"src": "move_same", "key": key, "other": other, "date": str(d0)[:10], "n": int(n)}


def win_same(coin: str, other: str, t0_ms: int, hours: int, n: int) -> dict[str, Any]:
    """The same for two Hyperliquid markets over the n back-to-back windows of `hours` ending at t0_ms (hourly closes)."""
    return {"src": "win_same", "coin": coin, "other": other, "t": int(t0_ms), "hours": int(hours), "n": int(n)}


def hl_px(coin: str, interval: str, t_ms: int) -> dict[str, Any]:
    """The close of one Hyperliquid candle (interval 1h / 15m / 4h), identified by its open time in ms (intraday moves, the investigator)."""
    return {"src": "hl_px", "coin": coin, "interval": interval, "t": int(t_ms)}


def hl_window(coin: str, t_end_ms: int, hours: int) -> dict[str, Any]:
    """% change between the hourly close of the candle opened at t_end_ms and the close `hours` candles earlier."""
    t0 = int(t_end_ms) - int(hours) * 3_600_000
    return op("pct", hl_px(coin, "1h", t_end_ms), hl_px(coin, "1h", t0))


def recipe_for(key: str, d: date | str) -> dict[str, Any]:
    """The recipe that re-reads one stored Market Memory point from its source, whatever the series' prefix."""
    if key.startswith("fred:"):
        return fred(key.split(":", 1)[1], d)
    if key == "tsy:debt":
        return tsy_debt(d)
    if key == "tsy:rate_mkt":
        return tsy_rate(d)
    if key.startswith("px:") and key.endswith(":close"):
        from app.growth.collectors import XYZ_COIN

        coin = key[3:-6]
        return hl(XYZ_COIN.get(coin, coin), d)
    return obs(key, d)


def const(v: float) -> dict[str, Any]:
    return {"op": "const", "v": float(v)}


def op(name: str, *args: dict[str, Any], k: float = 1.0) -> dict[str, Any]:
    """add (any number of args), sub a-b, div a/b, mul a*b, pct (a/b-1)*100, then x k."""
    return {"op": name, "args": list(args), "k": k}


def checked(num: dict[str, Any], recipe: dict[str, Any]) -> dict[str, Any]:
    """A Finding number (findings.n) with its recipe attached."""
    return {**num, "check": recipe}


class Memo:
    """A Fetch wrapper that reads each URL once per run (the fact gate's fresh read is shared by every candidate)."""

    def __init__(self, fetch: Any) -> None:
        self.inner = fetch.inner if isinstance(fetch, Memo) else fetch
        self.seen: dict[tuple[str, str], Any] = {}

    def _m(self, kind: str, url: str) -> Any:
        k = (kind, url)
        if k not in self.seen:
            self.seen[k] = getattr(self.inner, kind)(url)
        return self.seen[k]

    def json(self, url: str) -> Any:
        return self._m("json", url)

    def text(self, url: str) -> str:
        return self._m("text", url)

    def bytes(self, url: str) -> bytes:
        return self._m("bytes", url)

    def post(self, url: str, body: dict[str, Any]) -> Any:
        import json as _json

        k = ("post", url + "\n" + _json.dumps(body, sort_keys=True))
        if k not in self.seen:
            self.seen[k] = self.inner.post(url, body)
        return self.seen[k]


class _Recorder:
    """The Fetch a collector reads through during a fact-check: every URL it asks for is noted (keys redacted) in the record."""

    def __init__(self, fetch: Any, urls: list[str]) -> None:
        self.fetch, self.urls = fetch, urls

    def _note(self, url: str) -> None:
        from app.growth.primary import redact

        u = redact(url)
        if u not in self.urls:
            self.urls.append(u)

    def json(self, url: str) -> Any:
        self._note(url)
        return self.fetch.json(url)

    def text(self, url: str) -> str:
        self._note(url)
        return self.fetch.text(url)

    def bytes(self, url: str, headers: dict[str, str] | None = None) -> bytes:
        self._note(url)
        return self.fetch.bytes(url, headers) if headers else self.fetch.bytes(url)

    def post(self, url: str, body: dict[str, Any]) -> Any:
        self._note(url)
        return self.fetch.post(url, body)


# --- the fresh source reader --------------------------------------------------------------------------------------------------


class Source:
    """Reads the raw observations a recipe names, once per URL, through the Fetch it is given (no research cache: a fresh read)."""

    def __init__(self, fetch: Any) -> None:
        self.fetch = fetch
        self._fred: dict[str, dict[str, float]] = {}
        self._facts: dict[int, dict[str, Any]] = {}
        self._mts: dict[int, dict[str, float]] = {}
        self._obs: dict[str, dict[str, float]] = {}
        self.urls: list[str] = []

    def _get(self, url: str, kind: str = "json") -> Any:
        if url not in self.urls:
            self.urls.append(url)
        return self.fetch.json(url) if kind == "json" else self.fetch.text(url)

    def fred(self, sid: str, d: str) -> float:
        from app.growth import primary, sources

        if not sources.fred_public_domain(sid):
            raise ValueError(f"FRED {sid} is not a public-domain series")
        if sid not in self._fred:
            rows = {}
            for row in csv.reader(io.StringIO(self._get(primary.FRED_CSV.format(sid=sid), "text"))):
                if len(row) >= 2 and row[0][:2] in ("19", "20"):
                    try:
                        rows[row[0][:10]] = float(row[1])
                    except ValueError:
                        pass
            self._fred[sid] = rows
        if d not in self._fred[sid]:
            raise KeyError(f"FRED {sid} has no observation on {d}")
        return self._fred[sid][d]

    def facts(self, cik: int) -> dict[str, Any]:
        from app.growth import primary

        if cik not in self._facts:
            self._facts[cik] = self._get(primary.SEC_FACTS.format(cik=cik))
        return self._facts[cik]

    def xbrl(self, cik: int, concept: str, start: str | None, end: str, unit: str = "USD") -> float:
        rows = [f for f in (((self.facts(cik).get("facts") or {}).get("us-gaap") or {}).get(concept) or {}).get("units", {}).get(unit) or []
                if str(f.get("end", ""))[:10] == end and (start is None or str(f.get("start", ""))[:10] == start)
                and str(f.get("form", "")).startswith(("10-K", "10-Q", "20-F", "40-F"))]
        if not rows:
            raise KeyError(f"CIK {cik} {concept} {start}..{end}: not in the company's filings")
        return float(max(rows, key=lambda f: str(f.get("filed", "")))["val"])

    def mts(self, fy: int, line: str) -> float:
        from app.growth import primary

        if fy not in self._mts:
            d = self._get(f"{primary.TSY}{primary.MTS5}?filter=record_date:eq:{fy}-09-30&page[size]=1000")
            self._mts[fy] = {str(r["classification_desc"]).strip(): float(r["current_fytd_net_outly_amt"]) for r in d.get("data") or []
                             if r.get("current_fytd_net_outly_amt") not in (None, "null", "")}
        if line not in self._mts[fy]:
            raise KeyError(f"MTS FY{fy}: no line {line!r}")
        return self._mts[fy][line]

    def tsy_debt(self, d: str) -> float:
        from app.growth import primary

        r = self._get(f"{primary.TSY}/v2/accounting/od/debt_to_penny?fields=record_date,tot_pub_debt_out_amt&filter=record_date:eq:{d}")
        rows = r.get("data") or []
        if not rows:
            raise KeyError(f"Debt to the Penny: no record on {d}")
        return float(rows[0]["tot_pub_debt_out_amt"])

    def tsy_rate(self, d: str) -> float:
        from app.growth import primary

        r = self._get(f"{primary.TSY}/v2/accounting/od/avg_interest_rates?fields=record_date,security_desc,avg_interest_rate_amt"
                      f"&filter=record_date:eq:{d},security_desc:eq:Total Marketable")
        rows = r.get("data") or []
        if not rows:
            raise KeyError(f"Average interest rates: no Total Marketable record on {d}")
        return float(rows[0]["avg_interest_rate_amt"])

    def series(self, key: str) -> dict[str, float]:
        """A whole stored series re-read from its source: {date: value} (FRED, a registered official collector or Hyperliquid)."""
        if key not in self._obs:
            if key.startswith("fred:"):
                sid = key.split(":", 1)[1]
                try:
                    self.fred(sid, "1900-01-01")  # loads the whole CSV once (no such day: KeyError)
                except KeyError:
                    pass
                self._obs[key] = dict(self._fred[sid])
            elif key.startswith("px:"):
                raise ValueError("a whole Hyperliquid series is not re-read; use an hl recipe per day")
            else:
                from app.growth import primary

                prefix, sid = key.split(":", 1)
                c = primary.COLLECTORS.get(prefix)
                if c is None or not hasattr(c, "series"):
                    from app.datasources import spec  # a source added in Admin › Data Sources: its declarative endpoint, re-read fresh

                    got = spec.reread(_Recorder(self.fetch, self.urls), key)
                    if got is None:
                        raise ValueError(f"no collector for {key}")
                    self._obs[key] = {d.isoformat(): float(v) for d, v in got}
                    return self._obs[key]
                self._obs[key] = {d.isoformat(): float(v) for d, v in c.series(_Recorder(self.fetch, self.urls), sid)}
        return self._obs[key]

    def obs(self, key: str, d: str) -> float:
        s = self.series(key)
        if d not in s:
            raise KeyError(f"{key} has no observation on {d}")
        return s[d]

    def hl_closes(self, coin: str, d: str, days: int = 1) -> dict[str, float]:
        """Hyperliquid's daily closes for the `days` UTC days ending on d (complete candles that traded, as the collector stores them)."""
        from app.growth.collectors import HL_API

        t1 = int(datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp() * 1000) + 86_400_000
        rows = self.fetch.post(HL_API, {"type": "candleSnapshot", "req": {"coin": coin, "interval": "1d", "startTime": t1 - days * 86_400_000,
                                                                          "endTime": t1 - 1}})
        if HL_API not in self.urls:
            self.urls.append(HL_API)
        out = {}
        for k in rows or []:
            if int(k.get("n") or 0) > 0 and float(k.get("c") or 0) > 0:
                out[datetime.fromtimestamp(int(k["t"]) / 1000, tz=timezone.utc).date().isoformat()] = float(k["c"])
        return out

    def hl_candle(self, coin: str, interval: str, t: int) -> float:
        """The close of one Hyperliquid candle (intraday recipes from the investigator's market_memory.candles tool)."""
        from app.growth.collectors import HL_API

        step = {"5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}[interval]
        rows = self.fetch.post(HL_API, {"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": t, "endTime": t + step - 1}})
        if HL_API not in self.urls:
            self.urls.append(HL_API)
        for k in rows or []:
            if int(k.get("t") or 0) == t and float(k.get("c") or 0) > 0:
                return float(k["c"])
        raise KeyError(f"Hyperliquid {coin}: no {interval} candle at {t}")

    def hl(self, coin: str, d: str) -> float:
        got = self.hl_closes(coin, d)
        if d not in got:
            raise KeyError(f"Hyperliquid {coin}: no daily candle on {d}")
        return got[d]

    def move_z(self, key: str, d: str, n: int = 90) -> float:
        import statistics

        if key.startswith("px:"):
            from app.growth.collectors import XYZ_COIN

            coin = key[3:-6]
            s = self.hl_closes(XYZ_COIN.get(coin, coin), d, days=n * 2 + 30)
        else:
            s = self.series(key)
        days = sorted(x for x in s if x <= d)
        if not days or days[-1] != d or len(days) < n + 2:
            raise KeyError(f"{key}: not enough history to {d}")
        v = [s[x] for x in days]
        rets = [(v[i] / v[i - 1] - 1) * 100 for i in range(1, len(v) - 1) if v[i - 1] > 0]  # every daily change BEFORE the day
        sd = statistics.pstdev(rets[-n:])
        if sd <= 0:
            raise ValueError(f"{key}: flat history")
        return abs((v[-1] / v[-2] - 1) * 100) / sd

    def _daily(self, key: str, d: str, days: int) -> dict[str, float]:
        if key.startswith("px:"):
            from app.growth.collectors import XYZ_COIN

            coin = key[3:-6]
            return self.hl_closes(XYZ_COIN.get(coin, coin), d, days=days)
        return self.series(key)

    def move_share(self, key: str, d: str, years: int = 10) -> float:
        s = self._daily(key, d, int(365.25 * years) + 40)
        days = sorted(x for x in s if x <= d)
        if not days or days[-1] != d or len(days) < 3:
            raise KeyError(f"{key}: no observation on {d}")
        v = [s[x] for x in days]
        ch = abs(v[-1] / v[-2] - 1) * 100
        lo = (date.fromisoformat(d) - timedelta(days=int(365.25 * years))).isoformat()
        prev = [abs(v[i] / v[i - 1] - 1) * 100 for i in range(1, len(v) - 1) if v[i - 1] > 0 and days[i] >= lo]
        if not prev:
            raise KeyError(f"{key}: no history before {d}")
        return 100.0 * sum(1 for r in prev if r >= ch) / len(prev)

    @staticmethod
    def _same_share(pairs: list[tuple[float, float]]) -> float:
        used = [(a, b) for a, b in pairs if a != 0 and b != 0]
        if not used:
            raise KeyError("no shared moves")
        return 100.0 * sum(1 for a, b in used if (a > 0) == (b > 0)) / len(used)

    def move_same(self, key: str, other: str, d: str, n: int = 250) -> float:
        a, b = self._daily(key, d, n * 2 + 60), self._daily(other, d, n * 2 + 60)
        days = sorted(x for x in a if x <= d)
        moves = [(a[y] - a[x], b[y] - b[x]) for x, y in zip(days, days[1:]) if x in b and y in b]
        return self._same_share(moves[-n:])

    def win_same(self, coin: str, other: str, t: int, hours: int, n: int) -> float:
        from app.growth.collectors import HL_API

        step, got = hours * 3_600_000, []
        for c in (coin, other):
            rows = self.fetch.post(HL_API, {"type": "candleSnapshot", "req": {"coin": c, "interval": "1h", "startTime": t - n * step, "endTime": t + 3_599_999}})
            got.append({int(k["t"]): float(k["c"]) for k in rows or [] if int(k.get("n") or 0) > 0})
        if HL_API not in self.urls:
            self.urls.append(HL_API)
        a, b = got
        ends = [t - i * step for i in range(n)]
        return self._same_share([(a[e] - a[e - step], b[e] - b[e - step]) for e in ends if all(x in s for s in (a, b) for x in (e, e - step))])

    def hl_px(self, coin: str, interval: str, t: int) -> float:
        from app.growth.collectors import HL_API

        span = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}[interval]
        rows = self.fetch.post(HL_API, {"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": int(t), "endTime": int(t) + span - 1}})
        if HL_API not in self.urls:
            self.urls.append(HL_API)
        for k in rows or []:
            if int(k.get("t") or 0) == int(t) and int(k.get("n") or 0) > 0:
                return float(k["c"])
        raise KeyError(f"Hyperliquid {coin}: no {interval} candle at {t}")

    def fred_run(self, a: str, b_yoy: str, end: str) -> int:
        """Months in a row, ending at `end`, on which series a was on the same side of b's 12-month % change as it is at `end`."""
        self.fred(a, end)
        self.fred(b_yoy, end)
        av, bv = self._fred[a], self._fred[b_yoy]
        months = sorted(d for d in av if d <= end and d in bv and f"{int(d[:4]) - 1}{d[4:]}" in bv)
        side = [av[d] > (bv[d] / bv[f"{int(d[:4]) - 1}{d[4:]}"] - 1) * 100 for d in months]
        k = len(side) - 1
        while k > 0 and side[k - 1] == side[-1]:
            k -= 1
        return len(side) - k

    def eval(self, r: dict[str, Any]) -> float:
        if "src" in r:
            s = r["src"]
            if s == "fred":
                return self.fred(r["id"], r["date"])
            if s == "xbrl":
                return self.xbrl(int(r["cik"]), r["concept"], r.get("start"), r["end"], r.get("unit", "USD"))
            if s == "mts":
                return self.mts(int(r["fy"]), r["line"])
            if s == "tsy_debt":
                return self.tsy_debt(r["date"])
            if s == "tsy_rate":
                return self.tsy_rate(r["date"])
            if s == "fred_run":
                return float(self.fred_run(r["a"], r["b_yoy"], r["end"]))
            if s == "obs":
                return self.obs(r["key"], r["date"])
            if s == "hl":
                return self.hl(r["coin"], r["date"])
            if s == "hl_candle":
                return self.hl_candle(r["coin"], r["interval"], int(r["t"]))
            if s == "move_z":
                return self.move_z(r["key"], r["date"], int(r.get("n", 90)))
            if s == "move_share":
                return self.move_share(r["key"], r["date"], int(r.get("years", 10)))
            if s == "move_same":
                return self.move_same(r["key"], r["other"], r["date"], int(r.get("n", 250)))
            if s == "win_same":
                return self.win_same(r["coin"], r["other"], int(r["t"]), int(r["hours"]), int(r["n"]))
            if s == "hl_px":
                return self.hl_px(r["coin"], r["interval"], int(r["t"]))
            raise ValueError(f"unknown source {s}")
        o = r.get("op")
        if o == "const":
            return float(r["v"])
        a = [self.eval(x) for x in r.get("args") or []]
        k = float(r.get("k", 1.0))
        if o == "add":
            v = sum(a)
        elif o == "sub":
            v = a[0] - a[1]
        elif o == "div":
            v = a[0] / a[1]
        elif o == "mul":
            v = a[0] * a[1]
        elif o == "pct":
            v = (a[0] / a[1] - 1) * 100
        else:
            raise ValueError(f"unknown op {o}")
        return v * k

    def leaves(self, r: dict[str, Any]) -> list[dict[str, Any]]:
        if "src" in r:
            return [r]
        return [x for a in r.get("args") or [] for x in self.leaves(a)]


# --- the figure as written ----------------------------------------------------------------------------------------------------


_TXT = re.compile(r"^([+\-−]?)(\$?)([\d,]*\.?\d+)\s*(trillion|billion|million|T|B|M|%|x| minutes| days| a barrel)?$", re.I)
SCALE = {"trillion": 1e12, "t": 1e12, "billion": 1e9, "b": 1e9, "million": 1e6, "m": 1e6}


def text_value(text: str) -> tuple[float, float] | None:
    """('$90.71B') -> (90.71e9, half a unit of the last digit shown): what a reader takes the figure to mean, or None when it isn't one figure."""
    m = _TXT.match(text.strip())
    if not m:
        return None
    sign, _, digits, unit = m.groups()
    raw = digits.replace(",", "")
    dp = len(raw.split(".")[1]) if "." in raw else 0
    k = SCALE.get((unit or "").strip().lower(), 1.0)
    v = float(raw) * k * (-1 if sign in ("-", "−") else 1)
    return v, 0.5 * 10 ** (-dp) * k


def text_matches(text: str, value: float) -> bool | None:
    tv = text_value(text)
    if tv is None:
        return None
    v, half = tv
    if text.strip().startswith(("+", "-", "−")) or v < 0:
        return abs(v - value) <= half * 1.0001 + 1e-9
    return abs(v - abs(value)) <= half * 1.0001 + 1e-9  # an unsigned figure ("fell 12%") shows the size


def used_numbers(f: Finding, text: str) -> list[str]:
    """The number keys whose formatted text appears in the post (what must be recomputed)."""
    out = []
    for k, v in f.numbers.items():
        t = str(v.get("text") or "")
        if t and re.search(r"(?<![\w.,$+\-−])" + re.escape(t) + r"(?![\w%]|[.,]\d)", text):
            out.append(k)
    return out


def is_label(v: dict[str, Any]) -> bool:
    """A date / period / form label carried as a number (value 0): checked through the recipes of the figures measured on it."""
    t = str(v.get("text") or "").strip()
    return bool(DATE_LIKE.match(t)) and (float(v.get("value") or 0) == 0 or t in ("13F", "Form 4"))


# --- XBRL plausibility --------------------------------------------------------------------------------------------------------


FLOW = ("Revenue", "Revenues", "PaymentsForRepurchase", "ResearchAndDevelopment", "NetIncomeLoss", "OperatingIncomeLoss", "GrossProfit")


def plausibility(src: Source, leaf: dict[str, Any]) -> list[str]:
    """Why a reported XBRL value is not believable ([] = plausible): 10x assets, a 5x jump vs a year earlier, a quarter above its year."""
    if leaf.get("src") != "xbrl":
        return []
    cik, concept, start, end = int(leaf["cik"]), leaf["concept"], leaf.get("start"), leaf["end"]
    try:
        v = src.xbrl(cik, concept, start, end)
    except Exception:  # noqa: BLE001 - the recompute reports a missing value
        return []
    out = []
    g = (src.facts(cik).get("facts") or {}).get("us-gaap") or {}
    assets = [f for f in ((g.get("Assets") or {}).get("units") or {}).get("USD") or [] if str(f.get("end", ""))[:10] <= end]
    if assets and concept.startswith(FLOW):
        a = float(max(assets, key=lambda f: (str(f["end"]), str(f.get("filed", ""))))["val"])
        if a > 0 and abs(v) > 10 * a:
            out.append(f"{concept} {v:,.0f} is more than 10x the filer's total assets ({a:,.0f}): a tagging error")
    if start:
        s0, e0 = date.fromisoformat(start), date.fromisoformat(end)
        days = (e0 - s0).days
        for f in ((g.get(concept) or {}).get("units") or {}).get("USD") or []:
            if not f.get("start") or not str(f.get("form", "")).startswith(("10-K", "10-Q", "20-F", "40-F")):
                continue
            fs, fe = date.fromisoformat(f["start"][:10]), date.fromisoformat(f["end"][:10])
            prev = abs((fe - (e0 - timedelta(days=365))).days) <= 10 and abs((fe - fs).days - days) <= 10
            if prev and concept.startswith(("Revenue", "Revenues", "ResearchAndDevelopment")) and float(f["val"]) > 0:
                r = v / float(f["val"])
                if r > 5 or r < 0.2:
                    out.append(f"{concept} {v:,.0f} is {r:.2f}x the same period a year earlier ({float(f['val']):,.0f}): a scale slip?")
                    break
            if days < 120 and 340 <= (fe - fs).days <= 380 and fs <= s0 and fe >= e0 and v > 0 and float(f["val"]) > 0 and v > float(f["val"]) * 1.0001:
                out.append(f"{concept}: the quarter {start}..{end} ({v:,.0f}) is bigger than the fiscal year {f['start'][:10]}..{f['end'][:10]} that contains it")
                break
    return out


# --- the check ----------------------------------------------------------------------------------------------------------------


def check(f: Finding, text: str, fetch: Any, *, rerun: dict[str, float] | None = None) -> dict[str, Any]:
    """The fact-check record for one post: every figure in `text` recomputed from a fresh read of its source. rerun: number key -> the
    value the same detector produced on a fresh read (research runs), used for a figure without a recipe. ok = every figure in the text
    was recomputed and matches, reads as written, and every XBRL input is plausible."""
    src = Source(fetch)
    rows = []
    ok = True
    for k in used_numbers(f, text):
        v = f.numbers[k]
        row: dict[str, Any] = {"key": k, "label": v.get("label"), "text": v.get("text"), "value": v.get("value")}
        if is_label(v):
            row.update(method="label", ok=True)
            rows.append(row)
            continue
        tm = text_matches(str(v["text"]), float(v["value"]))
        row["text_ok"] = tm
        if tm is False:
            row.update(ok=False, why=f"'{v['text']}' does not read as {v['value']}")
            ok = False
            rows.append(row)
            continue
        recipe = v.get("check")
        if recipe:
            try:
                got = src.eval(recipe)
            except Exception as e:  # noqa: BLE001
                row.update(method="recipe", ok=False, why=f"couldn't recompute: {type(e).__name__}: {e}")
                ok = False
                rows.append(row)
                continue
            same = abs(got - float(v["value"])) <= TOL * max(abs(float(v["value"])), 1e-9) + 1e-9
            inputs = []
            for leaf in src.leaves(recipe):
                try:
                    inputs.append({**leaf, "value": src.eval(leaf)})
                except Exception as e:  # noqa: BLE001
                    inputs.append({**leaf, "error": str(e)})
            implausible = [p for leaf in src.leaves(recipe) for p in plausibility(src, leaf)]
            row.update(method="recipe", recomputed=got, inputs=inputs, ok=same and not implausible)
            if not same:
                row["why"] = f"recomputed {got!r}, the post says {v['value']!r}"
            if implausible:
                row["why"] = "; ".join(implausible)
            ok = ok and row["ok"]
        elif rerun is not None and k in rerun:
            got = rerun[k]
            same = abs(got - float(v["value"])) <= TOL * max(abs(float(v["value"])), 1e-9) + 1e-9
            row.update(method="rerun", recomputed=got, ok=same)
            if not same:
                row["why"] = f"the detector on a fresh read gives {got!r}"
            ok = ok and same
        else:
            row.update(method="none", ok=False, why="no recipe and no fresh re-run: not recomputed")
            ok = False
        rows.append(row)
    return {"ok": ok, "numbers": rows, "urls": src.urls}
