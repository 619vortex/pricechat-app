"""The investigator's tools: a thin local adapter with EXACTLY the Data Sources contract (owner/feat/intel-ds builds app.datasources.tools):

    list_tools(use="investigate") -> list[ToolSpec]       ToolSpec   = {name, description, parameters (JSON Schema), source_key, licence_class}
    call_tool(name, args, *, budget) -> ToolResult       ToolResult = {ok, data, rows_count, source_key, url, fetched_at, licence_class, recipe, error}

It wraps the collectors that already exist (growth.primary / growth.official / growth.catalyst / the market lane's Hyperliquid reads), so
nothing here is a new data path. When app.datasources.tools lands, app.intel.tools picks it (see `backend()` below) and this module stays
only as the fallback; the names and shapes are the same.

Every tool is a read: GETs (and the BLS / Hyperliquid info POSTs) to public, keyless or free-key endpoints. No tool publishes, writes a
setting, or reaches the owner's Vortex. Keys never appear in an args record, a URL or an error (primary.redact).

`data` shapes (normalised, truncated): {"points": [[iso day, value], ...]} for series, {"events": [{at, title, url, source, kind}]} for
calendars and filings, {"candles": [[iso time, close], ...]} for Hyperliquid, {"stats": {...}, "numbers": {...}} for calc.*. A number the
investigator may later write carries a recipe (growth.factcheck) so the verifier can recompute it from a fresh read.
"""

from __future__ import annotations

import json
import logging
import re
import statistics
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.growth import catalyst as CAT
from app.growth import factcheck as FC
from app.growth import primary
from app.growth import sources as src

log = logging.getLogger(__name__)

HL_API = "https://api.hyperliquid.xyz/info"
MAX_ROWS = 60  # rows of a series a result carries back to the transcript (the whole read stays in the tool's own memory)
ECB_FX = {"USD": "EXR.D.USD.EUR.SP00.A", "JPY": "EXR.D.JPY.EUR.SP00.A", "GBP": "EXR.D.GBP.EUR.SP00.A", "CHF": "EXR.D.CHF.EUR.SP00.A",
          "CNY": "EXR.D.CNY.EUR.SP00.A"}
ECB_RATES = {"DFR": "FM.B.U2.EUR.4F.KR.DFR.LEV", "MRR": "FM.B.U2.EUR.4F.KR.MRR_FR.LEV", "MLF": "FM.B.U2.EUR.4F.KR.MLFR.LEV"}
CALENDARS = {"calendar.fed": "fed", "calendar.ecb": "ecb", "calendar.bls": "bls", "calendar.bea": "bea", "calendar.treasury": "treasury",
             "calendar.eia_petroleum": "eia_wpsr", "calendar.eia_gas": "eia_wngsr"}
CAL_SOURCE = {"fed": "fred", "ecb": "ecb", "bls": "bls", "bea": "fred", "treasury": "treasury", "eia_wpsr": "eia", "eia_wngsr": "eia",
              "sec": "sec_edgar", "efts": "sec_edgar"}


def _d(s: Any) -> date:
    return date.fromisoformat(str(s)[:10])


def _t(s: Any) -> datetime:
    t = s if isinstance(s, datetime) else datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def licence_class(source_key: str, settings: Any = None) -> str:
    """growth.sources.status: publishable | awaiting owner confirmation | blocked | unknown (evidence may use any; publishing only the first)."""
    try:
        return src.status(source_key, settings)
    except Exception:  # noqa: BLE001 - settings unreadable in a bare run
        return "unknown"


def ev_meta(e: Any) -> dict[str, Any]:
    """What an evidence row's `why` records about its read: {tool, name, stats}. Rows written before 2026-12-19 may hold that JSON cut short
    (300 characters at the read, 200 after verification), which lost the figure's name and unit: what is left of it is read field by field."""
    raw = str(getattr(e, "why", "") or "")
    if not raw.startswith("{"):
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        out: dict[str, Any] = {k: m.group(1) for k in ("tool", "name") if (m := re.search(rf'"{k}": "([^"]*)"', raw))}
        st = {k: json.loads(v) for k, v in re.findall(r'"(\w+)": ("[^"]*"|-?[\d.]+(?:e-?\d+)?|null)(?=[,}])', raw) if k not in ("tool", "name")}
        return {**out, **({"stats": st} if st else {})}


def ev_why(tool: str, name: str, stats: dict[str, Any] | None, limit: int = 300) -> str:
    """The `why` JSON, always whole: floats shortened, then the least used fields dropped until it fits the column."""
    st = {k: (float(f"{v:.5g}") if isinstance(v, float) else v) for k, v in (stats or {}).items()}
    for drop in (None, "window_from", "window_days", "t_start", "t_end", "close", "history_from", "z"):
        st.pop(drop, None)
        s = json.dumps({"tool": tool, "name": name, "stats": st or None}, default=str)
        if len(s) <= limit:
            return s
    return json.dumps({"tool": tool, "name": name})[:limit]


# --- context and budget ------------------------------------------------------------------------------------------------------------


