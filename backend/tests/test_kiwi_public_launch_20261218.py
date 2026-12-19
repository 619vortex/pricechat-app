"""Public launch rules (owner, 2026-12-18).

(b) No trial expiry and no $9.99 dead end: while payments aren't live, a verified @thepricechat member gets the 50 GB monthly allowance
    with no payment and no end date, reset on the 1st, enforced at 50 GB; leaving the group ends it at the next membership check
    (the grace period: a "yes" is re-checked every 6 h, so access ends 0-6 h after leaving; devices are switched off and kept 30 days,
    so rejoining turns them back on). The payment code stays, switched off.
(c) KIWI_SERVICES_MODE=live shows only verified services: an AI service is "available" only when stored as available AND the customer
    worker is online for it; otherwise it is Coming Soon with Notify me. Every AI service starts as Coming Soon."""

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.kiwi import jobs, registry
from app.models.predictions import PredTgUser
from app.models.vpn import VpnDevice
from app.vpn import community, promo, tg
from app.vpn import service as vpn
from tests.test_vpn import FakeNode, fake  # noqa: F401
from tests.test_vpn_telegram_20261217 import TG, UID, live, path, registered, run, tap, url_of  # noqa: F401
from tests.test_vpn_telegram_20261217 import add_server

GB = vpn.GB


def prod_like(db: Session, fake: FakeNode) -> Any:  # noqa: F811
    """Production's 12-17 settings: open, payments OFF, the trial switch still ON, cap 50 GB."""
    de = add_server(db, fake, "Falkenstein")
    vpn.update_settings(db, {"enabled": True, "trial_enabled": True, "payments_enabled": False, "monthly_cap_gb": 50})
    return de


# --- (b) no expiry, no payment screen -----------------------------------------------------------------------------------------


