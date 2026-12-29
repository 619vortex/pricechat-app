"""Originals discovery (owner, 2026-12-17): the continuous process that finds original stories by itself, reusing the Growth Engine's pieces.

    sources -> collectors (growth.collectors: Hyperliquid, alternative.me; growth.primary: FRED public-domain series, Treasury, SEC EDGAR)
            -> detectors (growth.detectors: the 25 market detectors; growth.detectors.primary: everyday prices, public finances, filings)
            -> Finding (one record: every figure, its calculation, its chart)
            -> fact gate (gate.problems: every figure / comparative in the text is the Finding's own; the chart's annotated numbers equal the
               plotted values: graphics.to_spec)
            -> originality score (originality.score: the rubric; optional LLM judge)
            -> licence gate (sources.rights_missing: terms cleared AND owner-confirmed, strictest wins)
            -> chart (graphics.render_graphic: the shared renderer)
            -> slate: ranked, one per detector + subject, at most PER_DETECTOR per detector

ORIGINALS_DISCOVERY (settings.originals_discovery): off = nothing runs (the job isn't registered); shadow = the daily job runs everything,
recomputes every figure of the slate from a fresh read of its source (growth.factcheck) and queues the "interesting" candidates that pass
every gate as pending Growth drafts: the existing approval-only Originals queue (Admin › X › Originals), which Terminal Findings mirrors as
"original" (a candidate whose source the owner hasn't confirmed is mirrored as internal). slate = the same, plus the "generic" band.

Routing (both OFF by default; settings.originals_x / settings.originals_price_updates): each queued draft carries its eligibility for the
two outlets (X originals: <= 280 characters with the attribution, a chart, interesting band; Price Updates: a chart). Eligibility is a
label, not a send: with originals_price_updates=off, Terminal Findings refuses to post a discovery original to the channel even when the
owner approves it; there is no X originals lane yet (originals_x only records what would be eligible).
NOTHING HERE PUBLISHES: no X or Telegram client is imported. Publishing lanes are a separate, owner-approved step.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from app.growth import gate, originality
from app.growth import sources as src
from app.growth.findings import Finding
from app.growth.memory import Memory

log = logging.getLogger(__name__)

PER_DETECTOR = 3
X_MAX = 280
SERIES = {"work_minutes": "Minutes of Work", "price_rank": "Grocery vs CPI", "real_price": "Then vs Now", "price_yoy_record": "Grocery vs CPI",
          "debt_pace": "Debt Clock", "spending_cross": "The Split", "long_record": "Biggest Since", "rate_vs_inflation": "Rates vs Inflation",
          "quarter_beats_year": "On File", "buyback_scale": "On File", "buyback_vs_profit": "On File", "revenue_added": "On File",
          "margin_gap": "On File", "rivalry": "Rivals", "company_vs_budget": "Company vs Country", "holdings_change": "Big Money Moves",
          "insider_cluster": "Insiders Buying", "abnormal_move": "Unusual Move", "market_record": "Biggest Since",
          "policy_reaction": "Central Banks", "energy_report": "Energy Report", "storage_surprise": "Energy Report", "cpi_component": "Inflation Inside",
          "positioning": "Positioning", "official_record": "Biggest Since"}
SLATE = 25
RESEARCH = "Price Chat Research"  # owner, 2026-12-17: our own analysis is credited to us; the data credits stay beside it
NO_CATALYST = "no confirmed catalyst"
LAST_RUN: dict[str, str] = {}  # the day the job last ran in this process (once a day)


# --- the plug-in point for other detector families (the market-anomaly lane) ----------------------------------------------------
# A family is fn(ctx) -> list[Finding], ctx = {"mem": Memory | None, "filings": primary.Filings | None, "as_of": date, "db": Session | None}.
# kind "market": a move; every Finding MUST carry Finding.catalyst ({"status": "verified", "url": primary-source URL, "source", "title"} or
# {"status": "none confirmed", "searched": [...]}, and then its text must say "no confirmed catalyst"), its numbers should carry fact-gate
# recipes (growth.factcheck), and its sources must be registry names (an unconfirmed feed simply stays blocked by the licence gate).
# Everything after detection is shared: fact gate -> recompute -> licence -> rubric -> slate -> the approval queue -> routing.
FAMILIES: dict[str, tuple[str, Any]] = {}


def register(name: str, fn: Any, kind: str = "market") -> None:
    assert kind in ("market", "series", "filings"), kind
    FAMILIES[name] = (kind, fn)


def catalyst_problems(f: Finding, text: str, kind: str) -> list[str]:
    c = f.catalyst or {}
    if kind != "market" and not c:
        return []
    st = c.get("status")
    if st == "verified":
        return [] if str(c.get("url") or "").startswith("https://") else ["catalyst: verified but without a source URL"]
    if st == "none confirmed":
        return [] if NO_CATALYST in text.lower() else [f"catalyst: none confirmed, so the text must say \"{NO_CATALYST}\""]
    return ["catalyst: the move was not investigated"]


def run_detectors(mem: Memory | None, filings: Any, as_of: date, *, market: bool = True, db: Any = None, fetch: Any = None,
                  now: datetime | None = None, resolver: Any = None) -> tuple[list[Finding], list[str]]:
    from app.growth import detectors
    from app.growth.detectors import compare, primary

    found: list[Finding] = []
    errors: list[str] = []
    if mem is not None:
        for name, fn in (primary.SERIES_DETECTORS | compare.SERIES_DETECTORS).items():
            try:
                found += fn(mem, as_of)
            except Exception as e:  # noqa: BLE001 - one detector failing never stops the rest
                log.exception("discovery detector %s", name)
                errors.append(f"{name}: {type(e).__name__}: {e}")
        if market and detectors.default_as_of(mem) is not None:
            f2, e2 = detectors.run_all(mem)
            found += f2
            errors += e2
    shared: dict[str, Any] = {"resolver": resolver}  # one catalyst resolver per run (each official calendar is read once)
    for name, (kind, fn) in FAMILIES.items():
        ctx = {"mem": mem, "filings": filings, "as_of": as_of, "db": db, "fetch": fetch, "now": now, "resolver": shared["resolver"]}
        try:
            for f in fn(ctx):
                f.notes.append(f"family:{kind}")
                found.append(f)
        except Exception as e:  # noqa: BLE001
            log.exception("discovery family %s", name)
            errors.append(f"{name}: {type(e).__name__}: {e}")
        shared["resolver"] = ctx.get("resolver") or shared["resolver"]
        errors += [f"{name}: {x}" for x in ctx.get("errors") or []]
    if filings is not None:
        for name, fn in (primary.FILING_DETECTORS | compare.FILING_DETECTORS).items():
            try:
                found += fn(filings, as_of)
            except Exception as e:  # noqa: BLE001
                log.exception("discovery detector %s", name)
                errors.append(f"{name}: {type(e).__name__}: {e}")
    return found, errors


def verify(f: Finding, fetch: Any) -> list[str]:
    """The fact gate's re-read for filings: every "verify|cik|concept|period end|value" note on the Finding is checked against the company's
    own reported facts (companyfacts: 10-K / 10-Q), within 0.5%. A frame value the filing doesn't confirm blocks the finding."""
    from app.growth import primary

    out = []
    for note in f.notes:
        if not note.startswith("verify|"):
            continue
        _, cik, concept, end, value = note.split("|", 4)
        try:
            fx = fetch.json(primary.SEC_FACTS.format(cik=int(cik)))
        except Exception as e:  # noqa: BLE001
            out.append(f"couldn't re-read {concept} for CIK {cik}: {e}")
            continue
        facts = primary.reported(fx, (concept,))["annual"]
        got = next((v for _, e, v, _, _ in facts if e.isoformat() == end[:10]), None)
        want = float(value)
        if got is None:
            out.append(f"{concept} for CIK {cik}, period to {end}: not in the company's own annual facts")
        elif abs(got - want) > 0.005 * max(abs(want), 1.0):
            out.append(f"{concept} for CIK {cik}, period to {end}: frame says {want:,.0f}, the filing says {got:,.0f}")
    return out


