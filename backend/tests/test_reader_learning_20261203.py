"""Reader learning (owner, 2026-12-03): the owner's Telegram Statistics, imported by hand, teach the AI editor what readers enjoy
(app/newsdesk/readers). Headlines, message ids and numbers here are made up."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.benchmark import EdLesson
from app.models.newsdesk import NdEvent, NdReaderImport, NdReaderReading, NdTelegramPost
from app.newsdesk import readers
from app.terminal import dailyops, edmemory

UTC = timezone.utc
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


class S:
    editor_reader_learning = "shadow"


def _post(db: Session, mid: int, headline: str, at: datetime, chat: str = "@Pricechatupdates") -> NdTelegramPost:
    p = NdTelegramPost(story_link=f"https://example.com/{mid}-{chat}", title=headline, headline=headline, text=f"📰 {headline}\n\nvia Example",
                       source="Example", sources=[], status="delivered", chat=chat, message_id=mid, delivered_at=at)
    db.add(p)
    return p


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    readers._CACHE.clear()


# ------------------------------------------------------------------------------------------------------------------------ the import

def test_numbers_in_the_shapes_telegram_shows_them() -> None:
    assert readers.number("3.4K") == 3400 and readers.number("1.2M") == 1_200_000 and readers.number("3,412") == 3412
    assert readers.number("3.412") == 3412 and readers.number("45") == 45 and readers.number("3,4K") == 3400 and readers.number("abc") is None


def test_every_line_format_is_matched_to_our_posts_and_problems_are_listed(db: Session) -> None:
    _post(db, 268, "BITCOIN SLIPS BELOW $90K AS ETF OUTFLOWS MOUNT", NOW - timedelta(days=2))
    _post(db, 270, "TRUMP SAYS THE US WILL BUY BITCOIN FOR ITS RESERVE", NOW - timedelta(days=1))
    _post(db, 271, "NVIDIA BEATS ESTIMATES ON DATA CENTER SALES", NOW - timedelta(hours=20))
    _post(db, 272, "GOLD HITS A RECORD HIGH", NOW - timedelta(hours=10))
    _post(db, 9, "SOMEONE ELSE'S CHANNEL POST", NOW - timedelta(hours=10), chat="@otherchannel")
    db.commit()
    text = """
