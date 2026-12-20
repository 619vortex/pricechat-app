"""Predictions retention (owner, 2026-12-01): the Sunday board's best predictors, streaks and climbers; personal bests and
achievements; weekly accuracy and ranking in My Stats; 1-, 7- and 30-day retention. Display only: no XP is written or changed."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.members import ReputationEvent
from app.models.predictions import PredTgUser, PredVote
from app.predictions import analytics, community, progress, rules, service
from app.predictions import telegram as tg
from tests.test_predictions import NOW, live  # noqa: F401 - live is a fixture
from tests.test_predictions_community import Bot

SUN = datetime(2026, 12, 6, 12, 0, tzinfo=NOW.tzinfo)  # Sunday of the week starting Mon 30 Nov


def _day(db: Session, d: date, votes: dict[int, str], outcome: str = "up") -> None:
    q = service.make_daily("BTC", d, 60000.0)
    q.status, q.outcome, q.settle_price = "settled", outcome, 61000.0 if outcome == "up" else 59000.0
    q.settles_at = service._aware(q.settles_at)
    db.add(q)
    db.commit()
    for uid, opt in votes.items():
        db.add(PredVote(question_id=q.id, voter_key=f"tg:{uid}", tg_user_id=uid, via="telegram", option=opt,
                        voted_at=datetime.combine(d, datetime.min.time(), tzinfo=NOW.tzinfo) + timedelta(hours=14), status="counted"))
    db.commit()


def _two_weeks(db: Session) -> None:
    db.add_all([PredTgUser(tg_user_id=1, username="ann", first_name="Ann"), PredTgUser(tg_user_id=2, username="bob", first_name="Bob"),
                PredTgUser(tg_user_id=3, username="cat", first_name="Cat")])
    last = date(2026, 11, 23)  # last week: ann top, bob middle, cat bottom
    for k in range(7):
        _day(db, last + timedelta(days=k), {1: "up", 2: "up" if k < 4 else "down", 3: "up" if k < 2 else "down"})
    this = date(2026, 11, 30)  # this week (Mon-Sat): cat all right, ann middle, bob wrong
    for k in range(6):
        _day(db, this + timedelta(days=k), {1: "up" if k < 3 else "down", 2: "down", 3: "up"})


def test_sunday_board_shows_top_accuracy_streaks_and_climbers(db: Session, live: Any) -> None:
    _two_weeks(db)
    h = progress.weekly_highlights(db, SUN)
    assert [r["tg_user_id"] for r in h["rows"][:3]] == [3, 1, 2]
    assert h["best_accuracy"][0]["tg_user_id"] == 3
    assert [(n, r["tg_user_id"], was) for n, r, was in h["climbers"]] == [(2, 3, 3)]  # cat #3 -> #1
    assert h["streaks"][0][0] == 6 and h["streaks"][0][1]["tg_user_id"] == 3
    bot = Bot()
    db.add(service.make_daily("BTC", SUN.date(), 61000.0))
    db.commit()
    assert asyncio.run(community.weekly_board(db, bot, live, SUN))
    text = bot.group_texts()[0]
    assert "🥇 @cat · 75 pts · 6/6" in text  # 6 right x 10 + the existing against-the-crowd bonus (rules.POINTS) and "📈 Climbers: @cat #3 → #1" in text and "🔥 Longest streaks: @cat 6 in a row" in text


def test_my_stats_popup_has_weekly_accuracy_and_rank_within_200_characters(db: Session, live: Any) -> None:
    _two_weeks(db)
    text = tg.my_stats_popup(db, live, service.Voter(tg_user_id=1), SUN)
    assert len(text) <= 200 and "this week 3/6 right (50%)" in text and "#2 of 3" in text and "/stats" in text


def test_private_stats_show_personal_bests_and_achievements(db: Session, live: Any) -> None:
    _two_weeks(db)
    body = tg.full_stats(db, live, service.Voter(tg_user_id=3), SUN, "Cat's")
    assert "This week: 6/6 right (100%) · #1 of 3" in body
    assert "Personal bests: streak 6 · best week 75 pts (6 of 6, w/c 30 Nov) · best finish #3 of 3 (w/c 23 Nov)" in body
    assert "First Call ✓" in body and "Hat-trick ✓" in body and "Sharp Caller ✓" in body and "Next: " in body
    sent = []

    class Dm:
        async def send_message(self, chat: Any, text: str, **kw: Any) -> dict[str, Any]:
            sent.append(text)
            return {"message_id": 1}

    assert asyncio.run(tg.handle_command(db, Dm(), live, 3, 3, "/stats", group=False, author="Cat", now=SUN))
    assert "Personal bests" in sent[0]


def test_achievements_for_a_telegram_player_without_writing_any_xp(db: Session, live: Any) -> None:
    _two_weeks(db)
    before = db.scalar(select(func.count()).select_from(ReputationEvent))
    got = [a["key"] for a in progress.achievements(db, "tg:1")]
    assert got[0] == "pred_first_call" and {"pred_hat_trick", "pred_sharp_kiwi", "pred_perfect_week"} <= set(got)  # 7 of 7 last week
    assert db.scalar(select(func.count()).select_from(ReputationEvent)) == before  # display only


def test_one_seven_and_thirty_day_retention(db: Session) -> None:
    d0 = date(2026, 10, 1)
    for k in range(40):
        _day(db, d0 + timedelta(days=k), {})
    from app.models.predictions import PredQuestion

    qs = {q.settle_day: q for q in db.scalars(select(PredQuestion))}
    def vote(uid: int, d: date) -> None:
        db.add(PredVote(question_id=qs[d].id, voter_key=f"tg:{uid}", tg_user_id=uid, via="telegram", option="up",
                        voted_at=datetime.combine(d, datetime.min.time(), tzinfo=NOW.tzinfo), status="counted"))
    for uid in (1, 2, 3, 4):  # all four start on 1 Oct
        vote(uid, d0)
    vote(1, d0 + timedelta(days=1))   # back the next day
    vote(2, d0 + timedelta(days=6))   # back within 7 days
    vote(3, d0 + timedelta(days=25))  # back within 30 days
    db.commit()
    out = analytics.compute(db, datetime(2026, 11, 9, 12, tzinfo=NOW.tzinfo), days=60)
    s = out["retention_summary"]
    assert (s["d1"], s["d7"], s["d30"]) == (0.25, 0.5, 0.75)
    first = next(r for r in out["retention"] if r["cohort"] == "2026-10-01")
    assert first["d1"] == 0.25 and first["d7"] == 0.5 and first["d30"] == 0.75 and "_counts" not in first
