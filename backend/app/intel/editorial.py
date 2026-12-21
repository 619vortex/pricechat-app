"""The editorial verification gate: every find passes it before it can be a verified story.

    review(find, history)  -> {"decision": "pass" | "investigate" | "reject", "checks": [...], "problems": [...]}

- reject: an unfinished template, a figure the evidence does not hold, a period, unit or context that is not the one the story names.
- investigate: an extraordinary figure (revenue growth, profit margin, or a size far outside the company's own history). It is not thrown
  away: it waits for independent corroboration (the company's own results release, read apart from its XBRL facts) and is checked again on
  later passes (recheck). After CORROBORATE_DAYS without it, it is rejected with that reason.
- pass: everything the story says is in its evidence and nothing in it is out of the ordinary, or the unusual figure was corroborated.

Rejected and corroboration-pending stories are kept as cases with their reasons (inv_cases / inv_drafts); a story found wrong after it
was verified is marked a mistake (mark_mistake) and stays on record. Nothing here publishes."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

CORROBORATE_DAYS = 14
UNFINISHED = re.compile(r"\{[A-Za-z_][\w.]*\}|\{\{|\}\}|\b(?:None|nan|NaN|inf|undefined|null)\b|\$\s?-?0(?:\.0+)?\s?(?:billion|million)?\b(?!\.\d)")
_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?(trillion|billion|million|thousand)?")
_SCALE = {"trillion": 1e12, "billion": 1e9, "million": 1e6, "thousand": 1e3, None: 1.0}


def _check(name: str, ok: bool, note: str = "") -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "note": note}


def unfinished(text: str) -> str:
    """The unfilled part of a template, or ''."""
    m = UNFINISHED.search(text or "")
    return m.group(0) if m else ""


def money_in(text: str) -> list[float]:
    return [float(a.replace(",", "")) * _SCALE[b] for a, b in _MONEY.findall(text or "")]


def _held(v: float, evidence: list[float]) -> bool:
    """A figure as the text rounds it: within the rounding of its own digits (three significant figures at worst)."""
    return any(e and abs(v - abs(e)) <= max(0.0051 * abs(e), 0.006) for e in evidence)


def history_of(facts: dict[str, Any], tags: tuple[str, ...], before: str, n: int = 12) -> list[tuple[str, float]]:
    """Quarterly values (end, value) before `before`, any filing, as the company reported them: three-month periods only, the latest report of each."""
    out: dict[str, float] = {}
    for tag in tags:
        for r in (((facts.get("facts") or {}).get("us-gaap") or {}).get(tag) or {}).get("units", {}).get("USD", []):
            if r.get("start") and r["end"] < before and 80 <= (date.fromisoformat(r["end"]) - date.fromisoformat(r["start"])).days <= 100:
                out[r["end"]] = float(r["val"])
        if out:
            break
    return sorted(out.items())[-n:]


def extraordinary(numbers: dict[str, Any]) -> list[str]:
    """Why a set of results is out of the ordinary for this company, or []."""
    rev, ago, net = numbers.get("revenue"), numbers.get("revenue_year_ago"), numbers.get("net_income")
    hist = [v for _, v in numbers.get("revenue_history") or [] if v > 0]
    margins = [m for m in numbers.get("margin_history") or []]
    why = []
    if rev and ago and ago > 0:
        g = rev / ago - 1
        growths = [abs(b / a - 1) for a, b in zip(hist, hist[4:]) if a > 0]
        if g >= 1.0 and g > 2 * max(growths or [0]):
            why.append(f"revenue {g * 100:+.0f}% on a year earlier, beyond anything in its recent history")
        if g <= -0.5:
            why.append(f"revenue {g * 100:+.0f}% on a year earlier")
    if rev and hist and rev > 2.5 * max(hist):
        why.append(f"revenue {rev / max(hist):.1f}x its largest quarter of the past {len(hist)}")
    if rev and net is not None and rev > 0:
        m = net / rev
        top = max(margins) if margins else None
        if m > 0.5 and (top is None or m > top + 0.2):
            why.append(f"a net margin of {m * 100:.0f}%" + (f", against at most {top * 100:.0f}% before" if top is not None else ""))
        if m < -1.0:
            why.append(f"a net loss of {abs(m) * 100:.0f}% of revenue")
    return why


def review(f: dict[str, Any]) -> dict[str, Any]:
    """The gate for one find (wire.store's dict). Text, evidence and, for filings, the XBRL context and the company's history."""
    text = " ".join(str(f.get(k) or "") for k in ("text", "context"))
    checks = [_check("finished", not unfinished(text), unfinished(text) and f"unfilled template: {unfinished(text)}")]
    ev = f.get("evidence") or {}
    if f.get("kind") == "filing":
        nums = [v for k, v in ev.items() if k in ("revenue", "revenue_year_ago", "net_income") and isinstance(v, (int, float))]
        loose = [v for v in money_in(text) if not _held(v, nums)]
        checks.append(_check("figures in the evidence", not loose, loose and "not in the filing: " + ", ".join(f"${v:,.0f}" for v in loose)))
        ctx = ev.get("context") or {}
        days, unit, form = ctx.get("days"), ctx.get("unit"), ctx.get("form")
        want = (80, 100) if form == "10-Q" else (350, 380)
        checks.append(_check("period", days is None or want[0] <= days <= want[1], f"a {days}-day period in a {form}"))
        word = "quarterly" if form == "10-Q" else "annual" if form == "10-K" else ""
        checks.append(_check("period named", not word or word in text, f"the story must say {word}"))
        checks.append(_check("unit", unit in (None, "USD"), f"figures in {unit}, told as dollars"))
        checks.append(_check("dimensionless", not ctx.get("segment"), "a segment's figure, not the company's"))
        end, at = ev.get("period_end"), f.get("at")
        if end and isinstance(at, datetime):
            lag = (at.date() - date.fromisoformat(end)).days
            checks.append(_check("current period", 0 <= lag <= 120, f"period ended {lag} days before the filing"))
        if ev.get("net_income") is not None and ev.get("revenue"):
            checks.append(_check("definitions", abs(ev["net_income"]) <= 3 * ev["revenue"] or ev["net_income"] < 0, "net income above three times revenue: another measure"))
    bad = [c for c in checks if not c["ok"]]
    if bad:
        return {"decision": "reject", "checks": checks, "problems": [c["note"] or c["name"] for c in bad]}
    odd = extraordinary(ev) if f.get("kind") == "filing" else []
    if odd:
        cor = ev.get("corroboration") or {}
        checks.append(_check("corroborated", bool(cor.get("ok")), cor.get("note") or "waiting for an independent source"))
        if not cor.get("ok"):
            return {"decision": "investigate", "checks": checks, "problems": ["extraordinary: " + "; ".join(odd)]}
    return {"decision": "pass", "checks": checks, "problems": []}


# --- corroboration of a filing's figures from the company's own results release ---------------------------------------------------


def release_figures(text: str) -> list[float]:
    """Dollar amounts in a results release, with the scale its tables declare ("in millions") applied to bare table numbers."""
    out = money_in(text)
    scale = 1e6 if re.search(r"(?i)\(\s*in millions", text) else 1e3 if re.search(r"(?i)\(\s*in thousands", text) else None
    if scale:
        out += [float(x.replace(",", "")) * scale for x in re.findall(r"(?<![\d.$])(\d{1,3}(?:,\d{3})+|\d{4,})(?![\d,]|\.\d)", text)]
    return out


def corroborate(numbers: dict[str, Any], release_text: str, url: str = "") -> dict[str, Any]:
    """Does the company's own release state the same revenue (and net income)? It is written apart from the XBRL tags."""
    got = release_figures(release_text)
    ok_rev = _held(numbers["revenue"], got)
    ok_net = numbers.get("net_income") is None or _held(abs(numbers["net_income"]), got)
    return {"ok": ok_rev and ok_net, "url": url, "note": "the results release states the same figures" if ok_rev and ok_net else
            "the results release does not state " + ("this revenue" if not ok_rev else "this net income")}


def find_release(fetch: Any, subs: dict[str, Any], cik: int, period_end: str, filed: datetime) -> tuple[str, str] | None:
    """(text, url) of the 8-K item 2.02 exhibit 99 filed between the period's end and 10 days after the 10-Q/10-K, or None."""
    r = (subs.get("filings") or {}).get("recent") or {}
    lo, hi = date.fromisoformat(period_end), filed.date() + timedelta(days=10)
    for i in range(min(80, len(r.get("form") or []))):
        if r["form"][i] != "8-K" or "2.02" not in str((r.get("items") or [""] * (i + 1))[i]):
            continue
        d = date.fromisoformat(r["filingDate"][i])
        if not lo <= d <= hi:
            continue
        accn = r["accessionNumber"][i]
        base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}"
        try:
            idx = fetch.json(f"{base}/index.json")
            docs = [x["name"] for x in (idx.get("directory") or {}).get("item", []) if re.search(r"(?i)ex-?99|ex99|exhibit99|pr\.htm|release", x.get("name", "")) and x["name"].lower().endswith((".htm", ".html", ".txt"))]
            for name in docs[:3]:
                html = fetch.text(f"{base}/{name}")
                return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).replace("&nbsp;", " ").replace("&#160;", " "), f"{base}/{name}"
        except Exception:  # noqa: BLE001 - not reachable now: asked again on the next pass
            return None
    return None


