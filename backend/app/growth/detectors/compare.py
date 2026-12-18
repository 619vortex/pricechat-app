"""Comparison detectors for the originals discovery (owner, 2026-12-17: "autonomous discovery, interesting comparisons and actual publishable
content"). The owner's hand-made comparisons drew a median 64.5 impressions on X against 14 for news because they are surprising, simple
"X vs Y" framings with one clear number. These find such framings in cleared public-domain data only:

filings (primary.Filings: SEC companyfacts + the Monthly Treasury Statement)   series (Memory: FRED public-domain, BLS via FRED)
- rivalry            company vs company, past 12 months, with the turnaround   - real_price      then-vs-now in today's dollars (BLS + CPI)
- margin_gap         profit kept per $100 of sales, highest vs lowest         - price_yoy_record the biggest 12-month price jump since...
- company_vs_budget  a company's R&D / buybacks / profit vs a federal agency   - rate_vs_inflation the Fed's rate above inflation, longest run

Every number a post can show carries a fact-gate recipe (app.growth.factcheck): how to rebuild it from the raw filing or observation, so
the gate recomputes it from a fresh read before anything is queued. Pure functions: no database, no network.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from app.growth import factcheck as FC
from app.growth import fmt
from app.growth.detectors.primary import FRESH_MONTHLY, MARK_TO_MARKET, SHORT, _period_end
from app.growth.findings import Finding, chart, n, pts
from app.growth.memory import Memory

# --- quarterly history from companyfacts (Q4 derived from the 10-K) ---------------------------------------------------------------


def quarters(fx: dict[str, Any], metric: str) -> list[dict[str, Any]]:
    """Every fiscal quarter of a metric, oldest first: the 10-Q quarters as filed plus each fourth quarter derived as the 10-K year minus
    its three 10-Q quarters (companies rarely tag Q4 on its own). Each carries the recipe that rebuilds it from the filings."""
    rep = fx.get(metric) or {}
    cik = int(fx.get("cik") or 0)
    qs = [r for r in rep.get("quarter") or [] if len(r) > 5]
    out = {r[1]: {"start": r[0], "end": r[1], "value": r[2], "filed": r[3], "recipe": FC.xbrl(cik, r[5], r[0], r[1]), "derived": False} for r in qs}
    for y in rep.get("annual") or []:
        if len(y) <= 5 or y[1] in out:
            continue
        inside = sorted((q for q in qs if q[0] >= y[0] - timedelta(days=6) and q[1] <= y[1] - timedelta(days=60)), key=lambda q: q[1])
        if len(inside) != 3 or abs((inside[0][0] - y[0]).days) > 6:
            continue
        v = y[2] - sum(q[2] for q in inside)
        start = inside[-1][1] + timedelta(days=1)
        if not 75 <= (y[1] - start).days <= 125:  # 13 weeks, or a retailer's 16-week fourth quarter (Costco)
            continue
        out[y[1]] = {"start": start, "end": y[1], "value": v, "filed": y[3], "derived": True,
                     "recipe": FC.op("sub", FC.xbrl(cik, y[5], y[0], y[1]), FC.op("add", *[FC.xbrl(cik, q[5], q[0], q[1]) for q in inside]))}
    return [out[e] for e in sorted(out)]


def ttm(qs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Trailing-twelve-month sums over four CONTIGUOUS quarters (each starts within 10 days of the previous end), oldest first."""
    out = []
    for i in range(3, len(qs)):
        w = qs[i - 3:i + 1]
        if all(abs((w[k + 1]["start"] - w[k]["end"]).days) <= 10 for k in range(3)):
            out.append({"start": w[0]["start"], "end": w[-1]["end"], "value": sum(q["value"] for q in w), "filed": max(q["filed"] for q in w),
                        "recipe": FC.op("add", *[q["recipe"] for q in w])})
    return out


def _b(x: float) -> str:
    """$31.9 billion style (posts): one decimal under 100, none above."""
    a = abs(x)
    if a >= 1e12:
        s = f"${a / 1e12:,.2f} trillion"
    elif a >= 1e11:
        s = f"${a / 1e9:,.0f} billion"
    elif a >= 1e9:
        s = f"${a / 1e9:,.1f} billion"
    else:
        s = f"${a / 1e6:,.0f} million"
    return (fmt.MINUS if x < 0 else "") + s


def _px(x: float) -> str:
    """A shelf price: always dollars and cents ("$0.34", "$6.76")."""
    return f"${x:,.2f}"


TWELVE = {"m12": FC.checked(n(12, "12", "months in the window"), FC.const(12))}  # "past 12 months": a definition, not a measurement


def _mon(d: date) -> str:
    return f"{fmt.MON[d.month - 1]} {d.year}"


