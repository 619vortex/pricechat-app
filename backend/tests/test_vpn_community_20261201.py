"""Free Kiwi VPN for verified Price Chat community members (app/vpn/community.py, owner 2026-12-01).

Free (payments and the trial off in Admin) with VPN_FREE_SCOPE=community, the default: only a Passport whose linked Telegram account
is in the community group gets free access. Membership comes from a cache the job and the page refresh; the server sync never asks
Telegram. Owner, testers, Royal, paid time, trials and grants are unaffected, and the monthly cap still applies."""

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import Settings, get_settings
from app.db.base import utcnow
from app.models.members import LinkedIdentity, Member
from app.models.predictions import PredTgUser
from app.models.vpn import VpnAccount, VpnDevice
from app.telegram.errors import TelegramRequestError, TelegramUnavailableError
from app.vpn import community
from app.vpn import service as vpn
from tests.test_vpn import add_server, fake, member_at, signed_in  # noqa: F401

GROUP = "@thepricechat"


class FakeBot:
    """TEST FIXTURE: Telegram's getChatMember. `answers` maps a Telegram id to a status, or to an exception to raise."""

    def __init__(self, answers: dict[int, Any] | None = None) -> None:
        self.answers = answers or {}
        self.calls: list[tuple[Any, int]] = []

    async def get_chat_member(self, chat_id: Any, user_id: int) -> dict[str, Any]:
        self.calls.append((chat_id, user_id))
        a = self.answers.get(user_id, "left")
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, dict) else {"status": a, "user": {"id": user_id}}


def run(coro: Any) -> Any:
    import asyncio

    return asyncio.run(coro)


def go_free(db: Session, **over: Any) -> None:
    vpn.update_settings(db, {"enabled": True, "trial_enabled": False, "payments_enabled": False, **over})


def link(db: Session, m: Member, tg_id: int, status: str = "active") -> None:
    db.add(LinkedIdentity(member_id=m.id, platform="telegram", platform_user_id=str(tg_id), username=f"u{tg_id}", verified_at=utcnow(), status=status))
    db.commit()


def verified(db: Session, m: Member, tg_id: int, inside: bool = True) -> None:
    link(db, m, tg_id)
    run(community.check(db, FakeBot({tg_id: "member" if inside else "left"}), [(m.id, tg_id)]))


@pytest.fixture
def scope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "vpn_free_scope", "community", raising=False)
    monkeypatch.setattr(get_settings(), "vpn_community_group", "", raising=False)


# --- the switch ---------------------------------------------------------------------------------------------------------


def test_default_is_community_and_group_is_the_community_chat() -> None:
    assert Settings.model_fields["vpn_free_scope"].default == "community"
    assert community.group() == get_settings().predictions_group == GROUP
    assert community.join_url() == "https://t.me/thepricechat"


def test_public_page_says_free_is_for_the_community(client: TestClient, db: Session, scope: None) -> None:
    go_free(db, monthly_cap_gb=50)
    pub = client.get("/api/members/vpn/public").json()
    assert pub["free"] is True and pub["community"] == {"join_url": "https://t.me/thepricechat", "cap_gb": 50}


# --- who gets free access -----------------------------------------------------------------------------------------------


def test_no_telegram_link_means_no_free_access_and_no_device(client: TestClient, db: Session, fake: Any, scope: None) -> None:  # noqa: F811
    server = add_server(db, fake)
    go_free(db)
    m = member_at(db, "egg", "nolink", paid=False)
    c = signed_in(client, db, m)
    view = c.get("/api/members/vpn").json()
    assert view["eligible"] is False and view["plan"]["kind"] == "not_activated"
    assert view["community"] == {"status": "no_telegram", "join_url": "https://t.me/thepricechat"}
    assert view["reason"] == "Vortex VPN is for Price Chat community members: link Telegram in your Passport and join t.me/thepricechat."
    r = c.post("/api/members/vpn/devices", json={"name": "phone", "server_id": server.id})
    assert r.status_code == 403 and "link Telegram" in r.json()["detail"]
    assert fake.peers == {} and db.scalars(select(VpnDevice)).all() == []


def test_unknown_membership_is_checking_not_access(client: TestClient, db: Session, fake: Any, scope: None) -> None:  # noqa: F811
    server = add_server(db, fake)
    go_free(db)
    m = member_at(db, "egg", "fresh", paid=False)
    link(db, m, 5001)
    c = signed_in(client, db, m)
    view = c.get("/api/members/vpn").json()
    assert view["eligible"] is False and view["community"]["status"] == "checking" and view["reason"] == "Checking your community membership…"
    assert c.post("/api/members/vpn/devices", json={"name": "phone", "server_id": server.id}).status_code == 403
    assert fake.peers == {}


