"""Price Chat Predictions beyond crypto: market calendars (holidays, early closes, New York time across DST), futures rolls,
verified settlement at a market's own close (two matching reads plus the oracle), the expansion flag (off changes nothing; preview
shows nothing new to the public), the one consolidated Telegram post with rotating featured markets, and category / overall boards.
MADE-UP prices and people."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.members import service as members
from app.members.catalog import ensure_catalog
from app.models.members import Member, ReputationEvent
from app.models.predictions import PredQuestion
from app.predictions import engine, markets, rules, service, settle
from app.predictions import telegram as tg

DAY = date(2026, 11, 30)  # a Monday, after Thanksgiving (26th, closed) and its early close (27th)
NOW = datetime(2026, 11, 30, 13, 45, tzinfo=timezone.utc)
UTC = timezone.utc
M = markets.INSTRUMENTS


@pytest.fixture(autouse=True)
def _reset() -> None:
    service._catalog_ok = False
    tg._taps.clear()
    tg._launched.add("@testgroup")  # the launch announcement went out on 11-28: not part of these tests


@pytest.fixture
def s(monkeypatch: pytest.MonkeyPatch) -> Any:
    st = get_settings()
    monkeypatch.setattr(st, "predictions_mode", "live")
    monkeypatch.setattr(st, "predictions_group", "@testgroup")
    monkeypatch.setattr(st, "predictions_preview_chat", "6001")
    monkeypatch.setattr(st, "predictions_preview_members", "owner")
    monkeypatch.setattr(st, "predictions_multi_mode", "off")
    monkeypatch.setattr(st, "predictions_multi_assets", "")
    return st


def _daily_reader(_: str, day: date) -> dict[str, Any]:
    return {"coin": "BTC", "day": day.isoformat(), "open_time": 0, "close_time": 0, "close": 60000.0 + day.day, "trades": 10}


def _at_reader(prices: dict[str, float] | None = None) -> settle.AtReader:
    def read(coin: str, at: datetime) -> dict[str, Any] | None:
        base = (prices or {}).get(coin, 100.0)
        return {"coin": coin, "at": at.isoformat(), "open_time": 0, "close_time": 0, "close": base, "trades": 25}
    return read


def _oracle(px: dict[str, float]) -> settle.OracleReader:
    return lambda coins: {c: px[c] for c in coins if c in px}


def _no_oracle(coins: list[str]) -> dict[str, float]:
    raise AssertionError("the oracle must not be read")


class Bot:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.edits: list[str] = []
        self.answers: list[str] = []
        self.n = 100
        self.pins: list[tuple[Any, int, bool]] = []
        self.unpins: list[tuple[Any, int]] = []

    async def send_photo(self, chat: Any, png: bytes, caption: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
        assert png[:4] == b"\x89PNG"
        self.n += 1
        self.sent.append({"chat": chat, "caption": caption, "buttons": buttons})
        return {"message_id": self.n}

    async def send_message(self, chat: Any, text: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
        self.n += 1  # the consolidated post is a text message since 2026-12-01 ("caption" kept so the checks read the same)
        self.sent.append({"chat": chat, "text": text, "caption": text, "buttons": buttons})
        return {"message_id": self.n}

    async def edit_caption(self, chat: Any, mid: int, caption: str, buttons: Any = None, **kw: Any) -> None:
        self.edits.append(caption)

    async def edit_message_text(self, chat: Any, mid: int, text: str, html: bool = False, buttons: Any = None) -> dict[str, Any]:
        self.edits.append(text)
        return {}

    async def answer_callback(self, cid: str, text: str, alert: bool = False) -> None:
        self.answers.append(text)

    async def get_chat_member(self, chat: Any, uid: int) -> dict[str, Any]:
        return {"status": "member"}

    async def delete_message(self, chat: Any, mid: int) -> None:
        pass

    async def pin_message(self, chat: Any, mid: int, silent: bool = True) -> None:
        self.pins.append((chat, mid, silent))

    async def unpin_message(self, chat: Any, mid: int) -> None:
        self.unpins.append((chat, mid))


def _member(db: Session, name: str) -> tuple[Member, str]:
    ensure_catalog(db)
    m = members.create_member(db)
    m.username, m.username_key = name, name.lower()
    m.created_at = datetime.now(UTC) - timedelta(days=3)
    db.commit()
    return m, members.new_session(db, m, 30)


# --- calendars and rolls -------------------------------------------------------------------------------------------------------------


def test_calendars_holidays_early_closes_and_new_york_time() -> None:
    nvda, gold, btc = M["NVDA"], M["GOLD"], M["BTC"]
    assert markets.why_no_call(nvda, date(2026, 11, 26)) == "US market holiday"
    assert markets.why_no_call(nvda, date(2026, 11, 28)) == "weekend: market closed"
    assert markets.why_no_call(btc, date(2026, 11, 28)) is None  # crypto: every day
    # an early close: stocks settle at 1 pm New York; metals and energy have no call
    assert markets.settles_at(nvda, date(2026, 11, 27)) == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)
    assert markets.why_no_call(gold, date(2026, 11, 27)) == "early close: no settlement call"
    # New York time across daylight saving: 4 pm is 20:00 UTC in July, 21:00 UTC in December; locks 2 hours before
    assert markets.settles_at(nvda, date(2026, 7, 1)) == datetime(2026, 7, 1, 20, 0, tzinfo=UTC)
    assert markets.settles_at(nvda, DAY) == datetime(2026, 11, 30, 21, 0, tzinfo=UTC)
    assert markets.locks_at(nvda, DAY) == datetime(2026, 11, 30, 19, 0, tzinfo=UTC)
    assert markets.locks_at(gold, DAY) == datetime(2026, 11, 30, 16, 30, tzinfo=UTC)  # 1:30 pm settle - 2 h
    assert markets.locks_at(btc, DAY) == datetime(2026, 11, 30, 20, 0, tzinfo=UTC)  # unchanged
    # the reference is the previous TRADING day at the same moment
    assert markets.schedule_for(nvda, DAY)["ref_at"] == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)  # the early close
    assert markets.schedule_for(gold, DAY)["ref_day"] == date(2026, 11, 25)  # skips the holiday and the early close
    # past the loaded calendar: fail closed
    assert markets.why_no_call(nvda, date(2028, 1, 4)) is not None and markets.why_no_call(btc, date(2028, 1, 4)) is None


def test_futures_rolls_suspend_calls_only_for_rolled_markets() -> None:
    assert markets.business_day_index(date(2026, 10, 7)) == 5  # trade.xyz's own example: Oct 7, 2026, the 5th business day
    wti, copper, gold = M["WTI"], M["COPPER"], M["GOLD"]
    dec = [date(2026, 12, d) for d in range(1, 32) if markets.is_business_day(date(2026, 12, d))]
    off = [d for d in dec if markets.roll_suspended(wti, d)]
    assert off == dec[5:11]  # business days 6..11 (Dec 8-15)
    assert markets.why_no_call(wti, date(2026, 12, 8)) == "futures roll: no call while the contract changes"
    assert markets.why_no_call(wti, date(2026, 12, 7)) is None and markets.why_no_call(wti, date(2026, 12, 16)) is None
    assert not markets.roll_month(copper, date(2026, 12, 8))  # copper's designated contract stays H from December to January
    assert markets.roll_month(copper, date(2026, 11, 10)) and not markets.roll_suspended(gold, date(2026, 12, 8))  # gold is spot


def test_xyz100_and_thin_copper_are_off_without_the_owner(s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    assert M["XYZ100"].status == "needs_owner" and "NOT the Nasdaq-100" in M["XYZ100"].underlying
    assert all("Nasdaq" not in i.name for i in M.values())
    monkeypatch.setattr(s, "predictions_multi_mode", "preview")
    assert "XYZ100" not in markets.active_keys(s) and "COPPER" not in markets.active_keys(s) and len(markets.active_keys(s)) == 11
    monkeypatch.setattr(s, "predictions_multi_assets", "GOLD,XYZ100,QQQ,NOPE")
    assert markets.active_keys(s) == ("BTC", "GOLD", "XYZ100")  # QQQ has no data source: never scheduled, even when listed


# --- the flag -----------------------------------------------------------------------------------------------------------------------


def test_off_schedules_bitcoin_only_and_reads_nothing_new(db: Session, s: Any) -> None:
    bot = Bot()
    out = asyncio.run(engine.tick(db, s, bot, NOW, _daily_reader, _at_reader(), _no_oracle))
    assert out["opened"] == ["daily:BTC:2026-11-30", "weekly:BTC:2026-11-30"] and out["digest"] == "off"
    assert [m["chat"] for m in bot.sent] == ["@testgroup", "@testgroup"]  # the two usual Bitcoin posts, nothing else


def test_preview_schedules_every_market_but_the_public_sees_only_bitcoin(db: Session, s: Any, client: TestClient,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s, "predictions_multi_mode", "preview")
    bot = Bot()
    out = asyncio.run(engine.tick(db, s, bot, NOW, _daily_reader, _at_reader(), _no_oracle))
    opened = set(out["opened"])
    assert {"daily:BTC:2026-11-30", "daily:ETH:2026-11-30", "daily:NVDA:2026-11-30", "daily:GOLD:2026-11-30",
            "daily:SPX:2026-11-30"} <= opened and "daily:XYZ100:2026-11-30" not in opened
    # Dec 1 is business day 1: energy has a call; November 30 is business day 20 of a roll month, after the roll
    assert "daily:WTI:2026-11-30" in opened
    group = [m for m in bot.sent if m["chat"] == "@testgroup"]
    assert len(group) == 2 and all("Bitcoin" in m["caption"] for m in group)  # the group is unchanged
    digest = [m for m in bot.sent if m["chat"] == "6001"]
    assert len(digest) == 1  # the consolidated post goes only to the preview chat
    cap = digest[0]["caption"]
    # owner, 2026-12-01: compact, no website; More markets opens the bot (the member's own tap)
    assert "Higher or lower at the close?" in cap and "Bitcoin $" in cap and "pricechat.live" not in cap
    assert digest[0]["buttons"][-1][0]["text"] == "➕ More markets" and digest[0]["buttons"][-1][0]["url"].endswith("?start=pd")
    vote_rows = [r for r in digest[0]["buttons"] if r and "callback_data" in r[0] and ":v:" in r[0]["callback_data"]]
    assert len(vote_rows) == 3 and vote_rows[0][0]["text"] == "▲ Bitcoin higher"
    feat = [db.get(PredQuestion, int(r[0]["callback_data"].split(":")[2])) for r in vote_rows[1:]]
    assert len({markets.category_of(q.asset) for q in feat}) == 2 and all(markets.category_of(q.asset) != "crypto" for q in feat)
    # a group member can't call a preview market; the preview chat can
    gold = db.scalar(select(PredQuestion).where(PredQuestion.asset == "GOLD"))
    asyncio.run(tg.handle_callback(db, bot, s, {"id": "1", "data": f"pd:v:{gold.id}:up", "from": {"id": 77, "first_name": "Ann"},
                                                 "message": {"chat": {"id": -100, "type": "supergroup"}}}, NOW))
    assert bot.answers[-1] == "That call no longer exists."
    asyncio.run(tg.handle_callback(db, bot, s, {"id": "2", "data": f"pd:v:{gold.id}:up", "from": {"id": 78, "first_name": "Own"},
                                                 "message": {"chat": {"id": 6001, "type": "private"}}}, NOW))
    assert bot.answers[-1].startswith("Your call is Higher")
    # the site: a public visitor and an ordinary member see Bitcoin only; the preview member sees every market with categories
    for q in db.scalars(select(PredQuestion)):
        q.locks_at = max(service._aware(q.locks_at), datetime.now(UTC) + timedelta(hours=1))  # keep them open in real time
        q.settle_day = datetime.now(UTC).date() if q.kind == "daily" else q.settle_day
    db.commit()
    _, other = _member(db, "gus")
    _, owner = _member(db, "owner")
    client.cookies.set("pc_session", other)
    body = client.get("/api/members/predictions").json()
    assert {q["asset"] for q in body["open"]} == {"BTC"} and "categories" not in body
    client.cookies.set("pc_session", owner)
    body = client.get("/api/members/predictions").json()
    assert {"BTC", "GOLD", "NVDA", "WTI"} <= {q["asset"] for q in body["open"]} and [c["key"] for c in body["categories"]] == list(markets.CATEGORIES)
    g = next(q for q in body["open"] if q["asset"] == "GOLD")
    assert g["category"] == "metals" and "Hyperliquid XYZ Gold perpetual, at the 1:30 pm New York settle" == g["source"]
    assert "not the exchange's official close" in body["rules"]["markets"]


def test_live_replaces_the_bitcoin_post_with_one_consolidated_post(db: Session, s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s, "predictions_multi_mode", "live")
    bot = Bot()
    reader = _at_reader()
    asyncio.run(engine.tick(db, s, bot, NOW, _daily_reader, reader, _no_oracle))
    asyncio.run(engine.tick(db, s, bot, NOW + timedelta(minutes=1), _daily_reader, reader, _no_oracle))
    caps = [m["caption"] for m in bot.sent if m["chat"] == "@testgroup"]
    assert len(caps) == 2  # Monday: the weekly Bitcoin call (as before) + the ONE consolidated daily post; no per-market posts
    assert sum("Higher or lower at the close?" in c for c in caps) == 1 and sum("Where does Bitcoin close Sunday" in c for c in caps) == 1
    assert "Each market settles at its own close" in tg.rules_text(s) and len(tg.rules_text(s)) <= 200


def test_the_groups_consolidated_post_is_pinned_while_bitcoin_is_open_and_only_it_is_unpinned(db: Session, s: Any,
                                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s, "predictions_multi_mode", "live")
    bot = Bot()
    reader = _at_reader()
    asyncio.run(engine.tick(db, s, bot, NOW, _daily_reader, reader, _no_oracle))
    asyncio.run(engine.tick(db, s, bot, NOW + timedelta(minutes=1), _daily_reader, reader, _no_oracle))
    digest_mid = next(i for i, m in enumerate(bot.sent, start=101) if m["chat"] == "@testgroup" and "Higher or lower at the close?" in m["caption"])
    assert bot.pins == [("@testgroup", digest_mid, True)]  # the consolidated post, silently; the weekly post isn't pinned
    asyncio.run(engine.tick(db, s, bot, NOW + timedelta(minutes=30), _daily_reader, reader, _no_oracle))
    assert len(bot.pins) == 1
    assert ("@testgroup", digest_mid) in tg.pinned_message_ids(db)
    btc = db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily", PredQuestion.asset == "BTC"))
    lock = service._aware(btc.locks_at)
    asyncio.run(engine.tick(db, s, bot, lock, _daily_reader, reader, _no_oracle))
    asyncio.run(engine.tick(db, s, bot, lock + timedelta(minutes=11), _daily_reader, reader, _no_oracle))
    assert bot.unpins == [("@testgroup", digest_mid)] and ("@testgroup", digest_mid) not in tg.pinned_message_ids(db)


def test_the_preview_consolidated_post_is_never_pinned(db: Session, s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s, "predictions_multi_mode", "preview")
    bot = Bot()
    asyncio.run(engine.tick(db, s, bot, NOW, _daily_reader, _at_reader(), _no_oracle))
    assert [c for c, _, _ in bot.pins] == ["@testgroup"]  # only the group's own Bitcoin post; never the preview chat's


def test_featured_markets_rotate_across_categories(db: Session, s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s, "predictions_multi_mode", "live")
    seen: set[tuple[str, ...]] = set()
    d = date(2026, 12, 1)
    for k in range(10):
        day = d + timedelta(days=k)
        for key in markets.active_keys(s):
            inst = M[key]
            plan = markets.schedule_for(inst, day)
            if plan is None:
                continue
            q = service.make_timed(inst, plan, 100.0) if inst.timed else service.make_daily(key, day, 100.0)
            db.add(q)
        db.commit()
        picks = tg.featured_for(db, day, markets.active_keys(s))
        assert len(picks) == 2 and len({p.asset for p in picks}) == 2
        if day.weekday() < 5:
            assert len({markets.category_of(p.asset) for p in picks}) == 2 and "crypto" not in {markets.category_of(p.asset) for p in picks}
        else:
            assert {p.asset for p in picks} == {"ETH", "SOL"}  # weekends: only crypto trades
        seen.add(tuple(p.asset for p in picks))
    assert len(seen) >= 5  # it rotates


# --- settlement -----------------------------------------------------------------------------------------------------------------


def _gold(db: Session) -> PredQuestion:
    plan = markets.schedule_for(M["GOLD"], DAY)
    q = service.make_timed(M["GOLD"], plan, 3600.0)
    q.status = "locked"
    db.add(q)
    db.commit()
    return q


def test_timed_settlement_needs_two_reads_and_the_oracle(db: Session) -> None:
    q = _gold(db)
    at = service._aware(q.settles_at)
    assert at == datetime(2026, 11, 30, 18, 30, tzinfo=UTC)
    assert settle.record_oracle(db, at + timedelta(seconds=40), _oracle({"xyz:GOLD": 3651.0})) == 1
    reader = _at_reader({"xyz:GOLD": 3650.0})
    assert settle.try_settle(db, q, at + timedelta(minutes=3), at_reader=reader) == "read"
    assert settle.try_settle(db, q, at + timedelta(minutes=14), at_reader=reader) == "settled"
    assert q.outcome == "up" and q.settle_price == 3650.0 and q.evidence["oracle_gap"] < 0.001
    assert "5m ending 2026-11-30T18:30:00+00:00" in q.evidence["source"]


def test_timed_settlement_holds_on_an_oracle_gap_or_a_missing_oracle(db: Session) -> None:
    q = _gold(db)
    at = service._aware(q.settles_at)
    settle.record_oracle(db, at + timedelta(seconds=30), _oracle({"xyz:GOLD": 3700.0}))  # 1.4% away
    reader = _at_reader({"xyz:GOLD": 3650.0})
    settle.try_settle(db, q, at + timedelta(minutes=3), at_reader=reader)
    assert settle.try_settle(db, q, at + timedelta(minutes=14), at_reader=reader) == "held" and q.outcome is None
    plan = markets.schedule_for(M["NVDA"], DAY)
    n = service.make_timed(M["NVDA"], plan, 150.0)
    n.status = "locked"
    db.add(n)
    db.commit()
    nat = service._aware(n.settles_at)
    assert settle.record_oracle(db, nat + timedelta(minutes=5), _oracle({"xyz:NVDA": 151.0})) == 0  # too late: not recorded
    settle.try_settle(db, n, nat + timedelta(minutes=3), at_reader=_at_reader({"xyz:NVDA": 151.0}))
    assert settle.try_settle(db, n, nat + timedelta(minutes=14), at_reader=_at_reader({"xyz:NVDA": 151.0})) == "held"
    assert "oracle wasn't recorded" in n.audit[-1]["reason"]


# --- boards and XP ------------------------------------------------------------------------------------------------------------------


def test_category_and_overall_boards_and_xp_stays_predictor(db: Session, s: Any) -> None:
    m, _ = _member(db, "ivy")
    now = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
    qs = []
    for k in range(3):
        day = DAY + timedelta(days=k + 1)  # Dec 1-3
        g = service.make_timed(M["GOLD"], markets.schedule_for(M["GOLD"], day), 100.0)
        b = service.make_daily("BTC", day, 100.0)
        db.add_all([g, b])
        db.commit()
        for q in (g, b):
            service.vote(db, q, service.Voter(member=m), "up", "web", service._aware(q.opens_at) + timedelta(minutes=5))
            service.finalize(db, q, 101.0 if q.asset == "GOLD" else 99.0, service._aware(q.settles_at) + timedelta(minutes=15), how="verified")
        qs += [g, b]
    metals = service.leaderboard(db, "week", now, assets=("GOLD", "SILVER", "COPPER"))
    crypto = service.leaderboard(db, "week", now, assets=("BTC", "ETH", "SOL"))
    overall = service.leaderboard(db, "week", now, assets=("BTC", "GOLD"))
    assert metals["rows"][0]["points"] == 30 and metals["rows"][0]["right"] == 3
    assert crypto["rows"][0]["points"] == 0 and crypto["rows"][0]["right"] == 0
    assert overall["rows"][0]["calls"] == 6 and overall["rows"][0]["points"] == 30
    service.credit(db, now)
    cats = {c for (c,) in db.execute(select(ReputationEvent.category).where(ReputationEvent.member_id == m.id,
                                                                         ReputationEvent.source_ref.like("pred:%")))}
    assert cats == {rules.CATEGORY}  # Predictor XP only: never the Kiwi rank or a money reward
