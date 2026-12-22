"""/insider and /filings for US-listed companies, from SEC EDGAR (owner, 2026-12-22: "i really want the arch edgar and ta lib").

SEC EDGAR is one of Price Chat's confirmed data sources (public US government records). Built on what the backend already has, not
on a second EDGAR engine: growth.primary.Fetch (paced, SEC's required User-Agent, health in Admin > Data Sources) and its
company_tickers map, the submissions index, and intel.edgar.form4 (the newsroom's Form 4 reader: open-market buys and sells only).
EdgarTools (MIT) was the model for the commands; it is not imported, which also keeps Filing.load and its server out (repos audit).
"""
from __future__ import annotations

import re
import threading
import time
from datetime import date, timedelta
from typing import Any

from app.growth import primary

INSIDER_FORMS = 12  # Form 4s read per /insider (each is one SEC request, paced)
INSIDER_DAYS = 90
USAGE_INSIDER = "Usage: /insider NVDA · what the company's insiders bought and sold this year, from SEC filings (US-listed companies)"
USAGE_FILINGS = "Usage: /filings TSLA · what the company's latest SEC filings say, in short (US-listed companies)"

_lock = threading.Lock()
_fetch: primary.Fetch | None = None
_tickers: dict[str, Any] = {"at": 0.0, "by_t": {}, "name": {}}


class NotACompany(Exception):
    """Not a ticker the SEC lists (a crypto coin, a typo)."""


def fetch() -> primary.Fetch:
    global _fetch
    with _lock:
        if _fetch is None:
            _fetch = primary.Fetch(per_second=5.0, timeout=30.0)
        return _fetch


def company(ticker: str) -> tuple[int, str]:
    """(CIK, SEC name) for a ticker, from SEC's company_tickers.json (re-read daily)."""
    t = ticker.strip().upper().lstrip("$")
    if time.monotonic() - _tickers["at"] > 86400 or not _tickers["by_t"]:
        by_t, _t_of, n_of = primary._ticker_map(fetch())  # noqa: SLF001 - the one ticker map in the backend
        _tickers.update(at=time.monotonic(), by_t=by_t, name=n_of)
    cik = _tickers["by_t"].get(t) or _tickers["by_t"].get(t.replace(".", "-"))
    if not cik:
        raise NotACompany(f"${t} isn't a company listed with the SEC. /insider and /filings cover US-listed stocks (for coins use fc or /ta).")
    return int(cik), str(_tickers["name"].get(cik) or t)


def recent(cik: int) -> list[dict[str, Any]]:
    sub = fetch().json(primary.SEC_SUBMISSIONS.format(cik=cik))
    r = (sub.get("filings") or {}).get("recent") or {}
    rows = []
    for i, form in enumerate(r.get("form") or []):
        accn = (r.get("accessionNumber") or [""])[i]
        doc = (r.get("primaryDocument") or [""])[i]
        rows.append({"form": form, "filed": (r.get("filingDate") or [""])[i], "accn": accn, "doc": doc,
                     "desc": ((r.get("primaryDocDescription") or [""] * (i + 1))[i] or ""),
                     "items": ((r.get("items") or [""] * (i + 1))[i] or ""),
                     "url": primary.SEC_ARCHIVE.format(cik=cik, accn=accn.replace("-", "")) + doc})
    return rows


def _usd(v: float) -> str:
    return f"${v / 1e9:.2f}B" if v >= 1e9 else f"${v / 1e6:.1f}M" if v >= 1e6 else f"${v / 1e3:.0f}K" if v >= 1e3 else f"${v:,.0f}"


# 8-K item codes in plain words: the newsroom's list (intel.official.ITEMS_8K) plus the common ones it doesn't watch. 9.01 (exhibits) says nothing.
MORE_8K = {"1.02": "agreement ended", "2.03": "new debt or obligation", "3.01": "listing notice", "3.02": "new shares sold privately",
           "5.03": "bylaws changed", "5.07": "shareholder vote results", "7.01": "investor update"}
STAKE_FORMS = ("SC 13D", "SC 13G", "SCHEDULE 13D", "SCHEDULE 13G")  # SEC renamed them in 2025; both appear
NEWS_DAYS = 90