@dataclass
class Budget:
    """Per-case limits the loop enforces; call_tool refuses once tools_max is used or the deadline passed."""

    steps_max: int = 10
    tools_max: int = 8
    seconds_max: float = 240.0
    tokens_max: int = 60_000
    steps: int = 0
    tools: int = 0
    tokens: int = 0
    started: float = field(default_factory=time.monotonic)
    http_start: int = 0

    def left(self) -> str:
        """'' while there is budget, else why not."""
        if self.steps >= self.steps_max:
            return f"step budget used ({self.steps_max})"
        if self.tools >= self.tools_max:
            return f"tool budget used ({self.tools_max})"
        if time.monotonic() - self.started > self.seconds_max:
            return f"wall time over {self.seconds_max:.0f} s"
        if self.tokens >= self.tokens_max:
            return f"token budget used ({self.tokens_max})"
        return ""

    def to_dict(self) -> dict[str, Any]:
        return {"steps_max": self.steps_max, "tools_max": self.tools_max, "seconds_max": self.seconds_max, "tokens_max": self.tokens_max,
                "steps": self.steps, "tools": self.tools, "tokens": self.tokens, "seconds": round(time.monotonic() - self.started, 1)}

    @classmethod
    def of(cls, d: dict[str, Any] | None, **defaults: Any) -> "Budget":
        d = d or {}
        b = cls(**{k: d.get(k, defaults.get(k, getattr(cls, k))) for k in ("steps_max", "tools_max", "seconds_max", "tokens_max")})
        b.steps, b.tools, b.tokens = int(d.get("steps") or 0), int(d.get("tools") or 0), int(d.get("tokens") or 0)
        b.started = time.monotonic() - float(d.get("seconds") or 0)
        return b


class Ctx:
    """What the tools read through: one Fetch (paced, retried; a research run may give it a disk cache) and one catalyst Resolver (each
    official calendar read once per run)."""

    def __init__(self, fetch: Any = None, *, now: datetime | None = None, settings: Any = None, hints: list[dict[str, Any]] | None = None) -> None:
        self.fetch = fetch or primary.Fetch()
        self.now = now or datetime.now(timezone.utc)
        self.settings = settings
        self.resolver = CAT.Resolver(self.fetch, now=self.now, hints=hints or [])
        self._series: dict[str, list[tuple[date, float]]] = {}
        self._tickers: tuple[dict[str, int], dict[int, str], dict[int, str]] | None = None

    # Hyperliquid candles through the same Fetch (POST, paced, cacheable in research runs)
    def candles(self, coin: str, interval: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        rows = self.fetch.post(HL_API, {"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": int(start.timestamp() * 1000),
                                                                          "endTime": int(end.timestamp() * 1000)}})
        out = []
        for k in rows or []:
            try:
                c = float(k["c"])
                out.append({"t": int(k["t"]), "T": int(k["T"]), "c": c, "o": float(k["o"]), "n": int(k.get("n") or 0),
                            "h": float(k.get("h") or c), "l": float(k.get("l") or c), "v": float(k.get("v") or 0)})
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def series(self, key: str) -> list[tuple[date, float]]:
        """A whole daily series by its Market Memory key (fred:<ID>, ecb:<ID>, bls:<ID>, cot:<code>:net, tsy:debt, px:<COIN>:close)."""
        if key not in self._series:
            if key.startswith("fred:"):
                pts = primary.fred(self.fetch, key[5:], key="")
            elif key == "tsy:debt":
                pts = primary.treasury_debt(self.fetch)
            elif key.startswith("px:"):
                from app.growth.collectors import XYZ_COIN

                coin = key[3:-6] if key.endswith(":close") else key[3:]
                coin = XYZ_COIN.get(coin, coin)
                rows = self.candles(coin, "1d", self.now - timedelta(days=4900), self.now)
                last_full = self.now.date()  # the UTC day still trading is not a close
                pts = [(datetime.fromtimestamp(r["t"] / 1000, tz=timezone.utc).date(), r["c"]) for r in rows if r["n"] > 0]
                pts = [(d, v) for d, v in pts if d < last_full]
            else:
                prefix, sid = key.split(":", 1)
                c = primary.COLLECTORS.get(prefix)
                if c is None:
                    raise ValueError(f"no collector for {key}")
                if hasattr(c, "available") and not c.available():
                    raise primary.FetchError(f"{prefix}: needs its free API key (not set)")
                pts = c.series(self.fetch, sid)
            self._series[key] = sorted(pts)
        return self._series[key]

    def photo(self, key: str, used: set[str]) -> tuple[Any, dict[str, Any]] | None:
        """The editor's next licensed photograph of a library subject (image, meta with licence and credit), or None. Runs in the scheduler's
        worker thread, which has no event loop of its own."""
        import asyncio

        from app.newsdesk import photography

        subject = photography.BY_KEY.get(key)
        return asyncio.run(photography.library_photo(subject, exclude=used)) if subject else None

    def tickers(self) -> tuple[dict[str, int], dict[int, str], dict[int, str]]:
        if self._tickers is None:
            self._tickers = primary._ticker_map(self.fetch)
        return self._tickers


CTX: dict[str, Ctx] = {}  # the default context (a scheduler pass sets it; call_tool(ctx=...) overrides)


def default_ctx() -> Ctx:
    if "default" not in CTX:
        CTX["default"] = Ctx()
    return CTX["default"]


# --- the tool table ------------------------------------------------------------------------------------------------------------------

_DAY = {"type": "string", "description": "ISO date YYYY-MM-DD"}
_TIME = {"type": "string", "description": "ISO time (UTC)"}


