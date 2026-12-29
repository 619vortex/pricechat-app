"""CONNECT across markets (2026-12-19): related markets read over the SAME window as a detected move or release, judged against how the two
usually move, and written only as measured co-movement or divergence. Every figure recomputes from a fresh read; an uncleared source is
never read; a series not observed on both sides of a release is left out. TEST FIXTURES only; nothing reaches the network."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.growth import factcheck as FC
from app.intel import tools_adapter as TA
from app.intel import watch as W
from app.intel import writer as WR
from tests.test_intel_investigations import NOW, FakeCtx, FakeTools, Fresh, INV, InvCase, InvDraft, InvEvidence, InvStep, _move, _release

DAY = date(2026, 12, 10)  # a Thursday
WTI, BRENT, GAS, Y10, GOLD = "fred:DCOILWTICO", "fred:DCOILBRENTEU", "fred:DHHNGSP", "fred:DGS10", "px:XYZ-GOLD:close"


@pytest.fixture(autouse=True)
def _clean(db: Session) -> Any:
    yield
    for m in (InvDraft, InvEvidence, InvStep, InvCase):
        db.query(m).delete()
    db.commit()


def _walk(sign: int, last: float, n: int = 300, start: float = 100.0) -> list[tuple[date, float]]:
    """Weekdays to DAY: a fixed up/down pattern times `sign`, then `last` % on DAY itself."""
    days = [d for i in range(600) if (d := DAY - timedelta(days=i)).weekday() < 5][:n][::-1]
    v, out = start, []
    for i, d in enumerate(days):
        step = last if d == DAY else sign * (1.0 if (i * 7) % 5 < 2 else -0.7)
        v = v * (1 + step / 100) if out else v
        out.append((d, v))
    return out


class Ctx:
    settings = None

    def __init__(self, series: dict[str, Any], candles: dict[str, Any] | None = None) -> None:
        self.s, self.c, self.read = series, candles or {}, []

    def series(self, key: str) -> list[tuple[date, float]]:
        self.read.append(key)
        return self.s[key]

    def candles(self, coin: str, interval: str, a: datetime, b: datetime) -> list[dict[str, Any]]:
        self.read.append(coin)
        return self.c[coin]


def _related(ctx: Ctx, related: str, **kw: Any) -> dict[str, Any]:
    return TA.call_tool("calc.related_moves", {"series": WTI, "day": DAY.isoformat(), "related": related, **kw}, ctx=ctx)


# --- the relation ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sign,last,want", [(1, 2.0, "together"), (1, -2.0, "diverged"), (-1, -2.0, "opposite"), (-1, 2.0, "diverged"), (1, 0.05, "quiet")])
def test_a_relation_is_judged_by_the_pairs_own_history(sign: int, last: float, want: str) -> None:
    res = _related(Ctx({WTI: _walk(1, 2.0), BRENT: _walk(sign, last)}), BRENT)
    it = res["data"]["related"][0]
    assert it["stats"]["rel"] == want and it["numbers"]["pct"]["value"] == pytest.approx(last)
    assert it["numbers"]["same"]["value"] == (100.0 if sign > 0 else 0.0)


def test_a_big_move_in_the_other_market_is_never_recorded_as_barely_moved() -> None:
    """Seen on real data 2026-12-19: WTI fell 0.3% and Brent 5.6%; the case said "Brent crude: barely moved"."""
    res = _related(Ctx({WTI: _walk(1, -0.05), BRENT: _walk(1, -5.6)}), BRENT)
    assert res["data"]["related"][0]["stats"]["rel"] == "main_quiet"
    assert INV.connections_note([(BRENT, "main_quiet")]) == "Brent crude: moved, while the market in question barely did"


def test_no_stable_link_and_too_little_history_claim_nothing() -> None:
    mixed = [(1.0 if i % 4 < 2 else -1.0, 1.0 if i % 2 else -1.0) for i in range(200)]
    assert TA.relation(2.0, 2.0, mixed, 100)["rel"] == "unlinked"
    short = TA.relation(2.0, 2.0, [(1.0, 1.0), (-1.0, -1.0)] * 20, 100)
    assert short["rel"] == "unlinked" and "same" not in short


def test_the_move_being_explained_is_not_in_its_own_baseline() -> None:
    res = _related(Ctx({WTI: _walk(1, 2.0), BRENT: _walk(1, -2.0)}), BRENT)
    assert res["data"]["related"][0]["numbers"]["same"]["value"] == 100.0


def test_an_uncleared_source_is_never_read_and_one_failure_never_stops_the_rest() -> None:
    ctx = Ctx({WTI: _walk(1, 2.0), BRENT: _walk(1, 2.0)})
    res = _related(ctx, f"cb:BTC-USD:close,fred:SP500,{GAS},{BRENT}")
    assert [r["series"] for r in res["data"]["related"]] == [BRENT]
    why = {s["series"]: s["why"] for s in res["data"]["skipped"]}
    assert "not cleared" in why["cb:BTC-USD:close"] and "public-domain" in why["fred:SP500"] and "KeyError" in why[GAS]
    assert "cb:BTC-USD:close" not in ctx.read and "fred:SP500" not in ctx.read


def test_the_same_two_days_or_nothing() -> None:
    res = _related(Ctx({WTI: _walk(1, 2.0), BRENT: [p for p in _walk(1, 2.0) if p[0] != DAY]}), BRENT)
    assert not res["ok"] and "no observation on both" in res["error"]


def test_a_series_not_observed_on_both_sides_of_the_release_is_left_out() -> None:
    # 19:00 UTC: the broad dollar index (noon New York) of that day was taken BEFORE it, the ten-year yield (15:30 New York) after
    s = {WTI: _walk(1, 2.0), Y10: _walk(1, 2.0), "fred:DTWEXBGS": _walk(1, 2.0)}
    res = _related(Ctx(s), f"{Y10},fred:DTWEXBGS", at=f"{DAY}T19:00:00+00:00")
    assert [r["series"] for r in res["data"]["related"]] == [Y10]
    assert "do not span" in res["data"]["skipped"][0]["why"]
    assert "bp" in res["data"]["related"][0]["numbers"] and "pct" not in res["data"]["related"][0]["numbers"]  # a yield: basis points


# --- every figure recomputes from a fresh read -------------------------------------------------------------------------------------------


class Csv:
    def __init__(self, s: dict[str, Any]) -> None:
        self.s = s

    def text(self, url: str) -> str:
        sid = url.rsplit("id=", 1)[1]
        return "observation_date," + sid + "\n" + "".join(f"{d},{v!r}\n" for d, v in self.s[f"fred:{sid}"])


def test_daily_figures_recompute_from_a_fresh_read_and_a_changed_source_does_not() -> None:
    s = {WTI: _walk(1, 2.0), BRENT: _walk(1, -2.0), Y10: _walk(-1, 1.0, start=4.0)}
    items = _related(Ctx(s), f"{BRENT},{Y10}")["data"]["related"]
    src = FC.Source(Csv(s))
    for it in items:
        for num in it["numbers"].values():
            assert src.eval(num["recipe"]) == pytest.approx(num["value"], rel=1e-6)
    other = FC.Source(Csv({**s, BRENT: _walk(-1, -2.0)}))
    assert other.eval(items[0]["numbers"]["same"]["recipe"]) != pytest.approx(items[0]["numbers"]["same"]["value"])


H = 3_600_000
END = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)


def _candles(sign: int, last: float, n: int = 1200) -> list[dict[str, Any]]:
    t1, v, out = int(END.timestamp() * 1000), 100.0, []
    for i in range(n):
        t = t1 - (n - 1 - i) * H
        v *= 1 + (last / 4 if i >= n - 4 else sign * (0.4 if (i // 4 * 7) % 5 < 2 else -0.3)) / 100
        out.append({"t": t, "c": v, "n": 5})
    return out


class HlFetch:
    def __init__(self, c: dict[str, Any]) -> None:
        self.c = c

    def post(self, url: str, body: dict[str, Any]) -> Any:
        q = body["req"]
        return [{"t": r["t"], "c": str(r["c"]), "n": r["n"]} for r in self.c[q["coin"]] if q["startTime"] <= r["t"] <= q["endTime"]]


def test_hourly_windows_use_the_moves_own_hours_and_recompute() -> None:
    c = {"BTC": _candles(1, -4.0), "ETH": _candles(1, 3.0)}
    res = TA.call_tool("calc.related_windows", {"coin": "BTC", "end": END.isoformat(), "hours": 4, "related": "ETH,SOL"}, ctx=Ctx({}, c))
    it = res["data"]["related"][0]
    assert it["series"] == "ETH" and it["stats"]["rel"] == "diverged" and it["stats"]["t_end"] - it["stats"]["t_start"] == 4 * H
    assert res["data"]["skipped"][0]["series"] == "SOL"
    mixed = [dict(r) for r in _candles(1, 3.0)]
    for i, r in enumerate(mixed):
        r["c"] *= 1.03 if i < 700 and (i // 4) % 5 == 1 else 1.0  # agrees with Bitcoin most of the time, not always: a misaligned recompute gives another share
    c["ETH"] = mixed
    it = TA.call_tool("calc.related_windows", {"coin": "BTC", "end": END.isoformat(), "hours": 4, "related": "ETH"}, ctx=Ctx({}, c))["data"]["related"][0]
    assert 50 < it["numbers"]["same"]["value"] < 100
    src = FC.Source(HlFetch(c))
    for num in it["numbers"].values():
        assert src.eval(num["recipe"]) == pytest.approx(num["value"], rel=1e-6)


# --- the plan, the case, the post ----------------------------------------------------------------------------------------------------------


class Tools(FakeTools):
    """FakeTools plus the related read: Brent against WTI's +2.5%, with the values a fresh read returns."""

    def __init__(self, sign: int = 1, last: float = -1.5) -> None:
        super().__init__()
        self.sign, self.last = sign, last

    def call_tool(self, name: str, args: dict[str, Any], *, budget: Any = None) -> dict[str, Any]:
        if name != "calc.related_moves":
            return super().call_tool(name, args, budget=budget)
        self.calls.append((name, args))
        s = {WTI: _walk(1, 2.5, start=40.0), BRENT: _walk(self.sign, self.last)}
        k = 61.25 / s[WTI][-1][1]  # the same WTI close as the history read
        s[WTI] = [(d, v * k) for d, v in s[WTI]]
        for key, rows in s.items():
            self.values[key] = {d.isoformat(): v for d, v in rows}
        return TA.call_tool(name, {**args, "related": BRENT}, ctx=Ctx(s))


