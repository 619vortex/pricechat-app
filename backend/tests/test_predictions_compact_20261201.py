"""Owner, 2026-12-01: the daily Predictions post at least 60% shorter (production 30 Nov: 573 characters and an image card); yesterday in one
line; today's markets with their reference prices and Higher/Lower buttons; rules and settlement behind Rules; lock times in each reader's
own time zone; pinned until voting closes; no website needed; no unsolicited private messages."""

from __future__ import annotations

import asyncio
import re
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.predictions import engine
from app.predictions import telegram as tg
from tests.test_predictions_multi import NOW, Bot, _at_reader, _daily_reader, _no_oracle, s  # noqa: F401  (s: fixture)

OLD_LENGTH = 573  # the production post of 30 November, without its image card


def _live(db: Session, s: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Bot, dict[str, Any]]:
    monkeypatch.setattr(s, "predictions_multi_mode", "live")
    bot = Bot()
    reader = _at_reader()
    asyncio.run(engine.tick(db, s, bot, NOW, _daily_reader, reader, _no_oracle))
    asyncio.run(engine.tick(db, s, bot, NOW + timedelta(minutes=1), _daily_reader, reader, _no_oracle))
    post = next(m for m in bot.sent if m["chat"] == "@testgroup" and "Higher or lower at the close?" in m.get("caption", ""))
    return bot, post


def test_the_daily_post_is_short_text_with_prices_buttons_and_local_times(db: Session, s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    bot, post = _live(db, s, monkeypatch)
    text = post["text"]  # a text message: no image card
    visible = re.sub(r"<[^>]+>", "", text)
    assert len(visible) <= OLD_LENGTH * 0.4, visible
    assert len(text.splitlines()) <= 4
    assert re.search(r'<tg-time unix="\d+" format="t">\d\d:\d\d UTC</tg-time>', text)  # each reader's own time zone, UTC text as the fallback
    assert "Bitcoin $" in visible and "pricechat.live" not in visible and "Entering shows your name" not in visible
    votes = [r for r in post["buttons"] if r and ":v:" in str(r[0].get("callback_data"))]
    assert len(votes) == 3 and [b["text"].split()[0] for b in votes[0]] == ["▲", "▼"]
    assert [b["text"] for b in post["buttons"][-1]] == ["➕ More markets", "ℹ️ Rules", "📊 My stats"]
    assert all("url" not in b or "t.me/" in b["url"] for r in post["buttons"] for b in r)  # nothing to visit but the bot itself


def test_rules_and_settlement_live_behind_the_rules_button(s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s, "predictions_multi_mode", "live")
    r = tg.rules_text(s)
    assert len(r) <= 200 and "settles" in r and "Tie" in r and "not advice" in r


def test_yesterday_is_one_line(db: Session, s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _, post = _live(db, s, monkeypatch)
    from app.models.predictions import PredQuestion
    from sqlalchemy import select

    anchor = tg._anchor(db, NOW.date())
    state = dict((anchor.evidence or {}).get("digest", {}).get("@testgroup") or {})
    items = tg._digest_items(db, anchor, state)
    for q, out in zip(items, ("up", "down", "up")):
        q.status, q.outcome, q.settle_price = "settled", out, (q.ref_price or 1) * (1.01 if out == "up" else 0.99)
    db.flush()
    line = tg._yesterday(db, items)
    assert line.count("\n") == 0 and line.startswith("Yesterday: Bitcoin ▲") and "▼" in line
    assert db.scalar(select(PredQuestion).where(PredQuestion.id == items[0].id)) is not None


def test_a_refused_time_entity_falls_back_to_utc_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tg, "_TIME_ENTITIES", [True])
    sent: list[str] = []

    class Strict:
        async def send_message(self, chat: Any, text: str, **kw: Any) -> dict[str, Any]:
            if "<tg-time" in text:
                raise RuntimeError("Bad Request: can't parse entities: unsupported start tag \"tg-time\"")
            sent.append(text)
            return {"message_id": 9}

    body = f"🔒 Locks {tg.when(NOW)} · 👥 3 playing"
    asyncio.run(tg._send_text(Strict(), "@g", body, []))
    assert sent == ["🔒 Locks 13:45 UTC · 👥 3 playing"] and tg._TIME_ENTITIES == [False]


def test_the_post_stays_pinned_until_the_last_market_locks() -> None:
    class Pins:
        def __init__(self) -> None:
            self.pins: list[int] = []
            self.unpins: list[int] = []

        async def pin_message(self, chat: Any, mid: int, silent: bool = True) -> None:
            self.pins.append(mid)

        async def unpin_message(self, chat: Any, mid: int) -> None:
            self.unpins.append(mid)

    from app.models.predictions import PredQuestion

    anchor = PredQuestion(status="locked")  # Bitcoin locked, another market still open
    state: dict[str, Any] = {"message_id": 5}
    c = Pins()
    asyncio.run(tg._digest_pin(c, "@g", state, anchor, NOW, still_open=True))
    assert c.pins == [5] and c.unpins == []
    asyncio.run(tg._digest_pin(c, "@g", state, anchor, NOW + timedelta(minutes=1), still_open=False))
    assert c.unpins == [5]


def test_more_markets_in_the_bot_lists_every_open_call_with_buttons(db: Session, s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    bot, _ = _live(db, s, monkeypatch)
    n = len(bot.sent)
    assert asyncio.run(tg.handle_command(db, bot, s, 555, 555, "/start pd", group=False, author="Ann", now=NOW + timedelta(minutes=2)))
    msg = bot.sent[n]
    rows = [r for r in msg["buttons"] if ":v:" in str(r[0].get("callback_data"))]
    assert msg["chat"] == 555 and len(rows) >= 3 and "pricechat.live" not in msg["text"]
    ups = [r for r in rows if r[0]["callback_data"].endswith(":up")]
    lines = msg["text"].splitlines()[1:]
    assert len(ups) == sum(1 for ln in lines if "Sunday" not in ln)  # one line per daily market, with its Higher/Lower row
    assert "Sunday close" in msg["text"]  # the weekly call, with its own options (not higher/lower)


def test_no_private_message_unless_the_member_asked(db: Session, s: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(s, "predictions_tg_polls", "off")
    bot, _ = _live(db, s, monkeypatch)
    for k in range(1, 8):  # through the day: posts, edits, locks
        asyncio.run(engine.tick(db, s, bot, NOW + timedelta(hours=k), _daily_reader, _at_reader(), _no_oracle))
    assert {m["chat"] for m in bot.sent} == {"@testgroup"}