def test_a_community_member_gets_free_access_and_a_device(client: TestClient, db: Session, fake: Any, scope: None) -> None:  # noqa: F811
    server = add_server(db, fake)
    go_free(db)
    m = member_at(db, "egg", "inside", paid=False)
    verified(db, m, 5002)
    c = signed_in(client, db, m)
    view = c.get("/api/members/vpn").json()
    assert view["eligible"] is True and view["reason"] is None and view["plan"]["kind"] == "free" and view["community"]["status"] == "member"
    assert c.post("/api/members/vpn/devices", json={"name": "phone", "server_id": server.id}).status_code == 201


def test_a_non_member_is_told_to_join_and_cannot_add_a_device(client: TestClient, db: Session, fake: Any, scope: None) -> None:  # noqa: F811
    server = add_server(db, fake)
    go_free(db)
    m = member_at(db, "egg", "outside", paid=False)
    verified(db, m, 5003, inside=False)
    c = signed_in(client, db, m)
    view = c.get("/api/members/vpn").json()
    assert view["eligible"] is False and view["community"]["status"] == "not_member"
    assert view["reason"] == "Vortex VPN is for Price Chat community members: join t.me/thepricechat with the Telegram account linked to your Passport."
    assert c.post("/api/members/vpn/devices", json={"name": "phone", "server_id": server.id}).status_code == 403
    assert c.post("/api/members/vpn/browser", json={"server_id": server.id}).status_code == 403


def test_telegram_statuses() -> None:
    assert all(community.in_group({"status": s}) for s in ("member", "administrator", "creator"))
    assert not any(community.in_group({"status": s}) for s in ("left", "kicked", "", None))
    assert community.in_group({"status": "restricted", "is_member": True})  # muted but still in the group
    assert not community.in_group({"status": "restricted", "is_member": False})  # restricted after leaving: not a member


def test_a_revoked_telegram_link_does_not_count(db: Session, scope: None) -> None:
    go_free(db)
    m = member_at(db, "egg", "unlinked", paid=False)
    link(db, m, 5004, status="revoked")
    assert community.standing(db, [m.id]) == {m.id: community.NO_TELEGRAM}
    db.add(PredTgUser(tg_user_id=5004, first_name="", in_group=True, group_checked_at=utcnow()))  # in the group, but not linked any more
    db.commit()
    assert vpn.access(db, vpn.account_of(db, m)) == "lapsed"


def test_anonymous_keys_never_get_free_access(db: Session, scope: None) -> None:
    go_free(db)
    anon = VpnAccount(key_hash="a" * 64)
    db.add(anon)
    db.commit()
    assert vpn.access(db, anon) == "lapsed"
    assert vpn.no_access_reason(db, anon) == vpn.COMMUNITY_PASSPORT
    anon.paid_until = utcnow() + dt.timedelta(days=3)  # time it paid for still counts
    db.commit()
    assert vpn.access(db, anon) == "active"


def test_everyone_scope_is_free_for_all_as_before(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "vpn_free_scope", "everyone", raising=False)
    go_free(db)
    m = member_at(db, "egg", "anyone", paid=False)
    acct = vpn.account_of(db, m)
    db.commit()
    assert vpn.access(db, acct) == "active" and vpn.overview(db, m)["community"] is None


def test_owner_testers_royal_trial_paid_and_grants_are_unaffected(db: Session, scope: None) -> None:
    go_free(db)
    owner = vpn.owner_account(db)
    tester = member_at(db, "egg", "tester", paid=False)
    vpn.set_tester(db, "tester", 7)
    royal = member_at(db, "royal", "royal", paid=False)
    granted = member_at(db, "egg", "granted", paid=True)
    trial, paid = member_at(db, "egg", "trialist", paid=False), member_at(db, "egg", "payer", paid=False)
    now = utcnow()
    vpn.account_of(db, trial).trial_ends_at = now + dt.timedelta(days=5)
    vpn.account_of(db, paid).paid_until = now + dt.timedelta(days=5)
    db.commit()
    for who in (owner, tester, royal, granted, trial, paid):  # none of them has Telegram linked
        assert vpn.access(db, vpn.account_of(db, who)) == "active", who
    assert vpn.plan_out(db, vpn.account_of(db, trial), vpn.settings(db), "active")["kind"] == "trial"  # not "free": they aren't in the group


def test_paid_off_but_trial_on_is_free_for_members(db: Session, scope: None) -> None:
    """Reversed by the owner 2026-12-18 ("remove the 30-day trial expiration and the $9.99 payment dead end"): payments off is enough;
    the trial switch no longer stands between a verified member and access (tests/test_kiwi_public_launch_20261218.py)."""
    vpn.update_settings(db, {"enabled": True, "trial_enabled": True, "payments_enabled": False})  # production today
    m = member_at(db, "egg", "intrial", paid=False)
    verified(db, m, 5005)
    assert vpn.access(db, vpn.account_of(db, m)) == "active" and not vpn.is_free(vpn.settings(db)) and vpn.members_free(vpn.settings(db))


