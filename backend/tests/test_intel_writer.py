"""The evidence writer (app/intel/writer.py, 2026-12-18): the model writes, the evidence supplies every figure. validate() refuses a typed
digit, number word or month, forecasts, hype, an unsupported comparative (the figures gate would otherwise accept a comparative the
model's own template contains), a cause without the verified catalyst, and unknown facts; an accepted text is verified by the SAME figures
gate and fresh-read fact check as a template, as a second draft beside the template's. TEST FIXTURES only; nothing reaches the network."""

from __future__ import annotations

import re
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.intel import writer as WR
from datetime import timedelta

from tests.test_intel_investigations import NOW, FakeCtx, FakeTools, Fresh, INV, InvCase, InvDraft, InvEvidence, InvStep, _release

NUMS = {"chg": {"value": 2.5, "text": "2.5%", "label": "change"}, "rday": {"value": 0, "text": "Dec 10, 2026", "label": "day"}}
WORDS = {"name": "WTI crude", "catalyst": "the EIA's weekly petroleum report"}


@pytest.fixture(autouse=True)
def _clean(db: Session) -> Any:
    yield
    for m in (InvDraft, InvEvidence, InvStep, InvCase):
        db.query(m).delete()
    db.commit()


def _v(head: str, body: str, comps: list[str] | None = None, cat: bool = True) -> list[str]:
    return WR.validate({"headline": head, "body": body}, NUMS, WORDS, comps or [], cat)[2]


def test_the_dots_of_an_abbreviation_end_no_sentence() -> None:
    """On 20 December a good text was refused because "U.S." alone "is not a sentence"."""
    assert not any("not a sentence" in p for p in _v("U.S. crude jumped {chg} on {rday}", "The U.S. market was quiet elsewhere."))


def test_a_refused_text_is_kept_as_a_person_reads_it() -> None:
    assert WR.filled("{name} hits {chg}, highest since {since}", NUMS, WORDS) == "WTI crude hits 2.5%, highest since [since?]"


def test_a_clean_text_passes() -> None:
    assert _v("{name} jumped {chg} on {rday}", "The move came in the hour after {catalyst}, and Brent did not follow.") == []


@pytest.mark.parametrize("head,body,why", [
    ("{name} jumped 2.5% on {rday}", "Quiet elsewhere.", "digit"),
    ("{name} jumped {chg} on {rday}", "Its biggest gain in two months.", "number word"),
    ("{name} jumped {chg} in December", "Quiet elsewhere.", "month"),
    ("{name} jumped {chg} on {rday}", "Traders expect it will keep rising.", "forecast"),
    ("{name} skyrockets {chg} on {rday}", "Quiet elsewhere.", "hype"),
    ("{name} hits a record after {chg} jump on {rday}", "Quiet elsewhere.", "comparative"),
    ("{name} jumped {chg} on {rday}", "Prices rose because of supply fears.", "cause"),
    ("{name} jumped {chg} on {rday}", "Inventories fell {stocks}.", "unknown facts"),
    ("{name} moved on {rday}", "Quiet elsewhere.", "no figure"),
])
def test_what_the_model_may_not_write(head: str, body: str, why: str) -> None:
    probs = _v(head, body, cat=False)
    assert any(why in p for p in probs), probs


def test_a_comparative_the_evidence_supports_is_allowed() -> None:
    assert _v("{name}: up {chg}, its biggest jump since {rday}", "Measured on the day of {catalyst}.", comps=["biggest"]) == []


def test_a_cause_is_only_the_verified_catalyst() -> None:
    assert any("cause" in p for p in _v("{name} jumped {chg} on {rday}", "It rose after the {catalyst}.", cat=False))
    assert _v("{name} jumped {chg} on {rday}", "It rose after the release of {catalyst}.", cat=True) == []


def _concluded(db: Session) -> tuple[Any, FakeTools]:
    c, _ = INV.open_case(db, _release(), origin="calendar", now=NOW)
    INV.run_case(db, c, ctx=FakeCtx(), tools=(t := FakeTools()), now=NOW, fresh=Fresh(t))
    assert c.status == "verified" and (c.pending or {}).get("write")
    return c, t


