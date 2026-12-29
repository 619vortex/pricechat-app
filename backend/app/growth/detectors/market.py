"""The market-anomaly lane (owner, 2026-12-17: "make continuous market monitoring and anomaly detection the core... detect abnormal price
movements, historical records, divergences... when something unusual happens, automatically investigate WHY"), as two families of the ONE
discovery engine (discovery.register), not a new engine:

kind "market" (every Finding carries a catalyst from growth.catalyst: a primary source released BEFORE the move, or "no confirmed catalyst"):
- abnormal_move     a daily move against the market's own typical day: newsdesk.urgency.context's z and "biggest since" maths, unchanged,
                    on cleared official series (ECB reference rates, EIA spot via the EIA or FRED, Fed H.10 dollar rates) and on Hyperliquid's
                    daily closes (detected, recomputable, and blocked by the licence gate until the owner confirms Hyperliquid)
- market_record     a level that is the highest / lowest in at least a year (detectors.primary.long_record, the same code, on market series)
- policy_reaction   cross-reference: an ECB / Fed decision against the euro's next fixing / the 2-year Treasury yield (a reaction against
                    the textbook direction, or an unusually big one); or the decision landing while the euro sits at a multi-month extreme
- energy_report     cross-reference: an EIA weekly inventory / storage surprise (against the same week's five-year average) and the oil /
                    gas price's move on the first observation after the report
kind "series" (statistics are their own primary source; no move is claimed):
- storage_surprise  the EIA surprise alone; cpi_component a CPI component's biggest 12-month change in years (BLS);
- positioning       cross-reference: CFTC speculators' most extreme net position in years while the price went the other way;
- official_record   long_record on the World Bank Pink Sheet, the OECD leading indicators and CFTC positioning.

Every figure carries a recipe (growth.factcheck: obs / fred / hl / move_z), so the fact gate recomputes it from a fresh read. Observation
times (OBS) say when each daily value is taken: the resolver's ordering rule compares release times with them. Nothing publishes.
"""

from __future__ import annotations

import dataclasses
import statistics
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.growth import catalyst as CAT
from app.growth import factcheck as FC
from app.growth import fmt
from app.growth.detectors import primary as P
from app.growth.detectors.compare import TWELVE
from app.growth.findings import Finding, chart, n, pts
from app.growth.memory import Memory, Series
from app.newsdesk import urgency as U

NY, CET, LON = ZoneInfo("America/New_York"), ZoneInfo("Europe/Berlin"), ZoneInfo("Europe/London")
FRESH = 5  # days: a daily market's newest value may be this old (weekends, the FRED / EIA publication lag)


def _usd(dp: int, unit: str = "") -> Any:
    return lambda v: f"${v:,.{dp}f}{unit}"


# series -> (how a post names it, asset class for the resolver, value formatter, observation time (hh, mm, tz) | "utc_close")
MARKETS: dict[str, tuple[str, str, Any, Any]] = {
    "ecb:EXR.D.USD.EUR.SP00.A": ("The euro's ECB reference rate", "fx_eur", lambda v: f"{v:.4f} dollars", (14, 10, CET)),
    "ecb:EXR.D.JPY.EUR.SP00.A": ("The euro against the yen (ECB reference rate)", "fx_eur", lambda v: f"{v:.2f} yen", (14, 10, CET)),
    "ecb:EXR.D.GBP.EUR.SP00.A": ("The euro against the pound (ECB reference rate)", "fx_eur", lambda v: f"{v:.4f} pounds", (14, 10, CET)),
    "ecb:EXR.D.CHF.EUR.SP00.A": ("The euro against the Swiss franc (ECB reference rate)", "fx_eur", lambda v: f"{v:.4f} francs", (14, 10, CET)),
    "ecb:EXR.D.CNY.EUR.SP00.A": ("The euro against the yuan (ECB reference rate)", "fx_eur", lambda v: f"{v:.4f} yuan", (14, 10, CET)),
    "eia:PET.RWTC.D": ("WTI crude oil", "oil", _usd(2, " a barrel"), (14, 30, NY)),
    "fred:DCOILWTICO": ("WTI crude oil", "oil", _usd(2, " a barrel"), (14, 30, NY)),
    "eia:PET.RBRTE.D": ("Brent crude oil", "oil", _usd(2, " a barrel"), (16, 30, LON)),
    "fred:DCOILBRENTEU": ("Brent crude oil", "oil", _usd(2, " a barrel"), (16, 30, LON)),
    # Henry Hub spot is assessed in the morning; taken at 10:00 ET, so a 10:30 storage report can only explain the NEXT day's value
    "eia:NG.RNGWHHD.D": ("U.S. natural gas (Henry Hub spot)", "gas", _usd(2, " per million Btu"), (10, 0, NY)),
    "fred:DHHNGSP": ("U.S. natural gas (Henry Hub spot)", "gas", _usd(2, " per million Btu"), (10, 0, NY)),
    "fred:DEXJPUS": ("The dollar against the yen (Fed noon rate)", "fx_usd", lambda v: f"{v:.2f} yen", (12, 0, NY)),
    "fred:DTWEXBGS": ("The Fed's broad dollar index", "fx_usd", lambda v: f"{v:.2f}", (12, 0, NY)),
    "px:BTC:close": ("Bitcoin's Hyperliquid perpetual", "crypto", _usd(0), "utc_close"),
    "px:ETH:close": ("Ether's Hyperliquid perpetual", "crypto", _usd(0), "utc_close"),
    "px:XYZ-GOLD:close": ("Hyperliquid's gold perpetual", "metals", _usd(2), "utc_close"),
    "px:XYZ-SILVER:close": ("Hyperliquid's silver perpetual", "metals", _usd(2), "utc_close"),
    "px:XYZ-SPX:close": ("Hyperliquid's S&P perpetual", "macro", _usd(2), "utc_close"),
    "px:XYZ-NDX:close": ("Hyperliquid's XYZ100 perpetual", "macro", _usd(2), "utc_close"),
}
PREFER = {"fred:DCOILWTICO": "eia:PET.RWTC.D", "fred:DCOILBRENTEU": "eia:PET.RBRTE.D", "fred:DHHNGSP": "eia:NG.RNGWHHD.D"}
OBS_EXTRA = {"fred:DGS2": (15, 30, NY), "fred:DGS10": (15, 30, NY), "fred:DGS30": (15, 30, NY)}
MARKET_LONG = {k: (v[0], v[2], 1 if k.startswith("ecb:EXR") or "DEX" in k else 2, False)
               for k, v in MARKETS.items() if not k.startswith("px:")}
