"""The investigation loop (Milestone 1, shadow): persistent cases, the deterministic planner, the catalyst ordering rule, the verification
gate, no-new-numbers on model text, a fake-model tool-calling loop, the Admin routes and the off switch. TEST FIXTURES only: fake tools and
made-up values; nothing reaches the network."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.growth import factcheck as FC
from app.intel import channel, think as TH
from app.intel import investigate as INV
from app.intel import tools_adapter as TA
from app.models.investigations import InvCase, InvDraft, InvEvidence, InvStep

NOW = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
RELEASE_AT = "2026-12-10T15:30:00+00:00"


class FakeCtx:
    """series() for the finding's chart and photo() for the draft's picture; nothing else is read."""

    def photo(self, key: str, used: set[str]) -> Any:
        from PIL import Image

        url = f"https://upload.wikimedia.org/{key}.jpg"
        return None if url in used else (Image.effect_noise((1600, 1067), 60).convert("RGB"), {
            "url": url, "licence": "CC BY 2.0", "credit": "Photo: A. Person / Wikimedia Commons (CC BY 2.0)", "photo": {"provider": "wikimedia"}})

    def series(self, key: str) -> list[tuple[date, float]]:
        return [(date(2026, 10, 1) + timedelta(days=i), 60 + (i % 7) * 0.5) for i in range(71)]


def _prev_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


class FakeTools:
    """A tools backend with the contract's two calls. Each move read carries the recipe the real one does (FC.recipe_for of the day and of
    the previous observation: the verifier recomputes it AND reads its dates), and records the values a fresh read must return.
    recipe_value: the fresh read disagrees with what the tool reported (the figure does not recompute)."""

    def __init__(self, *, recipe_value: float | None = None, fail: set[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.recipe_value = recipe_value
        self.fail = fail or set()
        self.values: dict[str, dict[str, float]] = {}  # series key -> {day: value} as a fresh read would find it

    def list_tools(self, use: str = "investigate", settings: Any = None) -> list[dict[str, Any]]:
        return TA.list_tools(use)

    def call_tool(self, name: str, args: dict[str, Any], *, budget: Any = None) -> dict[str, Any]:
        self.calls.append((name, args))
        if budget is not None and budget.left():
            return {"ok": False, "error": "budget", "data": None}
        if name in self.fail:
            return {"ok": False, "error": "HTTP 503", "data": None, "source_key": "fred"}
        base = {"ok": True, "source_key": "fred", "url": "https://fred.stlouisfed.org/", "fetched_at": NOW.isoformat(), "licence_class": "public_domain",
                "rows_count": 3}
        if name in ("calc.move_history", "calc.cross_move"):
            series = args["series"]
            day = date.fromisoformat(str(args["day"])[:10])
            d0 = _prev_weekday(day)
            pct = 2.5 if name == "calc.move_history" else -0.8
            level = 61.25 if name == "calc.move_history" else 65.1
            prev = level / (1 + pct / 100)
            fresh_level = level * 1.05 if (self.recipe_value is not None and name == "calc.move_history") else level
            self.values.setdefault(series, {}).update({day.isoformat(): fresh_level, d0.isoformat(): prev})
            return {**base, "data": {"series": series, "source": "fred", "day": day.isoformat(),
                                     "stats": {"pct": pct, "z": 2.4, "since": "2026-03-02", "share": None, "prev_day": d0.isoformat()},
                                     "numbers": {"pct": {"value": pct, "recipe": FC.op("pct", FC.recipe_for(series, day), FC.recipe_for(series, d0))},
                                                 "level": {"value": level, "recipe": FC.recipe_for(series, day)}}}}
        if name.startswith("calendar."):
            return {**base, "data": {"events": [{"kind": "fed", "title": "Federal Reserve issues FOMC statement", "at": "2026-12-10T19:00:00+00:00",
                                                 "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261210a.htm"}]}}
        return {**base, "data": {"points": [["2026-12-09", 60.0], ["2026-12-10", 61.25]], "last": ["2026-12-10", 61.25]}}


class Fresh:
    """The verifier's fresh read, served from what FakeTools reported (FRED's CSV); no network."""

    def __init__(self, tools: FakeTools) -> None:
        self.tools = tools

    def text(self, url: str) -> str:
        sid = url.rsplit("id=", 1)[1]
        rows = sorted((self.tools.values.get(f"fred:{sid}") or {}).items())
        return "observation_date," + sid + "\n" + "".join(f"{d},{v}\n" for d, v in rows)

    def json(self, url: str) -> Any:
        return {}


def _release(cal: str = "eia_wpsr") -> dict[str, Any]:
    return INV.release_trigger({"cal": cal, "title": "Weekly Petroleum Status Report", "url": "https://www.eia.gov/petroleum/supply/weekly/",
                                "at": RELEASE_AT, "source": "eia"})


def _move(subject: str = "BTC", coin: str = "BTC", cls: str = "crypto", direction: str = "down") -> dict[str, Any]:
    inst = SimpleNamespace(key=subject, coin=coin, name=subject, cls=cls)
    pct = -4.0 if direction == "down" else 4.0
    return INV.lane_trigger(inst, pct=pct, hours=4, t_start=NOW - timedelta(hours=4), t_move=NOW, price=90000.0, ref=93750.0, line=3.0,
                            t_end_ms=int(NOW.timestamp() * 1000))


@pytest.fixture(autouse=True)
def _clean(db: Session) -> Any:
    yield
    for m in (InvDraft, InvEvidence, InvStep, InvCase):
        db.query(m).delete()
    db.commit()


# --- persistence, dedup, resume ------------------------------------------------------------------------------------------------------


def test_open_case_is_idempotent_and_lane_and_detector_share_a_key(db: Session) -> None:
    c1, new1 = INV.open_case(db, _move(), origin="lane", now=NOW)
    c2, new2 = INV.open_case(db, _move(), origin="lane", now=NOW)
    assert new1 and not new2 and c1.id == c2.id
    assert len(c2.trigger["seen"]) == 1
    assert c1.key == "move:BTC:2026-12-10:down"
    # the daily detector's abnormal move on the same asset, day and direction lands on the same case
    finding_trig = {"kind": "finding", "family": "market", "detector": "abnormal_move", "subject": "px:BTC:close", "day": "2026-12-10", "direction": "down",
                    "ref": "x"}
    assert INV.case_key(finding_trig) == c1.key
    # the other direction is a different case
    assert INV.case_key(_move(direction="up")) != c1.key


def test_cases_resume_after_a_restart(db: Session) -> None:
    c, _ = INV.open_case(db, _release(), origin="calendar", now=NOW)
    tools = FakeTools()
    answers = iter(["pending"])

    def thinker(pay: dict[str, Any]) -> Any:
        return next(answers, None)

    INV.run_case(db, c, ctx=FakeCtx(), thinker=thinker, model="fake", tools=tools, now=NOW)
    assert c.status == "investigating" and c.pending.get("since")
    assert tools.calls == []  # waiting for the worker: nothing called yet
    cid = c.id
    db.expunge_all()  # "restart": a fresh read of the stored case
    c = db.get(InvCase, cid)
    INV.run_case(db, c, ctx=FakeCtx(), thinker=lambda p: None, model="fake", tools=tools, now=NOW, fresh=Fresh(tools))
    assert c.status in ("verified", "rejected")
    names = [n for n, _ in tools.calls]
    assert len(names) == len(set(names))  # every planned step once
    steps = list(db.scalars(select(InvStep).where(InvStep.case_id == cid)))
    assert [s.n for s in steps] == sorted(s.n for s in steps)


def test_budget_stops_the_loop(db: Session) -> None:
    c, _ = INV.open_case(db, _move("EURUSD", "xyz:EUR", "fx_eur"), origin="lane", now=NOW)
    c.budget = {**c.budget, "tools_max": 2}
    db.commit()
    tools = FakeTools()
    INV.run_case(db, c, ctx=FakeCtx(), tools=tools, now=NOW, fresh=Fresh(tools))
    assert len(tools.calls) == 2
    rules = [s for s in db.scalars(select(InvStep).where(InvStep.case_id == c.id)) if s.kind == "rule"]
    assert rules and "stopped" in rules[0].summary and "tool budget" in rules[0].summary
    assert c.status == "rejected"  # the window move was never re-read: no draft


# --- the deterministic planner ---------------------------------------------------------------------------------------------------------


def _case(trig: dict[str, Any]) -> InvCase:
    return InvCase(trigger=trig, asset_class=trig["cls"])


def test_deterministic_planner_by_anomaly_type() -> None:
    fx = [t for t, _ in INV.plan(_case(_move("EURUSD", "xyz:EUR", "fx_eur")))]
    assert fx[0] == "calc.window_history" and "ecb.fx" in fx and "calendar.ecb" in fx and "calendar.fed" in fx and "cftc.cot" in fx
    oil = [t for t, _ in INV.plan(_case(_move("WTI", "xyz:CL", "energy")))]
    assert "calendar.eia_petroleum" in oil and ("fred.series") in oil
    stock = [t for t, _ in INV.plan(_case(_move("NVDA", "xyz:NVDA", "stocks")))]
    assert stock[:3] == ["calc.window_history", "sec.filings", "edgar.search"] and "calendar.fed" in stock
    crypto = INV.plan(_case(_move()))
    assert [t for t, _ in crypto][:2] == ["calc.window_history", "market_memory.candles"] and crypto[1][1]["coin"] == "ETH"
    assert [t for t, _ in INV.plan(_case(_release("fed")))] == ["fred.series", "calc.move_history", "calc.cross_move", "calc.related_moves"]
    eia = INV.plan(_case(_release("eia_wpsr")))
    assert eia[0] == ("calc.move_history", {"series": "fred:DCOILWTICO", "day": "2026-12-10"})


# --- catalyst ordering -------------------------------------------------------------------------------------------------------------------


def test_catalyst_only_if_released_before_the_move(db: Session) -> None:
    c, _ = INV.open_case(db, _move("EURUSD", "xyz:EUR", "fx_eur", "up"), origin="lane", now=NOW)
    st = InvStep(case_id=c.id, n=1, at=NOW, kind="tool", actor="t", tool="calendar.ecb", args={})
    db.add(st)
    db.flush()
    ecb = "https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp.en.html"
    res = {"ok": True, "source_key": "ecb", "data": {"events": [
        {"kind": "ecb", "title": "Monetary policy decisions", "at": (NOW - timedelta(hours=2)).isoformat(), "url": ecb},  # inside the window: catalyst
        {"kind": "ecb", "title": "Monetary policy decisions (later)", "at": (NOW + timedelta(hours=3)).isoformat(), "url": ecb},  # after: context
        {"kind": "ecb", "title": "Speech", "at": (NOW - timedelta(days=2)).isoformat(), "url": ecb},  # before the window
        {"kind": "ecb", "title": "Mirror copy", "at": (NOW - timedelta(hours=1)).isoformat(), "url": "https://example.com/ecb"},  # not primary: lead
    ]}}
    ev = INV.evidence_from(db, c, st, res, NOW)
    roles = {e.claim: (e.role, e.why) for e in ev}
    assert roles["Monetary policy decisions"][0] == "catalyst"
    assert roles["Monetary policy decisions (later)"] == ("context", "released after the move")
    assert roles["Speech"] == ("context", "released before the window")
    assert roles["Mirror copy"] == ("lead", "not a primary-source URL")
    cat = INV.choose_catalyst(c, ev, None)
    assert cat["status"] == "verified" and cat["title"] == "Monetary policy decisions"
    none = INV.choose_catalyst(c, [e for e in ev if e.role != "catalyst"], None)
    assert none["status"] == "none confirmed" and none["leads"][0]["title"] == "Mirror copy"


# --- verification gate ------------------------------------------------------------------------------------------------------------------


def test_verified_numbers_make_a_draft_with_a_chart(db: Session) -> None:
    c, _ = INV.open_case(db, _release(), origin="calendar", now=NOW)
    INV.run_case(db, c, ctx=FakeCtx(), tools=(_t := FakeTools()), now=NOW, fresh=Fresh(_t))
    d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id))
    assert c.status == "verified", (c.error, d and d.problems)
    assert d.verified and d.chart_png and d.chart_png[:4] == b"\x89PNG"
    assert "2.5%" in d.body and "the EIA's weekly petroleum report" in d.body
    assert all(r["ok"] for r in d.numbers if r.get("method") == "recipe")
    assert c.catalyst["status"] == "verified" and c.stages["publish"]["note"].startswith("preview only")
    ev = [e for e in db.scalars(select(InvEvidence).where(InvEvidence.case_id == c.id)) if e.kind == "number" and e.verified]
    assert ev and all(e.recomputed is not None for e in ev)


def test_a_number_that_does_not_recompute_blocks_the_draft(db: Session) -> None:
    c, _ = INV.open_case(db, _release(), origin="calendar", now=NOW)
    INV.run_case(db, c, ctx=FakeCtx(), tools=(_t := FakeTools(recipe_value=9.9)), now=NOW, fresh=Fresh(_t))
    d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id))
    assert c.status == "rejected" and d is not None and not d.verified
    assert c.stages["publish"]["note"] == "preview only: not verified" or "blocked" in c.stages["publish"]["note"]
    assert any(e.verified is False for e in db.scalars(select(InvEvidence).where(InvEvidence.case_id == c.id)))


def test_llm_polish_with_a_new_number_is_refused(db: Session) -> None:
    assert TH.new_numbers("Oil jumped 7% after the EIA report", "WTI crude rose 2.5% to $61.25 a barrel.") == ["7"]
    assert TH.new_numbers("WTI up 2.5% to $61.25", "WTI crude rose 2.5% to $61.25 a barrel.") == []
    c, _ = INV.open_case(db, _release(), origin="calendar", now=NOW)
    INV.run_case(db, c, ctx=FakeCtx(), tools=(_t := FakeTools()), now=NOW, fresh=Fresh(_t), polish=lambda h, t: "Oil soared 7% on the report")
    d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id))
    assert d.writer == "template" and "7%" not in d.headline


# --- the model's side: fake tool-calling loop ---------------------------------------------------------------------------------------------


def test_fake_model_drives_the_loop_and_cannot_skip_checks_or_invent(db: Session) -> None:
    c, _ = INV.open_case(db, _release("fed"), origin="calendar", now=NOW)
    seen: list[dict[str, Any]] = []
    script = iter([
        {"name": "not.a.tool", "arguments": {}},  # refused: never offered
        {"name": "calc.move_history", "arguments": {"series": "fred:DGS2", "day": "2026-12-10"}},  # native tool call
        {"name": "conclude", "arguments": {"catalyst_evidence": None, "confidence": "high", "summary": "yields fell 5bp"}},
    ])

    def thinker(pay: dict[str, Any]) -> Any:
        seen.append(pay)
        return next(script, {"action": "conclude", "catalyst_evidence": None})

    tools = FakeTools()
    INV.run_case(db, c, ctx=FakeCtx(), thinker=thinker, model="fake", tools=tools, now=NOW, fresh=Fresh(tools))
    steps = list(db.scalars(select(InvStep).where(InvStep.case_id == c.id).order_by(InvStep.n)))
    assert steps[0].kind == "think" and not steps[0].ok and "not offered" in steps[0].summary
    assert any(s.kind == "think" and s.ok and s.tool == "calc.move_history" for s in steps)
    assert "llm:fake" in c.planner
    assert seen[0]["tools"] and seen[0]["purpose"] == "intel.think" and "conclude" in [t["function"]["name"] for t in seen[0]["tools"]]
    # the model concluded early: the required history check still ran
    assert any(n == "calc.move_history" for n, _ in tools.calls)
    assert c.status == "verified", (c.error, [(s.kind, s.tool, s.summary) for s in steps])


def test_validate_refuses_bad_actions() -> None:
    specs = TA.list_tools()
    with pytest.raises(ValueError):
        TH.validate({"action": "call", "tool": "fred.series", "args": {"nope": 1}}, specs)
    with pytest.raises(ValueError):
        TH.validate({"action": "conclude", "catalyst_evidence": 99}, specs, candidates={1})
    with pytest.raises(ValueError):
        TH.validate({"action": "call", "tool": "fred.series", "args": {"series_id": "DGS2"}}, specs, done={"fred.series" + '{"series_id": "DGS2"}'})
    ok = TH.validate({"action": "conclude", "catalyst_evidence": 1, "summary": "yield fell 5bp", "hypotheses": [{"text": "a rate decision"}]}, specs, candidates={1})
    assert ok["summary"] == "" and ok["hypotheses"][0]["text"] == "a rate decision"  # free text with digits is dropped


def test_channel_accepts_the_think_kind() -> None:
    assert "intel.think" in channel.KINDS and "intel.think" in channel.CHAT_KINDS
    assert channel.validate_output("intel.think", {"name": "fred.series", "arguments": {}}) == {"name": "fred.series", "arguments": {}}
    with pytest.raises(channel.ChannelError):
        channel.validate_output("intel.think", ["not", "an", "object"])


def test_lane_hook_is_off_by_default(db: Session) -> None:
    from app.config.settings import get_settings

    assert get_settings().intel_investigate == "off"
    move = SimpleNamespace(inst=SimpleNamespace(key="BTC", coin="BTC", name="Bitcoin", cls="crypto"), window="4h", pct=-4.0, ref_at=NOW, price=1.0, ref=1.0, line=3.0)
    assert INV.offer_lane_moves(db, get_settings(), [move], NOW) == []
    assert INV.tick(db, get_settings(), NOW) == {"skipped": "intel_investigate off"}
    assert db.query(InvCase).count() == 0


# --- Admin routes ------------------------------------------------------------------------------------------------------------------------


def test_routes_dashboard_case_chart_and_review(client: TestClient, db: Session) -> None:
    c, _ = INV.open_case(db, _release(), origin="calendar", now=NOW)
    INV.run_case(db, c, ctx=FakeCtx(), tools=(_t := FakeTools()), now=NOW, fresh=Fresh(_t))
    d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id))
    b = client.get("/api/intel/investigations/dashboard").json()
    assert b["publishing"].startswith("private preview") and b["counts"]["verified"] == 1 and b["posts"][0]["id"] == c.id
    assert "learn" in b["stages"] and any(s["tool"] == "calc.move_history" and s["health"] == "ok" for s in b["sources"])
    assert client.get("/api/intel/investigations/cases").json()["cases"][0]["planner"] == "deterministic"
    det = client.get(f"/api/intel/investigations/cases/{c.id}").json()
    assert det["drafts"][0]["has_chart"] and det["steps"] and det["evidence"]
    png = client.get(f"/api/intel/investigations/drafts/{d.id}/chart.png")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert client.post(f"/api/intel/investigations/drafts/{d.id}/review", json={"verdict": "rejected"}).status_code == 422  # a reason is required
    r = client.post(f"/api/intel/investigations/drafts/{d.id}/review", json={"verdict": "good"})
    assert r.status_code == 200 and r.json()["published"] is False
    db.expire_all()
    assert db.get(InvDraft, d.id).review == "good" and db.get(InvCase, c.id).stages["learn"]["note"] == "owner: good"
    assert client.get("/api/intel/investigations/cases/999999").status_code == 404


# --- the reference worker --------------------------------------------------------------------------------------------------------------


def test_reference_worker_parses_native_tool_calls_and_signs_like_the_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("intel_think_worker", Path(__file__).resolve().parents[2] / "scripts" / "intel_think_worker.py")
    W = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(W)
    sent: list[dict[str, Any]] = []

    def fake_post(url: str, body: dict[str, Any], headers: Any = None, timeout: float = 0) -> tuple[int, Any]:
        sent.append(body)
        return 200, {"message": {"content": "", "tool_calls": [{"function": {"name": "fred.series", "arguments": {"series_id": "DGS2"}}}]},
                     "prompt_eval_count": 10, "eval_count": 5}

    monkeypatch.setattr(W, "_post", fake_post)
    pay = TH.payload({"id": 1, "question": "q", "trigger": {}, "asset_class": "macro", "hypotheses": []}, [], [], TA.list_tools())
    out = W.think_once(pay, model="fake")
    assert out == {"name": "fred.series", "arguments": {"series_id": "DGS2"}, "_tokens": 15}
    assert sent[0]["tools"] == pay["tools"] and sent[0]["think"] is False
    out.pop("_tokens")
    assert TH.validate(out, TA.list_tools())["tool"] == "fred.series"
    # the signature is the channel's: HMAC(token, "<id>\n<nonce>\n" + canonical JSON)
    import hashlib
    import hmac

    obj = {"output": out}
    assert W.sign("pci_x", 7, "n1", obj) == hmac.new(b"pci_x", b"7\nn1\n" + W.canonical(obj), hashlib.sha256).hexdigest()


def test_think_only_token_claims_intel_think_jobs_only(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib

    from app.config.settings import get_settings
    from app.intel import router
    from app.models.intel import IntelJob, IntelWorker

    s = get_settings()
    spark = "pci_" + "s" * 43
    monkeypatch.setattr(s, "intel_enabled", True)
    monkeypatch.setattr(s, "intel_worker_token_sha256", hashlib.sha256(("pci_" + "p" * 43).encode()).hexdigest())
    monkeypatch.setattr(s, "intel_think_token_sha256", hashlib.sha256(spark.encode()).hexdigest())
    monkeypatch.setattr(s, "anthropic_api_key", None)
    h = {"Authorization": f"Bearer {spark}"}
    try:
        assert client.post("/api/intel-worker/heartbeat", json={"models": ["qwen3.8:27b"]}, headers=h).status_code == 200
        other = router.enqueue(db, "growth.write", {"text": "hello", "system": "s", "user": "u", "schema": {}}, "slot")
        pay = TH.payload({"id": 1, "question": "q", "trigger": {}, "asset_class": "macro", "hypotheses": []}, [], [], TA.list_tools())
        mine = router.enqueue(db, "intel.think", pay, "bulk", key="inv:1")
        assert other is not None and mine is not None
        r = client.post("/api/intel-worker/claim", json={"max": 4}, headers=h)
        assert r.status_code == 200, r.text
        got = r.json()["jobs"]
        assert [j["kind"] for j in got] == ["intel.think"] and got[0]["tools"] and got[0]["messages"]
        assert db.get(IntelJob, other.id).status == "queued"
        res = {"output": {"name": "fred.series", "arguments": {"series_id": "DGS2"}}, "model": "qwen3.8:27b", "seconds": 1.0}
        r = client.post(f"/api/intel-worker/jobs/{got[0]['id']}/result", headers=h,
                        json={"nonce": got[0]["nonce"], "signature": channel.sign(spark, got[0]["id"], got[0]["nonce"], res), "result": res})
        assert r.status_code == 200, r.text
    finally:
        db.query(IntelJob).delete()
        db.query(IntelWorker).delete()
        db.commit()


def test_a_full_text_hit_is_never_the_catalyst(db: Session) -> None:
    c, _ = INV.open_case(db, _move("NVDA", "xyz:NVDA", "stocks", "up"), origin="lane", now=NOW)
    st = InvStep(case_id=c.id, n=1, at=NOW, kind="tool", actor="t", tool="edgar.search", args={})
    db.add(st)
    db.flush()
    res = {"ok": True, "source_key": "sec_edgar", "data": {"events": [{"kind": "efts", "title": "Some Other Co 6-K", "at": (NOW - timedelta(hours=1)).isoformat(),
                                                                         "url": "https://www.sec.gov/Archives/edgar/data/1/x.htm"}]}}
    ev = INV.evidence_from(db, c, st, res, NOW)
    assert ev[0].role == "lead" and "full-text" in ev[0].why
    assert INV.choose_catalyst(c, ev, None)["status"] == "none confirmed"


def test_the_real_data_sources_layer_drops_in_behind_the_same_two_functions() -> None:
    """app.datasources.tools (owner/feat/intel-ds) combined with the adapter: its extra tools are offered, the adapter's recipe-carrying tools
    stay local, and the real layer's numbers never reach a draft (no recipe)."""
    got: list[tuple[str, Any]] = []

    class FakeDS:
        @staticmethod
        def list_tools(use: str = "investigate", *, db: Any = None, settings: Any = None) -> list[dict[str, Any]]:
            return [{"name": "fred.series", "description": "", "parameters": {}, "source_key": "fred", "licence_class": "public_domain"},
                    {"name": "world_bank.series", "description": "", "parameters": {"type": "object"}, "source_key": "world_bank", "licence_class": "cc_by"}]

        @staticmethod
        def call_tool(name: str, args: dict[str, Any], *, budget: Any, db: Any = None, settings: Any = None, fetch: Any = None) -> dict[str, Any]:
            got.append((name, budget))
            return {"ok": True, "data": {"rows": [{"date": "2025", "value": 1.0}], "numbers": {"last": {"value": 1.0}}}, "rows_count": 1,
                    "source_key": "world_bank", "url": "https://data.worldbank.org/", "fetched_at": None, "licence_class": "cc_by", "recipe": {}, "error": None}

    comb = TA.Combined(FakeDS)
    names = [t["name"] for t in comb.list_tools("investigate")]
    assert names.count("fred.series") == 1 and "world_bank.series" in names and "calc.window_history" in names
    b = TA.Budget(tools_max=8)
    b.tools = 3
    res = comb.call_tool("world_bank.series", {"indicator": "NY.GDP.MKTP.CD"}, budget=b)
    assert res["ok"] and "numbers" not in res["data"] and got == [("world_bank.series", {"max_calls": 5})]


