"""Telegram destinations (2026-11-28): one source of truth, retired names refused, and the worker program follows the community
group when Telegram changes its numeric id. TEST FIXTURES: made-up ids and usernames."""

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import Settings
from app.db.base import utcnow
from app.models.telegram import TelegramMessage, TelegramSource
from app.models.workers import WkAudit, WkCredit, WkSubmission
from app.telegram import destinations
from app.workers import service as wk
from tests.test_workers import join, run, setup

OLD, NEW = -1009000000001, -1009000000002


def test_retired_handles_and_ids_are_refused_everywhere() -> None:
    assert destinations.problem("@cryptopricechat") and destinations.problem("https://t.me/cryptopricechat")
    assert destinations.problem("-1004310183499")
    assert destinations.problem("@thepricechat") is None and destinations.problem("@botpricechat") is None and destinations.problem("") is None
    assert destinations.problem("@CryptoPriceChatBot") is None  # the bot is not the retired group
    assert destinations.link("@thepricechat") == "https://t.me/thepricechat"
    assert destinations.first_problem({"main_chat": "@cryptopricechat", "publish_chat": "@botpricechat"}, ("publish_chat", "main_chat")).startswith("main_chat")


def test_predictions_can_never_target_the_old_name() -> None:
    assert Settings(_env_file=None).predictions_group == "@thepricechat"
    assert Settings(_env_file=None, predictions_group="@cryptopricechat").predictions_group == "@thepricechat"
    assert Settings(_env_file=None, predictions_group=" ").predictions_group == "@thepricechat"
    assert Settings(_env_file=None, predictions_group="-1001234").predictions_group == "-1001234"


def test_admin_routes_refuse_a_retired_destination(client: Any) -> None:
    r = client.put("/api/tradingos/admin/settings", json={"main_chat": "@cryptopricechat"})
    assert r.status_code == 400 and "unrelated channel" in r.json()["detail"]
    r = client.put("/api/workers/admin/settings", json={"community_chat": "@cryptopricechat"})
    assert r.status_code == 400 and "community_chat" in r.json()["detail"]
    assert client.put("/api/tradingos/admin/settings", json={"main_chat": "@thepricechat"}).status_code == 200


def _groups(db: Session) -> None:
    """The community group before and after Telegram upgraded it: same @username, new id; the old row is disabled."""
    db.add(TelegramSource(chat_id=OLD, display_name="PC", chat_type="supergroup", username="thepricechat", enabled=False))
    db.add(TelegramSource(chat_id=NEW, display_name="PC", chat_type="supergroup", username="thepricechat", enabled=True))
    db.commit()


def test_the_worker_program_follows_the_group_to_its_new_id(db: Session) -> None:
    w, _, _ = setup(db)
    s = wk.settings(db)
    s.community_chat_id = OLD  # what production had saved since the upgrade
    db.commit()
    _groups(db)
    assert wk.community_chat_id(db) == NEW and wk.settings(db).community_chat_id == NEW
    assert wk.community_chat_ids(db) == {OLD, NEW}
    assert db.scalar(select(WkAudit).where(WkAudit.action == "community_chat_id_updated")) is not None
    # a join in the current group is recorded again
    sub = wk.submit(db, w, "fresh_person")
    upd = {"update_id": 77, "chat_member": {"chat": {"id": NEW}, "date": int(utcnow().timestamp()), "old_chat_member": {"status": "left"},
                                             "new_chat_member": {"status": "member", "user": {"id": 4401, "username": "fresh_person"}}}}
    assert wk.joins_from_update(db, upd) == 1
    db.commit()
    run(db, {4401})
    db.refresh(sub)
    assert sub.status == "VERIFIED" and db.scalar(select(WkCredit.worker_id).where(WkCredit.tg_user_id == 4401)) == w.id


def test_posting_in_the_group_under_its_old_id_still_means_already_active(db: Session) -> None:
    w, _, _ = setup(db)
    _groups(db)
    src = db.scalar(select(TelegramSource.id).where(TelegramSource.chat_id == OLD))
    db.add(TelegramMessage(source_id=src, chat_id=OLD, message_id=1, author_id=4402, sent_at=utcnow() - timedelta(days=40), text="gm"))
    db.commit()
    sub = wk.submit(db, w, "old_regular")
    upd = {"update_id": 78, "chat_member": {"chat": {"id": NEW}, "date": int(utcnow().timestamp()), "old_chat_member": {"status": "left"},
                                             "new_chat_member": {"status": "member", "user": {"id": 4402, "username": "old_regular"}}}}
    wk.joins_from_update(db, upd)
    db.commit()
    run(db, {4402})
    db.refresh(sub)
    assert sub.status == "REJECTED" and "before this invite" in sub.reject_reason
    assert db.scalar(select(WkCredit).where(WkCredit.tg_user_id == 4402)) is None
    assert db.scalar(select(WkSubmission.id).where(WkSubmission.status == "VERIFIED")) is None
