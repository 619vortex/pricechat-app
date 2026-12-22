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

FILINGS_SHOWN = 8
INSIDER_FORMS = 12  # Form 4s read per /insider (each is one SEC request, paced)
INSIDER_DAYS = 90
KEY_FORMS = ("10-K", "10-Q", "8-K", "20-F", "6-K", "S-1", "DEF 14A", "SC 13D", "SC 13G", "SC 13D/A", "SC 13G/A", "4", "13F-HR")
NAMES = {"10-K": "annual report", "10-Q": "quarterly report", "8-K": "current report (news)", "20-F": "annual report (foreign)",
         "6-K": "report (foreign)", "S-1": "registration (new shares)", "DEF 14A": "proxy statement", "4": "insider trade",
         "SC 13D": "5%+ stake, active", "SC 13G": "5%+ stake, passive", "SC 13D/A": "5%+ stake change", "SC 13G/A": "5%+ stake change",
         "13F-HR": "fund holdings"}
USAGE_INSIDER = "Usage: /insider NVDA · insider buys and sells reported to the SEC (US-listed companies, last 90 days)"
USAGE_FILINGS = "Usage: /filings TSLA · the company's latest SEC filings (US-listed companies)"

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
                     "url": primary.SEC_ARCHIVE.format(cik=cik, accn=accn.replace("-", "")) + doc})
    return rows


def _usd(v: float) -> str:
    return f"${v / 1e9:.2f}B" if v >= 1e9 else f"${v / 1e6:.1f}M" if v >= 1e6 else f"${v / 1e3:.0f}K" if v >= 1e3 else f"${v:,.0f}"


def filings_text(ticker: str) -> str:
    """Telegram HTML: the latest key filings, newest first, each linked to the SEC."""
    from app.tradingos.bot import esc

    cik, name = company(ticker)
    rows = [r for r in recent(cik) if r["form"] in KEY_FORMS][:FILINGS_SHOWN]
    head = f"📄 <b>{esc(name)}</b> (${esc(ticker.upper().lstrip('$'))}) · latest SEC filings"
    if not rows:
        return head + "\nNo recent filings."
    lines = [head]
    for r in rows:
        what = NAMES.get(r["form"], "")
        lines.append(f"· {esc(r['filed'])} · <a href=\"{esc(r['url'])}\">{esc(r['form'])}</a>" + (f" · {esc(what)}" if what else ""))
    lines.append("<i>Source: SEC EDGAR · not financial advice</i>")
    return "\n".join(lines)


def _raw_doc(doc: str) -> str:
    """Form 4's primaryDocument is the XSL-rendered path (xslF345X05/form4.xml); the XML itself sits at the folder's root."""
    return re.sub(r"^xsl[^/]*/", "", doc)


def insider_trades(cik: int, today: date | None = None) -> list[dict[str, Any]]:
    """One row per open-market trade in the last INSIDER_DAYS: who, role, buy/sell, day, shares, dollars, planned (10b5-1)."""
    from app.intel import edgar

    since = (today or date.today()) - timedelta(days=INSIDER_DAYS)
    out = []
    for r in [x for x in recent(cik) if x["form"] == "4" and x["filed"] >= since.isoformat()][:INSIDER_FORMS]:
        url = primary.SEC_ARCHIVE.format(cik=cik, accn=r["accn"].replace("-", "")) + _raw_doc(r["doc"])
        try:
            f4 = edgar.form4(fetch().text(url))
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
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}  # one line per person, day, side and filing (a sale filled in parts)
    for x in out:
        k = (x["who"], x["day"], x["side"], x["url"])
        if k in merged:
            merged[k]["shares"] += x["shares"]
            merged[k]["usd"] += x["usd"]
        else:
            merged[k] = dict(x)
    return sorted(merged.values(), key=lambda x: (x["day"], x["usd"]), reverse=True)


def insider_text(ticker: str, today: date | None = None) -> str:
    from app.tradingos.bot import esc

    cik, name = company(ticker)
    rows = insider_trades(cik, today)
    head = f"🕵️ <b>{esc(name)}</b> (${esc(ticker.upper().lstrip('$'))}) · insider trades, last {INSIDER_DAYS} days"
    if not rows:
        return head + "\nNo open-market insider buys or sells reported to the SEC in that time.\n<i>Source: SEC EDGAR, Form 4</i>"
    bought = sum(r["usd"] for r in rows if r["side"] == "bought")
    sold = sum(r["usd"] for r in rows if r["side"] == "sold")
    lines = [head, f"Bought {_usd(bought)} · Sold {_usd(sold)}" + (" (mostly planned sales)" if sold and sum(r["usd"] for r in rows if r["side"] == "sold" and r["plan"]) > sold / 2 else ""), ""]
    for r in rows[:8]:
        plan = " · planned (10b5-1)" if r["plan"] and r["side"] == "sold" else ""
        lines.append(f"· {r['day']:%b %d} · {esc(r['who'])} ({esc(r['role'])}) {r['side']} {r['shares']:,.0f} shares, {_usd(r['usd'])}"
                     f"{plan} · <a href=\"{esc(r['url'])}\">Form 4</a>")
    if len(rows) > 8:
        lines.append(f"… and {len(rows) - 8} more")
    lines.append("<i>Source: SEC EDGAR, Form 4 · open-market trades only · not financial advice</i>")
    return "\n".join(lines)