def test_headline_is_not_cut_at_abbreviations() -> None:
    from app.intel.investigate import _first_sentence as f

    t = "Hyperliquid's Tesla perpetual fell 10.8% since the previous U.S. close to $366.21 by 20:00 UTC on Dec 7, 2026. It came after Tesla, Inc.'s SEC filing."
    assert f(t) == "Hyperliquid's Tesla perpetual fell 10.8% since the previous U.S. close to $366.21 by 20:00 UTC on Dec 7, 2026."
    assert f("The average interest rate the U.S. Treasury pays is 3.4%. More.") == "The average interest rate the U.S. Treasury pays is 3.4%."
    assert f("One line only") == "One line only"


def test_backend_finds_the_installed_data_sources_layer_and_combines_it(db: Session) -> None:
    """Integration (owner/release/intel-m1): app.datasources.tools is installed, so backend() is the Combined wrapper around it, not the
    adapter alone; the real layer's catalogue is reachable through it and the adapter's recipe-carrying tools are still offered once."""
    from app.datasources import tools as ds

    b = TA.backend()
    assert isinstance(b, TA.Combined) and b.ds is ds
    names = [t["name"] for t in b.list_tools("investigate", db=db)]
    assert len(names) == len(set(names))
    assert {t["name"] for t in TA.list_tools("investigate")} <= set(names)
    real = {t["name"] for t in ds.list_tools(use="investigate", db=db)}
    assert real <= set(names)


