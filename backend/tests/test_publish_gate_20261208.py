"""The one publish gate (Terminal simplification, step 3; app/newsdesk/gate): every lane asks the same function "may this go out now?" at
the send, and each refusal says which rule refused. No test reaches a real service."""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models.newsdesk import NdEvent, NdTelegramPost
from app.models.trending import TtPost, TtSettings, TtTopic
from app.newsdesk import engine, events, gate, marketlane, network
from app.newsdesk import telegram as lane
from app.terminal import feed
from tests.test_newsdesk_telegram import CHANNEL_ID, Tg

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
CHANNEL = "@Pricechatupdates"
RIGHTS = {"chat_id": CHANNEL_ID, "bot": "@b"}
PNG = b"\x89PNG stand-in"


def _pause(db: Session) -> None:
    t = db.get(TtSettings, 1) or TtSettings(id=1, state={})
    t.state = {**(t.state or {}), "terminal_paused": {"at": NOW.isoformat()}}
    db.add(t)
    db.commit()


def _stop(db: Session) -> None:
    s = engine.settings_row(db)
    s.kill_switch = True
    db.commit()


def _message(**extra: Any) -> dict[str, Any]:
    return {"link": "event:1", "title": "Bybaz exchange hacked", "headline": "Bybaz exchange hacked", "plain": "Bybaz exchange hacked for $40 million",
            "html": "Bybaz exchange hacked for $40 million", "source": "CoinDesk", "sources": [], "fingerprint": "f", "writer": "w", "card": PNG,
            **extra}


# --- each refusal reason ----------------------------------------------------------------------------------------------------------------


def test_nothing_stops_a_clean_send(db: Session) -> None:
    v = gate.may_publish(db, lane="newsdesk", platform="telegram", now=NOW, text="Bybaz hacked for $40 million",
                         source_text="Bybaz said hackers took $40 million", picture=b"png")
    assert v.ok and bool(v) and v.reason == "" and v.check == ""


def test_the_emergency_stop_holds_every_lane_the_owners_included(db: Session) -> None:
    _stop(db)
    for lane_name in ("newsdesk", "market-lane", "owner", "trending"):
        v = gate.may_publish(db, lane=lane_name, platform="telegram", now=NOW)
        assert not v and v.check == gate.STOP and v.reason == "Emergency stop is on"
    assert gate.stop_reason(db, "owner") == "Emergency stop is on"


def test_the_network_emergency_pause_is_a_stop(db: Session) -> None:
    network.configure(db, emergency=True)
    v = gate.may_publish(db, lane="owner", platform="x", now=NOW)
    assert v.check == gate.STOP and v.reason == network.EMERGENCY


def test_the_terminal_pause_holds_automatic_lanes_only(db: Session) -> None:
    _pause(db)
    for lane_name in ("newsdesk", "market-lane"):
        v = gate.may_publish(db, lane=lane_name, platform="telegram", now=NOW)
        assert v.check == gate.PAUSED and v.reason == engine.PAUSED
    for lane_name in ("owner", "trending"):  # the owner's own sends (and Trending, whose pause is its approval mode) are never held by it
        assert gate.may_publish(db, lane=lane_name, platform="telegram", now=NOW).ok


def test_a_rumour_is_refused(db: Session) -> None:
    v = gate.may_publish(db, lane="owner", platform="x", now=NOW, rumour=True)
    assert v.check == gate.RUMOUR and "unverified" in v.reason


@pytest.mark.parametrize("picture", [None, b"", ""])
def test_no_picture_no_publication(db: Session, picture: Any) -> None:
    v = gate.may_publish(db, lane="newsdesk", platform="telegram", now=NOW, picture=picture)
    assert v.check == gate.PICTURE and "no image, no publication" in v.reason
    assert gate.picture_problem(b"jpeg") == ""
    assert gate.may_publish(db, lane="newsdesk", platform="telegram", now=NOW).ok  # no picture given: the lane checks it where it makes one


