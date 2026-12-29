"""The catalyst resolver (owner, 2026-12-17: "when something unusual happens, automatically investigate WHY it happened... If no catalyst is
confirmed, explicitly say so rather than inventing an explanation").

resolve(subject, cls, t_move, start) checks PRIMARY sources only, in order, and stops at the first verified hit:
  1. the company's own filings, when the subject is a company (EDGAR submissions: 8-K with a material item, 6-K; then EDGAR full-text
     search for its name, which finds a partner's filing), item meanings from terminal.signals.MATERIAL_ITEMS;
  2. the scheduled official releases that move the asset class: Fed (FOMC statements from its monetary press feed, else the FOMC calendar,
     radar.catalysts.parse_fomc), ECB (monetary policy decisions from its press feed), BLS (its monthly release calendar), BEA
     (radar.catalysts.parse_bea), Treasury auctions (TreasuryDirect, radar.catalysts.parse_treasury), EIA weekly reports (petroleum on
     Wednesdays 10:30 ET, gas storage on Thursdays 10:30 ET, a day later in a holiday week);
  3. hints (News Desk stories, outlets): a hint is only a LEAD. It verifies a catalyst only when it IS a primary source (its URL is on an
     official or filer domain); an outlet's own report is never the catalyst.

THE ORDERING RULE: a release counts only if it came BEFORE the move: start < release time <= t_move, where t_move is when the moved price
was observed (an ECB fixing at 14:10 CET, a WTI settlement at 14:30 ET...) and start the previous observation. A release after the price
was taken cannot explain it, however close (the ECB decides at 14:15 CET, five minutes after the euro's reference rate is set).

Result: {"status": "verified", "url", "source", "title", "at", "phrase", "kind", "searched"} or {"status": "none confirmed", "searched":
[what was checked], "unavailable": [what could not be read], "leads": [outlet hints that led nowhere]}. discovery.catalyst_problems then
requires a verified https URL, or the words "no confirmed catalyst" in the text. Pure apart from the Fetch it is given; nothing publishes.
"""

from __future__ import annotations

import html
import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

NY, CET = ZoneInfo("America/New_York"), ZoneInfo("Europe/Berlin")
FED_RSS = "https://www.federalreserve.gov/feeds/press_monetary.xml"
ECB_RSS = "https://www.ecb.europa.eu/rss/press.html"
BLS_SCHED = "https://www.bls.gov/schedule/{y}/{m:02d}_sched.htm"
TD_AUCTIONED = "https://www.treasurydirect.gov/TA_WS/securities/auctioned?format=json&days={days}"
EIA_WPSR = "https://www.eia.gov/petroleum/supply/weekly/"
EIA_WNGSR = "https://ir.eia.gov/ngs/ngs.html"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SEC_DOC = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
EFTS = "https://efts.sec.gov/LATEST/search-index?q=%22{q}%22&forms=8-K,6-K&dateRange=custom&startdt={a}&enddt={b}"
PRIMARY_DOMAINS = ("sec.gov", "federalreserve.gov", "ecb.europa.eu", "bls.gov", "eia.gov", "treasury.gov", "treasurydirect.gov", "bea.gov",
                   "cftc.gov", "worldbank.org", "oecd.org", "whitehouse.gov", "opec.org")
# what each asset class is checked against, in order (the company's own filings always come first when there is a company)
CLASS_CALENDARS = {
    "fx_eur": ("ecb", "fed", "bls", "bea"), "fx_usd": ("fed", "bls", "bea", "ecb"), "rates_us": ("fed", "bls", "bea", "treasury"),
    "oil": ("eia_wpsr",), "gas": ("eia_wngsr",), "metals": ("fed", "bls", "bea"), "crypto": ("fed", "bls"),
    "stock": ("fed", "bls"), "macro": ("fed", "bls", "bea", "ecb"),
}
# Which scheduled releases can count for a class at all (proximity is never causation: an import-price index inside bitcoin's day is not
# bitcoin's catalyst). Rates and the dollar react to the second-tier releases too; everything else only to the major ones.
MAJOR_RELEASES = r"Consumer Price Index|Employment Situation|FOMC|monetary policy decision|Gross Domestic Product|Personal Income and Outlays"
RELEVANT = {"rates_us": MAJOR_RELEASES + r"|Producer Price Index|Job Openings|Employment Cost Index|auction",
            "fx_usd": MAJOR_RELEASES + r"|Producer Price Index|Job Openings|Employment Cost Index|International Trade"}