# --- TEMPORAL_EVIDENCE_V1: "after the release" only from a move that spans it -------------------------------------------------------------
# Case 69 of the 2026-12-18 AI shadow run: "After the ECB's monetary policy decision on Dec 17, 2026, the euro's ECB reference rate rose 0.1%
# to 1.0711 dollars." The model read the reference rate OF Dec 17, set at 14:10 CET, five minutes BEFORE the 14:15 CET decision; the
# deterministic planner (first observation after the release: Dec 18) had correctly found no reaction yet. The writer took the model's read.

ECB_AT = "2026-12-17T13:15:00+00:00"  # 14:15 CET
EURUSD = "ecb:EXR.D.USD.EUR.SP00.A"
LATER = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)


def _ecb_release() -> dict[str, Any]:
    return INV.release_trigger({"cal": "ecb", "title": "Monetary policy decisions", "url": "https://www.ecb.europa.eu/press/pr/date/2026/html/x.en.html",
                                "at": ECB_AT, "source": "ecb"})


def _scripted(*calls: dict[str, Any]) -> Any:
    it = iter([*calls, {"name": "conclude", "arguments": {"catalyst_evidence": None, "confidence": "high", "summary": "the euro rose"}}])
    return lambda pay: next(it, {"action": "conclude", "catalyst_evidence": None})


