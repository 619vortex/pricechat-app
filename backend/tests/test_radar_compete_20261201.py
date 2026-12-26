"""Benchmark › Head to head (owner, 2026-12-01): relevance, radar speed, genuine exclusives and corrections, per desk and for us."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.radar import compete
from tests.test_radar_memory_20261201 import NOW, run, s, story  # noqa: F401  (s: fixture)


def test_head_to_head_measures_relevance_radar_speed_and_corrections(db: Session, s: Any) -> None:
    story(db, "Coinbase shares plunge as SEC sues exchange over staking", 2, source="Reuters", category="crypto")
    run(db, s)
    db.add(TbPost(source="WatcherGuru", message_id=1, text="JUST IN: SEC sues Coinbase over staking, shares plunge",
                  headline="SEC sues Coinbase over staking, shares plunge", posted_at=NOW - timedelta(minutes=30)))
    db.add(TbPost(source="WatcherGuru", message_id=2, text="Good morning crypto fam", headline="Good morning crypto fam",
                  posted_at=NOW - timedelta(minutes=20), removed_at=NOW))
    db.commit()
    h = compete.head_to_head(db, NOW, 1)
    wg = next(d for d in h["desks"] if d["channel"] == "WatcherGuru")
    assert wg["posts"] == 2 and wg["relevant_pct"] == 50.0
    assert wg["radar_had_it_pct"] == 50.0 and wg["radar_lead_median_min"] == 90.0 and wg["radar_ahead_pct"] == 100.0
    assert wg["deleted"] == 1 and wg["corrections_pct"] == 50.0
    assert set(h["originality"]) >= {"exclusives", "ignored_by_desks"} and h["notes"]


def test_the_route(client: TestClient) -> None:
    r = client.get("/api/terminal/benchmark/head-to-head?days=7")
    assert r.status_code == 200 and "desks" in r.json() and "ours" in r.json()


import pytest as _pytest_reads


@_pytest_reads.fixture(autouse=True)
def _preview_reads_on(monkeypatch):
    """These tests measure against the Telegram benchmark desks (stored tb_posts). Production keeps the reads paused
    (TELEGRAM_PREVIEW_READS=off, owner 2026-12-03); the paused behaviour is tested in test_coverage_restore_20261203.py."""
    from app.terminal import benchmark as _bench

    monkeypatch.setattr(_bench, "reads_on", lambda settings=None: True)