def x_text(f: Finding, text: str) -> str:
    """The X post: the text and its source credit ("Data: SEC EDGAR filings"), plain, no link, no hashtag."""
    return f"{text}\n\n{credit(f)}"


def credit(f: Finding) -> str:
    """'Price Chat Research · Data: SEC EDGAR filings': the analysis is ours, the data credit stays (licence terms), the primary source
    of a catalyst is named."""
    parts = [RESEARCH] + src.attribution(f.sources)
    if (f.catalyst or {}).get("status") == "verified" and f.catalyst.get("source"):
        parts.append(f"Catalyst: {f.catalyst['source']}")
    return " · ".join(dict.fromkeys(parts))


def telegram_text(f: Finding, text: str) -> dict[str, str]:
    """The Price Updates version, in the channel's own caption format (terminal.findings._caption): the series line, the first line in
    bold, the rest, the source credit, not-advice, the sign-off."""
    import html

    from app.terminal.findings import NOT_ADVICE, SIGN

    head, _, rest = text.partition("\n")
    if not rest and ". " in head:
        head, _, rest = head.partition(". ")
        head += "."
    foot = f"{credit(f)} · {NOT_ADVICE}"
    ser = SERIES.get(f.detector, "Originals").upper()
    plain = "\n\n".join(x for x in (ser, head.strip(), rest.strip(), foot, SIGN) if x)
    htm = "\n\n".join(x for x in (html.escape(ser), f"<b>{html.escape(head.strip())}</b>", html.escape(rest.strip()), html.escape(foot), SIGN) if x)
    return {"plain": plain, "html": htm}