def _facts_of(pay: dict[str, Any]) -> dict[str, str]:
    return dict(re.findall(r"\{(\w+)\} reads \"([^\"]*)\"", pay["user"]))


def test_the_ai_draft_is_a_second_draft_verified_like_the_template(db: Session) -> None:
    c, t = _concluded(db)
    seen: list[dict[str, Any]] = []

    def writer(pay: dict[str, Any]) -> dict[str, Any]:
        seen.append(pay)
        f = _facts_of(pay)
        assert {"chg", "lvl", "rday", "xpct"} <= set(f) and pay["schema"]["required"] == ["headline", "body"] and pay["tools"] == []
        return {"headline": "{name} gained {chg} on {rday}, to {lvl}",
                "body": "The move followed {catalyst}, while {xname} fell {xpct}: the jump was {name}'s own."}

    assert INV.write_pass(db, writer, ctx=FakeCtx(), fresh=Fresh(t), now=NOW, model="fake") == [c.id]
    drafts = list(db.scalars(select(InvDraft).where(InvDraft.case_id == c.id).order_by(InvDraft.id)))
    assert [d.writer for d in drafts] == ["template", "llm:fake"]
    ai = drafts[1]
    assert ai.verified, ai.problems
    assert ai.body.startswith("WTI crude gained 2.5% on Dec 10, 2026, to $61.25 a barrel.") and "0.8%" in ai.body and "{" not in ai.body
    assert all(r["ok"] for r in ai.numbers if r.get("method") == "recipe") and any(r.get("method") == "recipe" for r in ai.numbers)
    assert ai.chart_png and ai.chart_png[:4] == b"\x89PNG"
    assert c.status == "verified" and c.pending == {}
    assert INV.write_pass(db, writer, ctx=FakeCtx(), fresh=Fresh(t), now=NOW) == [] and len(seen) == 1  # once per case


def test_a_refused_ai_text_is_kept_with_its_reasons_and_the_template_stands(db: Session) -> None:
    c, t = _concluded(db)
    INV.write_pass(db, lambda pay: {"headline": "{name} soared 2.5% to a record", "body": "Oil will keep rising."}, ctx=FakeCtx(), fresh=Fresh(t), now=NOW)
    ai = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id, InvDraft.writer == "llm"))
    assert ai is not None and not ai.verified and ai.chart_png is None
    assert any("digit" in p for p in ai.problems) and any("forecast" in p for p in ai.problems) and any("record" in p for p in ai.problems)
    assert c.status == "verified"  # the template draft still stands


def test_a_figure_that_does_not_recompute_blocks_the_ai_draft_too(db: Session) -> None:
    c, t = _concluded(db)
    t.values = {k: {d: v * 1.5 for d, v in vals.items()} for k, vals in t.values.items()}  # the fresh read now disagrees
    INV.write_pass(db, lambda pay: {"headline": "{name} gained {chg} on {rday}", "body": "It closed at {lvl}."}, ctx=FakeCtx(), fresh=Fresh(t), now=NOW)
    ai = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id, InvDraft.writer == "llm"))
    assert ai is not None and not ai.verified


def test_a_pending_answer_is_asked_again_next_pass_and_no_writer_changes_nothing(db: Session) -> None:
    c, t = _concluded(db)
    assert INV.write_pass(db, lambda pay: "pending", ctx=FakeCtx(), fresh=Fresh(t), now=NOW) == [] and c.pending == {"write": True}
    assert INV.write_pass(db, None, ctx=FakeCtx(), fresh=Fresh(t), now=NOW) == [] and c.pending == {"write": True}


