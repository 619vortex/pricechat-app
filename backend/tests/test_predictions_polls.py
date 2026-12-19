"""Native Telegram polls for Predictions (2026-11-29): one non-anonymous poll per call with results hidden until it closes, votes /
changes / retractions from poll_answer updates into the one vote per person and call (shared with the website and a Passport), pinned
while open, closed and unpinned at the lock, announcements and results from the same votes, preview polls only in the preview chat.
Mocked Telegram, in-memory database."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.predictions import PredQuestion, PredVote
from app.predictions import community, engine, polls, service
from app.predictions import telegram as tg
from tests.test_predictions import DAY, NOW, FakeBot, _member, _reader, live  # noqa: F401 - live is a fixture

READER = _reader({DAY - timedelta(days=1): 60000.0, DAY: 61000.0})


class PollBot(FakeBot):
    def __init__(self) -> None:
        super().__init__()
        self.mid = 300
        self.polls: list[dict[str, Any]] = []
        self.stopped: list[tuple[Any, int]] = []

    async def send_poll(self, chat: Any, question: str, options: list[str], **kw: Any) -> dict[str, Any]:
        self.mid += 1
        self.polls.append({"chat": chat, "question": question, "options": options, "mid": self.mid, **kw})
        return {"message_id": self.mid, "poll": {"id": f"P{self.mid}"}}

    async def stop_poll(self, chat: Any, mid: int) -> dict[str, Any]:
        self.stopped.append((chat, mid))
        return {}

    async def send_message(self, chat: Any, text: str, buttons: Any = None, **kw: Any) -> dict[str, Any]:
        await super().send_message(chat, text, buttons, **kw)
        self.mid += 1
        return {"message_id": self.mid}

    def group_texts(self) -> list[str]:
        return [x["text"] for k, x in self.sent if k == "message" and x["chat"] == "@testgroup"]


@pytest.fixture
def polls_live(live: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(live, "predictions_tg_polls", "live", raising=False)
    tg._launched.add("@testgroup")
    return live


def _answer(db: Session, bot: PollBot, s: Any, q: PredQuestion, uid: int, ids: list[int], at: Any, username: str | None = None) -> str:
    user = {"id": uid, "first_name": f"P{uid}", **({"username": username} if username else {})}
    return asyncio.run(polls.handle_answer(db, bot, s, {"poll_id": polls.state(q)["id"], "user": user, "option_ids": ids}, at))


def _open(db: Session, s: Any) -> tuple[PollBot, PredQuestion]:
    bot = PollBot()
    asyncio.run(engine.tick(db, s, bot, NOW, READER))
    return bot, db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily"))


def test_the_send_poll_request_is_non_anonymous_hidden_until_close_and_carries_the_card() -> None:
    from app.telegram.client import TelegramBotClient

    calls: list[tuple[str, dict[str, Any], Any]] = []

    class C(TelegramBotClient):
        def __init__(self) -> None:  # no network
            pass

        async def _call(self, method: str, params: dict[str, Any] | None = None, read_timeout: float | None = None, files: Any = None) -> Any:
            calls.append((method, params or {}, files))
            return {"message_id": 7, "poll": {"id": "x"}}

    asyncio.run(C().send_poll("@g", "🎯 Bitcoin: higher or lower?", ["▲ Higher", "▼ Lower"], description="d", media_png=b"\x89PNG..",
                              close_date=1764446400))
    method, p, files = calls[0]
    assert method == "sendPoll" and p["is_anonymous"] == "false" and p["hide_results_until_closes"] == "true"
    assert p["allows_revoting"] == "true" and p["close_date"] == "1764446400" and json.loads(p["options"]) == [{"text": "▲ Higher"}, {"text": "▼ Lower"}]
    assert json.loads(p["media"]) == {"type": "photo", "media": "attach://card"} and "card" in files
    from app.telegram import client as tc
    assert "poll_answer" in tc.ALLOWED_UPDATES


def test_live_polls_replace_the_button_post_pin_close_and_unpin(db: Session, polls_live: Any) -> None:
    bot, q = _open(db, polls_live)
    daily = next(p for p in bot.polls if "higher or lower" in p["question"])
    assert daily["chat"] == "@testgroup" and daily["options"] == ["▲ Higher", "▼ Lower"] and daily["media_png"][:4] == b"\x89PNG"
    assert daily["close_date"] == int(service._aware(q.locks_at).timestamp())
    assert "everyone's call is visible" in daily["description"] and "hidden until" in daily["description"]
    assert not any(k == "photo" for k, _ in bot.sent)  # no button post
    assert q.tg_message_id == daily["mid"] and ("@testgroup", daily["mid"], True) in bot.pins
    assert not any(b.get("callback_data") == "pd:anon" for row in daily["buttons"] for b in row)  # no anonymous option
    asyncio.run(engine.tick(db, polls_live, bot, NOW + timedelta(minutes=30), READER))
    assert bot.edits == []  # a poll is never edited
    asyncio.run(engine.tick(db, polls_live, bot, service._aware(q.locks_at), READER))
    assert ("@testgroup", daily["mid"]) in bot.stopped and ("@testgroup", daily["mid"]) in bot.unpins
    asyncio.run(engine.tick(db, polls_live, bot, service._aware(q.locks_at) + timedelta(minutes=1), READER))
    assert bot.stopped.count(("@testgroup", daily["mid"])) == 1


def test_poll_answers_vote_change_withdraw_and_come_back_as_one_vote(db: Session, polls_live: Any) -> None:
    bot, q = _open(db, polls_live)
    t = NOW + timedelta(minutes=5)
    assert _answer(db, bot, polls_live, q, 501, [0], t, "alice") == "vote"
    assert _answer(db, bot, polls_live, q, 501, [1], t) == "changed"
    assert service.tallies(db, q) == {"up": 0, "down": 1}
    assert _answer(db, bot, polls_live, q, 501, [], t) == "withdrawn"
    assert service.tallies(db, q) == {"up": 0, "down": 0}
    assert _answer(db, bot, polls_live, q, 501, [0], t) == "changed"  # back in
    assert service.tallies(db, q) == {"up": 1, "down": 0}
    assert db.scalar(select(func.count()).select_from(PredVote).where(PredVote.question_id == q.id)) == 1  # never a duplicate
    assert asyncio.run(polls.handle_answer(db, bot, polls_live, {"poll_id": "nope", "user": {"id": 9}, "option_ids": [0]}, t)) == "ignored:unknown poll"
    assert asyncio.run(polls.handle_answer(db, bot, polls_live, {"poll_id": polls.state(q)["id"], "user": {"id": 9, "is_bot": True},
                                                                 "option_ids": [0]}, t)) == "ignored:no user"
    bot.member_status = "left"  # a forwarded poll answered by someone outside the group
    assert _answer(db, bot, polls_live, q, 777, [0], t) == "ignored:not in group"
    late = service._aware(q.locks_at) + timedelta(seconds=1)
    assert _answer(db, bot, polls_live, q, 501, [], late) in ("ignored:nothing to withdraw", "ignored:unknown poll")  # no change after the lock


def test_a_linked_passport_shares_one_vote_between_the_website_and_the_poll(db: Session, polls_live: Any) -> None:
    from app.models.members import LinkedIdentity

    bot, q = _open(db, polls_live)
    m, _ = _member(db, "linked")
    db.add(LinkedIdentity(member_id=m.id, platform="telegram", platform_user_id="888", verified_at=NOW))
    db.commit()
    service.vote(db, q, service.Voter(member=m, tg_user_id=None), "up", "web", NOW + timedelta(minutes=1))
    assert _answer(db, bot, polls_live, q, 888, [1], NOW + timedelta(minutes=2), "linked") == "changed"
    rows = list(db.scalars(select(PredVote).where(PredVote.question_id == q.id)))
    assert len(rows) == 1 and rows[0].member_id == m.id and rows[0].option == "down" and rows[0].via == "telegram"


def test_entries_and_results_come_from_poll_votes_and_a_withdrawn_entry_is_never_announced(db: Session, polls_live: Any) -> None:
    bot, q = _open(db, polls_live)
    t = NOW + timedelta(minutes=5)
    _answer(db, bot, polls_live, q, 601, [0], t, "ann")
    _answer(db, bot, polls_live, q, 602, [1], t, "ben")
    _answer(db, bot, polls_live, q, 603, [0], t, "gone")
    _answer(db, bot, polls_live, q, 603, [], t)  # withdrew before the announcement
    asyncio.run(community.announce_entries(db, bot, polls_live, t + timedelta(minutes=1)))
    texts = bot.group_texts()
    assert len(texts) == 1 and "@ann and @ben have entered" in texts[0] and "gone" not in texts[0]
    asyncio.run(engine.tick(db, polls_live, bot, service._aware(q.settles_at) + timedelta(minutes=3), READER))
    asyncio.run(engine.tick(db, polls_live, bot, service._aware(q.settles_at) + timedelta(minutes=14), READER))
    res = [x for x in bot.group_texts() if "🏆" in x]
    assert len(res) == 1 and "@ann" in res[0] and "@ben" not in res[0] and "1 of 2 calls right" in res[0]  # one results message (2026-12-01)


def test_multi_asset_gets_one_poll_per_featured_market_and_no_consolidated_post(db: Session, polls_live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_predictions_multi import _at_reader, _daily_reader, _no_oracle

    monkeypatch.setattr(polls_live, "predictions_multi_mode", "live")
    bot = PollBot()
    r = _at_reader()
    asyncio.run(engine.tick(db, polls_live, bot, NOW, _daily_reader, r, _no_oracle))
    asyncio.run(engine.tick(db, polls_live, bot, NOW + timedelta(minutes=11), _daily_reader, r, _no_oracle))
    asyncio.run(engine.tick(db, polls_live, bot, NOW + timedelta(minutes=12), _daily_reader, r, _no_oracle))
    group = [p for p in bot.polls if p["chat"] == "@testgroup"]
    assets = [p["question"].split(":")[0].replace("🎯 ", "") for p in group]
    assert "Bitcoin" in assets and len(group) == 4  # Bitcoin daily + weekly + the two featured markets, once each
    assert not any(k == "photo" and x["chat"] == "@testgroup" for k, x in bot.sent)  # no consolidated photo post


def test_preview_polls_go_to_the_preview_chat_only_and_the_group_keeps_its_buttons(db: Session, live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "predictions_tg_polls", "preview", raising=False)
    monkeypatch.setattr(live, "predictions_preview_chat", "6001")
    tg._launched.add("@testgroup")
    bot = PollBot()
    asyncio.run(engine.tick(db, live, bot, NOW, READER))
    assert bot.polls and all(p["chat"] == "6001" for p in bot.polls)
    assert any(k == "photo" and x["chat"] == "@testgroup" for k, x in bot.sent)  # the group's button post as before
    q = db.scalar(select(PredQuestion).where(PredQuestion.kind == "daily"))
    assert q.tg_chat == "@testgroup" and polls.state(q)["chat"] == "6001"


def test_anonymous_command_explains_polls(db: Session, polls_live: Any) -> None:
    bot, _ = _open(db, polls_live)
    assert asyncio.run(tg.handle_command(db, bot, polls_live, 5, 5, "/anonymous", False, None, "X", NOW))
    assert "no anonymous mode" in bot.sent[-1][1]["text"]