def test_case_69_a_rate_fixed_before_the_decision_is_never_written_as_after_it(db: Session) -> None:
    c, _ = INV.open_case(db, _ecb_release(), origin="calendar", now=LATER)
    tools = FakeTools(fail={"calc.move_history"} - {"x"})  # the deterministic read of Dec 18 is not there yet (as on 2026-12-18)
    tools.fail = set()
    only_dec17 = FakeTools()
    real = only_dec17.call_tool

    def call(name: str, args: dict[str, Any], *, budget: Any = None) -> dict[str, Any]:
        if name == "calc.move_history" and args.get("day") != "2026-12-17":
            return {"ok": False, "error": "KeyError: 'no observation on 2026-12-18'", "data": None, "source_key": "ecb"}
        return real(name, args, budget=budget)
    only_dec17.call_tool = call  # type: ignore[method-assign]
    think = _scripted({"name": "calc.move_history", "arguments": {"series": EURUSD, "day": "2026-12-17"}})
    INV.run_case(db, c, ctx=FakeCtx(), thinker=think, model="fake", tools=only_dec17, now=LATER, fresh=Fresh(only_dec17))
    assert c.status == "rejected"
    assert "observed at 2026-12-17 13:10 UTC, before the release at 2026-12-17 13:15 UTC" in (c.error or ""), c.error
    assert db.scalar(select(InvDraft).where(InvDraft.case_id == c.id)) is None