def routing(c: dict[str, Any], settings: Any = None) -> dict[str, Any]:
    """Which outlet a candidate could go to once the owner approves it, and whether that outlet's flag is on (both default off)."""
    base = []
    if c.get("fact_gate") != "pass":
        base.append("fact gate")
    if c.get("fact_check") is None or not c["fact_check"].get("ok"):
        base.append("figures not recomputed from source")
    if c.get("licence") != "publishable":
        base.append("licence: " + ", ".join(c.get("rights_missing") or []))
    if c.get("chart_ok") is False:
        base.append("no chart")
    xw = list(base)
    if len(c.get("x_text") or "") > X_MAX:
        xw.append(f"{len(c['x_text'])} characters on X")
    if c.get("band") != "interesting":
        xw.append("score below the interesting band")
    return {"x": {"eligible": not xw, "why_not": xw, "flag": str(getattr(settings, "originals_x", "off") or "off")},
            "price_updates": {"eligible": not base, "why_not": base, "flag": str(getattr(settings, "originals_price_updates", "off") or "off")}}


def evaluate(f: Finding, *, now: datetime, settings: Any = None, repeats: int = 0, fetch: Any = None, factcheck: Any = None,
             rerun: dict[str, float] | None = None) -> dict[str, Any]:
    """One Finding through the gates and the rubric: the best-scoring template that passes the figures gate is its text. factcheck: a
    fresh-read Fetch (growth.factcheck): every figure in that text is recomputed from source; a figure that isn't fails the fact gate."""
    best: tuple[float, int, str, Any] | None = None
    problems_all: list[str] = []
    for i, _ in enumerate(f.templates):
        try:
            text = f.text(i)
        except Exception as e:  # noqa: BLE001
            problems_all.append(f"template {i}: {e}")
            continue
        kind = next((n.split(":", 1)[1] for n in f.notes if n.startswith("family:")), "")
        probs = gate.problems(text, f) + [f"broken: {b}" for b in originality.broken(text)] + catalyst_problems(f, text, kind)
        if probs:
            problems_all += [f"template {i}: {p}" for p in probs]
            continue
        sc = originality.score(text, finding=f, now=now, repeats=repeats)
        if best is None or sc.total > best[0]:
            best = (sc.total, i, text, sc)
    chart_problem = ""
    try:
        from app.growth import graphics

        graphics.to_spec(f.chart, "x", f)
    except Exception as e:  # noqa: BLE001 - SpecError: the chart can't be drawn honestly
        chart_problem = f"{type(e).__name__}: {e}"
    if fetch is not None and any(x.startswith("verify|") for x in f.notes):
        bad = verify(f, fetch)
        if bad:
            chart_problem = (chart_problem + "; " if chart_problem else "") + "re-read: " + "; ".join(bad)
    fc = None
    if best and factcheck is not None:
        from app.growth import factcheck as fcm

        fc = fcm.check(f, x_text(f, best[2]), factcheck, rerun=rerun)
        if not fc["ok"]:
            bad = "; ".join(f"{r['key']}: {r.get('why')}" for r in fc["numbers"] if not r.get("ok"))
            chart_problem = (chart_problem + "; " if chart_problem else "") + "recompute: " + bad
    missing = src.rights_missing(f.sources, settings)
    out = {"key": f.key, "detector": f.detector, "format": f.format, "subject": f.subject, "headline": f.headline, "as_of": f.as_of.isoformat(),
           "sources": f.sources, "attribution": f.attribution, "calculation": f.calculation, "rarity": round(f.rarity, 3),
           "fact_gate": "pass" if best and not chart_problem else "fail", "fact_problems": ([] if best else problems_all[:6]) + ([chart_problem] if chart_problem else []),
           "licence": "publishable" if not missing else "blocked", "rights_missing": missing,
           "licence_status": {s: src.status(s, settings) for s in f.sources},
           "catalyst": dict(f.catalyst) if f.catalyst else {"status": "not investigated" if "family:market" in f.notes else
                                                             "n/a: the figure is from a primary filing or statistic"}}
    out["chart_ok"] = not chart_problem or "recompute:" in chart_problem or "re-read:" in chart_problem
    out["fact_check"] = fc
    if best:
        out.update({"text": best[2], "template": best[1], "score": round(best[0], 1), "band": best[3].band, "rubric": best[3].to_dict(),
                    "x_text": x_text(f, best[2]), "telegram": telegram_text(f, best[2]), "series": SERIES.get(f.detector, "Originals")})
    else:
        out.update({"text": "", "score": 0.0, "band": "broken", "rubric": None})
    out["routing"] = routing(out, settings)
    return out