def _spec(name: str, description: str, props: dict[str, Any], required: list[str], source_key: str) -> dict[str, Any]:
    return {"name": name, "description": description, "parameters": {"type": "object", "properties": props, "required": required,
                                                                     "additionalProperties": False},
            "source_key": source_key}


SPECS: list[dict[str, Any]] = [
    _spec("fred.series", "A public-domain FRED series (Fed rates and dollar indexes, BLS prices and pay, EIA spot energy, BEA). E.g. DGS2 "
          "(2-year Treasury yield), DGS10, DCOILWTICO (WTI spot), DCOILBRENTEU, DHHNGSP (Henry Hub gas), DEXUSEU, DEXJPUS, DTWEXBGS (broad "
          "dollar), CPIAUCSL, UNRATE, FEDFUNDS.", {"series_id": {"type": "string"}, "start": _DAY, "end": _DAY}, ["series_id"], "fred"),
    _spec("ecb.fx", "The ECB's euro reference rate against one currency (daily, set about 14:10 CET).",
          {"currency": {"type": "string", "enum": list(ECB_FX)}, "start": _DAY, "end": _DAY}, ["currency"], "ecb"),
    _spec("ecb.rates", "The ECB's key policy rates (DFR deposit facility, MRR main refinancing, MLF marginal lending).",
          {"rate": {"type": "string", "enum": list(ECB_RATES)}, "start": _DAY, "end": _DAY}, ["rate"], "ecb"),
    _spec("bls.series", "A BLS CPI series (CUUR0000SA0 all items, CUUR0000SETB01 gasoline, CUUR0000SAH1 shelter, ...), monthly.",
          {"series_id": {"type": "string"}, "start": _DAY, "end": _DAY}, ["series_id"], "bls"),
    _spec("eia.series", "An EIA series (PET.RWTC.D WTI spot, PET.WCESTUS1.W crude inventories, NG.NW2_EPG0_SWO_R48_BCF.W gas storage). "
          "Needs the free EIA key; without it the result says so (use fred.series for spot prices).",
          {"series_id": {"type": "string"}, "start": _DAY, "end": _DAY}, ["series_id"], "eia"),
    _spec("cftc.cot", "CFTC Commitments of Traders: large speculators' net futures position (weekly). Codes: 088691 gold, 084691 silver, "
          "067651 WTI, 023651 natural gas, 099741 euro, 097741 yen, 133741 bitcoin.",
          {"market_code": {"type": "string"}, "start": _DAY, "end": _DAY}, ["market_code"], "cftc"),
    _spec("treasury.debt", "U.S. total public debt outstanding (Debt to the Penny, daily).", {"start": _DAY, "end": _DAY}, [], "treasury"),
    _spec("sec.filings", "A company's own 8-K (material items) and 6-K filings accepted between start and end (SEC EDGAR).",
          {"ticker": {"type": "string"}, "start": _TIME, "end": _TIME}, ["ticker", "start", "end"], "sec_edgar"),
    _spec("sec.companyfacts", "A company's reported XBRL facts for one concept (Revenues, NetIncomeLoss, ...), annual and quarterly.",
          {"ticker": {"type": "string"}, "concept": {"type": "string"}}, ["ticker", "concept"], "sec_edgar"),
    _spec("edgar.search", "EDGAR full-text search of 8-K/6-K filings naming a company or phrase between start and end (a partner's filing).",
          {"query": {"type": "string"}, "start": _TIME, "end": _TIME}, ["query", "start", "end"], "sec_edgar"),
    _spec("market_memory.candles", "Hyperliquid candles for a market (BTC, ETH, SOL, xyz:GOLD, xyz:SILVER, xyz:CL, xyz:SP500, xyz:NVDA, "
          "xyz:EUR...). Internal evidence: Hyperliquid is not yet confirmed for publication.",
          {"coin": {"type": "string"}, "interval": {"type": "string", "enum": ["15m", "1h", "4h", "1d"]}, "start": _TIME, "end": _TIME},
          ["coin", "interval", "start", "end"], "hyperliquid"),
    *[_spec(n, f"Official release calendar ({CAT.LABEL[c]}) between start and end, with each release's time.",
            {"start": _TIME, "end": _TIME}, ["start", "end"], CAL_SOURCE[c]) for n, c in CALENDARS.items()],
    _spec("calc.move_history", "Deterministic history check of one daily move: % change on the day, its size against the 90 days before "
          "(z), the last day with a move at least as big the same way, and the share of days in the last 10 years with a bigger move. "
          "Series keys: fred:<ID>, ecb:<ECB id>, px:<COIN>:close (Hyperliquid daily).",
          {"series": {"type": "string"}, "day": _DAY}, ["series", "day"], ""),
    _spec("calc.window_history", "Deterministic history check of an intraday Hyperliquid move: % change over the window ending at `end`, "
          "and the last time a move over the same window was at least as big the same way, in Hyperliquid's hourly history.",
          {"coin": {"type": "string"}, "end": _TIME, "hours": {"type": "integer", "minimum": 1, "maximum": 96}}, ["coin", "end", "hours"],
          "hyperliquid"),
    _spec("calc.related_moves", "Deterministic: how related daily series moved between the SAME two days as `series` did on `day`, and whether that "
          "is their usual relation (share of the last 250 shared moves in the same direction). Measured co-movement or divergence, never a cause. "
          "`related`: comma-separated series keys. `at`: a release time; a series not observed before AND after it is left out.",
          {"series": {"type": "string"}, "day": _DAY, "related": {"type": "string"}, "at": _TIME}, ["series", "day", "related"], ""),
    _spec("calc.related_windows", "Deterministic: the same check for Hyperliquid markets over the same hourly window as `coin`'s move ending at `end`. "
          "`related`: comma-separated coins.",
          {"coin": {"type": "string"}, "end": _TIME, "hours": {"type": "integer", "minimum": 1, "maximum": 96}, "related": {"type": "string"}},
          ["coin", "end", "hours", "related"], "hyperliquid"),
    _spec("calc.cross_move", "Deterministic: the same day's % change in another daily series (does a related market confirm the move?).",
          {"series": {"type": "string"}, "day": _DAY}, ["series", "day"], ""),
]
SPEC_BY_NAME = {s["name"]: s for s in SPECS}