def test_a_case_only_the_writer_can_tell_waits_for_it(db: Session) -> None:
    trig = {"kind": "crowding", "detector": "funding_extreme", "subject": "PUMP", "coin": "PUMP", "name": "PUMP", "cls": "crypto",
            "at": NOW.isoformat(), "day": NOW.date().isoformat(), "sources": ["hyperliquid"], "score": 50}
    c, _ = INV.open_case(db, trig, origin="watch:sweep", now=NOW)
    INV.run_case(db, c, ctx=FakeCtx(), tools=(t := FakeTools()), now=NOW, fresh=Fresh(t))
    assert c.status == "concluded" and c.pending == {"write": True} and "awaiting the evidence writer" in c.stages["create"]["note"]
    INV.write_pass(db, lambda pay: None, ctx=FakeCtx(), fresh=Fresh(t), now=NOW)
    assert c.status == "rejected" and "no writer" in c.error


def test_the_spark_worker_writes_through_the_channel_and_the_answer_is_verified(client: Any, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib

    from app.config.settings import get_settings
    from app.intel import channel
    from app.models.intel import IntelJob, IntelWorker

    s = get_settings()
    spark = "pci_" + "w" * 43
    monkeypatch.setattr(s, "intel_enabled", True)
    monkeypatch.setattr(s, "intel_think_token_sha256", hashlib.sha256(spark.encode()).hexdigest())
    monkeypatch.setattr(s, "anthropic_api_key", None)
    h = {"Authorization": f"Bearer {spark}"}
    try:
        c, t = _concluded(db)
        w = INV.channel_writer(db, s)
        assert w is not None
        assert INV.write_pass(db, w, ctx=FakeCtx(), fresh=Fresh(t), now=NOW) == []  # no worker online: nothing queued, the case waits
        assert db.query(IntelJob).count() == 0 and c.pending == {}  # ...and the template draft stands
        c.pending = {"write": True}
        db.commit()
        assert client.post("/api/intel-worker/heartbeat", json={"models": ["qwen3.8:27b"]}, headers=h).status_code == 200
        assert INV.write_pass(db, w, ctx=FakeCtx(), fresh=Fresh(t), now=NOW) == [] and c.pending.get("write_job")
        got = client.post("/api/intel-worker/claim", json={"max": 4}, headers=h).json()["jobs"]
        assert len(got) == 1 and got[0]["kind"] == "intel.think" and got[0]["tools"] == [] and got[0]["schema"]["required"] == ["headline", "body"]
        assert "FACTS" in got[0]["user"] and "{chg}" in got[0]["user"]
        assert INV.write_pass(db, w, ctx=FakeCtx(), fresh=Fresh(t), now=NOW) == []  # leased, not answered yet: waits
        res = {"output": {"headline": "{name} gained {chg} on {rday}", "body": "It closed at {lvl} after {catalyst}."}, "model": "qwen3.8:27b", "seconds": 2.0}
        r = client.post(f"/api/intel-worker/jobs/{got[0]['id']}/result", headers=h,
                        json={"nonce": got[0]["nonce"], "signature": channel.sign(spark, got[0]["id"], got[0]["nonce"], res), "result": res})
        assert r.status_code == 200, r.text
        assert INV.write_pass(db, w, ctx=FakeCtx(), fresh=Fresh(t), now=NOW, model="worker") == [c.id]
        ai = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id, InvDraft.writer == "llm:worker"))
        assert ai is not None and ai.verified, ai and ai.problems
        assert ai.body == "WTI crude gained 2.5% on Dec 10, 2026. It closed at $61.25 a barrel after the EIA's weekly petroleum report."
    finally:
        db.query(IntelJob).delete()
        db.query(IntelWorker).delete()
        db.commit()


