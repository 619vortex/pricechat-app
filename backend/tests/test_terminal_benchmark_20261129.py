"""Terminal benchmark (owner, 2026-11-29: "make Price Chat Terminal an independent intelligence source"): reading other desks' public
Telegram previews, matching their stories to ours, outcomes (first / later / held / never seen / pending / out of scope), deletions and
edits, the learning-loop proposals and the owner's decisions, leads (never a source), the dashboard, the job switch and the routes.
Headlines are real Watcher.Guru / Price Chat ones from Nov 20-29 2026; pages and times are made up."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost
from app.models.newsdesk import NdEvent, NdStory, NdTelegramPost
from app.terminal import benchmark as b

UTC = timezone.utc
NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


def page(channel: str, posts: list[tuple[int, str, datetime]], before: int | None = None, edited: set[int] | None = None) -> str:
    blocks = []
    for mid, text, at in posts:
        ed = '<span class="tgme_widget_message_meta"><span class="tgme_widget_message_edited">edited</span></span>' if mid in (edited or set()) else ""
        blocks.append(f'<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message text_not_supported_wrap" '
                      f'data-post="{channel}/{mid}"><div class="tgme_widget_message_text js-message_text" dir="auto">{text}</div>{ed}'
                      f'<a class="tgme_widget_message_date" href="https://t.me/{channel}/{mid}"><time datetime="{at.isoformat()}" class="time">x</time></a></div></div>')
    more = f'<a class="tme_messages_more js-messages_more" data-before="{before}" href="#"></a>' if before else ""
    return f"<html><body>{more}{''.join(blocks)}</body></html>"


def wg(mid: int, text: str, at: datetime) -> tuple[int, str, datetime]:
    return mid, text, at


# ------------------------------------------------------------------ reading

def test_parse_preview_reads_text_time_links_and_skips_empty_posts() -> None:
    html = page("WatcherGuru", [wg(16391, 'JUST IN: 🇮🇷 Iran&#39;s currency collapses to another new all-time low.<br/><br/><a href="https://example.com/a">link</a>', NOW),
                                wg(16392, "", NOW)], before=16371)
    got = b.parse_preview(html, "WatcherGuru")
    assert [p["message_id"] for p in got] == [16391]
    p = got[0]
    assert p["text"].startswith("JUST IN: 🇮🇷 Iran's currency") and p["links"] == ["https://example.com/a"] and p["posted_at"] == NOW
    assert b.older_than(html) == 16371
    assert b.headline_of(p["text"]) == "Iran's currency collapses to another new all-time low."
    f = b.features_of(p)
    assert f["prefix"] == "JUST IN" and f["emoji"] >= 1 and f["links"] == 1 and f["subject"] == "geopolitics"


def test_scope_subjects_wallet_alerts_and_roundups() -> None:
    assert b.in_scope("Bitcoin crashes under $60,000 and ETH crashes under $1,660")[0]
    assert b.in_scope("Over $1,000,000,000,000 wiped out from the US stock market at open.")[0]  # the judge calls this noise: still in scope
    assert not b.in_scope("5,024 $BTC (298,010,001 USD) transferred from unknown wallet to Coinbase Institutional")[0]  # Whale Alert data
    assert not b.in_scope("Morning Recap")[0]
    assert not b.in_scope("GTA 6 becomes the biggest entertainment launch in history with $3,790,000,000 in day-one sales.")[0]


def test_store_inserts_marks_deletions_and_edits(db: Session) -> None:
    a, c = NOW - timedelta(hours=2), NOW - timedelta(hours=1)
    first = [{"source": "WatcherGuru", "message_id": 10, "text": "JUST IN: Bitcoin falls under $57,000", "posted_at": a, "links": []},
             {"source": "WatcherGuru", "message_id": 11, "text": "JUST IN: Strategy buys 457 Bitcoin", "posted_at": a, "links": []},
             {"source": "WatcherGuru", "message_id": 12, "text": "JUST IN: Gold breaks out", "posted_at": c, "links": []}]
    assert b.store(db, "WatcherGuru", first, NOW)["new"] == 3
    again = [first[0], {**first[2], "text": "JUST IN: Gold breaks out to a record"}]  # 11 deleted, 12 edited
    got = b.store(db, "WatcherGuru", again, NOW + timedelta(minutes=5))
    assert got == {"new": 0, "removed": 1, "edited": 1}
    rows = {r.message_id: r for r in db.scalars(select(TbPost))}
    assert rows[11].removed_at is not None and rows[10].removed_at is None
    assert rows[12].features["edited"] and rows[12].text == "JUST IN: Gold breaks out"  # the original is kept; the edit beside it


# ------------------------------------------------------------------ matching and outcomes

def item(at: datetime, title: str, **kw: Any) -> dict[str, Any]:
    return {"at": at, "titles": [title], "ref": kw.pop("ref", "x:1"), **kw}


def row(headline: str, at: datetime, source: str = "WatcherGuru") -> TbPost:
    p = {"text": headline, "posted_at": at, "links": []}
    return TbPost(source=source, message_id=1, text=headline, headline=b.headline_of(headline), posted_at=at, features=b.features_of(p),
                  outcome="pending", match={})


def test_outcomes_first_later_held_never_seen_pending() -> None:
    t = NOW - timedelta(hours=5)
    head = "Michael Saylor's 'Strategy' buys 457 Bitcoin worth $28 million."
    ours = b.Index([item(t + timedelta(minutes=40), "Michael Saylor's Strategy buys another 457 BTC", where="telegram", ref="tg:1")])
    feed = b.Index([item(t + timedelta(minutes=9), "‘The dots aren’t done,’ Michael Saylor says as Strategy buys another 457 BTC",
                         kind="story", source="The Block", tier=2, ref="story:1")])
    outcome, m = b.classify(row(head, t), ours, feed, NOW)
    assert outcome == "we_later" and m["delay_min"] == 40.0 and m["seen_min"] == 9.0 and m["stages"] == {"detect_min": 9.0, "decide_min": 31.0}

    early = b.Index([item(t - timedelta(minutes=12), "Michael Saylor's Strategy buys another 457 BTC", where="x", ref="ndx:1")])
    outcome, m = b.classify(row(head, t), early, feed, NOW)
    assert outcome == "we_first" and m["lead_min"] == 12.0

    held = b.Index([item(t - timedelta(minutes=3), "Bitcoin crashes to $59,000 as Anthropic falls 25%", kind="event", status="missed",
                         why="scores 31, under the bar of 56", ref="event:7")])
    outcome, m = b.classify(row("Bitcoin crashes under $59,000", t), b.Index([]), held, NOW)
    assert outcome == "seen_not_posted" and m["why"] == "scores 31, under the bar of 56" and m["seen_min"] == -3.0

    outcome, _ = b.classify(row("Ukraine passes bill to legalize Bitcoin and crypto.", t), b.Index([]), b.Index([]), NOW)
    assert outcome == "not_seen"
    outcome, _ = b.classify(row("Ukraine passes bill to legalize Bitcoin and crypto.", NOW - timedelta(minutes=30)), b.Index([]), b.Index([]), NOW)
    assert outcome == "pending"  # we may still publish it


def test_different_stories_about_one_company_never_match() -> None:
    t = NOW - timedelta(hours=5)
    feed = b.Index([item(t - timedelta(hours=10), "Bessent refuses to rule out Huang’s return to Nvidia", kind="story", source="FT", tier=1)])
    outcome, _ = b.classify(row("Nvidia officially surpasses Microsoft & Google to become the world's second most valuable company", t),
                            b.Index([]), feed, NOW)
    assert outcome == "not_seen"


def test_a_rare_name_ties_our_post_written_in_other_words() -> None:
    t = NOW - timedelta(hours=5)
    ours = [item(t + timedelta(minutes=67), "Trump administration imposes sanctions on Megaspeed, Singaporean firm at center of Nvidia scandal", where="x")]
    feed = [item(t - timedelta(days=1, minutes=i), f"Nvidia story {i}", kind="story", source="CNBC", tier=1) for i in range(300)]
    pub, saw = b.index_pair(ours, feed)
    outcome, m = b.classify(row("United States blacklists Megaspeed over suspected diversion of Nvidia $NVDA AI chips to China.", t), pub, saw, NOW)
    assert outcome == "we_later" and m["delay_min"] == 67.0


def test_our_telegram_and_x_copies_are_one_story() -> None:
    t = NOW - timedelta(hours=3)
    got = b.stories([item(t, "Houthis claim attacks on Saudi refinery, financial district", where="telegram"),
                     item(t + timedelta(seconds=30), "HOUTHIS CLAIM ATTACKS ON SAUDI REFINERY, FINANCIAL DISTRICT", where="x")])
    assert len(got) == 1 and got[0]["where"] == "telegram+x"


# ------------------------------------------------------------------ the loop, leads, dashboard

def seed(db: Session) -> None:
    t = NOW - timedelta(hours=8)
    db.add(NdStory(link="https://e/1", title="Bitcoin Falls Below $57,000 to Two-Year Low on Coinbase", source="The Defiant", tier=2,
                   created_at=t + timedelta(minutes=17)))
    db.add(NdEvent(key="story:x", kind="news", title="Bitcoin plunges below $59,000 as rush to cash puts new bear market lows back in play",
                   headline="Bitcoin plunges below $59,000", status="missed", why="scores 31, under the bar of 56", first_seen=t - timedelta(minutes=5),
                   created_at=t - timedelta(minutes=5)))
    db.add(NdTelegramPost(story_link="https://e/2", title="Houthis claim attacks on Saudi refinery, financial district", headline="Houthis claim attacks on Saudi refinery, financial district",
                          text="x", source="Reuters", status="delivered", chat="@Pricechatupdates", message_id=230, delivered_at=t))
    posts = [{"source": "WatcherGuru", "message_id": 100 + i, "text": f"JUST IN: {h}", "posted_at": t + timedelta(minutes=i), "links": []}
             for i, h in enumerate(["Bitcoin falls under $57,000 for the first time in over 2 years.", "Bitcoin crashes under $59,000",
                                    "Ukraine passes bill to legalize Bitcoin and crypto.", "Russia officially allows exchanges to launch cryptocurrency trading.",
                                    "GTA 6 becomes the biggest entertainment launch in history."])]
    posts.append({"source": "WatcherGuru", "message_id": 200, "text": "JUST IN: Iran's currency collapses to another new all-time low.",
                  "posted_at": NOW - timedelta(minutes=50), "links": []})
    b.store(db, "WatcherGuru", posts, NOW)
    db.commit()


def test_dashboard_proposals_and_decisions(db: Session) -> None:
    seed(db)
    counts = b.compare(db, NOW, horizon=timedelta(days=2))
    assert counts["out_of_scope"] == 1 and counts["seen_not_posted"] == 2 and counts["not_seen"] == 2 and counts["pending"] == 1
    v = b.dashboard(db, NOW, days=7)
    wg_ = next(d for d in v["desks"] if d["channel"] == "WatcherGuru")
    assert wg_["primary"] and wg_["score"]["in_scope"] == 4 and wg_["score"]["missed"] == 4 and wg_["score"]["pending"] == 1
    assert wg_["style"]["prefix_pct"] == 100.0
    assert [o["title"] for o in v["only_us"]] == ["Houthis claim attacks on Saudi refinery, financial district"]
    assert v["ours"]["stories"] == 1
    gap = next(p for p in v["proposals"] if p["kind"] == "source_gap")
    assert gap["key"] == "crypto" and gap["cases"] == 2 and gap["unit"] == "%" and gap["status"] == "open"
    lead = v["leads"][0]
    assert lead["state"] == "unverified" and "via Watcher.Guru" in lead["note"] and lead["age_min"] == 50
    entry = b.decide(db, gap["id"], "accepted", NOW, baseline=gap["baseline"], target=gap["target"])
    db.commit()
    again = next(p for p in b.dashboard(db, NOW, days=7)["proposals"] if p["id"] == gap["id"])
    assert again["status"] == "accepted" and again["baseline"] == entry["baseline"]


def test_tick_reads_due_channels_backfills_once_and_reads_nothing_twice(db: Session) -> None:
    calls: list[str] = []
    t = NOW - timedelta(hours=1)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        ch = request.url.path.rsplit("/", 1)[-1]
        if "before" in str(request.url):
            return httpx.Response(200, text=page(ch, [(5, "JUST IN: Bitcoin reclaims $61,000", t - timedelta(hours=3))]))
        return httpx.Response(200, text=page(ch, [(9, "JUST IN: Bitcoin falls under $57,000", t)], before=6))

    async def run() -> tuple[dict, dict]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await b.tick(db, NOW, c), await b.tick(db, NOW + timedelta(minutes=1), c)

    first, second = asyncio.run(run())
    assert set(first["read"]) == set(b.COMPETITORS) and second["read"] == {}
    assert len(calls) == 2 * len(b.COMPETITORS)  # the page and one older page each; nothing on the second pass
    assert all(u.startswith("https://t.me/s/") for u in calls)  # public previews only
    assert db.scalar(select(TbPost).where(TbPost.source == "WatcherGuru", TbPost.message_id == 5)) is not None


def test_a_failed_read_is_recorded_not_raised(db: Session) -> None:
    async def run() -> dict:
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(302))) as c:
            return await b.tick(db, NOW, c)

    got = asyncio.run(run())
    assert all(v == "HTTP 302" for v in got["read"].values())


# ------------------------------------------------------------------ switch and routes

def test_routes_and_switch(client: TestClient, db: Session) -> None:
    seed(db)
    b.compare(db, datetime.now(UTC), horizon=timedelta(days=30))
    db.commit()
    r = client.get("/api/terminal/benchmark")
    assert r.status_code == 200
    v = r.json()
    assert v["mode"] == "off" and v["primary"] == "WatcherGuru" and "never a source" in v["rule"]
    assert client.post("/api/terminal/benchmark/read").status_code == 409  # off: nothing reads
    assert client.post("/api/terminal/benchmark/proposals/zzz", json={"decision": "accepted"}).status_code == 404
    if v["proposals"]:
        pid = v["proposals"][0]["id"]
        assert client.post(f"/api/terminal/benchmark/proposals/{pid}", json={"decision": "rejected"}).json()["status"] == "rejected"


def test_job_is_skipped_while_off(client: TestClient) -> None:
    from app.jobs import build_jobs

    names = {s.name for s in build_jobs(client.app.state.runtime)}
    assert "newsdesk.benchmark" in names  # still registered (data and settings kept), but retired on 2026-12-17: never runs
    out = client.post("/api/jobs/newsdesk.benchmark/run").json()
    assert out["status"] == "disabled" and out["error"].startswith("Retired:")


import pytest as _pytest_reads


@_pytest_reads.fixture(autouse=True)
def _preview_reads_on(monkeypatch):
    """These tests exercise t.me/s reading (faked transport); production keeps it paused (TELEGRAM_PREVIEW_READS=off, owner 2026-12-03)."""
    from app.terminal import benchmark as _bench

    monkeypatch.setattr(_bench, "reads_on", lambda settings=None: True)