def list_tools(use: str = "investigate", settings: Any = None) -> list[dict[str, Any]]:
    out = []
    for s in SPECS:
        sk = s["source_key"]
        out.append({**s, "licence_class": licence_class(sk, settings) if sk else "computed"})
    return out


def check_args(spec: dict[str, Any], args: Any) -> str:
    """'' when args fit the JSON Schema (the subset the specs use), else why not. A model's call is never run unchecked."""
    if not isinstance(args, dict):
        return "args must be an object"
    p = spec["parameters"]
    for k in p.get("required", []):
        if k not in args or args[k] in (None, ""):
            return f"missing {k}"
    for k, v in args.items():
        sch = p["properties"].get(k)
        if sch is None:
            return f"unknown argument {k}"
        t = sch.get("type")
        if t == "string" and not isinstance(v, str):
            return f"{k} must be a string"
        if t == "integer" and (not isinstance(v, int) or isinstance(v, bool)):
            return f"{k} must be an integer"
        if "enum" in sch and v not in sch["enum"]:
            return f"{k} must be one of {sch['enum']}"
        if t == "integer" and not (sch.get("minimum", -1e18) <= v <= sch.get("maximum", 1e18)):
            return f"{k} out of range"
        if isinstance(v, str) and len(v) > 200:
            return f"{k} too long"
        if sch is _DAY or sch is _TIME or sch.get("description", "").startswith("ISO"):
            try:
                _t(v) if "time" in sch.get("description", "") else _d(v)
            except ValueError:
                return f"{k} is not an ISO date/time"
    return ""


# --- results -----------------------------------------------------------------------------------------------------------------------


def _result(ok: bool, *, data: Any = None, rows: int = 0, source_key: str = "", url: str = "", recipe: Any = None, error: str = "",
            settings: Any = None) -> dict[str, Any]:
    return {"ok": ok, "data": data if data is not None else {}, "rows_count": rows, "source_key": source_key, "url": primary.redact(url),
            "fetched_at": datetime.now(timezone.utc).isoformat(), "licence_class": licence_class(source_key, settings) if source_key else "computed",
            "recipe": recipe or {}, "error": primary.redact(error)[:300]}


def _window(pts: list[tuple[date, float]], args: dict[str, Any], default_days: int = 120) -> list[tuple[date, float]]:
    end = _d(args["end"]) if args.get("end") else (pts[-1][0] if pts else date.today())
    start = _d(args["start"]) if args.get("start") else end - timedelta(days=default_days)
    return [(d, v) for d, v in pts if start <= d <= end]


def _series_result(key: str, pts: list[tuple[date, float]], args: dict[str, Any], source_key: str, url: str, settings: Any) -> dict[str, Any]:
    w = _window(pts, args)
    if not w:
        return _result(False, source_key=source_key, url=url, error=f"{key}: no observations in the window", settings=settings)
    rows = [[d.isoformat(), round(v, 6)] for d, v in w][-MAX_ROWS:]
    last_d, last_v = w[-1]
    data = {"series": key, "points": rows, "first": pts[0][0].isoformat(), "last": [last_d.isoformat(), last_v],
            "numbers": {"last": {"value": last_v, "date": last_d.isoformat(), "recipe": FC.recipe_for(key, last_d)}}}
    if len(w) >= 2:
        d0, v0 = w[-2]
        if v0:
            data["numbers"]["change_pct"] = {"value": (last_v / v0 - 1) * 100, "from": d0.isoformat(), "to": last_d.isoformat(),
                                             "recipe": FC.op("pct", FC.recipe_for(key, last_d), FC.recipe_for(key, d0))}
    return _result(True, data=data, rows=len(w), source_key=source_key, url=url, recipe=FC.recipe_for(key, last_d), settings=settings)


def _events_result(evs: list[dict[str, Any]], source_key: str, url: str, settings: Any) -> dict[str, Any]:
    rows = [{"at": e["at"].isoformat() if isinstance(e["at"], datetime) else str(e["at"]), "title": str(e.get("title") or "")[:200],
             "url": e.get("url") or "", "source": e.get("source") or "", "kind": e.get("cal") or "", "phrase": e.get("phrase") or ""}
            for e in sorted(evs, key=lambda e: e["at"])]
    return _result(True, data={"events": rows[-40:]}, rows=len(rows), source_key=source_key, url=url, settings=settings)