def test_one_repair_round_with_the_reasons_then_the_refusal_is_final(db: Session) -> None:
    c, t = _concluded(db)
    asked: list[str] = []
    answers = [{"headline": "{name} gained 2.5% on {rday}", "body": "It closed at {lvl}."}, {"headline": "{name} gained {chg} on {rday}", "body": "It closed at {lvl}."}]

    def writer(pay: dict[str, Any]) -> dict[str, Any]:
        asked.append(pay["user"])
        return answers[len(asked) - 1]

    assert INV.write_pass(db, writer, ctx=FakeCtx(), fresh=Fresh(t), now=NOW) == [] and c.pending.get("retry")
    assert INV.write_pass(db, writer, ctx=FakeCtx(), fresh=Fresh(t), now=NOW) == [c.id]
    assert "REFUSED" not in asked[0] and "a digit typed outside the facts" in asked[1] and "gained 2.5%" in asked[1]
    drafts = [d for d in db.scalars(select(InvDraft).where(InvDraft.case_id == c.id, InvDraft.writer == "llm").order_by(InvDraft.id))]
    assert [d.verified for d in drafts] == [False, True]
    asked.clear()
    answers[:] = [answers[0], answers[0]]
    c2, t2 = _concluded_again(db)
    INV.write_pass(db, writer, ctx=FakeCtx(), fresh=Fresh(t2), now=NOW)
    INV.write_pass(db, writer, ctx=FakeCtx(), fresh=Fresh(t2), now=NOW)
    assert INV.write_pass(db, writer, ctx=FakeCtx(), fresh=Fresh(t2), now=NOW) == [] and len(asked) == 2 and c2.pending == {}


def _concluded_again(db: Session) -> tuple[Any, FakeTools]:
    c, _ = INV.open_case(db, _release("bls"), origin="calendar", now=NOW)
    INV.run_case(db, c, ctx=FakeCtx(), tools=(t := FakeTools()), now=NOW, fresh=Fresh(t))
    c.pending = {"write": True}
    db.commit()
    return c, t


@pytest.mark.parametrize("text,bad", [
    ("Debt cost hits {v}, surpassing the {then} level of {since}.", True),
    ("Debt cost hits {v}, below the {then} level of {since}.", False),
    ("Since {since}, {v} sits under {then}.", False),
    ("The rate, at {then} on {since}, is above {v}.", False),
    ("The rate, at {then} on {since}, is below {v}.", True),
])
def test_a_comparison_must_agree_with_the_figures(text: str, bad: bool) -> None:
    nums = {"v": {"value": 3.625, "text": "3.625%"}, "then": {"value": 3.665, "text": "3.665%"}, "since": {"value": 0, "text": "Sep 2008"}}
    assert bool(WR.comparison_problems(text, nums)) is bad


def test_too_long_once_filled_gets_the_repair_round_and_a_lowercase_name_is_capitalised() -> None:
    nums = {"c": {"value": 124.0, "text": "+124%"}}
    probs = WR.validate({"headline": "{n} up {c}", "body": "x " * 150}, nums, {"n": "coffee"}, [], False)[2]
    assert any("characters once filled" in p for p in probs)
    tpl, words = WR.capitalised("{n} up {c}. Then {n} again. {n} fell.", {"n": "coffee"})
    assert tpl == "{n_cap} up {c}. Then {n} again. {n_cap} fell." and words["n_cap"] == "Coffee"


def test_signed_figures_get_an_unsigned_twin_and_statistics_carry_no_catalyst(db: Session) -> None:
    c, t = _concluded(db)
    seen: list[dict[str, Any]] = []
    INV.write_pass(db, lambda pay: seen.append(pay), ctx=FakeCtx(), fresh=Fresh(t), now=NOW)
    f = _facts_of(seen[0])
    assert all(not v.startswith(("+", "-")) for k, v in f.items() if k.endswith("_abs")) and "CATALYST: verified" in seen[0]["user"]
    from types import SimpleNamespace

    stat = SimpleNamespace(id=9, question="q", trigger={"kind": "series", "name": "Coffee"}, catalyst={"status": "none", "searched": ["sec"]}, hypotheses=[])
    pay = WR.payload(stat, [], None)
    assert "not applicable" in pay["user"]


