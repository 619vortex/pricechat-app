"""The investigation loop (owner, 2026-12-17, foundation pieces 2 + 3, Milestone 1). One engine, built from the parts that already exist:

    OBSERVE   the collectors (growth.primary / growth.official, Hyperliquid through the market lane's reads)
    DETECT    discovery's detector families (growth.discovery: the market-anomaly family, official series, the Hyperliquid detectors,
              filings) and the market lane's move detection (newsdesk.marketlane lines), plus the official release calendars
    INVESTIGATE  a persistent case (models.investigations) and a bounded plan -> tool -> evidence loop. The planner is a model on a
              pull-only worker (intel.think, app.intel.think) when one answers, else the DETERMINISTIC planner below (by anomaly type)
    CONNECT   history and cross-market checks (calc.* tools), related official series
    VERIFY    every number in a draft comes from an evidence row with a recipe, recomputed from a FRESH read (growth.factcheck) within
              tolerance; the catalyst rule (a primary release BEFORE the move, else "no confirmed catalyst"; outlets are leads only); the
              figures/claim gate (growth.gate) and the licence gate per source (growth.sources.rights_missing, use=publish)
    RANK      the originality rubric (growth.originality) + the owner's editorial priorities (PRIORITY below)
    CREATE    the template writer with locked numbers (the Finding's own templates, growth.findings), an optional model re-wording that may
              add no number (think.new_numbers), the chart from growth.graphics
    PUBLISH   PREVIEW ONLY: the draft records "would be publishable" or "blocked by <source>". Nothing in this module can send anything.
    LEARN     the owner's review in Admin (approve as good / reject + reason): feedback only

Idempotent per anomaly: one case per (subject, window, direction) key; a repeat detection attaches to the open case. Cases resume after a
restart from their last step (inv_steps). Budgets per case: steps, tool calls, wall time, tokens.

Switch: settings.intel_investigate = off (default) | shadow. off: the job isn't registered and the lane hook does nothing.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.growth import catalyst as CAT
from app.growth import factcheck as FC
from app.growth import fmt
from app.growth import sources as src
from app.growth.findings import Finding, chart, n, pts
from app.intel import think as TH
from app.intel import tools_adapter as TA
from app.models.investigations import STAGES, InvCase, InvDraft, InvEvidence, InvStep

log = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")

BUDGET = {"steps_max": 11, "tools_max": 9, "seconds_max": 240.0, "tokens_max": 60_000}
NO_CATALYST = "no confirmed catalyst"
# the owner's editorial priorities (2026-12-17), in order: added to the originality score for RANK
PRIORITY = {"catalyst_move": 40, "move": 30, "record": 25, "comparison": 18, "cross_market": 15, "institutional": 12, "filing": 10,
            "release": 22, "statistic": 8}
RECORD_DETECTORS = {"market_record", "long_record", "official_record", "record", "rarity", "price_yoy_record", "cpi_component"}
COMPARE_DETECTORS = {"price_rank", "work_minutes", "real_price", "rate_vs_inflation", "company_vs_budget", "rivalry", "spending_cross",
                     "debt_pace", "then_now", "gold_ratio", "btc_in_gold", "ratio_record"}
CROSS_DETECTORS = {"policy_reaction", "energy_report", "divergence", "beta", "cross_asset", "storage_surprise"}
INSTITUTIONAL = {"positioning", "holdings_change", "insider_cluster", "buyback_scale", "buyback_vs_profit"}
FILING_DETECTORS = {"quarter_beats_year", "revenue_added", "margin_gap"}
LANE_CLASS = {"crypto": "crypto", "metals": "metals", "stocks": "stock", "energy": "oil", "fx": "fx_usd"}
LANE_CLASS_BY_KEY = {"SPX": "macro", "NATGAS": "gas", "EURUSD": "fx_eur"}
COT = {"BTC": "133741", "GOLD": "088691", "SILVER": "084691", "WTI": "067651", "BRENT": "067651", "NATGAS": "023651", "EURUSD": "099741",
       "USDJPY": "097741"}
RELATED = {"SPX": "xyz:GOLD", "BTC": "ETH", "ETH": "BTC", "SOL": "BTC", "XRP": "BTC", "GOLD": "xyz:SILVER", "SILVER": "xyz:GOLD", "COPPER": "xyz:GOLD",
           "WTI": "xyz:BRENTOIL", "BRENT": "xyz:CL", "NATGAS": "xyz:CL", "EURUSD": "xyz:GBP", "GBPUSD": "xyz:EUR", "USDJPY": "xyz:EUR"}
CAL_NAMES = {"fed": "the Federal Reserve's FOMC statement", "ecb": "the ECB's monetary policy decision", "bls": "the BLS release",
             "eia_wpsr": "the EIA's weekly petroleum report", "eia_wngsr": "the EIA's weekly gas storage report"}


# CONNECT: the markets each class is read against over the same window (calc.related_moves / related_windows). The tool drops any series
# whose terms are not cleared, that did not trade at both ends, or (for a release) that was not observed before and after it.
RELATED_SERIES = {
    "fx_eur": ("fred:DGS2", "fred:DTWEXBGS", "px:XYZ-GOLD:close", "px:BTC:close"),
    "fx_usd": ("fred:DGS2", "ecb:EXR.D.USD.EUR.SP00.A", "px:XYZ-GOLD:close", "px:XYZ-SPX:close"),
    "rates_us": ("fred:DGS2", "px:XYZ-GOLD:close", "px:XYZ-SPX:close", "px:BTC:close", "fred:DTWEXBGS"),
    "oil": ("fred:DCOILWTICO", "fred:DCOILBRENTEU", "fred:DHHNGSP", "fred:DGS10", "px:XYZ-SPX:close"),
    "gas": ("fred:DCOILWTICO", "fred:DCOILBRENTEU"),
    "metals": ("px:XYZ-SILVER:close", "px:XYZ-GOLD:close", "fred:DGS10", "fred:DTWEXBGS"),
    "crypto": ("px:BTC:close", "px:ETH:close", "px:XYZ-SPX:close", "px:XYZ-GOLD:close"),
    "macro": ("px:XYZ-SPX:close", "fred:DGS2", "px:XYZ-GOLD:close", "px:BTC:close")}
RELATED_COINS = {
    "crypto": ("BTC", "ETH", "xyz:SP500", "xyz:GOLD"), "metals": ("xyz:GOLD", "xyz:SILVER", "xyz:COPPER", "xyz:EUR"),
    "oil": ("xyz:CL", "xyz:BRENTOIL", "xyz:NATGAS", "xyz:SP500"), "gas": ("xyz:CL", "xyz:BRENTOIL"),
    "stock": ("xyz:SP500", "xyz:XYZ100"), "fx_eur": ("xyz:EUR", "xyz:GBP", "xyz:JPY", "xyz:GOLD"),
    "fx_usd": ("xyz:JPY", "xyz:EUR", "xyz:GBP", "xyz:GOLD"), "macro": ("xyz:SP500", "xyz:GOLD", "xyz:EUR", "BTC")}
REL_WORDS = {"together": "moved together as usual", "opposite": "moved opposite ways as usual", "diverged": "diverged from the usual pattern",
             "unlinked": "no stable link", "quiet": "barely moved",
             "main_quiet": "moved, while the market in question barely did"}


def _utc(t: Any) -> datetime:
    if isinstance(t, datetime):
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    x = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    return x if x.tzinfo else x.replace(tzinfo=timezone.utc)


def _iso(t: Any) -> str:
    return _utc(t).isoformat() if t else ""


# --- triggers (DETECT) ------------------------------------------------------------------------------------------------------------


def asset_key(subject: str) -> str:
    """One name per asset so a lane move and a daily detector on the same market share a dedup key (px:XYZ-GOLD:close -> GOLD)."""
    s = str(subject or "")
    if s.startswith("px:"):
        s = s[3:].removesuffix(":close")
    return s.replace("XYZ-", "").replace("xyz:", "").upper()


def trigger_from_finding(f: Finding) -> dict[str, Any]:
    """A discovery Finding as a case trigger. Market-family moves carry the observation window the resolver's ordering rule needs."""
    from app.growth.detectors import market as M

    kind = next((x.split(":", 1)[1] for x in f.notes if x.startswith("family:")), "")
    cls = M.MARKETS.get(f.subject, ("", "macro"))[1] if f.subject in M.MARKETS else ("rates_us" if f.subject.startswith("fred:DGS") else "macro")
    t: dict[str, Any] = {"kind": "finding", "family": kind or "series", "detector": f.detector, "ref": f.key, "subject": f.subject,
                         "series": f.series, "sources": f.sources, "cls": cls, "day": f.as_of.isoformat(), "headline": f.headline}
    if kind == "market" and f.series:
        key = f.series[0]
        s_days = f.window.split("..")
        if len(s_days) == 2:
            try:
                d0, d1 = date.fromisoformat(s_days[0]), date.fromisoformat(s_days[1])
                t.update(start=M.observed(key, d0).isoformat(), t_move=M.observed(key, d1).isoformat())
            except ValueError:
                pass
        if "start" not in t:
            t.update(start=M.observed(key, f.as_of - timedelta(days=1)).isoformat(), t_move=M.observed(key, f.as_of).isoformat())
        pct = f.numbers.get("pct", {}).get("value")
        t["direction"] = "down" if (pct is not None and ("fell" in f.headline or "drop" in f.headline or "lowest" in f.headline)) else "up"
    return t


def case_key(t: dict[str, Any]) -> str:
    if t["kind"] == "move":
        return f"move:{asset_key(t['subject'])}:{_utc(t['t_move']).date().isoformat()}:{t['direction']}"
    if t["kind"] == "release":
        return f"release:{t['cal']}:{_utc(t['at']).isoformat()[:16]}"
    if t["kind"] == "crowding":
        return f"crowd:{asset_key(t['subject'])}:{t['day']}:{t['detector']}"
    if t["kind"] == "filing":
        return f"filing:{t['accession']}"[:160]
    if t["kind"] == "cross":
        return f"cross:{t.get('pattern')}:{t.get('window')}:{_utc(t['at']).strftime('%Y%m%d%H')}"
    if t.get("family") == "market" and t["detector"] == "abnormal_move":
        return f"move:{asset_key(t['subject'])}:{t['day']}:{t.get('direction', 'up')}"
    return f"finding:{t['ref']}"[:160]


def question_of(t: dict[str, Any]) -> str:
    if t["kind"] == "move":
        return (f"Why did {t['name']} {'rise' if t['direction'] == 'up' else 'fall'} {abs(t['pct']):.1f}% in {t['hours']} h to "
                f"{_utc(t['t_move']):%Y-%m-%d %H:%M} UTC, and how unusual is it?")[:300]
    if t["kind"] == "release":
        return f"What did {t['title']} ({_utc(t['at']):%Y-%m-%d %H:%M} UTC) change in the markets it moves?"[:300]
    if t["kind"] == "crowding":
        what = {"funding_extreme": "funding at an annualised extreme", "oi_jump": "open interest jumping within a day",
                "volume_spike": "trading volume far above normal"}.get(t["detector"], t["detector"])
        return f"{t['name']}: {what}. Who is crowding in, why now, and what usually follows?"[:300]
    if t["kind"] == "filing":
        return f"{t['name']} filed an {t.get('form', '8-K')} ({', '.join(sorted(t.get('items') or {}))}): what changed, and did the stock react?"[:300]
    if t["kind"] == "cross":
        return f"{t.get('title') or 'A move across markets'}: one cause, or several?"[:300]
    if t.get("family") == "market":
        return f"Why: {t['headline']}?"[:300]
    return f"Is it true, how unusual is it, and what does it connect to: {t['headline']}?"[:300]


def hypotheses_for(t: dict[str, Any]) -> list[dict[str, Any]]:
    cls = t.get("cls", "macro")
    if t["kind"] == "release":
        return [{"n": 1, "text": "the release moved its markets that day", "status": "open", "evidence": []}]
    if t["kind"] in ("crowding", "filing", "cross"):
        hs = {"crowding": ["positioning built up before a price move", "a company or protocol event (filing, listing) explains it",
                           "it is unusual against the market's own history", "no confirmed catalyst"],
              "filing": ["the filing is material (a deal, a result, a change at the top)", "the stock moved after the filing was accepted",
                         "it is unusual against the company's own history"],
              "cross": ["a scheduled official release just before the move", "a cross-market move (the whole class moved)", "no confirmed catalyst"]}[t["kind"]]
        return [{"n": i + 1, "text": h, "status": "open", "evidence": []} for i, h in enumerate(hs)]
    if t.get("family") not in ("market", None) and t["kind"] != "move":
        return [{"n": 1, "text": "the figure is what the primary source reports", "status": "open", "evidence": []},
                {"n": 2, "text": "it is unusual against the series' own history", "status": "open", "evidence": []}]
    hs = ["a scheduled official release just before the move"]
    if cls == "stock":
        hs.insert(0, "a company filing (8-K) just before the move")
    if cls in ("oil", "gas"):
        hs.insert(0, "the EIA weekly report")
    if cls.startswith("fx") or cls == "rates_us":
        hs.insert(0, "a central bank decision")
    hs.append("a cross-market move (the whole class moved)")
    hs.append("no confirmed catalyst")
    return [{"n": i + 1, "text": h, "status": "open", "evidence": []} for i, h in enumerate(hs)]


