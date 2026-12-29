"""Intelligence Radar R7, the Financial Knowledge Graph (owner, 2026-12-01 overnight): entities connected through reports, stories, narratives
and claims; persistent entity profiles with their history; relationships between seemingly unrelated stories; every entity explorable."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.radar import RdClaim, RdEdge, RdNarrative, RdThread
from app.radar import graph, memory
from tests.test_radar_memory_20261201 import NOW, run, s, story  # noqa: F401  (s: fixture)


def edge(db: Session, a: str, b: str) -> RdEdge | None:
    x, y = sorted((a, b))
    return db.scalar(select(RdEdge).where(RdEdge.a == x, RdEdge.b == y))


def _iran_oil(db: Session) -> None:
    for h, (t, src) in enumerate([("Oil jumps as Iran threatens Hormuz shipping", "Reuters"), ("Brent climbs on Iran tensions", "Bloomberg"),
                                  ("Iran sanctions tighten oil supply", "FT"), ("Oil traders price Iran risk", "WSJ")]):
        story(db, t, 100 - h * 10, source=src, category="commodities")


def test_reports_naming_two_entities_connect_them_once(db: Session, s: Any) -> None:
    _iran_oil(db)
    run(db, s)
    e = edge(db, "asset:OIL", "country:Iran")
    assert e is not None and e.kinds["comention"] == 4 and e.kinds.get("narrative", 0) <= 1 and len(e.examples) == 4 and e.examples[0]["source"]
    memory.ingest(db, NOW)
    graph.build(db, NOW)
    assert edge(db, "asset:OIL", "country:Iran").kinds["comention"] == 4  # watermarked: never counted twice


def test_narratives_and_claims_add_their_own_kinds_of_relationship(db: Session, s: Any) -> None:
    db.add(RdNarrative(key="asset:BTC|inst:Fed", title="Bitcoin and the Fed", entities=["asset:BTC", "inst:Fed"], first_at=NOW, discovered_at=NOW, latest_at=NOW,
                       latest={}, evidence=[], stats={}, competitor={}, thread_ids=[], state="active"))
    db.add(RdClaim(key="c1", kind="prediction", speaker="Tom Lee", speaker_key="person:Tom Lee", claim="Bitcoin to $250k", subject=["asset:BTC"],
                   made_at=NOW, source={"key": "story:x", "name": "CNBC"}, status="open", resolution={}, evidence=[]))
    db.commit()
    graph.build(db, NOW)
    assert edge(db, "asset:BTC", "inst:Fed").kinds == {"narrative": 1}
    assert edge(db, "asset:BTC", "person:Tom Lee").kinds == {"claim": 1}
    graph.build(db, NOW)
    assert edge(db, "asset:BTC", "inst:Fed").count == 1


def test_an_entity_profile_shows_everything_terminal_knows(db: Session, s: Any) -> None:
    _iran_oil(db)
    story(db, f"Tesla plans to launch robotaxis in Q2 {NOW.year + 1}", 5, source="Reuters", category="stocks")
    run(db, s)
    p = graph.profile(db, "country:Iran", NOW)
    assert p["name"] == "Iran" and p["type"] == "country" and p["mentions"] == 4 and p["mentions_30d"] == 4
    assert [x["source"] for x in p["latest"]][:2] == ["WSJ", "FT"] and p["threads"] and sum(d["items"] for d in p["activity"]) == 4
    assert p["related"][0]["name"] == "Oil" and p["related"][0]["kinds"]["comention"] == 4 and p["related"][0]["examples"]
    t = graph.profile(db, "company:Tesla", NOW)
    assert t["claims_by"][0]["kind"] == "promise" and t["track_record"]["claims"] == 1
    with pytest.raises(LookupError):
        graph.profile(db, "company:Nobody", NOW)


def test_people_who_make_claims_are_entities_too(db: Session) -> None:
    db.add(RdClaim(key="c1", kind="prediction", speaker="Tom Lee", speaker_key="person:Tom Lee", claim="Bitcoin to $250k", subject=["asset:BTC"],
                   made_at=NOW, source={"name": "CNBC"}, status="fulfilled", resolution={}, evidence=[]))
    db.commit()
    p = graph.profile(db, "person:Tom Lee", NOW)
    assert p["name"] == "Tom Lee" and p["type"] == "person" and p["claims_by"][0]["claim"] == "Bitcoin to $250k" and p["track_record"]["settled"] == 1
    assert graph.directory(db, NOW, "tom")[0]["key"] == "person:Tom Lee"


def test_stories_that_look_unrelated_are_connected_through_the_graph(db: Session, s: Any) -> None:
    _iran_oil(db)  # builds the Iran-Oil relationship
    run(db, s, NOW - timedelta(hours=40))
    for h, t in enumerate(["Iran parliament votes on nuclear talks deadline", "Iran parliament sets nuclear talks deadline"]):
        story(db, t, 6 - h, source=["Reuters", "AP"][h], category="politics")
    for h, t in enumerate(["Crude inventories fall, Brent extends gains", "Brent extends gains as crude inventories fall"]):
        story(db, t, 5 - h, source=["Bloomberg", "CNBC"][h], category="commodities")
    run(db, s)
    got = graph.connections(db, NOW)
    pair = next(c for c in got if {"Iran", "Oil"} == {c["via"]["from"], c["via"]["to"]})
    assert pair["via"]["count"] >= 3 and "named together in" in pair["why"] and pair["via"]["examples"]
    ids = {pair["a"]["id"], pair["b"]["id"]}
    ths = {t.id: t for t in db.scalars(select(RdThread).where(RdThread.id.in_(ids)))}
    assert len(ths) == 2 and not set(ths[pair["a"]["id"]].entities) & set(ths[pair["b"]["id"]].entities) - {"theme:Hormuz"}


def test_the_api(client: TestClient, db: Session, s: Any) -> None:
    _iran_oil(db)
    run(db, s)
    r = client.get("/api/terminal/radar/entities").json()
    assert {e["key"] for e in r["entities"]} >= {"country:Iran", "asset:OIL"} and "connections" in r
    p = client.get("/api/terminal/radar/entity", params={"key": "asset:OIL"}).json()
    assert p["name"] == "Oil" and p["related"][0]["key"] == "country:Iran"
    assert client.get("/api/terminal/radar/entity", params={"key": "asset:NOPE"}).status_code == 404