def test_the_claim_gate_runs_on_the_exact_text(db: Session) -> None:
    v = gate.may_publish(db, lane="newsdesk", platform="x", now=NOW, text="Bybaz hacked for $90 million", source_text="Bybaz said hackers took $40 million")
    assert v.check == gate.CLAIM and "figures no source gave" in v.reason
    no_sources = gate.may_publish(db, lane="newsdesk", platform="x", now=NOW, text="Bybaz hacked for $90 million")
    assert no_sources.ok  # nothing to check against (a market lane card, the owner's own words): the claim gate isn't asked


def test_the_order_is_stop_rumour_picture_claim(db: Session) -> None:
    kw: dict[str, Any] = {"lane": "newsdesk", "platform": "telegram", "now": NOW, "text": "$90 million", "source_text": "$40 million", "picture": None}
    assert gate.may_publish(db, **kw).check == gate.PICTURE
    assert gate.may_publish(db, **kw, rumour=True).check == gate.RUMOUR
    _stop(db)
    assert gate.may_publish(db, **kw, rumour=True).check == gate.STOP


# --- the per-platform repeat guard ---------------------------------------------------------------------------------------------------


def _released(db: Session, key: str, title: str, **kw: Any) -> NdEvent:
    ev = NdEvent(key=key, kind=kw.pop("kind", "news"), title=title, headline=title, summary="", topic="hack", category="crypto", evidence="two outlets",
                 sources=[], facts=kw.pop("facts", {}), status="released", released_at=NOW, first_seen=NOW, tg_status="pending", x_status="pending", **kw)
    db.add(ev)
    db.commit()
    return ev


@pytest.mark.usefixtures("newsworthy_shadow")  # the fixture headline states no consequence; this test is not about the audience gate
def test_the_repeat_guard_holds_a_story_already_on_the_channel(db: Session) -> None:
    db.add(NdTelegramPost(story_link="event:900", title="Bybaz exchange hacked for $40 million", headline="Bybaz exchange hacked for $40 million",
                          text="", source="CoinDesk", sources=[], fingerprint="x", status="delivered", message_id=300, chat=CHANNEL,
                          created_at=NOW - timedelta(hours=5), updated_at=NOW - timedelta(hours=5)))
    db.commit()
    ev = _released(db, "again", "Bybaz exchange hacked for $40 million")
    assert "telegram post 300" in gate.repeat_problem(db, ev, NOW, "telegram")  # the event's identity, then the channel's record
    other = _released(db, "other", "Qorvex launches a new savings product")
    assert gate.repeat_problem(db, other, NOW, "telegram") == ""


def test_the_repeat_guard_keeps_the_owners_block(db: Session) -> None:
    ev = _released(db, "blocked", "Qorvex launches a new savings product", facts={"blocked": {"on": True, "reason": "test"}})
    assert gate.repeat_problem(db, ev, NOW, "x").startswith("blocked by the owner")


def test_the_repeat_guard_holds_a_second_price_card_on_telegram_only(db: Session) -> None:
    db.add(NdEvent(key="lane:BTC", kind="market", title="BTC", headline="BTC", summary="", topic="lane", category="crypto", sources=[],
                   facts={"lane": True, "moves": [{"coin": "BTC", "price": 100000.0}]}, status="lane", released_at=NOW - timedelta(hours=2),
                   first_seen=NOW, tg_status="delivered", x_status="tg_only"))
    db.commit()
    ev = _released(db, "move", "Bitcoin falls 3%", kind="market", facts={"symbol": "BTC-USD", "price": 100100.0, "change_pct": -3.0})
    assert "a repeat" in gate.repeat_problem(db, ev, NOW, "telegram")
    assert "price card" not in gate.repeat_problem(db, ev, NOW, "x")  # one card per asset is the channel's rule