def open_case(db: Session, trig: dict[str, Any], *, finding: Finding | None = None, origin: str = "detector",
              now: datetime | None = None) -> tuple[InvCase, bool]:
    """Idempotent: the open/known case with this key, or a new one. (case, created)."""
    now = now or datetime.now(timezone.utc)
    key = case_key(trig)
    c = db.scalar(select(InvCase).where(InvCase.key == key))
    if c is not None:
        seen = list((c.trigger or {}).get("seen") or [])
        if len(seen) < 20:
            c.trigger = {**(c.trigger or {}), "seen": seen + [{"at": now.isoformat(), "by": trig.get("detector") or trig["kind"]}]}
            db.commit()
        return c, False
    c = InvCase(key=key, origin=origin, trigger=trig, subject=str(trig.get("subject") or "")[:80], asset_class=str(trig.get("cls") or "macro")[:16],
                question=question_of(trig), status="open", stage="detect",
                stages={"observe": {"at": now.isoformat(), "note": ", ".join(trig.get("sources") or [trig.get("source", "")]) or "collectors"},
                        "detect": {"at": now.isoformat(), "note": trig.get("detector") or trig["kind"]}},
                hypotheses=hypotheses_for(trig), catalyst={}, budget=dict(BUDGET), finding=finding.to_dict() if finding else {}, pending={},
                opened_at=now, next_at=now)
    db.add(c)
    try:
        db.commit()
    except Exception:  # noqa: BLE001 - a concurrent opener won the unique key: that case is the one
        db.rollback()
        c2 = db.scalar(select(InvCase).where(InvCase.key == key))
        if c2 is None:
            raise
        return c2, False
    return c, True


def lane_trigger(inst: Any, *, pct: float, hours: int, t_start: datetime, t_move: datetime, price: float, ref: float, line: float,
                 t_end_ms: int | None = None) -> dict[str, Any]:
    cls = LANE_CLASS_BY_KEY.get(inst.key, LANE_CLASS.get(inst.cls, "macro"))
    return {"kind": "move", "detector": "market_lane", "subject": inst.key, "coin": inst.coin, "name": inst.name, "cls": cls,
            "lane_class": inst.cls, "pct": round(pct, 4), "hours": hours, "start": _iso(t_start), "t_move": _iso(t_move), "price": price, "ref": ref,
            "line": line, "direction": "up" if pct > 0 else "down", "t_end_ms": t_end_ms, "sources": ["hyperliquid"],
            "t_end": datetime.fromtimestamp(t_end_ms / 1000, tz=timezone.utc).isoformat() if t_end_ms else _iso(t_move)}


def release_trigger(ev: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "release", "detector": "calendar", "cal": ev["cal"], "title": ev["title"], "url": ev["url"], "at": _iso(ev["at"]),
            "subject": ev["cal"], "cls": {"fed": "rates_us", "ecb": "fx_eur", "bls": "rates_us", "eia_wpsr": "oil", "eia_wngsr": "gas"}.get(ev["cal"], "macro"),
            "source": ev.get("source", ""), "sources": [TA.CAL_SOURCE.get(ev["cal"], "")]}


# --- the deterministic planner ------------------------------------------------------------------------------------------------------


def _win(t: dict[str, Any]) -> tuple[str, str]:
    start, mv = _utc(t["start"]), _utc(t["t_move"])
    return (start - timedelta(hours=36)).isoformat(), (mv + timedelta(hours=12)).isoformat()


def _cal_steps(cls: str, a: str, b: str) -> list[tuple[str, dict[str, Any]]]:
    cals = {"fx_eur": ["calendar.ecb", "calendar.fed", "calendar.bls"], "fx_usd": ["calendar.fed", "calendar.bls", "calendar.ecb"],
            "rates_us": ["calendar.fed", "calendar.bls", "calendar.treasury"], "oil": ["calendar.eia_petroleum", "calendar.fed"],
            "gas": ["calendar.eia_gas"], "metals": ["calendar.fed", "calendar.bls"], "crypto": ["calendar.fed", "calendar.bls"],
            "stock": ["calendar.fed", "calendar.bls"], "macro": ["calendar.fed", "calendar.bls", "calendar.bea"]}.get(cls, ["calendar.fed", "calendar.bls"])
    return [(c, {"start": a, "end": b}) for c in cals]


def release_day(key: str, at: datetime) -> date:
    """The first daily observation of `key` taken at or after the release (a Fed statement at 14:00 ET is in that day's 15:30 ET yield)."""
    from app.growth.detectors import market as M

    d = at.astimezone(NY).date() - timedelta(days=1)
    for _ in range(8):
        d += timedelta(days=1)
        if d.weekday() < 5 and M.observed(key, d) >= at:
            return d
    return d


RELEASE_SERIES = {"fed": [("fred.series", {"series_id": "DFEDTARU"}), ("calc.move_history", "fred:DGS2"), ("calc.cross_move", "fred:DTWEXBGS")],
                  "ecb": [("ecb.rates", {"rate": "DFR"}), ("calc.move_history", "ecb:EXR.D.USD.EUR.SP00.A"), ("calc.cross_move", "fred:DGS2")],
                  "bls": [("fred.series", {"series_id": "CPIAUCSL"}), ("calc.move_history", "fred:DGS2"), ("calc.cross_move", "fred:DTWEXBGS")],
                  "eia_wpsr": [("calc.move_history", "fred:DCOILWTICO"), ("calc.cross_move", "fred:DCOILBRENTEU"), ("cftc.cot", {"market_code": "067651"})],
                  "eia_wngsr": [("calc.move_history", "fred:DHHNGSP"), ("cftc.cot", {"market_code": "023651"})]}


def _others(keys: Any, main: str) -> list[str]:
    return list(dict.fromkeys(k for k in keys if k != main))[:TA.MAX_RELATED]


def plan(case: InvCase) -> list[tuple[str, dict[str, Any]]]:
    """The deterministic planner: which tools, by anomaly type (an FX move -> ECB/FRED rates + the calendars; energy -> EIA + the calendar;
    a stock -> SEC filings + EDGAR full text + the calendar; crypto -> Market Memory + cross-market + the calendar)."""
    t = case.trigger or {}
    cls = case.asset_class
    out: list[tuple[str, dict[str, Any]]] = []
    if t.get("kind") == "move":
        a, b = _win(t)
        out.append(("calc.window_history", {"coin": t["coin"], "end": _utc(t.get("t_end") or t["t_move"]).isoformat(), "hours": int(t["hours"])}))
        if cls == "stock":
            out += [("sec.filings", {"ticker": t["subject"], "start": t["start"], "end": t["t_move"]}),
                    ("edgar.search", {"query": t["name"], "start": t["start"], "end": t["t_move"]})]
        rel = RELATED.get(t["subject"], "xyz:SP500" if cls == "stock" else "BTC")
        out.append(("market_memory.candles", {"coin": rel, "interval": "1h", "start": t["start"], "end": t["t_move"]}))
        coins = _others([*(t.get("peers") or []), *RELATED_COINS.get(cls, RELATED_COINS["macro"])], t["coin"])
        out.append(("calc.related_windows", {"coin": t["coin"], "end": _utc(t.get("t_end") or t["t_move"]).isoformat(), "hours": int(t["hours"]),
                                             "related": ",".join(coins)}))
        if cls == "oil":
            out.append(("fred.series", {"series_id": "DCOILWTICO"}))
        if cls.startswith("fx"):
            out.append(("ecb.fx", {"currency": "USD"}) if t["subject"] == "EURUSD" else ("fred.series", {"series_id": "DTWEXBGS"}))
        if cls == "metals":
            out.append(("fred.series", {"series_id": "DTWEXBGS"}))
        out += _cal_steps(cls, a, b)
        if t["subject"] in COT:
            out.append(("cftc.cot", {"market_code": COT[t["subject"]]}))
        return out
    if t.get("kind") == "crowding":
        at = _utc(t["at"])
        a, b = (at - timedelta(hours=48)).isoformat(), at.isoformat()
        out.append(("calc.window_history", {"coin": t["coin"], "end": (at.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)).isoformat(),
                                            "hours": 24}))
        out.append(("market_memory.candles", {"coin": t["coin"], "interval": "1h", "start": a, "end": b}))
        if cls == "stock":
            out += [("sec.filings", {"ticker": t["subject"], "start": (at - timedelta(days=3)).isoformat(), "end": b})]
        out.append(("market_memory.candles", {"coin": RELATED.get(t["subject"], "BTC" if cls == "crypto" else "xyz:SP500"), "interval": "1h", "start": a, "end": b}))
        out += _cal_steps(cls, a, b)
        return out
    if t.get("kind") == "filing":
        at = _utc(t["at"])
        if t.get("ticker"):
            out.append(("sec.filings", {"ticker": t["ticker"], "start": (at - timedelta(days=1)).isoformat(), "end": (at + timedelta(hours=1)).isoformat()}))
            out.append(("market_memory.candles", {"coin": f"xyz:{t['ticker']}", "interval": "1h", "start": (at - timedelta(hours=24)).isoformat(),
                                                  "end": (at + timedelta(hours=12)).isoformat()}))
            out.append(("sec.companyfacts", {"ticker": t["ticker"], "concept": "Revenues"}))
        out.append(("edgar.search", {"query": str(t.get("name") or "")[:60], "start": (at - timedelta(days=14)).isoformat(), "end": at.isoformat()}))
        return out
    if t.get("kind") == "cross":
        at = _utc(t["at"])
        hours = 1 if t.get("window") == "1h" else 24
        a, b = (at - timedelta(hours=hours + 12)).isoformat(), at.isoformat()
        from app.newsdesk import marketlane as ml

        for x in (t.get("assets") or [])[:4]:
            inst = ml.INSTRUMENTS.get(x.get("asset"))
            if inst is not None:
                out.append(("market_memory.candles", {"coin": inst.coin, "interval": "1h", "start": a, "end": b}))
        out += _cal_steps("macro", (at - timedelta(hours=hours + 12)).isoformat(), b)
        return out
    if t.get("kind") == "release":
        at = _utc(t["at"])
        for tool, arg in RELEASE_SERIES.get(t["cal"], []):
            if isinstance(arg, str):
                out.append((tool, {"series": arg, "day": release_day(arg, at).isoformat()}))
            else:
                out.append((tool, arg))
        main = next((a for tl, a in RELEASE_SERIES.get(t["cal"], []) if tl == "calc.move_history" and isinstance(a, str)), None)
        if main:
            out.append(("calc.related_moves", {"series": main, "day": release_day(main, at).isoformat(), "at": at.isoformat(),
                                               "related": ",".join(_others(RELATED_SERIES.get(cls, RELATED_SERIES["macro"]), main))}))
        return out
    # a discovery Finding
    det, subj = t.get("detector", ""), t.get("subject", "")
    series = list(t.get("series") or [])
    day = t.get("day")
    if t.get("family") == "market":
        key = series[0] if series else subj
        if key.startswith(("fred:", "ecb:", "px:")):
            out.append(("calc.move_history", {"series": key, "day": day}))
            out.append(("calc.related_moves", {"series": key, "day": day,
                                               "related": ",".join(_others(RELATED_SERIES.get(cls, RELATED_SERIES["macro"]), key))}))
        if key.startswith("ecb:EXR"):
            out.append(("ecb.rates", {"rate": "DFR"}))
            out.append(("calc.cross_move", {"series": "fred:DEXUSEU", "day": day}))
        if cls in ("oil", "gas"):
            out.append(("calc.cross_move", {"series": "fred:DCOILBRENTEU" if cls == "oil" else "fred:DCOILWTICO", "day": day}))
        if cls in ("fx_usd", "rates_us"):
            out.append(("calc.cross_move", {"series": "fred:DGS2" if "DGS2" not in key else "fred:DTWEXBGS", "day": day}))
        if "start" in t:
            a, b = (_utc(t["start"]) - timedelta(hours=12)).isoformat(), (_utc(t["t_move"]) + timedelta(hours=12)).isoformat()
            out += _cal_steps(cls, a, b)
        return out
    # series / Hyperliquid / filings findings: re-read the primary source and one related series
    for key in series[:2]:
        if key.startswith("fred:"):
            out.append(("fred.series", {"series_id": key[5:], "end": day}))
        elif key.startswith("ecb:"):
            sid = key[4:]
            cur = next((c for c, v in TA.ECB_FX.items() if v == sid), None)
            out.append(("ecb.fx", {"currency": cur, "end": day}) if cur else ("ecb.rates", {"rate": next((r for r, v in TA.ECB_RATES.items() if v == sid), "DFR"), "end": day}))
        elif key.startswith("bls:"):
            out.append(("bls.series", {"series_id": key[4:]}))
        elif key.startswith("cot:"):
            out.append(("cftc.cot", {"market_code": key.split(":")[1]}))
        elif key.startswith("px:"):
            from app.growth.collectors import XYZ_COIN

            coin = XYZ_COIN.get(key[3:].removesuffix(":close"), key[3:].removesuffix(":close"))
            out.append(("market_memory.candles", {"coin": coin, "interval": "1d", "start": f"{(date.fromisoformat(day) - timedelta(days=30)).isoformat()}T00:00:00+00:00",
                                                  "end": f"{day}T23:59:00+00:00"}))
        elif key == "tsy:debt":
            out.append(("treasury.debt", {"end": day}))
    if det in INSTITUTIONAL and not any(k.startswith("cot:") for k in series):
        tick = subj.split(":")[-1] if subj else ""
        if tick.isalpha() and tick.isupper():
            out.append(("sec.companyfacts", {"ticker": tick, "concept": "NetIncomeLoss"}))
    if det in ("cpi_component", "price_yoy_record", "work_minutes", "price_rank", "real_price"):
        out.append(("fred.series", {"series_id": "CPIAUCSL", "end": day}))
    if not out:
        out.append(("calendar.fed", {"start": f"{(date.fromisoformat(day) - timedelta(days=7)).isoformat()}T00:00:00+00:00", "end": f"{day}T23:59:00+00:00"}))
    return out


def _sig(tool: str, args: dict[str, Any]) -> str:
    return tool + json.dumps(args, sort_keys=True)


def next_deterministic(case: InvCase, done: set[str]) -> dict[str, Any]:
    for tool, args in plan(case):
        if _sig(tool, args) not in done:
            return {"action": "call", "tool": tool, "args": args, "why": "planned for this anomaly type"}
    return {"action": "conclude", "catalyst_evidence": None, "hypotheses": [], "confidence": "", "summary": ""}


