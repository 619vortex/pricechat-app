"""Owner alert when the desktop Invite Manager stops polling the relay (owner, 2026-12-07: "Fix watchdog recovery and offline reporting")."""

import time

from app import alerts
from app.db.session import SessionLocal
from app.invite_manager.relay import Relay

from tests.test_owner_alerts import SETTINGS, Bot, _owner


def _relay(seen_ago: float | None) -> Relay:
    r = Relay()
    if seen_ago is not None:
        r.last_seen_wall = time.time() - seen_ago
        r.last_seen = time.monotonic() - seen_ago
    return r


async def _check(bot: Bot, relay: Relay, started_ago: float = 7200) -> str:
    with SessionLocal() as db:
        return await alerts.check_invite_manager(db, settings=SETTINGS, transport=bot.transport, relay=relay,
                                                 process_started=time.time() - started_ago)


async def test_offline_30_min_alerts_once_then_recovered_once() -> None:
    bot = Bot()
    _owner()
    assert await _check(bot, _relay(10)) == "online"
    assert await _check(bot, _relay(20 * 60)) == "waiting"  # away, but not 30 min yet
    assert await _check(bot, _relay(45 * 60)) == "alerted"
    assert "Invite Manager offline" in bot.sent[-1]["text"] and "45 min" in bot.sent[-1]["text"]
    assert await _check(bot, _relay(55 * 60)) == "offline"  # the 12 h reminder window: no repeat
    assert len(bot.sent) == 1
    assert await _check(bot, _relay(5)) == "recovered"
    assert "back" in bot.sent[-1]["text"]
    assert await _check(bot, _relay(5)) == "online"
    assert len(bot.sent) == 2


async def test_server_restart_waits_its_own_30_minutes() -> None:
    bot = Bot()
    _owner()
    assert await _check(bot, _relay(None), started_ago=5 * 60) == "waiting"  # restarted 5 min ago, PC not seen yet: no alert
    assert await _check(bot, _relay(None), started_ago=40 * 60) == "alerted"
    assert "not since the server restarted" in bot.sent[-1]["text"]