def test_what_validates_is_what_fills() -> None:
    from types import SimpleNamespace

    case = SimpleNamespace(key="k", question="q", trigger={"kind": "series", "subject": "COFFEE"}, catalyst={})
    nums = {"c": {"value": 124.0, "text": "124%", "label": "change", "check": {"recipe": {}}}}
    _, tpl, probs = WR.validate({"headline": "{n} up {c}", "body": "{n} again."}, nums, {"n": "coffee"}, [], False)
    assert probs == []
    f = WR.finding(case, None, nums, {"n": "coffee"}, tpl, [])
    assert f.text() == "Coffee up 124%. Coffee again." and "{" not in f.text()
    assert any("not a fact id" in p for p in WR.validate({"headline": "{N} up {c}", "body": "x."}, nums, {"N": "x"}, [], False)[2])


def test_figures_in_different_units_are_not_compared() -> None:
    nums = {"r": {"value": 1.3, "text": "1.3x"}, "b": {"value": 9.6e9, "text": "$9.6 billion"}}
    assert WR.comparison_problems("Spend is {r} larger than the {b} budget.", nums) == []


@pytest.mark.parametrize("head,body,event,why", [
    ("{name} jumped {chg} on {rday}", "That {chg} jump stands out.", True, "repeated"),
    ("{name} jumped {chg} on {rday}", "A rise of {chg_abs} is rare.", True, "repeated"),
    ("{name} jumped {chg} on {rday}", "No official release explains it.", False, "statistic"),
    ("{name} jumped {chg} on {rday}", "This compares one day to a year.", True, "commentary"),
])
def test_style_rules_that_are_checked(head: str, body: str, event: bool, why: str) -> None:
    nums = {**NUMS, "chg_abs": {**NUMS["chg"], "text": "2.5%"}}
    probs = WR.validate({"headline": head, "body": body}, nums, WORDS, [], False, event)[2]
    assert any(why in p for p in probs), probs
    assert WR.validate({"headline": head, "body": "No official release explains it."}, nums, WORDS, [], False, True)[2] == []


def test_the_editors_reviews_reach_the_next_draft_same_kind_first(db: Session) -> None:
    c, t = _concluded(db)
    INV.write_pass(db, lambda pay: {"headline": "{name} gained {chg} on {rday}", "body": "It closed at {lvl}."}, ctx=FakeCtx(), fresh=Fresh(t), now=NOW)
    drafts = list(db.scalars(select(InvDraft).where(InvDraft.case_id == c.id).order_by(InvDraft.id)))
    INV.review(db, drafts[0].id, "rejected", "too flat: lead with what was unusual")
    INV.review(db, drafts[1].id, "good", "")
    other = InvDraft(case_id=c.id, headline="x", body="Some other kind of post.", x_text="", writer="template", numbers=[], verified=True,
                     problems=[], originality=0, band="", licence="blocked", blocked_by=[], chart_png=None, chart_meta={"rank_kind": "zzz"},
                     review="good", reviewed_at=NOW + timedelta(hours=1))
    db.add(other)
    db.commit()
    kind = drafts[0].chart_meta["rank_kind"]
    got = INV.lessons(db, kind)
    assert [x["text"] for x in got][-1] == "Some other kind of post." and {x["verdict"] for x in got[:2]} == {"good", "rejected"}
    c2, t2 = _concluded_again(db)
    seen: list[str] = []
    INV.write_pass(db, lambda pay: seen.append(pay["user"]), ctx=FakeCtx(), fresh=Fresh(t2), now=NOW)
    assert "REJECTED" in seen[0] and "too flat: lead with what was unusual" in seen[0] and "APPROVED" in seen[0]


# --- what the words claim about the figures (2026-12-19: each of these passed the figures checks on 2026-12-18) ----------------------------

RIVAL = {"a_now": {"value": 107e9, "text": "$107 billion", "label": "Broadcom revenue, 12 months"},
         "b_then": {"value": 62.1e9, "text": "$62.1 billion", "label": "Intel revenue, 12 months"}, "ratio": {"value": 1.8, "text": "1.8x", "label": "Broadcom / Intel"},
         "then": {"value": 0, "text": "Oct 2017", "label": "the 12 months then ended"}, "yr": {"value": 0, "text": "Oct 2017", "label": "x"},
         "now_end": {"value": 0, "text": "Nov 2026", "label": "latest 12 months end"}}