# --- evidence (INVESTIGATE / CONNECT) ----------------------------------------------------------------------------------------------


def _relevant(cls: str, ev: dict[str, Any]) -> bool:
    if ev.get("kind") in ("ecb", "fed", "eia_wpsr", "eia_wngsr", "sec", "efts"):
        if ev.get("kind") == "ecb" and not (cls.startswith("fx") or cls in ("rates_us", "macro")):
            return False
        if ev.get("kind") in ("eia_wpsr",) and cls != "oil":
            return False
        if ev.get("kind") in ("eia_wngsr",) and cls != "gas":
            return False
        return True
    return bool(re.search(CAT.RELEVANT.get(cls, CAT.MAJOR_RELEASES), str(ev.get("title") or ""), re.I))


def evidence_from(db: Session, case: InvCase, step: InvStep, res: dict[str, Any], now: datetime) -> list[InvEvidence]:
    """Turn one tool result into evidence rows. A release/filing is a catalyst CANDIDATE only when it is a primary source, relevant to the
    asset class, and came BEFORE the move (catalyst.before_move); after the move it is context ("came after"). Numbers keep their recipes."""
    out: list[InvEvidence] = []
    t = case.trigger or {}
    data = res.get("data") or {}
    sk = res.get("source_key") or ""
    lic = res.get("licence_class") or ""
    fetched = _utc(res.get("fetched_at") or now)
    for e in data.get("events") or []:
        at = _utc(e["at"])
        role, why = "context", ""
        if "start" in t and "t_move" in t:
            if CAT.before_move(at, _utc(t["start"]), _utc(t["t_move"])) and _relevant(case.asset_class, e):
                role = "catalyst"
            elif at > _utc(t["t_move"]):
                why = "released after the move"
            elif at <= _utc(t["start"]):
                why = "released before the window"
            else:
                why = "not a release that moves this asset class"
        host = re.sub(r"^https?://", "", str(e.get("url") or "")).split("/")[0].lower()
        if role == "catalyst" and not any(host == d or host.endswith("." + d) for d in CAT.PRIMARY_DOMAINS):
            role, why = "lead", "not a primary-source URL"
        if role == "catalyst" and e.get("kind") == "efts":  # a full-text hit can be ANY company's filing that mentions the name (seen
            role, why = "lead", "full-text mention, not the company's own filing"  # 2026-12-17: Nvidia <- QTREX 6-K): the company's own come from sec.filings
        out.append(InvEvidence(case_id=case.id, step_id=step.id, kind="filing" if e.get("kind") in ("sec", "efts") else "release", role=role,
                               claim=f"{e.get('title')}"[:400], source_key=TA.CAL_SOURCE.get(e.get("kind", ""), sk), url=str(e.get("url") or "")[:600],
                               at=at, fetched_at=fetched, recipe={"event": e}, why=why[:300], licence_class=lic))
    reads = [(data, sk, lic)] + [(r, r.get("source") or "", r.get("licence_class") or "") for r in data.get("related") or []]
    for data, sk, lic, name, num in [(d, s, lc, nm, v) for d, s, lc in reads for nm, v in (d.get("numbers") or {}).items()]:
        if num.get("value") is None:
            continue
        label = {"last": "latest value", "change_pct": "change", "pct": "move", "level": "level", "z": "size against 90 days", "share":
                 "share of days with a bigger move", "price": "price", "bp": "change in basis points",
                 "same": "share of recent windows moving the same way"}.get(name, name)
        what = data.get("series") or data.get("coin") or step.tool
        out.append(InvEvidence(case_id=case.id, step_id=step.id, kind="number", role="supports" if step.tool.startswith("calc.") else "context",
                               claim=f"{what}: {label} = {num['value']:.6g}"[:400], source_key=data.get("source") or sk, url=str(res.get("url") or "")[:600],
                               at=None, fetched_at=fetched, value=float(num["value"]), recipe=num.get("recipe") or {}, licence_class=lic,
                               why=TA.ev_why(step.tool, name, data.get("stats"))))
    for e in out:
        db.add(e)
    db.flush()
    return out


def _summary(tool: str, res: dict[str, Any]) -> str:
    if not res.get("ok"):
        return f"failed: {res.get('error')}"[:500]
    d = res.get("data") or {}
    if "events" in d:
        evs = d["events"]
        return (f"{len(evs)} releases/filings" + (f"; latest: {evs[-1]['title']} at {evs[-1]['at']}" if evs else ""))[:500]
    if "related" in d:
        return connections_note([(r["series"], r["stats"]["rel"]) for r in d["related"]])[:500]
    if "stats" in d:
        st = d["stats"]
        return ("move {:+.2f}%".format(st["pct"]) + (f", z {st['z']:.1f}" if st.get("z") else "") + (f", last as big {st['since']}" if st.get("since") else ", biggest in the history read")
                + (f", {st['share']:.2f}% of days bigger" if st.get("share") is not None else ""))[:500]
    if "points" in d:
        return f"{res.get('rows_count')} observations; last {d.get('last')}"[:500]
    if "candles" in d:
        nums = d.get("numbers") or {}
        return f"{len(d['candles'])} candles" + (f"; change {nums['change_pct']['value']:+.2f}%" if "change_pct" in nums else "")
    return f"{res.get('rows_count')} rows"


def compact(res: dict[str, Any]) -> dict[str, Any]:
    d = dict(res.get("data") or {})
    for k in ("points", "candles"):
        if k in d:
            d[k] = d[k][:2] + (["..."] if len(d[k]) > 4 else []) + d[k][-2:]
    if "events" in d:
        d["events"] = d["events"][-8:]
    return {k: v for k, v in {**res, "data": d}.items() if k != "recipe"}


# --- the loop ----------------------------------------------------------------------------------------------------------------------


Thinker = Callable[[dict[str, Any]], dict[str, Any] | None]  # payload -> raw model output, or None (no model: deterministic)


def _stage(case: InvCase, stage: str, note: str, now: datetime) -> None:
    st = dict(case.stages or {})
    st[stage] = {"at": now.isoformat(), "note": note[:300]}
    case.stages = st
    if STAGES.index(stage) >= STAGES.index(case.stage if case.stage in STAGES else "observe"):
        case.stage = stage


def _steps(db: Session, case: InvCase) -> list[InvStep]:
    return list(db.scalars(select(InvStep).where(InvStep.case_id == case.id).order_by(InvStep.n)))


def _evidence(db: Session, case: InvCase) -> list[InvEvidence]:
    return list(db.scalars(select(InvEvidence).where(InvEvidence.case_id == case.id).order_by(InvEvidence.id)))


def _add_step(db: Session, case: InvCase, n_: int, kind: str, actor: str, *, tool: str = "", args: dict[str, Any] | None = None, ok: bool = True,
              summary: str = "", result: dict[str, Any] | None = None, ms: int = 0, tokens: int = 0, error: str | None = None) -> InvStep:
    s = InvStep(case_id=case.id, n=n_, at=datetime.now(timezone.utc), kind=kind, actor=actor[:40], tool=tool, args=args or {}, ok=ok,
                summary=summary[:500], result=result or {}, ms=ms, tokens=tokens, error=error)
    db.add(s)
    db.flush()
    return s


AI_SCOPES = ("events", "all", "off")


def ai_skip_reason(case: InvCase, settings: Any = None) -> str:
    """"" when a model may plan this case, else why not (settings.intel_ai_scope, default "events"). The owner's rule (2026-12-18):
    deterministic detection and verification; the model investigates high-value EVENTS (a release, a market move: a "why?" with evidence
    to gather) and adds evidence; a statistic from a primary source is written from that source alone."""
    scope = str(getattr(settings, "intel_ai_scope", None) or "events")
    if scope not in AI_SCOPES:
        scope = "events"
    if scope == "all":
        return ""
    if scope == "off":
        return "AI planning is off (intel_ai_scope=off)"
    t = case.trigger or {}
    if t.get("kind") in ("release", "move") or t.get("family") == "market":
        return ""
    return "a statistic from its primary source: nothing to investigate beyond the deterministic checks"


def run_case(db: Session, case: InvCase, *, ctx: TA.Ctx, thinker: Thinker | None = None, model: str = "", fresh: Any = None,
             settings: Any = None, now: datetime | None = None, tools: Any = None, polish: Callable[[str, str], str | None] | None = None) -> InvCase:
    """Advance one case until it concludes, waits for a worker, or runs out of budget. Resumes from its last step."""
    now = now or datetime.now(timezone.utc)
    tools = tools or TA.backend()
    if case.status in ("concluded", "verified", "rejected", "stale"):
        return case
    if case.status == "open":
        case.status = "investigating"
    budget = TA.Budget.of(case.budget, **BUDGET)
    try:
        specs = tools.list_tools(use="investigate", settings=settings)
    except TypeError:
        specs = tools.list_tools(use="investigate")
    steps = _steps(db, case)
    n_ = (steps[-1].n if steps else 0)
    skip = ai_skip_reason(case, settings) if thinker is not None else ""
    if skip:
        thinker = None
        if not any(s.kind == "rule" and s.actor == "policy" for s in steps):
            n_ += 1
            _add_step(db, case, n_, "rule", "policy", summary=f"deterministic only: {skip}"[:500])
    done = {_sig(s.tool, s.args) for s in steps if s.kind == "tool"}
    llm_failures = sum(1 for s in steps if s.kind == "think" and not s.ok)
    planner_used = set(filter(None, (case.planner or "").split("+")))
    while True:
        why = budget.left()
        if why:
            _add_step(db, case, n_ + 1, "rule", "budget", summary=f"stopped: {why}")
            n_ += 1
            action = {"action": "conclude", "catalyst_evidence": None, "hypotheses": [], "confidence": "low", "summary": ""}
            break
        budget.steps += 1
        action = None
        if thinker is not None and llm_failures < 2:
            ev = _evidence(db, case)
            pay = TH.payload({"id": case.id, "question": case.question, "trigger": case.trigger, "asset_class": case.asset_class,
                              "hypotheses": case.hypotheses},
                             [{"kind": s.kind, "tool": s.tool, "args": s.args, "ok": s.ok, "summary": s.summary} for s in _steps(db, case)],
                             [{"id": e.id, "role": e.role, "claim": e.claim, "source_key": e.source_key, "at": _iso(e.at)} for e in ev], specs)
            t0 = time.monotonic()
            try:
                raw = thinker(pay)
            except Exception as e:  # noqa: BLE001 - a worker error: this step falls back
                raw, err = None, f"{type(e).__name__}: {e}"
            else:
                err = ""
            ms = int((time.monotonic() - t0) * 1000)
            if raw == "pending":
                case.pending = {**(case.pending or {}), "since": now.isoformat()}
                case.budget = budget.to_dict()
                db.commit()
                return case
            if raw is not None:
                toks = int(raw.pop("_tokens", 0) or 0) if isinstance(raw, dict) else 0
                budget.tokens += toks
                try:
                    action = TH.validate(raw, specs, done=done, candidates={e.id for e in ev if e.role == "catalyst"})
                    action["_by"] = "llm"  # who chose it: recorded on the tool step, whatever the model wrote as its "why"
                    n_ += 1
                    _add_step(db, case, n_, "think", f"llm:{model}", tool=action.get("tool", "conclude") if action["action"] == "call" else "conclude",
                              args=action.get("args") or {}, summary=(action.get("why") or action.get("summary") or "")[:500], ms=ms, tokens=toks,
                              result={"raw": json.dumps(raw, default=str)[:800]})
                    planner_used.add(f"llm:{model}")
                except ValueError as e:
                    llm_failures += 1
                    n_ += 1
                    _add_step(db, case, n_, "think", f"llm:{model}", ok=False, summary=f"refused: {e}"[:500], ms=ms, tokens=toks,
                              result={"raw": json.dumps(raw, default=str)[:800]}, error=str(e)[:300])
                    action = None
            elif err:
                llm_failures += 1
                n_ += 1
                _add_step(db, case, n_, "think", f"llm:{model}", ok=False, summary=f"worker error: {err}"[:500], ms=ms, error=err[:300])
        if action is None:
            action = next_deterministic(case, done)
            planner_used.add("deterministic")
        if action["action"] == "conclude":
            # an LLM conclusion before the planned minimum (a history check and a catalyst search) gets the deterministic plan's remaining
            # steps first: the model may not skip verification-relevant reads
            if any(p.startswith("llm") for p in planner_used):
                missing = [(tl, a) for tl, a in plan(case) if _sig(tl, a) not in done and (tl.startswith("calc.") or tl.startswith("calendar.")
                                                                                             or tl in ("sec.filings",))]
                if missing and budget.tools < budget.tools_max:
                    tl, a = missing[0]
                    action = {"action": "call", "tool": tl, "args": a, "why": "required check before concluding", "_keep": action}
                    planner_used.add("deterministic")
            if action["action"] == "conclude":
                break
        tool, args = action["tool"], action["args"]
        t0 = time.monotonic()
        res = (tools.call_tool(tool, args, budget=budget, ctx=ctx) if getattr(tools, "WANTS_CTX", False)
               else tools.call_tool(tool, args, budget=budget))
        ms = int((time.monotonic() - t0) * 1000)
        budget.tools += 1
        done.add(_sig(tool, args))
        n_ += 1
        st = _add_step(db, case, n_, "tool", "llm" if action.get("_by") == "llm" else "deterministic",
                       tool=tool, args=args, ok=bool(res.get("ok")), summary=_summary(tool, res), result=compact(res), ms=ms, error=res.get("error") or None)
        if res.get("ok"):
            evidence_from(db, case, st, res, now)
        _stage(case, "investigate", f"{budget.tools} tool calls", now)
        if tool.startswith("calc.") or tool in ("market_memory.candles", "cftc.cot", "ecb.fx", "fred.series"):
            _stage(case, "connect", f"{tool}", now)
        db.commit()
    case.planner = "+".join(sorted(planner_used)) or "deterministic"
    case.budget = budget.to_dict()
    conclude(db, case, action, ctx=ctx, fresh=fresh, settings=settings, now=now, polish=polish)
    return case