t.me/Pricechatupdates/268  3.4K views  12 shares  45 reactions
#270: 2.1K views, 8 forwards
NVIDIA BEATS ESTIMATES | 1.9K | 5 | 22
272
1,204 views
3 shares
https://t.me/otherchannel/9 500
999 100 2
COMPLETELY UNKNOWN HEADLINE ABOUT NOTHING 300
"""
    posts = readers._posts(db, NOW - timedelta(days=60))
    assert 9 not in posts  # another channel's post is never ours
    entries, problems = readers.parse(text, posts, NOW)
    got = {e["message_id"]: (e["views"], e["forwards"], e["reactions"]) for e in entries}
    assert got == {268: (3400, 12, 45), 270: (2100, 8, None), 271: (1900, 5, 22), 272: (1204, 3, None)}
    why = " / ".join(p["why"] for p in problems)
    assert "not our channel" in why and "post 999 isn't one of our" in why and "no channel post of the last 60 days matches" in why

    entries, _ = readers.parse("as of 2026-12-02 18:00\n268 3000 10 40", posts, NOW)
    assert entries[0]["read_at"] == datetime(2026, 12, 2, 18, 0, tzinfo=UTC)
    _, problems = readers.parse("as of 2026-11-30 00:00\n268 3000", posts, NOW)
    assert problems and "before the post went out" in problems[0]["why"]
    _, problems = readers.parse("3.4K views", posts, NOW)
    assert "numbers without a post" in problems[0]["why"]


def test_preview_stores_nothing_and_an_import_upserts_one_row_per_post_and_time(db: Session) -> None:
    _post(db, 268, "BITCOIN SLIPS BELOW $90K", NOW - timedelta(days=2))
    db.commit()
    out = readers.import_text(db, "268 3.4K 12 45", NOW, preview=True)
    assert out["preview"] and out["entries"][0]["views"] == 3400
    assert db.scalar(select(NdReaderReading)) is None
    out = readers.import_text(db, "268 3.4K 12 45", NOW, settings=S())
    assert out["stored"] == 1
    readers.import_text(db, "268 3.5K 12 46", NOW, settings=S())
    rows = list(db.scalars(select(NdReaderReading)))
    assert len(rows) == 1 and rows[0].views == 3500 and rows[0].source == "owner"
    assert len(list(db.scalars(select(NdReaderImport)))) == 2


# ------------------------------------------------------------------------------------------------------------------------ equal age

def test_age_curve_default_and_fitted_from_posts_read_twice() -> None:
    assert readers.fit_k({}) == (readers.DEFAULT_K, 0)
    assert readers.frac(72, 0.4) == 1.0 and readers.frac(500, 0.4) == 1.0
    assert 0.6 < readers.frac(24, 0.4) < 0.7
    # views doubled from 6 h to 24 h on three posts: k = ln 2 / ln 4 = 0.5
    series = {i: [(6.0, 1000), (24.0, 2000)] for i in range(3)}
    k, pairs = readers.fit_k(series)
    assert pairs == 3 and abs(k - 0.5) < 1e-3


def _corpus(db: Session, trump_late: float = 3.0, nvidia_early: float = 3.0, nvidia_late: float = 0.3) -> None:
    """40 posts over 30 days: Trump stories do `trump_late`x in the newer half (3x in the older one); Nvidia stories only did well early."""
    for i in range(40):
        at = NOW - timedelta(days=30) + timedelta(hours=17 * i + 5)
        late = i >= 20
        if i % 4 == 0:
            head, mult = f"TRUMP SAYS TARIFF DEAL {i} IS CLOSE", (trump_late if late else 3.0)
        elif i % 4 == 1:
            head, mult = f"NVIDIA SHARES MOVE AFTER EVENT {i}", (nvidia_late if late else nvidia_early)
        else:
            head, mult = f"MARKETS QUIET ON DAY {i} OF THE MONTH", 1.0
        _post(db, 1000 + i, head, at)
        db.add(NdReaderReading(message_id=1000 + i, views=int((1000 + 37 * (i % 5)) * mult), forwards=None, reactions=None, read_at=NOW, source="owner"))
    db.commit()


def test_a_lesson_is_kept_only_when_it_ranks_the_newer_half_better_and_dropped_when_it_stops(db: Session) -> None:
    _corpus(db)
    out = readers.learn(db, NOW, S())
    db.commit()
    les = {lz.key: lz for lz in db.scalars(select(EdLesson).where(EdLesson.kind == "readers"))}
    trump = les["readers:who:trump"]
    assert trump.status == "shadow" and trump.stats["verdict"] == "holds" and trump.stats["applies"] == "ranking"
    assert "Readers favour stories naming Trump" in trump.text and "top" in trump.text and trump.activated_at is not None
    nvidia = les.get("readers:who:nvidia")
    assert nvidia is None or nvidia.status == "candidate"  # it worked in the older half only: never kept
    assert any("Trump" in t for t in out["learnt"])

    # the readers change their minds: Trump stories now do worse in the newer half -> dropped with the reason
    for r in db.scalars(select(NdReaderReading)):
        i = r.message_id - 1000
        if i % 4 == 0 and i >= 20:
            r.views = int(r.views / 3.0 * 0.4)
    db.commit()
    out = readers.learn(db, NOW + timedelta(days=1), S())
    db.commit()
    db.refresh(trump)
    assert trump.status == "retired" and trump.retire_reason.startswith("stopped holding")
    assert any("Trump" in t for t in out["dropped"])


def test_live_adds_a_small_bounded_preference_and_shadow_adds_nothing(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _corpus(db)
    readers.learn(db, NOW, S())
    db.commit()
    ev = NdEvent(key="story:x", kind="news", title="Trump says a tariff deal is close", headline="TRUMP SAYS A TARIFF DEAL IS CLOSE", facts={})
    db.add(ev)
    db.commit()
    monkeypatch.setattr(get_settings(), "editor_reader_learning", "shadow")
    assert readers.rank_bonus(db, ev) == 0.0 and "readers" not in (ev.facts or {})

    class Live:
        editor_reader_learning = "live"
    readers.learn(db, NOW, Live())  # kept lessons become active
    db.commit()
    monkeypatch.setattr(get_settings(), "editor_reader_learning", "live")
    b = readers.rank_bonus(db, ev)
    assert 0 < b <= readers.MAX_BONUS and ev.facts["readers"]["bonus"] == b
    plain = NdEvent(key="story:y", kind="news", title="Markets quiet", headline="A COMPLETELY ORDINARY STORY", facts={})
    assert readers.rank_bonus(db, plain) == 0.0
    # never more than MAX_BONUS, whatever matches
    readers._CACHE.update(at=10**12, lessons=[("who", "trump", 1, 1), ("named", "person", 1, 2), ("topic", "geopolitics", 1, 3)])
    monkeypatch.setattr(readers.time, "monotonic", lambda: 10**12)
    assert readers.rank_bonus(db, ev) == readers.MAX_BONUS


def test_the_ai_editor_sees_at_most_three_reader_lessons_and_its_own_refresh_never_retires_them(db: Session) -> None:
    for i in range(5):
        db.add(EdLesson(key=f"readers:topic:t{i}", kind="readers", scope={"readers": f"topic=t{i}"}, text=f"Readers favour t{i}", status="active",
                        evidence_n=8, errors_n=4, confidence=0.4, shown=0, stats={"verdict": "holds"}, activated_at=NOW))
    db.commit()
    edmemory.refresh_lessons(db, NOW)
    db.commit()
    assert all(lz.status == "active" for lz in db.scalars(select(EdLesson).where(EdLesson.kind == "readers")))
    assert sum(1 for lz in edmemory.for_prompt(db, None) if lz.kind == "readers") == 3


def test_daily_report_says_what_was_learnt_and_dropped(db: Session) -> None:
    s: Any = S()
    assert "no numbers imported yet" in "\n".join(readers.report_lines(db, NOW, s))
    _corpus(db)
    readers.learn(db, NOW, s)
    db.commit()
    text = "\n".join(dailyops._readers(db, NOW, s))  # noqa: SLF001
    assert "👥 Readers (shadow" in text and "learnt:" in text and "Trump" in text and "best: #" in text


def test_admin_import_preview_store_view_and_screenshot(client: TestClient, db: Session) -> None:
    _post(db, 268, "BITCOIN SLIPS BELOW $90K", datetime.now(UTC) - timedelta(days=2))
    db.commit()
    r = client.post("/api/terminal/readers/import", json={"text": "268 3.4K 12 45", "preview": True})
    assert r.status_code == 200 and r.json()["entries"][0]["headline"].startswith("BITCOIN") and r.json()["preview"]
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
    r = client.post("/api/terminal/readers/import", json={"text": "268 3.4K 12 45", "screenshot": f"data:image/png;base64,{png}"})
    assert r.status_code == 200 and r.json()["stored"] == 1
    v = client.get("/api/terminal/readers").json()
    assert v["readings"] == 1 and v["imports"][0]["shot"] and v["mode"] == "shadow"
    shot = client.get(f"/api/terminal/readers/imports/{v['imports'][0]['id']}/shot").json()
    assert shot["image"].startswith("data:image/png;base64,")
    assert client.post("/api/terminal/readers/import", json={"text": ""}).status_code == 422
    assert client.post("/api/terminal/readers/import", json={"text": "1", "screenshot": "data:text/html;base64,AAAA"}).status_code == 422