LABEL = {"sec": "the company's SEC filings", "efts": "SEC full-text search", "fed": "Federal Reserve releases", "ecb": "ECB press releases",
         "bls": "BLS releases", "bea": "BEA releases", "treasury": "Treasury auctions", "eia_wpsr": "the EIA weekly petroleum report",
         "eia_wngsr": "the EIA gas storage report", "hints": "news leads"}
SHORT = {"fed": "Fed", "ecb": "ECB", "bls": "BLS", "bea": "BEA", "treasury": "Treasury", "eia_wpsr": "EIA", "eia_wngsr": "EIA", "sec": "SEC",
         "efts": "SEC"}
BLS_RELEVANT = re.compile(r"Consumer Price Index|Employment Situation|Producer Price Index|Job Openings|Employment Cost Index|"
                          r"Import and Export Price|Real Earnings|Productivity and Costs", re.I)
FED_RELEVANT = re.compile(r"FOMC statement|implementation note|economic projections|discount rate|interest rate", re.I)


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def at_local(d: date, hh: int, mm: int, tz: ZoneInfo) -> datetime:
    return datetime.combine(d, time(hh, mm), tzinfo=tz).astimezone(timezone.utc)


def before_move(at: datetime, start: datetime, t_move: datetime) -> bool:
    """THE ordering rule: the release came after the previous observation and no later than the observation that moved."""
    return _utc(start) < _utc(at) <= _utc(t_move)