# --- conclusion, verification, draft ------------------------------------------------------------------------------------------------


def choose_catalyst(case: InvCase, ev: list[InvEvidence], pick: int | None) -> dict[str, Any]:
    t = case.trigger or {}
    cands = [e for e in ev if e.role == "catalyst"]
    if pick is not None:
        chosen = next((e for e in cands if e.id == pick), None)
    else:
        order = {"filing": 0, "release": 1}
        chosen = max(cands, key=lambda e: (-order.get(e.kind, 2), _utc(e.at))) if cands else None
    if t.get("kind") == "release":
        return {"status": "verified", "url": t["url"], "source": t.get("source") or "", "title": t["title"], "at": t["at"], "kind": t["cal"],
                "phrase": CAL_NAMES.get(t["cal"], t["title"]), "evidence_id": None}
    if t.get("kind") != "move" and t.get("family") != "market":
        return {"status": "n/a: the figure is from a primary filing or statistic"}
    if chosen is None:
        leads = [{"title": e.claim, "url": e.url} for e in ev if e.role == "lead"][:5]
        return {"status": "none confirmed", "leads": leads}
    meta = (chosen.recipe or {}).get("event") or {}
    return {"status": "verified", "url": chosen.url, "source": meta.get("source") or chosen.source_key, "title": chosen.claim, "at": _iso(chosen.at),
            "kind": meta.get("kind") or chosen.kind, "phrase": meta.get("phrase") or chosen.claim, "evidence_id": chosen.id}


SEARCH_LABEL = {"sec.filings": "sec", "edgar.search": "efts", **{k: v for k, v in TA.CALENDARS.items()}}


def _searched(steps: list[InvStep]) -> list[str]:
    out: list[str] = []
    for s in steps:
        if s.kind == "tool" and s.ok and s.tool in SEARCH_LABEL:
            lab = CAT.LABEL.get(SEARCH_LABEL[s.tool])
            if lab and lab not in out:
                out.append(lab)
    return out


def _num_by(ev: list[InvEvidence], tool: str, name: str, series: str | None = None) -> InvEvidence | None:
    for e in ev:
        if e.kind != "number" or not e.recipe:
            continue
        meta = TA.ev_meta(e)
        if meta.get("tool") == tool and meta.get("name") == name and (series is None or series in e.claim):
            return e
    return None


def _stats_of(e: InvEvidence) -> dict[str, Any]:
    return TA.ev_meta(e).get("stats") or {}


LEVEL_FMT = {"fred:DGS2": lambda v: f"{v:.2f}%", "fred:DGS10": lambda v: f"{v:.2f}%", "fred:DTWEXBGS": lambda v: f"{v:.2f}",
             "ecb:EXR.D.USD.EUR.SP00.A": lambda v: f"{v:.4f} dollars", "fred:DCOILWTICO": lambda v: f"${v:,.2f} a barrel",
             "fred:DCOILBRENTEU": lambda v: f"${v:,.2f} a barrel", "fred:DHHNGSP": lambda v: f"${v:,.2f}", "fred:DEXUSEU": lambda v: f"{v:.4f} dollars"}
SERIES_NAME = {"fred:DGS2": "the two-year Treasury yield", "fred:DGS10": "the ten-year Treasury yield", "fred:DTWEXBGS": "the Fed's broad dollar index",
               "ecb:EXR.D.USD.EUR.SP00.A": "the euro's ECB reference rate", "fred:DCOILWTICO": "WTI crude", "fred:DCOILBRENTEU": "Brent crude",
               "fred:DHHNGSP": "U.S. natural gas", "fred:DEXUSEU": "the Fed's euro noon rate"}


COIN_NAME = {"BTC": "Bitcoin", "ETH": "Ether", "xyz:SP500": "the S&P 500 perpetual", "xyz:XYZ100": "the Nasdaq-100 perpetual", "xyz:GOLD": "gold",
             "xyz:SILVER": "silver", "xyz:COPPER": "copper", "xyz:CL": "WTI crude", "xyz:BRENTOIL": "Brent crude", "xyz:NATGAS": "natural gas",
             "xyz:EUR": "the euro", "xyz:GBP": "the pound", "xyz:JPY": "the yen",
             "px:BTC:close": "Bitcoin", "px:ETH:close": "Ether", "px:XYZ-GOLD:close": "gold", "px:XYZ-SILVER:close": "silver",
             "px:XYZ-SPX:close": "the S&P 500 perpetual", "px:XYZ-NDX:close": "the Nasdaq-100 perpetual"}


def related_name(key: str) -> str:
    """What a reader calls a series key or a Hyperliquid coin."""
    got = SERIES_NAME.get(key) or COIN_NAME.get(key)
    if got or not key.startswith("xyz:"):
        return got or key
    from app.intel import watch as W
    from app.intel import writer as WR

    return WR.known_names().get(key[4:]) or W.market_of(key)["name"]


def connections(ev: list[InvEvidence]) -> list[dict[str, Any]]:
    """Every related market read over the same window: {key, rel, move (evidence row), same (evidence row or None), w}. The strongest first:
    a divergence from a tight link, then a usual relation that held, then the rest."""
    got: dict[tuple[Any, str], dict[str, Any]] = {}
    for e in ev:
        if e.kind != "number" or not e.recipe:
            continue
        m = TA.ev_meta(e)
        if m.get("tool") not in ("calc.related_moves", "calc.related_windows"):
            continue
        key, st = e.claim.split(": ")[0], m.get("stats") or {}
        c = got.setdefault((e.step_id, key), {"key": key, "rel": st.get("rel") or "unlinked", "w": st.get("w") or "d", "move": None, "same": None})
        c["same" if m.get("name") == "same" else "move"] = e
    order = {"diverged": 0, "together": 1, "opposite": 1}
    return sorted((c for c in got.values() if c["move"] is not None),
                  key=lambda c: (order.get(c["rel"], 2), -abs((c["same"].value if c["same"] is not None else 50) - 50)))


def connections_note(pairs: list[tuple[str, str]]) -> str:
    return "; ".join(f"{related_name(k)}: {REL_WORDS.get(r, r)}" for k, r in pairs)


def connection_sentence(ev: list[InvEvidence], nums: dict[str, Any], words: dict[str, str]) -> tuple[str, str]:
    """(one sentence on the strongest measured relation, its source key) or ("", ""): what the other market did over the same window and how
    often the two move the same way. Never why."""
    c = next((c for c in connections(ev) if c["rel"] in ("diverged", "together", "opposite") and c["same"] is not None), None)
    if c is None:
        return "", ""
    from app.intel import writer as WR

    e, s = c["move"], c["same"]
    name = TA.ev_meta(e).get("name") or "pct"
    txt = WR._written("bp", abs(e.value), "").lstrip("+") if name == "bp" else fmt.pct(abs(e.value), signed=False)
    nums["cpct"] = {**FC.checked(n(e.value, txt, "the related market's change over the same window"), e.recipe), "relation": c["rel"], "source": e.source_key}
    nums["csame"] = {**FC.checked(n(s.value, f"{s.value:.0f}%", "share of recent windows in which the two moved the same way"), s.recipe), "source": s.source_key}
    nm = related_name(c["key"])
    words["cname"] = nm[:1].upper() + nm[1:]
    span, hist = ("over the same hours", "recent windows of that length") if c["w"] == "h" else ("the same day", "recent shared trading days")
    verb = "rose" if e.value > 0 else "fell"
    link = "though the two moved" if c["rel"] == "diverged" else "and the two moved"
    return f" {{cname}} {verb} {{cpct}} {span}, {link} the same way on {{csame}} of {hist}.".replace("on {csame} of recent windows", "in {csame} of recent windows"), e.source_key


def _strip_tail(t: str) -> str:
    for rx in (r" It came after \{cat\} on \{cat_day\}\.$", r" No confirmed catalyst for the move: we checked the \{checked\}\.$",
               r" No confirmed catalyst for the move\.$"):
        t = re.sub(rx, "", t)
    return t


def _history_sentence(e_share: InvEvidence | None, e_pct: InvEvidence | None, numbers: dict[str, Any], words: dict[str, str]) -> str:
    """'Only 1.3% of days in the past ten years saw a bigger move.' (recipe: move_share) or the 'since' label (from the same fresh read)."""
    if e_share is not None and e_share.value is not None and 0.05 <= e_share.value <= 10:
        numbers["share"] = FC.checked(n(e_share.value, fmt.pct(e_share.value, signed=False, dp=1 if e_share.value >= 0.95 else 2), "share of days in ten years with a bigger move"), e_share.recipe)
        return " Only {share} of days in the past ten years saw a bigger one-day move."
    st = _stats_of(e_pct) if e_pct is not None else {}
    try:
        gap = (date.fromisoformat(str((e_pct.recipe.get("args") or [{}])[0].get("date") or "")) - date.fromisoformat(st["since"])).days if st.get("since") else 0
    except (ValueError, AttributeError):
        gap = 0
    if st.get("since") and gap >= 60:
        since = date.fromisoformat(st["since"])
        numbers["hsince"] = n(0, fmt.day(since) if gap < 400 else fmt.month_year(since), "the last day with a move at least as big the same way")
        return " The biggest one-day move that way since {hsince}."
    return ""


def build_finding(db: Session, case: InvCase, ev: list[InvEvidence], cat: dict[str, Any]) -> tuple[Finding | None, str]:
    """CREATE: the draft's Finding, every number taken from evidence with its recipe (the template writer: locked numbers)."""
    from app.growth.detectors import market as M

    t = case.trigger or {}
    if t.get("kind") == "move":
        return _lane_finding(case, ev, cat)
    if t.get("kind") == "release":
        return _release_finding(case, ev, cat)
    if t.get("kind") in ("crowding", "filing", "cross"):
        return None, f"awaiting the evidence writer ({t['kind']})"
    if not case.finding:
        return None, "no finding"
    f = Finding.from_dict(case.finding)
    tpls = [_strip_tail(x) for x in f.templates]
    nums, words = dict(f.numbers), dict(f.words)
    comps = list(f.comparatives)
    if t.get("family") == "market":
        e_share = _num_by(ev, "calc.move_history", "share")
        e_pct = _num_by(ev, "calc.move_history", "pct")
        hist = _history_sentence(e_share, e_pct, nums, words)
        cross = ""
        e_x = _num_by(ev, "calc.cross_move", "pct")
        if e_x is not None:
            xs = _stats_of(e_x)
            skey = e_x.claim.split(":")[0] + ":" + e_x.claim.split(":")[1] if e_x.claim.count(":") >= 2 else ""
            p_main = _stats_of(e_pct).get("prev_day") if e_pct is not None else None
            if skey in SERIES_NAME and abs(e_x.value or 0) >= 0.05 and xs and (p_main is None or xs.get("prev_day") == p_main):
                nums["xpct"] = FC.checked(n(e_x.value, fmt.pct(abs(e_x.value), signed=False), "the related market's change that day"), e_x.recipe)
                words["xname"] = SERIES_NAME[skey][0].upper() + SERIES_NAME[skey][1:]
                cross = " {xname} " + ("rose" if e_x.value > 0 else "fell") + " {xpct} the same day."
        conn, csrc = connection_sentence(ev, nums, words)
        more = [src.canonical(s) for s in ([e_x.source_key] if cross and e_x is not None else []) + ([csrc] if conn else []) if s]
        tpls2, nums, words = M.with_catalyst(([x + hist + conn for x in tpls] + [x + conn for x in tpls] if conn else []) + [x + hist + cross for x in tpls]
                                             + [x + hist for x in tpls] + list(tpls), nums, words, cat)
        if "biggest" not in comps:
            comps.append("biggest")
        comps += ["only"]
        f = dataclasses.replace(f, templates=tpls2, numbers=nums, words=words, catalyst=cat, comparatives=comps,
                                sources=list(dict.fromkeys([*f.sources, *more])))
        return f, ""
    return dataclasses.replace(f, templates=tpls or f.templates), ""


