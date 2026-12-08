"""Predictions as a Telegram community game (2026-11-29): entries announced once and combined, privacy (anonymous / website never named),
the live player list, milestones once, the 30-minute reminder once, the split at the lock once, results with winners / XP / streaks,
the weekly board with anonymous players masked, the new commands. Mocked Telegram, in-memory database."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.predictions import PredQuestion, PredTgUser, PredVote
from app.predictions import community, engine, service
from app.predictions import telegram as tg
from tests.test_predictions import DAY, NOW, FakeBot, _cq, _reader, live  # noqa: F401 - live is a fixture

pytest_plugins: list[str] = []


class Bot(FakeBot):
    def __init__(self) -> None:
        super().__init__()
        self.mid = 40

    async def send_photo(self, *a: Any, **kw: Any) -> dict[str, Any]:
        await super().send_photo(*a, **kw)
        self.mid += 1
        return {"message_id": self.mid}

    async def send_message(self, chat: Any, text: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
        await super().send_message(chat, text, buttons, **kw)
        self.mid += 1
        return {"message_id": self.mid}

    def group_texts(self) -> list[str]:
        return [x["text"] for k, x in self.sent if k == "message" and x["chat"] == "@testgroup"]


READER = _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0})


def _open(db: Session, live: Any) -> tuple[Bot, PredQuestion]:
    bot = Bot()
    tg._launched.add("@testgroup")  # no launch announcement in these tests
    asyncio.run(engine.tick(db, live, bot, NOW, READER))
    bot.sent.clear()
    return bot, db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily"))


def _vote(db: Session, bot: Bot, live: Any, q: PredQuestion, uid: int, option: str, at: datetime, username: str | None = None) -> None:
    frm = {"first_name": f"P{uid}"}
    if username:
        frm["username"] = username
    asyncio.run(tg.handle_callback(db, bot, live, _cq(f"pd:v:{q.id}:{option}", uid=uid, **frm), at))


def test_entries_are_announced_once_combined_and_never_for_a_change_or_an_anonymous_player(db: Session, live: Any) -> None:
    bot, q = _open(db, live)
    t = NOW + timedelta(minutes=5)
    _vote(db, bot, live, q, 501, "up", t, "alice")
    _vote(db, bot, live, q, 502, "down", t, "bob")
    asyncio.run(tg.handle_callback(db, bot, live, _cq("pd:anon", uid=503, first_name="Shy"), t))  # 🕶 before entering
    _vote(db, bot, live, q, 503, "up", t)
    asyncio.run(community.announce_entries(db, bot, live, t))
    texts = bot.group_texts()
    assert len(texts) == 1 and "@alice and @bob have entered today's Bitcoin prediction!" in texts[0]
    assert "Shy" not in texts[0] and "Higher" not in texts[0] and "Lower" not in texts[0]  # no anonymous name, no choice
    _vote(db, bot, live, q, 501, "down", t + timedelta(minutes=1), "alice")  # a change: never announced
    asyncio.run(community.announce_entries(db, bot, live, t + timedelta(minutes=10)))
    assert len(bot.group_texts()) == 1
    _vote(db, bot, live, q, 504, "up", t + timedelta(minutes=1), "carol")
    asyncio.run(community.announce_entries(db, bot, live, t + timedelta(minutes=2)))  # inside the 3-minute gap: waits
    assert len(bot.group_texts()) == 1
    asyncio.run(community.announce_entries(db, bot, live, t + timedelta(minutes=4)))
    assert len(bot.group_texts()) == 2 and "@carol has entered" in bot.group_texts()[-1]
    asyncio.run(community.announce_entries(db, bot, live, t + timedelta(minutes=30)))  # nothing new: nothing sent
    assert len(bot.group_texts()) == 2
    line = community.players_line(db, [q])
    assert "<b>4</b> players: @alice, @bob, @carol" in line and "1 anonymous" in line and "Shy" not in line


def test_the_post_shows_players_and_the_privacy_note_and_a_website_vote_is_never_named(db: Session, live: Any) -> None:
    bot, q = _open(db, live)
    _vote(db, bot, live, q, 501, "up", NOW + timedelta(minutes=1), "alice")
    db.add(PredVote(question_id=q.id, voter_key="m:999", member_id=None, via="web", option="down", voted_at=NOW, status="counted"))
    db.commit()
    cap = tg.caption(db, q, NOW + timedelta(minutes=2))
    assert "<b>2</b> players: @alice · 1 anonymous" in cap and "Entering shows your name here (never your call)" in cap
    assert any(b["callback_data"] == "pd:anon" for row in tg.vote_buttons(q) for b in row if "callback_data" in b)
    asyncio.run(tg.handle_callback(db, bot, live, _cq("pd:anon", uid=501, first_name="A", username="alice"), NOW))
    assert "@alice" not in community.players_line(db, [q])  # switched to anonymous after entering: hidden from now on
    assert db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == 501)).anonymous


def test_milestones_go_out_once(db: Session, live: Any) -> None:
    bot, q = _open(db, live)
    t = NOW + timedelta(minutes=1)
    for uid in range(600, 610):
        _vote(db, bot, live, q, uid, "up", t, f"u{uid}")
    asyncio.run(community.announce_entries(db, bot, live, t))
    assert sum("🔥 <b>10 players</b>" in x for x in bot.group_texts()) == 1
    asyncio.run(community.announce_entries(db, bot, live, t + timedelta(minutes=10)))
    assert sum("10 players" in x for x in bot.group_texts()) == 1


def test_reminder_30_minutes_before_lock_once_and_the_split_at_the_lock_once(db: Session, live: Any) -> None:
    bot, q = _open(db, live)
    for uid, opt in ((701, "up"), (702, "up"), (703, "down")):
        _vote(db, bot, live, q, uid, opt, NOW + timedelta(minutes=1), f"v{uid}")
    lock = service._aware(q.locks_at)
    asyncio.run(community.remind_group(db, bot, live, lock - timedelta(minutes=31)))
    assert not any("30 minutes left" in x for x in bot.group_texts())
    asyncio.run(community.remind_group(db, bot, live, lock - timedelta(minutes=29)))
    asyncio.run(community.remind_group(db, bot, live, lock - timedelta(minutes=10)))
    rem = [x for x in bot.group_texts() if "30 minutes left" in x]
    assert len(rem) == 1 and "3 players in" in rem[0]
    asyncio.run(engine.tick(db, live, bot, lock, READER))
    asyncio.run(engine.tick(db, live, bot, lock + timedelta(minutes=1), READER))
    # owner, 2026-12-01: no separate lock notice (the pinned post shows the split at the lock)
    assert [x for x in bot.group_texts() if "locked" in x] == []


def test_results_name_public_winners_with_xp_and_streaks_once_and_kept(db: Session, live: Any) -> None:
    bot, q = _open(db, live)
    _vote(db, bot, live, q, 801, "up", NOW + timedelta(minutes=1), "winner")
    _vote(db, bot, live, q, 802, "down", NOW + timedelta(minutes=1), "loser")
    asyncio.run(tg.handle_callback(db, bot, live, _cq("pd:anon", uid=803, first_name="Hidden"), NOW))
    _vote(db, bot, live, q, 803, "up", NOW + timedelta(minutes=1))
    # @winner was right the two days before too: a 3-day streak today
    for k in (1, 2):
        old = PredQuestion(**{**{c.name: getattr(q, c.name) for c in PredQuestion.__table__.columns if c.name not in ("id",)},
                              "slot": f"daily:BTC:old{k}", "settle_day": DAY - timedelta(days=k), "status": "settled", "outcome": "up",
                              "settles_at": service._aware(q.settles_at) - timedelta(days=k), "tg_message_id": None, "evidence": {}})
        db.add(old)
        db.commit()
        db.add(PredVote(question_id=old.id, voter_key="tg:801", tg_user_id=801, via="telegram", option="up", voted_at=NOW - timedelta(days=k),
                        status="counted"))
        db.commit()
    asyncio.run(engine.tick(db, live, bot, service._aware(q.settles_at) + timedelta(minutes=3), READER))
    asyncio.run(engine.tick(db, live, bot, service._aware(q.settles_at) + timedelta(minutes=14), READER))
    asyncio.run(engine.tick(db, live, bot, service._aware(q.settles_at) + timedelta(minutes=20), READER))
    res = [x for x in bot.group_texts() if "🏆" in x]
    assert len(res) == 1
    # owner, 2026-12-01: one consolidated results message: outcomes, calls right, everyone who got it all right, winning streaks
    assert "🏆 All right: @winner +1 more" in res[0] and "Hidden" not in res[0] and "@loser" not in res[0]
    assert "🏅 New: @winner Hat-trick" in res[0]  # an achievement first earned on this call (First Call stays out of the group)
    assert "🔥 Streaks: @winner 3 in a row" in res[0] and "2 of 3 calls right" in res[0] and res[0].startswith("🏁 <b>Results")


def test_weekly_board_sunday_noon_once_with_anonymous_masked(db: Session, live: Any) -> None:
    """Owner, 2026-12-01: the weekly board moved to Sunday 12:00 UTC (the week so far: Monday to Saturday settled)."""
    bot = Bot()
    for k in range(5):  # Mon 30 Nov .. Fri 4 Dec
        q = service.make_daily("BTC", DAY + timedelta(days=k), 60000.0)
        q.status, q.outcome, q.settle_price = "settled", "up", 61000.0
        q.settles_at = service._aware(q.settles_at)
        db.add(q)
        db.commit()
        for uid, opt in ((901, "up"), (902, "up")):
            db.add(PredVote(question_id=q.id, voter_key=f"tg:{uid}", tg_user_id=uid, via="telegram", option=opt, voted_at=NOW + timedelta(days=k),
                            status="counted"))
        db.commit()
    db.add_all([PredTgUser(tg_user_id=901, username="top", first_name="Top"), PredTgUser(tg_user_id=902, username="secret", first_name="S", anonymous=True)])
    anchor = service.make_daily("BTC", DAY + timedelta(days=6), 61000.0)
    db.add(anchor)
    db.commit()
    asyncio.run(community.weekly_board(db, bot, live, datetime(2026, 11, 30, 12, 0, tzinfo=NOW.tzinfo)))  # Monday: no longer
    asyncio.run(community.weekly_board(db, bot, live, datetime(2026, 12, 6, 11, 59, tzinfo=NOW.tzinfo)))
    assert bot.group_texts() == []
    asyncio.run(community.weekly_board(db, bot, live, datetime(2026, 12, 6, 12, 0, tzinfo=NOW.tzinfo)))
    asyncio.run(community.weekly_board(db, bot, live, datetime(2026, 12, 6, 15, 0, tzinfo=NOW.tzinfo)))
    texts = bot.group_texts()
    assert len(texts) == 1 and "Week 49 leaderboard" in texts[0] and "@top" in texts[0] and "Anonymous" in texts[0] and "secret" not in texts[0]
    assert "🔥 Longest streaks: @top 5 in a row" in texts[0] and "🎯 Most accurate: " in texts[0]


def test_new_commands(db: Session, live: Any) -> None:
    bot, q = _open(db, live)
    _vote(db, bot, live, q, 950, "up", NOW + timedelta(minutes=1), "cmd")
    for cmd, want in (("/players", "player: @cmd"), ("/streak", "streak"), ("/score", "score"), ("/results", "No call has settled yet"),
                      ("/anonymous", "You're anonymous")):
        assert asyncio.run(tg.handle_command(db, bot, live, 950, 950, cmd, False, None, "Cmd", NOW + timedelta(minutes=2)))
        assert want in bot.sent[-1][1]["text"], (cmd, bot.sent[-1][1]["text"])
    assert "@cmd" not in community.players_line(db, [q])  # /anonymous took effect