MARKET_LONG["fred:DGS30"] = ("The thirty-year Treasury yield", lambda v: f"{v:.2f}%", 5, False)
DFR = "ecb:FM.B.U2.EUR.4F.KR.DFR.LEV"
EURUSD = "ecb:EXR.D.USD.EUR.SP00.A"


def observed(key: str, d: date) -> datetime:
    """When a daily value of the series is taken (UTC): the resolver counts only releases between two such times."""
    t = MARKETS.get(key, (None, None, None, OBS_EXTRA.get(key, (12, 0, NY))))[3]
    if t == "utc_close":
        return datetime.combine(d + timedelta(days=1), time(0, 0), tzinfo=timezone.utc)
    hh, mm, tz = t
    return datetime.combine(d, time(hh, mm), tzinfo=tz).astimezone(timezone.utc)


def _dt(d: date) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=timezone.utc)


def _pick(mem: Memory, keys: list[str]) -> list[str]:
    """The cleared direct source when it is collected (EIA over the same EIA series through FRED)."""
    return [k for k in keys if not (k in PREFER and mem.get(PREFER[k]) is not None)]


def _fresh(s: Series | None, as_of: date) -> Series | None:
    if s is None:
        return None
    s = s.upto(as_of)
    return s if len(s) >= 2 and (as_of - s.last).days <= FRESH else None


def move_ctx(s: Series, i: int | None = None) -> tuple[float, float, int | None, date | None, float] | None:
    """(change %, z, days since a one-day move at least this big the same way, its date, sd) for the move INTO point i (default the last):
    newsdesk.urgency.context on the closes before it."""
    i = len(s) - 1 if i is None else i
    if i < 1 or s.values[i - 1] <= 0:
        return None
    ch = (s.values[i] / s.values[i - 1] - 1) * 100
    hist = [(_dt(d), v) for d, v in zip(s.dates[:i], s.values[:i])]
    ctx = U.context(hist, ch, _dt(s.dates[i]), last_is_live=False)
    if ctx is None:
        return None
    z, days, last, sd = ctx
    return ch, z, days, (last.date() if last else None), sd


def diff_z(s: Series, i: int, n_: int = 90) -> tuple[float, float] | None:
    """(change in the level's units, |change| / sd of the n changes before it): urgency's z for a rate, where a % change means little."""
    if i < n_ + 2:
        return None
    ch = s.values[i] - s.values[i - 1]
    prev = [s.values[j] - s.values[j - 1] for j in range(1, i)][-n_:]
    sd = statistics.pstdev(prev)
    return (ch, abs(ch) / sd) if sd > 0 else None


# --- the catalyst sentence ---------------------------------------------------------------------------------------------------------


def with_catalyst(templates: list[str], numbers: dict[str, Any], words: dict[str, str], cat: dict[str, Any],
                  say_verified: bool = True) -> tuple[list[str], dict, dict]:
    """Append what the resolver found: "It came after <primary release> on <day>." (verified: it came BEFORE the move) or "We checked
    <sources>: no confirmed catalyst." Proximity is never written as causation beyond "after"."""
    numbers, words = dict(numbers), dict(words)
    if cat.get("status") == "verified" and not say_verified:  # the text already names the release (a policy decision): no repeat
        tail = ""
    elif cat.get("status") == "verified":
        numbers["cat_day"] = n(0, fmt.day(datetime.fromisoformat(cat["at"]).astimezone(NY).date()), "catalyst release day (ET)")
        words["cat"] = str(cat.get("phrase") or cat.get("title") or "a primary-source release")
        tail = " It came after {cat} on {cat_day}."
    elif cat.get("status") == "none confirmed":
        chk = CAT.checked_words(cat)
        words["checked"] = chk
        tail = " No confirmed catalyst for the move: we checked the {checked}." if chk else " No confirmed catalyst for the move."
    else:
        tail = ""
    return [t + tail for t in templates], numbers, words


class Ctx:
    """What a market detector needs besides Memory: as_of and the resolver (None: moves stay "not investigated" and fail the gate)."""

    def __init__(self, mem: Memory, as_of: date, resolver: CAT.Resolver | None) -> None:
        self.mem, self.as_of, self.resolver = mem, as_of, resolver

    def resolve(self, subject: str, cls: str, t_move: datetime, start: datetime, **kw: Any) -> dict[str, Any]:
        if self.resolver is None:
            return {}
        return self.resolver.resolve(subject, cls, t_move, start, **kw)


def _series_chart(s: Series, d1: date, title: str, kicker: str, srcs: list[str], hero: str, headline: str, dek: str, label: str,
                  days: int = 400, y_format: str = "num") -> dict[str, Any]:
    return chart("series_with_marker", title, kicker,
                 [{"name": title, "points": pts([(d, v) for d, v in zip(s.dates, s.values) if d1 - timedelta(days=days) <= d <= d1], 4), "role": "highlight",
                   "label": ""}],
                 annotations=[{"type": "marker", "x": d1.isoformat(), "label": label}], sources=srcs, as_of=d1, hero=hero, hero_role="highlight",
                 headline=headline, dek=dek, y_format=y_format, as_of_label=f"daily, latest {fmt.day(d1)}", options={"end_labels": False})


# --- abnormal moves ---------------------------------------------------------------------------------------------------------------


