"""Transcribe, Deep Research and Video, the menu's limits and examples, the public Services list and the promotion log (2026-12-19).
No network: Telegram and the worker are fakes."""

import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.kiwi import admin, flows, jobs, launch, ledger, registry
from app.kiwi import tg as ktg
from app.models.kiwi import KiwiJob
from app.telegram.parser import parse_update
from tests.test_kiwi_ai_20261217 import OGG, claim, heartbeat, ok_meta, owner_member, preview, result  # noqa: F401
from tests.test_kiwi_journey_20261217 import DocApi, api  # noqa: F401
from tests.test_kiwi_services_20261217 import tokens  # noqa: F401
from tests.test_vpn_telegram_20261217 import OWNER_UID, live, run  # noqa: F401

KINDS = ["audio.stt", "research.deep", "video.generate"]
MP4 = b"\x00\x00\x00\x18ftypisom" + b"\0" * 64


def opened(client: TestClient, db: Session, key: str) -> None:
    heartbeat(client, KINDS)
    registry.set_status(db, key, "preview")
    db.commit()


def test_a_voice_message_is_read_by_the_parser_like_a_document() -> None:
    chat = {"id": 5, "type": "private"}
    up = {"update_id": 1, "message": {"message_id": 2, "date": 1, "chat": chat, "from": {"id": 5, "is_bot": False, "first_name": "A"},
                                      "voice": {"file_id": "v1", "duration": 3, "mime_type": "audio/ogg", "file_size": 900}}}
    assert parse_update(up).document == ("v1", "", "audio/ogg", 900)


def test_a_recording_becomes_a_transcript_and_is_wiped(client: TestClient, db: Session, tokens: None, preview: None, api: DocApi) -> None:  # noqa: F811
    m = owner_member(db)
    opened(client, db, "transcribe")
    flows.start(OWNER_UID, "transcribe")
    api.files["v1"] = OGG
    run(flows.handle_document(db, api.client(), OWNER_UID, OWNER_UID, ("v1", "", "audio/ogg", len(OGG))))
    got = claim(client, KINDS).json()["job"]
    assert got["kind"] == "audio.stt"
    r = client.get(f"/api/kiwi/worker/jobs/{got['id']}/input", headers={"Authorization": "Bearer wrong"})
    assert r.status_code in (401, 403)
    assert result(client, got["id"], ok_meta("Hello <there>")).status_code == 200
    assert "Your transcript" in api.sent("sendMessage")[-1][1]["text"]
    db.expire_all()
    job = db.get(KiwiJob, got["id"])
    assert job.file is None and job.output is None and ledger.check(db, m, "transcribe", 1)["remaining"] == 4


@pytest.mark.parametrize("blob", [b"#EXTM3U\nfile:///etc/passwd", b"MZ\x90\x00", b"%PDF-1.7"])
def test_something_that_is_not_audio_is_refused_before_the_queue(client: TestClient, db: Session, tokens: None, preview: None, api: DocApi,  # noqa: F811
                                                                 blob: bytes) -> None:
    owner_member(db)
    opened(client, db, "transcribe")
    flows.start(OWNER_UID, "transcribe")
    api.files["f"] = blob
    run(flows.handle_document(db, api.client(), OWNER_UID, OWNER_UID, ("f", "voice.ogg", "audio/ogg", len(blob))))
    assert "I can read voice messages" in api.sent("sendMessage")[-1][1]["text"] and db.scalar(select(KiwiJob)) is None


def test_research_and_video_go_out_and_come_back(client: TestClient, db: Session, tokens: None, preview: None, api: DocApi) -> None:  # noqa: F811
    owner_member(db)
    opened(client, db, "research")
    opened(client, db, "video")
    flows.start(OWNER_UID, "research")
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "How does a heat pump work?"))
    got = claim(client, KINDS).json()["job"]
    assert got["kind"] == "research.deep" and got["input"] == {"question": "How does a heat pump work?"}
    assert result(client, got["id"], ok_meta("It moves heat [1].")).status_code == 200
    assert "It moves heat [1]." in api.sent("sendMessage")[-1][1]["text"]
    flows.start(OWNER_UID, "video")
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "a naked woman on a beach"))
    assert "can't make that clip" in api.sent("sendMessage")[-1][1]["text"]
    run(flows.handle_text(db, api.client(), OWNER_UID, OWNER_UID, "a red fox in snow"))
    got = claim(client, KINDS).json()["job"]
    assert got["kind"] == "video.generate" and got["limits"]["timeout_s"] == 600
    assert result(client, got["id"], ok_meta(""), ("c.mp4", MP4, "video/mp4")).status_code == 200
    assert len(api.sent("sendVideo")) == 1


def test_a_video_may_wait_longer_in_the_queue_than_a_chat() -> None:
    assert jobs.QUEUE_MAX_KIND["video.generate"] > jobs.QUEUE_MAX


@pytest.mark.parametrize("key, kind, part", [("transcribe", "audio.stt", None), ("research", "research.deep", None),
                                             ("video", "video.generate", ("c.mp4", MP4, "video/mp4"))])
