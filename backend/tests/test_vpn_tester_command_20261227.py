"""/vpntester in the bot (owner 2026-12-27, test mode): the owner adds VPN testers from a private chat; anyone else gets nothing."""
import datetime as dt

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.members import LinkedIdentity
from app.models.vpn import VpnAccount
from app.vpn import tg as vpn_tg
from tests.test_vpn import member_at, open_vpn

OWNER, OTHER = 111, 222


def owner_is(monkeypatch):
    monkeypatch.setattr(vpn_tg, "is_owner", lambda db, uid: uid == OWNER)


def test_the_owner_adds_lists_and_ends_a_tester_by_telegram_username(db: Session, monkeypatch) -> None:
    owner_is(monkeypatch)
    open_vpn(db)
    m = member_at(db, "egg", "kiwi_fan", paid=False)
    db.add(LinkedIdentity(member_id=m.id, platform="telegram", platform_user_id="999", username="FanOnTelegram", verified_at=utcnow()))
    db.commit()
    assert "No VPN testers yet" in vpn_tg.tester_reply(db, OWNER, "/vpntester", False)
    out = vpn_tg.tester_reply(db, OWNER, "/vpntester @fanontelegram 7", False)
    assert "kiwi_fan is a VPN tester for 7 days" in out
    acct = db.query(VpnAccount).filter_by(member_id=m.id).one()
    assert acct.tester_until is not None and acct.tester_until.replace(tzinfo=dt.timezone.utc) > utcnow() + dt.timedelta(days=6)
    assert "kiwi_fan until" in vpn_tg.tester_reply(db, OWNER, "/vpntester", False)
    assert "no longer a VPN tester" in vpn_tg.tester_reply(db, OWNER, "/vpntester kiwi_fan 0", False)


def test_nobody_else_and_no_group_gets_an_answer(db: Session, monkeypatch) -> None:
    owner_is(monkeypatch)
    open_vpn(db)
    member_at(db, "egg", "someone", paid=False)
    assert vpn_tg.tester_reply(db, OTHER, "/vpntester someone 14", False) is None
    assert vpn_tg.tester_reply(db, OWNER, "/vpntester someone 14", True) is None  # never in a group
    assert db.query(VpnAccount).filter(VpnAccount.tester_until.isnot(None)).count() == 0


def test_unknown_names_and_bad_days_say_why(db: Session, monkeypatch) -> None:
    owner_is(monkeypatch)
    open_vpn(db)
    member_at(db, "egg", "real", paid=False)
    assert "Nobody called @ghost" in vpn_tg.tester_reply(db, OWNER, "/vpntester @ghost", False)
    assert "Days must be a number" in vpn_tg.tester_reply(db, OWNER, "/vpntester real many", False)
    assert "1 to 90 days" in vpn_tg.tester_reply(db, OWNER, "/vpntester real 400", False)
    assert vpn_tg.is_tester_command("/vpntester@Cryptopricechatbot real") and not vpn_tg.is_tester_command("/vpn")
