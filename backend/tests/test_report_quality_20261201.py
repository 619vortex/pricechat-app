"""Fixes from the first real daily report (production backup 2026-12-01 10:52 UTC): a stale watchlist copy hid a viral post's growth, every
link preview was flagged as "stretched", a recomputed finding appeared twice in the top ten, and a not-looked-up author showed as a bare "@"."""

from __future__ import annotations

import io
from datetime import timedelta
from typing import Any

from PIL import Image
from sqlalchemy.orm import Session

from app.models.findings import TmFinding
from app.newsdesk import validation
from app.radar import top, viral
from app.terminal import dailyops
from tests.test_radar_memory_20261201 import NOW, s  # noqa: F401  (s: fixture)
from tests.test_radar_viral_20261201 import m


def test_a_stale_lower_reading_never_replaces_a_newer_one(db: Session) -> None:
    kw = dict(post_id="c1", handle="CENTCOM", text="CENTCOM forces struck an Iranian sea drone in the Strait of Hormuz", url="https://x.com/CENTCOM/status/1",
              posted_at=NOW - timedelta(hours=20), source="watchlist")
    v = viral.upsert(db, NOW - timedelta(hours=2), metrics=m(167, 59, 15, 6), **kw)  # type: ignore[arg-type]
    viral.upsert(db, NOW - timedelta(hours=1), metrics=m(9462, 1795, 369, 159), **kw)  # type: ignore[arg-type]
    viral.upsert(db, NOW, metrics=m(167, 59, 15, 6), **kw)  # type: ignore[arg-type]  # the watchlist signal's old copy again
    assert [r[1] for r in v.snapshots] == [167, 9462]
    vel, _ = viral.velocity(v, NOW)
    assert vel > 1000


def _png(size: tuple[int, int]) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, (90, 120, 150)).save(b, "PNG")
    return b.getvalue()


def test_only_our_own_photos_are_held_to_the_platform_frame() -> None:
    preview = validation.audit_image("Tata Group shares surge", _png((1200, 675)), {"kind": "link_preview"}, "telegram")
    card = validation.audit_image("The week's winners and losers", _png((1280, 1280)), {"kind": "template"}, "telegram")
    assert not any("frame" in p for p in preview + card)
    photo = validation.audit_image("Gold hits a record", _png((1200, 675)), {"kind": "photo"}, "telegram")
    assert any("frame 1200x675" in p for p in photo)


def test_a_finding_recomputed_the_next_day_shows_once_the_newest(db: Session) -> None:
    for key, head, at in (("a", "2026 so far: best HYPE +159%, worst APT −77.3%", NOW - timedelta(hours=30)),
                          ("b", "2026 so far: best HYPE +167%, worst APT −76.7%", NOW - timedelta(hours=6)),
                          ("c", "2026 so far: Nasdaq-100 +7.7% · Gold −16.2% · Bitcoin −32.0%", NOW - timedelta(hours=5))):
        db.add(TmFinding(key=key, kind="original", subject="X", headline=head, found_at=at, score=85, status="pending", cleared=True, sources=["Price Chat"]))
    db.commit()
    titles = [r["title"] for r in top.rank(db, NOW) if r["kind"] == "finding"]
    assert "2026 so far: best HYPE +167%, worst APT −76.7%" in titles and "2026 so far: best HYPE +159%, worst APT −77.3%" not in titles
    assert any("Nasdaq-100" in t for t in titles)


def test_the_report_names_an_unlooked_up_author_plainly(db: Session, s: Any) -> None:
    viral.upsert(db, NOW - timedelta(hours=1), post_id="u1", handle="", text="Nasdaq jumps 1.4% as AI bulls return; bond funds see $3.5bn outflow",
                 url="https://x.com/i/status/u1", posted_at=NOW - timedelta(hours=2), metrics=m(5), source="discovery")
    db.commit()
    lines = dailyops._viral(db, NOW, s)
    assert not any("• @ (" in line for line in lines)
    assert any("an account not looked up" in line for line in lines)
