"""Originals discovery detectors over PRIMARY public-domain data (owner, 2026-12-17: "original financial intelligence, not another news
aggregator"; "surprising, understandable, entertaining and financially relevant, not just technically accurate").

Each one encodes a hook that worked in the owner's own handwritten posts (then-vs-now prices, everyday objects, rivalry, a number that is
bigger or smaller than people expect), measured on long official histories instead of a 3-year exchange window:

series (Memory: fred:<ID>, tsy:*)              filings (primary.Filings snapshot)
- work_minutes   everyday prices in minutes     - quarter_beats_year  one quarter's revenue > a whole earlier year
                 of the average worker's pay    - buyback_scale       a company's buybacks vs every filer's revenue
- price_rank     everyday price changes vs CPI  - holdings_change     famous managers' 13F: new stakes, exits
- debt_pace      national debt: each trillion   - insider_cluster     several insiders buying their own stock
- spending_cross interest vs defense spending
- long_record    decade-scale highs and lows

Pure functions, like every Growth detector: no database, no network, no model. A detector without enough data returns []. Every figure a
post may show is formatted here, once (Finding.numbers), so the figures gate can hold any rewording to them.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from app.growth import factcheck as FC
from app.growth import fmt
from app.growth.findings import Finding, chart, n, pts
from app.growth.memory import Memory, Series

FRESH_MONTHLY = 75  # days: a monthly series' newest point may be this old (BLS publishes about two weeks after the month)
FRESH_DAILY = 10


def _period_end(d: date, months: int = 1) -> date:
    """FRED dates a monthly / quarterly value by the period's FIRST day; a finding is as of the period's last day."""
    m = d.month - 1 + months
    return date(d.year + m // 12, m % 12 + 1, 1) - timedelta(days=1)


def _src(s: Series) -> list[str]:
    return [s.source or "fred"]


def _mins(x: float) -> str:
    return f"{x:,.1f} minutes" if x < 100 else f"{x:,.0f} minutes"


def _months_aligned(a: Series, b: Series) -> list[tuple[date, float, float]]:
    bm = dict(zip(b.dates, b.values))
    return [(d, v, bm[d]) for d, v in zip(a.dates, a.values) if d in bm and bm[d] > 0]


# --- everyday prices --------------------------------------------------------------------------------------------------------------


def work_minutes(mem: Memory, as_of: date, items: dict[str, tuple[str, str]] | None = None, pay_id: str = "CES0500000003") -> list[Finding]:
    """An everyday item's price in minutes of the average U.S. private-sector worker's pay (BLS average price / BLS average hourly
    earnings x 60), now vs the first month both exist (March 2006). Fires when the work-time changed by 25% or more, or is the most it has
    ever been in the stored history."""
    from app.growth.primary import EVERYDAY

    pay = mem.get(f"fred:{pay_id}")
    if not pay:
        return []
    out = []
    for sid, (what, short) in (items or EVERYDAY).items():
        s = mem.get(f"fred:{sid}")
        if not s:
            continue
        rows = [(d, p, w) for d, p, w in _months_aligned(s, pay) if d <= as_of]
        if len(rows) < 120 or (as_of - rows[-1][0]).days > FRESH_MONTHLY:
            continue
        mins = [(d, p / w * 60) for d, p, w in rows]
        d0, p0, w0 = rows[0]
        d1, p1, w1 = rows[-1]
        m0, m1 = mins[0][1], mins[-1][1]
        ch = (m1 / m0 - 1) * 100
        is_max = m1 >= max(v for _, v in mins) - 1e-12
        if abs(ch) < 25 and not is_max:
            continue
        F = FC.fred
        nums = {"m_now": FC.checked(n(m1, _mins(m1), f"minutes of pay for {what}, {fmt.month_year(d1)}"), FC.op("div", F(sid, d1), F(pay_id, d1), k=60)),
                "m_then": FC.checked(n(m0, _mins(m0), f"minutes of pay for {what}, {fmt.month_year(d0)}"), FC.op("div", F(sid, d0), F(pay_id, d0), k=60)),
                "month_now": n(0, f"{fmt.MON[d1.month - 1]} {d1.year}", "latest month"), "month_then": n(0, f"{fmt.MON[d0.month - 1]} {d0.year}", "first month"),
                "p_now": FC.checked(n(p1, fmt.money(p1), "average price now"), F(sid, d1)),
                "p_then": FC.checked(n(p0, fmt.money(p0), "average price then"), F(sid, d0)),
                "w_now": FC.checked(n(w1, fmt.money(w1), "average hourly pay now"), F(pay_id, d1)),
                "w_then": FC.checked(n(w0, fmt.money(w0), "average hourly pay then"), F(pay_id, d0)),
                "ch": FC.checked(n(ch, fmt.pct(ch), "change in minutes of work"),
                                 FC.op("pct", FC.op("div", F(sid, d1), F(pay_id, d1)), FC.op("div", F(sid, d0), F(pay_id, d0))))}
        what_cap = what[0].upper() + what[1:]
        more = "more" if ch > 0 else "less"
        rec = " The most work it has ever cost in BLS data back to {month_then}." if is_max else ""
        templates = [what_cap + " now costs {m_now} of the average American worker's pay. In {month_then}: {m_then}." + rec + "\n\n"
                     "Price {p_then} then, {p_now} now. Hourly pay {w_then} then, {w_now} now.",
                     "How long the average American works to buy " + what + ":\n{month_then}: {m_then}\n{month_now}: {m_now}\n"
                     "That's {ch} " + more + " work-time." + rec]
        calc = (f"minutes = BLS average price ({sid}) / BLS average hourly earnings, total private ({pay_id}) x 60; {d0}: {p0} / {w0} x 60 = {m0:.3f}; "
                f"{d1}: {p1} / {w1} x 60 = {m1:.3f}; change {ch:.2f}%; record in stored history: {is_max}")
        out.append(Finding(
            key=f"work_minutes:{sid}:{d1.isoformat()}", format="everyday", detector="work_minutes", subject=short,
            headline=f"{what_cap}: {_mins(m1)} of average pay (was {_mins(m0)} in {d0.year})", numbers=nums, words={}, templates=templates,
            window=f"{d0.isoformat()}..{d1.isoformat()}", series=[s.key, pay.key], sources=sorted({*_src(s), *_src(pay)}), as_of=_period_end(d1), calculation=calc,
            rarity=min(1.0, 0.35 + abs(ch) / 120 + (0.25 if is_max else 0)), comparatives=["most", "ever"] if is_max else [],
            chart=chart("series_with_marker", f"{what_cap}, in minutes of work", "Everyday prices",
                        [{"name": "minutes of average hourly pay", "points": pts(mins, 3), "role": "pos" if ch > 0 else "neg"}],
                        annotations=[{"type": "marker", "x": d1.isoformat(), "label": "{month_now}: {m_now}"},
                                     {"type": "point_label", "x": d0.isoformat(), "label": "{month_then}: {m_then}"}],
                        sources=sorted({*_src(s), *_src(pay)}), as_of=d1, hero="m_now", hero_role="highlight",
                        headline="of the average U.S. worker's pay buys " + what + " ({m_then} in {month_then})",
                        dek="BLS average retail price divided by BLS average hourly earnings (all private employees), in minutes", y_format="num",
                        as_of_label=f"monthly, latest {fmt.month_year(d1)}", options={"end_labels": False})))
    return out


def price_rank(mem: Memory, as_of: date, since: date = date(2020, 1, 1), cpi_id: str = "CPIAUCSL") -> list[Finding]:
    """Everyday prices since a base month (default January 2020, before the pandemic) ranked by change, against the CPI for all items."""
    from app.growth.primary import EVERYDAY

    cpi = mem.get(f"fred:{cpi_id}")
    if not cpi:
        return []
    rows = []
    last = None
    for sid, (what, short) in EVERYDAY.items():
        s = mem.get(f"fred:{sid}")
        if not s or s.value(since) is None:
            continue
        i = s.index_on_or_before(as_of, tolerance_days=FRESH_MONTHLY)
        if i is None or (as_of - s.dates[i]).days > FRESH_MONTHLY:
            continue
        last = s.dates[i] if last is None else min(last, s.dates[i])
        rows.append((sid, short, s))
    if len(rows) < 5 or last is None or cpi.value(since) is None or cpi.value(last) is None:
        return []
    ranked = []
    for sid, short, s in rows:
        a, b = s.value(since), s.value(last)
        if a and b:
            ranked.append(((b / a - 1) * 100, short, sid, a, b))
    ranked.sort(reverse=True)
    c0, c1 = cpi.value(since), cpi.value(last)
    cch = (c1 / c0 - 1) * 100  # type: ignore[operator]
    top = ranked[:3]
    nums = {"cpi": FC.checked(n(cch, fmt.pct(cch), "CPI all items change"), FC.op("pct", FC.fred(cpi_id, last), FC.fred(cpi_id, since))),
            "since": n(0, fmt.month_year(since), "base month"),
            "month": n(0, fmt.month_year(last), "latest month")}
    words = {}
    for k, (ch, short, sid_k, *_rest) in enumerate(top, 1):
        nums[f"c{k}"] = FC.checked(n(ch, fmt.pct(ch), f"{short} change"), FC.op("pct", FC.fred(sid_k, last), FC.fred(sid_k, since)))
        words[f"i{k}"] = short
    low = ranked[-1]
    nums["clow"] = FC.checked(n(low[0], fmt.pct(low[0]), f"{low[1]} change"), FC.op("pct", FC.fred(low[2], last), FC.fred(low[2], since)))
    words["ilow"] = low[1]
    templates = ["Since {since}, U.S. prices:\n{i1} {c1}\n{i2} {c2}\n{i3} {c3}\n\nAll items (CPI): {cpi}. Smallest rise on our list: {ilow} {clow}.",
                 "Your grocery list vs official inflation, {since} to {month}: {i1} {c1}, {i2} {c2}, {i3} {c3}. The CPI: {cpi}."]
    calc = "; ".join(f"{sid} {a} -> {b} = {ch:.2f}%" for ch, _, sid, a, b in ranked) + f"; CPIAUCSL {c0} -> {c1} = {cch:.2f}%"
    srcs = sorted({"bls"})
    return [Finding(
        key=f"price_rank:{since.isoformat()}:{last.isoformat()}", format="everyday", detector="price_rank", subject="us-prices",
        headline=f"Since {fmt.month_year(since)}: {top[0][1]} {fmt.pct(top[0][0])} vs CPI {fmt.pct(cch)}", numbers=nums, words=words,
        templates=templates, window=f"{since.isoformat()}..{last.isoformat()}", series=[f"fred:{r[2]}" for r in ranked] + [cpi.key], sources=srcs,
        as_of=_period_end(last), calculation=calc, rarity=min(1.0, 0.4 + (top[0][0] - cch) / 150), comparatives=["smallest"],
        chart=chart("rank_table", "Everyday prices vs inflation", "Everyday prices",
                    [], sources=srcs, as_of=last, hero="c1", hero_role="pos", headline="{i1} since {since}, against {cpi} for all prices (CPI)",
                    dek="BLS average retail prices, U.S. city average, {since} to {month}", y_format="pct", as_of_label=f"monthly, latest {fmt.month_year(last)}",
                    rows=[{"label": short, "value": round(ch, 1), "highlight": k < 3} for k, (ch, short, *_r) in enumerate(ranked)]
                    + [{"label": "All items (CPI)", "value": round(cch, 1), "role": "context"}], options={}))]


# --- public finances --------------------------------------------------------------------------------------------------------------


def debt_pace(mem: Memory, as_of: date, recent_days: int = 365) -> list[Finding]:
    """The U.S. national debt's latest trillion: when it crossed, how many days that trillion took, the pace per second over the past year,
    and how it ranks among every trillion since 1993. Fires while the latest crossing is recent."""
    s = mem.get("tsy:debt")
    if not s:
        return []
    s = s.upto(as_of)
    if len(s) < 500 or (as_of - s.last).days > FRESH_DAILY:
        return []
    first_at: dict[int, date] = {}
    for d, v in zip(s.dates, s.values):
        t = int(v // 1e12)
        for k in range(min(first_at) if first_at else t, t + 1):
            first_at.setdefault(k, d)
    tops = sorted(first_at)
    T = tops[-1]
    crossed = first_at[T]
    if (as_of - crossed).days > recent_days or T - 1 not in first_at or T - 1 == tops[0]:
        return []
    took = {k: (first_at[k] - first_at[k - 1]).days for k in tops[1:] if k - 1 != tops[0]}
    days = took[T]
    fastest = min(took.items(), key=lambda kv: kv[1])
    faster = sum(1 for k, v in took.items() if v < days)
    iy = s.index_on_or_before(s.last - timedelta(days=365), tolerance_days=6)
    if iy is None:
        return []
    yr, yd = s.values[iy], s.dates[iy]
    span = (s.last - yd).days  # 365 unless the year-ago day was a holiday
    per_sec = (s.values[-1] - yr) / (span * 86400)
    per_day = (s.values[-1] - yr) / span
    grow = FC.op("sub", FC.tsy_debt(s.last), FC.tsy_debt(yd))
    nums = {"t": n(T * 1e12, f"${T} trillion", "the trillion passed"), "date": n(0, fmt.day(crossed), "first day at or above it"),
            "days": n(days, f"{days} days", "days since the previous trillion"), "per_sec": FC.checked(n(per_sec, f"${per_sec:,.0f}", "added per second, past year"), FC.op("mul", grow, FC.const(1 / (span * 86400)))),
            "per_day": FC.checked(n(per_day, fmt.money(per_day), "added per day, past year"), FC.op("mul", grow, FC.const(1 / span))),
            "now": FC.checked(n(s.values[-1], f"${s.values[-1] / 1e12:,.2f} trillion", "debt now"), FC.tsy_debt(s.last)),
            "now_day": n(0, fmt.day(s.last), "latest day"), "fast_days": n(fastest[1], f"{fastest[1]} days", "fastest trillion"),
            "fast_year": n(0, str(first_at[fastest[0]].year), "year of the fastest trillion"), "faster": n(faster, str(faster), "trillions that came faster")}
    templates = ["The U.S. national debt passed {t} on {date}. That trillion took {days}.\n\nOver the past year it grew by {per_sec} every second "
                 "({per_day} a day). Fastest trillion ever: {fast_days}, in {fast_year}.",
                 "U.S. debt: {now} on {now_day}. It is growing by {per_sec} a second, {per_day} a day.\n\nThe last trillion took {days}."]
    calc = (f"Debt to the Penny, total public debt outstanding; first day >= each trillion: " +
            ", ".join(f"{k}T {first_at[k]}" for k in tops[-6:]) + f"; past-year change {s.values[-1]:.2f} - {yr:.2f} ({yd}) over {span} days")
    rows = [{"label": f"${k - 1}T to ${k}T", "value": took[k], "display": f"{took[k]} days", "highlight": k == T, "role": "highlight" if k == T else "context"}
            for k in sorted(took)[-12:]]
    return [Finding(
        key=f"debt_pace:{T}", format="macro", detector="debt_pace", subject="us-debt", headline=f"U.S. debt passed ${T} trillion; that trillion took {days} days",
        numbers=nums, words={}, templates=templates, window="since 1993", series=[s.key], sources=["treasury"], as_of=s.last, calculation=calc,
        rarity=min(1.0, 0.55 + (0.3 if faster <= 5 else 0) + 0.1), comparatives=["fastest", "ever"],
        chart=chart("rank_table", "Days to add each trillion of U.S. debt", "Public finances", [], sources=["treasury"], as_of=s.last,
                    hero="per_sec", hero_role="highlight", headline="a second: how fast U.S. debt grew over the past year ({per_day} a day)",
                    dek="Days between first crossing each trillion, total public debt outstanding (Debt to the Penny)", y_format="num", rows=rows,
                    as_of_label=f"as of {fmt.day(s.last)}",
                    options={}))]


def spending_cross(mem: Memory, as_of: date, a_id: str = "A091RC1Q027SBEA", b_id: str = "FDEFX") -> list[Finding]:
    """Federal interest payments vs national defense spending (BEA, quarterly, annualised): fires when interest is above defense, with
    how long that has lasted and when it last happened before this run."""
    a, b = mem.get(f"fred:{a_id}"), mem.get(f"fred:{b_id}")
    if not a or not b:
        return []
    rows = [(d, x, y) for d, x, y in _months_aligned(a, b) if d <= as_of]
    if len(rows) < 40 or (as_of - rows[-1][0]).days > 200:
        return []
    d1, x1, y1 = rows[-1]
    if x1 <= y1:
        return []
    k = len(rows) - 1
    while k > 0 and rows[k - 1][1] > rows[k - 1][2]:
        k -= 1
    start = rows[k][0]
    before = next((r[0] for r in reversed(rows[:k]) if r[1] > r[2]), None)
    q = f"Q{(d1.month - 1) // 3 + 1} {d1.year}"
    nums = {"int": FC.checked(n(x1 * 1e9, f"${x1:,.0f} billion", "interest payments, annual rate"), FC.op("mul", FC.fred(a_id, d1), FC.const(1e9))),
            "def": FC.checked(n(y1 * 1e9, f"${y1:,.0f} billion", "national defense, annual rate"), FC.op("mul", FC.fred(b_id, d1), FC.const(1e9))),
            "q": n(0, q, "quarter"), "start": n(0, f"Q{(start.month - 1) // 3 + 1} {start.year}", "first quarter of the run"),
            "gap": FC.checked(n((x1 - y1) * 1e9, f"${x1 - y1:,.0f} billion", "difference"), FC.op("sub", FC.fred(a_id, d1), FC.fred(b_id, d1), k=1e9)),
            "first_year": n(0, str(rows[0][0].year), "BEA data starts")}
    templates = ["Washington now spends more on interest than on its military.\n\nInterest payments: {int} a year. National defense: {def} ({q}, "
                 "annual rates). The gap: {gap}.",
                 "U.S. federal interest payments have been bigger than defense spending every quarter since {start}. Latest ({q}): {int} vs {def}."]
    if before is None:
        templates[0] += " First time in BEA data back to {first_year}."
    calc = f"BEA NIPA {a_id} (federal interest payments, SAAR) vs {b_id} (national defense consumption + gross investment, SAAR); {d1}: {x1} vs {y1}; run since {start}; previous run ended {before}"
    return [Finding(
        key=f"spending_cross:{d1.isoformat()}", format="macro", detector="spending_cross", subject="us-interest-defense",
        headline=f"U.S. interest payments ${x1:,.0f}B vs defense ${y1:,.0f}B ({q})", numbers=nums, words={}, templates=templates,
        window=f"since {rows[0][0].year}", series=[a.key, b.key], sources=["fred"], as_of=_period_end(d1, 3), calculation=calc,
        rarity=0.9 if before is None else 0.7, comparatives=["first"] if before is None else [],
        chart=chart("series_with_marker", "Interest vs defense", "Public finances",
                    [{"name": "interest payments", "points": pts([(d, x) for d, x, _ in rows if d.year >= 1990], 1), "role": "neg", "label": "Interest"},
                     {"name": "national defense", "points": pts([(d, y) for d, _, y in rows if d.year >= 1990], 1), "role": "context", "label": "Defense"}],
                    annotations=[{"type": "marker", "x": d1.isoformat(), "label": "{int}"}], sources=["fred"], as_of=d1, hero="int", hero_role="neg",
                    headline="a year in U.S. federal interest payments, more than national defense ({def})",
                    dek="BEA national accounts, billions of dollars at annual rates, quarterly", y_format="num", as_of_label=f"quarterly, latest {q}", options={}))]


LONG = {  # series -> (what it is called in a post, unit formatter, min years for a "since" claim, monthly?)
    "fred:DGS10": ("The ten-year Treasury yield", lambda v: f"{v:.2f}%", 5, False),  # words, not digits: "10" would be a figure the
    "fred:DGS2": ("The two-year Treasury yield", lambda v: f"{v:.2f}%", 5, False),  # finding doesn't carry (the figures gate)
    "fred:FEDFUNDS": ("The effective federal funds rate", lambda v: f"{v:.2f}%", 5, True),
    "fred:UNRATE": ("U.S. unemployment", lambda v: f"{v:.1f}%", 4, True),
    "fred:PSAVERT": ("The U.S. personal saving rate", lambda v: f"{v:.1f}%", 5, True),
    "fred:GASREGW": ("The average U.S. gallon of regular gasoline", lambda v: f"${v:.2f}", 4, False),
    "fred:DCOILWTICO": ("WTI crude oil", lambda v: f"${v:.2f} a barrel", 5, False),
    "fred:DHHNGSP": ("U.S. natural gas (Henry Hub spot)", lambda v: f"${v:.2f} per million Btu", 5, False),
    "tsy:rate_mkt": ("The average interest rate the U.S. Treasury pays on its marketable debt", lambda v: f"{v:.3f}%", 5, True),
}


def long_record(mem: Memory, as_of: date, series: dict[str, tuple[Any, ...]] | None = None) -> list[Finding]:
    """A level that is the highest (or lowest) in at least N years of an official series: "the highest since 2008". Never a window shorter
    than the series' own minimum (the old detectors' "lowest since June 2026" is exactly what this refuses). series: another table in
    LONG's shape (the market-anomaly lane's daily markets, the official monthly / weekly series), read the same way."""
    out = []
    for key, (label, f, min_years, monthly) in (LONG if series is None else series).items():
        s = mem.get(key)
        if not s:
            continue
        s = s.upto(as_of)
        if len(s) < 60 or (as_of - s.last).days > (FRESH_MONTHLY if monthly else FRESH_DAILY):
            continue
        v = s.values[-1]
        for direction in ("high", "low"):
            beyond = [(d, x) for d, x in zip(s.dates[:-1], s.values[:-1]) if (x >= v if direction == "high" else x <= v)]
            last_beyond = beyond[-1] if beyond else None
            since = last_beyond[0] if last_beyond else s.first
            years = (s.last - since).days / 365.25
            if years < min_years:
                continue
            word = "highest" if direction == "high" else "lowest"
            rec = (lambda d_, k_=key: FC.recipe_for(k_, d_))  # FRED, Treasury, an official collector or Hyperliquid
            nums = {"v": FC.checked(n(v, f(v), label), rec(s.last)),
                    "since": n(0, fmt.month_year(since), "last time it was at least this " + ("high" if direction == "high" else "low")),
                    "then": FC.checked(n(last_beyond[1] if last_beyond else v, f(last_beyond[1]) if last_beyond else f(v), "the value then"),
                                       rec(last_beyond[0] if last_beyond else s.last)),
                    "day": n(0, fmt.month_year(s.last) if monthly else fmt.day(s.last), "latest observation")}
            ever = last_beyond is None
            templates = [label + " is {v} ({day}), the " + word + (" in the whole series, back to {since}." if ever else " since {since}.")]
            calc = f"{key}: {s.last} = {v}; last value {'>=' if direction == 'high' else '<='} it: {last_beyond}; series starts {s.first}"
            out.append(Finding(
                key=f"long_record:{key}:{direction}:{s.last.isoformat()}", format="macro", detector="long_record", subject=key,
                headline=f"{label}: {f(v)}, {word} since {fmt.month_year(since)}", numbers=nums, words={}, templates=templates,
                window=f"since {s.first.isoformat()}", series=[key], sources=_src(s), as_of=_period_end(s.last) if monthly and s.last.day == 1 else s.last,
                calculation=calc,
                rarity=min(1.0, 0.3 + years / 25), comparatives=[word] + (["whole"] if ever else []),
                chart=chart("series_with_marker", label, "Long history",
                            [{"name": label, "points": pts([(d, x) for d, x in zip(s.dates, s.values) if d >= since - timedelta(days=365 * 3)], 4),
                              "role": "highlight", "label": ""}],
                            annotations=[{"type": "marker", "x": s.last.isoformat(), "label": "{v}"}], sources=_src(s), as_of=s.last, hero="v",
                            hero_role="highlight", headline=f"{word} since {{since}}", dek=label, y_format="num",
                            as_of_label=("monthly" if monthly else "daily") + f", latest {fmt.day(s.last)}", options={"end_labels": False})))
            break
    return out


# --- filings ----------------------------------------------------------------------------------------------------------------------


def _money_b(x: float) -> str:
    return fmt.money(x)


def _q_label(start: date, end: date) -> str:
    return f"the quarter to {fmt.MON[end.month - 1]} {end.year}"


def quarter_beats_year(fil: Any, as_of: date, min_years_back: int = 2) -> list[Finding]:
    """One reported quarter's revenue (or net income) bigger than a WHOLE fiscal year a few years earlier ("Nvidia now makes more in a
    quarter than in all of fiscal 2023"). Uses the company's own XBRL facts: 10-Q / 10-K duration facts, newest filing per period."""
    out = []
    for t, fx in (fil.facts or {}).items():
        for metric, label in (("revenue", "revenue"), ("net_income", "profit")):
            if metric == "net_income" and t in MARK_TO_MARKET:
                continue  # its profit swings with the fair value of what it holds (bitcoin), not with its business
            rep = fx.get(metric) or {}
            qs, ys = rep.get("quarter") or [], rep.get("annual") or []
            if not qs or len(ys) < 3:
                continue
            qs_, qe, qv, qfiled, qform = qs[-1][:5]
            if (as_of - date.fromisoformat(qfiled[:10])).days > 120 or qv <= 0:
                continue
            prev4 = sorted(r[2] for r in qs[-5:-1])
            if len(prev4) >= 3 and qv < 0.6 * prev4[len(prev4) // 2]:
                continue  # an unusually weak quarter (a one-off charge): "beats a whole year" would flatter nothing and mislead
            older = [y for y in ys if (qe - y[1]).days >= 365 * min_years_back and 0 < y[2] < qv and _normal_year(ys, y)]
            if not older:
                continue
            y = max(older, key=lambda r: r[1])  # the most recent full year the single quarter beats
            ratio = qv / y[2]
            yrs = (qe - y[1]).days / 365.25
            if ratio < 1.15:
                continue
            name = fx.get("name") or t
            short = SHORT.get(t, name)
            fy = f"the fiscal year to {fmt.MON[y[1].month - 1]} {y[1].year}"
            cik = int(fx.get("cik") or 0)
            rq = FC.xbrl(cik, qs[-1][5], qs_, qe) if len(qs[-1]) > 5 and cik else None
            ry = FC.xbrl(cik, y[5], y[0], y[1]) if len(y) > 5 and cik else None
            nums = {"qv": _chk(n(qv, _money_b(qv), f"{label}, latest quarter"), rq), "yv": _chk(n(y[2], _money_b(y[2]), f"{label}, {fy}"), ry),
                    "ratio": _chk(n(ratio, fmt.mult(ratio), "quarter / earlier year"), FC.op("div", rq, ry) if rq and ry else None), "qend": n(0, f"{fmt.MON[qe.month - 1]} {qe.year}", "quarter ended"),
                    "yend": n(0, f"{fmt.MON[y[1].month - 1]} {y[1].year}", "earlier fiscal year ended"), "yyear": n(0, str(y[1].year), "earlier year")}
            templates = [f"{short} made more {label} in one quarter ({{qv}}, three months to {{qend}}) than in its whole fiscal year to {{yend}} ({{yv}}).",
                         f"{short}, reported {label}:\nWhole fiscal year to {{yend}}: {{yv}}\nOne quarter to {{qend}}: {{qv}}\n\n{{ratio}} in a quarter what it made in that full year."]
            calc = f"{t} companyfacts {metric}: quarter {qs_}..{qe} = {qv} (filed {qfiled}, {qform}); fiscal year {y[0]}..{y[1]} = {y[2]}; ratio {ratio:.3f}"
            later = [r for r in ys if r[1] > y[1]]
            bars = [(str(r[1].year), r[2] / 1e9) for r in [y] + later[-6:]] + [("1 qtr", qv / 1e9)]  # the beaten year, the latest years, the quarter
            out.append(Finding(
                key=f"quarter_beats_year:{t}:{metric}:{qe.isoformat()}", format="filings", detector="quarter_beats_year", subject=t,
                headline=f"{short}: one quarter's {label} {_money_b(qv)} > fiscal {y[1].year} {_money_b(y[2])}", numbers=nums, words={},
                templates=templates, window=f"{y[0]}..{qe}", series=[f"sec:{t}:{metric}"], sources=["sec_edgar"], as_of=date.fromisoformat(qfiled[:10]),
                calculation=calc, rarity=min(1.0, 0.45 + min(ratio, 4) / 8 + min(yrs, 6) / 30),
                chart=chart("rank_table", f"{short}: {label}", "SEC filings", [], sources=["sec_edgar"], as_of=date.fromisoformat(qfiled[:10]),
                            hero="ratio", hero_role="pos", headline=f"one quarter's {label} vs the whole fiscal year to {{yend}}",
                            dek=f"{short}'s reported {label}, US$ billions: full fiscal years and the latest single quarter (SEC filings)",
                            y_format="num", as_of_label=f"filed {fmt.day(date.fromisoformat(qfiled[:10]))}",
                            rows=[{"label": lab if lab == "1 qtr" else f"FY {lab}", "value": round(v, 2), "display": fmt.money(v * 1e9),
                                   "highlight": lab == "1 qtr" or lab == str(y[1].year), "role": "pos" if lab == "1 qtr" else "context"} for lab, v in bars],
                            options={})))
    return out


def _chk(num: dict[str, Any], recipe: dict[str, Any] | None) -> dict[str, Any]:
    return FC.checked(num, recipe) if recipe else num


def _frame_recipe(fil: Any, concept: str, period: str, cik: int) -> dict[str, Any] | None:
    row = _frame_row(fil, concept, period, cik)
    return FC.xbrl(cik, concept, row.get("start"), row["end"]) if row and row.get("end") else None


def _normal_year(ys: list[tuple[date, date, float, str, str]], y: tuple[date, date, float, str, str]) -> bool:
    """A fiscal year is a fair comparison unless it was exceptional: below 60% of the median of the (up to) two years either side (the 2017
    U.S. tax-reform charges made Alphabet's, Coca-Cola's, Oracle's and Microsoft's profits that year a misleading yardstick)."""
    k = ys.index(y)
    near = sorted(r[2] for r in ys[max(0, k - 2):k] + ys[k + 1:k + 3])
    if len(near) < 2:
        return True
    med = (near[len(near) // 2] + near[(len(near) - 1) // 2]) / 2
    return med <= 0 or y[2] >= 0.6 * med


MARK_TO_MARKET = {"MSTR", "COIN"}
SHORT = {"NVDA": "Nvidia", "AAPL": "Apple", "MSFT": "Microsoft", "AMZN": "Amazon", "GOOGL": "Alphabet", "META": "Meta", "TSLA": "Tesla",
         "AVGO": "Broadcom", "NFLX": "Netflix", "COST": "Costco", "WMT": "Walmart", "JPM": "JPMorgan", "LLY": "Eli Lilly", "PLTR": "Palantir",
         "AMD": "AMD", "MSTR": "Strategy", "COIN": "Coinbase", "ORCL": "Oracle", "V": "Visa", "MA": "Mastercard", "UBER": "Uber", "DIS": "Disney",
         "NKE": "Nike", "SBUX": "Starbucks", "MCD": "McDonald's", "KO": "Coca-Cola", "INTC": "Intel", "BA": "Boeing"}


import re as _re

NOT_A_COMPANY = _re.compile(r"\b(trust|fund|funds|etf|proshares|portfolio|federal home loan|income trust|reit|bdc|capital corp)\b", _re.I)


def _frame_by_cik(fil: Any, concepts: tuple[str, ...], period: str, companies_only: bool = True) -> dict[int, tuple[float, str]]:
    """cik -> (value, entity name) from XBRL frames, the largest value across the concepts. Funds, trusts and Federal Home Loan Banks are
    left out (an ETF's share redemptions are not a company's buyback; hand research 2026-12-17)."""
    out: dict[int, tuple[float, str]] = {}
    for c in concepts:
        for r in fil.frames.get(f"{c}/USD/{period}") or []:
            v = float(r.get("val") or 0)
            name = str(r.get("entityName") or "")
            if companies_only and NOT_A_COMPANY.search(name):
                continue
            if v > 0 and (r["cik"] not in out or v > out[r["cik"]][0]):
                out[int(r["cik"])] = (v, name)
    return out


def _frame_row(fil: Any, concept: str, period: str, cik: int) -> dict[str, Any] | None:
    return next((r for r in fil.frames.get(f"{concept}/USD/{period}") or [] if int(r["cik"]) == cik), None)


def verify_note(cik: int, concept: str, end: str, value: float) -> str:
    """A note the discovery's fact gate re-reads from the company's own filings (companyfacts) before the finding may be queued."""
    return f"verify|{cik}|{concept}|{end}|{value!r}"


def buyback_scale(fil: Any, as_of: date) -> list[Finding]:
    """The biggest buyback of the last calendar year (XBRL frame PaymentsForRepurchaseOfCommonStock) against every SEC filer's revenue for
    the same year: "bigger than the whole revenue of N% of companies"."""
    period = f"CY{as_of.year - 1}"
    bb = _frame_by_cik(fil, ("PaymentsForRepurchaseOfCommonStock",), period)
    rev = _frame_by_cik(fil, ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"), period)
    if len(bb) < 100 or len(rev) < 1000:
        return []
    top = sorted(bb.items(), key=lambda kv: -kv[1][0])[:10]
    cik, (v, ename) = top[0]
    t = fil.tickers.get(cik, "")
    who = _name(fil, cik, ename)
    below = sum(1 for r, _ in rev.values() if r < v)
    share = 100 * below / len(rev)
    nums = {"bb": _chk(n(v, _money_b(v), f"{who} share repurchases, {period}"), _frame_recipe(fil, "PaymentsForRepurchaseOfCommonStock", period, cik)), "below": n(below, f"{below:,}", "filers with less revenue"),
            "total": n(len(rev), f"{len(rev):,}", "filers reporting revenue"), "share": n(share, fmt.pct(share, signed=False), "share of filers"),
            "year": n(0, str(as_of.year - 1), "calendar year")}
    second = top[1]
    t2 = fil.tickers.get(second[0], "")
    nums["bb2"] = n(second[1][0], _money_b(second[1][0]), "second-largest buyback")
    words = {"who": who, "who2": _name(fil, second[0], second[1][1])}
    templates = ["{who} spent {bb} buying back its own shares in {year}.\n\nThat's more than the entire {year} revenue of {below} of the {total} "
                 "companies with {year} revenue in SEC filings ({share}).",
                 "Biggest buyback of {year}: {who}, {bb}. Next: {who2}, {bb2}. {who}'s alone beat the annual revenue of {share} of SEC filers."]
    calc = f"frame PaymentsForRepurchaseOfCommonStock {period}: top {t or cik} {v}; revenue frames (Revenues, RevenueFromContract...) {period}: {len(rev)} filers, {below} below"
    rows = [{"label": _name(fil, c, e)[:28], "value": round(x / 1e9, 2), "display": f"${x / 1e9:,.1f}B",
             "highlight": k == 0} for k, (c, (x, e)) in enumerate(top)]
    return [Finding(
        key=f"buyback_scale:{period}:{cik}", format="filings", detector="buyback_scale", subject=t or str(cik),
        notes=[verify_note(cik, "PaymentsForRepurchaseOfCommonStock", str((_frame_row(fil, "PaymentsForRepurchaseOfCommonStock", period, cik) or {}).get("end", "")), v)],
        headline=f"{who}'s {period} buybacks {_money_b(v)} > revenue of {share:.0f}% of SEC filers", numbers=nums, words=words, templates=templates,
        window=period, series=[f"frame:PaymentsForRepurchaseOfCommonStock:{period}"], sources=["sec_edgar"], as_of=as_of, calculation=calc,
        rarity=min(1.0, 0.4 + share / 200), comparatives=["biggest", "entire"],
        chart=chart("rank_table", f"Biggest buybacks of {as_of.year - 1}", "SEC filings", [], sources=["sec_edgar"], as_of=as_of, hero="bb", hero_role="highlight",
                    headline="{who}'s buybacks in {year}: more than the whole revenue of {share} of SEC filers",
                    dek="Payments for repurchase of common stock, calendar {year}, US$ billions (XBRL, SEC filings)", y_format="num", rows=rows,
                    as_of_label=f"10-K data to {fmt.day(as_of)}", options={}))]


SUFFIX = _re.compile(r"[,.]?\s+(inc|incorporated|corp|corporation|co|company|plc|ltd|limited|holdings|group|n\.?v|s\.?a)\.?$|\s*/[a-z]{2,3}/?$", _re.I)


def clean_name(ename: str) -> str:
    """'WELLS FARGO & COMPANY/MN' -> 'Wells Fargo', 'McKESSON CORPORATION' -> 'Mckesson'. Display only: never a figure."""
    w = ename.strip()
    if sum(ch.isupper() for ch in w) > 0.6 * sum(ch.isalpha() for ch in w):
        w = w.title()
    for _ in range(3):
        w2 = SUFFIX.sub("", w).strip().rstrip(",").replace(" & Company", "").replace(" & Co", "")
        if w2 == w:
            break
        w = w2
    return w


def _name(fil: Any, cik: int, ename: str) -> str:
    return SHORT.get(fil.tickers.get(cik, ""), clean_name(ename))


def buyback_vs_profit(fil: Any, as_of: date, top_n: int = 40) -> list[Finding]:
    """Of the biggest buyback spenders of the last calendar year (XBRL frames), how many spent more on buybacks than they earned (net
    income, same frame), and the most extreme one (method from the 2026-12-17 hand research, made automatic)."""
    period = f"CY{as_of.year - 1}"
    bb = _frame_by_cik(fil, ("PaymentsForRepurchaseOfCommonStock",), period)
    ni = {int(r["cik"]): float(r.get("val") or 0) for r in fil.frames.get(f"NetIncomeLoss/USD/{period}") or []}
    top = [(c, v) for c, v in sorted(bb.items(), key=lambda kv: -kv[1][0]) if c in ni][:top_n]
    if len(top) < 20:
        return []
    over = [(c, x, e, ni[c]) for c, (x, e) in top if x > ni[c]]
    if len(over) < 3:
        return []
    pos = [o for o in over if o[3] > 0 and o[1] / o[3] <= 50]  # > 50x is almost always a tagging error in the frame: never "the most extreme"
    worst = max(pos, key=lambda o: o[1] / o[3]) if pos else None
    nums = {"k": n(len(over), str(len(over)), "spent more on buybacks than they earned"), "n": n(len(top), str(len(top)), "biggest buyback spenders"),
            "year": n(0, str(as_of.year - 1), "calendar year")}
    words: dict[str, str] = {}
    templates = ["Buybacks bigger than profits: of the {n} biggest buyback spenders of {year} in SEC filings, {k} spent more buying back shares than they earned."]
    if worst:
        c, x, e, p_ = worst
        rb, rn = _frame_recipe(fil, "PaymentsForRepurchaseOfCommonStock", period, c), _frame_recipe(fil, "NetIncomeLoss", period, c)
        nums |= {"w_bb": _chk(n(x, _money_b(x), "its buybacks"), rb), "w_ni": _chk(n(p_, _money_b(p_), "its net income"), rn),
                 "w_x": _chk(n(x / p_, fmt.mult(x / p_), "buybacks / net income"), FC.op("div", rb, rn) if rb and rn else None)}
        words["w"] = _name(fil, c, e)
        templates[0] += "\n\nMost extreme: {w}, {w_bb} of buybacks on {w_ni} of profit ({w_x})."
        notes = [verify_note(c, "PaymentsForRepurchaseOfCommonStock", str((_frame_row(fil, "PaymentsForRepurchaseOfCommonStock", period, c) or {}).get("end", "")), x),
                 verify_note(c, "NetIncomeLoss", str((_frame_row(fil, "NetIncomeLoss", period, c) or {}).get("end", "")), p_)]
    else:
        notes = []
    rows = [{"label": _name(fil, c, e)[:26], "value": round(x / p_, 2) if p_ > 0 else 9.99, "display": f"{x / p_:.1f}x" if p_ > 0 else "loss",
             "highlight": bool(worst and c == worst[0]), "role": "neg"} for c, x, e, p_ in sorted(over, key=lambda o: -(o[1] / o[3]) if o[3] > 0 else -99)][:12]
    calc = f"frames {period}: PaymentsForRepurchaseOfCommonStock top {len(top)} with NetIncomeLoss; over: " + "; ".join(f"{c} {x:.0f}>{p_:.0f}" for c, x, e, p_ in over)
    return [Finding(
        key=f"buyback_vs_profit:{period}", format="filings", detector="buyback_vs_profit", subject="buybacks", headline=f"{len(over)} of the top {len(top)} buyback spenders of {period} spent more than they earned",
        notes=notes, numbers=nums, words=words, templates=templates, window=period, series=[f"frame:buybacks:{period}"], sources=["sec_edgar"], as_of=as_of, calculation=calc,
        rarity=min(1.0, 0.45 + len(over) / len(top)), comparatives=["biggest", "most"],
        chart=chart("rank_table", "Buybacks bigger than profits", "SEC filings", [], sources=["sec_edgar"], as_of=as_of, hero="k", hero_role="neg",
                    headline="of the {n} biggest buyback spenders of {year} spent more than they earned", dek="Buybacks divided by net income, calendar {year} (XBRL, SEC filings)",
                    y_format="num", rows=rows, as_of_label=f"10-K data to {fmt.day(as_of)}", options={}))]


def revenue_added(fil: Any, as_of: date, min_rev: float = 10e9) -> list[Finding]:
    """Dollars of revenue added in the last calendar-year frame vs the one before, ranked across every SEC filer with at least min_rev of
    revenue; the leader's gain is compared with the whole revenue of the others (method from the 2026-12-17 hand research)."""
    y1, y0 = f"CY{as_of.year - 1}", f"CY{as_of.year - 2}"
    concepts = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax")
    r1, r0 = _frame_by_cik(fil, concepts, y1), _frame_by_cik(fil, concepts, y0)
    both = [(c, r1[c][0], r0[c][0], r1[c][1]) for c in r1 if c in r0 and r1[c][0] >= min_rev]
    assets = {int(r["cik"]): float(r.get("val") or 0) for r in fil.frames.get(f"Assets/USD/{y1}Q4I") or []}
    # plausibility (hand research 2026-12-17 found Tigo Energy's XBRL revenue of $103.5B): revenue above 10x total assets, or a revenue that
    # tripled in a year, is almost always a tagging error; such a filer is left out of the ranking (it is never named)
    both = [b for b in both if (b[0] not in assets or b[1] <= 10 * assets[b[0]]) and (b[1] < 3 * b[2] + 5e9)]
    if len(both) < 100:
        return []
    ranked = sorted(both, key=lambda b: -(b[1] - b[2]))
    c, a1, a0, e = ranked[0]
    gain = a1 - a0
    below = sum(1 for b in both if b[1] < gain)
    def _rev_recipe(per: str, val: float) -> dict[str, Any] | None:
        for con in concepts:
            row = _frame_row(fil, con, per, c)
            if row is not None and float(row["val"]) == val and row.get("end"):
                return FC.xbrl(c, con, row.get("start"), row["end"])
        return None

    ra1, ra0 = _rev_recipe(y1, a1), _rev_recipe(y0, a0)
    nums = {"gain": _chk(n(gain, _money_b(gain), "revenue added"), FC.op("sub", ra1, ra0) if ra1 and ra0 else None), "below": n(below, f"{below:,}", "filers whose whole revenue is smaller"),
            "total": n(len(both), f"{len(both):,}", f"filers with ≥ {_money_b(min_rev)} revenue"), "min": n(min_rev, _money_b(min_rev), "threshold"),
            "year": n(0, str(as_of.year - 1), "frame year"), "g2": n(ranked[1][1] - ranked[1][2], _money_b(ranked[1][1] - ranked[1][2]), "second"),
            "g3": n(ranked[2][1] - ranked[2][2], _money_b(ranked[2][1] - ranked[2][2]), "third")}
    words = {"who": _name(fil, c, e), "who2": _name(fil, ranked[1][0], ranked[1][3]), "who3": _name(fil, ranked[2][0], ranked[2][3])}
    templates = ["{who} added {gain} of revenue in its {year} fiscal year, the most of any company filing with the SEC.\n\nThat gain alone is more than the "
                 "whole annual revenue of {below} of the {total} filers with {min}+ in sales. Next: {who2} {g2}, {who3} {g3}."]
    rows = [{"label": _name(fil, b[0], b[3])[:26], "value": round((b[1] - b[2]) / 1e9, 2), "display": f"+${(b[1] - b[2]) / 1e9:,.1f}B", "highlight": k == 0}
            for k, b in enumerate(ranked[:10])]
    calc = f"frames {y0}->{y1}, larger of {concepts} per filer, revenue >= {min_rev:.0f}: {len(both)} filers; top {c} {a0:.0f} -> {a1:.0f}"
    return [Finding(
        key=f"revenue_added:{y1}:{c}", format="filings", detector="revenue_added", subject=fil.tickers.get(c, str(c)),
        notes=[verify_note(c, con, str(row.get("end", "")), float(row["val"])) for per in (y0, y1) for con in concepts
               if (row := _frame_row(fil, con, per, c)) is not None and float(row["val"]) == (a1 if per == y1 else a0)][:2],
        headline=f"{words['who']} added {_money_b(gain)} of revenue ({y1}), the most of any SEC filer", numbers=nums, words=words, templates=templates,
        window=f"{y0}..{y1}", series=[f"frame:revenue:{y1}"], sources=["sec_edgar"], as_of=as_of, calculation=calc, rarity=min(1.0, 0.5 + below / len(both) / 2),
        comparatives=["most", "whole"],
        chart=chart("rank_table", f"Most revenue added, {as_of.year - 1}", "SEC filings", [], sources=["sec_edgar"], as_of=as_of, hero="gain", hero_role="pos",
                    headline="of revenue added by {who} in a year: the most of any SEC filer", dek="Revenue growth in dollars, fiscal years in the {year} frame (XBRL, SEC filings)",
                    y_format="num", rows=rows, as_of_label=f"10-K data to {fmt.day(as_of)}", options={}))]


def holdings_change(fil: Any, as_of: date, max_age_days: int = 75, min_value: float = 5e6) -> list[Finding]:
    """A famous manager's newest 13F vs the one before, by CUSIP (options excluded): the biggest new stake, the biggest exit, and the
    biggest share-count changes in positions worth at least min_value (so a $60k odd lot is never "the biggest new stake")."""
    out = []
    for mgr, fl in (fil.holdings or {}).items():
        if len(fl) < 2 or (as_of - date.fromisoformat(fl[0]["filed"])).days > max_age_days:
            continue
        new, old = fl[0], fl[1]
        nv = sum(r["value"] for r in new["rows"]) or 1.0
        prev = {r["cusip"]: r for r in old["rows"]}
        cur = {r["cusip"]: r for r in new["rows"]}
        adds = sorted((r for c, r in cur.items() if c not in prev and r["value"] >= min_value), key=lambda r: -r["value"])
        exits = sorted((r for c, r in prev.items() if c not in cur and r["value"] >= min_value), key=lambda r: -r["value"])
        moves = sorted((((cur[c]["shares"] / prev[c]["shares"] - 1) * 100, cur[c]) for c in cur
                       if c in prev and prev[c]["shares"] > 0 and cur[c]["value"] >= min_value), key=lambda x: x[0])
        cuts = [(p_, r) for p_, r in moves if p_ <= -25][:2]
        ups = [(p_, r) for p_, r in reversed(moves) if p_ >= 25][:2]
        if not adds and not exits and not cuts and not ups:
            continue
        per = date.fromisoformat(new["period"])
        ql = f"Q{(per.month - 1) // 3 + 1} {per.year}"
        nums: dict[str, Any] = {"f13": n(13, "13F", "the filing (Form 13F)"), "q": n(0, ql, "quarter"), "total": n(nv, _money_b(nv), "reported 13F value"),
                                "n_new": n(len(adds), str(len(adds)), "new positions"), "n_exit": n(len(exits), str(len(exits)), "positions sold out")}
        words = {"mgr": mgr, "mgrs": mgr + ("'" if mgr.endswith("s") else "'s")}
        parts = []
        if adds:
            nums["add_v"] = n(adds[0]["value"], _money_b(adds[0]["value"]), "largest new position")
            words["add"] = _issuer(adds[0]["name"])
            parts.append("New: {add} ({add_v}).")
        if exits:
            nums["exit_v"] = n(exits[0]["value"], _money_b(exits[0]["value"]), "largest exit, value a quarter earlier")
            words["exit"] = _issuer(exits[0]["name"])
            parts.append("Sold out: {exit} (worth {exit_v} a quarter earlier).")
        for k, (p_, r) in enumerate(cuts, 1):
            nums[f"cut{k}"] = n(p_, fmt.pct(p_), f"change in shares held, {r['name']}")
            words[f"cutn{k}"] = _issuer(r["name"])
        if cuts:
            parts.append("Cut: " + ", ".join(f"{{cutn{k}}} ({{cut{k}}} shares)" for k in range(1, len(cuts) + 1)) + ".")
        for k, (p_, r) in enumerate(ups, 1):
            nums[f"up{k}"] = n(p_, fmt.pct(p_), f"change in shares held, {r['name']}")
            words[f"upn{k}"] = _issuer(r["name"])
        if ups:
            parts.append("Added: " + ", ".join(f"{{upn{k}}} ({{up{k}}} shares)" for k in range(1, len(ups) + 1)) + ".")
        while True:  # drop the least important part (the last) until a post fits
            templates = ["{mgrs} {q} {f13} is out. " + " ".join(parts) + "\n\nReported portfolio: {total}.",
                         "What {mgr} changed in {q} (its {f13}): " + " ".join(parts)]
            vals = {k: v["text"] for k, v in nums.items()} | words
            if len(parts) <= 1 or len(templates[0].format(**vals)) <= 270:
                break
            parts = parts[:-1]
        calc = (f"13F-HR {new['accn']} ({new['period']}) vs {old['accn']} ({old['period']}): positions by CUSIP, options excluded, >= ${min_value:,.0f}; "
                f"new {len(adds)}, exits {len(exits)}, share changes " + "; ".join(f"{r['name']} {p_:.2f}%" for p_, r in cuts + ups))
        rows = ([{"label": "New: " + _issuer(r["name"])[:22], "value": 100.0, "display": "new", "role": "pos"} for r in adds[:3]]
                + [{"label": _issuer(r["name"])[:28], "value": round(p_, 1), "role": "pos"} for p_, r in ups]
                + [{"label": _issuer(r["name"])[:28], "value": round(p_, 1), "role": "neg"} for p_, r in cuts]
                + [{"label": "Sold out: " + _issuer(r["name"])[:19], "value": -100.0, "display": "sold out", "role": "neg"} for r in exits[:3]])
        if len(rows) < 2:
            continue
        filed = date.fromisoformat(new["filed"])
        out.append(Finding(
            key=f"holdings_change:{mgr}:{new['accn']}", format="filings", detector="holdings_change", subject=mgr,
            headline=f"{mgr} {ql} 13F: " + ", ".join(x for x in (f"new {words.get('add')}" if adds else "", f"exit {words.get('exit')}" if exits else "",
                                                                  f"cut {words.get('cutn1')}" if cuts else "") if x),
            numbers=nums, words=words, templates=templates, window=f"{old['period']}..{new['period']}", series=[f"13f:{mgr}"], sources=["sec_edgar"],
            as_of=filed, calculation=calc, rarity=min(1.0, 0.4 + (0.35 if mgr in FAMOUS else 0) + min(len(adds) + len(exits) + len(cuts), 6) / 40),
            chart=chart("rank_table", f"{mgr}: what changed", "SEC filings", [], sources=["sec_edgar"], as_of=filed,
                        hero="total", hero_role="highlight", headline="{mgrs} reported 13F portfolio, {q}: what changed",
                        dek="Change in shares held vs the previous quarter (13F filings; options excluded)", y_format="pct", rows=rows,
                        as_of_label=f"13F filed {fmt.day(filed)}", options={})))
    return out


FAMOUS = {"Berkshire Hathaway", "Pershing Square", "Scion Asset Management", "Duquesne Family Office", "Appaloosa"}


def _ddate(s: str) -> date:
    """A Form 3/4/5 data-set date ("29-SEP-2025") or an ISO date."""
    from datetime import datetime as _dt

    s = (s or "").strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return _dt.strptime(s.title(), "%d-%b-%Y").date()


def _issuer(name: str) -> str:
    return clean_name(name)


def insider_cluster(fil: Any, as_of: date, min_insiders: int = 3) -> list[Finding]:
    """Companies where several insiders (officers and directors, not 10% holders) bought their own stock in the open market in the same
    quarter (Form 4, code P), ranked by total value. The biggest cluster becomes the finding; the table shows the top 8."""
    if not fil.insider:
        return []
    by: dict[int, dict[str, Any]] = defaultdict(lambda: {"owners": set(), "value": 0.0, "name": "", "symbol": "", "rows": []})
    for r in fil.insider:
        role = (r.get("role") or "").lower()
        if not ("director" in role or "officer" in role) or "tenpercent" in role or r["price"] > 100000:
            continue
        b = by[r["issuer_cik"]]
        b["owners"].add(r["owner_cik"] or r["owner"])
        b["value"] += r["value"]
        b["name"], b["symbol"] = r["issuer"], r["symbol"]
        b["rows"].append(r)
    clusters = sorted(((cik, b) for cik, b in by.items() if len(b["owners"]) >= min_insiders), key=lambda kv: -kv[1]["value"])
    if len(clusters) < 2:  # "the biggest cluster" needs others to be bigger than
        return []
    cik, b = clusters[0]
    q = fil.insider_quarter
    ql = f"Q{q[-1]} {q[:4]}" if len(q) == 6 else q
    last = max(_ddate(r["date"]) for r in b["rows"])
    name = _issuer(b["name"])
    nums = {"k": n(len(b["owners"]), str(len(b["owners"])), "insiders buying"), "v": n(b["value"], _money_b(b["value"]), "total bought"),
            "q": n(0, ql, "quarter"), "n_clusters": n(len(clusters), str(len(clusters)), f"companies with {min_insiders}+ insiders buying")}
    nums["f4"] = n(4, "Form 4", "the filing type")
    templates = ["{k} insiders at {name} reported buying its shares in {q}: {v} in all, the biggest insider-buying cluster of the quarter in "
                 "SEC {f4} filings.\n\n{n_clusters} companies had at least three officers or directors buying."]
    calc = f"Form 3/4/5 data set {q}: non-derivative code P, officers/directors; {b['symbol']} cik {cik}: {len(b['owners'])} owners, {b['value']:.0f} USD, last trade {last}"
    rows = [{"label": _issuer(x["name"])[:26], "sublabel": f"{len(x['owners'])} insiders", "value": round(x["value"] / 1e6, 2),
             "display": f"${x['value'] / 1e6:,.1f}M", "highlight": k == 0} for k, (_, x) in enumerate(clusters[:8])]
    return [Finding(
        key=f"insider_cluster:{q}:{cik}", format="filings", detector="insider_cluster", subject=b["symbol"] or str(cik),
        headline=f"{len(b['owners'])} {name} insiders bought {_money_b(b['value'])} in {ql}", numbers=nums, words={"name": name}, templates=templates,
        window=q, series=[f"form4:{q}"], sources=["sec_edgar"], as_of=last, calculation=calc,
        rarity=min(1.0, 0.45 + min(len(b["owners"]), 8) / 20 + min(b["value"] / 5e7, 0.2)), comparatives=["biggest", "at least"],
        chart=chart("rank_table", f"Insider buying clusters, {ql}", "SEC filings", [], sources=["sec_edgar"], as_of=last, hero="v",
                    hero_role="pos", headline="bought by {k} {name} insiders in {q}: the quarter's biggest cluster", as_of_label=f"Form 4 data set {ql}",
                    dek="Open-market purchases by officers and directors (Form 4, code P), US$ millions", y_format="num", rows=rows, options={}))]


SERIES_DETECTORS = {"work_minutes": work_minutes, "price_rank": price_rank, "debt_pace": debt_pace, "spending_cross": spending_cross,
                    "long_record": long_record}
FILING_DETECTORS = {"quarter_beats_year": quarter_beats_year, "buyback_scale": buyback_scale, "buyback_vs_profit": buyback_vs_profit,
                    "revenue_added": revenue_added, "holdings_change": holdings_change,
                    "insider_cluster": insider_cluster}
