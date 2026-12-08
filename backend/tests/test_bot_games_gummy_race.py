"""The minute job never rolls back a tap (QA 2026-12-08): tick_job loads the game, awaits the network, then saves. A tap saved meanwhile
(another session, as the webhook does) must survive the job's save, while the job's own changes (decay, its feed) still apply.
Fake Telegram, no network."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.gummy_game import characters
from app.gummy_game import service as svc
from tests.test_gummy_g1_20261204 import clock, stats  # noqa: F401 - clock is a fixture
from tests.test_league_20261202 import S, Bot


def test_a_tap_during_the_minute_job_is_kept(db: Session, clock: list[float], monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_mood():
        return None

    monkeypatch.setattr(svc, "_market_mood", no_mood)
    with characters.use("gummy"):
        stats(db, food=30, happy=50, health=70)
    tapped = {}

    async def wallet_tick_with_a_tap_meanwhile(db_job, settings=None):
        # while the job awaits the network, a member taps Feed in the webhook's own session
        with SessionLocal() as other, characters.use("gummy"):
            bot = Bot()
            await svc.handle_callback(other, bot, S, {"id": "1", "data": "gg:feed", "from": {"id": 7, "first_name": "Tap"},
                                                      "message": {"message_id": 5, "chat": {"id": -100, "type": "supergroup"}}})
            g = svc.load(other)[1]["game"]
            tapped["food"] = g["stats"]["food"]
            tapped["counts"] = dict(g.get("counts") or {})
        return {}

    monkeypatch.setattr("app.gummy_game.wallet.tick", wallet_tick_with_a_tap_meanwhile)
    with characters.use("gummy"):
        asyncio.run(svc.tick_job(db, None, S))
        db.expire_all()
        g = svc.load(db)[1]["game"]
        p = svc.players(db)[0].get("7") or {}
    assert tapped["food"] > 30  # the tap fed him in its own session
    assert p.get("points", 0) > 0
    assert g["stats"]["food"] > 30 and g["stats"]["food"] >= tapped["food"] - 1  # the job's save kept the tap (minus at most a minute's decay)
    assert g["stats"]["food"] <= tapped["food"]  # ... and the job's own decay still applied on top


def test_merge_rules() -> None:
    base = {"stats": {"food": 30.0, "happy": 50.0}, "feed": ["a"], "rev": 3, "mood": "ok", "gone": 1}
    job = {"stats": {"food": 29.5, "happy": 50.0}, "feed": ["a", "job"], "rev": 4, "mood": "sleepy"}  # decay, a line, removed "gone"
    tap = {"stats": {"food": 45.0, "happy": 52.0}, "feed": ["a", "tap"], "rev": 4, "mood": "ok", "gone": 1, "new": True}
    out = svc._merge(base, job, tap)
    assert out["stats"] == {"food": 44.5, "happy": 52.0}  # both changes to a number add up; one side's change is kept
    assert out["feed"] == ["a", "job", "tap"] and out["mood"] == "sleepy" and "gone" not in out and out["new"] is True
    assert svc._merge(base, base, tap) == tap and svc._merge(base, job, base) == job
