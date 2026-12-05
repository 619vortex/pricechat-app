"""Terminal Intelligence Radar v0 (owner, 2026-12-01): a read-only view of the last week by sector and age, and the subjects that keep
coming back across time (threads)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.benchmark import EdSignal
from app.models.findings import TmFinding
from app.models.newsdesk import NdEvent
from app.terminal import radar

NOW = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)


def event(db: Session, n: int, headline: str, hours_ago: float, **kw) -> NdEvent:
    ev = NdEvent(key=f"story:https://x.test/{n}", kind=kw.pop("kind", "news"), title=headline, headline=headline, first_seen=NOW - timedelta(hours=hours_ago),
                 status=kw.pop("status", "released"), virality=kw.pop("virality", 60), category=kw.pop("category", "crypto"), facts=kw.pop("facts", {}), **kw)
    db.add(ev)
    db.commit()
    return ev


def signal(db: Session, n: int, title: str, hours_ago: float, kind: str = "market", **facts) -> EdSignal:
    s = EdSignal(key=f"sig{n}", kind=kind, source="hyperliquid", title=title, at=NOW - timedelta(hours=hours_ago), tier=0, facts=facts)
    db.add(s)
    db.commit()
    return s


def test_subjects_come_from_facts_names_and_cashtags() -> None:
    assert radar.subjects_of("Bitcoin slides as Fed holds", {"tickers": ["BTC"]}) == ["BTC", "Fed"]
    assert radar.subjects_of("Gold hits a record", {"asset": "xyz:GOLD"}) == ["GOLD"]
    assert radar.subjects_of("$PEPE jumps 30%") == ["PEPE"]
    assert radar.subjects_of("Ethereum and ether both") == ["ETH"]


def test_rings_and_angles_are_stable() -> None:
    assert radar._radius(0) < radar._radius(0.9) < radar._radius(5) < radar._radius(20) < radar._radius(150) <= 1.0
    a = radar._angle("crypto", "event:1")
    assert a == radar._angle("crypto", "event:1") and 0 <= a < 60
    assert 240 <= radar._angle("geo", "event:1") < 300


def test_view_places_every_kind_and_skips_old_or_rejected(db: Session) -> None:
    event(db, 1, "Bitcoin falls below $60,000", 0.5, facts={"tickers": ["BTC"]})
    event(db, 2, "Old story", 200)
    event(db, 3, "Iran closes the strait", 3, category="politics")
    signal(db, 1, "BTC down 3.1% in 1h", 0.7, asset="BTC", cls="crypto", ratio=2.2)
    db.add(TmFinding(key="f1", kind="record", subject="GOLD", headline="Gold at a record", found_at=NOW - timedelta(hours=10), score=70, status="pending"))
    db.add(TmFinding(key="f2", kind="record", subject="SILVER", headline="Rejected one", found_at=NOW - timedelta(hours=1), score=70, status="rejected"))
    db.commit()
    v = radar.view(db, NOW)
    titles = {b["title"] for b in v["blips"]}
    assert titles == {"Bitcoin falls below $60,000", "Iran closes the strait", "BTC down 3.1% in 1h", "Gold at a record"}
    by = {b["title"]: b for b in v["blips"]}
    assert by["Iran closes the strait"]["sector"] == "geo"
    assert by["Gold at a record"]["sector"] == "commodities"
    assert by["BTC down 3.1% in 1h"]["kind"] == "signal"
    assert v["last_hour"] == 2 and v["counts"] == {"story": 2, "signal": 1, "finding": 1}
    assert [s["key"] for s in v["sectors"]][0] == "crypto"


def test_a_subject_seen_across_hours_and_kinds_becomes_a_developing_thread(db: Session) -> None:
    event(db, 1, "Bitcoin ETF outflows hit $1bn", 30, facts={"tickers": ["BTC"]})
    event(db, 2, "Bitcoin slides as miners sell", 9, facts={"tickers": ["BTC"]})
    signal(db, 1, "BTC down 3.1% in 1h", 1, asset="BTC", cls="crypto", ratio=2.2)
    event(db, 3, "One-off story about Nvidia", 2, category="stocks")
    th = radar.view(db, NOW)["threads"]
    assert [t["subject"] for t in th] == ["BTC"]
    t = th[0]
    assert t["count"] == 3 and t["kinds"] == ["signal", "story"] and t["state"] == "developing" and t["latest"] == "BTC down 3.1% in 1h"
    assert t["span_h"] == 29.0


def test_follow_ups_are_marked(db: Session) -> None:
    first = event(db, 1, "Exchange halts withdrawals", 5)
    event(db, 2, "Exchange resumes withdrawals", 1, kind="update", parent_id=first.id)
    blips = {b["title"]: b for b in radar.view(db, NOW)["blips"]}
    assert blips["Exchange resumes withdrawals"]["kind"] == "update"
    assert blips["Exchange resumes withdrawals"]["parent"] == f"event:{first.id}"
