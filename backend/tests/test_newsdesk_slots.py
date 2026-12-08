"""What survived the six-slot schedule (owner, 2026-11-09) under flexible pacing (2026-12-04, the only schedule since 2026-12-08): small
moves never post, priority subjects rank first, the owner's daily limit is the ceiling, failed deliveries alert the owner, outages are news
only while they happen. Also the tiered feeds and feed health. No test reaches a real service."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.members.referrals import program
from app.models.newsdesk import NdEvent, NdTelegramPost
from app.newsdesk import engine, events, sources, telegram as lane

from tests.test_newsdesk_telegram import Tg, quote, verified

SLOT = datetime(2026, 11, 9, 4, 0, tzinfo=timezone.utc)  # 08:00 Dubai


@dataclass
class Mkt:
    coin: str
    mark: float
    prev_day: float


class FakeHL:
    def __init__(self, coins: dict[str, tuple[float, float]]) -> None:
        self.coins = coins

    def market(self, coin: str) -> Mkt:
        if coin not in self.coins:
            raise KeyError(coin)
        mark, prev = self.coins[coin]
        return Mkt(coin, mark, prev)


HL = FakeHL({"BTC": (95120.0, 94000.0), "ETH": (3410.0, 3440.0), "HYPE": (38.2, 36.7), "SOL": (182.4, 178.3)})


@pytest.fixture(autouse=True)
def _slots(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sources, "EXTRA_FEEDS", [])
    monkeypatch.setattr(sources, "WORLDMONITOR_FEEDS", [])
    events._alerted.clear()
    program(db).updates_channel = "@Pricechatupdates"
    db.commit()


async def agrees(item: dict[str, Any], price: float, market: Any = None) -> tuple[bool, str]:
    return True, "agrees"


async def decide(db: Session, now: datetime, quotes: dict[str, Any] | None = None, market: Any = HL, plan: dict[str, Any] | None = None) -> dict[str, Any]:
    desk = engine.settings_row(db)
    desk.state = {"last_run": {"at": now.isoformat()}, **({"policy": plan} if plan else {})}
    db.commit()
    return await events.decide(db, now, quotes=quotes or {}, watchlist=[], categories=desk.categories or {}, desk_state=desk.state, second_opinion=agrees, liquidations=False,
                               market=market)


def released(db: Session) -> list[NdEvent]:
    db.expire_all()
    return list(db.scalars(select(NdEvent).where(NdEvent.status == "released").order_by(NdEvent.released_at, NdEvent.id)))


async def test_a_small_price_move_never_takes_a_slot(db: Session) -> None:
    ev = NdEvent(key="liq:BTC:1", kind="market", title="BTC longs liquidated", headline="BTC LONGS LIQUIDATED: $8 MILLION IN AN HOUR", topic="liquidations",
                 evidence="exchange data", category="crypto", virality=58, status="candidate", first_seen=SLOT, facts={"assets": ["LIQ:BTC"]})
    db.add(ev)
    db.commit()
    await decide(db, SLOT + timedelta(minutes=1))
    db.refresh(ev)
    assert ev.status == "candidate" and "a routine move for this asset" in ev.why  # the editor's verdict (2026-11-23)
    assert released(db) == []


async def test_priority_subjects_rank_first_but_never_lower_the_bar(db: Session) -> None:
    p = events.policy({})
    btc = NdEvent(key="a", kind="news", title="t", headline="Bitcoin miners sell", topic="other", category="crypto", virality=58)
    other = NdEvent(key="b", kind="news", title="t", headline="Some exchange sells", topic="other", category="viral", virality=62)
    assert events.priority(btc, p) and not events.priority(other, p)
    assert sorted([other, btc], key=lambda e: -(e.virality + (p.priority_bonus if events.priority(e, p) else 0)))[0] is btc


# --- delivery --------------------------------------------------------------------------------------------------------


async def test_the_owners_daily_limit_is_the_ceiling_for_every_kind_of_post(db: Session) -> None:  # owner, 2026-12-05 (was: slots above it)
    s = lane.settings_row(db)
    s.max_per_day = 4
    now = SLOT
    for i in range(4):
        db.add(NdTelegramPost(story_link=f"event:old{i}", title="t", headline="h", text="x", source="s", sources=[], fingerprint=f"f{i}", status="delivered", chat="@c",
                              created_at=now - timedelta(hours=4 * (i + 1)), updated_at=now))
    db.commit()
    for kind in ("regular", "slot", "breaking"):
        assert "daily limit of 4" in (lane.over_limit(db, s, now, kind) or "")
    s.max_per_day = 5
    assert lane.over_limit(db, s, now + timedelta(hours=1), "slot") is None


# --- never silent ----------------------------------------------------------------------------------------------------


async def test_a_failed_delivery_alerts_the_owner_once(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[str] = []

    async def notify(db: Session, key: str, text: str, **kw: Any) -> bool:
        if key in told:
            return False
        told.append(key)
        return True

    monkeypatch.setattr("app.alerts.notify_owner", notify)
    verified(db, "Bybaz exchange says hackers drained $400 million from its hot wallet", now=SLOT, hours=0.2)
    await decide(db, SLOT + timedelta(minutes=2))
    ev = released(db)[0]
    assert await events.alert_slots(db, SLOT + timedelta(minutes=3)) == 0  # nothing failed: no alert (under flow there are no slots to miss)
    ev.tg_status = "missed"
    db.commit()
    assert await events.alert_slots(db, SLOT + timedelta(hours=1)) == 1 and told[-1] == f"newsdesk:delivery:{ev.id}:Telegram"
    assert await events.alert_slots(db, SLOT + timedelta(hours=1, minutes=5)) == 0  # once
    assert events.schedule(db, SLOT + timedelta(hours=1))["failures"][0]["telegram"] == "missed"


# --- feeds -----------------------------------------------------------------------------------------------------------


def test_the_tiered_feeds_are_added_to_the_stored_ones_unless_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    extra = [{"name": "CoinDesk", "url": "https://coindesk.test/rss", "tier": 2, "category": "crypto"}]
    monkeypatch.setattr(sources, "EXTRA_FEEDS", extra)
    monkeypatch.setattr(sources, "WORLDMONITOR_FEEDS", [])
    monkeypatch.setattr(sources, "COMPLIANT_FEEDS", [])
    stored = [{"name": "Decrypt", "url": "https://decrypt.test/feed", "tier": 2, "category": "crypto"}]
    assert [f["name"] for f in sources.feeds_for(stored, {})] == ["Decrypt", "CoinDesk"]
    assert [f["name"] for f in sources.feeds_for(stored + extra, {})] == ["Decrypt", "CoinDesk"]
    assert [f["name"] for f in sources.feeds_for(stored, {"extra_feeds": False})] == ["Decrypt"]


async def test_a_stale_or_broken_feed_is_flagged_and_never_stops_the_others(db: Session) -> None:
    now = SLOT
    desk = engine.settings_row(db)
    desk.feeds = [{"name": "Old", "url": "https://old.test/rss", "tier": 1, "category": None}, {"name": "Down", "url": "https://down.test/rss", "tier": 1, "category": None},
                  {"name": "Good", "url": "https://good.test/rss", "tier": 2, "category": "crypto"}]
    db.commit()
    fresh = (now - timedelta(minutes=20)).strftime("%a, %d %b %Y %H:%M:%S +0000")

    def web(request: httpx.Request) -> httpx.Response:
        if "old" in request.url.host:
            return httpx.Response(200, text="<rss><channel><item><title>Fed holds rates</title><link>https://old.test/1</link><pubDate>Thu, 03 Jul 2025 12:36:00 GMT</pubDate></item></channel></rss>")
        if "down" in request.url.host:
            return httpx.Response(503)
        return httpx.Response(200, text=f"<rss><channel><item><title>Bybaz exchange hacked for $40 million</title><link>https://good.test/1</link><pubDate>{fresh}</pubDate></item></channel></rss>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(web)) as client:
        out = await engine.collect(db, desk, client, now)
    assert out["feed_problems"]["https://old.test/rss"].startswith("stale") and out["feed_problems"]["https://down.test/rss"] == "HTTP 503"
    assert out["new_stories"] == 1 and out["feed_health"]["https://good.test/rss"]["new"] == 1


@pytest.mark.asyncio
async def test_an_outage_reported_five_hours_ago_does_not_take_a_slot(db: Session) -> None:
    """Production 2026-11-17 08:00 UTC (12:00 Dubai): "United Airlines says 'widespread' system outage resolved" took the slot 304 min after
    its first report, hours after the outage had ended. An outage is news while it happens, not at a later slot."""
    verified(db, "United Airlines says widespread system outage resolved", now=SLOT, hours=5)
    await decide(db, SLOT + timedelta(minutes=1))
    out = released(db)
    assert not any("United" in (e.title or "") for e in out), [(e.title, e.topic, e.slot, (e.facts or {}).get("importance"), int(events._age(e, SLOT + timedelta(minutes=1))), e.why) for e in out]


@pytest.mark.asyncio
async def test_a_fresh_outage_still_takes_the_slot(db: Session) -> None:
    verified(db, "United Airlines says widespread system outage grounds flights nationwide", now=SLOT, hours=1)
    await decide(db, SLOT + timedelta(minutes=1))
    assert any("United" in (e.title or "") for e in released(db))