def _lane_finding(case: InvCase, ev: list[InvEvidence], cat: dict[str, Any]) -> tuple[Finding | None, str]:
    from app.growth.detectors import market as M

    t = case.trigger
    e_pct = _num_by(ev, "calc.window_history", "pct")
    e_px = _num_by(ev, "calc.window_history", "price")
    if e_pct is None or e_px is None:
        return None, "the window move could not be re-read from Hyperliquid"
    st = _stats_of(e_pct)
    up = (e_pct.value or 0) > 0
    end = _utc(t["t_move"])
    hrs = int(t["hours"])
    dec = 0 if t["subject"] == "BTC" else 4 if t["subject"] in ("EURUSD", "GBPUSD", "XRP") else 2
    nums: dict[str, Any] = {
        "pct": FC.checked(n(e_pct.value, fmt.pct(abs(e_pct.value), signed=False), f"change over {hrs} hourly candles"), e_pct.recipe),
        "px": FC.checked(n(e_px.value, f"${e_px.value:,.{dec}f}" if t["subject"] not in ("EURUSD", "GBPUSD", "USDJPY") else f"{e_px.value:,.{dec}f}",
                           "hourly close"), e_px.recipe),
        "hrs": FC.checked(n(hrs, str(hrs), "hours"), FC.const(hrs)),
        "tm": FC.checked(n(end.hour + end.minute / 60, f"{end:%H:%M} UTC", "end of the window"), FC.const(end.hour + end.minute / 60)),
        "at": n(0, fmt.day(end.date()), "day of the move"),
    }
    words = {"name": t["name"], "dirw": "rose" if up else "fell"}
    perp = "Hyperliquid's " + t["name"] + " perpetual"
    words["perp"] = perp
    span = "an hour" if hrs == 1 else "{hrs} hours"
    if t.get("window") == "day" or hrs > 24:
        span = "since the previous U.S. close"
    for i, dg in enumerate(re.findall(r"\d+", t["name"])):  # "S&P 500": the name's own figures are allowed, as constants
        nums[f"nm{i}"] = FC.checked(n(float(dg), dg, "part of the market's name"), FC.const(float(dg)))
    base = "{perp} " + words["dirw"] + " {pct} " + ("" if span.startswith("since") else "in ") + span + " to {px} by {tm} on {at}."
    hist = ""
    if span.startswith("since"):
        pass
    elif st.get("since") and (end - _utc(st["since"])).days >= 30:
        nums["hsince"] = n(0, fmt.day(_utc(st["since"]).date()), "last time the same window moved at least as much the same way")
        nums["hfrom"] = n(0, fmt.month_year(_utc(st["history_from"]).date()), "the hourly history read starts")
        hist = " Its biggest " + ("one-hour" if hrs == 1 else "{hrs}-hour") + " " + ("rise" if up else "fall") + " since {hsince}."
    elif st.get("history_from") and not st.get("since"):
        nums["hfrom"] = n(0, fmt.month_year(_utc(st["history_from"]).date()), "the hourly history read starts")
        hist = " Its biggest " + ("one-hour" if hrs == 1 else "{hrs}-hour") + " " + ("rise" if up else "fall") + " in Hyperliquid's hourly data since {hfrom}."
    cross = ""
    e_x = _num_by(ev, "market_memory.candles", "change_pct")
    if e_x is not None and e_x.value is not None:
        coin = e_x.claim.split(":")[0] if not e_x.claim.startswith("xyz") else ":".join(e_x.claim.split(":")[:2])
        rel_name = {"BTC": "Bitcoin", "ETH": "Ether", "xyz:SP500": "the S&P 500 perpetual", "xyz:GOLD": "gold", "xyz:SILVER": "silver",
                    "xyz:CL": "WTI crude", "xyz:BRENTOIL": "Brent crude", "xyz:EUR": "the euro", "xyz:GBP": "the pound"}.get(coin)
        if rel_name and abs(e_x.value) >= 0.05:
            nums["xpct"] = FC.checked(n(e_x.value, fmt.pct(abs(e_x.value), signed=False), "related market over the same hours"), e_x.recipe)
            words["xname"] = rel_name[0].upper() + rel_name[1:]
            cross = " {xname} " + ("rose" if e_x.value > 0 else "fell") + " {xpct} over the same hours."
    conn, _ = connection_sentence(ev, nums, words)
    tail_tpls, nums, words = M.with_catalyst(([base + hist + conn, base + conn] if conn else []) + [base + hist, base + hist + cross, base], nums, words, cat)
    day1 = end.date()
    f = Finding(key=f"lane:{case.key}", format="extremes", detector="market_lane", subject=t["subject"], headline=question_of(t)[:200],
                numbers=nums, words=words, templates=tail_tpls, window=f"{t['start']}..{t['t_move']}", series=[f"hl1h:{t['coin']}"],
                sources=["hyperliquid"], as_of=day1, calculation=f"{t['coin']} hourly closes: {hrs} candles to {end.isoformat()} = {e_pct.value:.3f}%",
                rarity=min(1.0, 0.4 + abs(t["pct"]) / max(t.get("line") or 1, 0.1) / 6), comparatives=["biggest"], catalyst=cat,
                coverage=["Hyperliquid"], notes=["family:market"],
                chart=chart("series_with_marker", t["name"], "Unusual move", [{"name": t["name"], "points": [], "role": "highlight", "label": ""}],
                            annotations=[], sources=["hyperliquid"], as_of=day1, hero="pct", hero_role="highlight", headline="in {hrs} hours",
                            dek=perp + ", hourly", y_format="num", as_of_label=f"to {end:%H:%M} UTC, {fmt.day(day1)}", options={"end_labels": False}))
    return f, ""


def _leaf_day(leaf: Any, key: str) -> date | None:
    """The day of `key` that one recipe leaf reads (fred/obs/tsy/hl, whatever the prefix: FC.recipe_for is the one mapping), else None."""
    if not isinstance(leaf, dict) or "date" not in leaf or "args" in leaf:
        return None
    try:
        d = date.fromisoformat(str(leaf["date"])[:10])
    except ValueError:
        return None
    return d if FC.recipe_for(key, d) == leaf else None


def _obs_dates(e: InvEvidence) -> tuple[date, date] | None:
    """(day, previous day) of a move read: the two observations its % change is computed from (recipe pct(read day, read prev))."""
    r = e.recipe or {}
    args = r.get("args") or []
    key = ":".join(e.claim.split(":")[:2])
    if r.get("op") != "pct" or len(args) != 2:
        return None
    d1, d0 = _leaf_day(args[0], key), _leaf_day(args[1], key)
    return (d1, d0) if d1 and d0 else None


def spans_release(e_pct: InvEvidence, at: datetime) -> str:
    """"" when the move read starts on an observation taken BEFORE the release and ends on one taken at or after it, so "after the
    release, X moved" is true in time; else why not. An ECB reference rate is set at 14:10 CET, so the rate of the day of a 14:15 CET
    decision is NOT after it (case 69, 2026-12-18 AI shadow run: "rose 0.1% after the ECB decision" from a fix taken before it)."""
    from app.growth.detectors import market as M

    days = _obs_dates(e_pct)
    if days is None:
        return "the move read does not say which two observations it compares"
    key = ":".join(e_pct.claim.split(":")[:2])
    end, start = (M.observed(key, d) for d in days)
    if end < at:
        return f"{key} on {days[0]} was observed at {end:%Y-%m-%d %H:%M} UTC, before the release at {at:%Y-%m-%d %H:%M} UTC"
    if start >= at:
        return f"{key} on {days[1]} was already observed after the release: the move does not span it"
    return ""


def _obs_in(recipe: Any, key: str) -> list[date]:
    """Every day of `key` a figure's recipe reads (walks nested ops)."""
    out: list[date] = []
    if isinstance(recipe, dict):
        d = _leaf_day(recipe, key)
        if d:
            out.append(d)
        for a in recipe.get("args") or []:
            out += _obs_in(a, key)
    return out


def release_window_problem(f: Finding) -> str:
    """The verifier's own temporal check of a release-reaction draft, from the draft's figures alone (not from how the writer chose
    them): the reaction figure ("chg") must compare an observation taken before the release with one taken at or after it."""
    from app.growth.detectors import market as M

    if f.detector != "release_reaction":
        return ""
    try:
        at = _utc(f.window)
    except (TypeError, ValueError):
        return "release draft without the release time"
    key = (f.series or [""])[0]
    days = sorted(set(_obs_in((f.numbers.get("chg") or {}).get("check"), key)))
    if len(days) < 2:
        return f"the reaction figure does not compare two observations of {key}"
    if M.observed(key, days[-1]) < at:
        return f"temporal: {key} on {days[-1]} was observed before the release ({f.window})"
    if M.observed(key, days[0]) >= at:
        return f"temporal: {key} on {days[0]} was observed after the release, so the move does not span it"
    return ""


def _move_read(ev: list[InvEvidence], name: str, key: str, day: date) -> InvEvidence | None:
    """The calc.move_history read `name` (level, share, z...) of `key` on `day`: the same read as the move, never another day's."""
    for e in ev:
        if e.kind != "number" or not e.recipe:
            continue
        meta = TA.ev_meta(e)
        r = e.recipe or {}
        same = _leaf_day(r, key) == day or (r.get("key") == key and str(r.get("date")) == str(day))
        if meta.get("tool") == "calc.move_history" and meta.get("name") == name and same:
            return e
    return None


def _release_move(ev: list[InvEvidence], at: datetime) -> tuple[InvEvidence | None, InvEvidence | None, str]:
    """The move read (pct) and its level that span the release, from every calc.move_history read of the case (a planner may have
    read the wrong day; the right one may be there too). Returns (pct, level, "") or (None, None, why not)."""
    why = "no market reaction data after the release yet"
    for e in ev:
        if e.kind != "number" or not e.recipe:
            continue
        meta = TA.ev_meta(e)
        if meta.get("tool") != "calc.move_history" or meta.get("name") != "pct":
            continue
        bad = spans_release(e, at)
        if bad:
            why = bad
            continue
        day = _obs_dates(e)[0]  # type: ignore[index]  # spans_release checked it
        key = ":".join(e.claim.split(":")[:2])
        lvl = _move_read(ev, "level", key, day)
        if lvl is not None:
            return e, lvl, ""
        why = f"no level read for {key} on {day}"
    return None, None, why


def _release_finding(case: InvCase, ev: list[InvEvidence], cat: dict[str, Any]) -> tuple[Finding | None, str]:
    from app.growth.detectors import market as M

    t = case.trigger
    # TEMPORAL_EVIDENCE_V1: only a move that spans the release may be written as "after the release"
    e_pct, e_lvl, why = _release_move(ev, _utc(t["at"]))
    if e_pct is None or e_lvl is None:
        return None, why
    key = e_pct.claim.split(":")[0] + ":" + e_pct.claim.split(":")[1]
    st = _stats_of(e_pct)
    name = SERIES_NAME.get(key, key)
    lf = LEVEL_FMT.get(key, lambda v: f"{v:,.2f}")
    nums: dict[str, Any] = {"rday": n(0, fmt.day(_utc(t["at"]).astimezone(NY).date()), "release day (ET)")}
    words = {"rel": CAL_NAMES.get(t["cal"], "the release"), "name": name}
    if key.startswith("fred:DGS") and (e_pct.recipe or {}).get("op") == "pct":  # a yield: basis points, not % (from the same two reads)
        e_prev = e_lvl.value / (1 + e_pct.value / 100)
        bp = (e_lvl.value - e_prev) * 100
        nums["chg"] = FC.checked(n(bp, f"{abs(bp):.0f} basis point" + ("" if round(abs(bp)) == 1 else "s"), "change in the yield"), FC.op("sub", e_lvl.recipe, _prev_recipe(e_pct.recipe), k=100))
        move = ("rose" if bp > 0 else "fell") + " {chg}"
        if abs(bp) < 0.5:
            move = "was little changed"
    else:
        nums["chg"] = FC.checked(n(e_pct.value, fmt.pct(abs(e_pct.value), signed=False), "change on the day"), e_pct.recipe)
        move = ("rose" if e_pct.value > 0 else "fell") + " {chg}"
    nums["lvl"] = FC.checked(n(e_lvl.value, lf(e_lvl.value), "level"), e_lvl.recipe)
    numbers_extra: dict[str, Any] = {}
    hist = _history_sentence(_move_read(ev, "share", key, _obs_dates(e_pct)[0]), e_pct, numbers_extra, words)  # type: ignore[index]
    nums.update(numbers_extra)
    to = " at " if move == "was little changed" else " to "
    head = "After {rel} on {rday}, {name} " + move + to + "{lvl}." + hist
    extra = ""
    e_x = _num_by(ev, "calc.cross_move", "pct")
    if e_x is not None and e_x.value is not None:
        xkey = e_x.claim.split(":")[0] + ":" + e_x.claim.split(":")[1]
        same_span = _stats_of(e_x).get("prev_day") == st.get("prev_day")
        if xkey in SERIES_NAME and abs(e_x.value) >= 0.05 and same_span:  # the same two days, or the comparison is not like for like
            nums["xpct"] = FC.checked(n(e_x.value, fmt.pct(abs(e_x.value), signed=False), "related series' change that day"), e_x.recipe)
            xn = SERIES_NAME[xkey]
            words["xname"] = xn[0].upper() + xn[1:]
            extra = " {xname} " + ("rose" if e_x.value > 0 else "fell") + " {xpct}."
    conn, csrc = connection_sentence(ev, nums, words)
    tpls = ([head + conn] if conn else []) + [head + extra, head, "After {rel} on {rday}, {name} " + move + to + "{lvl}."]
    tpls, nums, words = M.with_catalyst(tpls, nums, words, cat, say_verified=False)
    srcs = sorted({e_pct.source_key or "fred"} | ({e_x.source_key} if extra and e_x is not None and e_x.source_key else set())
                  | ({csrc} if conn and csrc else set()))
    f = Finding(key=f"release:{case.key}", format="macro", detector="release_reaction", subject=t["cal"], headline=t["title"][:200],
                numbers=nums, words=words, templates=tpls, window=t["at"], series=[key], sources=srcs, as_of=_utc(t["at"]).date(),
                calculation=f"{key} on the first observation after {t['at']}: {e_pct.value:.4f}%", rarity=0.5 + min(0.4, (st.get("z") or 0) / 10),
                comparatives=["biggest", "only"], catalyst=cat, notes=["family:release"],
                chart=chart("series_with_marker", name, "After the release", [{"name": name, "points": [], "role": "highlight", "label": ""}],
                            sources=srcs, as_of=_utc(t["at"]).date(), hero="lvl" if move == "was little changed" else "chg", hero_role="highlight", headline="after {rel}", dek=name, y_format="num",
                            as_of_label=f"daily, {fmt.day(_utc(t['at']).date())}", options={"end_labels": False}))
    return f, ""


def _prev_recipe(pct_recipe: dict[str, Any]) -> dict[str, Any]:
    return (pct_recipe.get("args") or [{}, {}])[1]


CANDLE_HOURS = 72