# --- the record: what waits, what was rejected, what turned out wrong ----------------------------------------------------------------


def recheck(db: Any, now: datetime, corroborate_case: Callable[[Any], dict[str, Any] | None]) -> dict[str, int]:
    """Cases waiting for corroboration: verified once a source agrees, rejected after CORROBORATE_DAYS. corroborate_case(case) -> result or None."""
    from sqlalchemy import select

    from app.models.investigations import InvCase, InvDraft

    out = {"verified": 0, "rejected": 0, "waiting": 0}
    for c in db.scalars(select(InvCase).where(InvCase.status == "corroborating", InvCase.origin == "wire")).all():
        d = db.scalars(select(InvDraft).where(InvDraft.case_id == c.id).order_by(InvDraft.id.desc())).first()
        cor = corroborate_case(c)
        opened = c.opened_at if c.opened_at.tzinfo else c.opened_at.replace(tzinfo=timezone.utc)
        if cor and cor.get("ok"):
            c.status, c.error = "verified", ""
            c.finding = {**(c.finding or {}), "evidence": {**((c.finding or {}).get("evidence") or {}), "corroboration": cor}}
            if d is not None:
                d.verified, d.problems = True, []
            out["verified"] += 1
        elif now - opened > timedelta(days=CORROBORATE_DAYS):
            c.status = "rejected"
            c.error = f"not corroborated in {CORROBORATE_DAYS} days" + (f": {cor['note']}" if cor else "")
            if d is not None:
                d.problems = [*(d.problems or []), c.error][:12]
            out["rejected"] += 1
        else:
            out["waiting"] += 1
    db.commit()
    return out


def mark_mistake(db: Any, draft_id: int, reason: str, now: datetime | None = None) -> None:
    """A verified story found wrong afterwards: kept, marked, never shown as verified again."""
    from app.models.investigations import InvCase, InvDraft

    d = db.get(InvDraft, draft_id)
    d.verified, d.review, d.review_reason = False, "mistake", reason[:500]
    d.reviewed_at = now or datetime.now(timezone.utc)
    c = db.get(InvCase, d.case_id)
    c.status, c.error = "rejected", ("editorial mistake: " + reason)[:500]
    db.commit()


__all__ = ["CORROBORATE_DAYS", "corroborate", "extraordinary", "find_release", "history_of", "mark_mistake", "money_in", "recheck", "release_figures", "review", "unfinished"]