def _items(xml: str) -> list[dict[str, str]]:
    out = []
    for it in re.findall(r"<item>(.*?)</item>", xml or "", re.S):
        def tag(n: str) -> str:
            m = re.search(rf"<{n}[^>]*>(.*?)</{n}>", it, re.S)
            return html.unescape(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", m.group(1), flags=re.S).strip()) if m else ""
        out.append({"title": re.sub(r"\s+", " ", tag("title")), "link": tag("link").replace("europa.eu//", "europa.eu/"), "pub": tag("pubDate")})
    return out


def parse_fed_rss(xml: str) -> list[dict[str, Any]]:
    out = []
    for it in _items(xml):
        if not FED_RELEVANT.search(it["title"]):
            continue
        try:
            at = _utc(parsedate_to_datetime(it["pub"]))
        except (TypeError, ValueError):
            continue
        out.append({"at": at, "title": it["title"], "url": it["link"], "source": "Federal Reserve", "cal": "fed",
                    "phrase": "the Fed's FOMC statement" if "FOMC" in it["title"] else "a Federal Reserve policy release"})
    return out


def parse_ecb_rss(xml: str) -> list[dict[str, Any]]:
    out = []
    for it in _items(xml):
        if "monetary policy decision" not in it["title"].lower():
            continue
        try:
            at = _utc(parsedate_to_datetime(it["pub"]))
        except (TypeError, ValueError):
            continue
        out.append({"at": at, "title": it["title"], "url": it["link"], "source": "ECB", "cal": "ecb", "phrase": "the ECB's monetary policy decision"})
    return out


def parse_bls_schedule(page: str, year: int, month: int) -> list[dict[str, Any]]:
    """The BLS monthly release calendar (bls.gov/schedule/YYYY/MM_sched.htm): one event per market-moving release, at its stated ET time."""
    out = []
    for cid, body in re.findall(r'<td[^>]*id="d(\d{4})"[^>]*>(.*?)</td>', page or "", re.S):
        mo, dy = int(cid[:2]), int(cid[2:])
        yr = year - 1 if (mo == 12 and month == 1) else year + 1 if (mo == 1 and month == 12) else year
        for title, rest in re.findall(r"<strong>(.*?)<br\s*/?>\s*</strong>(.*?)</p>", body, re.S):
            title = html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
            tm = re.search(r"(\d{1,2}):(\d\d)\s*([AP]M)", rest)
            if not BLS_RELEVANT.search(title) or not tm:
                continue
            hh = int(tm.group(1)) % 12 + (12 if tm.group(3) == "PM" else 0)
            try:
                at = at_local(date(yr, mo, dy), hh, int(tm.group(2)), NY)
            except ValueError:
                continue
            out.append({"at": at, "title": f"BLS: {title}", "url": BLS_SCHED.format(y=year, m=month), "source": "U.S. BLS", "cal": "bls",
                        "phrase": f"the BLS {re.sub(r'^U.S. ', '', title)} release"})
    return out


def eia_weekly(start: date, end: date, which: str) -> list[dict[str, Any]]:
    """EIA's weekly reports on their standard schedule: the petroleum status report on Wednesday 10:30 ET (Thursday 11:00 after a Monday-
    Wednesday holiday), gas storage on Thursday 10:30 ET (Wednesday noon when Thursday is a holiday)."""
    from app.growth.detectors.common import us_market_closed

    out = []
    d = start - timedelta(days=start.weekday())
    while d <= end:
        if which == "wpsr":
            wed = d + timedelta(days=2)
            hol = any(us_market_closed(d + timedelta(days=k)) for k in range(3))
            at = at_local(wed + timedelta(days=1), 11, 0, NY) if hol else at_local(wed, 10, 30, NY)
            out.append({"at": at, "title": "EIA Weekly Petroleum Status Report", "url": EIA_WPSR, "source": "U.S. EIA", "cal": "eia_wpsr",
                        "phrase": "the EIA's weekly petroleum report"})
        else:
            thu = d + timedelta(days=3)
            at = at_local(thu - timedelta(days=1), 12, 0, NY) if us_market_closed(thu) else at_local(thu, 10, 30, NY)
            out.append({"at": at, "title": "EIA Weekly Natural Gas Storage Report", "url": EIA_WNGSR, "source": "U.S. EIA", "cal": "eia_wngsr",
                        "phrase": "the EIA's weekly gas storage report"})
        d += timedelta(days=7)
    return out


class Resolver:
    """One per discovery run: each calendar is read once (lazily) and reused for every move."""

    def __init__(self, fetch: Any, *, now: datetime | None = None, hints: list[dict[str, Any]] | None = None) -> None:
        self.fetch = fetch
        self.now = _utc(now or datetime.now(timezone.utc))
        self.hints = hints or []
        self._cal: dict[str, list[dict[str, Any]]] = {}
        self.unavailable: dict[str, str] = {}

    # --- calendars -----------------------------------------------------------------------------------------------------------------

    def calendar(self, name: str, start: datetime, end: datetime) -> list[dict[str, Any]] | None:
        """Events of one official calendar around [start, end]; None when it couldn't be read (said in the result, never guessed)."""
        k = name if name not in ("bls", "eia_wpsr", "eia_wngsr") else f"{name}:{start.date()}:{end.date()}"
        if k not in self._cal:
            try:
                self._cal[k] = self._read(name, start, end)
            except Exception as e:  # noqa: BLE001 - a calendar down or changed: say so, keep the rest
                from app.growth.primary import redact

                self.unavailable[name] = redact(f"{type(e).__name__}: {e}")[:160]
                log.warning("catalyst calendar %s: %s", name, self.unavailable[name])
                return None
        return self._cal[k]

    def _read(self, name: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        from app.radar import catalysts as rc

        if name == "fed":
            ev = parse_fed_rss(self.fetch.text(FED_RSS))
            try:  # the FOMC calendar fills decisions older than the feed's window (statement time 2:00 pm ET)
                days = {e["at"].date() for e in ev}
                for c in rc.parse_fomc(self.fetch.text(rc.FOMC_URL)):
                    if "strategy" in c["title"] or c["at"].date() in days or "tentative" in c["title"]:
                        continue
                    ev.append({"at": at_local(c["at"].date(), 14, 0, NY), "title": c["title"], "url": c["source_url"], "source": "Federal Reserve",
                               "cal": "fed", "phrase": "the Fed's FOMC decision"})
            except Exception:  # noqa: BLE001
                pass
            return ev
        if name == "ecb":
            return parse_ecb_rss(self.fetch.text(ECB_RSS))
        if name == "bls":
            out: list[dict[str, Any]] = []
            y, m = start.year, start.month
            while (y, m) <= (end.year, end.month):
                out += parse_bls_schedule(self.fetch.text(BLS_SCHED.format(y=y, m=m)), y, m)
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
            return out
        if name == "bea":
            return [{"at": e["at"], "title": e["title"], "url": e["source_url"], "source": "BEA", "cal": "bea",
                     "phrase": "the " + e["title"].replace("BEA: ", "BEA's ") + " release"} for e in rc.parse_bea(self.fetch.json(rc.BEA_URL))]
        if name == "treasury":
            days = max(2, (self.now - _utc(start)).days + 2)
            return [{"at": e["at"], "title": e["title"], "url": e["source_url"], "source": "U.S. Treasury", "cal": "treasury",
                     "phrase": "a U.S. Treasury " + ("bond" if "bond" in e["title"] else "note") + " auction"}
                    for e in rc.parse_treasury(self.fetch.json(TD_AUCTIONED.format(days=min(days, 60))))]
        if name in ("eia_wpsr", "eia_wngsr"):
            return eia_weekly(start.date() - timedelta(days=7), end.date() + timedelta(days=1), name[4:])
        raise ValueError(name)

    # --- company filings ----------------------------------------------------------------------------------------------------------

    def filings(self, cik: int, start: datetime, t_move: datetime, name: str = "") -> list[dict[str, Any]]:
        """The company's own 8-K (with a material item) and 6-K filings accepted inside (start, t_move]."""
        from app.terminal.signals import MATERIAL_ITEMS

        sub = self.fetch.json(SEC_SUBMISSIONS.format(cik=int(cik)))
        r = (sub.get("filings") or {}).get("recent") or {}
        out = []
        for i, form in enumerate(r.get("form") or []):
            if form not in ("8-K", "8-K/A", "6-K"):
                continue
            try:
                at = _utc(datetime.fromisoformat(str(r["acceptanceDateTime"][i]).replace("Z", "+00:00")))
            except (KeyError, IndexError, ValueError):
                continue
            items = [x.strip() for x in str((r.get("items") or [""] * (i + 1))[i] or "").split(",") if x.strip()]
            what = [MATERIAL_ITEMS[x] for x in items if x in MATERIAL_ITEMS]
            if form.startswith("8-K") and not what:
                continue  # exhibits only (9.01) or a non-material item
            if not before_move(at, start, t_move):
                continue
            who = name or sub.get("name") or f"CIK {cik}"
            url = SEC_DOC.format(cik=int(cik), acc=str(r["accessionNumber"][i]).replace("-", ""), doc=r["primaryDocument"][i])
            out.append({"at": at, "title": f"{who} {form}" + (f": {'; '.join(what)}" if what else ""), "url": url, "source": "SEC EDGAR",
                        "cal": "sec", "phrase": f"{who}'s SEC filing" + (f" ({what[0]})" if what else "")})
        return sorted(out, key=lambda e: e["at"])

    def full_text(self, names: tuple[str, ...], start: datetime, t_move: datetime) -> list[dict[str, Any]]:
        """EDGAR full-text search for the name in 8-Ks/6-Ks filed in the window (a partner's release names the company); each hit's
        acceptance time is read from its filer's own submissions before it can count."""
        out: list[dict[str, Any]] = []
        for nm in names[:2]:
            d = self.fetch.json(EFTS.format(q=re.sub(r"[^A-Za-z0-9 .&-]", "", nm).replace(" ", "%20"), a=start.date().isoformat(), b=t_move.date().isoformat()))
            for h in ((d.get("hits") or {}).get("hits") or [])[:5]:
                src = h.get("_source") or {}
                cik = int(str((src.get("ciks") or ["0"])[0]) or 0)
                acc = str(h.get("_id") or "").split(":")[0]
                if not cik or not acc:
                    continue
                for e in self.filings(cik, start, t_move, re.sub(r"\s*\(CIK \d+\)", "", (src.get("display_names") or [""])[0]).strip()):
                    if acc.replace("-", "") in e["url"]:
                        out.append({**e, "cal": "efts"})
        return out

    # --- the resolver -------------------------------------------------------------------------------------------------------------

    def resolve(self, subject: str, cls: str, t_move: datetime, start: datetime, *, cik: int | None = None, names: tuple[str, ...] = (),
                no_single: bool = False) -> dict[str, Any]:
        t_move, start = _utc(t_move), _utc(start)
        searched: list[str] = []
        unavailable: list[str] = []
        if no_single:  # a multi-week drift has no single catalyst: said, never searched for
            return {"status": "none confirmed", "searched": [], "why": "a change over several weeks has no single catalyst"}
        steps: list[str] = (["sec", "efts"] if cik or names else []) + list(CLASS_CALENDARS.get(cls, CLASS_CALENDARS["macro"]))
        for step in steps:
            try:
                if step == "sec":
                    if not cik:
                        continue
                    ev = self.filings(int(cik), start, t_move, names[0] if names else "")
                elif step == "efts":
                    if not names:
                        continue
                    ev = self.full_text(names, start, t_move)
                else:
                    got = self.calendar(step, start, t_move)
                    if got is None:
                        unavailable.append(LABEL[step])
                        continue
                    rel = re.compile(RELEVANT.get(cls, MAJOR_RELEASES), re.I)
                    ev = [e for e in got if before_move(e["at"], start, t_move)
                          and (e["cal"] in ("ecb", "fed", "eia_wpsr", "eia_wngsr") or rel.search(e["title"]))]
            except Exception as e:  # noqa: BLE001
                from app.growth.primary import redact

                self.unavailable[step] = redact(f"{type(e).__name__}: {e}")[:160]
                unavailable.append(LABEL[step])
                continue
            searched.append(LABEL[step])
            if ev:
                hit = max(ev, key=lambda e: e["at"])  # the latest release before the move
                return {"status": "verified", "url": hit["url"], "source": hit["source"], "title": hit["title"], "at": hit["at"].isoformat(),
                        "phrase": hit["phrase"], "kind": hit["cal"], "searched": searched}
        leads = []
        for h in self.hints:  # secondary signals: a lead only, verified only when the item itself is a primary source
            try:
                at = _utc(h["at"]) if isinstance(h.get("at"), datetime) else _utc(datetime.fromisoformat(str(h.get("at"))))
            except (TypeError, ValueError):
                continue
            if not before_move(at, start, t_move) or not (set(h.get("subjects") or [subject]) & {subject, cls}):
                continue
            url = str(h.get("url") or "")
            host = re.sub(r"^https?://", "", url).split("/")[0].lower()
            if url.startswith("https://") and any(host == d or host.endswith("." + d) for d in PRIMARY_DOMAINS):
                return {"status": "verified", "url": url, "source": h.get("source") or host, "title": h.get("title") or "", "at": at.isoformat(),
                        "phrase": f"{h.get('source') or host}'s release", "kind": "primary_hint", "searched": searched + [LABEL["hints"]]}
            leads.append({"title": str(h.get("title") or "")[:160], "source": h.get("source"), "url": url})
        if self.hints:
            searched.append(LABEL["hints"])
        return {"status": "none confirmed", "searched": searched, "unavailable": unavailable, "leads": leads[:5]}


def checked_words(c: dict[str, Any]) -> str:
    """'the Fed, BLS and EIA' for the post's 'We checked ...: no confirmed catalyst.' line (plain words, no figures)."""
    names = list(dict.fromkeys(SHORT[k] for k, v in LABEL.items() if v in (c.get("searched") or []) and k in SHORT))
    if not names:
        return ""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def db_hints(db: Any, start: datetime, end: datetime, limit: int = 200) -> list[dict[str, Any]]:
    """News Desk stories in the window as hints (tier 0 = an official feed: a primary source; others are only leads)."""
    if db is None:
        return []
    try:
        from sqlalchemy import select

        from app.models.newsdesk import NdStory

        rows = db.scalars(select(NdStory).where(NdStory.published_at >= start, NdStory.published_at <= end).limit(limit))
        return [{"title": s.title, "url": s.link, "source": s.source, "at": s.published_at, "tier": s.tier, "subjects": ["macro"]} for s in rows]
    except Exception:  # noqa: BLE001 - hints are optional
        return []
