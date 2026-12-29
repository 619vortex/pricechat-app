"""The investigator's tools, generated from the data-source registry. THE CONTRACT: docs/intel/TOOLS_CONTRACT.md.

    list_tools(use="investigate") -> list[ToolSpec]
    call_tool(name, args, *, budget) -> ToolResult

ToolSpec   = {name, description, parameters (JSON Schema), source_key, licence_class}
ToolResult = {ok, data, rows_count, source_key, url, fetched_at, licence_class, recipe, error}

Built-in tools wrap the existing code collectors and helpers (growth.primary, growth.official, Market Memory); every enabled endpoint of a
source added in Admin (app/datasources/spec.py) becomes "<source>.<endpoint>" automatically. Every call goes through the ONE licence gate
(app/datasources/licence, use "investigate"), the per-source rate limit and the cache, and its requests are recorded in the source's health.
Tools only READ public APIs and Price Chat's own Market Memory: no tool writes, publishes or reaches a private service.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, TypedDict
from urllib.parse import quote

from app.datasources import health, licence, registry
from app.growth import primary


class ToolSpec(TypedDict):
    name: str
    description: str
    parameters: dict[str, Any]
    source_key: str
    licence_class: str


class ToolResult(TypedDict):
    ok: bool
    data: Any
    rows_count: int
    source_key: str
    url: str
    fetched_at: str | None
    licence_class: str
    recipe: dict[str, Any]
    error: str | None


@dataclass
class Budget:
    """What one investigation may spend. A call past max_calls is refused; data is cut to max_rows rows and max_chars characters of JSON."""

    max_calls: int = 30
    max_chars: int = 6000
    max_rows: int = 200
    calls: int = 0

    @classmethod
    def of(cls, b: Budget | int | dict[str, Any] | None) -> Budget:
        if isinstance(b, Budget):
            return b
        if isinstance(b, int):
            return cls(max_chars=b)
        if isinstance(b, dict):
            return cls(**{k: int(v) for k, v in b.items() if k in ("max_calls", "max_chars", "max_rows", "calls")})
        return cls()


# --- tool definitions -----------------------------------------------------------------------------------------------------------


@dataclass
class _Out:
    rows: list[dict[str, Any]]
    url: str
    recipe: dict[str, Any]
    source_key: str | None = None  # when the result is credited to another source than the tool's (a FRED series credited to BLS)
    note: str = ""


@dataclass
class _Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    source_key: str
    run: Callable[[_Ctx, dict[str, Any]], _Out]
    ttl: float = 900.0
    keep: str = "tail"  # which rows survive truncation: tail (newest of a time series) | head (newest-first lists)
    needs: Callable[[Any], bool] | None = None  # available only when this is true (a key is set)


@dataclass
class _Ctx:
    fetch: Any
    settings: Any
    db: Any = None
    _own_db: Any = field(default=None, repr=False)

    def session(self) -> Any:
        if self.db is None:
            from app.db.session import SessionLocal

            self._own_db = self.db = SessionLocal()
        return self.db

    def close(self) -> None:
        if self._own_db is not None:
            self._own_db.close()


class ToolError(Exception):
    pass


S_DATE = {"type": "string", "format": "date", "description": "YYYY-MM-DD (inclusive)"}


def _schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def _window(rows: list[dict[str, Any]], args: dict[str, Any], k: str = "date") -> list[dict[str, Any]]:
    a, b = args.get("start"), args.get("end")
    return [r for r in rows if (not a or str(r[k]) >= a) and (not b or str(r[k])[: len(b)] <= b)]


def _pts_rows(pts: list[tuple[date, float]], args: dict[str, Any]) -> list[dict[str, Any]]:
    return _window([{"date": d.isoformat(), "value": v} for d, v in sorted(pts)], args)


def _obs_recipe(key: str) -> dict[str, Any]:
    return {"each": {"src": "obs", "key": key, "date": "{date}"}}


# FRED ------------------------------------------------------------------------------------------------------------------------------
def _fred(ctx: _Ctx, a: dict[str, Any]) -> _Out:
    from app.growth import sources as gsrc

    sid = a["id"].upper()
    if not gsrc.fred_public_domain(sid):
        raise ToolError(f"FRED series {sid} is not on the public-domain list (only works of the U.S. Government are read)")
    rows = _pts_rows(primary.fred(ctx.fetch, sid), a)
    credit = gsrc.AGENCY_SOURCE.get(gsrc.FRED_PUBLIC_DOMAIN.get(sid, ""), "fred")
    return _Out(rows, primary.FRED_CSV.format(sid=sid), {"each": {"src": "fred", "id": sid, "date": "{date}"}}, credit)


# ECB, World Bank, OECD, EIA, BLS (growth.official) ---------------------------------------------------------------------------------
def _official(prefix: str) -> Any:
    from app.growth import official  # noqa: F401 - registers the collectors

    return primary.COLLECTORS[prefix]


def _ecb_rows(ctx: _Ctx, sid: str, a: dict[str, Any]) -> _Out:
    from app.growth import official

    flow, key = sid.split(".", 1)
    url = official.ECB_API.format(flow=flow, key=key, start=a.get("start") or "1999-01-01")
    import csv
    import io

    rows = []
    for r in csv.DictReader(io.StringIO(ctx.fetch.text(url))):
        v = official._num(r.get("OBS_VALUE"))
        try:
            d = date.fromisoformat(str(r.get("TIME_PERIOD") or "")[:10])
        except ValueError:
            continue
        if v is not None:
            rows.append({"date": d.isoformat(), "value": v})
    return _Out(_window(sorted(rows, key=lambda r: r["date"]), a), url, _obs_recipe(f"ecb:{sid}"))


def _ecb_fx(ctx: _Ctx, a: dict[str, Any]) -> _Out:
    p = re.sub(r"[^A-Z]", "", a["pair"].upper())
    ccy = p.replace("EUR", "", 1) if len(p) == 6 and "EUR" in p else p
    if not re.fullmatch(r"[A-Z]{3}", ccy) or ccy == "EUR":
        raise ToolError("pair: a currency against the euro, e.g. USD, EURUSD or USD/EUR")
    out = _ecb_rows(ctx, f"EXR.D.{ccy}.EUR.SP00.A", a)
    out.note = f"{ccy} per 1 EUR (ECB euro reference rate, set around 14:10 CET)"
    return out


def _ecb_series(ctx: _Ctx, a: dict[str, Any]) -> _Out:
    return _ecb_rows(ctx, a["id"], a)


def _collector_series(prefix: str) -> Callable[[_Ctx, dict[str, Any]], _Out]:
    def run(ctx: _Ctx, a: dict[str, Any]) -> _Out:
        c = _official(prefix)
        if hasattr(c, "available") and not c.available():
            raise ToolError(f"{c.source}: the API key is not set (Admin › Data Sources › Auth)")
        sid = a["id"]
        return _Out(_pts_rows(c.series(ctx.fetch, sid), a), getattr(registry.get(c.source), "base_url", ""), _obs_recipe(f"{prefix}:{sid}"))

    return run


def _cot(ctx: _Ctx, a: dict[str, Any]) -> _Out:
    from app.growth import official

    m = str(a["market"]).strip().lower()
    code = m if m in official.COT_MARKETS else next((c for c, n in official.COT_MARKETS.items() if m in n.lower()), None)
    if code is None:
        raise ToolError(f"market: one of {', '.join(f'{c} ({n})' for c, n in official.COT_MARKETS.items())}")
    t = _official("cot").table(ctx.fetch)
    oi = dict(t.get(f"{code}:oi") or [])
    rows = [{"date": d.isoformat(), "spec_net": v, "open_interest": oi.get(d)} for d, v in t.get(f"{code}:net") or []]
    return _Out(_window(rows, a), "https://publicreporting.cftc.gov/resource/6dca-aqww.json",
                {"each": {"spec_net": {"src": "obs", "key": f"cot:{code}:net", "date": "{date}"},
                          "open_interest": {"src": "obs", "key": f"cot:{code}:oi", "date": "{date}"}}},
                note=f"{official.COT_MARKETS[code]}: non-commercial long minus short (contracts), positions as of Tuesday")


# Treasury --------------------------------------------------------------------------------------------------------------------------
def _tsy(fn: Callable[[Any], list[tuple[date, float]]], src: str, path: str) -> Callable[[_Ctx, dict[str, Any]], _Out]:
    def run(ctx: _Ctx, a: dict[str, Any]) -> _Out:
        return _Out(_pts_rows(fn(ctx.fetch), a), primary.TSY + path, {"each": {"src": src, "date": "{date}"}})

    return run


def _mts(ctx: _Ctx, a: dict[str, Any]) -> _Out:
    fy = int(a["fy"])
    url = f"{primary.TSY}{primary.MTS5}?filter=record_date:eq:{fy}-09-30&page[size]=1000"
    rows = []
    for r in ctx.fetch.json(url).get("data") or []:
        v = r.get("current_fytd_net_outly_amt")
        if v not in (None, "null", ""):
            rows.append({"line": str(r["classification_desc"]).strip(), "net_outlays_usd": float(v)})
    if not rows:
        raise ToolError(f"no Monthly Treasury Statement for September {fy} yet")
    return _Out(rows, url, {"each": {"src": "mts", "fy": fy, "line": "{line}"}}, note=f"federal fiscal year {fy} (to Sep 30), year to date")


# SEC -------------------------------------------------------------------------------------------------------------------------------
_TICKERS: dict[str, Any] = {"at": 0.0, "map": {}}


def _cik(ctx: _Ctx, ticker: str) -> int:
    t = str(ticker).strip().upper()
    if t.isdigit():
        return int(t)
    if time.monotonic() - _TICKERS["at"] > 86400 or not _TICKERS["map"]:
        by_t, _t, _n = primary._ticker_map(ctx.fetch)
        _TICKERS.update({"at": time.monotonic(), "map": by_t})
    cik = _TICKERS["map"].get(t)
    if not cik:
        raise ToolError(f"unknown ticker {t} (SEC company_tickers.json)")
    return int(cik)


def _companyfacts(ctx: _Ctx, a: dict[str, Any]) -> _Out:
    cik = _cik(ctx, a["ticker"])
    url = primary.SEC_FACTS.format(cik=cik)
    fx = ctx.fetch.json(url)
    gaap = (fx.get("facts") or {}).get("us-gaap") or {}
    concept, unit = a["concept"], a.get("unit") or "USD"
    if concept not in gaap:
        near = [c for c in gaap if concept.lower() in c.lower()][:15]
        raise ToolError(f"{fx.get('entityName') or cik} reports no us-gaap {concept}" + (f"; similar: {', '.join(near)}" if near else ""))
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for f in ((gaap[concept].get("units") or {}).get(unit) or []):
        if not str(f.get("form", "")).startswith(("10-K", "10-Q", "20-F", "40-F")):
            continue
        k = (str(f.get("start") or ""), str(f.get("end") or ""))
        if k not in best or str(f.get("filed", "")) > str(best[k].get("filed", "")):
            best[k] = f
    rows = [{"start": f.get("start"), "end": f.get("end"), "value": f.get("val"), "form": f.get("form"), "fy": f.get("fy"), "fp": f.get("fp"),
             "filed": f.get("filed"), "accn": f.get("accn")} for f in sorted(best.values(), key=lambda f: (str(f.get("end")), str(f.get("start") or "")))]
    if a.get("since"):
        rows = [r for r in rows if str(r["end"]) >= a["since"]]
    return _Out(rows, url, {"each": {"src": "xbrl", "cik": cik, "concept": concept, "start": "{start}", "end": "{end}", "unit": unit}},
                note=f"{fx.get('entityName') or cik} (CIK {cik}): as reported in 10-K/10-Q filings, the newest filing per period")


def _filings(ctx: _Ctx, a: dict[str, Any]) -> _Out:
    cik = _cik(ctx, a["ticker"])
    url = primary.SEC_SUBMISSIONS.format(cik=cik)
    sub = ctx.fetch.json(url)
    r = (sub.get("filings") or {}).get("recent") or {}
    forms = {f.strip().upper() for f in (a.get("forms") or []) if f.strip()}
    rows = []
    for i, form in enumerate(r.get("form") or []):
        filed = (r.get("filingDate") or [""])[i]
        if (forms and form.upper() not in forms) or (a.get("since") and filed < a["since"]):
            continue
        accn = (r.get("accessionNumber") or [""])[i]
        doc = (r.get("primaryDocument") or [""])[i]
        rows.append({"form": form, "filed": filed, "report_date": (r.get("reportDate") or [""])[i] or None, "accession": accn,
                     "items": (r.get("items") or [""] * (i + 1))[i] or None, "description": (r.get("primaryDocDescription") or [""] * (i + 1))[i] or None,
                     "url": primary.SEC_ARCHIVE.format(cik=cik, accn=accn.replace("-", "")) + doc})
    return _Out(rows, url, {"each": {"src": "sec_filing", "cik": cik, "accession": "{accession}"}, "numeric": False},
                note=f"{sub.get('name') or cik}: newest first")


EFTS = "https://efts.sec.gov/LATEST/search-index?q={q}&dateRange=custom&startdt={start}&enddt={end}{forms}"


def _edgar_search(ctx: _Ctx, a: dict[str, Any]) -> _Out:
    q = str(a["q"]).strip()
    if not q or len(q) > 200:
        raise ToolError("q: 1-200 characters")
    end = a.get("until") or datetime.now(timezone.utc).date().isoformat()
    start = a.get("since") or (date.fromisoformat(end) - timedelta(days=30)).isoformat()
    forms = ",".join(f.strip().upper() for f in (a.get("forms") or []) if f.strip())
    url = EFTS.format(q=quote(q if q.startswith('"') else f'"{q}"'), start=start, end=end, forms=f"&forms={quote(forms)}" if forms else "")
    d = ctx.fetch.json(url)
    rows = []
    for h in ((d.get("hits") or {}).get("hits") or []):
        s = h.get("_source") or {}
        adsh, _, fname = str(h.get("_id") or "").partition(":")
        cik = int((s.get("ciks") or ["0"])[0] or 0)
        rows.append({"form": s.get("form") or s.get("root_form"), "filed": s.get("file_date"), "company": "; ".join(s.get("display_names") or [])[:200],
                     "cik": cik, "accession": adsh, "period": s.get("period_ending"),
                     "url": primary.SEC_ARCHIVE.format(cik=cik, accn=adsh.replace("-", "")) + fname if cik and adsh else None})
    return _Out(rows, url, {"each": {"src": "sec_filing", "cik": "{cik}", "accession": "{accession}"}, "numeric": False},
                note=f"EDGAR full-text search, {start}..{end}, newest relevance first")


# Market Memory (Price Chat's own store) + Hyperliquid candles ---------------------------------------------------------------------
_XYZ_ALIAS = {"GOLD": "XYZ-GOLD", "SILVER": "XYZ-SILVER", "SPX": "XYZ-SPX", "SP500": "XYZ-SPX", "NDX": "XYZ-NDX", "XYZ100": "XYZ-NDX",
              "NASDAQ100": "XYZ-NDX"}
INTERVALS = {"5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def _symbol(sym: str) -> tuple[str, str]:
    """(Market Memory key part, Hyperliquid coin) for "BTC", "GOLD", "xyz:GOLD", "XYZ-GOLD"."""
    from app.growth.collectors import XYZ_COIN, XYZ_MARKETS

    s = str(sym).strip()
    if s.lower().startswith("xyz:"):
        k = XYZ_MARKETS.get("xyz:" + s[4:].upper())
        if k:
            return k, XYZ_COIN[k]
    u = s.upper()
    if not re.fullmatch(r"[A-Z0-9\-]{1,20}", u):
        raise ToolError("symbol: a Hyperliquid coin such as BTC, ETH, SOL, or GOLD / SILVER / SPX / NDX")
    k = _XYZ_ALIAS.get(u, u)
    return k, XYZ_COIN.get(k, k)


def _mm(ctx: _Ctx, keys: dict[str, str], a: dict[str, Any]) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from app.models.market_memory import MmSeries

    db = ctx.session()
    cols: dict[str, dict[str, float]] = {}
    for col, key in keys.items():
        q = select(MmSeries.day, MmSeries.value).where(MmSeries.series == key)
        if a.get("start"):
            q = q.where(MmSeries.day >= date.fromisoformat(a["start"]))
        if a.get("end"):
            q = q.where(MmSeries.day <= date.fromisoformat(a["end"]))
        cols[col] = {d.isoformat(): float(v) for d, v in db.execute(q)}
    days = sorted(set().union(*[set(c) for c in cols.values()])) if cols else []
    return [{"date": d, **{c: cols[c].get(d) for c in cols}} for d in days]


def _candles(ctx: _Ctx, a: dict[str, Any]) -> _Out:
    from app.growth.collectors import HL_API

    k, coin = _symbol(a["symbol"])
    iv = a.get("interval") or "1d"
    if iv == "1d":
        rows = _mm(ctx, {"close": f"px:{k}:close", "volume_usd": f"px:{k}:vol"}, a)
        if rows:
            return _Out(rows, f"market_memory:px:{k}:close", {"each": {"close": {"src": "hl", "coin": coin, "date": "{date}"}}},
                        note="Price Chat Market Memory: Hyperliquid daily closes (UTC days)")
    step = INTERVALS[iv]
    end = datetime.fromisoformat(a["end"]).replace(tzinfo=timezone.utc) + timedelta(days=1) if a.get("end") else datetime.now(timezone.utc)
    start = datetime.fromisoformat(a["start"]).replace(tzinfo=timezone.utc) if a.get("start") else end - timedelta(milliseconds=step * 200)
    t0, t1 = int(start.timestamp() * 1000), int(end.timestamp() * 1000)
    if (t1 - t0) // step > 5000:
        raise ToolError("too many candles: narrow the window (5,000 at most)")
    got = ctx.fetch.post(HL_API, {"type": "candleSnapshot", "req": {"coin": coin, "interval": iv, "startTime": t0, "endTime": t1 - 1}})
    rows = []
    for c in got or []:
        if int(c.get("n") or 0) <= 0:
            continue
        t = int(c["t"])
        rows.append({"t": datetime.fromtimestamp(t / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z"), "t_ms": t, "open": float(c["o"]),
                     "high": float(c["h"]), "low": float(c["l"]), "close": float(c["c"]), "volume": float(c.get("v") or 0)})
    return _Out(rows, HL_API, {"each": {"close": {"src": "hl_candle", "coin": coin, "interval": iv, "t": "{t_ms}"}}},
                note=f"Hyperliquid {coin} {iv} candles (only intervals that traded)")


def _mm_series(prefix: str, col: str, src: str, note: str) -> Callable[[_Ctx, dict[str, Any]], _Out]:
    def run(ctx: _Ctx, a: dict[str, Any]) -> _Out:
        k, _coin = _symbol(a["symbol"])
        key = f"{prefix}:{k}"
        rows = _mm(ctx, {col: key}, a)
        return _Out(rows, f"market_memory:{key}", {"each": {"src": "series", "key": key, "date": "{date}", "stored": True}}, src, note)

    return run


# --- the built-in catalogue -----------------------------------------------------------------------------------------------------


def _builtin_tools() -> list[_Tool]:
    from app.growth import official
    from app.growth import sources as gsrc

    fred_ids = sorted(gsrc.FRED_PUBLIC_DOMAIN)
    win = {"start": S_DATE, "end": S_DATE}
    return [
        _Tool("fred.series", "A public-domain FRED series (works of the Fed, BLS, BEA, EIA) as daily/weekly/monthly observations. Use for U.S. "
              "rates, inflation, pay, unemployment, oil and gas spot prices.",
              _schema({"id": {"type": "string", "enum": fred_ids, "description": "FRED series id, e.g. CPIAUCSL, DGS10, DCOILWTICO"}, **win}, ["id"]),
              "fred", _fred),
        _Tool("ecb.fx", "Euro reference exchange rate of one currency (units per 1 EUR), daily since 1999.",
              _schema({"pair": {"type": "string", "description": "USD, JPY, GBP... or EURUSD / USD/EUR"}, **win}, ["pair"]), "ecb", _ecb_fx),
        _Tool("ecb.series", "An ECB Data Portal series: euro reference rates and the ECB's key policy rates (deposit, refinancing, lending).",
              _schema({"id": {"type": "string", "enum": sorted(official.ECB_SERIES)}, **win}, ["id"]), "ecb", _ecb_series),
        _Tool("world_bank.series", "World Bank commodity price (Pink Sheet), monthly averages since 1960: gold, silver, copper, oil, gas, cocoa, "
              "coffee, wheat.", _schema({"id": {"type": "string", "enum": sorted(official.WB_SERIES)}, **win}, ["id"]), "world_bank",
              _collector_series("wb"), ttl=21600),
        _Tool("oecd.series", "OECD Composite Leading Indicator (monthly) for the USA, China, Germany, Japan, the UK or the G7.",
              _schema({"id": {"type": "string", "enum": sorted(official.OecdCollector.ids)}, **win}, ["id"]), "oecd",
              _collector_series("oecd"), ttl=21600),
        _Tool("eia.series", "An EIA series by id (API v2 seriesid), e.g. PET.RWTC.D (WTI spot), PET.RBRTE.D (Brent), NG.RNGWHHD.D (Henry Hub), "
              "PET.WCESTUS1.W (crude inventories), NG.NW2_EPG0_SWO_R48_BCF.W (gas storage).",
              _schema({"id": {"type": "string", "pattern": r"^[A-Z0-9_.]{3,60}$"}, **win}, ["id"]), "eia", _collector_series("eia"),
              needs=lambda s: bool(primary.secret("eia_api_key", s))),
        _Tool("bls.series", "A BLS CPI component (CPI-U, U.S. city average, not seasonally adjusted), monthly, 20 years.",
              _schema({"id": {"type": "string", "enum": sorted(official.BLS_SERIES)}, **win}, ["id"]), "bls", _collector_series("bls"), ttl=21600),
        _Tool("cftc.cot", "CFTC Commitments of Traders (legacy, futures only), weekly: speculators' net position and open interest for a market.",
              _schema({"market": {"type": "string", "description": "a CFTC code or name: " + ", ".join(f"{c} {n}" for c, n in official.COT_MARKETS.items())},
                       **win}, ["market"]), "cftc", _cot, ttl=21600),
        _Tool("treasury.debt", "U.S. total public debt outstanding (Debt to the Penny), dollars, each business day since 1993.",
              _schema(dict(win), []), "treasury", _tsy(primary.treasury_debt, "tsy_debt", "/v2/accounting/od/debt_to_penny"), ttl=3600),
        _Tool("treasury.avg_rate", "Average interest rate on the Treasury's marketable debt (percent), monthly since 2001.",
              _schema(dict(win), []), "treasury", _tsy(primary.treasury_avg_rate, "tsy_rate", "/v2/accounting/od/avg_interest_rates"), ttl=21600),
        _Tool("treasury.mts_outlays", "Federal net outlays by agency for one complete fiscal year (Monthly Treasury Statement table 5).",
              _schema({"fy": {"type": "integer", "minimum": 2015, "maximum": 2100}}, ["fy"]), "treasury", _mts, ttl=21600, keep="head"),
        _Tool("sec.companyfacts", "What a U.S.-listed company reported for one us-gaap concept (Revenues, NetIncomeLoss, Assets...) in its "
              "10-K/10-Q filings, each period with the newest filing.",
              _schema({"ticker": {"type": "string", "description": "ticker or CIK"}, "concept": {"type": "string", "pattern": r"^[A-Za-z0-9]{2,120}$"},
                       "unit": {"type": "string", "description": "USD (default), shares, USD/shares", "pattern": r"^[A-Za-z/]{1,20}$"},
                       "since": S_DATE}, ["ticker", "concept"]), "sec_edgar", _companyfacts, ttl=3600),
        _Tool("sec.filings", "A company's recent SEC filings (form, date, 8-K items, link), newest first.",
              _schema({"ticker": {"type": "string", "description": "ticker or CIK"},
                       "forms": {"type": "array", "items": {"type": "string"}, "maxItems": 10, "description": "e.g. [\"8-K\", \"10-Q\", \"4\"]"},
                       "since": S_DATE}, ["ticker"]), "sec_edgar", _filings, ttl=300, keep="head"),
        _Tool("edgar.search", "EDGAR full-text search across every filing (default: the last 30 days): who mentions a phrase, in which form.",
              _schema({"q": {"type": "string", "description": "a phrase (searched exactly)"},
                       "forms": {"type": "array", "items": {"type": "string"}, "maxItems": 10}, "since": S_DATE, "until": S_DATE}, ["q"]),
              "sec_edgar", _edgar_search, ttl=600, keep="head"),
        _Tool("market_memory.candles", "Price candles for a Hyperliquid market (crypto perps, and gold / silver / S&P 500 / Nasdaq-100 via XYZ): "
              "1d from Price Chat's Market Memory, intraday (5m, 15m, 1h, 4h) from Hyperliquid.",
              _schema({"symbol": {"type": "string", "description": "BTC, ETH, SOL..., GOLD, SILVER, SPX, NDX"},
                       "interval": {"type": "string", "enum": list(INTERVALS)}, "start": S_DATE, "end": S_DATE}, ["symbol"]),
              "hyperliquid", _candles, ttl=60),
        _Tool("market_memory.funding", "Hyperliquid funding rate for a coin, daily mean of the hourly rate (Market Memory).",
              _schema({"symbol": {"type": "string"}, **win}, ["symbol"]), "hyperliquid",
              _mm_series("fund", "funding_rate", "hyperliquid", "daily mean of Hyperliquid's hourly funding rate"), ttl=300),
        _Tool("market_memory.open_interest", "Hyperliquid open interest in USD for a coin, the day's last snapshot (Market Memory).",
              _schema({"symbol": {"type": "string"}, **win}, ["symbol"]), "derived_hl",
              _mm_series("oi", "open_interest_usd", "derived_hl", "Price Chat's daily rollup of Hyperliquid open-interest snapshots"), ttl=300),
    ]


RESERVED_KEYS = frozenset({"fred", "ecb", "world_bank", "oecd", "eia", "bls", "cftc", "treasury", "sec", "edgar", "market_memory", "calc"})


def _spec_tools(db: Any) -> list[_Tool]:
    """One tool per tool-exposed endpoint of an enabled source added in Admin."""
    from app.datasources import spec

    out = []
    for r in registry.rows(db):
        if r.builtin or not r.enabled:
            continue
        for raw in r.endpoints or []:
            try:
                ep = spec.check_endpoint(raw)
            except spec.SpecError:
                continue
            if not ep["tool"]:
                continue
            props = {p["name"]: {"type": "string" if p["type"] == "date" else p["type"],
                                 **({"format": "date"} if p["type"] == "date" else {}),
                                 **({"description": p["description"]} if p["description"] else {})} for p in ep["params"]}
            src = spec.as_src(r)

            def run(ctx: _Ctx, a: dict[str, Any], src: dict[str, Any] = src, ep: dict[str, Any] = ep) -> _Out:
                res = spec.run(ctx.fetch, src, ep, a, ctx.settings)
                if not res.ok:
                    raise ToolError(res.error)
                recipe = ({"each": {"src": "obs", "key": spec.series_key(ep, a), "date": "{date}"}} if ep["series"]
                          else {"each": {"src": "tool", "tool": f"{src['key']}.{ep['name']}", "args": a}, "numeric": False})
                return _Out(res.rows, res.url, recipe)

            out.append(_Tool(f"{r.key}.{ep['name']}", ep["description"] or f"{r.name}: {ep['name']}",
                             _schema(props, [p["name"] for p in ep["params"] if p["required"]]), r.key, run, ttl=300))
    return out


# --- shared state: pacing, rate limits, cache ------------------------------------------------------------------------------------

_lock = threading.Lock()
_PACE: dict[str, float] = {}  # growth.primary.Fetch's per-host pacing, shared by every tool call
_CALLS: dict[str, deque[float]] = {}
_CACHE: dict[str, tuple[float, ToolResult]] = {}
CACHE_MAX = 500


def reset() -> None:
    with _lock:
        _PACE.clear()
        _CALLS.clear()
        _CACHE.clear()
    _TICKERS.update({"at": 0.0, "map": {}})


def _new_fetch() -> primary.Fetch:
    f = primary.Fetch(per_second=5.0, timeout=30.0)
    f._last = _PACE
    return f


def _rate_ok(key: str, per_min: int) -> bool:
    now = time.monotonic()
    with _lock:
        q = _CALLS.setdefault(key, deque())
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= max(1, per_min):
            return False
        q.append(now)
        return True


# --- argument validation (the JSON Schema subset the tools use) --------------------------------------------------------------------


def validate(schema: dict[str, Any], args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ToolError("arguments must be an object")
    props = schema.get("properties") or {}
    extra = set(args) - set(props)
    if extra:
        raise ToolError(f"unknown argument(s): {', '.join(sorted(extra))}")
    for r in schema.get("required") or []:
        if args.get(r) in (None, ""):
            raise ToolError(f"{r} is required")
    out: dict[str, Any] = {}
    for k, v in args.items():
        if v is None:
            continue
        p = props[k]
        t = p.get("type")
        if t == "string":
            if not isinstance(v, str):
                raise ToolError(f"{k}: expected a string")
            if p.get("format") == "date":
                try:
                    date.fromisoformat(v[:10])
                except ValueError as e:
                    raise ToolError(f"{k}: expected YYYY-MM-DD") from e
                v = v[:10]
            if "pattern" in p and not re.fullmatch(p["pattern"].strip("^$"), v):
                raise ToolError(f"{k}: invalid value")
            if len(v) > 500:
                raise ToolError(f"{k}: too long")
        elif t == "integer":
            if isinstance(v, bool) or not isinstance(v, int):
                raise ToolError(f"{k}: expected an integer")
            if ("minimum" in p and v < p["minimum"]) or ("maximum" in p and v > p["maximum"]):
                raise ToolError(f"{k}: out of range")
        elif t == "number":
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ToolError(f"{k}: expected a number")
        elif t == "boolean":
            if not isinstance(v, bool):
                raise ToolError(f"{k}: expected true or false")
        elif t == "array":
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v) or len(v) > int(p.get("maxItems", 50)):
                raise ToolError(f"{k}: expected a list of strings")
        if "enum" in p and v not in p["enum"]:
            raise ToolError(f"{k}: one of {', '.join(map(str, p['enum'][:40]))}" + (" ..." if len(p["enum"]) > 40 else ""))
        out[k] = v
    return out


# --- compacting ---------------------------------------------------------------------------------------------------------------------


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {}
    s: dict[str, Any] = {}
    first, last = rows[0], rows[-1]
    for k in ("date", "t", "end", "filed"):
        if k in first:
            s["first"], s["last"] = first[k], last[k]
            break
    for k in ("value", "close", "spec_net", "funding_rate", "open_interest_usd"):
        vals = [r[k] for r in rows if isinstance(r.get(k), (int, float))]
        if vals:
            s.update({"field": k, "last_value": vals[-1], "min": min(vals), "max": max(vals)})
            break
    return s


def compact(rows: list[dict[str, Any]], budget: Budget, keep: str = "tail", note: str = "") -> dict[str, Any]:
    """{"rows": [...], "omitted": n, "summary": {...}, "note": ...} that fits budget.max_rows and budget.max_chars (JSON characters)."""
    total = len(rows)
    n = min(total, max(0, budget.max_rows))
    while True:
        part = rows[-n:] if keep == "tail" and n else rows[:n]
        data = {"rows": part, "omitted": total - len(part), "kept": "newest" if keep == "tail" else "first", "summary": _summary(rows)}
        if note:
            data["note"] = note
        if n == 0 or len(json.dumps(data, separators=(",", ":"), default=str)) <= budget.max_chars:
            return data
        n = max(0, min(n - 1, int(n * 0.7)))


# --- the contract ---------------------------------------------------------------------------------------------------------------


def _row_states(db: Any) -> dict[str, Any]:
    try:
        return {r.key: r for r in registry.rows(db)}
    except Exception:  # noqa: BLE001 - no table: code defaults (every built-in enabled)
        return {}


def _catalogue(db: Any, settings: Any) -> tuple[list[_Tool], dict[str, Any]]:
    states = _row_states(db) if db is not None else {}
    tools = _builtin_tools()
    if db is not None:
        try:
            tools += _spec_tools(db)
        except Exception:  # noqa: BLE001
            pass
    return tools, states


def _spec(t: _Tool, settings: Any, use: str) -> ToolSpec:
    d = licence.decide(t.source_key, use if use in licence.USES else "investigate", settings)
    desc = t.description
    if d.licence_class != "cleared":
        desc += f" [{d.licence_class}: internal evidence only, never cited in a post]"
    return {"name": t.name, "description": desc, "parameters": t.parameters, "source_key": t.source_key, "licence_class": d.licence_class}


def _available(t: _Tool, states: dict[str, Any], settings: Any, use: str) -> str | None:
    """None when usable, else why not."""
    row = states.get(t.source_key)
    if row is not None and not row.enabled:
        return f"source {t.source_key} is disabled in Admin › Data Sources"
    if not licence.allowed(t.source_key, use, settings):
        return f"licence: {licence.decide(t.source_key, use, settings).reason}"
    if t.needs is not None and not t.needs(settings):
        return f"source {t.source_key} needs its API key (Admin › Data Sources › Auth)"
    return None


def list_tools(use: str = "investigate", *, db: Any = None, settings: Any = None) -> list[ToolSpec]:
    """Every tool usable for `use` right now: its source enabled, allowed by the licence gate for that use, its key set."""
    from app.config.settings import get_settings

    settings = settings or get_settings()
    own = None
    if db is None:
        try:
            from app.db.session import SessionLocal

            own = db = SessionLocal()
        except Exception:  # noqa: BLE001
            db = None
    try:
        tools, states = _catalogue(db, settings)
        return [_spec(t, settings, use) for t in tools if _available(t, states, settings, use) is None]
    finally:
        if own is not None:
            own.close()


def _fail(name: str, source_key: str, cls: str, error: str) -> ToolResult:
    return {"ok": False, "data": None, "rows_count": 0, "source_key": source_key, "url": "", "fetched_at": None, "licence_class": cls,
            "recipe": {}, "error": error}


def call_tool(name: str, args: dict[str, Any], *, budget: Budget | int | dict[str, Any] | None, db: Any = None, settings: Any = None,
              fetch: Any = None) -> ToolResult:
    """Run one tool. Never raises for a tool, source or argument problem: ok=False and `error` say what happened (secrets redacted).

    Order: unknown tool -> budget -> arguments -> source enabled + licence gate (use "investigate") + key -> cache -> rate limit (per
    source, per minute; and a 429's Retry-After) -> the request (through growth.primary.Fetch: pacing, retries, health) -> compact."""
    from app.config.settings import get_settings

    settings = settings or get_settings()
    b = Budget.of(budget)
    ctx = _Ctx(fetch=fetch or _new_fetch(), settings=settings, db=db)
    try:
        tools, states = _catalogue(ctx.session() if db is None else db, settings)
        t = next((x for x in tools if x.name == name), None)
        if t is None:
            return _fail(name, "", "unknown", f"unknown tool {name!r}")
        cls = licence.licence_class(t.source_key, settings)
        if b.calls >= b.max_calls:
            return _fail(name, t.source_key, cls, f"budget exhausted ({b.max_calls} calls)")
        try:
            a = validate(t.parameters, args or {})
        except ToolError as e:
            return _fail(name, t.source_key, cls, f"arguments: {e}")
        why = _available(t, states, settings, "investigate")
        if why:
            return _fail(name, t.source_key, cls, why)
        b.calls += 1
        ck = name + "\n" + json.dumps(a, sort_keys=True)
        with _lock:
            hit = _CACHE.get(ck)
        if hit and time.monotonic() - hit[0] < t.ttl:
            cached: ToolResult = json.loads(json.dumps(hit[1]))
            rows = cached["data"]["_all"] if isinstance(cached.get("data"), dict) and "_all" in cached["data"] else None
            if rows is not None:
                cached["data"] = compact(rows, b, t.keep, hit[1]["data"].get("note", ""))
            return cached
        row = states.get(t.source_key)
        per_min = int(row.rate_limit_per_min) if row is not None else getattr(registry.get(t.source_key), "rate_limit_per_min", 30)
        if row is not None and health.rate_limited(row.health):
            return _fail(name, t.source_key, cls, f"rate limited by {t.source_key} until {row.health['rate_limit'].get('until')}")
        if not _rate_ok(t.source_key, per_min):
            return _fail(name, t.source_key, cls, f"rate limit: {per_min} calls a minute to {t.source_key}")
        fetched_at = datetime.now(timezone.utc).isoformat()
        try:
            out = t.run(ctx, a)
        except (ToolError, primary.FetchError, ValueError, KeyError) as e:
            return {**_fail(name, t.source_key, cls, primary.redact(str(e))[:400]), "fetched_at": fetched_at}
        except Exception as e:  # noqa: BLE001 - a network or parsing failure is a result, not a crash
            return {**_fail(name, t.source_key, cls, f"{type(e).__name__}: {primary.redact(str(e))[:300]}"), "fetched_at": fetched_at}
        src = out.source_key or t.source_key
        if src != t.source_key and not licence.allowed(src, "investigate", settings):
            return _fail(name, src, licence.licence_class(src, settings), "licence: the data is credited to a source not allowed for this use")
        result: ToolResult = {"ok": True, "data": compact(out.rows, b, t.keep, out.note), "rows_count": len(out.rows), "source_key": src,
                              "url": primary.redact(out.url), "fetched_at": fetched_at, "licence_class": licence.licence_class(src, settings),
                              "recipe": {**out.recipe, "tool": name, "args": a}, "error": None}
        with _lock:
            if len(_CACHE) >= CACHE_MAX:
                _CACHE.pop(next(iter(_CACHE)))
            stored = json.loads(json.dumps({**result, "data": {"_all": out.rows, "note": out.note}}, default=str))
            _CACHE[ck] = (time.monotonic(), stored)
        return result
    finally:
        health.flush_quietly(ctx.db)
        if db is None and ctx.db is not None:
            try:
                ctx.db.commit()
            except Exception:  # noqa: BLE001
                ctx.db.rollback()
        ctx.close()


def recipe_for(result: ToolResult, row: dict[str, Any], field_name: str | None = None) -> dict[str, Any] | None:
    """The concrete growth.factcheck recipe for one row of a result ({date}, {start}... filled from the row). None for a document tool."""
    each = (result.get("recipe") or {}).get("each")
    if not each or (result.get("recipe") or {}).get("numeric") is False:
        return None
    if field_name is not None and isinstance(each, dict) and field_name in each and isinstance(each[field_name], dict):
        each = each[field_name]
    elif "src" not in each and len(each) == 1:
        each = next(iter(each.values()))

    def fill(v: Any) -> Any:
        if isinstance(v, str):
            m = re.fullmatch(r"\{(\w+)\}", v)
            if m:
                return row.get(m.group(1))
            return v
        if isinstance(v, dict):
            return {k: fill(x) for k, x in v.items()}
        return v

    return fill(each)
