"""Intelligence Radar R10, Intelligence Learning (owner, 2026-12-01 overnight): measured precision, accuracy, speed and originality; recurring
mistakes and missed opportunities; proposed improvements with evidence; never a silent change to editorial rules."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.models.radar import RdClaim, RdEarly, RdItem, RdNarrative
from app.radar import early, learning
from tests.test_radar_early_20261201 import _sol_etf_theme
from tests.test_radar_memory_20261201 import NOW


def _signals(db: Session, kind: str, useful: int, noise: int, lead: int = 120, subject: str = "asset:SOL") -> None:
    for i in range(useful + noise):
        st = "useful" if i < useful else "noise"
        db.add(RdEarly(key=f"{kind}{i}", kind=kind, subject=[subject], subject_key=f"{subject}{i}", title="x", detected_at=NOW - timedelta(days=2), status=st,
                       metrics={}, coverage={}, evidence=[], outcome={"lead_min": lead} if st == "useful" else {}))
    db.commit()


def test_early_signal_precision_and_lead_are_measured_by_detector(db: Session) -> None:
    _signals(db, "theme", 2, 8)
    _signals(db, "cluster", 3, 1, lead=300)
    m = learning.measure(db, NOW)["early_signals"]
    assert m["theme"]["precision_pct"] == 20.0 and m["cluster"]["precision_pct"] == 75.0 and m["cluster"]["median_lead_min"] == 300.0


def test_narrative_accuracy_speed_and_originality(db: Session) -> None:
    for i, (outcome, sources, state) in enumerate([("ahead", 5, "active"), ("not_covered", 4, "active"), ("behind", 2, "fading"), ("pending", 1, "fading")]):
        db.add(RdNarrative(key=f"n{i}", title=f"N{i}", entities=["asset:BTC"], first_at=NOW - timedelta(days=5), discovered_at=NOW - timedelta(days=4), latest_at=NOW,
                           latest={}, evidence=[], stats={"sources": sources}, state=state,
                           competitor={"outcome": outcome, "discovery_lead_min": 90} if outcome != "pending" else {"outcome": "pending"}, thread_ids=[]))
    db.commit()
    n = learning.measure(db, NOW)["narratives"]
    assert n["judged"] == 4 and n["held_up"] == 3 and n["accuracy_pct"] == 75.0
    assert n["ahead_of_desks"] == 1 and n["only_terminal"] == 1 and n["ahead_pct"] == 50.0 and n["originality_pct"] == 66.7 and n["median_lead_min"] == 90.0


def test_missed_opportunities_are_desk_stories_terminal_had_first_but_never_flagged(db: Session) -> None:
    db.add(RdItem(key="r1", kind="news", title="Kraken files confidentially for an IPO", source="Reuters", tier=1, at=NOW - timedelta(hours=5),
                  entities=["company:Kraken"], facts={}))
    db.add(TbPost(source="WatcherGuru", message_id=1, text="JUST IN: Kraken files for IPO", headline="Kraken files confidentially for an IPO", posted_at=NOW - timedelta(hours=2)))
    db.commit()
    miss = learning.missed(db, NOW)
    assert miss and miss[0]["desk"] == "WatcherGuru" and miss[0]["lead_min"] == 180 and miss[0]["source"] == "Reuters"


def test_recurring_mistakes_are_named_with_their_counts(db: Session) -> None:
    _signals(db, "theme", 1, 6, subject="theme:ETF")
    for i in range(3):
        db.add(RdClaim(key=f"d{i}", kind="prediction", speaker="X", speaker_key=f"person:X{i}", claim="c", made_at=NOW - timedelta(days=1), source={},
                       status="dismissed", resolution={}, evidence=[], subject=[]))
    db.commit()
    pats = {p["pattern"] for p in learning.mistakes(db, NOW)}
    assert "theme signals about themes are mostly noise" in pats and any(p.startswith("claims attributed to persons are often not claims") for p in pats)


def test_a_proposal_changes_nothing_until_the_owner_accepts_it_and_can_be_reverted(db: Session) -> None:
    _signals(db, "theme", 2, 8)
    props = learning.proposals(db, NOW)
    p = next(x for x in props if x["id"] == "theme-stricter")
    assert p["rule"] == "early.theme_ratio" and p["from"] == 3.0 and p["to"] == 4.0 and "Only 20.0%" in p["why"] and p["status"] == "proposed"
    assert learning.param(db, "early.theme_ratio", NOW) == 3.0  # proposed is not applied
    learning.decide(db, "theme-stricter", True, NOW)
    assert learning.param(db, "early.theme_ratio", NOW) == 4.0
    v = learning.view(db, NOW)
    assert v["overrides"]["early.theme_ratio"]["was"] == 3.0 and v["overrides"]["early.theme_ratio"]["proposal"] == "theme-stricter"
    learning.revert(db, "early.theme_ratio", NOW)
    assert learning.param(db, "early.theme_ratio", NOW) == 3.0


def test_the_detectors_read_an_accepted_override(db: Session) -> None:
    _sol_etf_theme(db)  # four items: an emerging theme at the default threshold of 3
    from app.radar import memory

    st, s = memory._state(db, NOW)
    s["overrides"] = {"early.theme_min": {"value": 5, "was": 3, "since": NOW.isoformat(), "by": "owner", "active": True}}
    memory._save(st, s, NOW)
    db.commit()
    assert early.detect(db, NOW)["theme"] == 0  # five items needed now
    s["overrides"]["early.theme_min"]["active"] = False
    memory._save(st, s, NOW)
    db.commit()
    assert early.detect(db, NOW)["theme"] == 1


def test_the_api(client: TestClient, db: Session) -> None:
    _signals(db, "theme", 2, 8)
    r = client.get("/api/terminal/radar/learning").json()
    assert set(r) >= {"measures", "mistakes", "proposals", "overrides", "rules"} and r["rules"]["early.theme_ratio"]["value"] == 3.0
    pid = r["proposals"][0]["id"]
    assert client.post(f"/api/terminal/radar/learning/proposals/{pid}", json={"accept": False}).json()["status"] == "rejected"
    assert client.post("/api/terminal/radar/learning/proposals/nope", json={"accept": True}).status_code == 404
    assert client.post("/api/terminal/radar/learning/overrides/early.theme_ratio/revert").status_code == 404
