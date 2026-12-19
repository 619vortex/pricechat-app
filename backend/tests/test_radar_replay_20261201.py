"""Historical replay (owner, 2026-12-01 overnight): the radar over the News Desk's real 2026-11-16..23 stories, step by step, with no
look-ahead, measured against the editor's labels and the desk's releases. Here a small slice (the full week runs in ops/radar/replay.py)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.newsdesk import NdStory
from app.models.radar import RdItem
from app.radar import replay
from tests.test_radar_memory_20261201 import s  # noqa: F401  (s: fixture)


def test_reports_enter_only_at_their_own_time(db: Session, s: Any) -> None:
    ev = replay.load()
    feed = replay.rows(ev)
    assert feed == sorted(feed, key=lambda r: r[0]) and len(feed) > 1000
    first_day = [e for e in ev if (replay._t(e.get("first_seen")) or feed[0][0]) < feed[0][0] + timedelta(hours=12)]
    out = replay.run(db, s, first_day, step=timedelta(hours=1), end=feed[0][0] + timedelta(hours=12))
    assert out["inserted_after_their_time"] == 0 and out["ticks"] >= 12
    latest = max(st.published_at for st in db.scalars(select(NdStory)))
    assert replay._t(latest.isoformat()) <= feed[0][0] + timedelta(hours=12)


def test_the_replay_is_measured_without_look_ahead(db: Session, s: Any) -> None:
    ev = replay.load()
    feed = replay.rows(ev)
    end = feed[0][0] + timedelta(hours=36)
    out = replay.run(db, s, ev, step=timedelta(hours=2), end=end)
    assert out["inserted_after_their_time"] == 0
    assert db.scalar(select(RdItem.id)) is not None
    m = replay.evaluate(db, ev)
    assert m["look_ahead_violations"] == {"early": 0, "narrative": 0}
    assert m["events"] > 0 and set(m) >= {"important", "stay_out", "desk_releases", "totals", "rows"}
    for r in m["rows"]:
        if r["flagged_at"] and r["first_report"]:
            assert replay._t(r["flagged_at"]) >= replay._t(r["first_report"])  # never credited before its own first report