def abnormal_move(c: Ctx) -> list[Finding]:
    out = []
    for key in _pick(c.mem, list(MARKETS)):
        s = _fresh(c.mem.get(key), c.as_of)
        if s is None:
            continue
        m = move_ctx(s)
        if m is None:
            continue
        ch, z, days, last, sd = m
        rare = days is None or days >= U.SINCE_MAJOR
        if not (z >= U.Z_SIGNIFICANT or (rare and z >= U.Z_RARE)):
            continue
        name, cls, f, _ = MARKETS[key]
        d1, d0 = s.dates[-1], s.dates[-2]
        v1, v0 = s.values[-1], s.values[-2]
        R = FC.recipe_for
        way, dirw = ("rise", "rose") if ch > 0 else ("drop", "fell")
        nums = {"pct": FC.checked(n(ch, fmt.pct(abs(ch), signed=False), f"one-day change {d0}..{d1}"), FC.op("pct", R(key, d1), R(key, d0))),
                "v1": FC.checked(n(v1, f(v1), "level"), R(key, d1)),
                "z": FC.checked(n(z, f"{z:.1f}x", "the move / the standard deviation of the 90 daily moves before it"), FC.move_z(key, d1)),
                "day": n(0, fmt.day(d1), "day of the move")}
        if days is None:
            nums["since"] = n(0, fmt.month_year(s.first), "the stored history starts")
            head = "{name} " + dirw + " {pct} on {day} to {v1}: {z} its typical daily move, the biggest one-day " + way + " in data back to {since}."
        else:
            nums["since"] = n(0, fmt.month_year(last), "the last one-day move at least this big the same way")  # type: ignore[arg-type]
            head = "{name} " + dirw + " {pct} on {day} to {v1}: {z} its typical daily move, the biggest one-day " + way + " since {since}."
        short = "{name} " + dirw + " {pct} on {day}, {z} its typical daily move."  # the fallback when the long one runs past 280
        cat = c.resolve(key, cls, observed(key, d1), observed(key, d0))
        templates, nums, words = with_catalyst([head, short], nums, {"name": name}, cat)
        srcs = [s.source or "hyperliquid"]
        out.append(Finding(
            key=f"abnormal_move:{key}:{d1.isoformat()}", format="extremes", detector="abnormal_move", subject=key,
            headline=f"{name} {dirw} {abs(ch):.1f}% ({z:.1f}x a typical day)", numbers=nums, words=words, templates=templates,
            window=f"{d0.isoformat()}..{d1.isoformat()}", series=[key], sources=srcs, as_of=d1,
            calculation=f"{key}: {d0} {v0} -> {d1} {v1} = {ch:.3f}%; sd of the 90 daily % changes before = {sd:.4f}; z = {z:.3f}; "
                        f"last one-day move at least this big the same way: {last} ({days} days)",
            rarity=min(1.0, 0.35 + (z - 2) / 6 + (0.15 if rare else 0)), comparatives=["biggest"], catalyst=cat,
            coverage=["Hyperliquid"] if key.startswith("px:") else [],
            chart=_series_chart(s, d1, name, "Unusual move", srcs, "pct", f"in a day, {{z}} its typical move", name,
                                "{day}: " + ("+" if ch > 0 else "−") + "{pct}")))
    return out


# --- records on market series (long_record, the same code) ------------------------------------------------------------------------


def market_record(c: Ctx) -> list[Finding]:
    table = {k: v for k, v in MARKET_LONG.items() if k in _pick(c.mem, list(MARKET_LONG))}
    out = []
    for f in P.long_record(c.mem, c.as_of, series=table):
        key = f.subject
        s = c.mem.get(key).upto(c.as_of)  # type: ignore[union-attr]
        if (c.as_of - s.last).days > FRESH:
            continue
        cls = MARKETS.get(key, ("", "rates_us"))[1]
        cat = c.resolve(key, cls, observed(key, s.dates[-1]), observed(key, s.dates[-2]))
        templates, nums, words = with_catalyst(f.templates, f.numbers, f.words, cat)
        out.append(dataclasses.replace(f, key="market_record:" + f.key.split(":", 1)[1], detector="market_record", format="extremes",
                                       templates=templates, numbers=nums, words=words, catalyst=cat))
    return out


# --- cross-reference: central bank decisions against the currency / the 2-year yield -----------------------------------------------


def policy_reaction(c: Ctx, days: int = 10) -> list[Finding]:
    if c.resolver is None:
        return []
    out: list[Finding] = []
    lo = datetime.combine(c.as_of - timedelta(days=days), time(0), tzinfo=timezone.utc)
    hi = datetime.combine(c.as_of + timedelta(days=1), time(0), tzinfo=timezone.utc)
    for ev in [e for e in (c.resolver.calendar("ecb", lo, hi) or []) if lo <= e["at"] <= hi]:
        out += _ecb_reaction(c, ev)
    fed = [e for e in (c.resolver.calendar("fed", lo, hi) or []) if lo <= e["at"] <= hi and "FOMC" in e["title"] and "statement" in e["title"].lower()]
    for ev in fed:
        out += _fed_reaction(c, ev)
    return out


def _rate_change(c: Ctx, key: str, decided: date, k: float = 100) -> tuple[float, dict[str, Any], date] | None:
    """The policy rate's change at the first change date within 14 days after the decision (effective dates lag decisions): (change in bp,
    recipe, effective date), None when the data don't show one yet."""
    s = c.mem.get(key)  # NOT cut at as_of: the ECB publishes a decided rate at once, dated from its (later) effective day
    if s is None:
        return None
    for i, d in enumerate(s.dates):
        if decided <= d <= decided + timedelta(days=14) and i > 0 and s.values[i] != s.values[i - 1]:
            return ((s.values[i] - s.values[i - 1]) * k, FC.op("sub", FC.recipe_for(key, d), FC.recipe_for(key, s.dates[i - 1]), k=k), d)
    return None