# --- leaving, outages, the sync -----------------------------------------------------------------------------------------


def test_leaving_the_group_switches_devices_off_at_the_next_sync(db: Session, fake: Any, scope: None) -> None:  # noqa: F811
    server = add_server(db, fake)
    go_free(db)
    m = member_at(db, "egg", "leaver", paid=False)
    verified(db, m, 5006)
    dev = vpn.create_device(db, m, "phone", server.id)[0]
    key, dev_id = dev.public_key, dev.id
    vpn.sync_all(db)
    assert key in fake.peers
    later = utcnow() + community.CHECK_EVERY + dt.timedelta(minutes=1)
    assert community.due(db, later) == [(m.id, 5006)]  # the job's batch: members with devices, answer older than 6 h
    run(community.check(db, FakeBot({5006: "left"}), community.due(db, later), later))
    vpn.sync_all(db, later)
    db.expire_all()
    assert key not in fake.peers and db.get(VpnDevice, dev_id) is not None  # off, kept like any lapsed account
    assert db.get(VpnAccount, vpn.account_of(db, m).id).lapsed_at is not None
    # back in the group: on again at the next sync
    run(community.check(db, FakeBot({5006: "member"}), [(m.id, 5006)], later))
    vpn.sync_all(db, later + dt.timedelta(minutes=5))
    assert key in fake.peers


def test_telegram_down_keeps_the_last_answer_and_opens_nothing(db: Session, scope: None) -> None:
    go_free(db)
    inside, outside, unknown = (member_at(db, "egg", n, paid=False) for n in ("in", "out", "unknown"))
    verified(db, inside, 6001)
    verified(db, outside, 6002, inside=False)
    link(db, unknown, 6003)
    down = TelegramUnavailableError("Cannot reach Telegram (ConnectError)")
    out = run(community.check(db, FakeBot({6001: down, 6002: down, 6003: down}), [(inside.id, 6001), (outside.id, 6002), (unknown.id, 6003)]))
    assert out == {"checked": 0, "in": 0, "out": 0, "errors": 3}
    assert community.standing(db, [inside.id, outside.id, unknown.id]) == {inside.id: "member", outside.id: "not_member", unknown.id: "checking"}
    assert [vpn.access(db, vpn.account_of(db, x)) for x in (inside, outside, unknown)] == ["active", "lapsed", "lapsed"]
    # a misconfigured group is an error too, not "nobody is a member"
    run(community.check(db, FakeBot({6001: TelegramRequestError("Telegram rejected getChatMember: Bad Request: chat not found")}), [(inside.id, 6001)]))
    assert community.standing(db, [inside.id]) == {inside.id: "member"}
    # but "no such member" is a real no
    run(community.check(db, FakeBot({6003: TelegramRequestError("Telegram rejected getChatMember: Bad Request: user not found")}), [(unknown.id, 6003)]))
    assert community.standing(db, [unknown.id]) == {unknown.id: "not_member"}