def _move_stats(pts: list[tuple[date, float]], day: date, years: int = 10) -> dict[str, Any]:
    days = [d for d, _ in pts]
    if day not in days:
        raise KeyError(f"no observation on {day}")
    i = days.index(day)
    if i < 1 or pts[i - 1][1] <= 0:
        raise KeyError("no previous observation")
    ch = (pts[i][1] / pts[i - 1][1] - 1) * 100
    rets = [(pts[j][0], (pts[j][1] / pts[j - 1][1] - 1) * 100) for j in range(1, i) if pts[j - 1][1] > 0]
    since = None
    for d, r in reversed(rets):
        if (r >= ch if ch > 0 else r <= ch):
            since = d
            break
    lo = day - timedelta(days=int(365.25 * years))
    window = [abs(r) for d, r in rets if d >= lo]
    share = 100.0 * sum(1 for r in window if r >= abs(ch)) / len(window) if window else None
    z = None
    prev = [r for _, r in rets][-90:]
    if len(prev) >= 30 and statistics.pstdev(prev) > 0:
        z = abs(ch) / statistics.pstdev(prev)
    return {"pct": ch, "z": z, "since": since.isoformat() if since else None, "share": share, "window_days": len(window),
            "window_from": (rets[0][0] if not window else next(d for d, r in rets if d >= lo)).isoformat() if rets else None,
            "prev_day": pts[i - 1][0].isoformat()}


def _source_of(key: str) -> str:
    from app.growth.memory import _default_source

    return _default_source(key)


# --- calling ------------------------------------------------------------------------------------------------------------------------


def call_tool(name: str, args: dict[str, Any], *, budget: Any = None, ctx: Ctx | None = None, settings: Any = None) -> dict[str, Any]:
    spec = SPEC_BY_NAME.get(name)
    if spec is None:
        return _result(False, error=f"unknown tool {name}")
    bad = check_args(spec, args)
    if bad:
        return _result(False, source_key=spec["source_key"], error=f"bad arguments: {bad}", settings=settings)
    if budget is not None and hasattr(budget, "left"):
        why = budget.left()
        if why:
            return _result(False, source_key=spec["source_key"], error=f"budget: {why}", settings=settings)
    ctx = ctx or default_ctx()
    settings = settings if settings is not None else ctx.settings
    sk = spec["source_key"]
    try:
        return _call(name, args, ctx, sk, settings)
    except Exception as e:  # noqa: BLE001 - a source down or a bad id: said in the result, never raised into the loop
        return _result(False, source_key=sk, error=f"{type(e).__name__}: {e}", settings=settings)