def slate(cands: list[dict[str, Any]], n: int = SLATE, per_detector: int = PER_DETECTOR) -> list[dict[str, Any]]:
    """Best first; candidates that failed the fact gate never enter; one per detector + subject; at most per_detector per detector."""
    ok = sorted((c for c in cands if c["fact_gate"] == "pass"), key=lambda c: -c["score"])
    out: list[dict[str, Any]] = []
    per: dict[str, int] = {}
    seen: set[tuple[str, str]] = set()
    for c in ok:
        k = (c["detector"], c["subject"])
        if k in seen or per.get(c["detector"], 0) >= per_detector:
            continue
        seen.add(k)
        per[c["detector"]] = per.get(c["detector"], 0) + 1
        out.append(c)
        if len(out) >= n:
            break
    return out


def discover(mem: Memory | None, filings: Any, as_of: date, *, settings: Any = None, now: datetime | None = None, render_top: int = 0,
             img_dir: str | Path | None = None, market: bool = True, repeats: dict[tuple[str, str], int] | None = None,
             fetch: Any = None, factcheck: Any = None, rerun: dict[str, dict[str, float]] | None = None, db: Any = None,
             resolver: Any = None) -> dict[str, Any]:
    """Run every detector, evaluate every finding, rank the slate and (optionally) render the top charts to img_dir. Returns
    {found, evaluated: [...], slate: [...], errors}. Pure apart from the optional PNG files."""
    now = now or datetime.now(timezone.utc)
    found, errors = run_detectors(mem, filings, as_of, market=market, db=db, fetch=fetch, now=now, resolver=resolver)
    by_key = {f.key: f for f in found}
    if factcheck is not None:
        from app.growth.factcheck import Memo

        factcheck = Memo(factcheck)  # one fresh read per URL for the whole run
    ev = [evaluate(f, now=now, settings=settings, repeats=(repeats or {}).get((f.detector, f.subject), 0), fetch=fetch, factcheck=factcheck,
                   rerun=(rerun or {}).get(f.key)) for f in found]
    top = slate(ev)
    if render_top and img_dir:
        from app.growth import graphics

        Path(img_dir).mkdir(parents=True, exist_ok=True)
        for rank, c in enumerate(top[:render_top], 1):
            f = by_key[c["key"]]
            try:
                png, meta = graphics.render_graphic(f.chart, "x", f)
                p = Path(img_dir) / f"{rank:02d}_{f.detector}_{str(f.subject).replace('/', '-').replace(':', '-')}.png"
                p.write_bytes(png)
                c["image"] = str(p)
                c["image_meta"] = {k: meta.get(k) for k in ("label_overlaps", "size", "kind")}
            except Exception as e:  # noqa: BLE001
                c["image_error"] = f"{type(e).__name__}: {e}"
    return {"as_of": as_of.isoformat(), "found": len(found), "evaluated": ev, "slate": top, "errors": errors,
            "findings": {c["key"]: by_key[c["key"]] for c in top}, "all_findings": by_key}


