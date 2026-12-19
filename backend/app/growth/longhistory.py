"""Long history (2026-12-19): 10 to 60 years of daily and monthly values, kept in Market Memory (mm_series) beside everything else.

    government    the collectors already registered in growth.official (ECB, World Bank, OECD, BLS, CFTC) and the Treasury's debt series
    fed:          exchange rates (H.10, since 1971) and Treasury yields (H.15, since 1962) from the Federal Reserve's own bulk files. NOT through
                  FRED: the Fed's data is public domain, while FRED's terms (read 2026-12-19) bar storing it and using it with AI
    sec:          company revenue and net income from each filing's XBRL facts, since about 2008
    bs:           Bitcoin since 2011, Ether and XRP since 2017, from Bitstamp. Internal only: never publishable without its data licence

Stock PRICES have no free source that allows this use: every one needs a paid licence (docs/intelligence/2026-12-19-data-licences.md). They are
reported as a gap, not filled from somewhere they may not come from."""

from __future__ import annotations

import io
import logging
import zipfile
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any
from xml.etree import ElementTree

from sqlalchemy import func, select
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)
FED_ZIP = "https://www.federalreserve.gov/datadownload/Output.aspx?rel={rel}&filetype=zip"  # the Fed retires this package on 31 March 2027
FED = {"H10": {"RXI$US_N.B.EU": "USD_PER_EUR", "RXI$US_N.B.UK": "USD_PER_GBP", "RXI$US_N.B.AL": "USD_PER_AUD", "RXI_N.B.JA": "JPY_PER_USD", "RXI_N.B.SZ": "CHF_PER_USD",
               "RXI_N.B.CA": "CAD_PER_USD", "RXI_N.B.CH": "CNY_PER_USD", "RXI_N.B.IN": "INR_PER_USD", "RXI_N.B.KO": "KRW_PER_USD", "RXI_N.B.MX": "MXN_PER_USD", "RXI_N.B.BZ": "BRL_PER_USD",
               "JRXWTFB_N.B": "DOLLAR_INDEX"},
       "H15": {"RIFLGFCM03_N.B": "UST_3M", "RIFLGFCY02_N.B": "UST_2Y", "RIFLGFCY05_N.B": "UST_5Y", "RIFLGFCY10_N.B": "UST_10Y", "RIFLGFCY30_N.B": "UST_30Y"}}
BITSTAMP = {"BTC": date(2011, 8, 18), "ETH": date(2017, 8, 17), "XRP": date(2017, 1, 1), "LTC": date(2017, 6, 1)}
PIECE = 900  # days a request
CLASSES = (("forex", ("fed:", "ecb:EXR")), ("rates", ("fed:UST", "ecb:FM", "tsy:")), ("commodities and metals", ("wb:", "cot:")), ("crypto", ("bs:", "cb:", "px:")),
           ("economy", ("bls:", "oecd:")), ("company results", ("sec:",)))


def fed_series(fetch: Any, rel: str) -> dict[str, list[tuple[date, float]]]:
    """One Federal Reserve release as {"fed:<name>": [(day, value)]}, streamed (the yields file is 70 MB of XML)."""
    out: dict[str, list[tuple[date, float]]] = {}
    with zipfile.ZipFile(io.BytesIO(fetch.bytes(FED_ZIP.format(rel=rel)))) as z, z.open(f"{rel}_data.xml") as fh:
        pts: list[tuple[date, float]] = []
        for _, el in ElementTree.iterparse(fh):  # noqa: S314 - the Federal Reserve's own file over https; expat resolves no external entity
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "Obs":
                if el.get("OBS_STATUS") == "A":  # "ND" = no data that day, written as -9999
                    pts.append((date.fromisoformat(el.get("TIME_PERIOD", "")), float(el.get("OBS_VALUE", ""))))
                el.clear()
            elif tag == "Series":
                name = FED[rel].get(el.get("SERIES_NAME", ""))
                if name and pts:
                    out[f"fed:{name}"] = sorted(pts)
                pts = []
                el.clear()
    return out


def sec_results(facts: dict[str, Any], ticker: str) -> dict[str, list[tuple[date, float]]]:
    """Reported quarters and years of revenue and net income, by the period's end; a later filing's restated figure wins."""
    from app.intel.official import REVENUE

    out: dict[str, list[tuple[date, float]]] = {}
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    for what, tags in (("rev", REVENUE), ("net", ("NetIncomeLoss", "ProfitLoss"))):
        for per, lo, hi in (("q", 80, 100), ("y", 350, 380)):
            best: dict[date, tuple[int, str, float]] = {}
            for rank, tag in enumerate(tags):
                for r in ((gaap.get(tag) or {}).get("units") or {}).get("USD", []):
                    if not r.get("start") or not lo <= (date.fromisoformat(r["end"]) - date.fromisoformat(r["start"])).days <= hi:
                        continue
                    d, new = date.fromisoformat(r["end"]), (-rank, str(r.get("filed") or ""), float(r["val"]))
                    if d not in best or new[:2] > best[d][:2]:
                        best[d] = new
            if best:
                out[f"sec:{ticker}:{what}_{per}"] = sorted((d, v[2]) for d, v in best.items())
    return out