def test_pending_asks_the_repeat_guard_for_each_platform(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    ev = _released(db, "e1", "Qorvex launches a new savings product")
    asked: list[tuple[int, str]] = []

    def guard(db: Any, e: NdEvent, now: datetime, platform: str) -> str:
        asked.append((e.id, platform))
        return "repeat: test"

    monkeypatch.setattr(gate, "repeat_problem", guard)
    assert events.pending(db, "telegram", NOW) == [] and events.pending(db, "x", NOW) == []
    db.refresh(ev)
    assert asked == [(ev.id, "telegram"), (ev.id, "x")] and ev.tg_status == ev.x_status == "skipped" and ev.tg_note == "repeat: test"


# --- each lane asks it -----------------------------------------------------------------------------------------------------------------


class _Spy:
    def __init__(self, verdict: gate.Verdict = gate.OK) -> None:
        self.calls: list[dict[str, Any]] = []
        self.verdict = verdict
        self.real = gate.may_publish

    def __call__(self, db: Any, **kw: Any) -> gate.Verdict:
        self.calls.append(kw)
        return self.verdict if not self.verdict.ok else self.real(db, **kw)


async def test_telegram_send_asks_the_gate_with_the_lane_text_and_picture(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _Spy()
    monkeypatch.setattr(gate, "may_publish", spy)
    tg = Tg()
    msg = _message(source_text="Bybaz said hackers took $40 million", chart_symbol="", wire=False)
    post = await lane.send(db, lane.settings_row(db), tg, msg, CHANNEL, RIGHTS, NOW, lane="newsdesk")
    assert post is not None and len(tg.sent) == 1
    call = spy.calls[0]
    assert call["lane"] == "newsdesk" and call["platform"] == "telegram" and call["picture"] == PNG
    assert call["text"] == msg["plain"] and call["source_text"] == msg["source_text"]


async def test_telegram_send_refuses_a_caption_the_claim_gate_refuses_and_says_why(db: Session) -> None:
    tg = Tg()
    msg = _message(source_text="Bybaz said hackers took $25 million")
    assert await lane.send(db, lane.settings_row(db), tg, msg, CHANNEL, RIGHTS, NOW, lane="newsdesk") is None
    assert tg.sent == [] and msg["refused"].check == gate.CLAIM


async def test_the_terminal_pause_holds_the_news_lanes_send_but_not_the_owners(db: Session) -> None:
    _pause(db)
    tg = Tg()
    held = _message()
    assert await lane.send(db, lane.settings_row(db), tg, held, CHANNEL, RIGHTS, NOW, lane="newsdesk") is None
    assert held["refused"].check == gate.PAUSED and tg.sent == []
    assert await lane.send(db, lane.settings_row(db), tg, _message(link="terminal:1"), CHANNEL, RIGHTS, NOW) is not None  # the owner's
    assert len(tg.sent) == 1


async def test_the_telegram_tick_stops_at_the_gate(db: Session) -> None:
    _pause(db)
    out = await lane.tick(db, get_settings(), Tg(), NOW)
    assert out["skipped"] == engine.PAUSED


async def test_x_publish_asks_the_gate_and_the_pause_holds_only_the_desks_automatic_posts(db: Session) -> None:
    _pause(db)
    s = engine.settings_row(db)
    ev = _released(db, "x1", "Qorvex launches a new savings product")
    auto = engine.enqueue(db, [], kind="news", category="crypto", priority="scheduled", text="A verified story\n\nSource: CoinDesk", key=f"event:{ev.id}",
                          score=5.0, facts={"event_id": ev.id}, src=[{"name": "CoinDesk", "url": "https://coindesk.com/x"}], source_text="A verified story",
                          names=["CoinDesk"], expires=None, now=NOW, dedupe=False)
    mine = engine.enqueue(db, [], kind="news", category="crypto", priority="scheduled", text="My own words\n\nSource: CoinDesk", key="manual:1",
                          score=5.0, facts={"manual": True}, src=[{"name": "CoinDesk", "url": "https://coindesk.com/x"}], source_text="My own words",
                          names=["CoinDesk"], expires=None, now=NOW, dedupe=False)
    assert auto is not None and mine is not None
    assert await engine.publish(db, s, auto, get_settings(), None, 0, NOW) == engine.STOPPED
    assert await engine.publish(db, s, mine, get_settings(), None, 0, NOW) == "dry_run"  # the owner's own post: dry run records it


async def test_deliver_x_asks_the_gate_for_its_stop_and_pause(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    monkeypatch.setattr(gate, "stop_reason", lambda db, lane="owner": asked.append(lane) or "Paused (test)")
    assert await engine.deliver_x(db, engine.settings_row(db), get_settings(), None, 0, NOW) is None
    assert asked == ["newsdesk"]


async def test_the_market_lane_asks_the_gate_at_its_start_and_at_the_send(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    monkeypatch.setattr(gate, "stop_reason", lambda db, lane="owner": asked.append(lane) or "Paused (test)")
    monkeypatch.setattr(marketlane, "mode", lambda settings: "live")
    out = await marketlane.tick(db, get_settings(), Tg(), NOW)
    assert out["skipped"] == "Paused (test)" and asked == ["market-lane"]
    _pause(db)
    ev = NdEvent(key="lane:test", kind="market", title="BTC", headline="BTC", summary="", topic="lane", category="crypto", sources=[], facts={"lane": True},
                 status="lane", released_at=NOW, first_seen=NOW, tg_status="sending", x_status="tg_only")
    db.add(ev)
    db.commit()
    monkeypatch.undo()
    got = await marketlane._deliver(db, Tg(), {}, ev, "BTC", "BTC", b"png", NOW, channel=True, writer="market-lane", log={})
    assert got is None and ev.tg_status == "held" and ev.tg_note == engine.PAUSED


async def test_the_terminals_buttons_ask_the_gate(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _Spy(gate.Verdict(False, gate.UNVERIFIED, gate.RUMOUR))
    monkeypatch.setattr(gate, "may_publish", spy)
    t = TtTopic(key="gate-test", title="Unconfirmed: exchange X hacked", category="crypto", parts={"terminal": {"rumor": True}}, sources=[],
                status="active", first_seen=NOW, last_seen=NOW)
    db.add(t)
    db.commit()
    with pytest.raises(ValueError, match="unverified"):
        await feed.publish_telegram(db, get_settings(), t, None, client=Tg())
    with pytest.raises(ValueError, match="unverified"):
        await feed.publish_now(db, get_settings(), None, 1, t, None)
    assert [(c["lane"], c["platform"], c["rumour"]) for c in spy.calls] == [("owner", "telegram", True), ("owner", "x", True)]


async def test_the_terminals_stop_message_keeps_its_words(db: Session) -> None:
    _stop(db)
    t = TtTopic(key="gate-stop", title="Bybaz exchange hacked", category="crypto", parts={}, sources=[], status="active", first_seen=NOW, last_seen=NOW)
    db.add(t)
    db.commit()
    with pytest.raises(ValueError, match="Not sent: the News Desk emergency stop is on"):
        await feed.publish_telegram(db, get_settings(), t, None, client=Tg())


async def test_trendings_sender_asks_the_gate_for_the_stop(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.trending import engine as trending

    asked: list[str] = []
    # the one X sender (app/newsdesk/xsend) asks gate.may_publish, which asks the stop (gate._held) for Trending's lane
    monkeypatch.setattr(gate, "_held", lambda db, lane="owner": asked.append(lane) or gate.Verdict(False, "Emergency stop is on", gate.STOP))
    t = TtTopic(key="gate-trend", title="A trend", category="crypto", parts={}, sources=[], status="active", first_seen=NOW, last_seen=NOW)
    db.add(t)
    db.commit()
    post = TtPost(topic_id=t.id, text="A trend", category="crypto", status="queued", sources=[], score=1.0)
    db.add(post)
    db.commit()
    assert await trending.publish(db, trending.settings_row(db), post, get_settings(), None, 0, NOW) == engine.STOPPED
    assert asked == ["trending"] and post.status == "queued"