def candle_chart(ctx: TA.Ctx, coin: str, end: datetime, *, window: tuple[datetime, datetime] | None = None, base: dict[str, Any] | None = None,
                 kicker: str = "", name: str = "", hours: int = CANDLE_HOURS, band_label: str = "") -> dict[str, Any] | None:
    """Real hourly OHLC candles for a significant move (owner, 2026-12-18: "actual candlestick charts for significant market movements"):
    the `hours` before `end` from Hyperliquid, the move's window shaded, the price before it dashed, volume underneath. Built on `base`
    (the Finding's own chart: its hero, headline and dek templates) when given. None when the candles can't be read: the caller keeps its
    line chart."""
    try:
        rows = ctx.candles(coin, "1h", end - timedelta(hours=hours + 1), end)
    except Exception:  # noqa: BLE001
        return None
    endms = int(end.timestamp() * 1000)
    rows = [r for r in rows if r.get("n", 1) > 0 and r["t"] < endms and r["h"] >= max(r["o"], r["c"]) and r["l"] <= min(r["o"], r["c"])][-hours:]
    if len(rows) < 12:
        return None
    xs = [datetime.fromtimestamp(r["t"] / 1000, tz=timezone.utc).isoformat() for r in rows]
    anns: list[dict[str, Any]] = []
    if window is not None:
        t0, t1 = int(window[0].timestamp() * 1000), int(window[1].timestamp() * 1000)
        inside = [i for i, r in enumerate(rows) if t0 <= r["t"] < t1]
        if inside:
            anns.append({"type": "xband", "x": xs[inside[0]], "x2": xs[inside[-1]], "label": band_label, "role": "highlight"})
            if inside[0] > 0:
                anns.append({"type": "hline", "y": rows[inside[0] - 1]["c"], "label": "before the move", "role": "highlight"})
    day = _utc(end).date()
    out = dict(base or chart("candles", name or coin, kicker, [], sources=["hyperliquid"], as_of=day))
    out.update({"kind": "candles", "series": [{"name": name or out.get("title") or coin, "points": [[x, r["c"]] for x, r in zip(xs, rows)],
                                               "role": "highlight", "label": ""}],
                "annotations": anns, "y_format": "price",
                "options": {"ohlc": [[r["o"], r["h"], r["l"], r["c"]] for r in rows], "volume": [r.get("v", 0) for r in rows], "interval": "1h"}})
    out["dek"] = f"Hyperliquid {name or coin} perpetual, hourly candles" if not base else str(out.get("dek") or "").replace("hourly", "hourly candles")
    out.setdefault("as_of_label", f"to {_utc(end):%H:%M} UTC, {fmt.day(day)}")
    return out


def _chart_points(ctx: TA.Ctx, f: Finding, case: InvCase) -> Finding:
    """Fill the chart of an investigator-built Finding with real points (the daily series of the release, or the hourly Hyperliquid closes
    shown as daily closes for the last 120 days, so the chart's x is a date) and mark the day."""
    t = case.trigger or {}
    if t.get("kind") == "move" and t.get("coin") and t.get("start") and t.get("t_move"):
        hrs = int(t.get("hours") or 1)
        c = candle_chart(ctx, t["coin"], _utc(t["t_move"]), window=(_utc(t["start"]), _utc(t["t_move"])), base=f.chart, name=t.get("name") or "",
                         band_label="{hrs} hours" if hrs > 1 else "the hour", hours=max(CANDLE_HOURS, hrs * 4))
        if c is not None:
            return dataclasses.replace(f, chart=c)
    try:
        if t.get("kind") == "move":
            from app.growth.collectors import XYZ_COIN

            inv = {v: k for k, v in XYZ_COIN.items()}
            key = f"px:{inv.get(t['coin'], t['coin'])}:close"
            series = ctx.series(key)
        elif t.get("kind") == "release":
            series = ctx.series(f.series[0])
        else:
            return f
    except Exception:  # noqa: BLE001
        return f
    d1 = f.as_of
    p = [(d, v) for d, v in series if d1 - timedelta(days=150) <= d <= d1]
    if len(p) < 5:
        return f
    ch = dict(f.chart)
    ch["series"] = [{"name": ch["title"], "points": pts(p, 4), "role": "highlight", "label": ""}]
    ch["annotations"] = [{"type": "marker", "x": p[-1][0].isoformat(), "label": "{" + ("rday" if "rday" in f.numbers else "at") + "}"}]
    if t.get("kind") == "move":
        ch["dek"] = ch.get("dek", "") .replace("hourly", "daily closes")
    return dataclasses.replace(f, chart=ch)


def rank_kind(case: InvCase, cat: dict[str, Any]) -> str:
    t = case.trigger or {}
    det = t.get("detector", "")
    if t.get("kind") == "move" or (t.get("family") == "market" and det == "abnormal_move"):
        return "catalyst_move" if cat.get("status") == "verified" else "move"
    if t.get("kind") == "release":
        return "release"
    if det in RECORD_DETECTORS:
        return "record"
    if det in CROSS_DETECTORS:
        return "cross_market"
    if det in INSTITUTIONAL:
        return "institutional"
    if det in FILING_DETECTORS:
        return "filing"
    if det in COMPARE_DETECTORS:
        return "comparison"
    return "statistic"



_ABBREV = re.compile(r"(?:\b(?:U\.S|U\.K|U\.N|E\.U|Inc|Corp|Co|Ltd|Mr|Mrs|Dr|St|No|vs|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)|\b[A-Z])\.$")


def _first_sentence(text: str) -> str:
    """First sentence of a template text, not cut at "U.S." or "Inc." (2026-12-17: headlines ended at "since the previous U.S.")."""
    if not text:
        return ""
    pos = 0
    for m in re.finditer(r"[.!?](?=\s)", text):
        end = m.end()
        if _ABBREV.search(text[pos:end]) and not text[pos:end].endswith(("..",)):
            continue
        return text[:end]
    return text

def conclude(db: Session, case: InvCase, action: dict[str, Any], *, ctx: TA.Ctx, fresh: Any = None, settings: Any = None,
             now: datetime | None = None, polish: Callable[[str, str], str | None] | None = None) -> InvCase:
    from app.growth import discovery, graphics

    now = now or datetime.now(timezone.utc)
    steps = _steps(db, case)
    ev = _evidence(db, case)
    cat = choose_catalyst(case, ev, action.get("catalyst_evidence"))
    if cat.get("status") == "none confirmed":
        cat["searched"] = _searched(steps)
        cat["unavailable"] = [s.tool for s in steps if s.kind == "tool" and not s.ok and s.tool in SEARCH_LABEL]
    elif cat.get("status") == "verified":
        cat["searched"] = _searched(steps)
    case.catalyst = cat
    hyps = [dict(h) for h in (case.hypotheses or [])]
    for h in hyps:
        txt = h["text"]
        if cat.get("status") == "verified":
            h["status"] = "supported" if (("filing" in txt and cat.get("kind") in ("sec", "efts")) or ("central bank" in txt and cat.get("kind") in ("fed", "ecb"))
                                          or ("EIA" in txt and str(cat.get("kind", "")).startswith("eia")) or ("scheduled official" in txt and cat.get("kind") in ("fed", "ecb", "bls", "bea", "treasury"))
                                          or "release moved" in txt) else ("refuted" if txt == NO_CATALYST else "unknown")
            if h["status"] == "supported" and cat.get("evidence_id"):
                h["evidence"] = [cat["evidence_id"]]
        elif cat.get("status") == "none confirmed":
            h["status"] = "supported" if txt == NO_CATALYST else ("refuted" if ("filing" in txt or "release" in txt or "central bank" in txt or "EIA" in txt) else "unknown")
        linked = [c for c in connections(ev) if c["rel"] in ("together", "opposite", "diverged")]
        if "cross-market" in txt and linked:  # measured against each pair's own history, not a fixed size
            held = [c for c in linked if c["rel"] != "diverged"]
            h["status"] = "supported" if len(held) * 2 > len(linked) else "refuted"
            h["evidence"] = [c["move"].id for c in linked]
        elif "cross-market" in txt:
            x = _num_by(ev, "market_memory.candles", "change_pct") or _num_by(ev, "calc.cross_move", "pct")
            if x is not None and x.value is not None:
                same = (x.value > 0) == ((case.trigger or {}).get("direction", "up") == "up")
                h["status"] = "supported" if same and abs(x.value) >= 0.5 else "refuted" if not same else "unknown"
                h["evidence"] = [x.id]
        if "history" in txt or "primary source reports" in txt:
            nums = [e for e in ev if e.kind == "number"]
            h["status"] = "supported" if nums else "unknown"
            h["evidence"] = [e.id for e in nums[:3]]
    for h in action.get("hypotheses") or []:  # a model's extra hypotheses are recorded as its view, never as findings
        hyps.append({"n": len(hyps) + 1, "text": h["text"], "status": "unknown", "evidence": h.get("evidence") or [], "by": "model"})
    case.hypotheses = hyps
    case.verdict = "supported" if cat.get("status") == "verified" else ""
    case.confidence = action.get("confidence") or ("high" if cat.get("status") == "verified" and cat.get("kind") in ("sec", "efts", "fed", "ecb") else "medium" if cat.get("status") == "verified" else "low")
    case.status = "concluded"
    case.concluded_at = now
    case.pending = {}
    cons = connections(ev)
    _stage(case, "connect", connections_note([(c["key"], c["rel"]) for c in cons]) if cons else
           "history checked; no related market read over the same window" if any(e.kind == "number" for e in ev) else "nothing connected", now)
    db.commit()
    # VERIFY + CREATE. The deterministic planner's reads come first: a model's reads add evidence where the plan has none, never replace
    # the planned series (the 2026-12-18 shadow run wrote a BLS release up with the ten-year yield the model happened to read first).
    f, why = build_finding(db, case, planned_first(steps, ev), cat)
    if f is None:
        if why.startswith("awaiting the evidence writer"):  # a new case kind: only the evidence writer can tell it (write_pass)
            case.pending = {"write": True}
            _stage(case, "create", why, now)
            db.commit()
            return case
        case.status = "rejected"
        case.error = why
        _stage(case, "verify", f"no draft: {why}", now)
        db.commit()
        return case
    f = _chart_points(ctx, f, case)
    _draft(db, case, f, ctx=ctx, fresh=fresh, settings=settings, now=now, writer="template", polish=polish)
    case.pending = {"write": True}
    db.commit()
    return case


def planned_first(steps: list[InvStep], ev: list[InvEvidence]) -> list[InvEvidence]:
    planned = {s.id for s in steps if s.kind == "tool" and s.actor == "deterministic"}
    return sorted(ev, key=lambda e: 0 if e.step_id in planned else 1)


def _draft(db: Session, case: InvCase, f: Finding, *, ctx: Any, fresh: Any, settings: Any, now: datetime, writer: str,
           polish: Callable[[str, str], str | None] | None = None) -> InvDraft:
    """VERIFY + CREATE + RANK for one Finding (the template writer's or the evidence writer's): the figures gate and the fresh-read fact
    check (discovery.evaluate), the release-timing check, the picture (wirepic), the licence gate, the rank. The case's status follows its best draft."""
    from app.growth import discovery
    from app.intel import wirepic

    ev = _evidence(db, case)
    cat = case.catalyst or {}
    res = discovery.evaluate(f, now=now, settings=settings, factcheck=fresh)
    fc = res.get("fact_check") or {"ok": False, "numbers": []}
    rows = fc.get("numbers") or []
    by_value = {round(float(e.value), 6): e for e in ev if e.kind == "number" and e.value is not None}
    for r in rows:
        e = by_value.get(round(float(r.get("value") or 0), 6))
        if e is not None and r.get("method") == "recipe":
            e.verified = bool(r.get("ok"))
            e.recomputed = r.get("recomputed")
            if not r.get("ok"):  # a figure that recomputes keeps its read's record whole: the evidence writer needs its name and unit
                e.why = str(r.get("why") or "")[:300]
    verified = res["fact_gate"] == "pass" and bool(fc.get("ok"))
    problems = list(res.get("fact_problems") or [])
    tp = release_window_problem(f)  # TEMPORAL_EVIDENCE_V1, at the verifier: whatever wrote the draft
    if tp:
        verified = False
        problems.append(tp)
    from app.intel import editorial as ED

    loose = ED.unfinished(res.get("text") or "")
    if loose:  # the editorial gate: an unfilled template is never a story
        verified = False
        problems.append(f"unfilled template: {loose}")
    if not res.get("text"):
        problems = problems or ["no template passed the figures gate"]
    note = ("all figures recomputed from a fresh read" if verified else "; ".join(problems)) if res.get("text") else "; ".join(problems)
    _stage(case, "verify", (note if writer == "template" else f"{writer}: {note}")[:280], now)
    text = res.get("text") or ""
    headline = _first_sentence(text)
    if polish is not None and verified and headline:
        try:
            pol = polish(headline, text)
        except Exception:  # noqa: BLE001
            pol = None
        if pol and not TH.new_numbers(pol, text) and len(pol) <= 120 and not discovery.gate.problems(pol, f):
            headline, writer = pol.strip(), writer + "+llm"
    png, meta = None, {}
    if text:
        try:
            png, meta = wirepic.picture(db, case, headline, ctx, now)
        except Exception as e:  # noqa: BLE001 - text only is a normal answer (owner-approved wire style, 2026-12-19)
            meta = {"kind": "none", "error": f"{type(e).__name__}: {e}"[:300]}
    missing = res.get("rights_missing") or []
    kind = rank_kind(case, cat)
    score = round(float(res.get("score") or 0) + (PRIORITY.get(kind, 0) if verified else 0), 1)
    if case.status == "verified":
        case.score = max(float(case.score or 0), score) if verified else case.score
    else:
        case.score = score
    _stage(case, "rank", f"{kind}: originality {res.get('score')} + priority {PRIORITY.get(kind, 0)}", now)
    d = InvDraft(case_id=case.id, headline=headline[:300], body=text, x_text=res.get("x_text") or "", writer=writer, numbers=rows, verified=verified,
                 problems=problems[:12], originality=float(res.get("score") or 0), band=str(res.get("band") or ""), licence=res.get("licence") or "blocked",
                 blocked_by=missing, chart_png=png, chart_meta={**meta, "finding": f.key, "rank_kind": kind}, review="pending")
    db.add(d)
    shown = f"headline, text and {meta.get('kind')}" if png else "text only"
    _stage(case, "create", shown if writer.startswith("template") else f"{writer}: {shown}", now)
    _stage(case, "publish", "preview only: would be publishable" if (verified and not missing) else
           ("preview only: blocked by " + ", ".join(missing) if missing else "preview only: not verified"), now)
    if verified:
        case.status, case.error = "verified", ""
    elif case.status != "verified":
        case.status = "rejected"
        case.error = "; ".join(problems)[:500]
    select_draft(db, case, now)
    db.commit()
    return d