REV = "Broadcom vs Intel, revenue over the past 12 months."


def _m(tpl: str, base: str = REV, words: dict[str, str] | None = None, nums: dict[str, Any] | None = None) -> list[str]:
    return WR.meaning_problems(tpl, nums or RIVAL, words or {"a": "Broadcom", "b": "Intel"}, base)


@pytest.mark.parametrize("tpl,why", [
    ("{a} revenue hit {a_now}. In {then}, {b} earned {b_then}.", "earned' means profit"),
    ("{a} now earns {ratio} what {b} does in revenue.", "earns' means profit"),
    ("AVGO revenue hit {a_now}.", "ticker 'AVGO': write Broadcom"),
    ("META revenue hit {a_now}.", "ticker 'META': write Meta"),
    ("{a} revenue rose. {a_now} vs {b_then}.", "is not a sentence"),
    ("{b} led on revenue in {then}. In {then} it made {b_then}.", "'Oct 2017' is repeated"),
    ("{b} led on revenue in {then}. In {yr} it made {b_then}.", "'Oct 2017' is repeated"),
    ("{a} made {ratio} more revenue than {b}.", "misstates a ratio"),
    ("{a} made {ratio} of {b}'s revenue.", "misstates a ratio"),
    ("{a} revenue hit {a_now}. The lead has flipped since {now_end}.", "latest period"),
    ("{a} took in {a_now}, {ratio} as much as {b}.", "never says what the figures are: revenue"),
    ("{a} revenue hit {a_now}, {ratio} the federal budget.", "'federal budget' is not what the facts measure"),
])
def test_the_words_must_match_what_the_figures_are(tpl: str, why: str) -> None:
    assert any(why in p for p in _m(tpl)), _m(tpl)


def test_true_wording_about_the_same_figures_passes() -> None:
    assert _m("{a} took in {a_now} in revenue, {ratio} as much as {b}. In {then} {b} led with {b_then}.") == []
    prof = {"v": {"value": 135e9, "text": "$135 billion", "label": "Amazon profit, 12 months"}}
    assert _m("{a} earned {v}.", "Amazon vs Walmart, profit over the past 12 months.", nums=prof) == []
    pay = {"w": {"value": 38.1, "text": "$38.10", "label": "average hourly pay now"}}
    assert _m("The average worker earns {w} an hour.", "Hourly pay now.", nums=pay) == []


def test_a_policy_decision_is_only_the_one_the_facts_state() -> None:
    base = "The Fed raised rates by 25 basis points on Dec 9, 2026."
    assert any("cut rates" in p for p in _m("The Fed cut rates by {a_now}.", base))
    assert any("(hold)" in p for p in _m("Fed holds rates at {a_now}.", base))
    assert not any("policy decision" in p for p in _m("The Fed raised rates by {a_now}.", base))


@pytest.mark.parametrize("body", ["This single period's result exceeds that entire prior year's.", "The {then} figure is {ratio} as large.",
                                  "The single period is {ratio} the full year.", "This statistic compares two periods."])
def test_commentary_about_the_figures_is_refused(body: str) -> None:
    probs = WR.validate({"headline": "{a} revenue hit {a_now}", "body": body}, RIVAL, {"a": "Broadcom", "b": "Intel"}, [], False, False)[2]
    assert any("commentary" in p for p in probs), probs


def _base(**kw: Any) -> Any:
    from datetime import date

    from app.growth.findings import Finding, chart, n

    d = dict(key="k", format="filings", detector="quarter_beats_year", subject="JPM", headline="JPMorgan: one quarter's profit", numbers={
        "qv": n(15.3e9, "$15.30B", "profit, latest quarter"), "qend": n(0, "Sep 2026", "quarter ended")}, words={},
        templates=["JPMorgan made more profit in one quarter ({qv}, three months to {qend}) than in a whole year."], window="", series=[],
        sources=["sec_edgar"], as_of=date(2026, 12, 1), calculation="", rarity=0.5, chart=chart("move_card", "t", "k", [], sources=["sec_edgar"], as_of=date(2026, 12, 1)))
    return Finding(**{**d, **kw})


