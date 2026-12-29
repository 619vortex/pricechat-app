"""Research Desk (owner, 2026-12-01): important unanswered questions from what the radar holds, investigated in its own memory, answered with
sources and a confidence, watched while unresolved, a strong answer becomes a pending Finding, and a daily "what Terminal discovered" in
sentences. Quality over quantity: value 50+, at most 4 new a day."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.findings import TmFinding
from app.models.radar import RdResearch
from app.radar import research
from tests.test_radar_memory_20261201 import NOW, run, s, story  # noqa: F401  (s: fixture)


def _q(db: Session) -> RdResearch:
    return db.scalar(select(RdResearch).where(RdResearch.kind == "confirm"))


def test_a_valuable_single_report_becomes_a_question_and_is_answered_by_on_record_sources(db: Session, s: Any) -> None:
    story(db, "Norse Atlantic files for bankruptcy, halts all flights", 3, source="Reuters", category="stocks")
    story(db, "Celebrity chef opens new restaurant in Oslo", 3, source="BBC", category="stocks")  # no value to traders: never a question
    run(db, s, NOW - timedelta(hours=2))
    q = _q(db)
    assert q is not None and q.status == "investigating" and "Norse Atlantic" in q.question and q.value >= research.MIN_VALUE
    assert not any("chef" in r.question for r in db.scalars(select(RdResearch)))
    story(db, "Norse Atlantic halts flights after bankruptcy filing", 1.5, source="Bloomberg", category="stocks")
    run(db, s, NOW - timedelta(hours=1))
    db.refresh(q)
    assert q.status == "answered" and q.verdict == "supported" and q.confidence == "medium"
    assert {e["source"] for e in q.evidence if e["role"] == "supports"} >= {"Bloomberg"}
    assert q.report["written_by"] == "rules" and "Yes, on the record" in q.report["answer"] and q.report["sources"]
    story(db, "Norse Atlantic bankruptcy filing halts all flights", 0.5, source="Financial Times", category="stocks")
    run(db, s, NOW)
    db.refresh(q)
    assert q.confidence == "high" and any(l["what"].startswith("revised") for l in q.log)
    f = db.scalar(select(TmFinding).where(TmFinding.kind == "research"))
    # waits for the owner: pending when every source is cleared for publication, else internal (shown, never published)
    assert f is not None and q.finding_id == f.id and f.status == ("pending" if f.cleared else "internal")


def test_an_on_record_denial_contradicts(db: Session, s: Any) -> None:
    story(db, "Coinbase to delist USDT for European users, sources say", 3, source="Reuters", category="crypto")
    run(db, s, NOW - timedelta(hours=2))
    q = _q(db)
    if q is None:  # hedged reports are not questions of their own: open one from the plain report
        story(db, "Coinbase to delist USDT for European users", 2.5, source="Reuters", category="crypto")
        run(db, s, NOW - timedelta(hours=2))
        q = _q(db)
    assert q is not None
    story(db, "Coinbase denies plans to delist USDT for European users", 1, source="Bloomberg", category="crypto")
    run(db, s, NOW)
    db.refresh(q)
    assert q.verdict == "contradicted" and any(e["role"] == "contradicts" for e in q.evidence)


def test_no_decisive_evidence_in_a_week_is_unanswered_and_still_watched(db: Session, s: Any) -> None:
    story(db, "Vistry shares plunge 30% as housebuilder issues profit warning", 1, source="Reuters", category="stocks")
    run(db, s, NOW)
    q = _q(db)
    assert q is not None
    run(db, s, NOW + timedelta(days=8))
    db.refresh(q)
    assert q.status == "unanswered" and any("still watched" in l["what"] for l in q.log)
    story(db, "Vistry issues profit warning as shares plunge 30%", -8 * 24 - 1, source="Bloomberg", category="stocks")
    story(db, "Vistry shares plunge 30% on profit warning", -8 * 24 - 1.2, source="Financial Times", category="stocks")
    run(db, s, NOW + timedelta(days=8, hours=2))
    db.refresh(q)
    assert q.status == "answered" and q.verdict == "supported"


def test_quality_over_quantity_at_most_four_new_a_day(db: Session, s: Any) -> None:
    for n, name in enumerate(("Tesla", "Nvidia", "Apple", "Microsoft", "Amazon", "Meta")):
        story(db, f"{name} shares plunge 9% after SEC opens probe", 2 + n * 0.1, source="Reuters", category="stocks")
    run(db, s)
    assert len(list(db.scalars(select(RdResearch)))) == research.NEW_PER_DAY


def test_the_pc_may_word_the_report_but_never_add_a_figure() -> None:
    r = RdResearch(key="k", kind="confirm", question="q", claim="Norse Atlantic files for bankruptcy", subject=["company:Norse"], origin="", value=60,
                   status="answered", opened_at=NOW, evidence=[{"title": "Norse Atlantic halts flights after bankruptcy filing", "source": "Bloomberg", "tier": 1,
                                                                 "at": NOW.isoformat(), "url": None, "role": "supports", "item": 1}],
                   history=[], log=[], report={}, gap={})
    assert research.numbers_ok("Bloomberg confirms the bankruptcy filing.", r)
    assert not research.numbers_ok("Bloomberg confirms the filing; 2,400 jobs are at risk.", r)  # 2,400 is in no source


def test_what_terminal_discovered_today_is_sentences_not_statistics(db: Session, s: Any, client: TestClient) -> None:
    story(db, "Norse Atlantic files for bankruptcy, halts all flights", 3, source="Reuters", category="stocks")
    run(db, s, NOW - timedelta(hours=2))
    story(db, "Norse Atlantic halts flights after bankruptcy filing", 1.5, source="Bloomberg", category="stocks")
    run(db, s, NOW)
    d = research.discoveries(db, NOW)
    assert d and d[0]["kind"] == "answer" and "Yes, on the record" in d[0]["text"] and "Bloomberg" in d[0]["text"]
    assert not any(ch.isdigit() and "passes" in d[0]["text"] for ch in d[0]["text"])
    v = client.get("/api/terminal/radar/research").json()
    assert set(v) >= {"discovered_today", "investigating", "new_discoveries", "unanswered", "completed", "ready"}
    assert v["completed"][0]["verdict"] == "supported"
    rid = v["completed"][0]["id"]
    assert client.post(f"/api/terminal/radar/research/{rid}/dismiss", json={"note": "not ours"}).json()["status"] == "dismissed"