def test_when_both_reads_are_there_the_one_that_spans_the_release_is_written(db: Session) -> None:
    c, _ = INV.open_case(db, _ecb_release(), origin="calendar", now=LATER)
    tools = FakeTools()
    real = tools.call_tool

    def call(name: str, args: dict[str, Any], *, budget: Any = None) -> dict[str, Any]:
        r = real(name, args, budget=budget)
        if name == "calc.move_history" and args.get("day") == "2026-12-18":  # the read after the decision: the euro fell 0.3%
            r["data"]["numbers"]["pct"]["value"], r["data"]["numbers"]["level"]["value"] = -0.3, 1.0679
        return r
    tools.call_tool = call  # type: ignore[method-assign]
    think = _scripted({"name": "calc.move_history", "arguments": {"series": EURUSD, "day": "2026-12-17"}})  # the model's wrong day first
    INV.run_case(db, c, ctx=FakeCtx(), thinker=think, model="fake", tools=tools, now=LATER, fresh=Fresh(tools))
    assert [a["day"] for n_, a in tools.calls if n_ == "calc.move_history"] == ["2026-12-17", "2026-12-18"]  # + the required read
    d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id))
    assert d is not None, c.error
    assert "fell 0.3% to 1.0679 dollars" in d.body and "2.5%" not in d.body  # written from Dec 18, not from the Dec 17 fix
    assert "before the release" not in (c.error or "") and not any("temporal" in p for p in d.problems or [])