def _run(db: Session, tools: Any) -> InvCase:
    c, _ = INV.open_case(db, _release(), origin="calendar", now=NOW)
    INV.run_case(db, c, ctx=FakeCtx(), tools=tools, now=NOW, fresh=Fresh(tools))
    return c


def test_the_plan_reads_related_markets_for_moves_releases_and_market_findings() -> None:
    def args(trig: dict[str, Any], tool: str) -> dict[str, Any]:
        return dict(INV.plan(InvCase(trigger=trig, asset_class=trig["cls"])))[tool]
    mv = {**_move("NVDA", "xyz:NVDA", "stocks"), "peers": ["xyz:AMD", "xyz:NVDA"]}
    got = args(mv, "calc.related_windows")
    assert got["related"].split(",") == ["xyz:AMD", "xyz:SP500", "xyz:XYZ100"] and got["hours"] == 4 and got["end"] == mv["t_end"]
    rel = args(_release("fed"), "calc.related_moves")
    assert rel["at"] == _release("fed")["at"] and rel["series"] == "fred:DGS2" and "fred:DGS2" not in rel["related"]
    f = args({"kind": "finding", "family": "market", "detector": "abnormal_move", "subject": WTI, "series": [WTI], "cls": "oil", "day": str(DAY)},
             "calc.related_moves")
    assert f["series"] == WTI and BRENT in f["related"].split(",")


