"""Telegram Pulse, first stage (owner, 2026-12-03): scope, verification, the adaptive limit and its hard ceilings, the unified ranking and
its stages, shadow never sends, approval sends only after the owner's approval, the manual /pulse path (investigated, Telegram links
never fetched), reaction-count updates beside GUMMY's reactions, own-metrics snapshot timing, lane comparison, the daily report section,
the jobs and the routes. Headlines are made up."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.newsdesk import NdEvent, NdStory, NdTelegramPost
from app.models.pulse import PlCandidate, PlDecision, PlPost, PlSubscriber
from app.models.trending import TtTopic
from app.pulse import engine, limits, metrics, ranking, scope
from app.pulse import verify as pv

UTC = timezone.utc
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
CHANNEL = "@pricechatupdates"
CHANNEL_ID = -1001234


def run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.fixture
def mode(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    def set_(m: str = "shadow", **kw: str) -> Any:
        s = get_settings()
        monkeypatch.setattr(s, "pulse_mode", m)
        for k, v in kw.items():
            monkeypatch.setattr(s, k, v)
        return s
    return set_


class Bot:
    """A minimal Bot API client for the lane's send path: records every send."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any, str]] = []
        self.next_id = 500

    async def get_me(self) -> dict[str, Any]:
        return {"id": 42, "username": "pricechatbot"}

    async def get_chat(self, handle: Any) -> dict[str, Any]:
        return {"id": CHANNEL_ID, "type": "channel", "title": "Price Chat", "username": CHANNEL[1:]}

    async def get_chat_member(self, chat: Any, user: int) -> dict[str, Any]:
        return {"status": "administrator", "can_post_messages": True}

    async def get_chat_member_count(self, chat_id: int) -> int:
        return 1234

    async def _send(self, kind: str, chat: Any, text: str) -> dict[str, Any]:
        self.sent.append((kind, chat, text))
        self.next_id += 1
        return {"message_id": self.next_id, "chat": {"id": chat}}

    async def send_message(self, chat: Any, text: str, *a: Any, **kw: Any) -> dict[str, Any]:
        return await self._send("message", chat, text)

    async def send_photo(self, chat: Any, png: bytes, caption: str = "", *a: Any, **kw: Any) -> dict[str, Any]:
        return await self._send("photo", chat, caption)


def channel(db: Session) -> None:
    from app.members.telegram_missions import program

    program(db).updates_channel = CHANNEL
    db.commit()


OWN = "The European Central Bank lifted its deposit rate on Thursday, surprising economists.\n\nVia Reuters"


def ecb_topic(db: Session, score: float = 80.0, at: datetime = NOW) -> TtTopic:
    t = TtTopic(key="ecb-hike", title="ECB raises interest rates by half a point in surprise move", category="markets", status="active", score=score,
                peak_score=score, parts={}, signal_ids=[], metrics={}, first_seen=at - timedelta(minutes=40), last_seen=at,
                sources=[{"source": "news", "outlet": "Reuters", "title": "ECB raises interest rates by half a point in surprise move", "url": "https://www.reuters.com/a",
                          "reliable": True},
                         {"source": "news", "outlet": "BBC", "title": "ECB lifts interest rates by half a point in surprise decision", "url": "https://www.bbc.co.uk/b",
                          "reliable": True},
                         {"source": "google", "outlet": "Google Trends", "title": "ecb", "url": "", "reliable": False}])
    db.add(t)
    db.add(NdStory(link="https://www.reuters.com/a", title=t.title, source="Reuters", tier=1, fingerprint="",
                   summary="The European Central Bank lifted its deposit rate on Thursday, surprising economists.", created_at=at, updated_at=at))
    db.commit()
    return t


