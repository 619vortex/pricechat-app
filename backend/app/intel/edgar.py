"""Every company's filings, not a watchlist (2026-12-20): the SEC's own list of what has just been accepted, read in the shadow newsroom.

    items()      8-Ks whose item numbers can be news, for official_finds (the model reads the filing, the caption is checked against it)
    insiders()   open-market purchases and very large sales by directors and officers, from the Form 4 itself
    stakes()     a new holder of more than 5% (Schedule 13D)
    quarters()   what a new 10-Q or 10-K does to a company's own history: first loss in years, first fall in revenue, a turn to profit

Which companies: the SEC's company list is ordered by market value, so a company's place in it is its size (no price is read or used).
What is computed is computed here from the filing, never by a model. EDGAR is public; at most 5 requests a second, by the shared client."""

from __future__ import annotations

import html
import io
import logging
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.intel.official import Feed, ITEMS_8K, REVENUE, WATCH, _money
from app.intel.official import company_name as _sec_name

log = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")
BROWSE = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type={form}&count=100&start={start}&output=atom"
PAGES = 45  # the list holds about two business days
NEWS_8K = {**{k: v for k, v in ITEMS_8K.items() if k != "8.01"}, "8.01": "other event", "1.02": "end of a material agreement", "1.05": "cybersecurity incident", "3.01": "notice of delisting",
           "4.01": "change of auditor", "5.01": "change of control"}
GRAVE = {"1.03", "1.05", "4.02", "5.01"}  # news at a smaller company too
BIG, MIDDLE = 1200, 3500  # places in the list
_ENTRY = re.compile(r"<entry>.*?</entry>", re.S)


def company_name(sec_name: str) -> str:
    """A name in capitals is put in title case; its short words without a vowel, or of three letters, are initials ("KLA", "JBS", "IES Holdings")."""
    plain = re.sub(r"\s*/[A-Z]{2,3}/?\s*$", "", sec_name).strip()
    out = _sec_name(plain)
    own = " ".join(plain.split()[:len(out.split())])
    if own and not own.isupper():  # the company's own capitals
        return re.sub(r"(\s+&|[,.])+$", "", own)
    out = re.sub(r"\s+&$", "", out)
    common = {"NEW", "OLD", "THE", "AND", "OF", "SUN", "AIR", "BIG", "RED", "ONE", "OIL", "GAS", "SEA", "KEY", "CAR", "ART", "BAY", "LAS", "LOS", "SAN"}
    return " ".join(w.upper() if w.upper() not in common and (len(w) <= 3 and w.isalpha() and i == 0 or len(w) <= 4 and w.isalpha() and not re.search(r"[aeiouy]", w, re.I)) else w for i, w in enumerate(out.split()))


def universe(fetch: Any) -> dict[int, tuple[int, str, str]]:
    """{CIK: (place by size, main ticker, name)}."""
    out: dict[int, tuple[int, str, str]] = {}
    for x in fetch.json("https://www.sec.gov/files/company_tickers.json").values():
        out.setdefault(int(x["cik_str"]), (len(out) + 1, str(x["ticker"]), str(x["title"])))
    if len(out) < 4000:
        raise RuntimeError(f"the SEC's company list has only {len(out)} companies")
    return out