def _call(name: str, a: dict[str, Any], ctx: Ctx, sk: str, settings: Any) -> dict[str, Any]:
    if name == "fred.series":
        sid = a["series_id"].upper()
        if not src.fred_public_domain(sid):
            return _result(False, source_key="fred", error=f"FRED {sid} is not on the public-domain list (refused before any request)", settings=settings)
        key = f"fred:{sid}"
        return _series_result(key, ctx.series(key), a, _source_of(key), primary.FRED_CSV.format(sid=sid), settings)
    if name in ("ecb.fx", "ecb.rates"):
        sid = ECB_FX[a["currency"]] if name == "ecb.fx" else ECB_RATES[a["rate"]]
        key = f"ecb:{sid}"
        flow, k = sid.split(".", 1)
        from app.growth.official import ECB_API

        return _series_result(key, ctx.series(key), a, "ecb", ECB_API.format(flow=flow, key=k, start="1999-01-01"), settings)
    if name == "bls.series":
        key = f"bls:{a['series_id']}"
        return _series_result(key, ctx.series(key), dict(a, start=a.get("start") or "2015-01-01"), "bls", "https://api.bls.gov/publicAPI/", settings)
    if name == "eia.series":
        key = f"eia:{a['series_id']}"
        return _series_result(key, ctx.series(key), a, "eia", "https://api.eia.gov/v2/seriesid/", settings)
    if name == "cftc.cot":
        key = f"cot:{a['market_code']}:net"
        return _series_result(key, ctx.series(key), dict(a, start=a.get("start") or "2024-01-01"), "cftc", "https://publicreporting.cftc.gov/", settings)
    if name == "treasury.debt":
        return _series_result("tsy:debt", ctx.series("tsy:debt"), a, "treasury", primary.TSY + "/v2/accounting/od/debt_to_penny", settings)
    if name in CALENDARS:
        cal = CALENDARS[name]
        start, end = _t(a["start"]), _t(a["end"])
        got = ctx.resolver.calendar(cal, start, end)
        if got is None:
            return _result(False, source_key=sk, error=f"{CAT.LABEL[cal]} could not be read: {ctx.resolver.unavailable.get(cal, '')}", settings=settings)
        evs = [e for e in got if start - timedelta(days=1) <= e["at"] <= end + timedelta(days=1)]
        return _events_result(evs, sk, {"fed": CAT.FED_RSS, "ecb": CAT.ECB_RSS}.get(cal, ""), settings)
    if name == "sec.filings":
        tick = a["ticker"].upper().split(":")[-1]
        t2c, _, names = ctx.tickers()
        cik = t2c.get(tick)
        if not cik:
            return _result(False, source_key="sec_edgar", error=f"no SEC registrant for ticker {tick}", settings=settings)
        evs = ctx.resolver.filings(cik, _t(a["start"]), _t(a["end"]), names.get(cik, tick))
        return _events_result(evs, "sec_edgar", CAT.SEC_SUBMISSIONS.format(cik=cik), settings)
    if name == "edgar.search":
        evs = ctx.resolver.full_text((a["query"],), _t(a["start"]), _t(a["end"]))
        return _events_result(evs, "sec_edgar", "https://efts.sec.gov/LATEST/search-index", settings)
    if name == "sec.companyfacts":
        tick = a["ticker"].upper().split(":")[-1]
        cik = ctx.tickers()[0].get(tick)
        if not cik:
            return _result(False, source_key="sec_edgar", error=f"no SEC registrant for ticker {tick}", settings=settings)
        fx = ctx.fetch.json(primary.SEC_FACTS.format(cik=cik))
        rep = primary.reported(fx, (a["concept"],))
        rows = [{"start": str(s), "end": str(e), "value": v} for s, e, v, *_ in (rep.get("annual") or [])][-8:]
        return _result(True, data={"annual": rows}, rows=len(rows), source_key="sec_edgar", url=primary.SEC_FACTS.format(cik=cik), settings=settings)
    if name == "market_memory.candles":
        rows = ctx.candles(a["coin"], a["interval"], _t(a["start"]), _t(a["end"]))
        good = [r for r in rows if r["n"] > 0]
        pts = [[datetime.fromtimestamp(r["t"] / 1000, tz=timezone.utc).isoformat(), r["c"]] for r in good]
        data: dict[str, Any] = {"coin": a["coin"], "interval": a["interval"], "candles": pts[-MAX_ROWS:]}
        if len(pts) >= 2 and pts[0][1]:
            rec = FC.op("pct", FC.hl_px(a["coin"], a["interval"], good[-1]["t"]), FC.hl_px(a["coin"], a["interval"], good[0]["t"]))
            data["numbers"] = {"change_pct": {"value": (pts[-1][1] / pts[0][1] - 1) * 100, "from": pts[0][0], "to": pts[-1][0], "recipe": rec}}
        return _result(True, data=data, rows=len(pts), source_key="hyperliquid", url=HL_API, settings=settings)
    if name in ("calc.move_history", "calc.cross_move"):
        key, day = a["series"], _d(a["day"])
        pts = ctx.series(key)
        st = _move_stats(pts, day)
        d0 = st["prev_day"]
        nums: dict[str, Any] = {"pct": {"value": st["pct"], "recipe": FC.op("pct", FC.recipe_for(key, day), FC.recipe_for(key, d0))},
                                "level": {"value": dict(pts)[day], "recipe": FC.recipe_for(key, day)}}
        if name == "calc.move_history":
            if st["z"] is not None:
                nums["z"] = {"value": st["z"], "recipe": FC.move_z(key, day)}
            if st["share"] is not None and st["window_days"] >= 250:
                nums["share"] = {"value": st["share"], "recipe": FC.move_share(key, day, 10)}
        return _result(True, data={"series": key, "day": day.isoformat(), "stats": st, "numbers": nums, "source": _source_of(key)}, rows=len(pts),
                       source_key=_source_of(key), recipe=nums["pct"]["recipe"], settings=settings)
    if name == "calc.window_history":
        coin, end, hours = a["coin"], _t(a["end"]), int(a["hours"])
        rows = [r for r in ctx.candles(coin, "1h", end - timedelta(days=200), end + timedelta(hours=1)) if r["n"] > 0]
        st = window_stats(rows, end, hours)
        if st is None:
            return _result(False, source_key="hyperliquid", error=f"{coin}: no hourly candles around {end.isoformat()}", settings=settings)
        nums = {"pct": {"value": st["pct"], "recipe": FC.op("pct", FC.hl_px(coin, "1h", st["t_end"]), FC.hl_px(coin, "1h", st["t_start"]))},
                "price": {"value": st["close"], "recipe": FC.hl_px(coin, "1h", st["t_end"])}}
        return _result(True, data={"coin": coin, "stats": st, "numbers": nums}, rows=len(rows), source_key="hyperliquid", url=HL_API,
                       recipe=nums["pct"]["recipe"], settings=settings)
    if name == "calc.related_moves":
        return _related_moves(a, ctx, settings)
    if name == "calc.related_windows":
        return _related_windows(a, ctx, settings)
    raise ValueError(f"tool {name} has no implementation")


# --- related markets over the same window (CONNECT) --------------------------------------------------------------------------------------

RELATED_N = 250  # shared past moves the usual relation is measured on
RELATED_MIN = {"d": 100, "h": 30}  # fewer than this: no stated relation
LINKED = 65.0  # % of shared moves in the same direction: the two usually move together (<= 35: opposite ways)
QUIET = 0.5  # a move smaller than half its own usual size is not a move
MAX_RELATED = 4