def select_draft(db: Session, case: InvCase, now: datetime) -> InvDraft | None:
    """Which of the case's drafts is its post: the latest template draft against the latest AI draft, by writer.choose's fixed rules. The
    choice and its reason are recorded on every draft compared (chart_meta.chosen / chosen_why) and on the case's create stage."""
    from app.intel import writer as WR

    db.flush()  # the draft just added is one of the two compared, whatever the session's autoflush
    drafts = list(db.scalars(select(InvDraft).where(InvDraft.case_id == case.id).order_by(InvDraft.id)))

    def last(ai: bool) -> InvDraft | None:
        mine = [d for d in drafts if d.writer.startswith("llm") == ai]
        return next((d for d in reversed(mine) if d.verified), mine[-1] if mine else None)
    tmpl, ai = last(False), last(True)
    which, why = WR.choose(tmpl, ai)
    pick = {"template": tmpl, "ai": ai}.get(which)
    for d in drafts:
        d.chart_meta = {**{k: v for k, v in (d.chart_meta or {}).items() if k not in ("chosen", "chosen_why")},
                        **({"chosen": d is pick, "chosen_why": why} if d in (tmpl, ai) else {})}
    if pick is not None and tmpl is not None and ai is not None:
        _stage(case, "create", f"post: the {'AI' if which == 'ai' else 'template'} draft ({why})", now)
    return pick


def chosen_draft(db: Session, case_id: int) -> InvDraft | None:
    """The case's post (select_draft), else its latest draft (cases drafted before the choice existed)."""
    drafts = list(db.scalars(select(InvDraft).where(InvDraft.case_id == case_id).order_by(InvDraft.id.desc())))
    return next((d for d in drafts if (d.chart_meta or {}).get("chosen")), drafts[0] if drafts else None)


WRITE_WINDOW = timedelta(days=2)
CAL_WORDS = {"fed": "the Fed's FOMC statement", "ecb": "the ECB's decision", "bls": "the BLS release", "bea": "the BEA release",
             "treasury": "the Treasury release", "eia_wpsr": "the EIA's weekly petroleum report", "eia_wngsr": "the EIA's weekly gas report",
             "sec": "the company's own SEC filing", "efts": "an SEC filing"}


def write_pass(db: Session, writer: Callable[[dict[str, Any]], Any] | None, *, ctx: TA.Ctx, fresh: Any, settings: Any = None,
               now: datetime | None = None, max_cases: int = 4, model: str = "") -> list[int]:
    """The evidence writer (app.intel.writer) over concluded cases waiting for it (pending.write), most newsworthy first. writer(payload)
    -> the model's JSON, "pending" (asked, not answered yet: next pass), or None (no answer: the case keeps its template draft). Each answer
    becomes a second draft, verified exactly like the template's (_draft); a refused answer is kept as an unverified draft with its reasons."""
    from app.intel import writer as WR

    if writer is None:
        return []
    now = now or datetime.now(timezone.utc)
    done: list[int] = []
    rows = [c for c in db.scalars(select(InvCase).where(InvCase.status.in_(("verified", "rejected", "concluded")),
                                                        InvCase.concluded_at >= now - WRITE_WINDOW).order_by(InvCase.concluded_at.desc()).limit(80))
            if (c.pending or {}).get("write")]
    rows.sort(key=lambda c: -float((c.trigger or {}).get("score") or c.score or 0))
    holder = getattr(writer, "case_holder", None)
    for c in rows[:max_cases]:
        if holder is not None:
            holder["case"] = c
        ev = planned_first(_steps(db, c), _evidence(db, c))
        cat = dict(c.catalyst or {})
        base, _ = build_finding(db, c, ev, cat)
        if base is not None:
            base = _chart_points(ctx, base, c)
        tmpl = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id, InvDraft.writer.like("template%")).order_by(InvDraft.id.desc()))
        retry = (c.pending or {}).get("retry")
        pay = WR.payload(c, ev, base, tmpl.body if tmpl is not None else "", retry=retry, lessons=lessons(db, rank_kind(c, cat)))
        try:
            out = writer(pay)
        except Exception as e:  # noqa: BLE001
            out = None
            log.warning("investigations: writer failed for case %s: %s", c.id, type(e).__name__)
        if out == "pending":
            continue
        c.pending = {}
        if out is None:
            _stage(c, "create", "evidence writer: no answer (the template draft stands)", now)
            if c.status == "concluded":
                c.status, c.error = "rejected", "no writer answered for a case only the evidence writer can tell"
            db.commit()
            continue
        numbers, words, _ = WR.facts(c.trigger or {}, ev, base)
        verified_cat = cat.get("status") == "verified"
        if verified_cat:
            words["catalyst"] = CAL_WORDS.get(str(cat.get("kind") or ""), "the official release")
        comps = WR.allowed_comparatives(base, ev)
        event = WR.is_event(c.trigger or {}, cat)
        base_text = " ".join(base.fill(x) for x in base.templates) if base is not None else ""
        unconf = WR.must_say_unconfirmed(base, cat)
        _, tpl, probs = WR.validate(out, numbers, words, comps, verified_cat, event, base_text=base_text, say_unconfirmed=unconf)
        label = f"llm:{model}" if model else "llm"
        if probs:
            _stage(c, "create", (f"{label} refused: " + "; ".join(probs))[:280], now)
            db.add(InvDraft(case_id=c.id, headline=WR.filled(str(out.get("headline") or ""), numbers, words)[:300] if isinstance(out, dict) else "", body=WR.filled(tpl, numbers, words), x_text="",
                            writer=label, numbers=[], verified=False, problems=probs[:12], originality=0, band="", licence="blocked", blocked_by=[],
                            chart_png=None, chart_meta={"refused": True}, review="pending"))
            db.flush()
            select_draft(db, c, now)
            if not retry:  # one repair round: the model sees exactly why (the next pass; a channel writer gets a new job)
                c.pending = {"write": True, "retry": {"problems": probs[:8], "text": tpl[:600]}}
            elif c.status == "concluded":
                c.status, c.error = "rejected", "; ".join(probs)[:500]
            db.commit()
            continue
        head, _, _ = WR.validate(out, numbers, words, comps, verified_cat, event, base_text=base_text, say_unconfirmed=unconf)
        cs = _case_chart(ctx, c)
        if cs is not None:  # the picture says what the validated headline says, its hero the headline's first figure
            cs["headline"] = head
            hero = next((k for k in WR.PLACE.findall(head) if k in numbers and not FC.is_label(numbers[k])), None)
            if hero:
                cs["hero"] = hero
        f = WR.finding(c, base, numbers, words, tpl, comps, chart_spec=cs, as_of=_utc(c.concluded_at or now).date(),
                       sources=sorted({src.canonical(e.source_key) for e in ev if e.source_key and src.get(e.source_key)} | set((c.trigger or {}).get("sources") or [])))
        _draft(db, c, f, ctx=ctx, fresh=fresh, settings=settings, now=now, writer=label)
        done.append(c.id)
    return done


LESSONS = 8


def lessons(db: Session, kind: str, n: int = LESSONS) -> list[dict[str, str]]:
    """The owner's most recent reviews (Admin › Investigations: good / rejected, with a reason), the same kind of post first, as the
    evidence writer's examples. Rejections carry the owner's reason; nothing here is a figure the model may use (validate still refuses
    every typed figure)."""
    rows = list(db.scalars(select(InvDraft).where(InvDraft.review.in_(("good", "rejected")), InvDraft.body != "")
                           .order_by(InvDraft.reviewed_at.desc()).limit(60)))
    rows.sort(key=lambda d: 0 if (d.chart_meta or {}).get("rank_kind") == kind else 1)  # stable: newest first within each group
    return [{"verdict": d.review, "text": d.body, "reason": d.review_reason or ""} for d in rows[:n]]


def _case_chart(ctx: TA.Ctx, case: InvCase) -> dict[str, Any] | None:
    """A chart for a case kind with no detector Finding (filing, crowding, cross): the market's daily closes, the day marked. None for a
    kind that has its own (the detector Finding's chart is used)."""
    t = case.trigger or {}
    if t.get("kind") not in ("filing", "crowding", "cross"):
        return None
    coin = t.get("coin") or (f"xyz:{t['ticker']}" if t.get("ticker") else None)
    if t.get("kind") == "cross":
        from app.newsdesk import marketlane as ml

        a = next((ml.INSTRUMENTS[x["asset"]] for x in t.get("assets") or [] if x.get("asset") in ml.INSTRUMENTS), None)
        coin = a.coin if a else None
    if not coin:
        return None
    end = _utc(t.get("at") or t.get("t_move") or datetime.now(timezone.utc))
    name = str(t.get("name") or t.get("subject") or coin)
    kick = {"crowding": "Positioning", "filing": "SEC filing", "cross": "Across markets"}[t["kind"]]
    c = candle_chart(ctx, coin, end + timedelta(hours=1), name=name, kicker=kick)
    if c is not None:
        c["headline"] = name  # write_pass replaces it with the validated headline
        return c
    try:
        rows = ctx.candles(coin, "1d", end - timedelta(days=150), end)
    except Exception:  # noqa: BLE001
        return None
    p = [(datetime.fromtimestamp(r["t"] / 1000, tz=timezone.utc).date(), r["c"]) for r in rows if r.get("n", 1) > 0]
    if len(p) < 5:
        return None
    name = str(t.get("name") or t.get("subject") or coin)
    return chart("series_with_marker", name, {"crowding": "Positioning", "filing": "SEC filing", "cross": "Across markets"}[t["kind"]],
                 [{"name": name, "points": pts(p, 4), "role": "highlight", "label": ""}], sources=["hyperliquid"], as_of=p[-1][0],
                 annotations=[{"type": "marker", "x": p[-1][0].isoformat(), "label": ""}], dek=f"Hyperliquid {name} perpetual, daily closes",
                 y_format="num", options={"end_labels": False})


# --- the market lane hook and the release calendar (DETECT) -------------------------------------------------------------------------


def offer_lane_moves(db: Session, settings: Any, moves: list[Any], now: datetime) -> list[int]:
    """Called by the market lane after its two readings confirmed moves: one case per move (idempotent). Never changes what the lane
    publishes: it writes only inv_cases, in its own session, and swallows every error. Off unless settings.intel_investigate != off."""
    if str(getattr(settings, "intel_investigate", "off") or "off") == "off" or not moves:
        return []
    made: list[int] = []
    try:
        with Session(bind=db.get_bind()) as s2:
            for m in moves:
                hours = {"1h": 1, "4h": 4, "24h": 24}.get(m.window, 6)
                trig = lane_trigger(m.inst, pct=m.pct, hours=hours, t_start=m.ref_at, t_move=now, price=m.price, ref=m.ref, line=m.line,
                                    t_end_ms=int(now.replace(minute=0, second=0, microsecond=0).timestamp() * 1000) - 3_600_000)  # the last COMPLETE hour
                c, new = open_case(s2, trig, origin="lane", now=now)
                if new:
                    made.append(c.id)
    except Exception as e:  # noqa: BLE001 - the lane never stops for the investigator
        log.warning("investigations: lane hook failed (%s)", type(e).__name__)
    return made


def release_triggers(ctx: TA.Ctx, since: datetime, until: datetime) -> list[dict[str, Any]]:
    """The official releases in a window that move markets (Fed statements, ECB decisions, CPI / jobs, EIA weeklies)."""
    out = []
    for cal in ("fed", "ecb", "bls", "eia_wpsr"):
        evs = ctx.resolver.calendar(cal, since, until) or []
        for e in evs:
            if not (since <= e["at"] <= until):
                continue
            if cal == "bls" and not re.search(r"Consumer Price Index|Employment Situation", e["title"]):
                continue
            if cal == "fed" and not re.search(r"FOMC statement|FOMC decision|FOMC", e["title"]):
                continue
            out.append(release_trigger(e))
    return out


# --- the scheduler job ----------------------------------------------------------------------------------------------------------------


THINK_WAIT = timedelta(minutes=20)  # a queued step nobody answered by then is the deterministic planner's


def think_worker_online(db: Session, now: datetime, settings: Any) -> bool:
    """A worker that may answer intel.think (the PC's token or the Spark's think-only one) heartbeated in the last minute with a model."""
    from app.intel import channel
    from app.models.intel import IntelWorker

    hashes = [h for h in ((getattr(settings, k, None) or "").strip().lower() for k in ("intel_worker_token_sha256", "intel_think_token_sha256")) if h]
    if not hashes:
        return False
    rows = db.scalars(select(IntelWorker).where(IntelWorker.token_hash.in_(hashes), IntelWorker.enabled.is_(True)))
    return any(channel.fresh(w, now) and bool((w.info or {}).get("models")) for w in rows)


