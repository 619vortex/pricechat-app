"""Intelligence quality (owner, 2026-12-01): value to traders ranks every finding, genuine exclusives are told apart from stories the desks
ignored, one ranked "top intelligence" list, and two denials of the same report are not a contradiction (out-of-sample replay findings)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy.orm import Session

from app.radar import briefing, contradictions, value
from tests.test_radar_memory_20261201 import NOW, run, s, story  # noqa: F401  (s: fixture)


def test_value_ranks_market_consequence_above_soft_and_commentary() -> None:
    hi = value.score("Norse Atlantic files for bankruptcy, halts flights and ticket sales", sources=2, on_record=2, sector="stocks")
    deal = value.score("CrowdStrike to buy Zscaler in $44 billion deal", sources=2, on_record=2, sector="stocks")
    soft = value.score("Anthropic IPO Is Creating Luxury Home Buyers, Says Realtor Serhant", sources=3, on_record=2)
    talk = value.score("Italy expresses concern to Ukraine over Libya ship attacks – Europe live", sources=2, on_record=1, sector="geo")
    assert hi["score"] > soft["score"] and deal["score"] > soft["score"] and hi["score"] > talk["score"]
    assert deal["level"] in ("medium", "high") and any("$44 billion" in r for r in deal["reasons"])
    assert talk["level"] == "low"
    assert "opinion or commentary" in soft["reasons"] or soft["level"] == "low"


def test_geopolitics_with_a_market_channel_is_not_penalised() -> None:
    gulf = value.score("Iran says three tankers hit mines in Hormuz despite U.S. escort", sources=3, on_record=3, sector="geo")
    war = value.score("Houthi drones strike Saudi refinery", sources=2, on_record=2, sector="geo")
    far = value.score("Bus carrying students crashes in Myanmar, killing 24", sources=2, on_record=2, sector="geo")
    assert gulf["score"] > far["score"] and war["score"] > far["score"]
    assert "no clear market channel" in far["reasons"]


def test_value_of_a_story_counts_independent_on_record_sources() -> None:
    def it(title: str, src: str, tier: int) -> Any:
        return SimpleNamespace(title=title, source=src, tier=tier, kind="news", facts={}, entities=["company:Nvidia"], sector="stocks")

    one = value.of_items([it("Nvidia shares sink after SEC probe report", "blog", 2)])
    three = value.of_items([it("Nvidia shares sink after SEC probe report", s_, 1) for s_ in ("Reuters", "Bloomberg", "FT")])
    assert three["score"] > one["score"] and any("on-record" in r for r in three["reasons"])


def test_briefing_separates_exclusives_from_stories_desks_ignored(db: Session, s: Any) -> None:
    story(db, "Coinbase shares plunge as SEC sues exchange over staking", 8, source="Reuters", category="crypto")
    story(db, "SEC sues Coinbase over staking program, shares plunge", 5, source="Bloomberg", category="crypto")
    story(db, "Japan hosts state banquet for visiting Thai king", 7, source="The Guardian")
    story(db, "Japan state banquet welcomes Thai king on visit", 4, source="Reuters")
    run(db, s)
    b = briefing.build(db, NOW, s)
    assert [m["title"] for m in b["missing"]] and all("Japan" not in m["title"] for m in b["missing"])
    assert any("Coinbase" in m["title"] for m in b["missing"])
    assert any("Japan" in m["title"] for m in b["ignored"])
    assert b["missing"][0]["why_it_matters"] and b["missing"][0]["value_level"] in ("medium", "high")
    assert b["top"] and b["top"][0]["value"] >= b["top"][-1]["value"] and b["top"][0]["label"]


def test_two_denials_of_the_same_report_agree() -> None:
    def it(title: str, denial: bool) -> Any:
        return SimpleNamespace(title=title, kind="news", tier=1, facts={"denial": denial}, entities=["company:SpaceX"], at=NOW, source="x")

    a = it("SpaceX denies report linking Starlink to Iranian attacks on U.S. forces", True)
    b = it("SpaceX says Washington Post report on Starlink and Iran is 'patently false'", False)
    assert contradictions.candidates(a, b) is None
    _ = timedelta


import pytest as _pytest_reads


@_pytest_reads.fixture(autouse=True)
def _preview_reads_on(monkeypatch):
    """These tests measure against the Telegram benchmark desks (stored tb_posts). Production keeps the reads paused
    (TELEGRAM_PREVIEW_READS=off, owner 2026-12-03); the paused behaviour is tested in test_coverage_restore_20261203.py."""
    from app.terminal import benchmark as _bench

    monkeypatch.setattr(_bench, "reads_on", lambda settings=None: True)