def collect(db: Session, *, settings: Any = None, fetch: Any = None, now: datetime | None = None, steps: tuple[str, ...] = ("government", "fed", "sec", "crypto"),
            progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """One idempotent pass: every series is read whole and upserted. One source failing never stops the others."""
    from app.growth import primary, store
    from app.growth import sources as SRC
    from app.intel import markets as MK
    from app.intel import official as OF

    fetch, now = fetch or primary.Fetch(), now or datetime.now(timezone.utc)
    say = progress or (lambda m: log.info("history: %s", m))
    rep: dict[str, Any] = {"series": 0, "points": 0, "errors": [], "skipped": []}

    def put(got: dict[str, list[tuple[date, float]]], source: str) -> None:
        for k, pts in got.items():
            rep["points"] += store.upsert(db, k, pts, source, now=now)
            rep["series"] += 1

    def step(name: str, source: str, read: Callable[[], dict[str, list[tuple[date, float]]]]) -> None:
        if not SRC.may_collect(source, settings):
            rep["skipped"].append(f"{name}: {source} is not cleared here")
            return
        try:
            put(read(), source)
            say(name)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            rep["errors"].append(f"{name}: {type(e).__name__}: {primary.redact(str(e))}"[:200])

    if "government" in steps:
        for prefix, c in primary.COLLECTORS.items():
            step(prefix, c.source, lambda c=c: c.points(fetch))
        step("treasury debt", "treasury", lambda: {"tsy:debt": primary.treasury_debt(fetch), "tsy:rate_mkt": primary.treasury_avg_rate(fetch)})
    if "fed" in steps:
        for rel in FED:
            step(f"fed {rel}", "federal_reserve", lambda rel=rel: fed_series(fetch, rel))
    if "sec" in steps:
        for tick, cik in OF.WATCH.items():
            step(f"sec {tick}", "sec_edgar", lambda t=tick, c=cik: sec_results(fetch.json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{c:010d}.json"), t))
    if "crypto" in steps:
        router = MK.Router(fetch)

        def coin(c: str, first: date) -> dict[str, list[tuple[date, float]]]:
            key = f"bs:{c}:close"
            last, oldest = store.last_day(db, key), store.first_day(db, key)
            whole = last is None or oldest is None or (oldest - first).days > 30  # whole once, then the last days
            a = datetime(*(first if whole else max(first, last - timedelta(days=5))).timetuple()[:3], tzinfo=timezone.utc)  # type: ignore[operator]
            pts: dict[date, float] = {}
            while a < now:  # Bitstamp answers with at most 1,000 days, the newest ones: ask for its history piece by piece
                b = min(a + timedelta(days=PIECE), now)
                for r in router.candles_from("bitstamp", c, "1d", a, b):
                    if (d := datetime.fromtimestamp(r["t"] / 1000, tz=timezone.utc).date()) < now.date():
                        pts[d] = r["c"]
                a = b
            return {key: sorted(pts.items())}

        for c, first in BITSTAMP.items():
            step(f"bitstamp {c}", "bitstamp", lambda c=c, f=first: coin(c, f))
    return rep


def coverage(db: Session, settings: Any = None) -> dict[str, Any]:
    """What is stored, per class: how far back, how many values, and whether each source may be published today."""
    from app.datasources import licence
    from app.models.market_memory import MmSeries

    rows = db.execute(select(MmSeries.series, MmSeries.source, func.min(MmSeries.day), func.max(MmSeries.day), func.count()).group_by(MmSeries.series, MmSeries.source)).all()
    out = []
    for name, prefixes in CLASSES:
        mine = [r for r in rows if r[0].startswith(prefixes) and not (name == "forex" and r[0].startswith("fed:UST"))]
        srcs = sorted({r[1] for r in mine})
        out.append({"class": name, "series": len(mine), "values": sum(r[4] for r in mine), "first": str(min((r[2] for r in mine), default="")), "last": str(max((r[3] for r in mine), default="")),
                    "ten_years": sum((r[3] - r[2]).days >= 3650 for r in mine), "sources": {s: licence.allowed(s, "publish", settings) for s in srcs}})
    return {"classes": out, "gaps": ["stock prices: every source found needs a paid licence", "daily gold, silver and oil prices: official series are monthly (World Bank); daily needs a licence or the EIA key"]}


__all__ = ["BITSTAMP", "FED", "collect", "coverage", "fed_series", "sec_results"]