def test_each_opens_only_after_its_own_answer_arrives(client: TestClient, db: Session, tokens: None, preview: None, api: DocApi,  # noqa: F811, PLR0913
                                                      monkeypatch: pytest.MonkeyPatch, key: str, kind: str, part: tuple | None) -> None:
    monkeypatch.setattr(get_settings(), "kiwi_launch", key, raising=False)
    owner_member(db)
    heartbeat(client, KINDS)
    assert run(launch.run(db, api.client(), utcnow())) == {key: "testing"}
    got = claim(client, KINDS).json()["job"]
    assert got["kind"] == kind and not registry.available(db, key)
    assert result(client, got["id"], ok_meta("" if part else "Hello, this is Kiwi.", model="m"), part).status_code == 200
    db.expire_all()
    assert run(launch.run(db, api.client(), utcnow())) == {key: "open"}


def test_the_menu_fits_telegrams_caption_with_every_service_open(db: Session, live: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(ktg, "usable", lambda db, key, uid: True)
    import re
    from html import unescape

    s = ktg.menu_screen(db, OWNER_UID)
    assert len(unescape(re.sub(r"<[^>]+>", "", s[2]))) <= 1024 and "Deep Research</b>: an answer with sources · 2 a day" in s[2]
    h = ktg.help_screen(db, OWNER_UID)
    assert len(unescape(re.sub(r"<[^>]+>", "", h[2]))) <= 1024 and all(registry.BY_KEY[k].name in h[2] for k in registry.TOOLS)


def test_the_public_list_shows_only_names_limits_and_what_is_open(client: TestClient, db: Session, live: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    registry.save(db, status={"ai": "available", "sec": "preview"})
    db.commit()
    monkeypatch.setattr(registry, "mode", lambda: "live")
    monkeypatch.setattr("app.kiwi.jobs.online_kinds", lambda db: {"ai.chat", "sec.research"})
    d = client.get("/api/kiwi/services").json()
    by = {s["key"]: s for s in d["services"]}
    assert by["ai"]["open"] is True and by["sec"]["open"] is False and "account" not in by  # preview is not "open"
    assert set(by["ai"]) == {"key", "emoji", "name", "line", "example", "limit", "open", "queue"} and set(d) == {"services", "open_url"}


def test_the_promotion_log_counts_members_not_the_owner(db: Session, preview: None) -> None:  # noqa: F811
    now = utcnow()
    ledger.event(db, "promo_post", service="services", src="live")
    db.flush()
    for uid in (701, 701, 702, OWNER_UID):
        ledger.event(db, "click", uid, service="services", src="promo")
    ledger.event(db, "click", 703, service="services", src="web")
    ledger.event(db, "registered", 702, service="services")
    db.commit()
    log = admin.promo_log(db, now - dt.timedelta(days=1))
    assert len(log) == 1 and log[0]["slot"] == "services" and log[0]["opened"] == 2 and log[0]["activated"] == 1


def add_job(db: Session, uid: int, service: str = "ai", status: str = "queued") -> KiwiJob:
    job = jobs.create(db, service, None, uid, uid, {"messages": []}, now=utcnow() + dt.timedelta(milliseconds=uid))
    job.status = status
    db.commit()
    return job


def test_the_queue_shows_in_the_menu_on_the_card_and_in_the_status_message(client: TestClient, db: Session, preview: None, tokens: None) -> None:  # noqa: F811
    owner_member(db)
    heartbeat(client, ["ai.chat"])
    registry.set_status(db, "ai", "preview")
    db.commit()
    assert "⏱ No queue right now." in ktg.menu_screen(db, OWNER_UID)[2] and "⏱ Queue: free now" in flows.open_screen(db, OWNER_UID, "ai")[2]
    add_job(db, 1, status="leased")
    add_job(db, 2)
    mine = add_job(db, 3)
    add_job(db, 4, service="sec")
    assert jobs.ahead(db, mine.id) == 2  # the one being worked on and the one waiting; another service has its own line
    assert "2 ahead of you" in flows.status_text("ai", "queued", 0, 2) and "You're next" in flows.status_text("ai", "queued", 0)
    menu = ktg.menu_screen(db, OWNER_UID)[2]
    assert "⏳ 2 waiting" in menu and "No queue" not in menu and "⏳ Queue: 2 waiting" in flows.open_screen(db, OWNER_UID, "ai")[2]
    mine.status = "paused"
    db.commit()
    assert "short pause" in ktg.menu_screen(db, OWNER_UID)[2]


def test_the_public_list_gives_the_queue_as_a_word_only_for_what_is_open(client: TestClient, db: Session, live: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    registry.save(db, status={"ai": "available", "sec": "preview"})
    add_job(db, 1)
    add_job(db, 2, service="sec")
    monkeypatch.setattr(registry, "mode", lambda: "live")
    monkeypatch.setattr("app.kiwi.jobs.online_kinds", lambda db: {"ai.chat", "sec.research"})
    by = {s["key"]: s["queue"] for s in client.get("/api/kiwi/services").json()["services"]}
    assert by["ai"] == "1 waiting" and by["sec"] == ""