def _fresh(t: dict[str, Any], as_of: date, days: int = 130) -> bool:
    return (as_of - date.fromisoformat(str(t["filed"])[:10])).days <= days


# --- company vs company -------------------------------------------------------------------------------------------------------

PAIRS = (("NVDA", "AAPL"), ("NVDA", "MSFT"), ("MSFT", "AAPL"), ("GOOGL", "AAPL"), ("META", "GOOGL"), ("AMD", "INTC"), ("AVGO", "INTC"),
         ("NFLX", "DIS"), ("COST", "WMT"), ("AMZN", "WMT"), ("V", "MA"), ("SBUX", "MCD"), ("PLTR", "ORCL"), ("LLY", "JPM"), ("AVGO", "ORCL"),
         ("NVDA", "AMZN"), ("MSFT", "GOOGL"), ("UBER", "NKE"), ("KO", "SBUX"), ("TSLA", "BA"))
METRIC_WORD = {"revenue": ("revenue", "sales"), "net_income": ("profit", "profit")}


def rivalry(fil: Any, as_of: date, pairs: tuple[tuple[str, str], ...] = PAIRS, min_ratio: float = 1.15) -> list[Finding]:
    """Two famous companies, past 12 months of revenue or profit from their own filings: fires when today's leader was BEHIND at some point
    in the stored history (the turnaround is the story: "three years ago Apple made 5x Nvidia's profit; now Nvidia makes 1.8x Apple's")."""
    out = []
    for a, b in pairs:
        fa, fb = (fil.facts or {}).get(a), (fil.facts or {}).get(b)
        if not fa or not fb:
            continue
        for metric in ("net_income", "revenue"):
            if metric == "net_income" and (a in MARK_TO_MARKET or b in MARK_TO_MARKET):
                continue
            ta, tb = ttm(quarters(fa, metric)), ttm(quarters(fb, metric))
            if len(ta) < 8 or len(tb) < 8 or not _fresh(ta[-1], as_of) or not _fresh(tb[-1], as_of):
                continue
            pairs_ = []  # aligned TTM points: periods ending within 46 days of each other
            for x in ta:
                y = min(tb, key=lambda t: abs((t["end"] - x["end"]).days))
                if abs((y["end"] - x["end"]).days) <= 46:
                    pairs_.append((x, y))
            if len(pairs_) < 8:
                continue
            xa, xb = pairs_[-1]
            if xa["value"] <= 0 or xb["value"] <= 0:
                continue
            lead, lag = (a, b) if xa["value"] > xb["value"] else (b, a)
            la, lb = (xa, xb) if lead == a else (xb, xa)
            ratio = la["value"] / lb["value"]
            if ratio < min_ratio:
                continue
            hist = [(p, q) if lead == a else (q, p) for p, q in pairs_[:-4]]  # at least a year back: a turnaround, not a wobble
            lv = [p["value"] for p, _ in hist]
            gv = [q["value"] for _, q in hist]

            def normal(vals: list[float], i: int) -> bool:  # not a one-off dip (the 2017 tax-reform charges): >= 60% of the median around it
                near = sorted(vals[max(0, i - 8):i] + vals[i + 1:i + 9])
                return not near or vals[i] >= 0.75 * near[len(near) // 2]

            behind = [(p, q) for i, (p, q) in enumerate(hist) if 0 < p["value"] < q["value"] and normal(lv, i) and normal(gv, i)
                      and q["value"] / p["value"] <= 20]  # beyond 20x the comparison reads like an error, even when it isn't one
            if not behind:
                continue
            pt, qt = max(behind, key=lambda pq: pq[1]["value"] / max(pq[0]["value"], 1.0))  # the moment the lagger was furthest ahead
            if pt["value"] <= 0:
                continue
            then_ratio = qt["value"] / pt["value"]
            if then_ratio < 1.15:
                continue
            word, _ = METRIC_WORD[metric]
            sa, sb = SHORT.get(lead, lead), SHORT.get(lag, lag)
            nums = {"a_now": FC.checked(n(la["value"], _b(la["value"]), f"{sa} {word}, 12 months to {la['end']}"), la["recipe"]),
                    "b_now": FC.checked(n(lb["value"], _b(lb["value"]), f"{sb} {word}, 12 months to {lb['end']}"), lb["recipe"]),
                    "ratio": FC.checked(n(ratio, fmt.mult(ratio), f"{sa} / {sb}"), FC.op("div", la["recipe"], lb["recipe"])),
                    "a_then": FC.checked(n(pt["value"], _b(pt["value"]), f"{sa} {word}, 12 months to {pt['end']}"), pt["recipe"]),
                    "b_then": FC.checked(n(qt["value"], _b(qt["value"]), f"{sb} {word}, 12 months to {qt['end']}"), qt["recipe"]),
                    "then_ratio": FC.checked(n(then_ratio, fmt.mult(then_ratio), f"{sb} / {sa} then"), FC.op("div", qt["recipe"], pt["recipe"])),
                    "then": n(0, _mon(pt["end"]), "the 12 months then ended"), "now_end": n(0, _mon(la["end"]), "latest 12 months end"), **TWELVE}
            words = {"a": sa, "b": sb, "as": sa + ("'" if sa.endswith("s") else "'s"), "bs": sb + ("'" if sb.endswith("s") else "'s")}
            templates = [f"{{a}} vs {{b}}, {word} over the past 12 months:\n{{a}}: {{a_now}}\n{{b}}: {{b_now}}\n\n"
                         f"In the 12 months to {{then}} it was the other way round: {{b}} made {{then_ratio}} {{as}} {word}.",
                         f"In the 12 months to {{then}}, {{b}} made {{then_ratio}} as much {word} as {{a}}.\n\nNow {{a}} makes {{ratio}} {{bs}}: "
                         f"{{a_now}} vs {{b_now}} over the past 12 months."]
            calc = (f"companyfacts {metric}, trailing 4 quarters (Q4 = 10-K year minus 10-Q quarters): {lead} {la['start']}..{la['end']} = {la['value']:.0f}; "
                    f"{lag} {lb['start']}..{lb['end']} = {lb['value']:.0f}; ratio {ratio:.3f}; then {pt['end']}: {pt['value']:.0f} vs {qt['value']:.0f}")
            al = [(p, q) if lead == a else (q, p) for p, q in pairs_]
            series = [{"name": sa, "points": pts([(p["end"], p["value"] / 1e9) for p, _ in al], 2), "role": "pos", "label": sa},
                      {"name": sb, "points": pts([(q["end"], q["value"] / 1e9) for _, q in al], 2), "role": "context", "label": sb}]
            fresh = max(date.fromisoformat(str(la["filed"])[:10]), date.fromisoformat(str(lb["filed"])[:10]))
            out.append(Finding(
                key=f"rivalry:{lead}-{lag}:{metric}:{la['end'].isoformat()}", format="filings", detector="rivalry", subject=f"{lead}-{lag}",
                headline=f"{sa} vs {sb}: 12-month {word} {_b(la['value'])} vs {_b(lb['value'])}; in {pt['end'].year} {sb} made {then_ratio:.1f}x",
                numbers=nums, words=words, templates=templates, window=f"{al[0][0]['end']}..{la['end']}", series=[f"sec:{lead}:{metric}", f"sec:{lag}:{metric}"],
                sources=["sec_edgar"], as_of=fresh, calculation=calc, rarity=min(1.0, 0.55 + min(then_ratio, 5) / 20 + min(ratio, 4) / 20),
                comparatives=["more"],
                chart=chart("series_with_marker", f"{sa} vs {sb}: {word}", "SEC filings", series,
                            annotations=[{"type": "marker", "x": la["end"].isoformat(), "label": "{a_now}"}],
                            sources=["sec_edgar"], as_of=fresh, hero="ratio", hero_role="pos",
                            headline=f"{{as}} {word} vs {{bs}}, past 12 months ({{b}} made {{then_ratio}} {{as}} in the 12 months to {{then}})",
                            dek=f"{word.capitalize()} over the trailing 12 months, US$ billions, from each company's 10-K and 10-Q filings",
                            y_format="num", as_of_label=f"filings to {fmt.day(fresh)}", options={"end_labels": True})))
    return out


# --- profit per $100 of sales ------------------------------------------------------------------------------------------------


def _per_100(m: float) -> str:
    """Profit kept per $100 of sales; a loss is "−$20.09", never "$-20.09"."""
    return f"{'−' if m < 0 else ''}${abs(m):.2f}"


def margin_gap(fil: Any, as_of: date, min_names: int = 8) -> list[Finding]:
    """Net profit kept from every $100 of sales over the past 12 months, across the watchlist: the highest vs the lowest (positive) margin."""
    rows = []
    for t, fx in (fil.facts or {}).items():
        if t in MARK_TO_MARKET or t == "JPM":  # a bank's "revenue" isn't sales
            continue
        r, p = ttm(quarters(fx, "revenue")), ttm(quarters(fx, "net_income"))
        if not r or not p or r[-1]["end"] != p[-1]["end"] or not _fresh(r[-1], as_of) or r[-1]["value"] <= 0:
            continue
        m = 100 * p[-1]["value"] / r[-1]["value"]
        if not -100 < m < 90:
            continue
        rows.append((m, t, r[-1], p[-1]))
    rows.sort(key=lambda x: -x[0])
    pos = [x for x in rows if x[0] > 0]
    if len(rows) < min_names or len(pos) < 2:
        return []
    hi, lo = pos[0], pos[-1]
    if hi[0] < 5 * lo[0]:
        return []
    nums = {"hi": FC.checked(n(hi[0], _per_100(hi[0]), f"{hi[1]} net profit per $100 of revenue"), FC.op("div", hi[3]["recipe"], hi[2]["recipe"], k=100)),
            "lo": FC.checked(n(lo[0], _per_100(lo[0]), f"{lo[1]} net profit per $100 of revenue"), FC.op("div", lo[3]["recipe"], lo[2]["recipe"], k=100)),
            "hundred": FC.checked(n(100, "$100", "per $100 of sales"), FC.const(100)),
            "hi_rev": FC.checked(n(hi[2]["value"], _b(hi[2]["value"]), f"{hi[1]} revenue, 12 months"), hi[2]["recipe"]),
            "lo_rev": FC.checked(n(lo[2]["value"], _b(lo[2]["value"]), f"{lo[1]} revenue, 12 months"), lo[2]["recipe"]), **TWELVE}
    words = {"hi_n": SHORT.get(hi[1], hi[1]), "lo_n": SHORT.get(lo[1], lo[1])}
    templates = ["Out of every {hundred} in sales over the past 12 months:\n{hi_n} kept {hi} as profit.\n{lo_n} kept {lo}.",
                 "{hi_n} keeps {hi} of every {hundred} it sells as profit. {lo_n} keeps {lo}, on {lo_rev} of sales over the past 12 months."]
    calc = "; ".join(f"{t}: net income {p['value']:.0f} / revenue {r['value']:.0f} ({r['start']}..{r['end']}) = {m:.3f}%" for m, t, r, p in rows)
    last = max(date.fromisoformat(str(x[2]["filed"])[:10]) for x in rows)
    return [Finding(
        key=f"margin_gap:{hi[1]}-{lo[1]}:{last.isoformat()}", format="filings", detector="margin_gap", subject=f"{hi[1]}-{lo[1]}",
        headline=f"Profit per $100 of sales: {words['hi_n']} ${hi[0]:.2f}, {words['lo_n']} ${lo[0]:.2f}", numbers=nums, words=words, templates=templates,
        window="trailing 12 months", series=[f"sec:{t}:margin" for _, t, _, _ in rows], sources=["sec_edgar"], as_of=last, calculation=calc,
        rarity=min(1.0, 0.5 + min(hi[0] / lo[0], 30) / 60), comparatives=[],
        chart=chart("rank_table", "Profit kept from every $100 of sales", "SEC filings", [], sources=["sec_edgar"], as_of=last, hero="hi", hero_role="pos",
                    headline="of every $100 of sales: what {hi_n} kept as profit over the past 12 months ({lo_n}: {lo})",
                    dek="Net income divided by revenue, trailing 12 months, from each company's 10-K and 10-Q filings", y_format="num",
                    rows=[{"label": SHORT.get(t, t), "value": round(m, 2), "display": _per_100(m), "highlight": t in (hi[1], lo[1]),
                           "role": "pos" if m > 0 else "neg"} for m, t, _, _ in rows],
                    as_of_label=f"filings to {fmt.day(last)}", options={}))]


# --- a company vs a federal agency ---------------------------------------------------------------------------------------------

AGENCIES = {  # MTS table 5 line -> what a post calls it (agencies whose net outlays are an ordinary budget, not loan or refund accounting)
    "Total--National Aeronautics and Space Administration": "NASA", "Total--National Science Foundation": "the National Science Foundation",
    "Total--Department of Energy": "the Department of Energy", "Total--Department of State": "the State Department",
    "Total--Department of Justice": "the Justice Department", "Total--Environmental Protection Agency": "the EPA",
    "Total--Federal Emergency Management Agency": "FEMA", "Total--Federal Aviation Administration": "the FAA",
    "Total--Department of Commerce": "the Commerce Department", "Total--Legislative Branch": "Congress and its agencies",
    "Total--Judicial Branch": "the federal courts", "Total--Department of Homeland Security": "Homeland Security",
    "Total--Department of the Interior": "the Interior Department", "Total--Department of Transportation": "the Transportation Department",
}
FAME = {"NASA": 1.0, "FEMA": 0.9, "Congress and its agencies": 0.7, "the EPA": 0.85, "the FAA": 0.8, "the State Department": 0.8,
        "the Justice Department": 0.75, "the federal courts": 0.75, "Homeland Security": 0.75, "the National Science Foundation": 0.7}
SPEND = {"rnd": ("spent", "on research and development"), "buybacks": ("spent", "buying back its own shares"), "net_income": ("made", "in profit")}


def company_vs_budget(fil: Any, as_of: date, lo: float = 1.5, hi: float = 6.0) -> list[Finding]:
    """A company's 12-month R&D, buybacks or profit (its filings) against a federal agency's whole fiscal-year outlays (Monthly Treasury
    Statement): the most famous agency it beats by 1.1x-6x. One finding per company, its most striking metric."""
    if not fil.budget or not fil.budget_fy:
        return []
    budget = {AGENCIES[k]: (k, v) for k, v in fil.budget.items() if k in AGENCIES and v > 0}
    if len(budget) < 5:
        return []
    out = []
    for t, fx in (fil.facts or {}).items():
        if t in MARK_TO_MARKET:
            continue
        best = None
        for metric in ("rnd", "buybacks", "net_income"):
            tt = ttm(quarters(fx, metric))
            if not tt or not _fresh(tt[-1], as_of) or tt[-1]["value"] <= 0:
                continue
            v = tt[-1]["value"]
            for name, (line, b) in budget.items():
                r = v / b
                if lo <= r <= hi:
                    sc = FAME.get(name, 0.5) + (0.15 if metric == "rnd" else 0.1 if metric == "buybacks" else 0) - 0.3 * abs(math.log(r / 3))
                    if best is None or sc > best[0]:
                        best = (sc, metric, tt[-1], name, line, b, r)
        if best is None:
            continue
        _, metric, tv, name, line, b, r = best
        who = SHORT.get(t, t)
        verb, what = SPEND[metric]
        fy = fil.budget_fy
        nums = {"v": FC.checked(n(tv["value"], _b(tv["value"]), f"{who} {metric}, 12 months to {tv['end']}"), tv["recipe"]),
                "agency": FC.checked(n(b, _b(b), f"{name} net outlays, fiscal {fy}"), FC.mts(fy, line)),
                "ratio": FC.checked(n(r, fmt.mult(r), "company / agency"), FC.op("div", tv["recipe"], FC.mts(fy, line))),
                "fy": n(0, str(fy), "federal fiscal year"), "end": n(0, _mon(tv["end"]), "12 months ending"), **TWELVE}
        words = {"who": who, "name": name, "name_c": name[0].upper() + name[1:]}
        templates = [f"{{who}} {verb} {{v}} {what} over the past {{m12}} months.\n\nThat's {{ratio}} what {{name}} spent in all of fiscal {{fy}} ({{agency}}).",
                     f"{{name_c}} spent {{agency}} in fiscal {{fy}}.\n\n{{who}} {verb} {{v}} {what} in the past {{m12}} months: {{ratio}} as much."]
        calc = (f"{t} {metric} trailing 4 quarters {tv['start']}..{tv['end']} = {tv['value']:.0f}; MTS table 5 FY{fy} net outlays '{line}' = {b:.2f}; "
                f"ratio {r:.3f}")
        near = sorted(((nm, x) for nm, (_, x) in budget.items()), key=lambda kv: abs(math.log(kv[1] / tv["value"])))[:7]  # agencies of a similar size
        near = near if any(nm == name for nm, _ in near) else near[:6] + [(name, b)]
        rows = [{"label": f"{who} ({'R&D' if metric == 'rnd' else 'buybacks' if metric == 'buybacks' else 'profit'})", "value": round(tv["value"] / 1e9, 1),
                 "display": _b(tv["value"]), "highlight": True, "role": "pos"}]
        rows += [{"label": nm[0].upper() + nm[1:], "value": round(x / 1e9, 1), "display": _b(x), "highlight": nm == name,
                  "role": "highlight" if nm == name else "context"} for nm, x in near]
        rows.sort(key=lambda r: -r["value"])
        fresh = date.fromisoformat(str(tv["filed"])[:10])
        out.append(Finding(
            key=f"company_vs_budget:{t}:{metric}:{tv['end'].isoformat()}:{fy}", format="filings", detector="company_vs_budget", subject=t,
            headline=f"{who}'s 12-month {metric} {_b(tv['value'])} vs {name}'s FY{fy} outlays {_b(b)}", numbers=nums, words=words, templates=templates,
            window=f"{tv['start']}..{tv['end']} vs FY{fy}", series=[f"sec:{t}:{metric}", f"mts:{line}"], sources=["sec_edgar", "treasury"], as_of=fresh,
            calculation=calc, rarity=min(1.0, 0.55 + FAME.get(name, 0.5) / 4), comparatives=["all"],
            chart=chart("rank_table", f"{who} vs the federal budget", "SEC filings", [], sources=["sec_edgar", "treasury"], as_of=fresh, hero="v",
                        hero_role="pos", headline=f"{verb} by {{who}} {what} in 12 months; {{name}} spent {{agency}} in fiscal {{fy}}",
                        dek=f"{who}: trailing 12 months from its filings. Agencies: net outlays, fiscal {fy} (Monthly Treasury Statement)",
                        y_format="num", rows=rows, as_of_label=f"filings to {fmt.day(fresh)}; Treasury FY{fy}", options={})))
    return out


# --- prices vs inflation (BLS) -------------------------------------------------------------------------------------------------


def _cpi_at(cpi: Any, d: date) -> float | None:
    return cpi.value(d)


def real_price(mem: Memory, as_of: date, cpi_id: str = "CPIAUCSL", min_change: float = 25.0) -> list[Finding]:
    """An everyday price then and now in TODAY's dollars (BLS average price x CPI now / CPI then), from the first month the series has:
    "adjusted for inflation, a gallon of milk cost $X in 1995; today it's $Y". Fires on a real change of min_change% or more either way."""
    from app.growth.primary import EVERYDAY

    cpi = mem.get(f"fred:{cpi_id}")
    if not cpi:
        return []
    out = []
    for sid, (what, short) in EVERYDAY.items():
        s = mem.get(f"fred:{sid}")
        if not s:
            continue
        s = s.upto(as_of)
        if len(s) < 120 or (as_of - s.last).days > FRESH_MONTHLY:
            continue
        d1, p1 = s.last, s.values[-1]
        c1 = _cpi_at(cpi, d1)
        start = next(((d, v) for d, v in zip(s.dates, s.values) if _cpi_at(cpi, d) and d.month == d1.month), None)  # same month: no seasonality
        if c1 is None or start is None or (d1 - start[0]).days < 365 * 15:
            continue
        d0, p0 = start
        c0 = _cpi_at(cpi, d0)
        real0 = p0 * c1 / c0  # type: ignore[operator]
        ch = (p1 / real0 - 1) * 100
        if abs(ch) < min_change:
            continue
        F = FC.fred
        r_real0 = FC.op("mul", F(sid, d0), FC.op("div", F(cpi_id, d1), F(cpi_id, d0)))
        nums = {"p1": FC.checked(n(p1, _px(p1), f"{what}, {fmt.month_year(d1)}"), F(sid, d1)),
                "p0": FC.checked(n(p0, _px(p0), f"{what}, {fmt.month_year(d0)}, at the time"), F(sid, d0)),
                "real0": FC.checked(n(real0, _px(real0), f"{what}, {fmt.month_year(d0)}, in {fmt.month_year(d1)} dollars"), r_real0),
                "ch": FC.checked(n(ch, fmt.pct(ch), "real change"), FC.op("pct", F(sid, d1), r_real0)),
                "y0": n(0, str(d0.year), "then"), "m1": n(0, _mon(d1), "latest month")}
        cheaper = ch < 0
        What = what[0].upper() + what[1:]
        templates = [(f"Adjusted for inflation, {what} is {'cheaper' if cheaper else 'more expensive'} than in {{y0}}.\n\n"
                      f"{{y0}}: {{p0}}, which is {{real0}} in today's money.\nNow ({{m1}}): {{p1}}."),
                     f"{What}: {{p0}} in {{y0}}. That's {{real0}} in today's dollars. Today it costs {{p1}}, "
                     + ("less than it did then once you count inflation." if cheaper else "more than it did then even after inflation.")]
        calc = (f"{sid} {d0} = {p0}, {d1} = {p1}; CPIAUCSL {d0} = {c0}, {d1} = {c1}; real then = {p0} x {c1}/{c0} = {real0:.4f}; change {ch:.2f}%")
        line = [(d, v * c1 / cpi.value(d)) for d, v in zip(s.dates, s.values) if cpi.value(d) and d >= d0]  # type: ignore[operator]
        out.append(Finding(
            key=f"real_price:{sid}:{d1.isoformat()}", format="everyday", detector="real_price", subject=short,
            headline=f"{What}: {_px(real0)} in {d0.year} in today's dollars, {_px(p1)} now", numbers=nums, words={}, templates=templates,
            window=f"{d0}..{d1}", series=[s.key, cpi.key], sources=["bls"], as_of=_period_end(d1), calculation=calc,
            rarity=min(1.0, 0.45 + abs(ch) / 100 + (0.15 if cheaper else 0)), comparatives=["less", "more"] if cheaper else ["more"],
            chart=chart("series_with_marker", f"{What} in today's dollars", "Everyday prices",
                        [{"name": "price in today's dollars", "points": pts(line, 3), "role": "neg" if cheaper else "pos", "label": ""}],
                        annotations=[{"type": "marker", "x": d1.isoformat(), "label": "{m1}: {p1}"},
                                     {"type": "point_label", "x": d0.isoformat(), "label": "{y0}: {real0}"}],
                        sources=["bls"], as_of=d1, hero="real0", hero_role="highlight",
                        headline=f"{what} in {{y0}}, in today's dollars. Now: {{p1}}",
                        dek="BLS average retail price, U.S. city average, adjusted to today's dollars with the CPI (all items)", y_format="num",
                        as_of_label=f"monthly, latest {fmt.month_year(d1)}", options={"end_labels": False})))
    return out


def price_yoy_record(mem: Memory, as_of: date, min_years: int = 10) -> list[Finding]:
    """An everyday price's change over 12 months that is the biggest rise (or fall) in at least min_years years of BLS data."""
    from app.growth.primary import EVERYDAY

    out = []
    for sid, (what, short) in EVERYDAY.items():
        s = mem.get(f"fred:{sid}")
        if not s:
            continue
        s = s.upto(as_of)
        if len(s) < 120 or (as_of - s.last).days > FRESH_MONTHLY:
            continue
        val = dict(zip(s.dates, s.values))
        yoy = []
        for d, v in zip(s.dates, s.values):
            d_1 = date(d.year - 1, d.month, 1)
            if d_1 in val and val[d_1] > 0:
                yoy.append((d, (v / val[d_1] - 1) * 100))
        if len(yoy) < 60:
            continue
        d1, c = yoy[-1]
        for up in (True, False):
            if (c <= 5) if up else (c >= -5):
                continue
            beyond = [(d, x) for d, x in yoy[:-1] if (x >= c if up else x <= c)]
            since = beyond[-1][0] if beyond else yoy[0][0]
            if (d1 - since).days < 365.25 * min_years:
                continue
            p1, p0 = val[d1], val[date(d1.year - 1, d1.month, 1)]
            d0 = date(d1.year - 1, d1.month, 1)
            F = FC.fred
            nums = {"c": FC.checked(n(c, fmt.pct(c), f"{what}, 12-month change"), FC.op("pct", F(sid, d1), F(sid, d0))),
                    "p1": FC.checked(n(p1, _px(p1), f"{what}, {fmt.month_year(d1)}"), F(sid, d1)),
                    "p0": FC.checked(n(p0, _px(p0), f"{what}, {fmt.month_year(d0)}"), F(sid, d0)), **TWELVE,
                    "since": n(0, str(since.year), "last time the 12-month change was at least this big"),
                    "m1": n(0, _mon(d1), "latest month"), "m0": n(0, _mon(d0), "a year earlier")}
            What = what[0].upper() + what[1:]
            ever = not beyond
            tail = "the biggest 12-month " + ("jump" if up else "drop") + (" in BLS data back to {since}." if ever else " since {since}.")
            templates = [f"{What}: {{p0}} in {{m0}}, {{p1}} in {{m1}}. That's {{c}} in a year, " + tail,
                         f"The average price of {what} is {'up' if up else 'down'} {{c}} from a year ago ({{p1}}), " + tail]
            calc = f"{sid}: {d0} = {p0}, {d1} = {p1}, change {c:.2f}%; last 12-month change {'>=' if up else '<='} it: {beyond[-1] if beyond else None}"
            out.append(Finding(
                key=f"price_yoy_record:{sid}:{'up' if up else 'down'}:{d1.isoformat()}", format="everyday", detector="price_yoy_record", subject=short,
                headline=f"{What} {fmt.pct(c)} in a year, the biggest {'rise' if up else 'fall'} since {since.year}", numbers=nums, words={},
                templates=templates, window=f"since {yoy[0][0]}", series=[s.key], sources=["bls"], as_of=_period_end(d1), calculation=calc,
                rarity=min(1.0, 0.45 + (d1 - since).days / 365.25 / 40 + min(abs(c), 50) / 150), comparatives=["biggest"] + (["back to"] if ever else []),
                chart=chart("series_with_marker", f"{What}: change over 12 months", "Everyday prices",
                            [{"name": "12-month change", "points": pts([(d, x) for d, x in yoy if d >= since - timedelta(days=365 * 2)], 2),
                              "role": "pos" if up else "neg", "label": ""}],
                            annotations=[{"type": "marker", "x": d1.isoformat(), "label": "{m1}: {c}"}], sources=["bls"], as_of=d1, hero="c",
                            hero_role="pos" if up else "neg", headline=f"{what} in 12 months, the biggest {'rise' if up else 'fall'} since {{since}}",
                            dek="BLS average retail price, U.S. city average, change vs the same month a year earlier", y_format="pct",
                            as_of_label=f"monthly, latest {fmt.month_year(d1)}", options={"end_labels": False})))
            break
    return out


def rate_vs_inflation(mem: Memory, as_of: date, rate_id: str = "FEDFUNDS", cpi_id: str = "CPIAUCSL", min_run: int = 12) -> list[Finding]:
    """The Fed's rate vs inflation (CPI, 12-month change): how many months in a row the rate has been above (or below) it, and the last
    time a run was this long."""
    r, c = mem.get(f"fred:{rate_id}"), mem.get(f"fred:{cpi_id}")
    if not r or not c:
        return []
    cv = dict(zip(c.dates, c.values))
    rows = []
    for d, v in zip(r.dates, r.values):
        d_1 = date(d.year - 1, d.month, 1)
        if d <= as_of and d in cv and d_1 in cv:
            rows.append((d, v, (cv[d] / cv[d_1] - 1) * 100))
    if len(rows) < 120 or (as_of - rows[-1][0]).days > FRESH_MONTHLY:
        return []
    above = rows[-1][1] > rows[-1][2]
    k = len(rows) - 1
    while k > 0 and (rows[k - 1][1] > rows[k - 1][2]) == above:
        k -= 1
    run = len(rows) - k
    if run < min_run:
        return []
    runs, i = [], 0  # earlier runs of the same sign, (end date, length)
    while i < k:
        j = i
        while j < k and (rows[j][1] > rows[j][2]) == (rows[i][1] > rows[i][2]):
            j += 1
        if (rows[i][1] > rows[i][2]) == above:
            runs.append((rows[j - 1][0], j - i))
        i = j
    longer = [e for e, ln in runs if ln >= run]
    since = longer[-1] if longer else None
    if since is not None and (rows[-1][0] - since).days < 365 * 8:
        return []
    d1, v1, i1 = rows[-1]
    d_1 = date(d1.year - 1, d1.month, 1)
    F = FC.fred
    nums = {"run": FC.checked(n(run, f"{run} months", "months in a row"), {"src": "fred_run", "a": rate_id, "b_yoy": cpi_id, "end": d1.isoformat()}),
            "rate": FC.checked(n(v1, f"{v1:.2f}%", "effective federal funds rate"), F(rate_id, d1)),
            "infl": FC.checked(n(i1, f"{i1:.1f}%", "CPI inflation, 12 months"), FC.op("pct", F(cpi_id, d1), F(cpi_id, d_1))),
            "m1": n(0, _mon(d1), "latest month"), "since": n(0, str(since.year) if since else str(rows[0][0].year), "last run this long")}
    ever = since is None
    tail = (" The longest run in the data back to {since}." if ever else " The longest run since {since}.")
    if above:
        templates = ["The Fed's interest rate has been above inflation for {run} in a row." + tail + "\n\n{m1}: rate {rate}, inflation {infl}.",
                     "Cash has out-earned inflation for {run} straight: the Fed's rate is {rate}, inflation {infl} ({m1})." + tail]
    else:
        templates = ["The Fed's interest rate has been below inflation for {run} in a row." + tail + "\n\n{m1}: rate {rate}, inflation {infl}."]
    calc = f"{rate_id} vs 12-month change of {cpi_id}, monthly; run of {'rate > inflation' if above else 'rate <= inflation'} = {run} months to {d1}; previous run at least as long ended {since}"
    return [Finding(
        key=f"rate_vs_inflation:{'above' if above else 'below'}:{d1.isoformat()}", format="macro", detector="rate_vs_inflation", subject="fed-vs-cpi",
        headline=f"Fed funds {'above' if above else 'below'} inflation {run} months in a row", numbers=nums, words={}, templates=templates,
        window=f"since {rows[0][0]}", series=[r.key, c.key], sources=sorted({"fred", "bls"}), as_of=_period_end(d1), calculation=calc,
        rarity=min(1.0, 0.45 + run / 80 + (0.15 if ever else 0)), comparatives=["longest"] + (["back to"] if ever else []),
        chart=chart("series_with_marker", "The Fed's rate vs inflation", "Rates",
                    [{"name": "Fed funds rate", "points": pts([(d, v) for d, v, _ in rows if d.year >= 2000], 2), "role": "pos", "label": "Fed rate"},
                     {"name": "inflation", "points": pts([(d, x) for d, _, x in rows if d.year >= 2000], 2), "role": "context", "label": "Inflation"}],
                    annotations=[{"type": "marker", "x": d1.isoformat(), "label": "{rate}"}], sources=sorted({"fred", "bls"}), as_of=d1, hero="run",
                    hero_role="pos" if above else "neg", headline=f"in a row with the Fed's rate {'above' if above else 'below'} inflation",
                    dek="Effective federal funds rate vs CPI (all items) 12-month change, monthly, %", y_format="num",
                    as_of_label=f"monthly, latest {fmt.month_year(d1)}", options={"end_labels": True}))]


SERIES_DETECTORS = {"real_price": real_price, "price_yoy_record": price_yoy_record, "rate_vs_inflation": rate_vs_inflation}
FILING_DETECTORS = {"rivalry": rivalry, "margin_gap": margin_gap, "company_vs_budget": company_vs_budget}