def _ecb_reaction(c: Ctx, ev: dict[str, Any]) -> list[Finding]:
    s = c.mem.get(EURUSD)
    if s is None:
        return []
    s = s.upto(c.as_of)
    dd = ev["at"].astimezone(CET).date()
    i = s.index_on_or_before(dd)
    if i is None or s.dates[i] != dd:
        return []
    name = "The euro's ECB reference rate"
    f4 = MARKETS[EURUSD][2]
    nums: dict[str, Any] = {"fix0": FC.checked(n(s.values[i], f4(s.values[i]), "the fixing on the decision day (set before it)"), FC.obs(EURUSD, dd)),
                            "dday": n(0, fmt.day(dd), "decision day")}
    words = {"name": name}
    rc = _rate_change(c, DFR, dd)
    if rc:
        bp, rec, eff = rc
        nums["bp"] = FC.checked(n(bp, f"{abs(bp):.0f} basis points", "deposit rate change"), rec)
        nums["dfr"] = FC.checked(n(c.mem.get(DFR).value(eff) or 0, f"{c.mem.get(DFR).value(eff):.2f}%", "deposit rate"), FC.obs(DFR, eff))  # type: ignore[union-attr]
        act = "raised its deposit rate by {bp} to {dfr}" if bp > 0 else "cut its deposit rate by {bp} to {dfr}"
    else:
        bp, act = 0.0, "announced its monetary policy decision"
    srcs = ["ecb"]
    if i + 1 < len(s):  # the first fixing after the decision: the reaction
        j = i + 1
        m = move_ctx(s, j)
        if m is None:
            return []
        ch, z, _days, _last, _sd = m
        against = bp and (ch > 0) != (bp > 0)
        if not (against and abs(ch) >= 0.3) and z < 2.0:
            return []
        d1 = s.dates[j]
        nums.update({"pct": FC.checked(n(ch, fmt.pct(abs(ch), signed=False), "fixing to fixing"), FC.op("pct", FC.obs(EURUSD, d1), FC.obs(EURUSD, dd))),
                     "fix1": FC.checked(n(s.values[j], f4(s.values[j]), "the first fixing after the decision"), FC.obs(EURUSD, d1)),
                     "day": n(0, fmt.day(d1), "the next fixing")})
        dirw = "rose" if ch > 0 else "fell"
        head = "On {dday} the ECB " + act + ". " + ("The euro still " if against else "The euro ") + dirw + \
               ": its reference rate went from {fix0} to {fix1} on {day}, a move of {pct}."
        cat = {"status": "verified", "url": ev["url"], "source": ev["source"], "title": ev["title"], "at": ev["at"].isoformat(),
               "phrase": ev["phrase"], "kind": "ecb", "searched": ["ECB press releases"]} \
            if CAT.before_move(ev["at"], observed(EURUSD, dd), observed(EURUSD, d1)) else \
            c.resolve(EURUSD, "fx_eur", observed(EURUSD, d1), observed(EURUSD, dd))
        templates, nums, words = with_catalyst([head], nums, words, cat, say_verified=cat.get("kind") != "ecb")
        return [Finding(key=f"policy_reaction:ecb:{dd.isoformat()}", format="relative", detector="policy_reaction", subject="ECB/EURUSD",
                        headline=f"ECB decision {dd}: euro {dirw} {abs(ch):.2f}%", numbers=nums, words=words, templates=templates,
                        window=f"{dd}..{d1}", series=[EURUSD, DFR], sources=srcs, as_of=d1,
                        calculation=f"ECB decision {ev['at'].isoformat()} ({ev['url']}); deposit rate change {bp:+.0f} bp; EUR/USD fixing {dd} "
                                    f"{s.values[i]} (set 14:10 CET, before the 14:15 decision) -> {d1} {s.values[j]} = {ch:.3f}%; z {z:.2f}",
                        rarity=min(1.0, 0.45 + (0.25 if against else 0) + z / 10), comparatives=["still"] if against else [], catalyst=cat,
                        chart=_series_chart(s, d1, name, "Central banks", srcs, "pct", "after the ECB decision", "Euro reference rate (ECB)",
                                            "{day}: {fix1}", days=180))]
    # decided today, no fixing after it yet: the decision against where the euro stood in the week before it (every fixing set before the
    # decision): only when that week holds a 12-month+ extreme
    week = [k for k in range(max(1, i - 5), i + 1) if s.dates[k] >= dd - timedelta(days=7)]
    for low in (True, False):
        k = (min if low else max)(week, key=lambda q: s.values[q])
        v = s.values[k]
        beyond = [(d, x) for d, x in zip(s.dates[:k], s.values[:k]) if (x <= v if low else x >= v)]
        since = beyond[-1][0] if beyond else s.first
        if (s.dates[k] - since).days < 365:
            continue
        nums["since"] = n(0, fmt.month_year(since), "last fixing at least this " + ("low" if low else "high"))
        nums["xfix"] = FC.checked(n(v, f4(v), "the week's extreme fixing"), FC.obs(EURUSD, s.dates[k]))
        nums["xday"] = n(0, fmt.day(s.dates[k]), "its day")
        word = "lowest" if low else "highest"
        head = ("The ECB " + act + " on {dday}. The euro's reference rate was set at {xfix} on {xday}, its " + word + " since {since}"
                + (". Today's, set just before the decision: {fix0}." if k != i else ", just before the decision."))
        short = "The ECB " + act + " on {dday}, with the euro's reference rate at {xfix} on {xday}, its " + word + " since {since}."
        cat = c.resolve(EURUSD, "fx_eur", observed(EURUSD, s.dates[k]), observed(EURUSD, s.dates[k - 1]))  # what moved the euro to that level
        templates, nums2, words2 = with_catalyst([head, short], nums, words, cat)
        return [Finding(key=f"policy_reaction:ecb-level:{dd.isoformat()}", format="relative", detector="policy_reaction", subject="ECB/EURUSD",
                        headline=f"ECB decision while the euro is at its {word} since {fmt.month_year(since)}", numbers=nums2, words=words2,
                        templates=templates, window=f"since {since}", series=[EURUSD, DFR], sources=srcs, as_of=dd,
                        calculation=f"ECB decision {ev['at'].isoformat()}; EUR/USD fixings set 14:10 CET, BEFORE the 14:15 decision (they cannot show the "
                                    f"reaction); the week's {'lowest' if low else 'highest'}: {s.dates[k]} = {v}; last fixing {'<=' if low else '>='} it: "
                                    f"{since}; decision-day fixing {dd} = {s.values[i]}",
                        rarity=min(1.0, 0.45 + (s.dates[k] - since).days / 3650), comparatives=[word], catalyst=cat,
                        chart=_series_chart(s, dd, name, "Central banks", srcs, "fix0", f"{word} since {{since}}", "Euro reference rate (ECB)",
                                            "{dday}: {fix0}", days=800))]
    return []