def channel_thinker(db: Session, case_holder: dict[str, Any], settings: Any) -> Thinker | None:
    """A Thinker over the intel channel (kind intel.think): None when the channel is off (deterministic planner). Each call either returns
    the finished job's output, or queues a job and returns 'pending' (the case resumes on the next pass).

    Never waits for good (2026-12-18): nothing is queued while no worker is online, and a step unanswered after THINK_WAIT is expired here,
    since production runs without intel.tick (the router that expires jobs)."""
    if not bool(getattr(settings, "intel_enabled", False)):
        return None
    from sqlalchemy import update

    from app.intel import router
    from app.models.intel import IntelJob

    def think(pay: dict[str, Any]) -> Any:
        case = case_holder["case"]
        jid = (case.pending or {}).get("think_job")
        if jid:
            job = db.get(IntelJob, jid)
            case.pending = {}
            if job is None:
                return None
            now = datetime.now(timezone.utc)
            if job.status not in ("done", "failed", "expired"):
                held = job.status == "leased" and job.lease_until is not None and _utc(job.lease_until) > now  # a worker is on it
                if held or (now - _utc(job.created_at) <= THINK_WAIT and think_worker_online(db, now, settings)):
                    case.pending = {"think_job": jid}
                    return "pending"
                db.execute(update(IntelJob).where(IntelJob.id == jid, IntelJob.status.in_(("queued", "leased")))
                           .values(status="expired", nonce=None, finished_at=now, error="unanswered: the deterministic planner took the step")
                           .execution_options(synchronize_session=False))
                db.commit()
                return None
            if job.result_by == "pc" and job.result:
                return dict(job.result.get("output") or {})
            return None  # rules: the deterministic planner takes this step
        if not think_worker_online(db, datetime.now(timezone.utc), settings):
            return None
        job = router.enqueue(db, "intel.think", pay, "bulk", key=f"inv:{case.id}", settings=settings)
        if job is None:
            return None
        case.pending = {"think_job": job.id}
        return "pending"

    return think


WRITE_WAIT = timedelta(minutes=30)


def channel_writer(db: Session, settings: Any) -> Callable[[dict[str, Any]], Any] | None:
    """The evidence writer over the intel channel: an intel.think job with the writer's prompt and schema and no tools (the Spark worker
    answers it with its JSON). Returns the answer, "pending", or None (no worker online, or no answer within WRITE_WAIT: the template draft
    stands). The case being written is set on .case_holder by write_pass."""
    if not bool(getattr(settings, "intel_enabled", False)):
        return None
    from sqlalchemy import update

    from app.intel import router
    from app.models.intel import IntelJob

    holder: dict[str, Any] = {}

    def write(pay: dict[str, Any]) -> Any:
        case = holder["case"]
        now = datetime.now(timezone.utc)
        jid = (case.pending or {}).get("write_job")
        if jid:
            job = db.get(IntelJob, jid)
            if job is None:
                return None
            if job.status not in ("done", "failed", "expired"):
                held = job.status == "leased" and job.lease_until is not None and _utc(job.lease_until) > now
                if held or now - _utc(job.created_at) <= WRITE_WAIT:
                    return "pending"
                db.execute(update(IntelJob).where(IntelJob.id == jid, IntelJob.status.in_(("queued", "leased")))
                           .values(status="expired", nonce=None, finished_at=now, error="unanswered: the template draft stands")
                           .execution_options(synchronize_session=False))
                db.commit()
                return None
            return dict(job.result.get("output") or {}) if job.result_by == "pc" and job.result else None
        if not think_worker_online(db, now, settings):
            return None
        job = router.enqueue(db, "intel.think", pay, "bulk", key=f"write:{case.id}", settings=settings)
        if job is None:
            return None
        case.pending = {"write": True, "write_job": job.id}
        db.commit()
        return "pending"

    write.case_holder = holder  # type: ignore[attr-defined]
    return write


def tick(db: Session, settings: Any, now: datetime | None = None, *, max_cases: int = 6, fetch: Any = None, thinker: Thinker | None = None,
         writer: Callable[[dict[str, Any]], Any] | None = None, model: str = "worker") -> dict[str, Any]:
    """intel.investigate (OFF by default: registered only when settings.intel_investigate != off; production needs the owner's OK). Every
    pass (2026-12-18, the continuous loop): DETECT with intel.watch (the live Hyperliquid sweep, the Terminal's real-time signals, releases
    the same day, discovery's families whenever Market Memory has new data), then advance the max_cases most NEWSWORTHY open cases
    (trigger score, then age). Never publishes. The local shadow newsroom passes its own fetch, thinker and writer; production passes none."""
    from app.growth import primary
    from app.intel import watch as W

    now = now or datetime.now(timezone.utc)
    if str(getattr(settings, "intel_investigate", "off") or "off") == "off":
        return {"skipped": "intel_investigate off"}
    ctx = TA.Ctx(fetch or primary.Fetch(), now=now, settings=settings)
    detected = W.watch(db, ctx, settings, now, discover=lambda t: batch_findings(db, ctx, settings, t))
    fresh = FC.Memo(fetch or primary.Fetch())
    advanced = []
    for c in next_cases(db, max_cases):
        holder = {"case": c}
        try:
            run_case(db, c, ctx=ctx, thinker=thinker or channel_thinker(db, holder, settings), model=model, fresh=fresh, settings=settings, now=now)
        except Exception as e:  # noqa: BLE001 - one case failing never stops the rest
            db.rollback()
            c.error = f"{type(e).__name__}: {e}"[:500]
            c.status = "stale" if (now - _utc(c.opened_at)) > timedelta(days=2) else c.status
            db.commit()
        advanced.append({"id": c.id, "status": c.status})
    try:
        written = write_pass(db, writer or channel_writer(db, settings), ctx=ctx, fresh=fresh, settings=settings, now=now, model=model)
    except Exception as e:  # noqa: BLE001 - the writer never stops the loop
        db.rollback()
        written = []
        log.warning("investigations: write pass failed: %s", type(e).__name__)
    return {"detected": detected, "opened": len(detected.get("opened") or []), "advanced": advanced, "written": written}


def batch_findings(db: Session, ctx: Any, settings: Any, now: datetime, top: int = 12) -> list[tuple[dict[str, Any], Finding]]:
    """discovery's detector families over Market Memory: the best `top` of its slate, as (trigger, finding)."""
    from app.growth import discovery
    from app.growth.memory import Memory

    res = discovery.discover(Memory.from_db(db), None, now.date(), settings=settings, now=now, fetch=ctx.fetch, resolver=ctx.resolver, db=db)
    out = []
    for f in res["slate"][:top]:
        fd = res["all_findings"][f["key"]]
        t = trigger_from_finding(fd)
        t["score"] = round(min(100.0, float(f.get("score") or 50) * 0.8), 1)
        out.append((t, fd))
    return out


def next_cases(db: Session, n: int, pool: int = 60) -> list[InvCase]:
    """The open cases to advance this pass: the highest trigger score first (newsworthiness), then the oldest."""
    rows = list(db.scalars(select(InvCase).where(InvCase.status.in_(("open", "investigating"))).order_by(InvCase.opened_at).limit(pool)))
    rows.sort(key=lambda c: (-float((c.trigger or {}).get("score") or 0), _utc(c.opened_at)))
    return rows[:n]




# --- reads for Admin ------------------------------------------------------------------------------------------------------------------


def case_row(db: Session, c: InvCase) -> dict[str, Any]:
    ev = _evidence(db, c)
    nums = [e for e in ev if e.kind == "number"]
    ver = [e for e in nums if e.verified]
    checked = [e for e in nums if e.verified is not None]
    steps = _steps(db, c)
    d = chosen_draft(db, c.id)
    return {"id": c.id, "key": c.key, "origin": c.origin, "question": c.question, "subject": c.subject, "asset_class": c.asset_class,
            "trigger": {k: v for k, v in (c.trigger or {}).items() if k not in ("seen",)}, "status": c.status, "stage": c.stage, "planner": c.planner,
            "sources_queried": sorted({s.tool for s in steps if s.kind == "tool"}), "tool_calls": sum(1 for s in steps if s.kind == "tool"),
            "evidence_count": len(ev), "verified_pct": round(100 * len(ver) / len(checked), 1) if checked else None,
            "catalyst": c.catalyst, "verdict": c.verdict, "confidence": c.confidence, "score": c.score,
            "opened_at": _iso(c.opened_at), "concluded_at": _iso(c.concluded_at) if c.concluded_at else None,
            "draft": None if d is None else {"id": d.id, "headline": d.headline, "verified": d.verified, "licence": d.licence, "blocked_by": d.blocked_by,
                                             "review": d.review, "has_chart": d.chart_png is not None},
            "error": c.error}


def case_detail(db: Session, c: InvCase) -> dict[str, Any]:
    row = case_row(db, c)
    row["stages"] = c.stages
    row["hypotheses"] = c.hypotheses
    row["budget"] = c.budget
    row["steps"] = [{"n": s.n, "at": _iso(s.at), "kind": s.kind, "actor": s.actor, "tool": s.tool, "args": s.args, "ok": s.ok, "summary": s.summary,
                     "ms": s.ms, "tokens": s.tokens, "error": s.error} for s in _steps(db, c)]
    row["evidence"] = [{"id": e.id, "kind": e.kind, "role": e.role, "claim": e.claim, "source_key": e.source_key, "url": e.url, "at": _iso(e.at) if e.at else None,
                        "value": e.value, "recipe": e.recipe if e.kind == "number" else {}, "verified": e.verified, "recomputed": e.recomputed,
                        "why": e.why if e.kind != "number" else ("" if e.verified else (e.why if not e.why.startswith("{") else "")),
                        "licence_class": e.licence_class} for e in _evidence(db, c)]
    drafts = list(db.scalars(select(InvDraft).where(InvDraft.case_id == c.id).order_by(InvDraft.id)))
    row["drafts"] = [{"id": d.id, "headline": d.headline, "body": d.body, "x_text": d.x_text, "writer": d.writer, "numbers": d.numbers, "verified": d.verified,
                      "problems": d.problems, "originality": d.originality, "band": d.band, "licence": d.licence, "blocked_by": d.blocked_by,
                      "has_chart": d.chart_png is not None, "chart_meta": d.chart_meta, "review": d.review, "review_reason": d.review_reason,
                      "reviewed_at": _iso(d.reviewed_at) if d.reviewed_at else None} for d in drafts]
    return row


def review(db: Session, draft_id: int, verdict: str, reason: str = "", now: datetime | None = None) -> InvDraft:
    """LEARN: the owner's feedback. Records only; nothing publishes, nothing else changes."""
    if verdict not in ("good", "rejected"):
        raise ValueError("verdict must be good or rejected")
    if verdict == "rejected" and not reason.strip():
        raise ValueError("a rejection needs a reason")
    d = db.get(InvDraft, draft_id)
    if d is None:
        raise KeyError(draft_id)
    now = now or datetime.now(timezone.utc)
    d.review, d.review_reason, d.reviewed_at = verdict, reason.strip()[:500], now
    c = db.get(InvCase, d.case_id)
    if c is not None:
        _stage(c, "learn", f"owner: {verdict}" + (f" ({reason.strip()[:200]})" if reason.strip() else ""), now)
    db.commit()
    return d


def dashboard(db: Session, settings: Any = None, now: datetime | None = None, limit: int = 60) -> dict[str, Any]:
    """The live intelligence dashboard in one read: connected sources and their health, detected events, active investigations, the
    latest tool calls, evidence, verified conclusions and finished drafts. Reads only."""
    now = now or datetime.now(timezone.utc)
    cases = list(db.scalars(select(InvCase).order_by(InvCase.opened_at.desc()).limit(limit)))
    rows = [case_row(db, c) for c in cases]
    calls = list(db.scalars(select(InvStep).where(InvStep.kind.in_(("tool", "think"))).order_by(InvStep.id.desc()).limit(40)))
    ev_n = db.query(InvEvidence).count()
    ev_ver = db.query(InvEvidence).filter(InvEvidence.verified.is_(True)).count()
    health: dict[str, dict[str, Any]] = {}
    for s in db.scalars(select(InvStep).where(InvStep.kind == "tool").order_by(InvStep.id.desc()).limit(400)):
        h = health.setdefault(s.tool, {"tool": s.tool, "calls": 0, "ok": 0, "last_at": _iso(s.at), "last_error": None, "ms": []})
        h["calls"] += 1
        h["ok"] += int(s.ok)
        h["ms"].append(s.ms)
        if not s.ok and h["last_error"] is None:
            h["last_error"] = (s.error or s.summary)[:160]
    specs = TA.backend().list_tools(use="investigate")
    sources = []
    for sp in specs:
        h = health.get(sp["name"], {})
        ms = sorted(h.get("ms") or [])
        sources.append({"tool": sp["name"], "source_key": sp.get("source_key"), "licence_class": sp.get("licence_class"), "calls": h.get("calls", 0),
                        "ok": h.get("ok", 0), "last_at": h.get("last_at"), "last_error": h.get("last_error"),
                        "median_ms": ms[len(ms) // 2] if ms else None,
                        "health": "unused" if not h else ("ok" if h["ok"] == h["calls"] else "degraded" if h["ok"] else "down")})
    counts: dict[str, int] = {}
    for c in db.scalars(select(InvCase.status)):
        counts[c] = counts.get(c, 0) + 1
    by_case = {c.id: c for c in cases}
    return {"now": now.isoformat(), "mode": str(getattr(settings, "intel_investigate", "off") or "off") if settings is not None else "off",
            "counts": counts, "sources": sources,
            "events": [r for r in rows][:limit],
            "active": [r for r in rows if r["status"] in ("open", "investigating")],
            "tool_calls": [{"case_id": s.case_id, "case": (by_case[s.case_id].subject if s.case_id in by_case else ""), "n": s.n, "at": _iso(s.at),
                            "kind": s.kind, "actor": s.actor, "tool": s.tool, "ok": s.ok, "summary": s.summary, "ms": s.ms} for s in calls],
            "evidence": {"total": ev_n, "verified": ev_ver},
            "conclusions": [r for r in rows if r["status"] in ("verified", "rejected", "concluded")][:limit],
            "posts": sorted([r for r in rows if r["draft"] and r["draft"]["verified"]], key=lambda r: -r["score"])[:40],
            "stages": list(STAGES), "publishing": "private preview: nothing is published"}