@pytest.mark.parametrize("subject,coin,cls", [("EURUSD", "xyz:EUR", "fx"), ("GOLD", "xyz:GOLD", "metals"), ("WTI", "xyz:CL", "energy"),
                                              ("NVDA", "xyz:NVDA", "stocks"), ("BTC", "BTC", "crypto")])
def test_every_planned_read_fits_the_case_budget(subject: str, coin: str, cls: str) -> None:
    t = _move(subject, coin, cls)
    p = INV.plan(InvCase(trigger=t, asset_class=t["cls"]))
    assert len(p) < INV.BUDGET["tools_max"] and len(p) + 1 <= INV.BUDGET["steps_max"]
    assert all(not TA.check_args(TA.SPEC_BY_NAME[tool], a) for tool, a in p)


def test_a_divergence_is_written_as_measured_with_its_history_and_never_as_a_cause(db: Session) -> None:
    c = _run(db, t := Tools())
    d = INV.chosen_draft(db, c.id)
    assert c.status == "verified", (c.error, d and d.problems)
    ev = INV._evidence(db, c)
    f, _ = INV.build_finding(db, c, ev, c.catalyst)
    said = [x for x in (f.text(i) for i in range(len(f.templates))) if "Brent" in x and "the two moved the same way" in x]
    assert said and "Brent crude fell 1.5% the same day, though the two moved the same way on 100% of recent shared trading days." in said[0]
    assert not WR.CAUSAL.search(said[0].split("Brent", 1)[1]) and not WR.MARKET_CAUSE.search(said[0])
    chk = FC.check(f, said[0], Fresh(t))
    assert chk["ok"] and {"cpct", "csame"} <= {r["key"] for r in chk["numbers"]}
    assert "Brent crude: diverged from the usual pattern" in c.stages["connect"]["note"]