def _fed_reaction(c: Ctx, ev: dict[str, Any], key: str = "fred:DGS2") -> list[Finding]:
    s = c.mem.get(key)
    if s is None:
        return []
    s = s.upto(c.as_of)
    dd = ev["at"].astimezone(NY).date()
    i = s.index_on_or_before(dd)
    if i is None or s.dates[i] != dd:
        return []
    dz = diff_z(s, i)
    if dz is None:
        return []
    ch, z = dz
    bp_move = ch * 100
    rc = _rate_change(c, "fred:DFEDTARU", dd)
    against = bool(rc) and (bp_move > 0) != (rc[0] > 0) and abs(bp_move) >= 3  # type: ignore[index]
    if not against and z < 2.5:
        return []
    d0 = s.dates[i - 1]
    nums: dict[str, Any] = {"y1": FC.checked(n(s.values[i], f"{s.values[i]:.2f}%", "two-year yield"), FC.fred("DGS2", dd)),
                            "mv": FC.checked(n(bp_move, f"{abs(bp_move):.0f} basis points", "change on the day"),
                                             FC.op("sub", FC.fred("DGS2", dd), FC.fred("DGS2", d0), k=100)),
                            "dday": n(0, fmt.day(dd), "decision day")}
    if rc:
        nums["bp"] = FC.checked(n(rc[0], f"{abs(rc[0]):.0f} basis points", "target range change"), rc[1])
        act = "raised rates by {bp}" if rc[0] > 0 else "cut rates by {bp}"
    else:
        tgt = c.mem.get("fred:DFEDTARU")
        act = "left rates unchanged" if tgt is not None and tgt.upto(c.as_of).last >= dd + timedelta(days=2) else "announced its decision"
    dirw = "rose" if bp_move > 0 else "fell"
    head = "The Fed " + act + " on {dday}. The two-year Treasury yield " + ("still " if against else "") + dirw + " {mv} that day, to {y1}."
    cat = {"status": "verified", "url": ev["url"], "source": ev["source"], "title": ev["title"], "at": ev["at"].isoformat(), "phrase": ev["phrase"],
           "kind": "fed", "searched": ["Federal Reserve releases"]} if CAT.before_move(ev["at"], observed(key, d0), observed(key, dd)) else \
        c.resolve(key, "rates_us", observed(key, dd), observed(key, d0))
    templates, nums, words = with_catalyst([head], nums, {}, cat, say_verified=cat.get("kind") != "fed")
    return [Finding(key=f"policy_reaction:fed:{dd.isoformat()}", format="relative", detector="policy_reaction", subject="FED/DGS2",
                    headline=f"Fed decision {dd}: 2-year yield {dirw} {abs(bp_move):.0f} bp", numbers=nums, words=words, templates=templates,
                    window=f"{d0}..{dd}", series=[key, "fred:DFEDTARU"], sources=["fred"], as_of=dd,
                    calculation=f"FOMC {ev['at'].isoformat()} ({ev['url']}); DGS2 {d0} {s.values[i - 1]} -> {dd} {s.values[i]} = {bp_move:+.1f} bp; "
                                f"z vs 90 daily changes {z:.2f}; target change {rc[0] if rc else None}",
                    rarity=min(1.0, 0.45 + (0.25 if against else 0) + z / 10), comparatives=["still"] if against else [], catalyst=cat,
                    chart=_series_chart(s, dd, "Two-year Treasury yield", "Central banks", ["fred"], "mv",
                                        ("fall" if bp_move < 0 else "rise") + " in the two-year yield on the day of the Fed decision",
                                        "Two-year Treasury constant-maturity yield (Federal Reserve H.15)", "{dday}: {y1}", days=180))]


# --- EIA weekly reports: surprise vs the same week's five-year average --------------------------------------------------------------

WEEKLY = {"eia:PET.WCESTUS1.W": ("U.S. commercial crude oil stocks", "million barrels", 0.001, "oil", "eia:PET.RWTC.D", "fred:DCOILWTICO", 5),
          "eia:NG.NW2_EPG0_SWO_R48_BCF.W": ("U.S. natural gas in storage", "Bcf", 1.0, "gas", "eia:NG.RNGWHHD.D", "fred:DHHNGSP", 3)}


def _week_change(s: Series, i: int) -> float | None:
    return s.values[i] - s.values[i - 1] if i > 0 and (s.dates[i] - s.dates[i - 1]).days == 7 else None


def surprise(s: Series, i: int, years: int = 5) -> dict[str, Any] | None:
    """This week's change against the average change of the same week in each of the previous `years` years (EIA's own comparison),
    and that deviation against the last 5 years of weekly deviations (z)."""
    def same_week(j: int) -> list[tuple[int, float]] | None:
        rows = []
        for y in range(1, years + 1):
            target = s.dates[j] - timedelta(days=364 * y)
            k = min(range(max(1, j - 53 * y - 4), j), key=lambda q: abs((s.dates[q] - target).days), default=None)
            if k is None or abs((s.dates[k] - target).days) > 3:
                return None
            ch = _week_change(s, k)
            if ch is None:
                return None
            rows.append((k, ch))
        return rows

    ch = _week_change(s, i)
    base = same_week(i)
    if ch is None or base is None:
        return None
    avg = sum(x for _, x in base) / len(base)
    devs = []
    for j in range(max(1, i - 260), i):
        b, cj = same_week(j), _week_change(s, j)
        if b and cj is not None:
            devs.append(cj - sum(x for _, x in b) / len(b))
    if len(devs) < 100:
        return None
    sd = statistics.pstdev(devs)
    return {"change": ch, "avg": avg, "dev": ch - avg, "z": (ch - avg) / sd if sd > 0 else 0.0, "base": base}


def _storage_numbers(key: str, s: Series, i: int, sp: dict[str, Any], unit: str, k: float) -> dict[str, Any]:
    R = FC.recipe_for
    w, wp = s.dates[i], s.dates[i - 1]
    avg_rec = FC.op("add", *[FC.op("sub", R(key, s.dates[j]), R(key, s.dates[j - 1])) for j, _ in sp["base"]], k=k / len(sp["base"]))
    def t(x: float) -> str:
        return f"{abs(x) * k:,.1f} {unit}" if k != 1 else f"{abs(x):,.0f} {unit}"
    return {"chg": FC.checked(n(sp["change"] * k, t(sp["change"]), "change in the week"), FC.op("sub", R(key, w), R(key, wp), k=k)),
            "avg": FC.checked(n(sp["avg"] * k, t(sp["avg"]), "same week, five-year average change"), avg_rec),
            "week": n(0, fmt.day(w), "week ending"),
            "y0": n(0, str(s.dates[sp["base"][-1][0]].year), "first year of the average"), "y1": n(0, str(s.dates[sp["base"][0][0]].year), "last year")}


def _verb(x: float) -> tuple[str, str]:
    return ("rose", "build") if x > 0 else ("fell", "draw")