def _move_ev(key: str, day: date, prev: date) -> InvEvidence:
    return InvEvidence(kind="number", claim=f"{key}: move = 0.07", value=0.07, recipe=FC.op("pct", FC.recipe_for(key, day), FC.recipe_for(key, prev)),
                       why='{"tool": "calc.move_history", "name": "pct", "stats": {}}')


def test_spans_release_reads_each_series_own_observation_time() -> None:
    fomc = INV._utc("2026-12-09T19:00:00+00:00")  # 14:00 ET; the two-year yield is taken at 15:30 ET
    assert INV.spans_release(_move_ev("fred:DGS2", date(2026, 12, 9), date(2026, 12, 8)), fomc) == ""  # same day, and after: fine
    ecb = INV._utc(ECB_AT)
    assert "before the release" in INV.spans_release(_move_ev(EURUSD, date(2026, 12, 17), date(2026, 12, 16)), ecb)
    assert INV.spans_release(_move_ev(EURUSD, date(2026, 12, 18), date(2026, 12, 17)), ecb) == ""
    assert "does not span" in INV.spans_release(_move_ev(EURUSD, date(2026, 12, 21), date(2026, 12, 18)), ecb)  # both reads after it
    undated = InvEvidence(kind="number", claim=f"{EURUSD}: move = 0.07", value=0.07, recipe=FC.op("pct", FC.const(1.07), FC.const(1.06)),
                          why='{"tool": "calc.move_history", "name": "pct"}')
    assert "does not say which two observations" in INV.spans_release(undated, ecb)  # can't be shown in time: refused