def _change(now: float, before: float | None) -> str:
    if before is None or before == 0:
        return ""
    pct = (now - before) / abs(before) * 100
    if before < 0 < now:
        return ", back to a profit from a loss"
    if now < 0 < before:
        return ", a loss after a profit a year earlier"
    if abs(pct) < 1:
        return ", about the same as a year earlier"
    return f", {'up' if pct >= 0 else 'down'} {abs(pct):.0f}% on a year earlier"


def results(cik: int) -> dict[str, Any] | None:
    """The newest quarter's revenue and profit with the same quarter a year earlier, from the company's XBRL facts (as filed)."""
    from app.intel import edgar
    from app.intel.official import REVENUE

    facts = fetch().json(primary.SEC_FACTS.format(cik=cik))
    rev, net = edgar.quarterly(facts, REVENUE), edgar.quarterly(facts, ("NetIncomeLoss", "ProfitLoss"))
    if not rev and not net:
        return None
    end = max(s[-1][0] for s in (rev, net) if s)

    def at(s: list[tuple[date, float]], d: date) -> float | None:
        return next((v for e, v in reversed(s) if abs((e - d).days) <= 10), None)

    ago = end - timedelta(days=364)
    return {"end": end, "rev": at(rev, end), "rev_ago": at(rev, ago), "net": at(net, end), "net_ago": at(net, ago)}


def _money(v: float) -> str:
    from app.intel.official import _money as m

    return m(v)


def filings_text(ticker: str, today: date | None = None) -> str:
    """Telegram HTML: what the company's recent SEC filings say, in a few plain lines (results, company news, insiders, big holders)."""
    from app.intel.official import ITEMS_8K
    from app.tradingos.bot import esc

    today = today or date.today()
    tick = ticker.upper().lstrip("$")
    cik, name = company(ticker)
    rows = recent(cik)
    since = (today - timedelta(days=NEWS_DAYS)).isoformat()
    lines = [f"📄 <b>{esc(name)}</b> (${esc(tick)}) · what its SEC filings say", ""]

    try:
        res = results(cik)
    except Exception:  # noqa: BLE001 - results are one part; the rest still answers
        res = None
    report = next((r for r in rows if r["form"] in ("10-Q", "10-K", "20-F", "40-F")), None)
    if res and (res["rev"] is not None or res["net"] is not None):
        parts = []
        if res["rev"] is not None:
            parts.append(f"revenue {_money(res['rev'])}{_change(res['rev'], res['rev_ago'])}")
        if res["net"] is not None:
            word = "profit" if res["net"] >= 0 else "loss"
            parts.append(f"{word} {_money(abs(res['net']))}{_change(res['net'], res['net_ago'])}")
        src = f' (<a href="{esc(report["url"])}">{esc(report["form"])}</a> filed {date.fromisoformat(report["filed"]):%b %d})' if report else ""
        lines.append(f"<b>Latest quarter</b> to {res['end']:%b %d, %Y}{src}: " + "; ".join(parts) + ".")
    elif report:
        lines.append(f'<b>Latest report:</b> <a href="{esc(report["url"])}">{esc(report["form"])}</a> filed {date.fromisoformat(report["filed"]):%b %d, %Y}.')

    words = {**ITEMS_8K, **MORE_8K}
    news = []
    for r in rows:
        if r["form"] != "8-K" or r["filed"] < since:
            continue
        what = [words[x] for x in str(r.get("items") or "").split(",") if x in words]
        if what:
            news.append(f'· {date.fromisoformat(r["filed"]):%b %d}: <a href="{esc(r["url"])}">{esc(", ".join(dict.fromkeys(what)))}</a>')
    lines.append(f"<b>Company news</b> (8-K), last {NEWS_DAYS} days:" if news else f"<b>Company news:</b> no 8-K reports in the last {NEWS_DAYS} days.")
    lines += news[:5]

    try:
        trades = insider_trades(cik, today)
    except Exception:  # noqa: BLE001
        trades = None
    if trades is not None:
        bought = sum(x["usd"] for x in trades if x["side"] == "bought")
        sold = sum(x["usd"] for x in trades if x["side"] == "sold")
        if not trades:
            lines.append(f"<b>Insiders:</b> no open-market buys or sells in {INSIDER_DAYS} days.")
        else:
            planned = sold and sum(x["usd"] for x in trades if x["side"] == "sold" and x["plan"]) > sold / 2
            people = len({x["who"] for x in trades})
            did = ([f"bought {_usd(bought)}"] if bought else []) + ([f"sold {_usd(sold)}" + (" (mostly pre-planned sales)" if planned else "")] if sold else [])
            none = "" if bought and sold else ", no buys" if sold else ", no sales"
            lines.append(f"<b>Insiders</b>, last {INSIDER_DAYS} days: {people} {'person' if people == 1 else 'people'} " + " and ".join(did) + none
                         + f". Details: /insider {esc(tick)}")

    stakes = [r for r in rows if r["form"].startswith(STAKE_FORMS) and r["filed"] >= since]
    if stakes:
        new = sum(1 for r in stakes if not r["form"].endswith("/A"))
        lines.append(f"<b>Big holders:</b> {len(stakes)} filing{'s' if len(stakes) > 1 else ''} about 5%+ stakes in {NEWS_DAYS} days"
                     + (f" ({new} new)" if new else " (changes to existing stakes)") + ".")

    lines.append("<i>Source: SEC EDGAR · not financial advice</i>")
    return "\n".join(lines)


