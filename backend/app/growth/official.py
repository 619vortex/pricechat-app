"""Official free data sources for the originals discovery (owner, 2026-12-17: "connect the commercially cleared free sources"), one small
primary.Collector each, registered in primary.COLLECTORS so primary.series_points() collects them into Market Memory (mm_series) under their
own prefix and credits their own registry source (growth.sources):

    ecb:  ECB Data Portal: euro reference rates (EXR, daily ~14:10 CET) and the key policy rates (FM)      keyless
    wb:   World Bank Commodity Price Data ("Pink Sheet"), monthly averages since 1960 (gold, silver...)  keyless, CC BY 4.0
    oecd: OECD Composite Leading Indicators (the OECD's own series; CPI is third-party data, not taken) keyless, ~20 requests an hour
    eia:  EIA API v2: WTI / Brent / Henry Hub spot, weekly crude inventories, weekly gas storage        EIA_API_KEY (skipped without)
    bls:  BLS CPI components (U.S. city average, not seasonally adjusted)                                BLS_API_KEY optional (v2), else v1
    cot:  CFTC Commitments of Traders (legacy, futures only): speculators' net position, open interest   keyless (Socrata)

Each collector has series(fetch, id) -> [(date, value)], the exact read the fact gate repeats (growth.factcheck "obs" recipes), and
points(fetch) for collection. A collector only COLLECTS: publication is the licence gate's decision (sources.rights_missing: terms cleared AND
owner-confirmed). Keys come from settings (primary.secret) and never appear in a URL we log or store (primary.redact). Requests are paced
per host by primary.Fetch (5 a second at most, retries with back-off); each table is read once per Fetch (a small per-run cache), so a
fact-check of ten figures from one source costs one request. Nothing here publishes.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import weakref
import zipfile
from datetime import date
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree as ET

from app.growth import primary

log = logging.getLogger(__name__)
_WARNED: set[str] = set()


def _once(what: str, msg: str) -> None:
    if what not in _WARNED:
        _WARNED.add(what)
        log.warning(msg)


def _num(v: Any) -> float | None:
    try:
        x = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return x if x == x else None  # NaN


class Official(primary.Collector):
    """series() reads one id; points() collects every id in `ids`. _table() caches a whole download per Fetch (one request per source)."""

    ids: tuple[str, ...] = ()

    def __init__(self) -> None:
        self._cache: tuple[Any, Any] | None = None

    def _memo(self, fetch: Any, build: Any) -> Any:
        """One download per Fetch object (a run, or the fact gate's fresh read): held through a weak reference, so a later run's Fetch never
        sees an earlier run's table."""
        if self._cache is not None and self._cache[0]() is fetch:
            return self._cache[1]
        val = build()
        try:
            self._cache = (weakref.ref(fetch), val)
        except TypeError:  # an object without weak references (a test double): no cache
            self._cache = None
        return val

    def series(self, fetch: Any, sid: str) -> list[tuple[date, float]]:  # pragma: no cover - interface
        raise NotImplementedError

    def available(self) -> bool:
        return True

    def points(self, fetch: Any) -> dict[str, list[tuple[date, float]]]:
        if not self.available():
            return {}
        out: dict[str, list[tuple[date, float]]] = {}
        for sid in self.ids:
            try:
                pts = self.series(fetch, sid)
            except Exception as e:  # noqa: BLE001 - one series failing never stops the rest
                log.warning("%s %s: %s", self.prefix, sid, primary.redact(str(e)))
                continue
            if pts:
                out[f"{self.prefix}:{sid}"] = sorted(pts)
        return out


# --- ECB ------------------------------------------------------------------------------------------------------------------------------

ECB_API = "https://data-api.ecb.europa.eu/service/data/{flow}/{key}?format=csvdata&detail=dataonly&startPeriod={start}"
ECB_SERIES = {
    "EXR.D.USD.EUR.SP00.A": "US dollars per euro", "EXR.D.JPY.EUR.SP00.A": "Japanese yen per euro", "EXR.D.GBP.EUR.SP00.A": "pounds per euro",
    "EXR.D.CHF.EUR.SP00.A": "Swiss francs per euro", "EXR.D.CNY.EUR.SP00.A": "yuan per euro",
    "FM.B.U2.EUR.4F.KR.DFR.LEV": "ECB deposit facility rate", "FM.B.U2.EUR.4F.KR.MRR_FR.LEV": "ECB main refinancing rate",
    "FM.B.U2.EUR.4F.KR.MLFR.LEV": "ECB marginal lending facility rate",
}


class EcbCollector(Official):
    source, prefix, ids = "ecb", "ecb", tuple(ECB_SERIES)

    def series(self, fetch: Any, sid: str) -> list[tuple[date, float]]:
        flow, key = sid.split(".", 1)
        text = fetch.text(ECB_API.format(flow=flow, key=key, start="1999-01-01"))
        out = []
        for r in csv.DictReader(io.StringIO(text)):
            v = _num(r.get("OBS_VALUE"))
            try:
                d = date.fromisoformat(str(r.get("TIME_PERIOD") or "")[:10])
            except ValueError:
                continue
            if v is not None:
                out.append((d, v))
        return out


# --- World Bank Pink Sheet ------------------------------------------------------------------------------------------------------------

WB_PAGE = "https://www.worldbank.org/en/research/commodity-markets"
WB_XLSX = "https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/CMO-Historical-Data-Monthly.xlsx"
WB_LINK = re.compile(r"https://thedocs\.worldbank\.org/[^\"'\s]+CMO-Historical-Data-Monthly\.xlsx")
WB_SERIES = {"GOLD": "Gold", "SILVER": "Silver", "PLATINUM": "Platinum", "COPPER": "Copper", "BRENT": "Crude oil, Brent", "WTI": "Crude oil, WTI",
             "NGAS_US": "Natural gas, US", "NGAS_EUR": "Natural gas, Europe", "COCOA": "Cocoa", "COFFEE": "Coffee, Arabica", "WHEAT": "Wheat, US HRW"}
_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def xlsx_sheet(data: bytes, name: str) -> list[dict[str, str]]:
    """The cells of one sheet of an .xlsx as rows {column letter: text}, with the standard library only (no spreadsheet dependency)."""
    z = zipfile.ZipFile(io.BytesIO(data))
    shared = [""]
    if "xl/sharedStrings.xml" in z.namelist():
        shared = ["".join(t.text or "" for t in si.iter(_X + "t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(_X + "si")]
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rid = next((s.get(_R + "id") for s in wb.iter(_X + "sheet") if s.get("name") == name), None)
    if rid is None:
        raise ValueError(f"no sheet {name!r}")
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = next(r.get("Target") for r in rels if r.get("Id") == rid)
    path = "xl/" + target.lstrip("/").removeprefix("xl/")
    rows = []
    for row in ET.fromstring(z.read(path)).iter(_X + "row"):
        cells: dict[str, str] = {}
        for c in row.findall(_X + "c"):
            v = c.find(_X + "v")
            if v is None or v.text is None:
                continue
            col = re.match(r"[A-Z]+", c.get("r") or "")
            if col:
                cells[col.group()] = shared[int(v.text)] if c.get("t") == "s" else v.text
        rows.append(cells)
    return rows


class WorldBankCollector(Official):
    source, prefix, ids = "world_bank", "wb", tuple(WB_SERIES)

    def _url(self, fetch: Any) -> str:
        try:
            m = WB_LINK.search(fetch.text(WB_PAGE))  # the edition link changes each year: read it from the World Bank's own page
            return m.group(0) if m else WB_XLSX
        except Exception:  # noqa: BLE001
            return WB_XLSX

    def table(self, fetch: Any) -> dict[str, list[tuple[date, float]]]:
        def build() -> dict[str, list[tuple[date, float]]]:
            rows = xlsx_sheet(fetch.bytes(self._url(fetch)), "Monthly Prices")
            head = next(r for r in rows if "Gold" in r.values())
            col = {sid: next((c for c, v in head.items() if v.strip() == label), None) for sid, label in WB_SERIES.items()}
            out: dict[str, list[tuple[date, float]]] = {sid: [] for sid in WB_SERIES}
            for r in rows:
                m = re.fullmatch(r"(\d{4})M(\d\d)", (r.get("A") or "").strip())
                if not m:
                    continue
                d = date(int(m.group(1)), int(m.group(2)), 1)  # like FRED: a month is dated by its first day
                for sid, c in col.items():
                    v = _num(r.get(c)) if c else None
                    if v is not None:
                        out[sid].append((d, v))
            return out

        return self._memo(fetch, build)

    def series(self, fetch: Any, sid: str) -> list[tuple[date, float]]:
        return self.table(fetch)[sid]


# --- OECD -----------------------------------------------------------------------------------------------------------------------------

OECD_AREAS = ("USA", "CHN", "DEU", "JPN", "GBR", "G7")
OECD_CLI = ("https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_CLI,/{areas}.M.LI...AA...H?startPeriod=1990-01"
            "&dimensionAtObservation=AllDimensions&format=csvfilewithlabels")


class OecdCollector(Official):
    source, prefix, ids = "oecd", "oecd", tuple(f"CLI.{a}" for a in OECD_AREAS)

    def table(self, fetch: Any) -> dict[str, list[tuple[date, float]]]:
        def build() -> dict[str, list[tuple[date, float]]]:
            out: dict[str, list[tuple[date, float]]] = {}
            text = fetch.text(OECD_CLI.format(areas="+".join(OECD_AREAS)))  # every area in ONE request (the OECD's limit is low)
            for r in csv.DictReader(io.StringIO(text)):
                m = re.fullmatch(r"(\d{4})-(\d\d)", str(r.get("TIME_PERIOD") or ""))
                v = _num(r.get("OBS_VALUE"))
                if m and v is not None and r.get("REF_AREA"):
                    out.setdefault(f"CLI.{r['REF_AREA']}", []).append((date(int(m.group(1)), int(m.group(2)), 1), v))
            return out

        return self._memo(fetch, build)

    def series(self, fetch: Any, sid: str) -> list[tuple[date, float]]:
        return sorted(self.table(fetch).get(sid) or [])


# --- EIA ------------------------------------------------------------------------------------------------------------------------------

EIA_API = "https://api.eia.gov/v2/seriesid/{sid}?api_key={key}&length=5000&offset={off}&start={start}"
EIA_SERIES = {"PET.RWTC.D": "WTI crude oil spot (Cushing), dollars a barrel", "PET.RBRTE.D": "Brent crude oil spot, dollars a barrel",
              "NG.RNGWHHD.D": "Henry Hub natural gas spot, dollars per million Btu",
              "PET.WCESTUS1.W": "U.S. commercial crude oil inventories excluding the SPR, thousand barrels (weekly)",
              "NG.NW2_EPG0_SWO_R48_BCF.W": "Lower 48 working gas in underground storage, Bcf (weekly)"}


class EiaCollector(Official):
    source, prefix, ids = "eia", "eia", tuple(EIA_SERIES)

    def key(self) -> str:
        return primary.secret("eia_api_key")

    def available(self) -> bool:
        if self.key():
            return True
        _once("eia", "EIA collector skipped: EIA_API_KEY is not set (free key: https://www.eia.gov/opendata/register.php)")
        return False

    def series(self, fetch: Any, sid: str) -> list[tuple[date, float]]:
        key = self.key()
        if not key:
            raise primary.FetchError("EIA_API_KEY is not set")
        start = "1997-01-01" if sid.endswith(".D") else "2000-01-01"
        out: list[tuple[date, float]] = []
        for page in range(6):  # 5,000 rows a page; WTI daily since 1997 is ~7,500
            d = fetch.json(EIA_API.format(sid=sid, key=key, off=page * 5000, start=start))
            resp = d.get("response") or {}
            rows = resp.get("data") or []
            for r in rows:
                v = _num(r.get("value"))
                try:
                    day = date.fromisoformat(str(r.get("period"))[:10])
                except ValueError:
                    continue
                if v is not None:
                    out.append((day, v))
            if len(rows) < 5000 or len(out) >= int(_num(resp.get("total")) or 0):
                break
        return sorted(set(out))


# --- BLS ------------------------------------------------------------------------------------------------------------------------------

BLS_V2 = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
BLS_V1 = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BLS_SERIES = {  # CPI-U, U.S. city average, not seasonally adjusted (12-month changes compare like with like)
    "CUUR0000SA0": "all items", "CUUR0000SAF11": "food at home", "CUUR0000SA0E": "energy", "CUUR0000SAH1": "shelter",
    "CUUR0000SEHA": "rent", "CUUR0000SETB01": "gasoline", "CUUR0000SEHF01": "electricity", "CUUR0000SEFH": "eggs",
    "CUUR0000SEFP01": "coffee", "CUUR0000SEFC": "beef and veal", "CUUR0000SETA02": "used cars and trucks", "CUUR0000SETA01": "new vehicles",
    "CUUR0000SETG01": "airline fares", "CUUR0000SETE": "car insurance", "CUUR0000SAM": "medical care",
}


class BlsCollector(Official):
    source, prefix, ids = "bls", "bls", tuple(BLS_SERIES)
    years = 20

    def table(self, fetch: Any, end_year: int | None = None) -> dict[str, list[tuple[date, float]]]:
        def build() -> dict[str, list[tuple[date, float]]]:
            key = primary.secret("bls_api_key")
            last = end_year or date.today().year
            ids = list(self.ids)
            out: dict[str, list[tuple[date, float]]] = {}
            # v2 with a key: 20 years and 50 series a query; keyless v1: 10 years and 25 series a query (25 queries a day)
            span, url = (20, BLS_V2) if key else (10, BLS_V1)
            y1 = last
            while y1 > last - self.years:
                y0 = max(y1 - span + 1, last - self.years + 1)
                body: dict[str, Any] = {"seriesid": ids, "startyear": str(y0), "endyear": str(y1)}
                if key:
                    body["registrationkey"] = key
                d = fetch.post(url, body)
                if d.get("status") != "REQUEST_SUCCEEDED":
                    raise primary.FetchError(f"BLS: {d.get('status')}: {'; '.join(map(str, d.get('message') or []))[:200]}")
                for s in (d.get("Results") or {}).get("series") or []:
                    for r in s.get("data") or []:
                        p = str(r.get("period") or "")
                        v = _num(r.get("value"))
                        if re.fullmatch(r"M(0[1-9]|1[0-2])", p) and v is not None:
                            out.setdefault(s["seriesID"], []).append((date(int(r["year"]), int(p[1:]), 1), v))
                y1 = y0 - 1
            return {k: sorted(set(v)) for k, v in out.items()}

        return self._memo(fetch, build)

    def series(self, fetch: Any, sid: str) -> list[tuple[date, float]]:
        return self.table(fetch).get(sid) or []


# --- CFTC Commitments of Traders --------------------------------------------------------------------------------------------------------

CFTC_API = ("https://publicreporting.cftc.gov/resource/6dca-aqww.json?$select=report_date_as_yyyy_mm_dd,cftc_contract_market_code,"
            "noncomm_positions_long_all,noncomm_positions_short_all,open_interest_all&$where={where}&$order=report_date_as_yyyy_mm_dd&$limit=50000")
COT_MARKETS = {"088691": "gold", "084691": "silver", "085692": "copper", "067651": "WTI crude oil", "023651": "natural gas", "099741": "the euro",
               "097741": "the Japanese yen", "133741": "bitcoin"}


class CftcCollector(Official):
    source, prefix = "cftc", "cot"
    ids = tuple(f"{c}:{m}" for c in COT_MARKETS for m in ("net", "oi"))

    def table(self, fetch: Any) -> dict[str, list[tuple[date, float]]]:
        def build() -> dict[str, list[tuple[date, float]]]:
            where = quote("cftc_contract_market_code in(" + ",".join(f"'{c}'" for c in COT_MARKETS) + ")", safe="(),'=")
            out: dict[str, list[tuple[date, float]]] = {}
            for r in fetch.json(CFTC_API.format(where=where)):
                try:
                    d = date.fromisoformat(str(r["report_date_as_yyyy_mm_dd"])[:10])
                    lo, sh = float(r["noncomm_positions_long_all"]), float(r["noncomm_positions_short_all"])
                    oi = float(r["open_interest_all"])
                except (KeyError, TypeError, ValueError):
                    continue
                c = str(r.get("cftc_contract_market_code") or "").strip()
                out.setdefault(f"{c}:net", []).append((d, lo - sh))  # non-commercial ("speculators") long minus short, contracts
                out.setdefault(f"{c}:oi", []).append((d, oi))
            return {k: sorted(set(v)) for k, v in out.items()}

        return self._memo(fetch, build)

    def series(self, fetch: Any, sid: str) -> list[tuple[date, float]]:
        return self.table(fetch).get(sid) or []


for _c in (EcbCollector(), WorldBankCollector(), OecdCollector(), EiaCollector(), BlsCollector(), CftcCollector()):
    primary.register(_c)