def relation(main: float, other: float, past: list[tuple[float, float]], floor: int) -> dict[str, Any]:
    """How `other`'s move relates to `main`'s, judged only by their own past moves (pairs of % changes over earlier windows, newest last):
      together / opposite   linked, and this time too            diverged   linked, and this time not
      unlinked              no stable link (or too little shared history to say)          quiet   it barely moved, for it
      main_quiet  it moved while the market in question barely did (there is no move to relate it to)"""
    used = [(a, b) for a, b in past if a != 0 and b != 0]
    if len(past) < floor or not used:
        return {"rel": "unlinked", "n": len(used)}
    share = 100.0 * sum(1 for a, b in used if (a > 0) == (b > 0)) / len(used)
    out: dict[str, Any] = {"same": share, "n": len(used)}
    sd = [statistics.pstdev([p[i] for p in past[-90:]]) for i in (0, 1)]
    if min(sd) <= 0 or abs(other) / sd[1] < QUIET:
        return {**out, "rel": "quiet"}
    if abs(main) / sd[0] < QUIET:
        return {**out, "rel": "main_quiet"}
    same_way = (main > 0) == (other > 0)
    if 100 - LINKED < share < LINKED:
        return {**out, "rel": "unlinked"}
    usual_same = share >= LINKED
    return {**out, "rel": ("together" if usual_same else "opposite") if same_way == usual_same else "diverged"}


def _keys(s: str, main: str) -> list[str]:
    return list(dict.fromkeys(x.strip() for x in s.split(",") if x.strip() and x.strip() != main))[:MAX_RELATED]


def _usable(key: str, source: str) -> str:
    """'' when the engine may draft from this series, else why not: the licence gate, before any read."""
    if key.startswith("fred:") and not src.fred_public_domain(key[5:]):
        return "not a public-domain FRED series"
    return "" if src.commercial_ok(source) else f"{source}: terms not cleared"


def _related_moves(a: dict[str, Any], ctx: Ctx, settings: Any) -> dict[str, Any]:
    from app.growth.detectors import market as M

    key, day = a["series"], _d(a["day"])
    at = _t(a["at"]) if a.get("at") else None
    pts = ctx.series(key)
    vals = dict(pts)
    d0 = _d(_move_stats(pts, day)["prev_day"])
    days = [d for d, _ in pts if d <= d0]
    items, skipped = [], []
    for k in _keys(a["related"], key):
        sk = _source_of(k)
        why = _usable(k, sk)
        if not why and at and not (M.observed(k, d0) < at <= M.observed(k, day)):
            why = "its two observations do not span the release"
        if not why:
            try:
                o = dict(ctx.series(k))
                why = "" if o.get(day) and o.get(d0) else f"no observation on both {d0} and {day}"
            except Exception as e:  # noqa: BLE001 - one source down: the others still count
                why = primary.redact(f"{type(e).__name__}: {e}")[:120]
        if why:
            skipped.append({"series": k, "why": why})
            continue
        past = [((vals[y] / vals[x] - 1) * 100, (o[y] / o[x] - 1) * 100) for x, y in zip(days, days[1:]) if o.get(x) and o.get(y) and vals[x]][-RELATED_N:]
        pct = (o[day] / o[d0] - 1) * 100
        r = relation((vals[day] / vals[d0] - 1) * 100, pct, past, RELATED_MIN["d"])
        r1, r0 = FC.recipe_for(k, day), FC.recipe_for(k, d0)
        nums: dict[str, Any] = ({"bp": {"value": (o[day] - o[d0]) * 100, "recipe": FC.op("sub", r1, r0, k=100)}} if k.startswith("fred:DGS") else
                                {"pct": {"value": pct, "recipe": FC.op("pct", r1, r0)}})
        if r.get("same") is not None:
            nums["same"] = {"value": r["same"], "recipe": FC.move_same(key, k, d0, RELATED_N)}
        items.append({"series": k, "source": sk, "licence_class": licence_class(sk, settings), "numbers": nums,
                      "stats": {"rel": r["rel"], "n": r["n"], "prev_day": d0.isoformat(), "day": day.isoformat(), "w": "d"}})
    return _related_result(items, skipped, key, settings)