def storage_surprise(mem: Memory, as_of: date) -> list[Finding]:
    out = []
    for key, (label, unit, k, _cls, _p, _pf, fresh) in WEEKLY.items():
        s = mem.get(key)
        if s is None:
            continue
        s = s.upto(as_of)
        if len(s) < 600 or (as_of - s.last).days > 7 + fresh:
            continue
        i = len(s) - 1
        sp = surprise(s, i)
        if sp is None or abs(sp["z"]) < 2.0:
            continue
        nums = _storage_numbers(key, s, i, sp, unit, k)
        v, _ = _verb(sp["change"])
        _, avg_kind = _verb(sp["avg"])
        tpl = label + " " + v + " {chg} in the week to {week}. In the same week of {y0}-{y1} the average was a " + avg_kind + " of {avg}."
        out.append(Finding(
            key=f"storage_surprise:{key}:{s.last.isoformat()}", format="macro", detector="storage_surprise", subject=key,
            headline=f"{label}: {sp['change']:+,.0f} vs a five-year same-week average of {sp['avg']:+,.0f}", numbers=nums, words={}, templates=[tpl],
            window=f"5 years to {s.last}", series=[key], sources=["eia"], as_of=s.last,
            calculation=f"{key}: change {sp['change']:,.1f}; same-week changes {[round(x, 1) for _, x in sp['base']]}; average {sp['avg']:,.1f}; "
                        f"deviation {sp['dev']:,.1f} = {sp['z']:.2f} sd of the last 5 years' weekly deviations (our calculation from EIA weekly data)",
            rarity=min(1.0, 0.35 + abs(sp["z"]) / 8), comparatives=[],
            chart=chart("series_with_marker", label, "Energy report",
                        [{"name": label, "points": pts([(d, x * k) for d, x in zip(s.dates, s.values) if d >= s.last - timedelta(days=730)], 3),
                          "role": "highlight", "label": ""}],
                        annotations=[{"type": "marker", "x": s.last.isoformat(), "label": "{week}: {chg}"}], sources=["eia"], as_of=s.last,
                        hero="chg", hero_role="highlight", headline="in the week to {week}", dek=label + " (EIA weekly)", y_format="num",
                        as_of_label=f"weekly, latest {fmt.day(s.last)}", options={"end_labels": False})))
    return out


def energy_report(c: Ctx) -> list[Finding]:
    """The weekly report's surprise against the price's move on the first observation after the report (the resolver must confirm the
    report came before it)."""
    out = []
    for key, (label, unit, k, cls, pkey, pfred, fresh) in WEEKLY.items():
        s = c.mem.get(key)
        p = c.mem.get(pkey) or c.mem.get(pfred)
        if s is None or p is None:
            continue
        s, p = s.upto(c.as_of), p.upto(c.as_of)
        if len(s) < 600 or (c.as_of - s.last).days > 7 + fresh:
            continue
        i = len(s) - 1
        sp = surprise(s, i)
        if sp is None or abs(sp["z"]) < 1.5:
            continue
        rel = CAT.eia_weekly(s.last + timedelta(days=1), s.last + timedelta(days=8), "wpsr" if cls == "oil" else "wngsr")
        rel_at = next((e["at"] for e in rel if e["at"].date() > s.last), None)
        if rel_at is None:
            continue
        j = next((q for q, d in enumerate(p.dates) if observed(p.key, d) >= rel_at), None)
        if j is None or j < 1:
            continue
        m = move_ctx(p, j)
        if m is None or m[1] < 1.5:
            continue
        ch, z, _days, _last, _sd = m
        bullish = sp["dev"] < 0  # a smaller build / bigger draw than usual tightens supply
        against = (ch > 0) != bullish
        nums = _storage_numbers(key, s, i, sp, unit, k)
        pname = MARKETS[p.key][0]
        nums.update({"pct": FC.checked(n(ch, fmt.pct(abs(ch), signed=False), "price change"),
                                       FC.op("pct", FC.recipe_for(p.key, p.dates[j]), FC.recipe_for(p.key, p.dates[j - 1]))),
                     "pz": FC.checked(n(z, f"{z:.1f}x", "price move / typical day"), FC.move_z(p.key, p.dates[j])),
                     "pday": n(0, fmt.day(p.dates[j]), "price day")})
        v, _ = _verb(sp["change"])
        _, avg_kind = _verb(sp["avg"])
        price = "{pname} " + ("still " if against else "") + ("rose" if ch > 0 else "fell") + " {pct} on {pday}"
        head = (label + " " + v + " {chg} in the week to {week}; the same week's {y0}-{y1} average was a " + avg_kind + " of {avg}. "
                + price + ", {pz} its typical day.")
        short = label + " " + v + " {chg} in the week to {week}, vs a {y0}-{y1} same-week average " + avg_kind + " of {avg}. " + price + "."
        cat = c.resolve(p.key, cls, observed(p.key, p.dates[j]), observed(p.key, p.dates[j - 1]))
        templates, nums, words = with_catalyst([head, short], nums, {"pname": pname}, cat)
        out.append(Finding(
            key=f"energy_report:{key}:{s.last.isoformat()}", format="relative", detector="energy_report", subject=key,
            headline=f"{label} surprise ({sp['z']:+.1f} sd) and {pname} {ch:+.1f}%", numbers=nums, words=words, templates=templates,
            window=f"week to {s.last}", series=[key, p.key], sources=sorted({"eia", p.source or "eia"}), as_of=p.dates[j],
            calculation=f"surprise: {sp}; report at {rel_at.isoformat()}; price {p.key} {p.dates[j - 1]} -> {p.dates[j]} = {ch:.3f}% (z {z:.2f}); "
                        f"textbook direction {'up' if bullish else 'down'}; against it: {against}",
            rarity=min(1.0, 0.45 + abs(sp["z"]) / 10 + (0.2 if against else 0)), comparatives=["still"] if against else [], catalyst=cat,
            chart=_series_chart(p, p.dates[j], pname, "Energy report", sorted({"eia", p.source or "eia"}), "pct", "on the report day", pname,
                                "{pday}: {pct}", days=120)))
    return out


# --- BLS CPI components: the biggest 12-month change in years ------------------------------------------------------------------------