@pytest.fixture
def own_words(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.pulse import draft

    async def write(settings: Any, b: Any, use_model: bool = True) -> tuple[str, str]:
        return OWN, "model"
    monkeypatch.setattr(draft, "write", write)


# ------------------------------------------------------------------ scope

@pytest.mark.parametrize("title,ok,word", [
    ("Russia and Ukraine agree ceasefire talks in Geneva", True, "geopolitics"),
    ("OpenAI releases new large language model to rival Gemini", True, "ai"),
    ("NASA telescope finds water on distant planet, scientists say", True, "science"),
    ("ECB raises interest rates by half a point in surprise move", True, "economics"),
    ("Bitcoin falls below $60,000 as ETF outflows grow", True, "crypto"),
    ("Pop star spotted with new boyfriend at red carpet event", False, "gossip"),
    ("Man arrested after stabbing outside a pub in Leeds", False, "crime"),
    ("You won't believe what this billionaire said about money", False, "clickbait"),
    ("Unconfirmed reports say Apple will buy a games studio", False, "rumour"),
    ("Liverpool vs Arsenal: Premier League match preview", False, "sport"),
])
def test_scope_covers_the_owners_beats_and_excludes_with_a_reason(title: str, ok: bool, word: str) -> None:
    r = scope.classify(title)
    assert r["ok"] is ok, r
    if ok:
        assert r["category"] == word and r["reason"].startswith("in scope")
    else:
        assert r["reason"].startswith("excluded") and (word in r["reason"] or word == "sport" and "sport" in r["reason"]), r


# ------------------------------------------------------------------ verification

def test_verification_needs_two_independent_owners_or_a_primary_source() -> None:
    reuters = {"name": "Reuters", "url": "https://www.reuters.com/x", "kind": "outlet", "title": "Fed holds rates"}
    bbc = {"name": "BBC", "url": "https://www.bbc.co.uk/x", "kind": "outlet", "title": "Fed keeps rates unchanged"}
    assert pv.verify([reuters, bbc])["verified"] and pv.verify([reuters, bbc])["how"] == "independent_outlets"
    # one owner twice: CNBC and NBC News are both Comcast
    one = pv.verify([{"name": "CNBC", "kind": "outlet", "title": "a"}, {"name": "NBC News", "kind": "outlet", "title": "b"}])
    assert not one["verified"] and "same owner" in one["reason"]
    # one wire story reprinted: Yahoo carrying Reuters' story is Reuters
    wire = pv.verify([reuters, {"name": "Yahoo Finance", "kind": "outlet", "title": "Fed holds rates (Reuters)"}])
    assert not wire["verified"]
    # a primary source alone verifies
    sec = pv.verify([{"name": "SEC", "url": "https://www.sec.gov/news/press-release/2026-1", "kind": "outlet", "title": "SEC charges"}])
    assert sec["verified"] and sec["how"] == "primary" and sec["by"] == ["SEC"]
    status = pv.verify([{"name": "Coinbase status", "url": "https://status.coinbase.com/x", "kind": "outlet"}])
    assert status["verified"] and status["how"] == "primary"
    # Telegram and social trends are signals, never sources, whatever they are labelled
    sig = pv.verify([{"name": "Telegram News (manual)", "kind": "signal"}, {"name": "x", "url": "https://t.me/somechannel/5", "kind": "outlet"},
                     {"name": "Google Trends", "kind": "outlet"}, {"name": "r/worldnews", "kind": "outlet"}])
    assert not sig["verified"] and sig["signals"] == 4 and "never a source" in sig["reason"]


# ------------------------------------------------------------------ the adaptive limit

def test_adaptive_limit_lets_strong_stories_go_soon_and_makes_weak_ones_wait_or_skip() -> None:
    quiet = limits.Load()
    assert limits.decide(60, quiet)["action"] == "publish"
    busy = limits.Load(last_1h=1, last_3h=2, last_24h=8, minutes_since_last=5)
    strong = limits.decide(95, busy)
    assert strong["ok"] and strong["action"] == "publish"  # right after another post, a strong story still goes
    mid = limits.decide(80, busy)
    assert not mid["ok"] and mid["action"] == "wait" and "re-checked" in mid["reason"]
    weak = limits.decide(45, busy)
    assert weak["action"] == "skip"
    assert limits.decide(30, quiet)["action"] == "skip"  # below the floor on a quiet channel too
    assert all(k in strong["inputs"] for k in ("strength", "load", "ceilings"))


def test_hard_ceilings_cannot_be_exceeded_by_any_strength() -> None:
    for load, word in ((limits.Load(last_3h=limits.CHANNEL_3H), "3 hours"), (limits.Load(last_24h=limits.CHANNEL_24H), "24 hours"),
                       (limits.Load(pulse_3h=limits.PULSE_3H), "Pulse posts in the last 3"), (limits.Load(pulse_24h=limits.PULSE_24H), "Pulse posts in 24")):
        d = limits.decide(100, load)
        assert not d["ok"] and d["reason"].startswith("hard ceiling") and word in d["reason"]


def test_performance_is_neutral_until_measured_and_then_moves_the_bar() -> None:
    assert limits.performance_adjustment(None)[0] == 0
    assert limits.performance_adjustment({"ratio": 0.2, "n": 2})[0] == 0  # too few comparable posts
    assert limits.performance_adjustment({"ratio": 0.5, "n": 5})[0] > 0  # comparable posts did badly: a higher bar
    assert limits.performance_adjustment({"ratio": 1.5, "n": 5})[0] < 0


# ------------------------------------------------------------------ ranking and stages

def pts(*rows: tuple[float, float, int]) -> list[list[Any]]:
    """(hours ago, momentum, independent sources)."""
    return [[(NOW - timedelta(hours=h)).isoformat(), m, n] for h, m, n in rows]


def test_stage_thresholds() -> None:
    first = NOW - timedelta(hours=3)
    # emerging: one source, momentum rising from a low base
    r = ranking.rates(pts((3, 10, 1), (1, 15, 1), (0, 30, 1)), NOW)
    assert ranking.stage(1, 0, r, first, NOW) == "emerging"
    # accelerating: spreading to more independent sources faster than before
    r = ranking.rates(pts((3, 30, 1), (1, 35, 2), (0, 50, 4)), NOW)
    assert ranking.stage(4, 1, r, first, NOW) == "accelerating"
    # mainstream: broad coverage, growth flattening
    r = ranking.rates(pts((3, 50, 2), (1, 80, 6), (0, 81, 6)), NOW)
    assert ranking.stage(6, 3, r, first, NOW) == "mainstream"
    # broad but still speeding up: accelerating, not yet mainstream
    r = ranking.rates(pts((3, 50, 4), (1, 55, 5), (0, 80, 8)), NOW)
    assert ranking.stage(8, 4, r, first, NOW) == "accelerating"
    # some coverage, not growing: steady
    r = ranking.rates(pts((3, 40, 3), (1, 40, 3), (0, 40, 3)), NOW)
    assert ranking.stage(3, 0, r, first, NOW) == "steady"


def test_one_story_from_several_inputs_is_one_candidate_with_one_score(db: Session) -> None:
    ecb_topic(db)
    db.add(NdEvent(key="story:x", kind="news", title="ECB raises interest rates by half a point in surprise move", headline="ECB hikes", category="economics",
                   virality=70, sources=[{"name": "Financial Times", "url": "https://www.ft.com/c"}], status="released", tg_status="skipped",
                   tg_note="market-first: no market link (economics)", created_at=NOW, updated_at=NOW, first_seen=NOW - timedelta(minutes=50)))
    db.commit()
    st = engine.Stories(db, NOW)
    engine.from_trending(st)
    engine.from_desk(st)
    db.commit()
    rows = list(db.scalars(select(PlCandidate)))
    assert len(rows) == 1
    c = rows[0]
    assert {o["origin"] for o in c.origins} == {"trending", "desk"}
    engine.rank(c, NOW)
    assert c.independent == 3 and c.score > 0.6 * 80 and c.stage in ("emerging", "accelerating", "mainstream", "steady")
    assert "independent source" in c.why and "Trending Topics" in c.why and "the News Desk" in c.why
    sig = engine.signals_of(c, NOW)
    assert sig["independent"] == 3 and sig["inputs"] == ["desk", "trending"] and "Google Trends" in sig["signals"]


# ------------------------------------------------------------------ shadow and approval

def test_shadow_records_what_would_publish_and_never_sends(db: Session, mode: Any, own_words: None) -> None:
    s = mode("shadow")
    channel(db)
    ecb_topic(db)
    out = run(engine.tick(db, s, NOW))
    c = db.scalar(select(PlCandidate))
    assert out["mode"] == "shadow"
    assert c.scope_ok and c.verified and c.draft["ok"], (c.scope_reason, c.verify_reason, c.draft.get("reason"))
    assert c.status == "would_publish" and c.would_publish_at == NOW and c.lead_minutes == 40.0
    assert db.scalar(select(NdTelegramPost)) is None  # nothing went to the channel
    kinds = [d.kind for d in db.scalars(select(PlDecision).where(PlDecision.candidate_id == c.id))]
    assert {"scope", "verify", "draft", "limit"} <= set(kinds)
    # in shadow, approving is refused and nothing is sent
    from app.pulse import publish

    bot = Bot()
    r = run(publish.approve(db, c.id, NOW, s, bot))
    assert not r["ok"] and "approval mode" in r["why"] and bot.sent == []
    # the would-be post counts toward the load: a second strong story right after must clear a higher bar
    load = engine.load(db, NOW, "shadow")
    assert load.pulse_3h == 1 and load.last_1h == 1


@pytest.mark.usefixtures("stand_in_photo")  # a stand-in licensed photo: this test is not about pictures
def test_approval_queues_and_only_the_owners_approval_sends(db: Session, mode: Any, own_words: None) -> None:
    s = mode("approval")
    channel(db)
    ecb_topic(db)
    run(engine.tick(db, s, NOW))
    c = db.scalar(select(PlCandidate))
    assert c.status == "awaiting_approval" and c.queued_at == NOW
    assert db.scalar(select(NdTelegramPost)) is None  # queued, not sent
    run(engine.tick(db, s, NOW + timedelta(minutes=5)))
    assert db.scalar(select(NdTelegramPost)) is None and db.get(PlCandidate, c.id).status == "awaiting_approval"  # still waiting
    from app.pulse import publish

    bot = Bot()
    r = run(publish.approve(db, c.id, NOW + timedelta(minutes=10), s, bot))
    assert r["ok"], r
    post = db.scalar(select(NdTelegramPost))
    assert post.story_link == f"pulse:{c.id}" and post.status == "delivered" and post.writer == "pulse"
    assert len(bot.sent) == 1 and "European Central Bank" in bot.sent[0][2]
    c = db.get(PlCandidate, c.id)
    assert c.status == "published" and c.message_id == post.message_id
    assert metrics.lane_of(post) == "pulse"
    # approving twice never sends twice
    assert not run(publish.approve(db, c.id, NOW + timedelta(minutes=11), s, bot))["ok"] and len(bot.sent) == 1


def test_approval_rechecks_the_owners_edited_words_and_reject(db: Session, mode: Any, own_words: None) -> None:
    s = mode("approval")
    channel(db)
    ecb_topic(db)
    run(engine.tick(db, s, NOW))
    c = db.scalar(select(PlCandidate))
    from app.pulse import publish

    bot = Bot()
    r = run(publish.approve(db, c.id, NOW, s, bot, text="ECB raises rates by 75 basis points!\n\nVia Reuters"))
    assert not r["ok"] and "gate" in r["why"] and bot.sent == []  # a figure no source gave
    assert publish.reject(db, c.id, NOW)["ok"]
    assert db.get(PlCandidate, c.id).status == "rejected" and db.get(PlCandidate, c.id).coverage == "skipped"


def test_rules_writer_copying_the_headline_is_held_by_the_own_words_check(db: Session, mode: Any) -> None:
    s = mode("shadow")
    ecb_topic(db)
    run(engine.tick(db, s, NOW))
    c = db.scalar(select(PlCandidate))
    assert c.status == "held" and "headline wording" in (c.hold_reason or "")


def test_off_does_nothing(db: Session, mode: Any) -> None:
    s = mode("off")
    ecb_topic(db)
    assert run(engine.tick(db, s, NOW)) == {"mode": "off"}
    assert db.scalar(select(PlCandidate)) is None


# ------------------------------------------------------------------ coverage

def test_coverage_covered_missed_and_skipped(db: Session, mode: Any, own_words: None) -> None:
    s = mode("shadow")
    ecb_topic(db)
    db.add(NdTelegramPost(story_link="event:9", title="ECB raises interest rates by half a point in surprise move", headline="ECB raises interest rates by half a point",
                          text="", source="Reuters", sources=[], status="delivered", chat=CHANNEL, chat_id=CHANNEL_ID, message_id=77,
                          created_at=NOW - timedelta(minutes=5), updated_at=NOW, delivered_at=NOW - timedelta(minutes=5)))
    db.commit()
    run(engine.tick(db, s, NOW))
    c = db.scalar(select(PlCandidate))
    assert c.coverage == "covered" and c.covered_by["lane"] == "desk_news"
    m = PlCandidate(key="m", origin="manual", title="Fed holds rates steady", momentum=50, first_seen=NOW - timedelta(hours=6), last_seen=NOW,
                    scope_ok=True, verified=True, verified_at=NOW - timedelta(hours=4), status="held", origins=[], growth=[], sources=[], verified_by=[],
                    draft={}, decision={}, covered_by={}, investigation={})
    x = PlCandidate(key="x", origin="trending", title="Celebrity wedding", momentum=50, first_seen=NOW, last_seen=NOW, scope_ok=False,
                    scope_reason="excluded: celebrity gossip ('wedding')", origins=[], growth=[], sources=[], verified_by=[], draft={}, decision={},
                    covered_by={}, investigation={})
    db.add_all([m, x])
    db.commit()
    engine.coverage(db, NOW, [m, x])
    assert m.coverage == "missed" and x.coverage == "skipped" and "gossip" in x.coverage_reason


# ------------------------------------------------------------------ manual submissions and /pulse

def article_transport(seen: list[str]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if "gdeltproject" in request.url.host:
            return httpx.Response(200, json={"articles": [{"title": "ECB lifts interest rates by half a point in surprise decision", "url": "https://www.ft.com/z",
                                                           "domain": "ft.com"}]})
        return httpx.Response(200, html='<html><head><meta property="og:title" content="ECB raises interest rates by half a point in surprise move">'
                                        '<meta property="og:description" content="The European Central Bank lifted its deposit rate."></head></html>')
    return httpx.MockTransport(handle)


def test_manual_link_is_read_searched_verified_and_drafted(db: Session, mode: Any, own_words: None) -> None:
    from app.pulse import investigate

    s = mode("shadow")
    seen: list[str] = []
    rep = run(investigate.investigate(db, s, "https://www.reuters.com/markets/ecb-hike", NOW, transport=article_transport(seen)))
    assert rep["ok"] and rep["title"].startswith("ECB raises interest rates")
    assert rep["verified"] and set(rep["by"]) == {"Reuters", "Financial Times"}  # the link's outlet + GDELT found another owner
    assert rep["proposed"] == OWN and rep["stage"] and "Verified by" in rep["message"]
    c = db.get(PlCandidate, rep["candidate"])
    assert c.origin == "manual" and any(x.get("name") == engine.MANUAL_SOURCE for x in c.sources)
    assert pv.kind_of({"name": engine.MANUAL_SOURCE, "kind": "signal"}) == "signal"


def test_telegram_links_are_never_fetched_only_the_typed_words_are_used(db: Session, mode: Any) -> None:
    from app.pulse import investigate

    s = mode("shadow")
    seen: list[str] = []
    rep = run(investigate.investigate(db, s, "https://t.me/somenews/123", NOW, transport=article_transport(seen)))
    assert not rep["ok"] and "headline" in rep["message"] and not any("t.me" in u for u in seen)
    rep = run(investigate.investigate(db, s, "Fed holds interest rates steady for third meeting https://t.me/somenews/124", NOW, transport=article_transport(seen)))
    assert rep["ok"] and not any("t.me" in u for u in seen)
    assert not rep["verified"] and "pointer" in " ".join(rep["notes"])
    assert investigate.fetchable("https://www.reuters.com/a") and not investigate.fetchable("http://127.0.0.1/x") and not investigate.fetchable("https://telegram.me/x")


def test_pulse_command_is_owner_only_and_takes_the_next_message(db: Session, mode: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import alerts
    from app.pulse import command, investigate

    s = mode("shadow")
    row = alerts.settings_row(db)
    row.telegram_chat, row.enabled = "777", True
    db.commit()
    calls: list[str] = []

    async def fake(db_: Session, settings: Any, text: str, now: datetime, **kw: Any) -> dict[str, Any]:
        calls.append(text)
        return {"ok": True, "message": f"report for {text}"}
    monkeypatch.setattr(investigate, "investigate", fake)
    bot = Bot()
    assert not run(command.handle(db, bot, s, 555, 555, "/pulse Fed holds", False, NOW))  # not the owner: the bot's usual answer
    assert not run(command.handle(db, bot, s, -100, 777, "/pulse Fed holds", True, NOW))  # never in groups
    assert run(command.handle(db, bot, s, 777, 777, "/pulse", False, NOW))
    assert command.awaiting(db, 777, NOW + timedelta(minutes=2)) and not command.awaiting(db, 777, NOW + timedelta(minutes=11))
    assert run(command.handle(db, bot, s, 777, 777, "/pulse https://www.reuters.com/x", False, NOW + timedelta(minutes=2)))
    assert calls == ["https://www.reuters.com/x"] and not command.awaiting(db, 777, NOW + timedelta(minutes=3))
    assert bot.sent[-1][2] == "report for https://www.reuters.com/x"
    s = mode("off")
    assert run(command.handle(db, bot, s, 777, 777, "/pulse Fed holds", False, NOW)) and "off" in bot.sent[-1][2]


# ------------------------------------------------------------------ own channel: reactions, snapshots, lanes

def test_allowed_updates_ask_for_reaction_counts_only_while_own_metrics_is_on(mode: Any) -> None:
    from app.telegram import client as tc

    mode("shadow")
    assert "message_reaction" in tc.allowed_updates() and "message_reaction_count" not in tc.allowed_updates()  # default off
    mode("shadow", pulse_own_metrics="on")
    assert "message_reaction" in tc.allowed_updates() and "message_reaction_count" in tc.allowed_updates()


def test_reaction_counts_are_stored_beside_gummys_reactions(db: Session, mode: Any, fake_telegram: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.gummy_game import service as gummy_life
    from app.telegram.client import TelegramBotClient
    from app.telegram.ingestion import TelegramIngestor
    from app.telegram.state import TelegramRuntime
    from tests.fakes import TOKEN

    mode("shadow", pulse_own_metrics="on")
    channel(db)
    db.add(NdTelegramPost(story_link="lane:5", title="BTC", headline="Bitcoin falls", text="", source="Hyperliquid", sources=[], status="delivered",
                          writer="market-lane", chat=CHANNEL, chat_id=CHANNEL_ID, message_id=10, created_at=NOW, updated_at=NOW, delivered_at=NOW))
    db.commit()
    taps: list[dict[str, Any]] = []

    async def on_reaction(db_: Session, client: Any, settings: Any, r: dict[str, Any]) -> bool:
        taps.append(r)
        return True
    monkeypatch.setattr(gummy_life, "on_reaction", on_reaction)
    chat = {"id": CHANNEL_ID, "type": "channel", "username": CHANNEL[1:]}
    fake_telegram.raw({"message_reaction": {"chat": {"id": -100999, "type": "supergroup"}, "message_id": 3, "user": {"id": 5}, "date": 1,
                                            "old_reaction": [], "new_reaction": [{"type": "emoji", "emoji": "🍬"}]}})
    fake_telegram.raw({"message_reaction_count": {"chat": chat, "message_id": 10, "date": int(NOW.timestamp()),
                                                  "reactions": [{"type": {"type": "emoji", "emoji": "👍"}, "total_count": 4},
                                                                {"type": {"type": "emoji", "emoji": "🔥"}, "total_count": 2}]}})
    fake_telegram.raw({"message_reaction_count": {"chat": {"id": -100555, "type": "channel", "username": "someoneelse"}, "message_id": 10,
                                                  "date": int(NOW.timestamp()), "reactions": [{"type": {"type": "emoji", "emoji": "👍"}, "total_count": 9}]}})
    client = TelegramBotClient(TOKEN, "https://api.telegram.test", transport=fake_telegram.transport)
    run(TelegramIngestor(db, client, TelegramRuntime()).sync())
    assert len(taps) == 1 and taps[0]["message_id"] == 3  # GUMMY's reaction still reaches the game
    rows = list(db.scalars(select(PlPost)))
    assert len(rows) == 1  # another channel's counts are never stored
    p = rows[0]
    assert p.reactions == {"👍": 4, "🔥": 2} and p.reactions_total == 6 and p.lane == "market" and p.tg_post_id is not None
    assert any(m == "getUpdates" and "message_reaction_count" in b.get("allowed_updates", []) for m, b in fake_telegram.calls)


def test_reaction_counts_are_ignored_while_own_metrics_is_off(db: Session, mode: Any) -> None:
    mode("shadow")
    from app.telegram.ingestion import TelegramIngestor

    ing = TelegramIngestor.__new__(TelegramIngestor)
    ing.db = db
    run(ing._pulse_reaction_counts([{"chat": {"id": CHANNEL_ID, "username": CHANNEL[1:]}, "message_id": 1, "date": 1,
                                     "reactions": [{"type": {"type": "emoji", "emoji": "👍"}, "total_count": 1}]}]))
    assert db.scalar(select(PlPost)) is None


def test_snapshot_timing_takes_the_newest_due_checkpoint_once() -> None:
    pub = NOW
    assert metrics.due_checkpoint(pub, {}, NOW + timedelta(minutes=30)) is None
    assert metrics.due_checkpoint(pub, {}, NOW + timedelta(hours=1, minutes=5)) == "1h"
    assert metrics.due_checkpoint(pub, {"1h": {}}, NOW + timedelta(hours=2)) is None
    assert metrics.due_checkpoint(pub, {"1h": {}}, NOW + timedelta(hours=6, minutes=1)) == "6h"
    assert metrics.due_checkpoint(pub, {}, NOW + timedelta(hours=25)) == "24h"  # 1 h and 6 h were missed: skipped, never late
    assert metrics.due_checkpoint(pub, {"24h": {}}, NOW + timedelta(hours=73)) == "72h"
    assert metrics.due_checkpoint(pub, {}, NOW + timedelta(hours=100)) is None  # the curve has ended


def test_own_metrics_job_samples_subscribers_and_snapshots(db: Session, mode: Any) -> None:
    s = mode("shadow", pulse_own_metrics="on")
    channel(db)
    db.add(NdTelegramPost(story_link="event:1", title="a", headline="Gold rises", text="", source="Reuters", sources=[], status="delivered",
                          chat=CHANNEL, chat_id=CHANNEL_ID, message_id=11, created_at=NOW - timedelta(hours=1, minutes=10), updated_at=NOW,
                          delivered_at=NOW - timedelta(hours=1, minutes=10)))
    db.commit()
    out = run(metrics.tick(db, s, Bot(), NOW))
    assert out["subscribers"] == 1234 and out["snapshots"] == 1
    p = db.scalar(select(PlPost))
    assert p.lane == "desk_news" and p.snapshots["1h"]["reactions"] == 0
    assert run(metrics.tick(db, s, Bot(), NOW + timedelta(minutes=15)))["subscribers"] is None  # hourly, not every run
    assert db.scalar(select(PlSubscriber)).count == 1234


def test_lane_comparison_and_subscriber_change(db: Session) -> None:
    lanes = [("lane:1", "market-lane", 10), ("lane:2", "market-lane", 14), ("event:1", "visual", 4), ("pulse:1", "pulse", 20)]
    for i, (link, writer, r) in enumerate(lanes):
        at = NOW - timedelta(hours=30 + i)
        tg = NdTelegramPost(story_link=link, title="t", headline=f"h{i}", text="", source="s", sources=[], status="delivered", writer=writer, chat=CHANNEL,
                            chat_id=CHANNEL_ID, message_id=100 + i, created_at=at, updated_at=at, delivered_at=at)
        db.add(tg)
        db.flush()
        db.add(PlPost(chat_id=CHANNEL_ID, message_id=100 + i, tg_post_id=tg.id, lane=metrics.lane_of(tg), published_at=at, reactions={}, reactions_total=r,
                      snapshots={"24h": {"reactions": r}}))
    db.add(PlSubscriber(chat=CHANNEL, chat_id=CHANNEL_ID, count=1000, at=NOW - timedelta(hours=33)))
    db.add(PlSubscriber(chat=CHANNEL, chat_id=CHANNEL_ID, count=1010, at=NOW - timedelta(hours=31)))
    db.commit()
    c = metrics.comparison(db, NOW)
    assert c["lanes"]["market"]["posts"] == 2 and c["lanes"]["market"]["median_reactions"] == 12
    assert c["lanes"]["desk_news"]["median_reactions"] == 4 and c["lanes"]["pulse"]["median_reactions"] == 20
    assert c["lanes"]["pulse"]["sub_change_note"] == "indicative"
    assert c["lanes"]["pulse"]["median_sub_change_2h"] == 10.0  # the 33 h post: 1000 before, 1010 two hours later
    perf = metrics.performance(db, NOW)
    assert perf["n"] == 1 and perf["ratio"] is not None
    own = metrics.own_records(db, NOW, days=3)
    assert own["lanes"]["market"]["posts"] == 2 and own["posts"] == 4 and "no Telegram reads" in own["source"]


# ------------------------------------------------------------------ report, jobs, routes

def test_daily_report_section_only_when_pulse_is_on(db: Session, mode: Any) -> None:
    from app.terminal import dailyops

    s = mode("off")
    assert "Telegram Pulse" not in dailyops.message(db, NOW, s)
    s = mode("shadow")
    text = dailyops.message(db, NOW, s)
    assert "📡 Telegram Pulse (shadow: 0 detected" in text and "off until clarified" in text
    assert dailyops.SECTIONS[-1] == "production"


def test_jobs_are_registered_and_skip_while_off(client: Any, mode: Any) -> None:
    mode("off")
    for name in ("newsdesk.pulse", "newsdesk.pulse_metrics"):  # retired 2026-12-17 (app/scheduler/retired.py): registered, never run
        out = client.post(f"/api/jobs/{name}/run").json()
        assert out["status"] == "disabled" and out["error"].startswith("Retired:")


def test_dashboard_route_shows_modes_measurements_and_recommended(client: Any, db: Session, mode: Any, own_words: None) -> None:
    s = mode("shadow")
    ecb_topic(db, at=datetime.now(UTC))
    run(engine.tick(db, s, datetime.now(UTC)))
    r = client.get("/api/pulse").json()
    assert r["modes"]["mode"] == "shadow" and r["modes"]["own_metrics"] == "off" and r["approve_enabled"] is False
    assert any(m["state"] == "off until clarified" for m in r["measurements"])
    top = r["recommended"][0]
    assert top["stage"] and top["why"] and top["proposed"] == OWN and top["ready"].startswith("shadow: would publish at") and top["can_approve"] is False
    assert "subscribers" not in r  # no Telegram reads while off
    assert client.post(f"/api/pulse/candidates/{top['id']}/approve", json={}).status_code == 409
    sub = client.post("/api/pulse/submit", json={"text": "https://t.me/x/1"})
    assert sub.status_code == 200 and sub.json()["ok"] is False  # a Telegram link alone: never opened, a headline is asked for


def test_shadow_drafts_never_call_the_paid_model_by_default() -> None:
    from app.config.settings import get_settings

    assert get_settings().pulse_model_drafts == "off"
