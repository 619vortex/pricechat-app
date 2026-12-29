"""Primary-source collectors for the originals discovery (owner, 2026-12-17: "a continuous discovery process using primary financial data,
historical comparisons, SEC filings, market relationships and unusual observations").

Every source here is a U.S. Government publication (public domain, 17 U.S.C. 105) read from its official, keyless endpoint:
- FRED's fredgraph.csv for the public-domain series in sources.FRED_PUBLIC_DOMAIN only (BLS prices and pay, EIA energy, Fed rates, BEA),
  stored daily/monthly in mm_series as fred:<ID> (a series FRED carries for a private owner is refused, never fetched);
- U.S. Treasury Fiscal Data: Debt to the Penny (tsy:debt, daily since 1993) and Average Interest Rates on marketable debt (tsy:rate_mkt);
- SEC EDGAR (data.sec.gov / www.sec.gov): XBRL frames (one concept across every filer for a period), companyfacts (one company's full
  reported history), 13F-HR information tables (institutional holdings) and the quarterly Form 3/4/5 data sets (insider transactions).
  Filings are cross-sectional, so they are not stored as daily series: load_filings() returns a Filings snapshot the detectors read.

Fair access: at most 5 requests a second to sec.gov (SEC allows 10) with a User-Agent that names Price Chat (radar.catalysts.SEC_UA), retries
with back-off. Nothing here publishes anything. Collectors are pure I/O: no detector logic.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from app.growth import sources

log = logging.getLogger(__name__)

SEC_UA = "PriceChatNewsDesk/1.0 (+https://pricechat.live)"  # the default of settings.sec_user_agent (SEC_USER_AGENT); radar.catalysts.sec_ua reads the same
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}"
FRED_API = "https://api.stlouisfed.org/fred/series/observations?series_id={sid}&file_type=json&api_key={key}"
_SECRET = re.compile(r"((?:api_key|api-key|registrationkey|apikey|key|token|access_token|auth|secret|password)=)[^&\s]+", re.I)


def sec_ua(settings: Any = None) -> str:
    """The User-Agent for sec.gov (settings.sec_user_agent, env SEC_USER_AGENT; SEC fair access asks for a company name and a contact)."""
    try:
        if settings is None:
            from app.config.settings import get_settings

            settings = get_settings()
        return str(getattr(settings, "sec_user_agent", "") or SEC_UA)
    except Exception:  # noqa: BLE001 - settings unreadable (a bare research run): the default
        return SEC_UA


# settings attribute -> the source whose key it is (a key saved in Admin › Data Sources › Auth wins over the .env / Railway variable)
SECRET_SOURCE = {"eia_api_key": "eia", "bls_api_key": "bls", "fred_api_key": "fred"}


def secret(name: str, settings: Any = None) -> str:
    """A free API key (eia_api_key / bls_api_key / fred_api_key): the one saved in Admin › Data Sources (credential store, "ds.<source>.
    api_key") first, else settings (.env / Railway); "" when unset. Never logged."""
    if name in SECRET_SOURCE:
        try:
            from app.security import credentials

            v = credentials.ds_resolve(SECRET_SOURCE[name], "api_key", settings)
            if v:
                return v
        except Exception:  # noqa: BLE001 - no store readable: settings below
            pass
    try:
        if settings is None:
            from app.config.settings import get_settings

            settings = get_settings()
        v = getattr(settings, name, None)
    except Exception:  # noqa: BLE001
        return ""
    if v is None:
        return ""
    return str(v.get_secret_value() if hasattr(v, "get_secret_value") else v)


def redact(text: str) -> str:
    """A URL or an error message with every key value replaced (keys never reach a log, a report or a stored fact-check)."""
    return _SECRET.sub(r"\1***", str(text))
TSY = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"
SEC_FRAMES = "https://data.sec.gov/api/xbrl/frames/{tax}/{concept}/{unit}/{period}.json"
SEC_FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
SEC_ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/"
FORM345 = "https://www.sec.gov/files/datastandardsinnovation/data/insider-transactions-data-sets/{q}_form345.zip"

# What the discovery reads by default (all public domain; see sources.FRED_PUBLIC_DOMAIN)
EVERYDAY = {  # BLS average retail prices, U.S. city average
    "APU0000708111": ("a dozen eggs", "eggs"), "APU0000717311": ("a pound of coffee", "coffee"), "APU0000703112": ("a pound of ground beef", "ground beef"),
    "APU000074714": ("a gallon of gasoline", "gasoline"), "APU0000702111": ("a loaf of white bread", "white bread"),
    "APU0000709112": ("a gallon of milk", "milk"), "APU0000FF1101": ("a pound of chicken breast", "chicken breast"),
    "APU0000711211": ("a pound of bananas", "bananas"), "APU000072610": ("a kilowatt-hour of electricity", "electricity"),
    "APU0000712311": ("a pound of tomatoes", "tomatoes"), "APU0000701111": ("a pound of flour", "flour"),
}
PAY = "CES0500000003"  # average hourly earnings, all private employees (BLS, since 2006)
MACRO = ("CPIAUCSL", "UNRATE", "FEDMINNFRWG", "DGS10", "DGS2", "DGS3MO", "FEDFUNDS", "DCOILWTICO", "GASREGW", "A091RC1Q027SBEA", "FDEFX",
         "PSAVERT", "M2SL", "DHHNGSP",
         # the market-anomaly lane (growth.detectors.market): EIA Brent spot, the 30-year yield, the Fed's target range, Fed H.10 dollar rates
         "DCOILBRENTEU", "DGS30", "DFEDTARU", "DEXUSEU", "DEXJPUS", "DTWEXBGS")
DEFAULT_FRED = tuple(EVERYDAY) + (PAY,) + MACRO

# Companies a broad audience knows (ticker -> CIK resolved from the SEC's own ticker file at load time)
WATCHLIST = ("NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "NFLX", "COST", "WMT", "JPM", "LLY", "PLTR", "AMD", "MSTR",
             "COIN", "ORCL", "V", "MA", "UBER", "DIS", "NKE", "SBUX", "MCD", "KO", "INTC", "BA")
MANAGERS = {1067983: "Berkshire Hathaway", 1336528: "Pershing Square", 1649339: "Scion Asset Management", 1536411: "Duquesne Family Office",
            1656456: "Appaloosa", 1350694: "Bridgewater Associates"}
REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax")
NET_INCOME = ("NetIncomeLoss",)
RND = ("ResearchAndDevelopmentExpense", "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost")
BUYBACKS = ("PaymentsForRepurchaseOfCommonStock",)
OP_INCOME = ("OperatingIncomeLoss",)
METRICS = {"revenue": REVENUE, "net_income": NET_INCOME, "rnd": RND, "buybacks": BUYBACKS, "op_income": OP_INCOME}
MTS5 = "/v1/accounting/mts/mts_table_5"  # Monthly Treasury Statement, outlays by agency (fiscal year to date)
FRAMES = (("PaymentsForRepurchaseOfCommonStock", "USD"), ("Revenues", "USD"), ("RevenueFromContractWithCustomerExcludingAssessedTax", "USD"),
          ("NetIncomeLoss", "USD"), ("ResearchAndDevelopmentExpense", "USD"))


class FetchError(Exception):
    pass


class Fetch:
    """GET with a per-host pace, retries and (for local research runs) an optional on-disk cache keyed by the URL.

    Every response (and every network failure) is reported to `on_result` (default: app.datasources.health.note_url), which attributes it
    to its data source by host: success, status, latency and 429s become that source's health in Admin › Data Sources. A cache hit is not
    a request and is not reported. `headers` adds request headers (a source's API key header); they are never logged."""

    def __init__(self, cache_dir: str | Path | None = None, per_second: float = 5.0, client: Any = None,
                 sleep: Callable[[float], None] = time.sleep, timeout: float = 120.0, ua: str = "",
                 on_result: Callable[..., None] | None = None) -> None:
        self.cache = Path(cache_dir) if cache_dir else None
        self.ua = ua or sec_ua()  # a research run passes a generic one (no personal data, ever)
        self.gap = 1.0 / per_second
        self.sleep = sleep
        self.timeout = timeout
        self._client = client
        self._last: dict[str, float] = {}
        self.calls = 0
        self.on_result = on_result

    def _http(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.Client(follow_redirects=True, timeout=self.timeout)
        return self._client

    def _report(self, url: str, *, ok: bool, status: int | None, ms: float | None, error: str = "", headers: Any = None) -> None:
        try:
            if self.on_result is not None:
                self.on_result(url, ok=ok, status=status, ms=ms, error=error, headers=headers)
                return
            from app.datasources import health

            health.note_url(url, ok=ok, status=status, ms=ms, error=error, headers=headers)
        except Exception:  # noqa: BLE001 - health accounting never breaks a fetch
            log.debug("health hook failed for %s", redact(url))

    def _send(self, url: str, send: Callable[[], Any]) -> bytes:
        host = url.split("/")[2]
        last_err: Exception | None = None
        for attempt in range(4):
            wait = self.gap - (time.monotonic() - self._last.get(host, 0.0))
            if wait > 0:
                self.sleep(wait)
            self._last[host] = time.monotonic()
            t0 = time.monotonic()
            try:
                r = send()
                self.calls += 1
            except Exception as e:  # noqa: BLE001 - network: retried
                last_err = e
                self._report(url, ok=False, status=None, ms=(time.monotonic() - t0) * 1000, error=f"{type(e).__name__}: {e}")
                self.sleep(2.0 * (attempt + 1))
                continue
            ms = (time.monotonic() - t0) * 1000
            if r.status_code == 200:
                self._report(url, ok=True, status=200, ms=ms)
                return r.content
            self._report(url, ok=False, status=r.status_code, ms=ms, error=f"HTTP {r.status_code}", headers=getattr(r, "headers", None))
            if r.status_code in (429, 500, 502, 503, 504):
                last_err = FetchError(f"HTTP {r.status_code}")
                self.sleep(3.0 * (attempt + 1))
                continue
            raise FetchError(f"HTTP {r.status_code} for {redact(url)}")
        raise FetchError(f"{redact(url)}: {redact(str(last_err))}")

    def bytes(self, url: str, headers: dict[str, str] | None = None) -> bytes:
        if self.cache is not None:
            p = self.cache / hashlib.sha1(url.encode()).hexdigest()
            if p.exists():
                return p.read_bytes()
        hdrs = {"User-Agent": self.ua, "Accept-Encoding": "gzip, deflate", **(headers or {})}
        content = self._send(url, lambda: self._http().get(url, headers=hdrs))
        if self.cache is not None:
            self.cache.mkdir(parents=True, exist_ok=True)
            (self.cache / hashlib.sha1(url.encode()).hexdigest()).write_bytes(content)
        return content

    def text(self, url: str, headers: dict[str, str] | None = None) -> str:
        return (self.bytes(url, headers) if headers else self.bytes(url)).decode("utf-8", "replace")

    def json(self, url: str, headers: dict[str, str] | None = None) -> Any:
        return json.loads(self.bytes(url, headers) if headers else self.bytes(url))

    def post(self, url: str, body: dict[str, Any]) -> Any:
        """POST a JSON body, JSON back (the BLS API). Same pace and retries; cached by URL + body for research runs."""
        payload = json.dumps(body, sort_keys=True)
        ck = hashlib.sha1((url + "\n" + payload).encode()).hexdigest()
        if self.cache is not None and (self.cache / ck).exists():
            return json.loads((self.cache / ck).read_bytes())
        content = self._send(url, lambda: self._http().post(url, content=payload, headers={"User-Agent": self.ua, "Content-Type": "application/json"}))
        if self.cache is not None:
            self.cache.mkdir(parents=True, exist_ok=True)
            (self.cache / ck).write_bytes(content)
        return json.loads(content)


# --- time series (stored in mm_series) ---------------------------------------------------------------------------------------------


def fred(fetch: Fetch, sid: str, key: str | None = None) -> list[tuple[date, float]]:
    """One public-domain FRED series as (date, value). A series not in sources.FRED_PUBLIC_DOMAIN (or in FRED_PROHIBITED) is refused before
    any request. With settings.fred_api_key (FRED_API_KEY) it reads the FRED API; without, the keyless fredgraph.csv."""
    if not sources.fred_public_domain(sid):
        raise FetchError(f"FRED series {sid} is not on the public-domain list")
    key = secret("fred_api_key") if key is None else key
    out = []
    if key:
        try:
            for o in (fetch.json(FRED_API.format(sid=sid, key=key)).get("observations") or []):
                try:
                    out.append((date.fromisoformat(o["date"]), float(o["value"])))
                except (KeyError, ValueError):
                    continue  # "." = no value that day
            return out
        except Exception as e:  # noqa: BLE001 - the API refused: the keyless CSV (the key never appears in the message)
            log.warning("FRED API %s: %s; falling back to fredgraph.csv", sid, redact(str(e)))
            out = []
    for row in csv.reader(io.StringIO(fetch.text(FRED_CSV.format(sid=sid)))):
        if len(row) < 2 or row[0].startswith("observation") or row[0] == "DATE":
            continue
        try:
            out.append((date.fromisoformat(row[0]), float(row[1])))
        except ValueError:
            continue  # "." = no value that day
    return out


def _tsy_pages(fetch: Fetch, path: str, fields: str, filt: str = "", size: int = 10000) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        url = f"{TSY}{path}?fields={fields}&sort=record_date&page[size]={size}&page[number]={page}" + (f"&filter={filt}" if filt else "")
        d = fetch.json(url)
        rows += d.get("data") or []
        total = int((d.get("meta") or {}).get("total-pages") or 1)
        if page >= total:
            return rows
        page += 1


def treasury_debt(fetch: Fetch) -> list[tuple[date, float]]:
    """Total public debt outstanding, dollars, each business day (Debt to the Penny)."""
    rows = _tsy_pages(fetch, "/v2/accounting/od/debt_to_penny", "record_date,tot_pub_debt_out_amt")
    return [(date.fromisoformat(r["record_date"]), float(r["tot_pub_debt_out_amt"])) for r in rows if r.get("tot_pub_debt_out_amt") not in (None, "null")]


def treasury_avg_rate(fetch: Fetch) -> list[tuple[date, float]]:
    """Average interest rate on the Treasury's marketable debt (percent), monthly."""
    rows = _tsy_pages(fetch, "/v2/accounting/od/avg_interest_rates", "record_date,security_type_desc,security_desc,avg_interest_rate_amt",
                      "security_desc:eq:Total Marketable")
    return [(date.fromisoformat(r["record_date"]), float(r["avg_interest_rate_amt"])) for r in rows if r.get("avg_interest_rate_amt") not in (None, "null")]


class Collector:
    """One more primary time-series source in a few lines (ECB, World Bank, OECD...): subclass, set `source` (its growth.sources registry
    name, which decides attribution and the licence gate) and `prefix` (its mm_series key prefix, e.g. "ecb"), implement points(), then
    register(). Keys, if a source ever needs one, come from settings under the existing <SOURCE>_API_KEY naming; never hard-coded.
    A collector only COLLECTS: whether a post may use it is the licence gate's decision (sources.rights_missing), never the collector's."""

    source = ""
    prefix = ""

    def points(self, fetch: Fetch) -> dict[str, list[tuple[date, float]]]:  # pragma: no cover - interface
        """{"<prefix>:<series id>": [(date, value), ...]} oldest first."""
        raise NotImplementedError


COLLECTORS: dict[str, Collector] = {}


def register(c: Collector) -> Collector:
    assert c.source and c.prefix, "a collector needs its registry source and its series prefix"
    COLLECTORS[c.prefix] = c
    return c


def series_points(fetch: Fetch, fred_ids: tuple[str, ...] = DEFAULT_FRED, report: dict[str, Any] | None = None) -> dict[str, list[tuple[date, float]]]:
    """Every series the discovery reads, keyed as in mm_series (fred:<ID>, tsy:debt, tsy:rate_mkt). One failing series never stops the rest."""
    rep = report if report is not None else {}
    out: dict[str, list[tuple[date, float]]] = {}
    for sid in fred_ids:
        try:
            out[f"fred:{sid}"] = fred(fetch, sid)
        except Exception as e:  # noqa: BLE001
            rep.setdefault("errors", []).append(f"fred {sid}: {e}")
    for key, fn in (("tsy:debt", treasury_debt), ("tsy:rate_mkt", treasury_avg_rate)):
        try:
            out[key] = fn(fetch)
        except Exception as e:  # noqa: BLE001
            rep.setdefault("errors", []).append(f"{key}: {e}")
    for prefix, c in COLLECTORS.items():
        if not sources.may_collect(c.source):
            rep.setdefault("errors", []).append(f"{prefix}: source {c.source} may not be collected")
            continue
        try:
            got = c.points(fetch)
            out.update({k: v for k, v in got.items() if k.startswith(prefix + ":")})
        except Exception as e:  # noqa: BLE001
            rep.setdefault("errors", []).append(f"{prefix}: {e}")
    return out


def collect_series(db: Any, fetch: Fetch | None = None, fred_ids: tuple[str, ...] = DEFAULT_FRED) -> dict[str, Any]:
    """Store the series in mm_series (idempotent upserts; the latest fetch wins)."""
    from app.growth import store
    from app.growth.memory import _default_source

    fetch = fetch or Fetch()
    rep: dict[str, Any] = {"written": {}, "errors": []}
    for key, pts in series_points(fetch, fred_ids, rep).items():
        rep["written"][key] = store.upsert(db, key, pts, _default_source(key))
    rep["http_calls"] = fetch.calls
    from app.datasources import health

    health.flush_quietly(db)  # every request above is now in its source's health (Admin › Data Sources)
    return rep


# --- filings (a snapshot, read by the filings detectors) ---------------------------------------------------------------------------


@dataclass
class Filings:
    as_of: date
    names: dict[int, str] = field(default_factory=dict)  # cik -> company name
    tickers: dict[int, str] = field(default_factory=dict)  # cik -> ticker
    frames: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # "Concept/UNIT/CY2025" -> [{cik, entityName, val, accn, end}]
    facts: dict[str, dict[str, Any]] = field(default_factory=dict)  # ticker -> {"cik", "name", "revenue": {...}, "net_income": {...}}
    holdings: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # manager -> newest first [{period, filed, accn, rows}]
    insider: list[dict[str, Any]] = field(default_factory=list)  # open-market purchases (Form 4 code P), one row per transaction
    insider_quarter: str = ""
    budget: dict[str, float] = field(default_factory=dict)  # MTS table 5 line ("Total--National Aeronautics and Space Administration") -> net outlays
    budget_fy: int = 0  # the federal fiscal year those outlays cover (to Sep 30)
    errors: list[str] = field(default_factory=list)


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def reported(fx: dict[str, Any], concepts: tuple[str, ...], unit: str = "USD", *, with_concept: bool = False) -> dict[str, list[tuple[Any, ...]]]:
    """{"annual": [...], "quarter": [...]} of (start, end, value, filed, form) from a companyfacts document: duration facts from 10-K/10-Q,
    the newest filing wins per period (restatements), the first concept in priority order wins per period end. with_concept: each tuple
    also carries the concept it came from (6th item), so the fact gate can re-read exactly that fact."""
    g = (fx.get("facts") or {}).get("us-gaap") or {}
    out: dict[str, dict[date, tuple[date, date, float, str, str]]] = {"annual": {}, "quarter": {}}
    for c in concepts:
        seen: dict[str, dict[date, tuple[date, date, float, str, str]]] = {"annual": {}, "quarter": {}}
        for f in ((g.get(c) or {}).get("units") or {}).get(unit) or []:
            if not f.get("start") or not str(f.get("form", "")).startswith(("10-K", "10-Q", "20-F", "40-F")):
                continue
            s, e = _d(f["start"]), _d(f["end"])
            days = (e - s).days
            kind = "annual" if 340 <= days <= 380 else "quarter" if 80 <= days <= 100 else None
            if kind is None:
                continue
            prev = seen[kind].get(e)
            if prev is None or f["filed"] > prev[3]:
                seen[kind][e] = (s, e, float(f["val"]), f["filed"], f["form"]) + ((c,) if with_concept else ())
        for kind in seen:
            for e, v in seen[kind].items():
                out[kind].setdefault(e, v)
    return {k: [v[e] for e in sorted(v)] for k, v in out.items()}


def _ticker_map(fetch: Fetch) -> tuple[dict[str, int], dict[int, str], dict[int, str]]:
    d = fetch.json(SEC_TICKERS)
    by_t: dict[str, int] = {}
    t_of: dict[int, str] = {}
    n_of: dict[int, str] = {}
    for v in d.values():
        cik = int(v["cik_str"])
        by_t.setdefault(str(v["ticker"]).upper(), cik)
        t_of.setdefault(cik, str(v["ticker"]).upper())
        n_of.setdefault(cik, str(v["title"]))
    return by_t, t_of, n_of


def thirteen_f(fetch: Fetch, cik: int, n: int = 2) -> list[dict[str, Any]]:
    """The newest n 13F-HR filings of a manager (amendments skipped), each with its information table aggregated per issuer (CUSIP):
    reported value (dollars) and shares; option rows (put/call) are kept apart and never mixed into a position."""
    import re
    import xml.etree.ElementTree as ET

    sub = fetch.json(SEC_SUBMISSIONS.format(cik=cik))
    r = (sub.get("filings") or {}).get("recent") or {}
    out = []
    for i, form in enumerate(r.get("form") or []):
        if form != "13F-HR":
            continue
        accn = r["accessionNumber"][i]
        a = accn.replace("-", "")
        idx = fetch.json(SEC_ARCHIVE.format(cik=cik, accn=a) + "index.json")
        xmls = [it["name"] for it in idx["directory"]["item"] if it["name"].lower().endswith(".xml") and "primary_doc" not in it["name"].lower()]
        if not xmls:
            continue
        x = fetch.text(SEC_ARCHIVE.format(cik=cik, accn=a) + xmls[0])
        x = re.sub(r'\sxmlns(:\w+)?="[^"]+"', "", x)
        x = re.sub(r"<(/?)\w+:", r"<\1", x)
        x = re.sub(r'\s\w+:\w+="[^"]*"', "", x)
        root = ET.fromstring(x)
        pos: dict[str, dict[str, Any]] = {}
        for it in root.iter("infoTable"):
            def g(t: str) -> str | None:
                e = it.find(t)
                return e.text.strip() if e is not None and e.text else None
            if g("putCall"):
                continue
            cusip = g("cusip") or ""
            p = pos.setdefault(cusip, {"cusip": cusip, "name": g("nameOfIssuer") or cusip, "value": 0.0, "shares": 0.0})
            p["value"] += float(g("value") or 0)
            sh = it.find("shrsOrPrnAmt/sshPrnamt")
            p["shares"] += float(sh.text) if sh is not None and sh.text else 0.0
        out.append({"period": r["reportDate"][i], "filed": r["filingDate"][i], "accn": accn, "rows": sorted(pos.values(), key=lambda p: -p["value"])})
        if len(out) >= n:
            break
    return out


def _tsv(z: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    member = next((m for m in z.namelist() if m.upper().endswith(name.upper())), None)
    if member is None:
        return []
    with z.open(member) as fh:
        return list(csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8", errors="replace"), delimiter="\t"))


def insider_purchases(fetch: Fetch, quarter: str) -> list[dict[str, Any]]:
    """Open-market purchases (Form 4, transaction code P, non-derivative) from the SEC's quarterly Form 3/4/5 data set ("2026q3"):
    one row per transaction with the issuer, the insider, their role, shares, price and value (shares x price as reported)."""
    z = zipfile.ZipFile(io.BytesIO(fetch.bytes(FORM345.format(q=quarter))))
    subs = {r["ACCESSION_NUMBER"]: r for r in _tsv(z, "SUBMISSION.tsv") if r.get("DOCUMENT_TYPE") in ("4", "4/A")}
    owners: dict[str, list[dict[str, str]]] = {}
    for r in _tsv(z, "REPORTINGOWNER.tsv"):
        owners.setdefault(r["ACCESSION_NUMBER"], []).append(r)
    out = []
    for t in _tsv(z, "NONDERIV_TRANS.tsv"):
        if t.get("TRANS_CODE") != "P" or t.get("TRANS_ACQUIRED_DISP_CD") != "A" or t["ACCESSION_NUMBER"] not in subs:
            continue
        try:
            sh, px = float(t.get("TRANS_SHARES") or 0), float(t.get("TRANS_PRICEPERSHARE") or 0)
        except ValueError:
            continue
        if sh <= 0 or px <= 0:
            continue
        s = subs[t["ACCESSION_NUMBER"]]
        own = owners.get(t["ACCESSION_NUMBER"]) or [{}]
        out.append({"accn": t["ACCESSION_NUMBER"], "issuer_cik": int(s.get("ISSUERCIK") or 0), "issuer": s.get("ISSUERNAME") or "",
                    "symbol": (s.get("ISSUERTRADINGSYMBOL") or "").upper(), "filed": s.get("FILING_DATE") or "",
                    "date": t.get("TRANS_DATE") or "", "owner": own[0].get("RPTOWNERNAME") or "", "owner_cik": own[0].get("RPTOWNERCIK") or "",
                    "role": own[0].get("RPTOWNER_RELATIONSHIP") or "", "title": own[0].get("RPTOWNER_TITLE") or "",
                    "shares": sh, "price": px, "value": sh * px})
    return out


def load_filings(fetch: Fetch, as_of: date, *, watch: tuple[str, ...] = WATCHLIST, managers: dict[int, str] | None = None,
                 frames: tuple[tuple[str, str], ...] = FRAMES, frame_period: str | None = None, insider_quarter: str | None = None,
                 progress: Callable[[str], None] | None = None) -> Filings:
    say = progress or (lambda m: log.info("filings: %s", m))
    f = Filings(as_of=as_of)
    try:
        by_t, f.tickers, f.names = _ticker_map(fetch)
    except Exception as e:  # noqa: BLE001
        f.errors.append(f"tickers: {e}")
        by_t = {}
    period = frame_period or f"CY{as_of.year - 1}"
    for concept, unit in frames:
        try:
            d = fetch.json(SEC_FRAMES.format(tax="us-gaap", concept=concept, unit=unit, period=period))
            f.frames[f"{concept}/{unit}/{period}"] = d.get("data") or []
        except Exception as e:  # noqa: BLE001
            f.errors.append(f"frame {concept} {period}: {e}")
    try:  # total assets at the year end: the plausibility check for revenue rankings
        d = fetch.json(SEC_FRAMES.format(tax="us-gaap", concept="Assets", unit="USD", period=f"{period}Q4I"))
        f.frames[f"Assets/USD/{period}Q4I"] = d.get("data") or []
    except Exception as e:  # noqa: BLE001
        f.errors.append(f"frame Assets {period}Q4I: {e}")
    prev = f"CY{int(period[2:]) - 1}"  # the year before, for growth rankings (revenue added)
    for concept in ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"):
        try:
            d = fetch.json(SEC_FRAMES.format(tax="us-gaap", concept=concept, unit="USD", period=prev))
            f.frames[f"{concept}/USD/{prev}"] = d.get("data") or []
        except Exception as e:  # noqa: BLE001
            f.errors.append(f"frame {concept} {prev}: {e}")
    say(f"frames {len(f.frames)}")
    for t in watch:
        cik = by_t.get(t)
        if not cik:
            f.errors.append(f"ticker {t}: no CIK")
            continue
        try:
            fx = fetch.json(SEC_FACTS.format(cik=cik))
            f.facts[t] = {"cik": cik, "name": fx.get("entityName") or f.names.get(cik, t),
                          **{k: reported(fx, c, with_concept=True) for k, c in METRICS.items()}}
        except Exception as e:  # noqa: BLE001
            f.errors.append(f"companyfacts {t}: {e}")
    say(f"companyfacts {len(f.facts)}")
    for cik, name in (managers if managers is not None else MANAGERS).items():
        try:
            f.holdings[name] = thirteen_f(fetch, cik)
        except Exception as e:  # noqa: BLE001
            f.errors.append(f"13F {name}: {e}")
    say(f"13F {len(f.holdings)}")
    try:
        f.budget_fy, f.budget = mts_outlays(fetch, as_of)
    except Exception as e:  # noqa: BLE001
        f.errors.append(f"mts: {e}")
    if insider_quarter:
        try:
            f.insider = insider_purchases(fetch, insider_quarter)
            f.insider_quarter = insider_quarter
        except Exception as e:  # noqa: BLE001
            f.errors.append(f"form345 {insider_quarter}: {e}")
    return f


def mts_outlays(fetch: Fetch, as_of: date) -> tuple[int, dict[str, float]]:
    """Net outlays by agency for the last COMPLETE federal fiscal year (to Sep 30), Monthly Treasury Statement table 5: the "Total--" lines
    plus level-1 lines that carry their own figure (U.S. Treasury Fiscal Data, public domain)."""
    fy = as_of.year if as_of >= date(as_of.year, 10, 20) else as_of.year - 1  # the September MTS is out by about the 15th business day of October
    d = fetch.json(f"{TSY}{MTS5}?filter=record_date:eq:{fy}-09-30&page[size]=1000")
    out: dict[str, float] = {}
    for r in d.get("data") or []:
        v = r.get("current_fytd_net_outly_amt")
        if v in (None, "null", ""):
            continue
        out[str(r["classification_desc"]).strip()] = float(v)
    return fy, out


def last_complete_quarter(today: date) -> str:
    q = (today.month - 1) // 3  # the quarter before the current one
    y = today.year if q else today.year - 1
    return f"{y}q{q or 4}"


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


# the official collectors (ECB, World Bank, OECD, EIA, BLS, CFTC) register themselves here
from app.growth import official as _official  # noqa: E402,F401