def cpi_component(mem: Memory, as_of: date, min_years: int = 5) -> list[Finding]:
    from app.growth.official import BLS_SERIES

    allk = "bls:CUUR0000SA0"
    out = []
    for sid, what in BLS_SERIES.items():
        key = f"bls:{sid}"
        s = mem.get(key)
        if s is None or key == allk:
            continue
        s = s.upto(as_of)
        if len(s) < 13 * 12 or (as_of - s.last).days > P.FRESH_MONTHLY:
            continue
        val = dict(zip(s.dates, s.values))
        yoy = [(d, (v / val[date(d.year - 1, d.month, 1)] - 1) * 100) for d, v in zip(s.dates, s.values) if date(d.year - 1, d.month, 1) in val]
        if len(yoy) < 60:
            continue
        d1, y1 = yoy[-1]
        if abs(y1) < 2:
            continue
        hi = y1 > 0
        beyond = [(d, x) for d, x in yoy[:-1] if (x >= y1 if hi else x <= y1)]
        since = beyond[-1][0] if beyond else yoy[0][0]
        if (d1 - since).days / 365.25 < min_years:
            continue
        R = FC.recipe_for
        ago = date(d1.year - 1, d1.month, 1)
        nums = {"yoy": FC.checked(n(y1, fmt.pct(abs(y1), signed=False), f"{what} CPI, 12-month change"), FC.op("pct", R(key, d1), R(key, ago))),
                "month": n(0, fmt.month_year(d1), "latest month"), "since": n(0, fmt.month_year(since), "last time at least this big"),
                **TWELVE}
        allv = mem.get(allk)
        tail = ""
        if allv is not None and allv.value(d1) and allv.value(ago):
            a = (allv.value(d1) / allv.value(ago) - 1) * 100  # type: ignore[operator]
            nums["all"] = FC.checked(n(a, fmt.pct(a), "all items, 12-month change"), FC.op("pct", R(allk, d1), R(allk, ago)))
            tail = " All items: {all}."
        word = ("rise" if y1 > 0 else "fall")
        what_cap = "U.S. " + what + " prices"
        tpl = what_cap + (" are up {yoy}" if y1 > 0 else " are down {yoy}") + " on a year earlier ({month}), the biggest {m12}-month " + word + \
            (" since {since}." if beyond else " in data back to {since}.") + tail
        out.append(Finding(
            key=f"cpi_component:{sid}:{d1.isoformat()}", format="everyday", detector="cpi_component", subject=what,
            headline=f"{what_cap}: {y1:+.1f}% y/y, biggest since {fmt.month_year(since)}", numbers=nums, words={}, templates=[tpl],
            window=f"since {s.first}", series=[key, allk], sources=["bls"], as_of=P._period_end(d1),
            calculation=f"{key} {ago} {val[ago]} -> {d1} {val[d1]} = {y1:.2f}%; last 12-month change at least this {'high' if hi else 'low'}: {since}",
            rarity=min(1.0, 0.35 + (d1 - since).days / 365.25 / 25), comparatives=["biggest"],
            chart=chart("series_with_marker", what_cap + ", 12-month change", "Inflation inside",
                        [{"name": what, "points": pts([(d, x) for d, x in yoy if d >= since - timedelta(days=365 * 2)], 2), "role": "highlight", "label": ""}],
                        annotations=[{"type": "marker", "x": d1.isoformat(), "label": "{month}: {yoy}"}], sources=["bls"], as_of=d1, hero="yoy",
                        hero_role="highlight", headline="12-month change, biggest since {since}", dek="CPI-U, U.S. city average, not seasonally adjusted",
                        y_format="pct", as_of_label=f"monthly, latest {fmt.month_year(d1)}", options={"end_labels": False})))
    return out


# --- cross-reference: CFTC positioning against the price -------------------------------------------------------------------------

COT_PRICE = {"099741": (EURUSD, 1), "097741": ("fred:DEXJPUS", -1), "067651": ("eia:PET.RWTC.D", 1), "023651": ("eia:NG.RNGWHHD.D", 1),
             "088691": ("px:XYZ-GOLD:close", 1), "084691": ("px:XYZ-SILVER:close", 1), "133741": ("px:BTC:close", 1)}
COT_FALLBACK = {"eia:PET.RWTC.D": "fred:DCOILWTICO", "eia:NG.RNGWHHD.D": "fred:DHHNGSP"}


