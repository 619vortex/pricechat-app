"""The owner's daily intelligence and performance report (app/terminal/dailyops)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app import alerts
from app.models.newsdesk import NdValidation
from app.models.reconnect import KrTag
from app.models.routing import ScheduledJob
from app.radar import memory
from app.terminal import dailyops
from tests.test_radar_memory_20261201 import NOW, s  # noqa: F401  (s: fixture)


def test_every_section_is_there_with_examples_and_one_failing_section_never_blanks_the_rest(db: Session, s: Any,
                                                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    db.add(NdValidation(kind="image", ref="telegram:1", flag="bad image: licence not on the allow-list: CC BY-NC",
                        data={"headline": "Nvidia beats estimates", "licence": "CC BY-NC", "problems": ["licence not on the allow-list: CC BY-NC"]},
                        created_at=NOW - timedelta(hours=2)))
    db.add(KrTag(chat_id=-1, user_id=7, slot="d#1", mode="shadow", status="drafted", picked_at=NOW - timedelta(hours=3), template="gen_plan",
                 text='<a href="tg://user?id=7">Ann</a>, are you mostly trading or mostly holding these days?\n\n<i>footer</i>', detail={}))
    db.add(ScheduledJob(name="newsdesk.radar", interval_seconds=300, consecutive_failures=2, last_error="boom", enabled=True,
                        last_run_at=NOW - timedelta(minutes=5), last_duration_ms=41000))
    db.commit()
    monkeypatch.setattr(dailyops, "_intel", lambda *a: (_ for _ in ()).throw(RuntimeError("radar off")))
    text = dailyops.message(db, NOW, s)
    assert "intel: not available (RuntimeError)" in text
    assert "🧪 Research Desk" in text and "🔥 Viral Radar" in text
    assert "CC BY-NC" in text and "Nvidia beats estimates" in text  # the flagged picture, as an example
    assert "Ann, are you mostly trading or mostly holding these days?" in text and "<a href" not in text  # the draft itself, no markup
    assert "newsdesk.radar: 2 in a row" in text and "slowest: newsdesk.radar 41s" in text
    assert len(text) <= 4000


def test_sent_once_a_day_from_eight_utc_in_the_radars_own_state(db: Session, s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []

    async def fake(db: Any, key: str, text: str, **kw: Any) -> bool:
        sent.append(key)
        return True

    monkeypatch.setattr(alerts, "notify_owner", fake)
    early = NOW.replace(hour=7, minute=55)
    assert asyncio.run(dailyops.tick(db, early, s)) == "" and not sent
    late = NOW.replace(hour=8, minute=3)
    assert asyncio.run(dailyops.tick(db, late, s)) == "sent"
    assert asyncio.run(dailyops.tick(db, late + timedelta(hours=3), s)) == ""
    assert sent == [f"ops:report:{late.date().isoformat()}"]
    _, st = memory._state(db, late)
    assert st["ops_report_sent"] == late.date().isoformat()
    assert asyncio.run(dailyops.tick(db, late + timedelta(days=1), s)) == "sent"