def test_the_cross_market_hypothesis_follows_the_measured_relations(db: Session) -> None:
    def status(rels: list[str]) -> str:
        db.query(InvEvidence).delete()
        c, _ = INV.open_case(db, _move(), origin="lane", now=NOW)
        c.status = "investigating"
        c.hypotheses = INV.hypotheses_for(c.trigger)
        for i, r in enumerate(rels):
            for name, v in (("pct", -1.0), ("same", 90.0)):
                db.add(InvEvidence(case_id=c.id, step_id=i, kind="number", role="supports", claim=f"C{i}: x", source_key="hyperliquid", value=v, recipe=FC.const(v),
                                   why=TA.ev_why("calc.related_windows", name, {"rel": r, "w": "h"})))
        db.flush()
        INV.conclude(db, c, {"catalyst_evidence": None}, ctx=FakeCtx(), now=NOW)
        return next(h["status"] for h in c.hypotheses if "cross-market" in h["text"])
    assert status(["together", "together", "diverged"]) == "supported"
    assert status(["diverged", "together"]) == "refuted"


def test_a_related_figure_brings_its_source_into_the_licence_gate(db: Session) -> None:
    c = _run(db, Tools())
    ev = INV._evidence(db, c)
    for e in ev:
        if TA.ev_meta(e).get("tool") == "calc.related_moves":
            e.source_key = "hyperliquid"
    base, _ = INV.build_finding(db, c, ev, c.catalyst)
    assert "hyperliquid" in base.sources
    import dataclasses

    plain = dataclasses.replace(base, sources=["eia"])
    numbers, words, _ = WR.facts(c.trigger, ev, plain)
    key = next(k for k, v in numbers.items() if v.get("source") == "hyperliquid" and not k.endswith("_abs"))
    assert "hyperliquid" in WR.finding(c, plain, numbers, words, "x {%s}." % key, []).sources
    assert WR.finding(c, plain, numbers, words, "x {lvl}.", []).sources == ["eia"]


def test_the_writer_sees_the_connections_and_may_claim_only_the_measured_one(db: Session) -> None:
    c = _run(db, Tools())
    ev = INV._evidence(db, c)
    base, _ = INV.build_finding(db, c, ev, c.catalyst)
    pay = WR.payload(c, ev, base)
    assert "CONNECTIONS (same window, measured; never a cause): Brent crude DIVERGED" in pay["user"]
    numbers, words, _ = WR.facts(c.trigger, ev, base)

    def probs(body: str) -> list[str]:
        return WR.validate({"headline": "{name} rose {chg} on {rday}", "body": body}, numbers, words, [], False)[2]
    assert probs("{cname} fell {cpct}, diverging from its usual pattern.") == []
    assert any("move together" in p for p in probs("{cname} fell {cpct}, as it usually does."))
    assert any("divergence" in p for p in probs("Crude diverged from stocks, closing at {lvl}."))
    for cause in ("dragged down by crude", "which lifted energy", "pulling it lower", "in sympathy"):
        assert any("co-movement" in p for p in probs("{cname} fell {cpct}, " + cause + ".")), cause


def test_the_sweep_names_an_unexpected_movers_peers_by_class_and_volume() -> None:
    rows = [{"coin": c, "dex": "xyz" if ":" in c else "", "vol": v} for c, v in
            (("xyz:HIMS", 5e6), ("xyz:NVDA", 9e7), ("xyz:AMD", 4e7), ("xyz:TSLA", 6e7), ("xyz:GOLD", 9e9), ("BTC", 9e9))]
    assert W.peers(rows[0], rows) == ["xyz:NVDA", "xyz:TSLA"]


# --- the evidence record stays whole -----------------------------------------------------------------------------------------------------


def test_the_reads_record_is_never_cut_into_broken_json() -> None:
    st = {"pct": -5.5812345678, "z": 1.312345678, "since": "2026-11-09", "share": 4.421234567, "window_days": 2503, "window_from": "2016-12-12",
          "prev_day": "2026-12-08", "extra": "y" * 60, "more": "z" * 60}
    e = SimpleNamespace(why=TA.ev_why("calc.move_history", "pct", st))
    assert len(e.why) <= 300 and TA.ev_meta(e)["name"] == "pct" and TA.ev_meta(e)["stats"]["prev_day"] == "2026-12-08"
    cut = SimpleNamespace(why='{"tool": "calc.cross_move", "name": "pct", "stats": {"pct": -5.58, "since": "2026-11-09", "prev_day": "2026-12-08", "sha')
    assert TA.ev_meta(cut) == {"tool": "calc.cross_move", "name": "pct", "stats": {"pct": -5.58, "since": "2026-11-09", "prev_day": "2026-12-08"}}


def test_a_verified_figure_keeps_its_name_and_unit_for_the_evidence_writer(db: Session) -> None:
    c = _run(db, Tools())
    for e in db.scalars(select(InvEvidence).where(InvEvidence.case_id == c.id, InvEvidence.verified.is_(True))):
        assert TA.ev_meta(e).get("name")
    assert INV.build_finding(db, c, INV._evidence(db, c), c.catalyst)[0] is not None