def _raw_doc(doc: str) -> str:
    """Form 4's primaryDocument is the XSL-rendered path (xslF345X05/form4.xml); the XML itself sits at the folder's root."""
    return re.sub(r"^xsl[^/]*/", "", doc)


_form4_cache: dict[str, str] = {}  # a filed Form 4 never changes; bounded below


def _form4_text(url: str) -> str:
    if url not in _form4_cache:
        if len(_form4_cache) > 3000:
            _form4_cache.clear()
        _form4_cache[url] = fetch().text(url)
    return _form4_cache[url]


def insider_trades(cik: int, today: date | None = None, since: date | None = None, limit: int = INSIDER_FORMS) -> list[dict[str, Any]]:
    """One row per person, day, side and filing (a sale filled in parts is one row) for open-market trades since `since` (default the last
    INSIDER_DAYS): who, role, buy/sell, day, shares, dollars, planned (10b5-1). Reads at most `limit` Form 4s, newest first."""
    from app.intel import edgar

    since = since or (today or date.today()) - timedelta(days=INSIDER_DAYS)
    out = []
    for r in [x for x in recent(cik) if x["form"] == "4" and x["filed"] >= since.isoformat()][:limit]:
        url = primary.SEC_ARCHIVE.format(cik=cik, accn=r["accn"].replace("-", "")) + _raw_doc(r["doc"])
        try:
            f4 = edgar.form4(_form4_text(url))
        except Exception:  # noqa: BLE001 - one unreadable filing is skipped, not the command
            continue
        if not f4 or not f4.get("owners"):
            continue
        who, role = f4["owners"][0]
        for side, trades in (("bought", f4["buys"]), ("sold", f4["sells"])):
            for d, shares, dollars in trades:
                if d >= since:
                    out.append({"who": who, "role": role, "side": side, "day": d, "shares": shares, "usd": dollars,
                                "plan": bool(f4.get("plan")), "url": r["url"]})
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for x in out:
        k = (x["who"], x["day"], x["side"], x["url"])
        if k in merged:
            merged[k]["shares"] += x["shares"]
            merged[k]["usd"] += x["usd"]
        else:
            merged[k] = dict(x)
    return sorted(merged.values(), key=lambda x: (x["day"], x["usd"]), reverse=True)


STORY_FORMS = 60  # Form 4s read for /insider's year (paced at 5 a second, cached after; the oldest read sets the "since" honestly)
STORY_PEOPLE = 4


def _shares(n: float) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}K" if n >= 1e4 else f"{n:,.0f}"