def recent(fetch: Any, form: str, since: datetime, seen: set[str]) -> list[dict[str, Any]]:
    """Newly accepted filings of one form, newest first, back to `since`: {accn, cik, name, role, items, at, folder}. One row per filer."""
    out: list[dict[str, Any]] = []
    for page in range(PAGES):
        entries = _ENTRY.findall(fetch.text(BROWSE.format(form=form.replace(" ", "+"), start=page * 100)))
        last = None
        for e in entries:
            m = re.search(r"<title>(.+?) - (.+?) \((\d{10})\) \((.+?)\)</title>", e)
            at, accn = re.search(r"<updated>(.+?)</updated>", e), re.search(r"accession-number=([\d-]+)", e)
            if not (m and at and accn):
                continue
            last = datetime.fromisoformat(at[1]).astimezone(timezone.utc)
            if m[1] == form and last >= since and accn[1] not in seen:
                cik = int(m[3])
                out.append({"accn": accn[1], "cik": cik, "name": html.unescape(m[2]), "role": m[4], "items": re.findall(r"Item (\d\.\d\d)", e), "at": last,
                            "folder": f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn[1].replace('-', '')}/"})
        if len(entries) < 80 or (last and last < since):
            break
    return out


def day(fetch: Any, form: str, d: date) -> list[dict[str, Any]]:
    """The same from the SEC's index of one past day (for benchmarks and long outages). Its times are filled in from the filing."""
    raw = fetch.text(f"https://www.sec.gov/Archives/edgar/daily-index/{d.year}/QTR{(d.month + 2) // 3}/form.{d:%Y%m%d}.idx")
    out = []
    for line in raw.splitlines():
        m = re.match(r"(\S.*?)\s{2,}(.+?)\s{2,}(\d+)\s+\d{8}\s+edgar/data/\d+/([\d-]+)\.txt", line)
        if m and m[1] == form:
            out.append({"accn": m[4], "cik": int(m[3]), "name": m[2], "role": "", "items": [], "at": None, "folder": f"https://www.sec.gov/Archives/edgar/data/{int(m[3])}/{m[4].replace('-', '')}/"})
    return out


def submission(fetch: Any, f: dict[str, Any]) -> str:
    """The whole filing as one text, for the small structured forms."""
    return str(fetch.text(f"{f['folder']}{f['accn']}.txt"))


def accepted(text: str) -> datetime | None:
    m = re.search(r"<ACCEPTANCE-DATETIME>(\d{14})", text)
    return datetime.strptime(m[1], "%Y%m%d%H%M%S").replace(tzinfo=NY).astimezone(timezone.utc) if m else None


# --- 8-K ------------------------------------------------------------------------------------------------------------------------------


def wanted(f: dict[str, Any], uni: dict[int, tuple[int, str, str]]) -> bool:
    place, tick, _ = uni.get(f["cik"], (10**6, "", ""))
    got = set(f["items"]) & set(NEWS_8K)
    if f["at"] is None and place <= MIDDLE:  # from a day index: its items aren't known before its page is read
        return tick not in WATCH
    return tick not in WATCH and bool(got) and (place <= BIG or place <= MIDDLE and bool(got & GRAVE))  # the 42 of WATCH have their own lane


def complete(fetch: Any, f: dict[str, Any]) -> str:
    """The filing's own index page; fills in what the day index leaves out (accepted when, which items)."""
    page = str(fetch.text(f"{f['folder']}{f['accn']}-index.htm"))
    if f["at"] is None and (m := re.search(r"Accepted</div>\s*<div[^>]*>(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", page)):
        f["at"] = datetime.fromisoformat(m[1]).replace(tzinfo=NY).astimezone(timezone.utc)
    f["items"] = f["items"] or list(dict.fromkeys(re.findall(r"Item (\d\.\d\d)", page)))
    return page


def since_outage(fetch: Any, form: str, since: datetime, now: datetime, seen: set[str]) -> list[dict[str, Any]]:
    """recent(), and from the day indexes whatever is older than the live list reaches: nothing is lost after a long stop."""
    rows = recent(fetch, form, since, seen)
    reach = min((r["at"] for r in rows), default=now).astimezone(NY).date()
    have, d = {r["accn"] for r in rows}, since.astimezone(NY).date()
    while d <= reach and now - since > timedelta(hours=30):
        if d.weekday() < 5:
            try:
                rows += [r for r in day(fetch, form, d) if r["accn"] not in have and r["accn"] not in seen]
            except Exception as e:  # noqa: BLE001 - a holiday, or today's index not made yet
                log.info("edgar: no index for %s: %s", d, type(e).__name__)
        d += timedelta(days=1)
    return rows


def items(fetch: Any, rows: list[dict[str, Any]], uni: dict[int, tuple[int, str, str]], seen: set[str], *, limit: int = 40) -> list[dict[str, Any]]:
    """The 8-Ks worth reading as items for official_finds. Each needs one request, for the address of the filing itself."""
    out = []
    for f in [r for r in rows if wanted(r, uni)][:limit]:
        place, tick, title = uni[f["cik"]]
        try:
            m = re.search(r'href="(?:/ix\?doc=)?(/Archives/edgar/data/[^"]+?\.htm)"[^>]*>[^<]*</a>.*?<td[^>]*>8-K</td>', complete(fetch, f), re.S)
        except Exception as e:  # noqa: BLE001 - asked again on the next pass
            log.info("edgar: %s: %s", f["accn"], type(e).__name__)
            continue
        seen.add(f["accn"])
        if not m or f["at"] is None or not wanted(f, uni):
            continue
        name, url = company_name(title), "https://www.sec.gov" + m[1]
        what = ", ".join(NEWS_8K[i] for i in f["items"] if i in NEWS_8K)
        out.append({"at": f["at"], "title": f"{name} 8-K: {what}", "url": url, "summary": f"{name} ({tick}) is number {place} of US-listed companies by market value.", "timed": True, "ticker": tick, "name": name,
                    "feed": Feed(f"8k:{tick}", f"{name} 8-K, SEC", url, "sec_edgar", "")})
    return out


IMPORTANCE = """
This is a company's filing. importance: a takeover or sale above $10 billion 9, above $1 billion 8, a bankruptcy or past accounts withdrawn at a known company 8, a large company's chief
executive leaving at once 7, results of a top-100 company 8, of a top-500 company 7, of a smaller one 6 when something is unusual and 4 when not, a large cyber attack 7, a large layoff or
closure 7, a buyback or order above $1 billion 7, a planned change of another executive 4, a director elected 1, a loan, credit agreement, bond or share sale programme 2, a meeting, vote,
bylaw or regular dividend 1, the approval or closing of a deal that was announced before one less than the deal itself. A company nobody outside its trade knows scores two less. Name the company as it calls itself. Give the amount when there is one. Say what an authority or partner is when its name
alone would mean nothing to a reader ("Australia's foreign investment board", not its initials), and whether money is paid now or only promised. Results need a figure: sales or profit, with the change on a year earlier when the document gives it."""


# --- insiders (Form 4) ----------------------------------------------------------------------------------------------------------------


def _v(x: str, tag: str) -> str:
    m = re.search(rf"<{tag}>\s*(?:<value>)?\s*([^<]*?)\s*<", x)
    return html.unescape(m[1]).strip() if m else ""


def form4(text: str) -> dict[str, Any] | None:
    """{cik, ticker, issuer, owners: [(name, role)], plan, buys, sells: [(day, shares, dollars)]}: open-market trades in shares only."""
    m = re.search(r"<ownershipDocument>.*?</ownershipDocument>", text, re.S)
    if not m:
        return None
    x, buys, sells, held = m[0], [], [], None
    for t in re.findall(r"<nonDerivativeTransaction>.*?</nonDerivativeTransaction>", x, re.S):
        code = _v(t, "transactionCode")
        try:
            n, p, d = float(_v(t, "transactionShares")), float(_v(t, "transactionPricePerShare") or 0), date.fromisoformat(_v(t, "transactionDate")[:10])
        except ValueError:
            continue
        if code in ("P", "S") and n > 0 and p > 0:
            (buys if code == "P" else sells).append((d, n, n * p))
        if code == "P" and re.fullmatch(r"[\d.]+", left := _v(t, "sharesOwnedFollowingTransaction")):
            held = float(left)
    owners, raw = [], []
    for o in re.findall(r"<reportingOwner>.*?</reportingOwner>", x, re.S):
        yes = lambda tag, o=o: _v(o, tag).lower() in ("1", "true")
        role = _title(_v(o, "officerTitle")) if yes("isOfficer") else "director" if yes("isDirector") else "holder" if yes("isTenPercentOwner") else "other"
        owners.append((_person(_v(o, "rptOwnerName")), role))
        raw.append((_v(o, "rptOwnerName"), role))
    entities = [p for (p, _), (r, _) in zip(owners, raw) if ENTITY.search(r)]
    return {"cik": int(_v(x, "issuerCik") or 0), "ticker": _v(x, "issuerTradingSymbol").upper(), "issuer": _v(x, "issuerName"), "owners": owners, "plan": _v(x, "aff10b5One").lower() in ("1", "true"), "entities": entities, "firm": firm(raw), "buys": buys, "sells": sells, "held": held}


def _title(t: str) -> str:
    low = t.lower()
    for rx, word in ((r"chief executive|\bceo\b", "chief executive"), (r"chief financial|\bcfo\b", "finance chief"), (r"chief operating|\bcoo\b", "operating chief"), (r"^(executive )?chair", "chair"), (r"president", "president")):
        if re.search(rx, low) and not re.search(r"vice pres|\bvp\b|\bevp\b|\bsvp\b", low):
            return word
    return "officer"


def _person(n: str) -> str:
    """"HUANG JEN HSUN" and "Abell Alexander I." come surname first; a firm stays as it is."""
    if re.search(r"(?i)\b(l\.?l?\.?p|l\.?l\.?c|inc|corp|trust|fund|partners|capital|holdings?|ltd|group|management|co|gp)\b", n):
        n = re.sub(r"(?i)[\s,]*(\(gp\)|\bl\.?l?\.?p\.?|\bl\.?l\.?c\.?)(?=[\s,]|$)", "", n).strip()  # "SLTA V (GP), L.L.C."
        return re.sub(r"\b(?!(?!S[CPT][HLR]|[CPST]HR)[^AEIOUY\W]{3}|[IVX]+\b)[A-Z]{2,}|\b(?:LTD|CORP)\b", lambda m: m[0].capitalize(), n) if n.isupper() else n
    p = [w for w in n.replace(",", " ").split() if not re.fullmatch(r"(?i)[a-z]\.?|jr\.?|sr\.?|i{2,3}|iv|dr\.?|mr\.?", w)]
    p = p[1:2] + p[:1] if len(p) > 1 else p
    return " ".join(w if not (w.isupper() or w.islower()) else w.capitalize() for w in p)


ENTITY = re.compile(r"(?i)\b(l\.?l?\.?p|l\.?l\.?c|inc|corp|trust|fund|partners|capital|holdings?|ltd|group|management|co|gp|aggregator|investors|associates)\b")


def firm(owners: list[tuple[str, str]]) -> str:
    """The firm behind a filing's entities, when the filing itself shows it: the leading name most of its reporting entities share, the
    longer one on a tie ("Silver Lake Partners IV", "Silver Lake Group", "Silver Lake Technology Associates IV" -> "Silver Lake"). ""
    when no two share one."""
    stop = re.compile(r"[IVX]+,?|\(?gp\)?,?|l\.?l?\.?[pc]\.?,?|inc\.?,?", re.I)
    count: dict[str, int] = {}
    for n, _ in owners:
        if not ENTITY.search(n):
            continue
        words = n.split()
        for k in range(1, len(words) + 1):
            if stop.fullmatch(words[k - 1]):
                break
            count[" ".join(words[:k]).rstrip(",").lower()] = count.get(" ".join(words[:k]).rstrip(",").lower(), 0) + 1
    shared = [(c, len(p), p) for p, c in count.items() if c >= 2 and len(p) >= 4]
    if not shared:
        return ""
    p = max(shared)[2]
    original = next(" ".join(n.split()[: len(p.split())]).rstrip(",") for n, _ in owners if n.lower().startswith(p))
    return original.title() if original.isupper() else original


def named(who: str, f4: dict[str, Any]) -> str:
    """An entity told by the firm its own filing shows behind it: "Silver Lake (through SLTA IV)". A person, or an entity whose name already
    says the firm, as it is."""
    f = f4.get("firm") or ""
    return f"{f} (through {who})" if f and who in (f4.get("entities") or ()) and f.lower() not in who.lower() else who


BUY_ONE, BUY_MANY, MANY, SOLD, BUY_HOLDER = 1_000_000, 500_000, 3, 100_000_000, 10_000_000
FUND = re.compile(r"\b(fund|credit opportunities|lending|bdc|income trust|municipal)\b", re.I)  # its manager buying its units is housekeeping
WINDOW = 14  # days in which several insiders' purchases count as one story


COUNT = {3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine"}


def insider_series(cik: int) -> str:
    return f"ins:{cik}"


def insider_find(f4: dict[str, Any], f: dict[str, Any], others: list[dict[str, Any]], history: list[tuple[date, float]], first_day: date | None, uni: dict[int, tuple[int, str, str]]) -> dict[str, Any] | None:
    """One purchase or a run of them as a find, or None. others: earlier purchases at the company in the window ({who, role, usd, day}); history: dollars bought
    per day by its directors and officers, before this filing; first_day: where this company's own record starts."""
    place, tick, title = uni.get(f4["cik"], (10**6, "", ""))
    if place > MIDDLE or not f4["owners"] or FUND.search(title):
        return None
    name, (who, role) = company_name(title), f4["owners"][0]
    inside = [o for o in f4["owners"] if o[1] not in ("holder", "other")]
    usd = sum(x[2] for x in f4["buys"])
    when = max((x[0] for x in f4["buys"]), default=None)
    base = {"at": f["at"], "fresh": False, "major": False, "flag": "", "sources": [f"{name} Form 4, SEC"], "licences": ["sec_edgar"], "url": f["folder"] + f["accn"] + "-index.htm", "kind": "insider"}
    if usd and inside and when:
        who, role = inside[0]
        usd += sum(o["usd"] for o in others if o["who"] == who and 0 <= (when - o["day"]).days <= WINDOW)  # one buyer, several forms
        others = [o for o in others if o["who"] != who]
        people = {o["who"] for o in others if (when - o["day"]).days <= WINDOW} | {who}
        total = usd + sum(o["usd"] for o in others if (when - o["day"]).days <= WINDOW)
        run = len(people) >= MANY and total >= BUY_MANY
        if not run and usd < BUY_ONE:
            return None
        amount = total if run else usd
        before = [(d, v) for d, v in history if d < when - timedelta(days=WINDOW if run else 0)]
        beyond = next((d for d, v in sorted(before, reverse=True) if v >= amount), None)
        start = beyond or first_day
        long_ago = start is not None and (when - start).days >= (180 if beyond else 365)
        rec = "" if not long_ago else f", the largest insider purchase there since {start:%B %Y}" if beyond and not run else f", the most since at least {start:%B %Y}"
        if run:
            text = f"{COUNT.get(len(people), len(people))} {name} insiders buy {usd_words(total)} of its shares within {WINDOW} days"
        else:
            text = f"{name} {role} {named(who, f4)} buys {usd_words(usd)} of the company's shares" + (" under a plan set in advance" if f4["plan"] else "")
        hist = sorted([*[(d.isoformat(), v) for d, v in history if when - timedelta(days=5 * 365) <= d < when], (when.isoformat(), amount)])
        return {**base, "key": f"insider:{f4['cik']}:{'run' if run else who}", "size": amount, "text": text + rec + ".",
                "trigger": {"kind": "filing", "subject": tick, "ticker": tick, "name": name, "cls": "stock", "at": f["at"].isoformat(),
                            "chart": {"type": "bars", "title": f"{name}: shares bought by its directors and officers", "unit": "$", "note": "Open-market purchases by day, SEC Form 4", "rows": hist[-40:]} if len(hist) > 1 else None},
                "evidence": {"usd": amount, "people": sorted(people), "role": role, "place": place, "record_since": start.isoformat() if long_ago and start else None, "plan": f4["plan"]}}
    if usd and when and not inside and role == "holder":  # somebody who already owns more than a tenth
        usd += sum(o["usd"] for o in others if o["who"] == who and 0 <= (when - o["day"]).days <= WINDOW)
        if usd < BUY_HOLDER:
            return None
        firm = re.sub(r"(?i),?\s+(inc|corp|ltd|l\.?l\.?c|l\.?p)\.?$", "", who)
        now = f", raising its stake to {f4['held'] / 1e6:.1f} million shares" if (f4.get("held") or 0) >= 1e6 and len(f4["owners"]) == 1 else ""
        return {**base, "key": f"insider:{f4['cik']}:{who}", "size": usd, "text": f"{firm} buys {usd_words(usd)} more of {name}{now}. It already held over 10% of the company.",
                "trigger": {"kind": "filing", "subject": tick, "ticker": tick, "name": name, "cls": "stock", "at": f["at"].isoformat()}, "evidence": {"usd": usd, "people": [who], "role": "holder", "place": place}}
    sold = sum(x[2] for x in f4["sells"])
    if sold >= SOLD and inside:
        who, role = inside[0]
        plan = " under a plan set in advance" if f4["plan"] else ""
        return {**base, "key": f"insider:{f4['cik']}:sale:{who}", "size": sold, "text": f"{name} {role} {named(who, f4)} sells {usd_words(sold)} of the company's shares{plan}.",
                "trigger": {"kind": "filing", "subject": tick, "ticker": tick, "name": name, "cls": "stock", "at": f["at"].isoformat()}, "evidence": {"usd": sold, "role": role, "place": place, "plan": f4["plan"]}}
    return None


def usd_words(v: float) -> str:
    return f"${v / 1e9:.1f} billion" if v >= 1e9 else f"${v / 1e6:.1f} million" if v >= 1e6 else f"${round(v, -3):,.0f}"


def past_purchases(fetch: Any, quarter: str) -> tuple[list[tuple[str, date, float]], dict[int, date]]:
    """[(series, day, dollars)] bought on the open market by directors and officers in one quarter ("2026q3"), from the SEC's data set, and the day of each
    company's first insider form in it: before a company's insiders had to report, there is no record to compare with."""
    root = "datastandardsinnovation" if quarter >= "2026q2" else "structureddata"
    z = zipfile.ZipFile(io.BytesIO(fetch.bytes(f"https://www.sec.gov/files/{root}/data/insider-transactions-data-sets/{quarter}_form345.zip")))

    def table(name: str) -> Any:
        with z.open(name) as fh:
            head = fh.readline().decode().rstrip("\n\r").split("\t")
            for line in fh:
                yield dict(zip(head, line.decode("utf-8", "replace").rstrip("\n\r").split("\t")))
    subs, filed = {}, {}
    for r in table("SUBMISSION.tsv"):
        if r["DOCUMENT_TYPE"] == "4":
            c = subs[r["ACCESSION_NUMBER"]] = int(r["ISSUERCIK"])
            try:
                d = datetime.strptime(r["FILING_DATE"], "%d-%b-%Y").date()
            except ValueError:
                continue
            filed[c] = min(filed.get(c, d), d)
    who = {r["ACCESSION_NUMBER"] for r in table("REPORTINGOWNER.tsv") if re.search(r"Director|Officer", r["RPTOWNER_RELATIONSHIP"])}
    out: dict[tuple[int, date], float] = {}
    for r in table("NONDERIV_TRANS.tsv"):
        a = r["ACCESSION_NUMBER"]
        if r["TRANS_CODE"] == "P" and a in subs and a in who:
            try:
                d, v = datetime.strptime(r["TRANS_DATE"], "%d-%b-%Y").date(), float(r["TRANS_SHARES"]) * float(r["TRANS_PRICEPERSHARE"])
            except ValueError:
                continue
            if 0 < v < 2e10 and date(2000, 1, 1) < d <= date.today():
                out[(subs[a], d)] = out.get((subs[a], d), 0.0) + v
    return [(insider_series(c), d, v) for (c, d), v in out.items()], filed


# --- a new large holder (Schedule 13D) --------------------------------------------------------------------------------------------------


def _issuer(text: str) -> int:
    return int(_v(text, "issuerCIK") or _v(text, "issuerCik") or 0)


def holdings(text: str) -> list[tuple[float, str]]:
    """(percent, name) of every person in a Schedule 13D: one that has just passed its shares on stands there with 0%."""
    return [(float(p[1]), html.unescape(w[1])) for b in re.findall(r"<reportingPersonInfo>.*?</reportingPersonInfo>", text, re.S)
            if (p := re.search(r"<percentOfClass>\s*([\d.]+)", b)) and (w := re.search(r"<reportingPersonName>\s*([^<]+?)\s*<", b))]


def holder_name(raw: str) -> str:
    return re.sub(r"(?i)[,.]?\s+(limited|ltd|l\.?l?\.?p|llc|inc|corp(oration)?|s\.?\s?[aà]\s?\.?r\.?\s?l|s\.a|n\.v|b\.v)\.?$", "", raw.title() if raw.isupper() else raw)


def stake(text: str, f: dict[str, Any], uni: dict[int, tuple[int, str, str]]) -> dict[str, Any] | None:
    issuer = _issuer(text)
    place, tick, title = uni.get(issuer, (10**6, "", ""))
    each = holdings(text)
    pct = [p for p, _ in each]
    if place > MIDDLE or not pct or not 5 <= max(pct) <= 100:
        return None
    name, holder = company_name(title), next(w for p, w in each if p == max(pct))
    merger = re.search(r"(?i)agreement and plan of merger|merger agreement|merger consideration", _v(text, "fundsSource"))
    holder = holder_name(holder)
    at = f["at"] or accepted(text)
    return {"key": f"stake:{issuer}:{holder[:40]}", "size": max(pct), "kind": "stake", "at": at, "fresh": True, "major": False, "flag": "", "text": f"{holder} reports {'an' if re.match(r"8|1[18](\D|$)", f"{max(pct):g}") else 'a'} {max(pct):g}% stake in {name}{', received through a merger' if merger else ''}.",
            "sources": [f"{name} Schedule 13D, SEC"], "licences": ["sec_edgar"], "url": f["folder"] + f["accn"] + "-index.htm",
            "trigger": {"kind": "filing", "subject": tick, "ticker": tick, "name": name, "cls": "stock", "at": at.isoformat()}, "evidence": {"percent": max(pct), "holder": holder, "place": place, "event": _v(text, "dateOfEvent"), "merger": bool(merger)}}


# --- a large holder's stake moves (Schedule 13D/A) ------------------------------------------------------------------------------------------
# An amendment states only the stake as it is now. What it was comes from the same holder's filing before it on the same company.

EARLIER = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=SCHEDULE+13D&dateb=&owner=include&count=40&output=atom"
STEPS = (5, 10, 15, 20, 25, 50)  # a stake passing one of these is news whatever the size of the step
MOVE = 2.0  # points: a smaller move that crosses no step is housekeeping


def earlier(fetch: Any, issuer: int, accn: str, holder: str, *, tries: int = 4) -> tuple[float, str] | None:
    """(percent, accession) of `holder` in the newest Schedule 13D or 13D/A on this company filed before `accn`, or None."""
    rows = [(m[1], d[1]) for e in _ENTRY.findall(fetch.text(EARLIER.format(cik=issuer)))
            if (m := re.search(r"accession-n[a-z]*>\s*([\d-]+)", e)) and (d := re.search(r"<filing-date>([^<]+)", e))]
    order = [a for a, _ in rows]
    older = order[order.index(accn) + 1:] if accn in order else [a for a, _ in rows if a < accn]
    for a in older[:tries]:
        try:
            text = fetch.text(f"https://www.sec.gov/Archives/edgar/data/{issuer}/{a.replace('-', '')}/{a}.txt")
        except Exception as e:  # noqa: BLE001 - not this one: no story rather than a guessed one
            log.info("edgar: earlier 13D %s: %s", a, type(e).__name__)
            return None
        mine = [p for p, w in holdings(str(text)) if holder_name(w).casefold() == holder.casefold()]
        if mine:
            return max(mine), a
    return None


def moved(text: str, f: dict[str, Any], uni: dict[int, tuple[int, str, str]], before: tuple[float, str] | None) -> dict[str, Any] | None:
    """A 13D/A whose holder crossed a step (5, 10, 15, 20, 25, 50%) or moved by MOVE points since their last filing: told with both figures."""
    issuer = _issuer(text)
    place, tick, title = uni.get(issuer, (10**6, "", ""))
    each = holdings(text)
    if place > MIDDLE or not each or before is None:
        return None
    now_pct, raw = max(each)
    was, earlier_accn = before
    lo, hi = sorted((was, now_pct))
    crossed = [x for x in STEPS if lo < x <= hi]
    if not crossed and abs(now_pct - was) < MOVE or not 0 <= now_pct <= 100:
        return None
    name, holder = company_name(title), holder_name(raw)
    # "rises", not "raises": a buyback or a new issue moves a stake as surely as a trade does, and a person and a firm read alike
    if now_pct < 5:
        line = f"{holder}'s stake in {name} falls below 5%, to {now_pct:g}% from {was:g}%."
    else:
        line = f"{holder}'s stake in {name} {'rises' if now_pct > was else 'falls'} to {now_pct:g}%, from {was:g}%."
    at = f["at"] or accepted(text)
    return {"key": f"stake:{issuer}:{holder[:40]}:{now_pct:g}", "size": max(now_pct, was), "kind": "stake", "at": at, "fresh": True, "major": False, "flag": "",
            "text": line, "sources": [f"{name} Schedule 13D/A, SEC"], "licences": ["sec_edgar"], "url": f["folder"] + f["accn"] + "-index.htm",
            "trigger": {"kind": "filing", "subject": tick, "ticker": tick, "name": name, "cls": "stock", "at": at.isoformat()},
            "evidence": {"percent": now_pct, "before": was, "earlier_filing": earlier_accn, "crossed": crossed, "holder": holder, "place": place, "event": _v(text, "dateOfEvent")}}


# --- a quarter against the company's own history ----------------------------------------------------------------------------------------


# Days a reported period spans. Calendar quarters run 90 days; a 52/53-week year has 12- and 16-week quarters (Costco: 12, 12, 12 and 16
# weeks, so its first nine months are 36 weeks, 252 days; Kroger: 16, 12, 12, 12). Narrower spans dropped those quarters, and the hole
# they left cut such a company's history short. A 53-week year's 17-week quarter (119 days) stays a hole: wider, and the four-month
# periods some companies report would pass for quarters.
SPANS = {3: (80, 115), 9: (245, 290), 12: (350, 380)}


def quarterly(facts: dict[str, Any], tags: tuple[str, ...]) -> list[tuple[date, float]]:
    """Every quarter's figure, oldest first. A fourth quarter is the year less its first nine months, unless the year was restated: a company that
    sold a business gives the year without it, and the nine months on the old basis then leave a wrong, even negative, quarter. That quarter stays
    a hole, so a series starts after the change. The tag whose figures run latest is used."""
    best: list[tuple[date, float]] = []
    for tag in tags:
        rows = (((facts.get("facts") or {}).get("us-gaap") or {}).get(tag) or {}).get("units", {}).get("USD", [])
        by: dict[int, dict[tuple[date, date], float]] = {3: {}, 9: {}, 12: {}}
        changed = set()
        for r in sorted((r for r in rows if r.get("start")), key=lambda r: r.get("filed") or ""):  # a later filing corrects an earlier one
            a, b = date.fromisoformat(r["start"]), date.fromisoformat(r["end"])
            n = next((k for k, (lo, hi) in SPANS.items() if lo <= (b - a).days <= hi), None)
            if n:
                v = float(r["val"])
                if n == 12 and abs(by[12].get((a, b), v) - v) > 0.005 * abs(v):
                    changed.add((a, b))
                by[n][(a, b)] = v
        q = {b: v for (_, b), v in by[3].items()}
        for (a, b), v in by[12].items():
            nine = next((w for (a9, b9), w in by[9].items() if abs((a9 - a).days) <= 5 and SPANS[3][0] <= (b - b9).days <= SPANS[3][1]), None)
            if nine is not None and (a, b) not in changed and not (tag in REVENUE and v <= nine) and not any(abs((b - x).days) <= 5 for x in q):
                q[b] = v - nine
        s = sorted(q.items())
        if s and (not best or s[-1][0] > best[-1][0] or s[-1][0] == best[-1][0] and len(s) > len(best)):
            best = s
    return best


def _unbroken(s: list[tuple[date, float]]) -> list[tuple[date, float]]:
    """The newest run of quarters without a hole."""
    i = len(s) - 1
    while i > 0 and SPANS[3][0] <= (s[i][0] - s[i - 1][0]).days <= SPANS[3][1]:
        i -= 1
    return s[i:]


STREAK = 8  # quarters: two years of one sign before a change of it is news


def quarter_story(name: str, rev: list[tuple[date, float]], net: list[tuple[date, float]]) -> tuple[str, dict[str, Any], list[tuple[date, float]]] | None:
    """(sentence, evidence, series for the chart) when a new quarter breaks a company's own pattern, else None."""
    net, rev = _unbroken(net), _unbroken(rev)
    if len(net) > STREAK:
        d, v = net[-1]
        k = next((i for i, (_, x) in enumerate(reversed(net[:-1])) if (x < 0) == (v < 0)), None)  # quarters since the last one of this sign
        past = net[-2][0] if k is None else net[-2 - k][0]
        if (k is None or k >= STREAK) and v != 0:
            n = len(net) - 1 if k is None else k
            since = f"its first since {past:%B %Y}" if k is not None else f"its first in at least {n // 4} years"
            return (f"{name} reports a quarterly {'loss' if v < 0 else 'profit'} of {_money(abs(v))}, {since}.", {"what": "first loss" if v < 0 else "first profit", "value": v, "quarters": n, "end": d.isoformat()}, net)
    if len(rev) > STREAK + 4 and all(x > 0 for _, x in rev[-STREAK - 5:]):
        yoy = [(rev[i][0], rev[i][1] / rev[i - 4][1] - 1) for i in range(4, len(rev))]
        d, g = yoy[-1]
        if len(yoy) > STREAK and g <= -0.01:
            k = next((i for i, (_, x) in enumerate(reversed(yoy[:-1])) if x < 0), None)
            if k is None or k >= STREAK:
                since = f"the first fall since {yoy[-2 - k][0]:%B %Y}" if k is not None else f"the first fall in at least {(len(yoy) - 1) // 4} years"
                return f"{name} quarterly revenue falls {abs(g) * 100:.0f}% to {_money(rev[-1][1])}, {since}.", {"what": "first fall in revenue", "value": rev[-1][1], "change": g, "end": d.isoformat()}, rev
        back = next((i for i, (_, x) in enumerate(reversed(yoy[:-1])) if x >= g), None)
        n = len(yoy) - 1 if back is None else back
        if g >= 0.25 and n >= 12:
            since = f"its fastest growth since {yoy[-2 - back][0]:%B %Y}" if back is not None else f"its fastest growth in at least {n // 4} years"
            return f"{name} quarterly revenue rises {g * 100:.0f}% to {_money(rev[-1][1])}, {since}.", {"what": "fastest growth", "value": rev[-1][1], "change": g, "end": d.isoformat()}, rev
    return None


def quarter_find(fetch: Any, f: dict[str, Any], form: str, uni: dict[int, tuple[int, str, str]], *, biggest: int = 2000) -> dict[str, Any] | None:
    place, tick, title = uni.get(f["cik"], (10**6, "", ""))
    if place > biggest:
        return None
    facts = fetch.json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{f['cik']:010d}.json")
    rev, net = quarterly(facts, REVENUE), quarterly(facts, ("NetIncomeLoss", "ProfitLoss"))
    newest = max((s[-1][0] for s in (rev, net) if s), default=None)
    if newest is None or (f["at"].date() - newest).days > 130:  # the facts don't hold this filing yet
        return None
    name = company_name(title)
    got = quarter_story(name, rev, net)
    if not got:
        return None
    text, ev, series = got
    net_chart = series[-1] == net[-1] if net else False
    return {"key": f"quarter:{f['cik']}:{newest}", "size": abs(ev["value"]), "kind": "quarter", "at": f["at"], "fresh": False, "major": False, "flag": "", "text": text, "sources": [f"{name} {form}, SEC"], "licences": ["sec_edgar"],
            "url": f["folder"] + f["accn"] + "-index.htm",
            "trigger": {"kind": "filing", "subject": tick, "ticker": tick, "name": name, "cls": "stock", "at": f["at"].isoformat(),
                        "chart": {"type": "bars", "title": f"{name}: {'net profit or loss' if net_chart else 'revenue'} by quarter", "unit": "$", "note": f"Company reports to the SEC. Last bar: quarter to {series[-1][0]:%d %B %Y}",
                                  "rows": [(d.isoformat(), v) for d, v in series[-20:]]}},
            "evidence": {**ev, "place": place, "form": form, "period_end": newest.isoformat()}}


def background(fetch: Any, cik: int, name: str) -> dict[str, Any] | None:
    """What the company is worth knowing by, from its own reports: {line, chart}. The line: last year's revenue and profit; the chart: revenue by quarter."""
    facts = fetch.json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")
    rev, net = _unbroken(quarterly(facts, REVENUE)), _unbroken(quarterly(facts, ("NetIncomeLoss", "ProfitLoss")))
    if len(rev) < 5 or (date.today() - rev[-1][0]).days > 200 or min(v for _, v in rev[-4:]) <= 0:
        return None
    year, line = sum(v for _, v in rev[-4:]), ""
    line = f"{name} had revenue of {_money(year)} in the four quarters to {rev[-1][0]:%B %Y}"
    if len(net) >= 4 and net[-1][0] == rev[-1][0]:
        n = sum(v for _, v in net[-4:])
        if abs(n) >= 1e6:  # "a net loss of $0 million" was written once
            line += f" and a net {'profit' if n > 0 else 'loss'} of {_money(abs(n))}"
    return {"line": line + ".", "year": year, "chart": {"type": "bars", "title": f"{name}: revenue by quarter", "unit": "$", "note": f"Company reports to the SEC. Last bar: quarter to {rev[-1][0]:%d %B %Y}",
                                                        "rows": [(d.isoformat(), v) for d, v in rev[-20:]]}}


__all__ = ["BIG", "background", "complete", "since_outage", "IMPORTANCE", "MIDDLE", "accepted", "day", "earlier", "form4", "holder_name", "holdings", "moved", "insider_find", "insider_series", "items", "past_purchases", "quarter_find", "quarter_story", "quarterly", "recent", "stake", "submission", "universe", "wanted"]
