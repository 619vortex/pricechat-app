"""Intelligence Radar R4, the Claim & Outcome Tracker (owner, 2026-12-01): measurable claims, predictions and promises; deadlines and later
developments; fulfilled / partially fulfilled / contradicted / overdue / unresolved; original sources, dates and evidence kept; track records;
original findings when significant claims settle; never an inference of dishonesty from an incorrect prediction."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.intel import channel
from app.models.exchange import ExSetting
from app.models.findings import TmFinding
from app.models.intel import IntelJob
from app.models.radar import RdClaim, RdItem
from app.radar import claims, memory, pc, view
from tests.test_radar_memory_20261201 import NOW, on, pc_up, run, s, story  # noqa: F401  (on, s: fixtures)

D = timezone.utc
Y1, Y2 = NOW.year + 1, NOW.year + 2  # years ahead of the real date (date-independent)


def closes(db: Session, asset: str, rows: list[tuple[str, float]]) -> None:
    st = db.get(ExSetting, "terminal.signal.closes")
    value = dict(st.value) if st else {}
    value[asset] = {"at": NOW.isoformat(), "closes": [[d, c] for d, c in rows]}
    if st is None:
        db.add(ExSetting(key="terminal.signal.closes", value=value, updated_at=NOW))
    else:
        st.value = value
    db.commit()


def days(start: datetime, values: list[float]) -> list[tuple[str, float]]:
    return [((start + timedelta(days=i)).date().isoformat(), v) for i, v in enumerate(values)]


def claim(db: Session) -> RdClaim:
    return db.scalar(select(RdClaim))


# ------------------------------------------------------------------ reading claims

def test_deadlines_are_read_against_the_date_the_claim_was_made() -> None:
    made = datetime(2026, 12, 1, 9, tzinfo=D)
    assert claims.deadline_of("Bitcoin to hit $250,000 by end of 2026", made)[0] == datetime(2026, 12, 31, 23, 59, tzinfo=D)
    assert claims.deadline_of("Tesla to launch robotaxi in Q2 2027", made)[0] == datetime(2027, 6, 30, 23, 59, tzinfo=D)
    assert claims.deadline_of("deal to close within 3 months", made)[0] == made + timedelta(days=90)
    assert claims.deadline_of("ETF decision by March", made)[0] == datetime(2027, 3, 31, 23, 59, tzinfo=D)  # next March
    assert claims.deadline_of("cut expected next year", made)[0] == datetime(2027, 12, 31, 23, 59, tzinfo=D)
    assert claims.deadline_of("Bitcoin hits a record", made) == (None, "")
    assert claims.deadline_of("by end of 2025", made) == (None, "")  # never a deadline before the claim


def test_the_speaker_is_the_name_in_front_of_the_claim() -> None:
    assert claims.speaker_of("Tom Lee predicts Bitcoin will hit $250,000 by end of 2026", []) == ("Tom Lee", "person:Tom Lee")
    assert claims.speaker_of("Tesla plans to launch robotaxis in Q2 2027", []) == ("Tesla", "company:Tesla")
    assert claims.speaker_of("Goldman Sachs sees gold at $5,000 by end of 2026", []) == ("Goldman Sachs", "person:Goldman Sachs")
    assert claims.speaker_of("bitcoin could rise", []) is None


def test_a_price_call_is_extracted_by_rules_with_its_source_kept(db: Session, s: Any) -> None:
    rows = days(NOW - timedelta(days=3), [88_000, 90_000, 91_000, 92_000])
    closes(db, "BTC", rows)
    story(db, f"Tom Lee predicts Bitcoin will hit $250,000 by end of {Y1}", 2, source="CNBC")
    story(db, "Bitcoin slides below $90,000", 1, source="Reuters")  # no claim
    run(db, s)
    c = claim(db)
    assert (c.kind, c.speaker, c.speaker_key, c.asset, c.comparator, c.value) == ("prediction", "Tom Lee", "person:Tom Lee", "BTC", "at_least", 250_000)
    assert channel.aware(c.deadline) == datetime(Y1, 12, 31, 23, 59, tzinfo=D) and c.deadline_text.lower().startswith(f"by end of {Y1}")
    assert c.source["name"] == "CNBC" and c.source["url"].startswith("https://news.test/") and c.source["title"].startswith("Tom Lee predicts")
    assert c.source["at"] == (NOW - timedelta(hours=2)).isoformat() and channel.aware(c.made_at) == NOW - timedelta(hours=2)
    assert c.baseline == dict(rows)[(NOW - timedelta(hours=2)).date().isoformat()]  # the close on the day it was made
    assert c.extracted_by == "rules" and c.status == "open" and not c.hedged and c.significant  # CNBC on the record; a price call on a measured market
    assert len(list(db.scalars(select(RdClaim)))) == 1


# ------------------------------------------------------------------ outcomes

def _btc_call(db: Session, s: Any, target: str = "$100,000", by: str = "", tier: int = 1) -> RdClaim:
    by = by or f"by end of {Y1}"
    closes(db, "BTC", days(NOW - timedelta(days=1), [90_000, 90_000]))
    story(db, f"Tom Lee predicts Bitcoin will hit {target} {by}", 2, source="Bloomberg", tier=tier)
    run(db, s)
    return claim(db)


def test_a_price_call_that_was_reached_came_true(db: Session, s: Any) -> None:
    c = _btc_call(db, s)
    later = NOW + timedelta(days=10)
    closes(db, "BTC", days(NOW - timedelta(days=1), [90_000, 90_000, 95_000, 101_500, 99_000]))
    claims.resolve(db, later, s)
    db.refresh(c)
    assert c.status == "fulfilled" and c.resolution["by"] == "rules" and c.resolution["measured"]["best"] == 101_500
    assert "101,500.00" in c.resolution["why"] and claims.neutral(c.resolution["why"])


def test_before_the_deadline_a_price_call_stays_open_with_its_progress(db: Session, s: Any) -> None:
    c = _btc_call(db, s)
    closes(db, "BTC", days(NOW - timedelta(days=1), [90_000, 90_000, 94_000]))
    claims.resolve(db, NOW + timedelta(days=2), s)
    db.refresh(c)
    assert c.status == "open" and c.resolution["progress"]["share_of_move"] == 0.4


def test_after_the_deadline_partly_or_not_as_stated(db: Session, s: Any) -> None:
    c = _btc_call(db, s, by="within 5 days")
    closes(db, "BTC", days(NOW - timedelta(days=1), [90_000, 90_000, 96_000, 94_000]))
    claims.resolve(db, NOW + timedelta(days=8), s)
    db.refresh(c)
    assert c.status == "partially_fulfilled" and "60% of the way" in c.resolution["why"]
    c.status, c.resolution = "open", {}
    db.commit()
    closes(db, "BTC", days(NOW - timedelta(days=1), [90_000, 90_000, 91_000, 89_000]))
    claims.resolve(db, NOW + timedelta(days=8), s)
    db.refresh(c)
    assert c.status == "contradicted" and "was not reached" in c.resolution["why"] and claims.neutral(c.resolution["why"])


def test_a_delay_is_not_a_failed_promise_it_moves_to_the_new_date(db: Session, s: Any) -> None:
    """Owner, 2026-12-01: "A delay is not necessarily a failed promise." The claim is marked delayed, keeps its original deadline on record,
    takes the new date and stays followed."""
    story(db, f"Tesla plans to launch robotaxis in Q2 {Y1}", 40, source="Reuters", category="stocks")
    run(db, s)
    c = claim(db)
    assert c.kind == "promise" and c.speaker_key == "company:Tesla" and c.comparator == "happens"
    first = channel.aware(c.deadline)
    story(db, f"Tesla delays robotaxi launch to {Y2}", 1, source="Bloomberg", category="stocks")
    run(db, s)
    db.refresh(c)
    assert c.status == "delayed" and claims.LABEL["delayed"].startswith("Delayed")
    assert c.resolution["original_deadline"] == first.isoformat() and channel.aware(c.deadline) == datetime(Y2, 12, 31, 23, 59, tzinfo=D)
    assert c.resolution["delays"][0]["source"] == "Bloomberg" and c.resolution["delays"][0]["new_deadline"].startswith(f"{Y2}-12-31")
    assert {e["source"]: e["role"] for e in c.evidence}["Bloomberg"] == "delays"
    assert claims.record(db, "company:Tesla")["settled"] == 0  # still followed: never counted as a failure


def test_a_cancellation_is_its_own_outcome(db: Session, s: Any) -> None:
    story(db, f"Tesla plans to launch robotaxis in Q2 {Y1}", 40, source="Reuters", category="stocks")
    run(db, s)
    story(db, f"Tesla delays robotaxi launch to {Y2}", 20, source="Bloomberg", category="stocks")
    run(db, s, NOW - timedelta(hours=10))
    story(db, "Tesla scraps robotaxi plans", 1, source="WSJ", category="stocks")
    run(db, s)
    c = claim(db)
    assert c.status == "cancelled" and c.resolution["by"] == "rules" and "Tesla scraps robotaxi plans" in c.resolution["why"]
    assert c.resolution["delays"] and claims.neutral(c.resolution["why"])  # the delay stays on record
    assert {e["source"]: e["role"] for e in c.evidence}["WSJ"] == "contradicts"


def test_a_delay_without_a_new_date_is_followed_then_unresolved(db: Session, s: Any) -> None:
    story(db, "Coinbase plans to list stock tokens by March", 30, source="Reuters")
    run(db, s)
    story(db, "Coinbase postpones stock token listing", 1, source="Bloomberg")
    run(db, s)
    c = claim(db)
    assert c.status == "delayed" and c.deadline is None and c.deadline_text == "no new date given" and "no new date given" in c.resolution["why"]
    claims.resolve(db, NOW + timedelta(days=100), s)
    db.refresh(c)
    assert c.status == "delayed"
    claims.resolve(db, NOW + timedelta(days=200), s)
    db.refresh(c)
    assert c.status == "unresolved"


def test_the_pc_can_report_a_delay_or_a_late_delivery(db: Session, on: Any) -> None:
    story(db, "Binance plans to launch a US exchange within 7 days", 30 * 24, source="Reuters")
    run(db, on, NOW - timedelta(days=30))
    story(db, "Binance US exchange launch pushed to next month", 3, source="Bloomberg")
    story(db, "Binance US exchange opens to customers", 1, source="FT")
    c = claim(db)
    c.kind = "prediction"  # not a promise: the delay rule doesn't apply, the PC reads it
    db.commit()
    run(db, on, NOW)
    pc_up(db)
    claims.resolve(db, utcnow(), on)
    db.refresh(c)
    job = db.get(IntelJob, c.judge_job)
    listed = c.resolution["asked_items"]
    bb = db.scalar(select(RdItem).where(RdItem.source == "Bloomberg"))
    job.status, job.result_by, job.result = "done", "pc", {"output": {"outcome": "delayed", "evidence": [listed.index(bb.id) + 1], "why": "pushed back"}}
    db.commit()
    claims.resolve(db, utcnow(), on)
    db.refresh(c)
    assert c.status == "delayed" and c.resolution["delays"][0]["by"] == "pc"
    ft = db.scalar(select(RdItem).where(RdItem.source == "FT"))
    c.deadline = NOW - timedelta(days=1)
    j2 = pc.think(db, "rd:o:x2", "s", "u", claims.OUTCOME_SCHEMA, "outcome", utcnow(), on)
    c.judge_job, c.resolution = j2.id, {**c.resolution, "asked_items": [ft.id]}
    j2.status, j2.result_by, j2.result = "done", "pc", {"output": {"outcome": "fulfilled", "evidence": [1], "why": "it opened"}}
    db.commit()
    claims.resolve(db, utcnow(), on)
    db.refresh(c)
    assert c.status == "fulfilled" and c.resolution["after_delay"] is True and c.resolution["delays"]


def test_no_evidence_is_overdue_then_unresolved(db: Session, s: Any) -> None:
    story(db, "Coinbase plans to list stock tokens within 7 days", 2, source="Reuters")
    run(db, s)
    c = claim(db)
    claims.resolve(db, NOW + timedelta(days=10), s)
    db.refresh(c)
    assert c.status == "overdue" and "no report says" in c.resolution["why"]
    claims.resolve(db, NOW + timedelta(days=45), s)
    db.refresh(c)
    assert c.status == "unresolved" and claims.LABEL[c.status] == "Unresolved"


# ------------------------------------------------------------------ the PC: reading and judging, checked

def test_the_pcs_reading_is_kept_only_where_the_headline_says_it(db: Session) -> None:
    it = RdItem(key="story:x", kind="news", title="ECB's Lagarde says rates will be cut by June", at=NOW, entities=["inst:ECB"], facts={}, tier=1, source="FT")
    got = claims.from_pc(it, {"is_claim": True, "kind": "prediction", "speaker": "Lagarde", "claim": "Rates will be cut by June", "value": "",
                              "deadline_text": "by June", "hedged": False})
    assert got["speaker"] == "Lagarde" and channel.aware(got["deadline"]).month == 6 and got["comparator"] == "happens"
    assert claims.from_pc(it, {"is_claim": True, "kind": "prediction", "speaker": "Christine Lagarde", "claim": "x", "value": "", "deadline_text": "by June",
                               "hedged": False}) is None  # a name that isn't in the headline
    assert claims.from_pc(it, {"is_claim": True, "kind": "prediction", "speaker": "Lagarde", "claim": "x", "value": "2%", "deadline_text": "by July",
                               "hedged": False}) is None  # invented deadline (and figure): nothing left to measure
    assert claims.from_pc(it, {"is_claim": False, "kind": "none", "speaker": "", "claim": "", "value": "", "deadline_text": "", "hedged": False}) is None


def test_the_rules_read_a_named_institution_claim(db: Session, s: Any) -> None:
    story(db, "ECB's Lagarde says rates will be cut by June", 2, source="FT", category="economics")
    run(db, s)
    c = claim(db)
    assert c.speaker_key == "inst:ECB" and c.extracted_by == "rules" and channel.aware(c.deadline).month == 6


def test_the_pc_reads_a_headline_the_rules_cant(db: Session, on: Any) -> None:
    story(db, "Rates will be cut by June, Lagarde says", 2, source="FT", category="economics")
    run(db, on, NOW)
    pc_up(db)
    claims.extract(db, utcnow(), on)
    job = db.scalar(select(IntelJob).where(IntelJob.key.like("rd:k:%")))
    assert job.kind == "radar.think" and "Lagarde" in job.payload["user"] and job.payload["schema"] == claims.CLAIM_SCHEMA
    job.status, job.result_by = "done", "pc"
    job.result = {"output": claims.validate({"is_claim": True, "kind": "prediction", "speaker": "Lagarde", "claim": "Rates will be cut by June",
                                             "value": "", "deadline_text": "by June", "hedged": False})}
    db.commit()
    claims.extract(db, utcnow(), on)
    c = claim(db)
    assert c.extracted_by == "pc" and c.speaker == "Lagarde" and c.speaker_key == "inst:ECB"  # Lagarde is the ECB's voice (entities)


def test_the_pc_judges_outcomes_only_on_cited_on_record_evidence(db: Session, on: Any) -> None:
    story(db, "Binance plans to launch a US exchange within 7 days", 30 * 24, source="Reuters")
    run(db, on, NOW - timedelta(days=30))
    c = claim(db)
    assert c.kind == "promise" and not c.hedged
    story(db, "Binance US exchange opens to customers", 2, source="Bloomberg")
    story(db, "Binance launches US exchange, users say on X", 1, source="X", tier=3)
    run(db, on, NOW)  # the PC is off: overdue, the evidence waits
    db.refresh(c)
    assert c.status == "overdue" and c.judge_job is None
    pc_up(db)
    later = utcnow()
    claims.resolve(db, later, on)
    db.refresh(c)
    job = db.get(IntelJob, c.judge_job)
    assert job.key == f"rd:o:{c.id}" and "Binance US exchange opens" in job.payload["user"]
    listed = c.resolution["asked_items"]
    x_item = db.scalar(select(RdItem).where(RdItem.source == "X"))
    job.status, job.result_by = "done", "pc"
    job.result = {"output": {"outcome": "fulfilled", "evidence": [listed.index(x_item.id) + 1], "why": "it opened"}}
    db.commit()
    claims.resolve(db, later, on)
    db.refresh(c)
    assert c.status == "overdue" and "no on-record source" in c.resolution["pc_note"]  # an X post alone never settles it
    bb = db.scalar(select(RdItem).where(RdItem.source == "Bloomberg", RdItem.title.like("Binance US exchange opens%")))
    c.judge_job = job.id
    job.result = {"output": {"outcome": "fulfilled", "evidence": [listed.index(bb.id) + 1], "why": "Bloomberg reports it opened"}}
    db.commit()
    claims.resolve(db, later, on)
    db.refresh(c)
    assert c.status == "fulfilled" and c.resolution["by"] == "pc" and c.resolution["evidence"] == [bb.id]
    roles = {e["source"]: e["role"] for e in c.evidence}
    assert roles["Bloomberg"] == "supports" and roles["X"] == "development"  # kept as a development, never as the proof


# ------------------------------------------------------------------ never an inference of dishonesty

def test_no_text_about_an_outcome_may_suggest_dishonesty(db: Session, s: Any) -> None:
    for bad in ("He lied about the launch", "a dishonest forecast", "investors were misled", "a broken promise", "fraudulent target"):
        assert not claims.neutral(bad)
    assert claims.neutral("did not happen as stated") and claims.neutral("supplies fell")
    with pytest.raises(ValueError):
        claims.validate({"outcome": "contradicted", "evidence": [1], "why": "the CEO lied"})
    c = _btc_call(db, s)
    with pytest.raises(ValueError):
        claims.decide(db, c.id, "contradicted", "he misled everyone", NOW)
    for label in claims.LABEL.values():
        assert claims.neutral(label)


# ------------------------------------------------------------------ owner, records, findings, retention

def test_the_owners_call_always_wins(db: Session, s: Any) -> None:
    c = _btc_call(db, s)
    claims.decide(db, c.id, "dismissed", "a quote of someone else's view", NOW)
    closes(db, "BTC", days(NOW - timedelta(days=1), [90_000, 120_000]))
    claims.resolve(db, NOW + timedelta(days=3), s)
    db.refresh(c)
    assert c.status == "dismissed" and c.resolution["by"] == "owner"


def test_track_records_show_a_rate_only_with_enough_settled_claims(db: Session) -> None:
    for n, st in enumerate(["fulfilled", "fulfilled", "partially_fulfilled", "contradicted", "overdue", "fulfilled", "open"]):
        db.add(RdClaim(key=f"k{n}", kind="prediction", speaker="Tom Lee", speaker_key="person:Tom Lee", claim=f"call {n}", made_at=NOW - timedelta(days=n),
                       source={}, status=st, resolution={}, evidence=[], subject=[]))
    db.commit()
    r = claims.record(db, "person:Tom Lee")
    assert r["claims"] == 7 and r["settled"] == 5 and r["enough"] and r["came_true_pct"] == 70.0 and r["counts"]["overdue"] == 1
    db.delete(db.scalar(select(RdClaim).where(RdClaim.key == "k0")))
    db.commit()
    r = claims.record(db, "person:Tom Lee")
    assert r["came_true_pct"] is None and "Too few settled claims" in r["note"]


def test_a_significant_settled_claim_becomes_an_original_finding(db: Session, s: Any) -> None:
    c = _btc_call(db, s)
    assert c.significant  # Bloomberg (on the record) and a price call on a measured market
    closes(db, "BTC", days(NOW - timedelta(days=1), [90_000, 101_000]))
    run(db, s, NOW + timedelta(days=2))
    db.refresh(c)
    f = db.get(TmFinding, c.finding_id)
    assert f.kind == "outcome" and f.origin == f"rd_claim:{c.id}" and f.headline.startswith("Tom Lee's prediction of") and "came true" in f.headline
    assert "Bloomberg" in f.body and "An outcome records what happened, not intent." in f.body and claims.neutral(f.headline)
    assert f.status == "internal" and not f.cleared and "Hyperliquid" in f.sources  # market data not cleared: never publishable as is
    run(db, s, NOW + timedelta(days=3))
    assert len(list(db.scalars(select(TmFinding).where(TmFinding.kind == "outcome")))) == 1  # once


def test_a_hedged_or_minor_claim_makes_no_finding(db: Session, s: Any) -> None:
    c = _btc_call(db, s, tier=2)
    assert not c.significant
    closes(db, "BTC", days(NOW - timedelta(days=1), [90_000, 101_000]))
    run(db, s, NOW + timedelta(days=2))
    db.refresh(c)
    assert c.status == "fulfilled" and c.finding_id is None


def test_claims_are_kept_5_years_after_they_settle(db: Session) -> None:
    db.add(RdClaim(key="old", kind="prediction", speaker="A", speaker_key="person:A", claim="x", made_at=NOW - timedelta(days=2000), source={},
                   status="contradicted", resolved_at=NOW - timedelta(days=5 * 365 + 10), resolution={}, evidence=[], subject=[]))
    db.add(RdClaim(key="recent", kind="prediction", speaker="A", speaker_key="person:A", claim="y", made_at=NOW - timedelta(days=900), source={},
                   status="fulfilled", resolved_at=NOW - timedelta(days=4 * 365), resolution={}, evidence=[], subject=[]))
    db.add(RdClaim(key="delayed", kind="promise", speaker="A", speaker_key="person:A", claim="z", made_at=NOW - timedelta(days=3000), source={},
                   status="delayed", resolved_at=NOW - timedelta(days=2500), resolution={}, evidence=[], subject=[]))
    db.commit()
    assert claims.prune(db, NOW) == 1
    assert {c.key for c in db.scalars(select(RdClaim))} == {"recent", "delayed"}


def test_source_permissions_shorten_what_is_kept(db: Session, monkeypatch: pytest.MonkeyPatch, s: Any) -> None:
    """A source whose terms allow less than 5 years: its headline and link are removed from the claim after its limit; who and when stay."""
    monkeypatch.setattr(s, "radar_source_retention", "Example Wire:30, Other:9999")
    at = (NOW - timedelta(days=40)).isoformat()
    db.add(RdClaim(key="k", kind="prediction", speaker="A", speaker_key="person:A", claim="A predicts X by 2027", made_at=NOW - timedelta(days=40),
                   source={"name": "Example Wire", "title": "A predicts X by 2027", "url": "https://wire.test/1", "at": at, "tier": 1}, status="open",
                   resolution={}, subject=[],
                   evidence=[{"item": 1, "source": "Example Wire", "title": "update", "url": "https://wire.test/2", "at": at, "role": "development"},
                             {"item": 2, "source": "Reuters", "title": "kept", "url": "https://r.test/3", "at": at, "role": "development"}]))
    db.commit()
    claims.prune(db, NOW, s)
    c = claim(db)
    assert c.source == {"name": "Example Wire", "at": at, "tier": 1, "redacted": "source permission"}
    assert c.claim.startswith("(claim reported by Example Wire") and c.status == "open"
    assert c.evidence[0].get("title") is None and c.evidence[0]["source"] == "Example Wire" and c.evidence[1]["title"] == "kept"
    assert claims.source_limits(s) == {"example wire": 30, "other": 9999}


def test_track_records_keep_delays_apart(db: Session) -> None:
    for n, st in enumerate(["fulfilled", "fulfilled", "cancelled", "contradicted", "fulfilled", "delayed", "delayed", "unresolved"]):
        db.add(RdClaim(key=f"t{n}", kind="promise", speaker="Acme", speaker_key="company:Acme", claim=f"c{n}", made_at=NOW - timedelta(days=n),
                       source={}, status=st, resolution={}, evidence=[], subject=[]))
    db.commit()
    r = claims.record(db, "company:Acme")
    assert r["settled"] == 5 and r["came_true_pct"] == 60.0 and r["counts"]["delayed"] == 2 and r["counts"]["cancelled"] == 1


def test_the_api_and_the_contact_panel(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch, s: Any) -> None:
    monkeypatch.setattr(s, "radar_mode", "shadow")
    closes(db, "BTC", days(NOW - timedelta(days=1), [90_000, 90_000]))
    story(db, f"Tom Lee predicts Bitcoin will hit $250,000 by end of {Y1}", 2, source="CNBC")
    assert client.post("/api/terminal/radar/run").status_code == 200
    v = client.get("/api/terminal/radar/claims").json()
    c = v["open"][0]
    assert c["speaker"] == "Tom Lee" and c["label"] == "Open" and v["records"][0]["speaker_key"] == "person:Tom Lee"
    rec = client.get("/api/terminal/radar/speakers", params={"key": "person:Tom Lee"}).json()
    assert rec["claims"] == 1 and rec["history"][0]["id"] == c["id"]
    assert client.get("/api/terminal/radar/speakers", params={"key": "person:Nobody"}).status_code == 404
    contact = client.get("/api/terminal/radar/contact", params={"key": c["source"]["key"]}).json()
    assert contact["claims"][0]["id"] == c["id"]
    r = client.post(f"/api/terminal/radar/claims/{c['id']}", json={"status": "dismissed", "note": "a quote"})
    assert r.status_code == 200 and r.json()["status"] == "dismissed"
    assert client.post(f"/api/terminal/radar/claims/{c['id']}", json={"status": "contradicted", "note": "he lied"}).status_code == 422


def test_the_claims_view_lists_delayed_claims_apart(db: Session) -> None:
    for n, st in enumerate(["open", "delayed", "cancelled", "contradicted", "unresolved"]):
        db.add(RdClaim(key=f"v{n}", kind="promise", speaker="Acme", speaker_key="company:Acme", claim=f"c{n}", made_at=NOW - timedelta(days=n),
                       source={}, status=st, resolved_at=NOW if st != "open" else None, resolution={}, evidence=[], subject=[]))
    db.commit()
    v = view.claims_view(db, NOW)
    assert [c["status"] for c in v["delayed"]] == ["delayed"] and {c["status"] for c in v["settled"]} == {"cancelled", "contradicted", "unresolved"}
    assert v["counts"]["delayed"] == 1 and v["labels"]["contradicted"].startswith("Incorrect")
