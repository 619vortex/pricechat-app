"""X engagement learning (owner, 2026-12-02). TEST FIXTURES: made-up posts and metric snapshots; nothing reads X."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.social import x_learning as xl

T0 = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)


def row(i: int, text: str, imp: int, likes: int = 0, replies: int = 0, lane: str = "news", cp: str = "24h", image: bool | None = True,
        hours: int = 0) -> dict[str, Any]:
    at = T0 + timedelta(hours=hours or i * 7)
    f = xl.features(text, {"lane_group": lane, "has_image": image, "published_at": at.isoformat(), "hour": at.hour})
    m = {"impressions": imp, "likes": likes, "replies": replies, "reposts": 0, "quotes": 0, "bookmarks": 0, "engagement": likes + replies,
         "rate": round((likes + replies) / imp, 4) if imp else None, "profile_visits": None}
    return {"x_id": str(i), "url": "", "published_at": at.isoformat(), "text": text, "age_h": 100, "f": f, "checkpoint": cp, "m": m, "latest": {}}


def test_features_read_the_headline() -> None:
    f = xl.features("Coinbase CEO Brian Armstrong says Bitcoin has found its bottom")
    assert (f["asset"], f["named"], f["who"], f["attributed_claim"], f["contested"], f["discussion"]) == ("BTC", "person", "brian armstrong", True, True, "high")
    g = xl.features("BREAKING: Gold hits a record high, the first time since 1980")
    assert g["structure"] == "label: BREAKING" and g["record_or_history"] and g["asset"] == "gold/silver"
    assert xl.features("$4.2 billion flowed into Bitcoin ETFs this week")["structure"] == "number first"
    assert xl.features("Is this the top?")["structure"] == "question"


def test_same_age_only_and_shrinkage_beats_tiny_denominators() -> None:
    rows = [row(i, f"Bitcoin ETF flows update {i}", 40, likes=1) for i in range(12)]
    rows.append(row(50, "Coinbase CEO says Bitcoin bottom is in", 47, likes=2, replies=2))
    rows.append(row(51, "tiny post", 3, likes=1))  # 33 % on 3 impressions: not a winner
    rows.append(row(52, "young post", 400, likes=1, cp="6h"))  # measured at 6 h: only in the 6 h tables
    a = xl.analyse(rows)
    top = a["checkpoints"]["24h"]["top10"]
    assert top[0]["x_id"] == "50" and all(t["x_id"] != "51" for t in top)
    assert a["measured"] == {"24h": 14, "6h": 1}
    assert all(t["x_id"] != "52" for t in top)


def test_distribution_vs_content() -> None:
    rows = [row(i, f"Fed holds rates {i}", 100, likes=3) for i in range(10)]
    rows.append(row(20, "Fed holds rates again", 20, likes=1))  # few impressions, fine rate: distribution
    rows.append(row(21, "Fed something", 120, likes=0))  # normal reach, nothing: content
    a = xl.analyse(rows)
    dx = {r["x_id"]: r["diagnosis"] for r in rows if "diagnosis" in r}
    assert dx["20"] == "distribution" and dx["21"] == "content" and a["checkpoints"]["24h"]["diagnosis"]["ok"] >= 8


def test_learning_needs_samples_and_never_rewards_clickbait() -> None:
    rows = [row(i, f"Is Bitcoin going to {i}?", 50, likes=4) for i in range(8)]  # questions that happened to do well
    rows += [row(100 + i, f"Saylor says Bitcoin buys continue {i}", 50, likes=3, replies=1) for i in range(8)]
    rows += [row(200 + i, f"Oil prices steady {i}", 50) for i in range(8)]
    model = xl.learn(xl.analyse(rows))
    assert model["weights"]["structure=question"]["engagement"] <= 0  # never a positive weight for a bare question
    assert model["weights"]["named=person"]["engagement"] > 0
    out = xl.assess("Is the bottom in?!", model)
    assert any("question" in f for f in out["flags"]) and out["advisory"] is True
    tip = xl.assess("Bitcoin bottom may be in", model, facts={"quote_by": "Coinbase CEO Brian Armstrong"})
    assert any("name" in t for t in tip["suggestions"])
    assert "BREAKING" in xl.assess("BREAKING: oil steady", model)["flags"][0]


def test_report_reads_stored_data_only(db) -> None:  # type: ignore[no-untyped-def]
    out = xl.report(db)
    assert out["posts"] == 0 and out["model"]["n"] == 0


def test_bottomed_counts_as_a_contested_claim() -> None:
    f = xl.features("JUST IN: Coinbase CEO says Bitcoin $BTC has 'probably' bottomed as it heads for worst month since 2022")
    assert f["contested"] and f["record_or_history"] and f["discussion"] == "high"