def _related_windows(a: dict[str, Any], ctx: Ctx, settings: Any) -> dict[str, Any]:
    coin, end, hours = a["coin"], _t(a["end"]), int(a["hours"])
    why = _usable(coin, "hyperliquid")
    if why:
        return _result(False, source_key="hyperliquid", error=why, settings=settings)

    def closes(c: str) -> tuple[list[dict[str, Any]], dict[int, float]]:
        rows = [r for r in ctx.candles(c, "1h", end - timedelta(days=200), end + timedelta(hours=1)) if r["n"] > 0]
        return rows, {r["t"]: r["c"] for r in rows}
    rows, m = closes(coin)
    st = window_stats(rows, end, hours)
    if st is None:
        return _result(False, source_key="hyperliquid", error=f"{coin}: no hourly candles around {end.isoformat()}", settings=settings)
    t1, t0, step = st["t_end"], st["t_start"], hours * 3_600_000
    n_ = min(RELATED_N, 195 * 24 // hours)
    items, skipped = [], []
    for c in _keys(a["related"], coin):
        try:
            _, o = closes(c)
        except Exception as e:  # noqa: BLE001
            skipped.append({"series": c, "why": primary.redact(f"{type(e).__name__}: {e}")[:120]})
            continue
        if not (o.get(t1) and o.get(t0)):
            skipped.append({"series": c, "why": "did not trade at both ends of the window"})
            continue
        past = [((m[e] / m[e - step] - 1) * 100, (o[e] / o[e - step] - 1) * 100) for e in (t0 - i * step for i in range(n_))
                if all(x in s for s in (m, o) for x in (e, e - step))][::-1]
        pct = (o[t1] / o[t0] - 1) * 100
        r = relation(st["pct"], pct, past, RELATED_MIN["h"])
        nums = {"pct": {"value": pct, "recipe": FC.op("pct", FC.hl_px(c, "1h", t1), FC.hl_px(c, "1h", t0))}}
        if r.get("same") is not None:
            nums["same"] = {"value": r["same"], "recipe": FC.win_same(coin, c, t0, hours, n_)}
        items.append({"series": c, "source": "hyperliquid", "licence_class": licence_class("hyperliquid", settings), "numbers": nums,
                      "stats": {"rel": r["rel"], "n": r["n"], "t_start": t0, "t_end": t1, "w": "h"}})
    return _related_result(items, skipped, coin, settings)


def _related_result(items: list[dict[str, Any]], skipped: list[dict[str, str]], key: str, settings: Any) -> dict[str, Any]:
    if not items:
        return _result(False, error="no related market could be read over the same window: " + "; ".join(f"{s['series']} ({s['why']})" for s in skipped),
                       settings=settings)
    return _result(True, data={"series": key, "related": items, "skipped": skipped}, rows=len(items), settings=settings)


def window_stats(rows: list[dict[str, Any]], end: datetime, hours: int) -> dict[str, Any] | None:
    """The % change over `hours` hourly candles ending with the candle that opened at or before `end`, and the last earlier time the same
    window moved at least as much the same way (in the hourly history given: Hyperliquid keeps about 5,000 candles)."""
    ts = [r["t"] for r in rows]
    t_end_ms = int(end.timestamp() * 1000)
    idx = max((i for i, t in enumerate(ts) if t <= t_end_ms), default=None)
    if idx is None or idx - hours < 0:
        return None
    c1, c0 = rows[idx]["c"], rows[idx - hours]["c"]
    if c0 <= 0:
        return None
    pct = (c1 / c0 - 1) * 100
    since = None
    for j in range(idx - 1, hours - 1, -1):
        if rows[j - hours]["c"] <= 0:
            continue
        r = (rows[j]["c"] / rows[j - hours]["c"] - 1) * 100
        if (r >= pct if pct > 0 else r <= pct):
            since = datetime.fromtimestamp(rows[j]["t"] / 1000, tz=timezone.utc).isoformat()
            break
    return {"pct": pct, "close": c1, "t_end": rows[idx]["t"], "t_start": rows[idx - hours]["t"], "since": since,
            "history_from": datetime.fromtimestamp(rows[0]["t"] / 1000, tz=timezone.utc).isoformat()}


# --- the backend switch (app.datasources.tools when it exists) ---------------------------------------------------------------------


WANTS_CTX = True  # run_case passes its Ctx (one Fetch, one Resolver per run) to this module's call_tool


class Combined:
    """The real Data Sources layer (app.datasources.tools, owner/feat/intel-ds) plus this adapter, behind the same two functions.

    Routing: a tool this adapter implements runs HERE (its results carry the factcheck recipes the verifier recomputes and the release
    calendars and history calculators the catalyst rule needs); every other tool (world_bank.series, oecd.series, ecb.series,
    treasury.avg_rate, treasury.mts_outlays, market_memory.funding / open_interest, ...) runs in the real layer, whose answers are kept
    as context evidence: a number without a recipe never reaches a draft."""

    WANTS_CTX = True

    def __init__(self, ds: Any) -> None:
        self.ds = ds

    def list_tools(self, use: str = "investigate", settings: Any = None, db: Any = None) -> list[dict[str, Any]]:
        mine = list_tools(use, settings)
        names = {t["name"] for t in mine}
        try:
            theirs = [dict(t) for t in self.ds.list_tools(use=use, db=db, settings=settings) if t["name"] not in names]
        except Exception:  # noqa: BLE001 - the real layer failing leaves the adapter's tools
            theirs = []
        return mine + theirs

    def call_tool(self, name: str, args: dict[str, Any], *, budget: Any = None, ctx: Ctx | None = None, settings: Any = None) -> dict[str, Any]:
        if name in SPEC_BY_NAME:
            return call_tool(name, args, budget=budget, ctx=ctx, settings=settings)
        left = None
        if isinstance(budget, Budget):  # the real layer counts its own calls; give it what this case has left
            left = {"max_calls": max(0, budget.tools_max - budget.tools)}
        try:
            res = dict(self.ds.call_tool(name, args, budget=left, settings=settings, fetch=getattr(ctx, "fetch", None)))
        except Exception as e:  # noqa: BLE001 - the contract says it never raises; be safe anyway
            return _result(False, error=f"{type(e).__name__}: {e}"[:300])
        if isinstance(res.get("data"), dict):
            res["data"] = {k: v for k, v in res["data"].items() if k != "numbers"}  # no recipe-less numbers into drafts
        return res


def backend() -> Any:
    """The Data Sources layer combined with this adapter when it is installed (owner/feat/intel-ds), else this adapter alone. Same two
    functions either way (list_tools, call_tool), so the real module drops in at integration without changing the loop."""
    try:
        from app.datasources import tools as ds  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001 - not merged yet
        import sys

        return sys.modules[__name__]
    return Combined(ds)


