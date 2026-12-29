"""Price Chat Predictions: one vote per person per call across Telegram and the Passport, XP written once and only to the Predictor
category (never the Kiwi rank or a money reward), pending XP for unlinked Telegram members and a safe link, verified settlement (two
matching reads, ties, missing data, cancellation), fair boards, the quiet Telegram flow and the feature flag. MADE-UP prices and people."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.members import service as members
from app.members.catalog import ensure_catalog
from app.models.members import Member, ReputationEvent
from app.models.predictions import PredQuestion, PredTgUser, PredVote
from app.predictions import engine, rules, service, settle
from app.predictions import telegram as tg

DAY = date(2026, 11, 30)  # a Monday
NOW = datetime(2026, 11, 30, 14, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _reset() -> None:
    service._catalog_ok = False
    tg._taps.clear()


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> Any:
    s = get_settings()
    monkeypatch.setattr(s, "predictions_mode", "live")
    monkeypatch.setattr(s, "predictions_group", "@testgroup")
    return s


def _member(db: Session, name: str, age_days: int = 3) -> tuple[Member, str]:
    ensure_catalog(db)
    m = members.create_member(db)
    m.username, m.username_key = name, name.lower()
    m.created_at = datetime.now(timezone.utc) - timedelta(days=age_days)
    db.commit()
    return m, members.new_session(db, m, 30)


def _daily(db: Session, d: date = DAY, ref: float = 60000.0) -> PredQuestion:
    q = service.make_daily("BTC", d, ref)
    db.add(q)
    db.commit()
    return q


def _reader(closes: dict[date, float]) -> settle.Reader:
    def read(coin: str, day: date) -> dict[str, Any] | None:
        c = closes.get(day)
        return None if c is None else {"coin": coin, "day": day.isoformat(), "open_time": 0, "close_time": 0, "close": c, "trades": 10}
    return read


def _settle(db: Session, q: PredQuestion, close: float) -> None:
    q.status = "locked"
    db.commit()
    t = service._aware(q.settles_at)
    assert settle.try_settle(db, q, t + timedelta(minutes=3), _reader({q.settle_day: close})) == "read"
    assert settle.try_settle(db, q, t + timedelta(minutes=14), _reader({q.settle_day: close})) == "settled"


def _xp(db: Session, m: Member, category: str | None = None) -> int:
    stmt = select(func.coalesce(func.sum(ReputationEvent.xp), 0)).where(ReputationEvent.member_id == m.id)
    if category:
        stmt = stmt.where(ReputationEvent.category == category)
    return int(db.scalar(stmt) or 0)


# --- votes -------------------------------------------------------------------------------------------------------------------------


def test_one_vote_per_person_changeable_until_the_lock(db: Session) -> None:
    m, _ = _member(db, "alice")
    q = _daily(db)
    v = service.Voter(member=m)
    assert service.vote(db, q, v, "up", "web", NOW)["first"]
    assert service.vote(db, q, v, "down", "telegram", NOW + timedelta(minutes=5))["changed"]
    assert db.scalar(select(func.count()).select_from(PredVote)) == 1
    with pytest.raises(service.PredictionError):
        service.vote(db, q, v, "sideways", "web", NOW)
    with pytest.raises(service.PredictionError, match="closed"):
        service.vote(db, q, v, "up", "web", service._aware(q.locks_at))


def test_range_boundaries_times_and_ties() -> None:
    w = service.make_weekly("BTC", DAY, 60000.0)
    assert [o["label"] for o in w.options] == ["Under $57.5k", "$57.5k–60.0k", "$60.0k–62.5k", "Over $62.5k"]
    assert service.outcome_for(w, 60000.0) == "r3"  # a boundary belongs to the range above
    assert service.outcome_for(w, 57499.0) == "r1" and service.outcome_for(w, 70000.0) == "r4"
    d = service.make_daily("BTC", DAY, 60000.0)
    assert service.outcome_for(d, 60000.0) == "tie" and service.outcome_for(d, 60000.5) == "up"
    assert service._aware(w.locks_at) == datetime(2026, 12, 2, 23, 59, tzinfo=timezone.utc)
    assert service._aware(w.settles_at) == datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc) and w.settle_day == date(2026, 12, 6)
    assert service._aware(d.opens_at) == datetime(2026, 11, 30, 13, 30, tzinfo=timezone.utc)
    assert service._aware(d.locks_at) == datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc)


# --- XP: Predictor category only, written once -------------------------------------------------------------------------------------


def test_prediction_xp_never_reaches_the_rank_or_money_rewards(db: Session) -> None:
    m, _ = _member(db, "bob")
    db.refresh(m)
    rank_before, xp_before = m.rank_score, m.xp_total
    q = _daily(db)
    service.vote(db, q, service.Voter(member=m), "up", "web", NOW)
    _settle(db, q, 61000.0)
    assert service.credit(db, NOW + timedelta(days=1))["paid_xp"] == 2 + 5 + 8  # play, first call, right (alone: no crowd bonus)
    db.refresh(m)
    assert _xp(db, m, rules.CATEGORY) == 15
    assert (m.rank_score, m.xp_total) == (rank_before, xp_before)  # the Kiwi rank (and its rewards) never moves
    lb = members.leaderboard_v2(db, "week", "xp")
    assert all(r["username"] != "bob" or r["value"] == _xp(db, m, "reputation") for r in lb["rows"])  # its own XP only
    assert service.credit(db, NOW + timedelta(days=1))["paid_xp"] == 0  # nothing pays twice
    from app.models.members import XPRule

    rule = db.scalar(select(XPRule).where(XPRule.event_type == "predictions.daily_right"))
    rule.category = "reputation"  # someone moves it in the dashboard...
    db.commit()
    service._catalog_ok = False
    service.ensure_catalog(db)
    db.refresh(rule)
    assert rule.category == rules.CATEGORY  # ...and it is put back


def test_a_new_passport_waits_a_day_then_gets_its_xp(db: Session) -> None:
    m, _ = _member(db, "newbie", age_days=0)
    q = _daily(db)
    service.vote(db, q, service.Voter(member=m), "up", "web", NOW)
    _settle(db, q, 61000.0)
    assert service.credit(db)["waiting"] == 1 and _xp(db, m, rules.CATEGORY) == 0
    assert service.stats(db, service.Voter(member=m))["pending_xp"] == 10
    m.created_at = datetime.now(timezone.utc) - timedelta(days=2)
    db.commit()
    service.credit(db)
    assert _xp(db, m, rules.CATEGORY) == 15


# --- Telegram members, pending XP and linking --------------------------------------------------------------------------------------


def test_unlinked_telegram_votes_wait_then_move_to_the_passport_once(db: Session) -> None:
    q = _daily(db)
    q2 = _daily(db, DAY + timedelta(days=1), 61000.0)
    tgv = service.Voter(tg_user_id=777)
    service.vote(db, q, tgv, "up", "telegram", NOW)
    service.vote(db, q2, tgv, "up", "telegram", NOW + timedelta(days=1))
    m, _ = _member(db, "carol")
    service.vote(db, q2, service.Voter(member=m), "down", "web", NOW + timedelta(days=1, minutes=-5))  # earlier than the Telegram vote
    _settle(db, q, 61000.0)
    assert service.stats(db, tgv)["pending_xp"] == 10 and service.credit(db)["votes"] == 0  # unlinked: nothing written
    members.link_identity(db, m, "telegram", "777", "carol_tg", "Carol")
    db.commit()
    keys = {v.question_id: (v.voter_key, v.status) for v in db.scalars(select(PredVote))}
    assert keys[q.id] == (f"m:{m.id}", "counted")
    assert sorted(st for k, st in [v for qid, v in keys.items() if qid == q2.id]) == ["counted"]
    assert db.scalar(select(func.count()).select_from(PredVote).where(PredVote.status == "duplicate")) == 1
    assert db.scalar(select(PredVote.option).where(PredVote.question_id == q2.id, PredVote.status == "counted")) == "down"  # the earlier one
    service.credit(db)
    assert _xp(db, m, rules.CATEGORY) == 15
    # the same Telegram account later linked to another Passport can't claim those rewards again
    other, _ = _member(db, "dave")
    for v in db.scalars(select(PredVote).where(PredVote.question_id == q.id)):
        v.voter_key, v.member_id, v.credited_at = f"m:{other.id}", other.id, None
    db.commit()
    service.credit(db)
    assert _xp(db, other, rules.CATEGORY) == 0


# --- settlement ----------------------------------------------------------------------------------------------------------------------


def test_settlement_needs_two_matching_reads_and_holds_missing_data(db: Session) -> None:
    q = _daily(db)
    q.status = "locked"
    db.commit()
    t = service._aware(q.settles_at)
    assert settle.try_settle(db, q, t + timedelta(minutes=1), _reader({q.settle_day: 61000.0})) == "waiting"
    assert settle.try_settle(db, q, t + timedelta(minutes=3), _reader({q.settle_day: 61000.0})) == "read"
    assert settle.try_settle(db, q, t + timedelta(minutes=8), _reader({q.settle_day: 61000.0})) == "read"  # too soon for the second
    assert settle.try_settle(db, q, t + timedelta(minutes=13), _reader({q.settle_day: 61050.0})) == "read"  # a mismatch: keep reading
    assert settle.try_settle(db, q, t + timedelta(minutes=24), _reader({q.settle_day: 61050.0})) == "settled"
    assert q.outcome == "up" and q.settle_price == 61050.0 and q.evidence["source"].startswith("Hyperliquid")
    q2 = _daily(db, DAY + timedelta(days=1))
    q2.status = "locked"
    db.commit()
    t2 = service._aware(q2.settles_at)
    assert settle.try_settle(db, q2, t2 + timedelta(hours=2), _reader({})) == "read"
    assert settle.try_settle(db, q2, t2 + timedelta(hours=6, minutes=1), _reader({})) == "held"


def test_a_tie_pays_participation_only_and_cancel_reverses_xp(db: Session) -> None:
    m, _ = _member(db, "erin")
    q = _daily(db)
    service.vote(db, q, service.Voter(member=m), "up", "web", NOW)
    _settle(db, q, 60000.0)
    assert q.outcome == "tie"
    service.credit(db)
    assert _xp(db, m, rules.CATEGORY) == 2 + 5
    out = service.cancel(db, q, "test call", "owner")
    assert out["reversed"] == 1 and q.status == "void"  # the play reward is reversed; the one-off first-call bonus stays
    assert _xp(db, m, rules.CATEGORY) == 5


def test_contrarian_streaks_and_fair_boards(db: Session) -> None:
    ms = [_member(db, f"p{i}")[0] for i in range(4)]
    for k in range(3):
        q = _daily(db, DAY + timedelta(days=k), 60000.0 + k)
        for i, m in enumerate(ms):
            service.vote(db, q, service.Voter(member=m), "down" if i == 0 else "up", "web", NOW + timedelta(days=k))
        _settle(db, q, 50000.0)  # p0 alone was right: 25% agreed
    service.credit(db)
    assert db.scalar(select(func.count()).select_from(ReputationEvent).where(ReputationEvent.member_id == ms[0].id,
                                                                         ReputationEvent.event_type == "predictions.contrarian")) == 3
    assert db.scalar(select(ReputationEvent.id).where(ReputationEvent.member_id == ms[0].id, ReputationEvent.event_type == "predictions.streak_3"))
    board = service.leaderboard(db, "week", datetime(2026, 12, 2, 12, tzinfo=timezone.utc))
    assert board["rows"][0]["name"] == "p0" and board["rows"][0]["points"] == 3 * (10 + 5) and board["min_calls"] == 3
    assert service.leaderboard(db, "month", datetime(2026, 12, 2, 12, tzinfo=timezone.utc))["rows"] == []  # 10 calls needed (only Dec counts)


# --- the tick and Telegram -----------------------------------------------------------------------------------------------------------


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []
        self.answers: list[tuple[str, bool]] = []
        self.edits: list[str] = []
        self.member_status = "member"
        self.pins: list[tuple[Any, int, bool]] = []
        self.unpins: list[tuple[Any, int]] = []
        self.deleted: list[tuple[Any, int]] = []

    async def send_photo(self, chat: Any, png: bytes, caption: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
        assert png[:4] == b"\x89PNG"
        self.sent.append(("photo", {"chat": chat, "caption": caption, "buttons": buttons}))
        return {"message_id": 42}

    async def send_message(self, chat: Any, text: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
        self.sent.append(("message", {"chat": chat, "text": text, "buttons": buttons}))
        return {"message_id": 43}

    async def edit_caption(self, chat: Any, mid: int, caption: str, buttons: Any = None, **kw: Any) -> None:
        self.edits.append(caption)

    async def answer_callback(self, cid: str, text: str, alert: bool = False) -> None:
        self.answers.append((text, alert))

    async def get_chat_member(self, chat: Any, uid: int) -> dict[str, Any]:
        return {"status": self.member_status}

    async def delete_message(self, chat: Any, mid: int) -> None:
        self.deleted.append((chat, mid))

    async def pin_message(self, chat: Any, mid: int, silent: bool = True) -> None:
        self.pins.append((chat, mid, silent))

    async def unpin_message(self, chat: Any, mid: int) -> None:
        self.unpins.append((chat, mid))


def _cq(data: str, uid: int = 555, **frm: Any) -> dict[str, Any]:
    return {"id": "cb1", "data": data, "from": {"id": uid, "first_name": "Tess", **frm}, "message": {"chat": {"type": "supergroup"}}}


def test_tick_posts_one_quiet_post_hides_the_split_and_reveals_it_at_the_lock(db: Session, live: Any) -> None:
    bot = FakeBot()
    reader = _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0})
    tg._launched.clear()
    out = asyncio.run(engine.tick(db, live, bot, NOW, reader))
    assert out["opened"] == ["daily:BTC:2026-11-30", "weekly:BTC:2026-11-30"] and out["posted"] == 2
    # the launch: one announcement, just before the very first group call, then never again
    assert [k for k, _ in bot.sent] == ["message", "photo", "photo"] and "Predictions is live" in bot.sent[0][1]["text"]
    assert bot.sent[0][1]["chat"] == "@testgroup"
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=1), reader))
    tg._launched.clear()  # a restart: the database still knows the group has had its first call
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=2), reader))
    assert len(bot.sent) == 3  # idempotent: no second post, no second announcement
    bot.sent.clear()
    q = db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily"))
    asyncio.run(tg.handle_callback(db, bot, live, _cq(f"pd:v:{q.id}:up"), NOW + timedelta(minutes=2)))
    text, alert = bot.answers[-1]
    assert text.startswith("Your call is Higher") and "waits for a Passport link" in text and "name shows in the group" in text and not alert
    assert bot.sent == []  # a vote adds no message to the group
    cap = tg.caption(db, q, NOW)
    assert "<b>1</b> player: Tess" in cap and "%" not in cap and "Higher" not in cap  # who entered, never their call
    asyncio.run(engine.tick(db, live, bot, service._aware(q.locks_at), reader))
    db.refresh(q)
    assert q.status == "locked" and any("Higher 100%" in e for e in bot.edits[-2:])  # the open weekly's 10-minute check may follow
    asyncio.run(engine.tick(db, live, bot, service._aware(q.settles_at) + timedelta(minutes=3), reader))
    asyncio.run(engine.tick(db, live, bot, service._aware(q.settles_at) + timedelta(minutes=14), reader))
    db.refresh(q)
    assert q.status == "settled" and "closed <b>higher</b>" in bot.edits[-1]


def test_the_main_chat_tidy_up_never_deletes_the_call_or_the_announcement(db: Session, live: Any) -> None:
    # 2026-11-28: Trading OS's tidy-up deleted the first live call and its announcement 5 minutes after posting
    from app.tradingos import autodelete, signals

    class NotingBot(FakeBot):  # the real client runs SENT_HOOKS with Telegram's result
        mid = 100

        def _r(self) -> dict[str, Any]:
            NotingBot.mid += 1
            r = {"message_id": NotingBot.mid, "chat": {"id": -100, "type": "supergroup", "username": "testgroup"}}
            autodelete.note(r)
            return r

        async def send_photo(self, *a: Any, **kw: Any) -> dict[str, Any]:
            await super().send_photo(*a, **kw)
            return self._r()

        async def send_message(self, *a: Any, **kw: Any) -> dict[str, Any]:
            await super().send_message(*a, **kw)
            return self._r()

    s = signals.settings(db)
    s.main_chat, s.publish_chat = "@testgroup", "@botchat"
    db.commit()
    autodelete._sent.clear()
    tg._launched.clear()
    bot = NotingBot()
    asyncio.run(engine.tick(db, live, bot, NOW, _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0})))
    assert [k for k, _ in bot.sent] == ["message", "photo", "photo"]
    assert asyncio.run(autodelete.run(db, bot, NOW))["queued"] == 0  # none of the three is ever deleted
    bot._r()  # any other bot message in the main chat is still tidied up
    assert asyncio.run(autodelete.run(db, bot, NOW))["queued"] == 1


def test_a_deleted_group_post_is_noticed_and_posted_again_while_open(db: Session, live: Any) -> None:
    from app.telegram.errors import TelegramRequestError

    class GoneBot(FakeBot):
        gone = False

        async def edit_caption(self, *a: Any, **kw: Any) -> None:
            if self.gone:
                raise TelegramRequestError("Telegram rejected editMessageCaption: Bad Request: message to edit not found")
            await super().edit_caption(*a, **kw)

    bot, reader = GoneBot(), _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0})
    tg._launched.clear()
    asyncio.run(engine.tick(db, live, bot, NOW, reader))
    q = db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily"))
    assert q.tg_message_id == 42 and len(bot.sent) == 3
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=5), reader))
    assert bot.edits == []  # no votes and checked recently: no edit
    bot.gone = True  # someone deletes the post
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=11), reader))  # the 10-minute check notices
    db.refresh(q)
    assert q.tg_message_id is None and len(bot.sent) == 3
    bot.gone = False
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=12), reader))
    db.refresh(q)
    assert q.tg_message_id == 42 and [k for k, _ in bot.sent[3:]] == ["photo", "photo"]  # posted again, no second announcement


def test_buttons_refuse_bots_outsiders_and_rapid_taps(db: Session, live: Any) -> None:
    bot = FakeBot()
    q = _daily(db)
    asyncio.run(tg.handle_callback(db, bot, live, _cq(f"pd:v:{q.id}:up", is_bot=True), NOW))
    assert bot.answers[-1][0] == "Bots can't take part."
    bot.member_status = "left"
    asyncio.run(tg.handle_callback(db, bot, live, _cq(f"pd:v:{q.id}:up", uid=556), NOW))
    assert "Join @testgroup" in bot.answers[-1][0]
    bot.member_status = "member"
    for _ in range(rules.TAPS_PER_MINUTE):
        asyncio.run(tg.handle_callback(db, bot, live, _cq("pd:r", uid=557), NOW))
    asyncio.run(tg.handle_callback(db, bot, live, _cq("pd:r", uid=557), NOW))
    assert bot.answers[-1][0].startswith("One moment")
    assert db.scalar(select(func.count()).select_from(PredVote)) == 0


def test_commands_are_quiet_in_the_group_and_reminders_are_opt_in(db: Session, live: Any) -> None:
    bot = FakeBot()
    q = _daily(db)

    async def run() -> None:
        assert await tg.handle_command(db, bot, live, -100, 600, "/stats@CryptoPriceChatBot", True, 9, "Una", NOW)
        assert await tg.handle_command(db, bot, live, 600, 600, "/remind on", False, None, "Una", NOW)
        assert not await tg.handle_command(db, bot, live, 600, 600, "/price BTC", False, None, "Una", NOW)
        assert not await tg.handle_command(db, bot, live, 600, 600, "/start pc_abc", False, None, "Una", NOW)  # Passport sign-in stays where it is

    asyncio.run(run())
    assert bot.sent[0][1]["buttons"] is None  # the group reply has no buttons (and deletes itself after a minute)
    tu = db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == 600))
    assert tu.reminders and tu.dm_ok
    assert asyncio.run(tg.remind(db, bot, q, service._aware(q.locks_at) - timedelta(minutes=31))) == 0  # 30 minutes before (owner, 2026-11-29)
    n = asyncio.run(tg.remind(db, bot, q, service._aware(q.locks_at) - timedelta(minutes=29)))
    assert n == 1 and "locks at 20:00 UTC" in bot.sent[-1][1]["text"] and "30 minutes left" in bot.sent[-1][1]["text"]
    assert asyncio.run(tg.remind(db, bot, q, service._aware(q.locks_at) - timedelta(minutes=10))) == 0  # once per call


def test_off_means_off(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "predictions_mode", "off")
    bot = FakeBot()
    assert asyncio.run(engine.tick(db, s, bot, NOW, _reader({}))) == {"mode": "off"}
    assert not asyncio.run(tg.handle_command(db, bot, s, 1, 1, "/predict", False))
    asyncio.run(tg.handle_callback(db, bot, s, _cq("pd:r"), NOW))
    assert bot.answers[-1][0] == "Predictions are paused right now."
    assert db.scalar(select(func.count()).select_from(PredQuestion)) == 0


def test_preview_answers_only_the_test_chat_and_preview_people(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "predictions_mode", "preview")
    monkeypatch.setattr(s, "predictions_preview_chat", "-1009")
    monkeypatch.setattr(s, "predictions_preview_members", "Owner")
    bot = FakeBot()
    q = _daily(db)

    def cq(uid: int, chat: int) -> dict[str, Any]:
        return {"id": "cb", "data": f"pd:v:{q.id}:up", "from": {"id": uid, "first_name": "T"}, "message": {"chat": {"id": chat, "type": "supergroup"}}}

    # the public group and strangers: nothing (commands fall through to the usual bot, buttons say not open)
    assert not asyncio.run(tg.handle_command(db, bot, s, -100777, 700, "/predict", True, 1, "Pub", NOW))
    assert not asyncio.run(tg.handle_command(db, bot, s, 700, 700, "/stats", False, None, "Pub", NOW))
    asyncio.run(tg.handle_callback(db, bot, s, cq(700, -100777), NOW))
    assert bot.answers[-1][0] == "Predictions aren't open yet."
    assert db.scalar(select(func.count()).select_from(PredVote)) == 0 and db.scalar(select(func.count()).select_from(PredTgUser)) == 0
    # the test chat: anyone there plays, and may then use the bot privately
    asyncio.run(tg.handle_callback(db, bot, s, cq(701, -1009), NOW))
    assert bot.answers[-1][0].startswith("Your call is Higher")
    assert asyncio.run(tg.handle_command(db, bot, s, 701, 701, "/stats", False, None, "Tess", NOW))
    # a linked Passport on the preview list, in a private chat
    m, _ = _member(db, "owner")
    members.link_identity(db, m, "telegram", "702", "owner_tg", "Own")
    db.commit()
    assert asyncio.run(tg.handle_command(db, bot, s, 702, 702, "/stats", False, None, "Own", NOW))


# --- the Passport API ------------------------------------------------------------------------------------------------------------------


def test_passport_api_flag_preview_and_one_shared_vote(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    m, token = _member(db, "fran")
    _, other_token = _member(db, "gus")
    q = service.make_daily("BTC", datetime.now(timezone.utc).date(), 60000.0)
    q.locks_at = datetime.now(timezone.utc) + timedelta(hours=2)
    db.add(q)
    db.commit()
    monkeypatch.setattr(s, "predictions_mode", "off")
    client.cookies.set("pc_session", token)
    assert client.get("/api/members/predictions").status_code == 404
    monkeypatch.setattr(s, "predictions_mode", "preview")
    monkeypatch.setattr(s, "predictions_preview_members", "Fran")
    body = client.get("/api/members/predictions").json()
    assert body["open"][0]["split"] is None and body["stats"]["calls"] == 0 and "never counts towards the Price Chat rank" in body["rules"]["xp"]
    r = client.post(f"/api/members/predictions/{q.id}/vote", json={"option": "up"})
    assert r.status_code == 200 and r.json()["question"]["my_call"] == "up"
    members.link_identity(db, m, "telegram", "888", None, None)
    db.commit()
    bot = FakeBot()
    asyncio.run(tg.handle_callback(db, bot, s, _cq(f"pd:v:{q.id}:down", uid=888), datetime.now(timezone.utc)))
    assert db.scalar(select(func.count()).select_from(PredVote)) == 1  # Telegram and the Passport share one vote
    assert db.scalar(select(PredVote.option)) == "down"
    assert client.get("/api/members/predictions/card.png").headers["content-type"] == "image/png"
    client.cookies.set("pc_session", other_token)
    assert client.get("/api/members/predictions").status_code == 404  # preview: only the listed members



# --- 2026-11-29: the pin, the edit errors, participants -------------------------------------------------------------------------------


class SeqBot(FakeBot):
    """Each post gets its own message id (the daily and the weekly call are different messages)."""

    mid = 40

    async def send_photo(self, *a: Any, **kw: Any) -> dict[str, Any]:
        await super().send_photo(*a, **kw)
        SeqBot.mid += 1
        return {"message_id": SeqBot.mid}


def _open_tick(db: Session, live: Any, bot: Any) -> tuple[PredQuestion, PredQuestion, settle.Reader]:
    reader = _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0})
    tg._launched.clear()
    asyncio.run(engine.tick(db, live, bot, NOW, reader))
    daily = db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily"))
    weekly = db.scalar(select(PredQuestion).where(PredQuestion.kind == "weekly"))
    return daily, weekly, reader


def test_the_open_daily_call_is_pinned_silently_once_and_only_it_is_unpinned_at_the_lock(db: Session, live: Any) -> None:
    bot = SeqBot()
    daily, weekly, reader = _open_tick(db, live, bot)
    assert bot.pins == [("@testgroup", daily.tg_message_id, True)]  # the daily only, no notification
    assert weekly.tg_message_id not in [m for _, m, _ in bot.pins]
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=1), reader))
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=30), reader))
    assert len(bot.pins) == 1  # once
    assert bot.unpins == []
    assert tg.pinned_message_ids(db) == {("@testgroup", daily.tg_message_id)}
    asyncio.run(engine.tick(db, live, bot, service._aware(daily.locks_at), reader))
    db.refresh(daily)
    assert daily.status == "locked" and bot.unpins == [("@testgroup", daily.tg_message_id)]  # that message only: other pins stay
    asyncio.run(engine.tick(db, live, bot, service._aware(daily.locks_at) + timedelta(minutes=1), reader))
    assert len(bot.unpins) == 1 and tg.pinned_message_ids(db) == set()


def test_a_refused_pin_is_logged_and_retried_in_10_minutes_and_a_failed_unpin_on_the_next_tick(db: Session, live: Any) -> None:
    from app.telegram.errors import TelegramRequestError

    class NoRight(SeqBot):
        refuse = True
        refuse_unpin = False

        async def pin_message(self, chat: Any, mid: int, silent: bool = True) -> None:
            if self.refuse:
                raise TelegramRequestError("Telegram rejected pinChatMessage: Bad Request: not enough rights to manage pinned messages")
            await super().pin_message(chat, mid, silent)

        async def unpin_message(self, chat: Any, mid: int) -> None:
            if self.refuse_unpin:
                raise TelegramRequestError("Telegram rejected unpinChatMessage: Bad Request: not enough rights")
            await super().unpin_message(chat, mid)

    bot = NoRight()
    daily, _, reader = _open_tick(db, live, bot)  # no exception: the call is posted anyway
    assert daily.tg_message_id and bot.pins == [] and "not enough rights" in daily.evidence["pin"]["error"]
    bot.refuse = False
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=5), reader))
    assert bot.pins == []  # not every tick
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=11), reader))
    assert len(bot.pins) == 1
    bot.refuse_unpin = True
    asyncio.run(engine.tick(db, live, bot, service._aware(daily.locks_at), reader))
    assert bot.unpins == [] and tg.pinned_message_ids(db) == {("@testgroup", daily.tg_message_id)}
    bot.refuse_unpin = False
    asyncio.run(engine.tick(db, live, bot, service._aware(daily.locks_at) + timedelta(minutes=1), reader))
    assert bot.unpins == [("@testgroup", daily.tg_message_id)]  # the leftover pin is cleared


def test_message_is_not_modified_is_not_a_failure_and_live_counts_update(db: Session, live: Any, caplog: Any) -> None:
    import logging

    from app.telegram.errors import TelegramRequestError

    class RealishBot(SeqBot):
        """Telegram refuses an edit that changes nothing, like the real API."""

        def __init__(self) -> None:
            super().__init__()
            self.shown: dict[int, str] = {}
            self.fail_next = False

        async def send_photo(self, chat: Any, png: bytes, caption: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
            r = await super().send_photo(chat, png, caption, buttons, **kw)
            self.shown[r["message_id"]] = caption
            return r

        async def edit_caption(self, chat: Any, mid: int, caption: str, buttons: Any = None, **kw: Any) -> None:
            if self.fail_next:
                self.fail_next = False
                raise TelegramRequestError("Telegram rejected editMessageCaption: Bad Request: can't parse entities")
            if self.shown.get(mid) == caption:
                raise TelegramRequestError("Telegram rejected editMessageCaption: Bad Request: message is not modified: specified new "
                                           "message content and reply markup are exactly the same")
            self.shown[mid] = caption
            await super().edit_caption(chat, mid, caption, buttons, **kw)

    bot = RealishBot()
    daily, _, reader = _open_tick(db, live, bot)
    caplog.set_level(logging.INFO, logger="app.predictions.telegram")
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=11), reader))  # the 10-minute check with no new votes
    db.refresh(daily)
    assert daily.tg_message_id is not None  # the post is known to exist
    assert not [r for r in caplog.records if "edit" in r.getMessage() and ("skipped" in r.getMessage() or "failed" in r.getMessage())]
    for uid in (601, 602):  # two votes: the next tick shows them
        asyncio.run(tg.handle_callback(db, bot, live, _cq(f"pd:v:{daily.id}:up", uid=uid), NOW + timedelta(minutes=12)))
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=13), reader))
    assert "<b>2</b> players" in bot.shown[daily.tg_message_id]
    asyncio.run(tg.handle_callback(db, bot, live, _cq(f"pd:v:{daily.id}:down", uid=603), NOW + timedelta(minutes=13)))
    bot.fail_next = True  # a real refusal: the count isn't marked as shown, so it's tried again
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=14), reader))
    db.refresh(daily)
    assert daily.tg_shown == 2 and any("failed" in r.getMessage() for r in caplog.records)
    asyncio.run(engine.tick(db, live, bot, NOW + timedelta(minutes=15), reader))
    db.refresh(daily)
    assert daily.tg_shown == 3 and "<b>3</b> players" in bot.shown[daily.tg_message_id]


def test_yesterdays_accuracy_carries_the_number_of_players(db: Session, live: Any) -> None:
    q = _daily(db)
    q.status, q.outcome, q.settle_price = "settled", "down", 59000.0
    db.commit()
    assert tg.result_line(db, q).endswith("No calls.")
    db.add(PredVote(question_id=q.id, voter_key="tg:1", option="down", tg_user_id=1, via="telegram", voted_at=NOW))
    db.commit()
    assert "1 of 1 player called it (100%)." in tg.result_line(db, q)
    for i, opt in ((2, "up"), (3, "down"), (4, "up")):
        db.add(PredVote(question_id=q.id, voter_key=f"tg:{i}", option=opt, tg_user_id=i, via="telegram", voted_at=NOW))
    db.commit()
    assert "2 of 4 players called it (50%)." in tg.result_line(db, q)


def test_the_pinned_service_line_of_our_call_is_deleted_and_other_pin_lines_stay(db: Session, live: Any) -> None:
    from types import SimpleNamespace

    from app.telegram.ingestion import TelegramIngestor

    bot = SeqBot()
    daily, _, _ = _open_tick(db, live, bot)
    stub = SimpleNamespace(db=db, client=bot, _pin_lines=[(-100123, 900, "testgroup", int(daily.tg_message_id)),  # our call's line
                                                          (-100123, 901, "testgroup", 12345)])                     # someone else's pin
    asyncio.run(TelegramIngestor._predictions_pin_lines(stub))  # type: ignore[arg-type]
    assert bot.deleted == [(-100123, 900)]


def test_admin_analytics_players_returning_assets_platforms_conversions_retention(db: Session, live: Any) -> None:
    from app.models.members import LinkedIdentity
    from app.predictions import analytics

    q1 = _daily(db, DAY - timedelta(days=2))
    q2 = _daily(db, DAY - timedelta(days=1))
    q3 = _daily(db, DAY)

    def vote(q: PredQuestion, key: str, via: str, at: datetime, tg: int | None = None, member: int | None = None, status: str = "counted") -> None:
        db.add(PredVote(question_id=q.id, voter_key=key, via=via, voted_at=at, tg_user_id=tg, member_id=member, option="up", status=status))

    d0 = NOW - timedelta(days=2)
    vote(q1, "tg:1", "telegram", d0, tg=1)
    vote(q1, "tg:2", "telegram", d0, tg=2)
    vote(q1, "web:x", "web", d0)
    vote(q2, "tg:1", "telegram", d0 + timedelta(days=1), tg=1)             # player 1 returns on day 1
    vote(q3, "tg:2", "telegram", NOW, tg=2)                                 # player 2 returns on day 2
    vote(q3, "tg:3", "telegram", NOW, tg=3)                                 # player 3 is new today
    vote(q3, "dup:9", "telegram", NOW, tg=1, status="duplicate")            # never counted
    db.add(PredTgUser(tg_user_id=2, first_name="Two", note="linked:77"))
    db.commit()
    db.add(LinkedIdentity(member_id=_member(db, "linked2")[0].id, platform="telegram", platform_user_id="2", verified_at=NOW - timedelta(hours=1)))
    db.commit()
    a = analytics.compute(db, NOW, days=7)
    today, yday, first = a["daily"][-1], a["daily"][-2], a["daily"][-3]
    assert (first["players"], first["new"], first["returning"]) == (3, 3, 0)
    assert (yday["players"], yday["new"], yday["returning"]) == (1, 0, 1)
    assert (today["players"], today["new"], today["returning"], today["votes"]) == (2, 1, 1, 2)  # the duplicate isn't counted
    assert a["totals"]["players"] == 4 and a["totals"]["returning_players"] == 2
    assert {r["platform"]: r["players"] for r in a["by_platform"]} == {"telegram": 3, "web": 1}
    assert a["by_asset"][0]["asset"] == "BTC" and a["by_asset"][0]["votes"] == 6
    c = a["conversions"]
    assert (c["telegram_players"], c["linked"], c["rate"]) == (3, 1, 0.3333) and c["daily"][-1]["linked"] == 1
    coh = {r["cohort"]: r for r in a["retention"]}
    r0 = coh[(DAY - timedelta(days=2)).isoformat()]
    assert r0["size"] == 3 and r0["d1"] == 0.3333 and r0["week"] is None and r0["week_partial"] == 0.6667
    assert coh[DAY.isoformat()]["d1"] is None  # not due yet