def test_the_model_is_offered_names_never_tickers_or_internal_keys() -> None:
    _, words, _ = WR.facts({"subject": "JPM"}, [], _base())
    assert words["name"] == "JPMorgan" and words["span"] == "one quarter"
    assert "name" not in WR.facts({"subject": "AVGO-INTC"}, [], _base())[1]
    assert WR.subject_name({"subject": "ecb:EXR.D.CNY.EUR.SP00.A"}).startswith("The euro against the yuan")
    nums = {"hi_rev": {"value": 1.0, "text": "$1 billion", "label": "NVDA revenue, 12 months"}}
    assert WR.facts({"subject": "NVDA-WMT"}, [], _base(numbers={**_base().numbers, **nums}))[2][2]["means"] == "Nvidia revenue, 12 months"


def test_a_single_quarters_figure_must_say_so() -> None:
    nums, words, _ = WR.facts({"subject": "JPM"}, [], _base())
    assert any("single quarter" in p for p in WR.meaning_problems("{name} profit hit {qv} in {qend}.", nums, words, "profit in one quarter"))
    assert WR.meaning_problems("{name} made {qv} of profit in {span}, to {qend}.", nums, words, "profit in one quarter") == []
    assert any("only as 'in" in p for p in WR.meaning_problems("{name} {span} profit hit {qv}.", nums, words, "profit in one quarter"))


# --- which draft is the post --------------------------------------------------------------------------------------------------------------


def _d(body: str, vals: list[float], ok: bool = True, blocked: list[str] | None = None) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(body=body, verified=ok, blocked_by=blocked or [], numbers=[{"value": v, "method": "recipe"} for v in vals] + [{"value": 0, "method": "label"}])


T = _d("Broadcom vs Intel, revenue over the past year: $107 billion and $59.9 billion.", [107, 59.9])


@pytest.mark.parametrize("t,ai,which,why", [
    (T, None, "template", "no AI draft"),
    (T, _d("x", [1], ok=False), "template", "refused"),
    (_d("x", [1], ok=False), _d("x", [1], ok=False), "", "no verified"),
    (_d("x", [1], ok=False), T, "ai", "only verified"),
    (T, _d("Broadcom revenue is $107 billion, 1.8x as much as Intel's.", [107, 1.8], blocked=["hyperliquid"]), "template", "rights to hyperliquid"),
    (T, _d("Broadcom made $107 billion, 1.8x as much as Intel.", [107, 1.8]), "template", "dropped that the figure is revenue"),
    (T, _d("Broadcom revenue: 1 2 3 4 5 6 7.", [1, 2, 3, 4, 5, 6, 7]), "template", "7 figures"),
    (T, _d("Broadcom revenue passed Intel's. It is 1.8x as much.", [1.8]), "template", "headline has no figure"),
    (T, _d("Broadcom revenue hit $107 billion, 1.8x as much as Intel's.", [107, 1.8]), "ai", "adds 1 verified figure"),
    (T, _d("Broadcom revenue: $107 billion. Intel: $59.9 billion.", [107, 59.9]), "ai", "fewer characters"),
    (T, _d(T.body + " Same again.", [107, 59.9]), "template", "adds no figure"),
])
def test_the_choice_between_two_drafts_is_by_fixed_rules(t: Any, ai: Any, which: str, why: str) -> None:
    got = WR.choose(t, ai)
    assert got[0] == which and why in got[1], got