def insider_text(ticker: str, today: date | None = None) -> str:
    """The story of insiders' own trades this year in plain words: the totals, who did the most, whether sales were pre-planned, the latest."""
    from app.tradingos.bot import esc

    today = today or date.today()
    tick = ticker.upper().lstrip("$")
    cik, name = company(ticker)
    start = min(date(today.year, 1, 1), today - timedelta(days=INSIDER_DAYS))  # early in a year, still three months
    forms = [x for x in recent(cik) if x["form"] == "4" and x["filed"] >= start.isoformat()]
    if len(forms) > STORY_FORMS:  # more filings than we read: say exactly what the totals cover
        start = date.fromisoformat(forms[STORY_FORMS - 1]["filed"])
    rows = insider_trades(cik, today, since=start, limit=STORY_FORMS)
    span = "this year" if start == date(today.year, 1, 1) else f"since {start:%b %d, %Y}"
    head = f"🕵️ <b>{esc(name)}</b> (${esc(tick)}) · what insiders did {span}"
    foot = "<i>Source: SEC EDGAR, Form 4 · open-market trades by officers, directors and 10% owners · not financial advice</i>"
    if not rows:
        return "\n".join([head, "", "No insider bought or sold shares on the open market. (Grants, option exercises and tax withholding "
                           "aren't trades and aren't counted.)", foot])

    bought = sum(r["usd"] for r in rows if r["side"] == "bought")
    sold = sum(r["usd"] for r in rows if r["side"] == "sold")
    planned = sum(r["usd"] for r in rows if r["side"] == "sold" and r["plan"])
    sellers = {r["who"] for r in rows if r["side"] == "sold"}
    buyers = {r["who"] for r in rows if r["side"] == "bought"}

    totals = []
    if sold:
        totals.append(f"{len(sellers)} {'insider' if len(sellers) == 1 else 'insiders'} sold <b>{_usd(sold)}</b>")
    if bought:
        totals.append(f"{len(buyers)} bought <b>{_usd(bought)}</b>")
    lines = [head, "", " and ".join(totals) + (", nobody bought" if sold and not bought else ", nobody sold" if bought and not sold else "") + "."]

    people: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        p = people.setdefault((r["who"], r["side"]), {"role": r["role"], "shares": 0.0, "usd": 0.0, "days": set(), "plan": 0.0, "last": r["day"]})
        p["shares"] += r["shares"]
        p["usd"] += r["usd"]
        p["days"].add(r["day"])
        p["plan"] += r["usd"] if r["plan"] else 0.0
        p["last"] = max(p["last"], r["day"])
    top = sorted(people.items(), key=lambda kv: kv[1]["usd"], reverse=True)[:STORY_PEOPLE]
    for (who, side), p in top:
        times = f"on {min(p['days']):%b %d}" if len(p["days"]) == 1 else f"over {len(p['days'])} days, last {p['last']:%b %d}"
        how = " · pre-planned" if side == "sold" and p["plan"] >= p["usd"] * 0.9 else ""
        lines.append(f"· {esc(who)} ({esc(p['role'])}) {side} {_shares(p['shares'])} shares, {_usd(p['usd'])}, {times}{how}")
    if len(people) > STORY_PEOPLE:
        lines.append(f"· and {len(people) - STORY_PEOPLE} more")

    # one plain sentence of what it adds up to; facts only, never a call
    if bought and bought >= sold:
        take = "Insiders put more of their own money in than they took out. Open-market buys are much rarer than sales."
    elif bought:
        take = "Mostly selling, but someone also bought with their own money, which is less common."
    elif sold and planned >= 0.9 * sold:
        take = "All or nearly all of it was pre-planned (10b5-1) selling, arranged in advance, which is routine for executives."
    elif sold and planned >= 0.5 * sold:
        take = "Mostly pre-planned (10b5-1) selling, arranged in advance; the rest was decided at the time."
    else:
        take = "Most of the selling was not pre-planned: decided at the time of sale."
    lines += ["", take]
    last = rows[0]
    lines.append(f'Latest: {last["day"]:%b %d}, {esc(last["who"])} {last["side"]} {_usd(last["usd"])} (<a href="{esc(last["url"])}">Form 4</a>).')
    lines.append(foot)
    return "\n".join(lines)