def test_the_verifier_checks_the_draft_figures_whatever_wrote_them() -> None:
    from app.growth.findings import Finding, chart

    def draft(day: date, prev: date) -> Finding:
        chg = FC.checked({"value": 0.07, "text": "0.1%"}, FC.op("pct", FC.recipe_for(EURUSD, day), FC.recipe_for(EURUSD, prev)))
        return Finding(key="release:x", format="macro", detector="release_reaction", subject="ecb", headline="h", numbers={"chg": chg},
                       words={}, templates=["{chg}"], window=ECB_AT, series=[EURUSD], sources=["ecb"], as_of=date(2026, 12, 17),
                       calculation="", rarity=0.5, chart=chart("series_with_marker", "t", "t", [], sources=["ecb"], as_of=date(2026, 12, 17)))
    assert INV.release_window_problem(draft(date(2026, 12, 17), date(2026, 12, 16))).startswith("temporal:")
    assert INV.release_window_problem(draft(date(2026, 12, 18), date(2026, 12, 17))) == ""


def test_one_basis_point_is_singular(db: Session) -> None:
    """Case 70 of the AI shadow run read "rose 1 basis points"."""
    c, _ = INV.open_case(db, _release("fed"), origin="calendar", now=NOW)
    tools = FakeTools()
    real = tools.call_tool

    def call(name: str, args: dict[str, Any], *, budget: Any = None) -> dict[str, Any]:
        r = real(name, args, budget=budget)
        if name == "calc.move_history":
            day, d0 = r["data"]["day"], r["data"]["stats"]["prev_day"]
            r["data"]["numbers"]["pct"]["value"], r["data"]["numbers"]["level"]["value"] = (4.78 / 4.77 - 1) * 100, 4.78
            tools.values[args["series"]].update({day: 4.78, d0: 4.77})
        return r
    tools.call_tool = call  # type: ignore[method-assign]
    INV.run_case(db, c, ctx=FakeCtx(), tools=tools, now=NOW, fresh=Fresh(tools))
    d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id))
    assert d is not None and "rose 1 basis point to 4.78%" in d.body, (c.error, d and d.body)


def test_a_writer_that_let_the_wrong_day_through_is_still_stopped_by_the_verifier(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(INV, "spans_release", lambda e, at: "")  # a writer bug: every read "spans" the release
    c, _ = INV.open_case(db, _ecb_release(), origin="calendar", now=LATER)
    tools = FakeTools()
    real = tools.call_tool

    def call(name: str, args: dict[str, Any], *, budget: Any = None) -> dict[str, Any]:
        if name == "calc.move_history" and args.get("day") != "2026-12-17":
            return {"ok": False, "error": "KeyError: 'no observation on 2026-12-18'", "data": None, "source_key": "ecb"}
        return real(name, args, budget=budget)
    tools.call_tool = call  # type: ignore[method-assign]
    think = _scripted({"name": "calc.move_history", "arguments": {"series": EURUSD, "day": "2026-12-17"}})
    INV.run_case(db, c, ctx=FakeCtx(), thinker=think, model="fake", tools=tools, now=LATER, fresh=Fresh(tools))
    d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id))
    assert d is not None and not d.verified and c.status == "rejected"
    assert any(p.startswith("temporal:") and "observed before the release" in p for p in d.problems), d.problems