def positioning(mem: Memory, as_of: date, min_years: int = 2, weeks: int = 4) -> list[Finding]:
    from app.growth.official import COT_MARKETS

    out = []
    for code, (pkey, sign) in COT_PRICE.items():
        s = mem.get(f"cot:{code}:net")
        p = mem.get(pkey) or mem.get(COT_FALLBACK.get(pkey, ""))
        if s is None or p is None:
            continue
        s, p = s.upto(as_of), p.upto(as_of)
        if len(s) < 104 or (as_of - s.last).days > 10:
            continue
        v = s.values[-1]
        short = v < 0 or v <= min(s.values[:-1])
        beyond = [(d, x) for d, x in zip(s.dates[:-1], s.values[:-1]) if (x <= v if short else x >= v)]
        since = beyond[-1][0] if beyond else s.first
        if (s.last - since).days / 365.25 < min_years:
            continue
        i1, i0 = p.index_on_or_before(s.last, 4), p.index_on_or_before(s.last - timedelta(days=7 * weeks), 4)
        if i1 is None or i0 is None:
            continue
        a, b = (p.values[i1], p.values[i0]) if sign > 0 else (p.values[i0], p.values[i1])  # yen futures: the yen's own move is the inverse of USD/JPY
        ch = (a / b - 1) * 100
        if (ch > 0) == (not short) or abs(ch) < 1.5:
            continue  # the crowd and the price agree, or the price barely moved: nothing surprising
        what = COT_MARKETS[code]
        R = FC.recipe_for
        prec = FC.op("pct", R(p.key, p.dates[i1]), R(p.key, p.dates[i0])) if sign > 0 else FC.op("pct", R(p.key, p.dates[i0]), R(p.key, p.dates[i1]))
        nums = {"net": FC.checked(n(v, f"{abs(v):,.0f} contracts", "non-commercial net position"), FC.obs(s.key, s.last)),
                "since": n(0, fmt.month_year(since), "last time at least this " + ("short" if short else "long")),
                "day": n(0, fmt.day(s.last), "report as of"), "pct": FC.checked(n(ch, fmt.pct(abs(ch), signed=False), "price change"), prec),
                "wk": FC.checked(n(weeks, str(weeks), "weeks"), FC.const(weeks))}
        side = "net short" if v < 0 else "net long"
        word = "biggest" if (v < 0) == short else "smallest"
        move = ("rose" if ch > 0 else "fell")
        pname = "the yen" if code == "097741" else MARKETS[p.key][0] if p.key in MARKETS else what
        # (CFTC "non-commercial" traders: mostly funds; "speculators" reads as rumour to the News Desk's checks)
        tpl = ("Large traders' " + side + " position in " + what.removeprefix("the ") + " futures is the " + word + " since {since}: {net} as of {day} (CFTC). "
               "Over the same {wk} weeks " + pname[0].lower() + pname[1:] + " " + move + " {pct}.")
        srcs = sorted({"cftc", p.source or "hyperliquid"})
        out.append(Finding(
            key=f"positioning:{code}:{s.last.isoformat()}", format="relative", detector="positioning", subject=f"cot:{code}",
            headline=f"Large traders {side} {abs(v):,.0f} on {what}, {word} since {fmt.month_year(since)}, price {ch:+.1f}%", numbers=nums,
            words={}, templates=[tpl], window=f"since {since}", series=[s.key, p.key], sources=srcs, as_of=s.last,
            calculation=f"{s.key} {s.last} = {v:,.0f}; last at least this {'short' if short else 'long'}: {since}; {p.key} {p.dates[i0]} {p.values[i0]} -> "
                        f"{p.dates[i1]} {p.values[i1]}{' (inverted: yen)' if sign < 0 else ''} = {ch:.2f}%",
            rarity=min(1.0, 0.45 + (s.last - since).days / 365.25 / 15), comparatives=[word],
            coverage=["Hyperliquid"] if p.key.startswith("px:") else [],
            chart=chart("series_with_marker", f"Speculators' net position, {what} futures", "Positioning",
                        [{"name": "net contracts", "points": pts([(d, x) for d, x in zip(s.dates, s.values) if d >= since - timedelta(days=365)], 0),
                          "role": "highlight", "label": ""}],
                        annotations=[{"type": "marker", "x": s.last.isoformat(), "label": "{day}: {net}"}], sources=srcs, as_of=s.last, hero="net",
                        hero_role="highlight", headline=side + " since {since}", dek="CFTC Commitments of Traders, non-commercial, futures only",
                        y_format="num", as_of_label=f"weekly, as of {fmt.day(s.last)}", options={"end_labels": False})))
    return out


# --- records on the official monthly / weekly series (long_record) ------------------------------------------------------------------

OFFICIAL_LONG = {
    "wb:GOLD": ("Gold's monthly average price (World Bank)", lambda v: f"${v:,.0f} an ounce", 10, True),
    "wb:SILVER": ("Silver's monthly average price (World Bank)", lambda v: f"${v:,.2f} an ounce", 10, True),
    "wb:COPPER": ("Copper's monthly average price (World Bank)", lambda v: f"${v:,.0f} a tonne", 10, True),
    "wb:COCOA": ("Cocoa's monthly average price (World Bank)", lambda v: f"${v:,.2f} a kilo", 10, True),
    "wb:COFFEE": ("Arabica coffee's monthly average price (World Bank)", lambda v: f"${v:,.2f} a kilo", 10, True),
    "wb:NGAS_EUR": ("European natural gas, monthly average (World Bank)", lambda v: f"${v:,.2f} per million Btu", 5, True),
    "oecd:CLI.USA": ("The OECD's leading indicator for the U.S.", lambda v: f"{v:.2f}", 5, True),
    "oecd:CLI.CHN": ("The OECD's leading indicator for China", lambda v: f"{v:.2f}", 5, True),
    "oecd:CLI.DEU": ("The OECD's leading indicator for Germany", lambda v: f"{v:.2f}", 5, True),
    "oecd:CLI.G7": ("The OECD's leading indicator for the G7", lambda v: f"{v:.2f}", 5, True),
}


def official_record(mem: Memory, as_of: date) -> list[Finding]:
    out = []
    for f in P.long_record(mem, as_of, series=OFFICIAL_LONG):
        out.append(dataclasses.replace(f, key="official_record:" + f.key.split(":", 1)[1], detector="official_record"))
    return out


# --- the two families ---------------------------------------------------------------------------------------------------------------

MARKET_DETECTORS = {"abnormal_move": abnormal_move, "market_record": market_record, "policy_reaction": policy_reaction, "energy_report": energy_report}
SERIES_DETECTORS = {"storage_surprise": storage_surprise, "cpi_component": cpi_component, "positioning": positioning, "official_record": official_record}


def _resolver(ctx: dict[str, Any]) -> CAT.Resolver | None:
    if ctx.get("resolver") is not None:
        return ctx["resolver"]
    if ctx.get("fetch") is None:
        return None
    now = ctx.get("now") or datetime.now(timezone.utc)
    hints = CAT.db_hints(ctx.get("db"), now - timedelta(days=7), now)
    ctx["resolver"] = CAT.Resolver(ctx["fetch"], now=now, hints=hints)
    return ctx["resolver"]


def market_family(ctx: dict[str, Any]) -> list[Finding]:
    """kind "market": every Finding leaves here with a catalyst verdict (or none at all when no resolver could run: it then fails the gate)."""
    mem = ctx.get("mem")
    if mem is None:
        return []
    c = Ctx(mem, ctx["as_of"], _resolver(ctx))
    out: list[Finding] = []
    for name, fn in MARKET_DETECTORS.items():
        try:
            out += fn(c)
        except Exception as e:  # noqa: BLE001 - one detector failing never stops the rest
            ctx.setdefault("errors", []).append(f"{name}: {type(e).__name__}: {e}")
    return out


def series_family(ctx: dict[str, Any]) -> list[Finding]:
    mem = ctx.get("mem")
    if mem is None:
        return []
    out: list[Finding] = []
    for name, fn in SERIES_DETECTORS.items():
        try:
            out += fn(mem, ctx["as_of"])
        except Exception as e:  # noqa: BLE001
            ctx.setdefault("errors", []).append(f"{name}: {type(e).__name__}: {e}")
    return out


def install() -> None:
    from app.growth import discovery

    discovery.register("market_anomaly", market_family, kind="market")
    discovery.register("official_series", series_family, kind="series")