def run_job(db: Any, settings: Any, now: datetime | None = None) -> dict[str, Any]:
    """The daily job (jobs.growth_discovery), only registered while settings.originals_discovery != off. Collects the primary series into
    Market Memory, loads today's filings snapshot, discovers, and in "slate" mode queues the top candidates that pass every gate as Growth
    drafts (approval only). Never publishes."""
    from app.growth import primary

    now = now or datetime.now(timezone.utc)
    mode = str(getattr(settings, "originals_discovery", "off"))
    if mode == "off":
        return {"skipped": "originals_discovery off"}
    fetch = primary.Fetch()
    rep = primary.collect_series(db, fetch)
    fil = primary.load_filings(fetch, now.date(), insider_quarter=primary.last_complete_quarter(now.date()))
    res = discover(Memory.from_db(db), fil, now.date(), settings=settings, now=now, fetch=fetch, factcheck=primary.Fetch(), db=db)
    out = {"mode": mode, "collected": sum(rep["written"].values()), "collect_errors": rep["errors"][:5], "filing_errors": fil.errors[:5],
           "found": res["found"], "slate": [{k: c.get(k) for k in ("detector", "subject", "score", "licence", "text")} for c in res["slate"][:10]],
           "errors": res["errors"][:5]}
    out["drafted"] = queue(db, res, settings, include_generic=mode == "slate")
    return out


def queue(db: Any, res: dict[str, Any], settings: Any, *, include_generic: bool = False) -> list[int]:
    """The slate into the existing approval-only Originals queue (gr_drafts, status pending; Terminal Findings mirrors them): every candidate
    whose figures were recomputed from source; a finding already drafted this week is skipped (drafts.novelty). Never publishes."""
    from app.growth import drafts

    made = []
    keep = [c for c in res["slate"] if c.get("fact_check") and c["fact_check"].get("ok") and (include_generic or c["band"] == "interesting")]
    fresh = {f.key for f in drafts.novelty(db, [res["findings"][c["key"]] for c in keep], datetime.now(timezone.utc))}
    for c in keep:
        if c["key"] not in fresh:
            continue
        ver = {"ok": True, "by": "discovery", "fact_check": c["fact_check"], "score": c["score"], "band": c["band"], "routing": c["routing"],
               "x_text": c.get("x_text"), "series": c.get("series"), "catalyst": c.get("catalyst"), "licence": c["licence"], "rights_missing": c["rights_missing"]}
        d = drafts.create(db, res["findings"][c["key"]], settings=settings, use_writer=False, verification=ver)
        if d is not None:
            made.append(d.id)
    return made


# the market-anomaly lane and the official-series detectors plug in through register() (growth.detectors.market)
from app.growth.detectors import market as _market  # noqa: E402

_market.install()