def _think_worker(monkeypatch: pytest.MonkeyPatch, num_ctx: str | None) -> Any:
    import importlib.util
    from pathlib import Path

    if num_ctx is None:
        monkeypatch.delenv("INTEL_NUM_CTX", raising=False)
    else:
        monkeypatch.setenv("INTEL_NUM_CTX", num_ctx)
    spec = importlib.util.spec_from_file_location("intel_think_worker", Path(__file__).resolve().parents[2] / "scripts" / "intel_think_worker.py")
    W = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(W)
    return W


@pytest.mark.parametrize("env,want", [(None, 8192), ("0", None), ("32768", 32768)])
def test_every_model_call_uses_one_context_size_so_ollama_never_reloads(monkeypatch: pytest.MonkeyPatch, env: str | None, want: int | None) -> None:
    """The 2026-12-18 shadow run alternated num_ctx 8192 (think) and 4096 (polish): Ollama reloaded qwen3.8:27b 134 times in 45 minutes."""
    W = _think_worker(monkeypatch, env)
    sent: list[dict[str, Any]] = []

    def fake_post(url: str, body: dict[str, Any], headers: Any = None, timeout: float = 0) -> tuple[int, Any]:
        sent.append(body)
        if body.get("format"):
            return 200, {"message": {"content": '{"action": "conclude"}'}}
        return 200, {"message": {"content": "no json here"}}

    monkeypatch.setattr(W, "_post", fake_post)
    W.think_once({"messages": [{"role": "user", "content": "q"}], "tools": [], "schema": {"type": "object"}}, model="fake")  # tool call + schema retry
    W.polish_once("Oil rose 2.5%", "Oil rose 2.5% to $61.25.", model="fake")
    assert len(sent) == 3
    assert {b["options"].get("num_ctx") for b in sent} == {want}


# --- the owner's rule (2026-12-18): deterministic detection and verification, the model investigates EVENTS and adds evidence -----------------


def _series_finding() -> dict[str, Any]:
    return {"kind": "finding", "family": "series", "detector": "real_price", "ref": "finding:real_price:APU0000711211:2026-11-01",
            "subject": "APU0000711211", "series": ["fred:APU0000711211"], "sources": ["bls"], "cls": "macro", "day": "2026-11-01",
            "headline": "A pound of bananas: $0.34 in 1980."}


@pytest.mark.parametrize("scope,trig,asks", [("events", _series_finding, False), ("events", lambda: _release("fed"), True),
                                             ("all", _series_finding, True), ("off", lambda: _release("fed"), False)])
def test_the_model_plans_only_the_cases_its_scope_allows(db: Session, scope: str, trig: Any, asks: bool) -> None:
    c, _ = INV.open_case(db, trig(), origin="detector", now=NOW)
    asked: list[Any] = []
    INV.run_case(db, c, ctx=FakeCtx(), thinker=lambda pay: asked.append(pay) or {"action": "conclude", "catalyst_evidence": None}, model="fake",
                 tools=(_t := FakeTools()), now=NOW, fresh=Fresh(_t), settings=SimpleNamespace(intel_ai_scope=scope))
    assert bool(asked) is asks and ("llm:fake" in (c.planner or "")) is asks
    policy = [s for s in db.scalars(select(InvStep).where(InvStep.case_id == c.id)) if s.actor == "policy"]
    assert (len(policy) == 1 and policy[0].summary.startswith("deterministic only:")) is (not asks)


def test_the_default_scope_is_events() -> None:
    from app.config.settings import Settings

    assert Settings.model_fields["intel_ai_scope"].default == "events"
    assert INV.ai_skip_reason(INV.InvCase(trigger=_series_finding())) != "" and INV.ai_skip_reason(INV.InvCase(trigger=_release("fed"))) == ""


def test_the_planned_series_is_written_whatever_the_model_read_first(db: Session) -> None:
    """Case 70 of the AI shadow run: the BLS release was written up with the ten-year yield the model read, not the planned two-year yield."""
    c, _ = INV.open_case(db, _release("bls"), origin="calendar", now=NOW)
    tools = FakeTools()
    think = _scripted({"name": "calc.move_history", "arguments": {"series": "fred:DGS10", "day": "2026-12-10"}})
    INV.run_case(db, c, ctx=FakeCtx(), thinker=think, model="fake", tools=tools, now=NOW, fresh=Fresh(tools))
    assert [a["series"] for n_, a in tools.calls if n_ == "calc.move_history"] == ["fred:DGS10", "fred:DGS2"]
    d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id))
    assert d is not None and "the two-year Treasury yield" in d.body and "ten-year" not in d.body, (c.error, d and d.body)