def test_member_gets_access_with_the_trial_switch_on_and_it_never_expires(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    prod_like(db, fake)
    t = TG({UID: "member"})
    m = registered(db, t)
    acct = vpn.account_of(db, m)
    s = vpn.settings(db)
    assert vpn.members_free(s) and vpn.access(db, acct) == "active"
    plan = vpn.plan_out(db, acct, s, "active")
    assert plan == {"kind": "free", "until": None, "days_left": None}  # no end date
    assert vpn.access(db, acct, now=utcnow() + dt.timedelta(days=400)) == "active"
    assert vpn.trial_unavailable(db, acct, s)[0] == "has_access"  # nothing to start, nothing to expire
    screen = tg.dashboard_screen(db, m, acct)[0]
    assert "✅ Active" in screen and "$" not in screen and "trial" not in screen.lower() and "free" not in screen.lower()
    pub = client.get("/api/members/vpn/public").json()
    assert pub["free"] is True and pub["payments"] is False and pub["billing"] is None and pub["community"]["cap_gb"] == 50


def test_an_old_expired_trial_is_not_a_dead_end(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    prod_like(db, fake)
    m = registered(db, TG({UID: "member"}))
    acct = vpn.account_of(db, m)
    acct.trial_started_at = utcnow() - dt.timedelta(days=40)
    acct.trial_ends_at = utcnow() - dt.timedelta(days=10)
    db.commit()
    assert vpn.access(db, acct) == "active" and vpn.eligibility(db, acct) == (True, None)
    reason = vpn.no_access_reason(db, acct)  # what someone without access would read: join the group, never pay
    assert "9.99" not in reason and "pay" not in reason.lower()


def test_payment_code_is_kept_but_off(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "vpn_payments_public", False, raising=False)  # production: unset
    monkeypatch.setattr(get_settings(), "vpn_free_scope", "community", raising=False)
    s = vpn.settings(db)
    assert not s.payments_enabled and not vpn.payments_live(s) and not vpn.can_pay(s)
    s.payments_enabled = True  # payments in test mode (VPN_PAYMENTS_PUBLIC unset): still free for everyone else
    assert vpn.members_free(s) and vpn.payments_test_mode(s)


def test_cap_is_enforced_at_50_gb_and_resets_on_the_first(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de = prod_like(db, fake)
    m = registered(db, TG({UID: "member"}))
    dev, _, _ = vpn.create_device(db, m, "phone", de.id, via="bot")
    now = dt.datetime(2027, 1, 20, 12, tzinfo=dt.timezone.utc)
    dev.usage_month, dev.rx_bytes, dev.tx_bytes = "2027-01", 49 * GB, GB - 1
    db.commit()
    assert vpn.enforce_caps(db, now)["paused"] == 0 and dev.public_key in fake.peers  # 1 byte under 50 GB: still on
    dev.tx_bytes += 1
    db.commit()
    assert vpn.enforce_caps(db, now)["paused"] == 1 and dev.public_key not in fake.peers
    assert vpn._aware(db.get(VpnDevice, dev.id).paused_until) == dt.datetime(2027, 2, 1, tzinfo=dt.timezone.utc)
    with pytest.raises(vpn.VpnError, match="50 GB"):
        vpn.device_precheck(db, m, "tablet", de.id)
    feb = dt.datetime(2027, 2, 1, 0, 5, tzinfo=dt.timezone.utc)  # the 1st: a new month, nothing used yet
    assert vpn.account_usage(db, dev.account_id, feb) == 0
    assert vpn.enforce_caps(db, feb)["resumed"] == 1 and dev.public_key in fake.peers
    assert vpn.access(db, vpn.account_of(db, m), now=feb) == "active"


def test_leaving_the_group_ends_access_after_the_grace_period_and_rejoining_restores_it(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de = prod_like(db, fake)
    m = registered(db, TG({UID: "member"}))
    dev, _, _ = vpn.create_device(db, m, "phone", de.id, via="bot")
    row = db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == UID))
    checked = vpn._aware(row.group_checked_at)
    # grace: a "yes" is trusted for CHECK_EVERY (6 h); the vpn.community job asks again only after that
    assert community.CHECK_EVERY == dt.timedelta(hours=6)
    assert community.due(db, checked + dt.timedelta(hours=5)) == []
    assert community.due(db, checked + dt.timedelta(hours=6, minutes=1)) == [(m.id, UID)]
    run(community.check(db, TG({UID: "left"}), [(m.id, UID)]))  # the job's answer after they left
    vpn.sync_all(db)
    assert vpn.access(db, vpn.account_of(db, m)) == "lapsed" and dev.public_key not in fake.peers
    assert db.get(VpnDevice, dev.id) is not None  # kept (KEEP_LAPSED, 30 days)
    run(community.check(db, TG({UID: "member"}), [(m.id, UID)]))  # back in the group
    vpn.sync_all(db)
    assert dev.public_key in fake.peers and vpn.access(db, vpn.account_of(db, m)) == "active"


# --- (a) every public server is offered, nothing hard-coded -----------------------------------------------------------------


def test_three_public_servers_are_all_offered(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de = prod_like(db, fake)
    fi = add_server(db, fake, "Helsinki 1")
    us = add_server(db, fake, "United States (Ashburn)")
    fi.country_code, us.country_code = "FI", "US"
    db.commit()
    assert tg.countries_line(db) == "🇩🇪 Germany · 🇫🇮 Finland · 🇺🇸 United States"
    m = registered(db, TG({UID: "member"}))
    words = " ".join(b["text"] for r in tg.location_screen(db, vpn.account_of(db, m))[1] for b in r)
    assert "Germany" in words and "Finland" in words and "United States" in words
    assert "United States" in " ".join(promo._vpn_lines(db))
    from app.vpn import launch

    assert {r["country_code"] for r in launch.server_metrics(db)} == {"DE", "FI", "US"}
    us.testers_only = True  # a server kept out of the launch disappears from members' lists
    db.commit()
    assert "United States" not in tg.countries_line(db)
    assert de.id


# --- (c) only verified services in live mode ----------------------------------------------------------------------------------


@pytest.fixture
def services_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "live", raising=False)


def test_in_live_mode_every_ai_service_starts_as_coming_soon(db: Session, services_live: None, live: None) -> None:
    st = registry.statuses(db)
    assert st["vpn"] == "available" and st["account"] == "available"
    assert {k: st[k] for k in ("ai", "sec", "docs", "images", "audio", "video", "stocks")} == {k: "soon" for k in ("ai", "sec", "docs", "images", "audio", "video", "stocks")}
    assert promo.ai_public(db) == []  # nothing AI is ever promoted


def test_available_needs_the_stored_status_and_the_worker_online(db: Session, services_live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    online: set[str] = {"ai.chat"}
    monkeypatch.setattr(jobs, "online_kinds", lambda db, now=None: set(online))
    monkeypatch.setattr(jobs, "kind_online", lambda db, kind, now=None: kind in online)
    with pytest.raises(registry.StatusError):
        registry.set_status(db, "ai", "available")  # no owner confirmation
    with pytest.raises(registry.StatusError):
        registry.set_status(db, "sec", "available", confirm_public=True)  # its worker kind isn't online
    with pytest.raises(registry.StatusError):
        registry.set_status(db, "stocks", "available", confirm_public=True)  # not built at all
    registry.set_status(db, "ai", "available", confirm_public=True)
    db.commit()
    assert registry.status(db, "ai") == "available" and registry.available(db, "ai") and promo.ai_public(db) == ["ai"]
    online.clear()  # the worker goes offline: Coming Soon again, by itself, until it's back
    assert registry.status(db, "ai") == "soon" and not registry.available(db, "ai") and registry.statuses(db)["ai"] == "soon"
    assert promo.ai_public(db) == []
    registry.set_status(db, "images", "preview")  # preview (the owner's testing) isn't public and doesn't need the worker
    db.commit()
    assert registry.status(db, "images") == "preview" and not registry.available(db, "images")
    online.add("ai.chat")
    assert registry.available(db, "ai")