def test_the_choice_and_its_reason_are_recorded_and_a_refused_draft_never_hides_the_post(db: Session) -> None:
    c, t = _concluded(db)
    tmpl = INV.chosen_draft(db, c.id)
    assert tmpl.writer == "template" and tmpl.chart_meta["chosen_why"] == "no AI draft"
    INV.write_pass(db, lambda pay: {"headline": "{name} soared 9%", "body": "More."}, ctx=FakeCtx(), fresh=Fresh(t), now=NOW)
    assert INV.chosen_draft(db, c.id).id == tmpl.id and INV.case_row(db, c)["draft"]["id"] == tmpl.id
    INV.write_pass(db, lambda pay: {"headline": "{name} gained {chg} on {rday}", "body": "It closed at {lvl} after {catalyst}."}, ctx=FakeCtx(), fresh=Fresh(t), now=NOW)
    drafts = list(db.scalars(select(InvDraft).where(InvDraft.case_id == c.id)))
    marked = [d for d in drafts if (d.chart_meta or {}).get("chosen")]
    assert len(marked) == 1 and marked[0].id == INV.chosen_draft(db, c.id).id
    assert all("chosen_why" in d.chart_meta for d in drafts if d.verified) and "post: the" in c.stages["create"]["note"]


# --- what the 2026-12-19 calibration run still got wrong ------------------------------------------------------------------------------------


@pytest.mark.parametrize("text,bad", [
    ("The ten-year yield rose {e1}.", True), ("The ten-year yield fell {e1}.", False), ("The yield rose by {e1_abs}.", True),
    ("Crude fell {c} to {lvl}.", False), ("Crude dropped while stocks rose {u}.", False), ("Stocks fell {u}.", True), ("Oil fell, closing at {lvl}.", False),
])
def test_a_change_is_never_written_with_the_opposite_verb(text: str, bad: bool) -> None:
    nums = {"e1": {"value": -9.0, "text": "\u22129 basis points", "label": "change in the yield"}, "e1_abs": {"value": -9.0, "text": "9 basis points", "label": "x"},
            "c": {"value": -0.33, "text": "0.3%", "label": "change on the day"}, "u": {"value": 1.2, "text": "1.2%", "label": "the move"},
            "lvl": {"value": 83.93, "text": "$83.93", "label": "level"}}
    assert bool(WR.direction_problems(text, nums)) is bad
    assert any("opposite" in p for p in WR.meaning_problems(text, nums, {})) is bad


def test_only_revenue_is_taken_in() -> None:
    prof = {"v": {"value": 48.4e9, "text": "$48.4 billion", "label": "Apple profit, 12 months"}}
    assert any("took in' means revenue" in p for p in _m("{a} took in {v}.", "profit over the past 12 months", nums=prof))
    rnd = {"v": {"value": 15.4e9, "text": "$15.4 billion", "label": "Eli Lilly rnd, 12 months"}}
    assert any("took in' means revenue" in p for p in _m("{a} took in {v} for research.", "spent {v} on research", nums=rnd))


def test_a_figureless_catalyst_sentence_is_cut_from_a_statistic_only() -> None:
    out = {"headline": "{name} jumped {chg}", "body": "It was measured on {rday}. No official release explains it."}
    _, tpl, probs = WR.validate(out, NUMS, WORDS, [], False, False)
    assert probs == [] and tpl == "{name} jumped {chg}. It was measured on {rday}."
    assert "No official release" in WR.validate(out, NUMS, WORDS, [], False, True)[1]
    kept = {**out, "body": "No official release explains the move of {rday}."}
    assert any("statistic" in p for p in WR.validate(kept, NUMS, WORDS, [], False, False)[2])


def test_an_unexplained_market_move_must_say_so_before_the_gate_refuses_it() -> None:
    base = _base(notes=["family:market"])
    none = {"status": "none confirmed", "searched": ["Fed"]}
    assert WR.must_say_unconfirmed(base, none) and not WR.must_say_unconfirmed(base, {"status": "verified"}) and not WR.must_say_unconfirmed(_base(), none)
    out = {"headline": "{name} jumped {chg} on {rday}", "body": "Quiet elsewhere."}
    assert any("no confirmed catalyst" in p for p in WR.validate(out, NUMS, WORDS, [], False, say_unconfirmed=True)[2])
    assert WR.validate({**out, "body": "There is no confirmed catalyst."}, NUMS, WORDS, [], False, say_unconfirmed=True)[2] == []
    assert WR.is_event({"kind": "finding", "family": "market"}, none) and not WR.is_event({"kind": "finding", "family": "series"}, {})