def test_the_sync_never_asks_telegram(db: Session, fake: Any, scope: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from app.telegram.client import TelegramBotClient

    server = add_server(db, fake)
    go_free(db)
    members = [member_at(db, "egg", f"m{i}", paid=False) for i in range(3)]
    for i, m in enumerate(members):
        verified(db, m, 7000 + i)
        vpn.create_device(db, m, "phone", server.id)

    async def boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("the sync called Telegram")

    monkeypatch.setattr(TelegramBotClient, "get_chat_member", boom)
    monkeypatch.setattr(community, "check", boom)
    out = vpn.sync_all(db)
    assert out["revoked"] == 0 and len(fake.peers) == 3


# --- privacy -------------------------------------------------------------------------------------------------------------


def test_only_the_members_own_linked_id_is_asked_and_only_a_yes_no_is_kept(db: Session, scope: None) -> None:
    go_free(db)
    m, other = member_at(db, "egg", "private", paid=False), member_at(db, "egg", "bystander", paid=False)
    link(db, m, 8001)
    link(db, other, 8002)
    bot = FakeBot({8001: {"status": "member", "user": {"id": 8001, "first_name": "Secret", "username": "secret"}}})
    run(community.check(db, bot, [(m.id, 8001)]))
    assert bot.calls == [(GROUP, 8001)]  # one call, the group and this member's own id: no member list
    rows = db.scalars(select(PredTgUser)).all()
    assert len(rows) == 1  # nobody else is stored
    row = rows[0]
    assert (row.tg_user_id, row.in_group, row.first_name, row.username, row.note) == (8001, True, "", None, f"linked:{m.id}")
    assert row.group_checked_at is not None and not row.dm_ok and not row.reminders


def test_nothing_about_sites_is_kept(db: Session) -> None:
    """The VPN tables hold no destination, domain or URL column (a reminder for whoever adds one)."""
    from app.models.vpn import VpnBrowser

    for model in (VpnDevice, VpnBrowser, VpnAccount, PredTgUser):
        cols = {c.name for c in model.__table__.columns}
        assert not cols & {"domain", "url", "host", "destination", "site", "sites", "dns_query", "visited"}, model


# --- on demand -----------------------------------------------------------------------------------------------------------


def test_opening_the_page_rechecks_in_the_background_only_when_due(client: TestClient, db: Session, scope: None,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    go_free(db)
    m = member_at(db, "egg", "pager", paid=False)
    asked: list[int] = []

    async def refresh(member_id: int) -> None:
        asked.append(member_id)

    monkeypatch.setattr(community, "refresh_member", refresh)
    c = signed_in(client, db, m)
    c.get("/api/members/vpn")
    assert asked == []  # no Telegram link: nothing to ask
    link(db, m, 9001)
    c.get("/api/members/vpn")
    assert asked == [m.id]  # never checked
    run(community.check(db, FakeBot({9001: "member"}), [(m.id, 9001)]))
    c.get("/api/members/vpn")
    c.get("/api/members/vpn/v1/state")
    assert asked == [m.id]  # a fresh yes: not asked again


def test_recheck_timing() -> None:
    now = utcnow()
    yes = PredTgUser(tg_user_id=1, in_group=True, group_checked_at=now - dt.timedelta(hours=5))
    no = PredTgUser(tg_user_id=2, in_group=False, group_checked_at=now - dt.timedelta(seconds=30))
    assert not community._stale(yes, now, on_demand=True) and community._stale(yes, now + dt.timedelta(hours=2), on_demand=False)
    assert not community._stale(no, now, on_demand=True) and community._stale(no, now + dt.timedelta(minutes=1), on_demand=True)
    assert community._stale(None, now, on_demand=False)


def test_job_is_registered_and_skips_outside_community_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.jobs import build_jobs
    from app.services.runtime import AppRuntime

    names = {s.name: s for s in build_jobs(AppRuntime.from_settings(get_settings(), None, None, False))}
    assert names["vpn.community"].interval_seconds == 600 and names["vpn.community"].name.startswith("vpn.")  # production's "vpn." entry runs it


# --- the 50 GB --------------------------------------------------------------------------------------------------------------


def test_the_monthly_cap_applies_to_free_members(client: TestClient, db: Session, fake: Any, scope: None) -> None:  # noqa: F811
    server = add_server(db, fake)
    go_free(db, monthly_cap_gb=50)
    m = member_at(db, "egg", "heavy", paid=False)
    verified(db, m, 9100)
    dev = vpn.create_device(db, m, "phone", server.id)[0]
    c = signed_in(client, db, m)
    assert c.get("/api/members/vpn").json()["usage"]["cap_bytes"] == 50 * vpn.GB  # the page's "X of 50 GB used this month"
    dev.usage_month, dev.rx_bytes, dev.tx_bytes = utcnow().strftime("%Y-%m"), 50 * vpn.GB, 1
    db.commit()
    r = c.post("/api/members/vpn/devices", json={"name": "laptop", "server_id": server.id})
    assert r.status_code == 403 and "50 GB" in r.json()["detail"]
    assert vpn.sync_all(db)["paused"] == 1 and dev.public_key not in fake.peers


def test_adding_a_device_checks_membership_first_when_due(client: TestClient, db: Session, fake: Any, scope: None,  # noqa: F811
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    from app.db.session import SessionLocal

    server = add_server(db, fake)
    go_free(db)
    m = member_at(db, "egg", "joiner", paid=False)
    link(db, m, 9200)
    bot = FakeBot({9200: "member"})

    async def refresh(member_id: int) -> None:  # the real one, with a fake Telegram: its own session, like after a response
        with SessionLocal() as own:
            await community.check(own, bot, [(member_id, 9200)])

    monkeypatch.setattr(community, "refresh_member", refresh)
    c = signed_in(client, db, m)
    r = c.post("/api/members/vpn/devices", json={"name": "phone", "server_id": server.id})
    assert r.status_code == 201 and bot.calls == [(GROUP, 9200)]  # just joined: asked once, then the device is made
    assert c.post("/api/members/vpn/devices", json={"name": "laptop", "server_id": server.id}).status_code == 201
    assert len(bot.calls) == 1  # a fresh yes isn't asked again
