"""KiwiVPN go-live (owner, 2026-12-18): REAL active-user analytics and the "Live readiness" checklist.

- genuine users only: the owner's Admin account, the owner's own Passport (the owner-alert Telegram id), testers and review seats are
  never in DAU / WAU / MAU, connected now, registrations, the funnel, the Kiwi Services numbers or the public promo;
- an account counts once a day however many devices or servers it used (no double counting);
- a clash writing vpn_active_days never breaks the sync's session (SAVEPOINT);
- retention D1 / D7 from first genuine day;
- the public promo shows nothing below its floors (10 registered, 5 used today), never a zero;
- the readiness checklist: settings, locations, sync freshness, capacity, the Helsinki wg1 guard, the owner's real-phone test, jobs."""

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.kiwi import ledger
from app.models.members import Member
from app.models.vpn import VpnAccount, VpnActiveDay, VpnDevice, VpnServer, VpnTgEvent
from app.tradingos import bot
from app.vpn import launch, promo, readiness, tg
from app.vpn import service as vpn
from tests.test_vpn import FakeNode, fake  # noqa: F401
from tests.test_vpn_telegram_20261217 import OTHER, OWNER_UID, TG, UID, live, open_community, owner_chat, registered, run  # noqa: F401


def _use(db: Session, acct_id: int, server_id: int, now: dt.datetime, name: str = "phone") -> VpnDevice:
    """A device row that the sync saw in use now (a handshake): what sync_server writes, without a second fake agent."""
    n = db.scalar(select(func.count()).select_from(VpnDevice)) or 0
    dev = VpnDevice(account_id=acct_id, server_id=server_id, name=f"{name}{n}", public_key=f"k{n}".ljust(44, "A"), ip=f"10.66.9.{n + 2}",
                    usage_month=now.strftime("%Y-%m"), rx_bytes=1000, tx_bytes=100, last_handshake=now, created_via="bot")
    db.add(dev)
    db.commit()
    launch.mark_active(db, {acct_id}, now)
    db.commit()
    return dev


def _people(db: Session, t: TG) -> dict[str, Any]:
    """A genuine member, the owner's own Passport (linked to the owner-alert chat id), a tester and a review seat; each with an account."""
    owner_chat(db)
    t.members[OWNER_UID] = "member"
    real = registered(db, t, UID)
    own = registered(db, t, OWNER_UID)
    tester = registered(db, t, OTHER)
    tacct = vpn.account_of(db, tester)
    tacct.tester_until = utcnow() + dt.timedelta(days=7)
    t.members[7003] = "member"
    seat = registered(db, t, 7003)
    db.get(Member, seat.id).review_seat = True
    admin = vpn.owner_account(db)
    db.commit()
    return {"real": vpn.account_of(db, real), "own": vpn.account_of(db, own), "tester": tacct, "seat": vpn.account_of(db, seat), "admin": admin}


def test_internal_accounts_are_never_counted(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, fi = open_community(db, fake)
    t = TG()
    p = _people(db, t)
    now = utcnow()
    for k in ("real", "own", "tester", "seat", "admin"):
        _use(db, p[k].id, de.id, now)
    skip = launch.internal(db, now)
    assert skip["accounts"] == {p[k].id for k in ("own", "tester", "seat", "admin")} and OWNER_UID in skip["tg"]
    assert launch.active_users(db, 1, now) == 1 and launch.active_users(db, 30, now) == 1 and launch.connected_now(db, now) == 1
    assert launch.registered(db)["accounts"] == 1
    assert db.scalar(select(func.count()).select_from(VpnActiveDay)) == 5  # rows are still written: the owner's test shows in readiness
    r = client.get("/api/vpn/admin/telegram").json()
    assert r["active"] == {"dau": 1, "wau": 1, "mau": 1, "connected_now": 1}
    assert r["registered"]["total"] == 1 and r["registered"]["via_bot"] == 1 and r["registered"]["per_day"][-1]["registrations"] == 1
    assert r["registered"]["per_day"][-1]["active"] == 1 and r["internal"]["accounts"] == 4 and r["internal"]["active_today"] == 4
    assert r["funnel"]["registered"] <= 1
    assert r["bandwidth"]["genuine_bytes"] == 1100 and r["bandwidth"]["total_bytes"] >= 1100
    # Kiwi Services' numbers (and so the promo's) use the same definition
    assert ledger.active_members(db, 1, now) == 1 and ledger.registered(db)["accounts"] == 1


def test_one_account_counts_once_across_devices_and_servers(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, fi = open_community(db, fake)
    t = TG()
    m = registered(db, t, UID)
    acct = vpn.account_of(db, m)
    now = utcnow()
    _use(db, acct.id, de.id, now, "phone")
    _use(db, acct.id, fi.id, now, "laptop")
    _use(db, acct.id, fi.id, now + dt.timedelta(minutes=5), "tablet")
    assert db.scalar(select(func.count()).select_from(VpnActiveDay)) == 1
    assert launch.active_users(db, 1, now) == 1 and launch.connected_now(db, now) == 1
    assert db.scalar(select(func.count()).select_from(VpnTgEvent).where(VpnTgEvent.kind == "first_connect")) == 1


def test_a_clash_writing_active_days_never_breaks_the_sync(db: Session, live: None, fake: FakeNode, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    de, _ = open_community(db, fake)
    m = registered(db, TG(), UID)
    acct = vpn.account_of(db, m)
    now = utcnow()
    db.add(VpnActiveDay(day=now.date(), account_id=acct.id))
    db.commit()

    def clash(db: Session, ids: set[int], now: dt.datetime, day: dt.date) -> int:  # another process wrote the same day first
        db.add(VpnActiveDay(day=day, account_id=acct.id))
        db.flush()
        return 1

    monkeypatch.setattr(launch, "_mark_active", clash)
    de.name = "Renamed"  # a change the sync made before the metrics
    assert launch.mark_active(db, {acct.id}, now) == 0
    db.commit()  # the session is still usable: the clash was rolled back to its savepoint only
    assert db.get(VpnServer, de.id).name == "Renamed" and db.scalar(select(func.count()).select_from(VpnActiveDay)) == 1


def test_retention_d1_d7_from_the_first_genuine_day(db: Session) -> None:
    accts = [VpnAccount(member_id=None) for _ in range(4)]
    db.add_all(accts)
    db.commit()
    today = dt.date(2026, 12, 20)
    now = dt.datetime(2026, 12, 20, 12, tzinfo=dt.timezone.utc)
    days = {accts[0].id: [0, 1, 7], accts[1].id: [0], accts[2].id: [5, 6], accts[3].id: [10]}  # days before today, reversed below
    for a, offs in days.items():
        for o in offs:
            db.add(VpnActiveDay(day=today - dt.timedelta(days=10 - o), account_id=a))
    db.commit()
    r = launch.retention(db, now, exclude=set())
    # D1 cohort: first day <= yesterday: a0 (D0 = -10, back -9), a1 (-10), a2 (-5, back -4); a3 started today
    assert r["d1"] == {"cohort": 3, "retained": 2, "rate": round(2 / 3, 4)}
    # D7 cohort: first day <= 7 days ago: a0 (back on -3), a1
    assert r["d7"] == {"cohort": 2, "retained": 1, "rate": 0.5}
    assert launch.retention(db, now, exclude={a.id for a in accts})["d1"] == {"cohort": 0, "retained": 0, "rate": None}


def test_promo_shows_nothing_below_its_floors(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, _ = open_community(db, fake)
    t = TG()
    owner_chat(db)
    t.members[OWNER_UID] = "member"
    registered(db, t, OWNER_UID)  # the owner's own registration is never a public number
    now = utcnow()
    accts = []
    for i in range(10):
        t.members[8000 + i] = "member"
        accts.append(vpn.account_of(db, registered(db, t, 8000 + i)))
    assert launch.registered(db)["eligible"] == 10
    assert promo.vpn_numbers(db, now) == [("10", "members registered")]  # nobody used it today: no "0 used today"
    for a in accts[:4]:
        launch.mark_active(db, {a.id}, now)
    db.commit()
    assert promo.vpn_numbers(db, now) == [("10", "members registered")]  # 4 is below the floor of 5
    launch.mark_active(db, {accts[4].id}, now)
    db.commit()
    assert promo.vpn_numbers(db, now) == [("10", "members registered"), ("5", "used Vortex VPN today")]
    vpn.account_of(db, db.get(Member, accts[9].member_id)).status = "blocked"
    db.commit()
    assert promo.vpn_numbers(db, now) == []  # 9 genuine: below 10, nothing at all


def _ready(db: Session) -> dict[str, dict[str, str]]:
    return {c["key"]: c for c in launch.admin_report(db)["readiness"]["checks"]}


def test_readiness_checklist(client: TestClient, db: Session, live: None, fake: FakeNode, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "scheduler_enabled", True, raising=False)  # production runs the vpn.* jobs
    monkeypatch.setattr(get_settings(), "scheduler_only_jobs", "vpn.", raising=False)
    monkeypatch.setattr(get_settings(), "scheduler_disabled_jobs", "", raising=False)
    de, fi = open_community(db, fake)
    fi.enabled = False  # one fake agent behind both test servers (test_vpn_telegram_20261217.py)
    db.commit()
    vpn.sync_all(db)
    fi.enabled = True
    fi.online, fi.last_seen = True, utcnow()
    db.commit()
    c = _ready(db)
    assert c["mode"]["status"] == "pass" and c["open"]["status"] == "pass" and c["community_free"]["status"] == "pass"
    assert c["cap"]["status"] == "pass" and c["devices"]["status"] == "pass" and c["locations"]["status"] == "pass"
    assert c[f"sync:{de.id}"]["status"] == "pass" and c[f"capacity:{de.id}"]["status"] == "pass"
    assert c["owner_test"]["status"] == "warn" and "Germany, Finland" in c["owner_test"]["detail"]
    assert c[f"traffic:{de.id}"]["status"] == "warn" and c["agent_version"]["status"] == "info"
    r = client.get("/api/vpn/admin/telegram").json()
    assert r["readiness"]["ready"] is True and r["retention"]["d1"]["rate"] is None
    # the switches that would break a member's journey are failures
    vpn.update_settings(db, {"trial_enabled": True})  # the trial switch no longer blocks members (owner 12-18)
    assert _ready(db)["community_free"]["status"] == "pass" and "trial switch is on" in _ready(db)["community_free"]["detail"]
    monkeypatch.setattr(get_settings(), "vpn_payments_public", True, raising=False)
    vpn.update_settings(db, {"monthly_cap_gb": 0, "payments_enabled": True})
    c = _ready(db)
    assert c["cap"]["status"] == "fail" and c["community_free"]["status"] == "fail"
    assert launch.admin_report(db)["readiness"]["ready"] is False
    vpn.update_settings(db, {"monthly_cap_gb": 50, "trial_enabled": False, "payments_enabled": False})
    # a stale sync, a full server, an extra public country
    de.last_seen = utcnow() - dt.timedelta(minutes=40)
    us = vpn.add_server(db, {"name": "Amsterdam", "region": "NL", "country_code": "nl", "agent_url": "https://198.51.100.7:8443", "agent_token": "t" * 40,
                             "cert_sha256": "AB" * 32, "capacity": 250})
    us.online, us.last_seen = True, utcnow()
    db.commit()
    c = _ready(db)
    assert c[f"sync:{de.id}"]["status"] == "fail" and c["locations"]["status"] == "warn" and "NL" in c["locations"]["detail"]
    assert c[f"capacity:{us.id}"]["status"] == "warn"  # 250 is above the 150 suggested for a 1-vCPU server
    # Helsinki: customers must be on wg1 (51821); any other port fails (the owner's personal wg0 must never be synced)
    fi.agent_url, fi.listen_port = "https://2.29.149.29:8443", 51821
    db.commit()
    assert _ready(db)[f"shared_port:{fi.id}"]["status"] == "pass"
    fi.listen_port = 51820
    db.commit()
    assert _ready(db)[f"shared_port:{fi.id}"]["status"] == "fail"


def test_owner_real_phone_test_is_recognised(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, fi = open_community(db, fake)
    fi.country_code = "FI"
    db.commit()
    t = TG()
    owner_chat(db)
    t.members[OWNER_UID] = "member"
    own = vpn.account_of(db, registered(db, t, OWNER_UID))
    now = utcnow()
    _use(db, own.id, de.id, now)
    assert _ready(db)["owner_test"]["status"] == "warn" and "Finland" in _ready(db)["owner_test"]["detail"]
    _use(db, own.id, fi.id, now)
    assert _ready(db)["owner_test"]["status"] == "pass"
    assert launch.active_users(db, 1, now) == 0  # the owner's own test is never a user


def test_jobs_check_reads_this_servers_job_filter(db: Session, live: None, fake: FakeNode, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    open_community(db, fake)
    monkeypatch.setattr(get_settings(), "scheduler_enabled", True, raising=False)
    monkeypatch.setattr(get_settings(), "scheduler_only_jobs", "vpn.,kiwi.", raising=False)
    monkeypatch.setattr(get_settings(), "scheduler_disabled_jobs", "", raising=False)
    assert _ready(db)["jobs"]["status"] == "pass"
    monkeypatch.setattr(get_settings(), "scheduler_disabled_jobs", "vpn.promo", raising=False)
    assert _ready(db)["jobs"]["status"] == "warn"
    monkeypatch.setattr(get_settings(), "scheduler_only_jobs", "kiwi.", raising=False)
    assert _ready(db)["jobs"]["status"] == "fail"
    assert readiness.JOBS == ("vpn.sync", "vpn.community", "vpn.promo")


def test_bot_flow_from_promo_click_to_first_connection_is_counted_once(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, fi = open_community(db, fake)
    fi.enabled = False
    db.commit()
    t = TG({UID: "member"})
    run(bot.handle_command(db, t, UID, UID, "/start vpn_promo"))
    m = registered(db, t, UID)
    dev, _, _ = vpn.create_device(db, m, "phone", de.id, via="bot")
    now = utcnow()
    fake.peers[dev.public_key].update({"rx_bytes": 10, "tx_bytes": 10, "latest_handshake": int(now.timestamp())})
    vpn.sync_all(db, now)
    rep = launch.admin_report(db, now)
    assert rep["funnel"]["clicked"] == 1 and rep["funnel"]["registered"] == 1 and rep["funnel"]["first_connect"] == 1
    assert rep["active"]["dau"] == 1 and "50 GB" in tg.dashboard_screen(db, m, vpn.account_of(db, m))[0]


# --- the conversion funnel, cohorts by registration day, per-server metrics (owner 2026-12-18) --------------------------------------


def test_conversion_funnel_every_stage_genuine_only(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, fi = open_community(db, fake)
    fi.enabled = False
    db.commit()
    t = TG({UID: "member", OTHER: "member"})
    owner_chat(db)
    t.members[OWNER_UID] = "member"
    for uid in (UID, OTHER, OWNER_UID):
        run(bot.handle_command(db, t, uid, uid, "/vpn"))
    registered(db, t, UID)
    registered(db, t, OTHER)
    registered(db, t, OWNER_UID)
    from tests.test_vpn_telegram_20261217 import path, tap, url_of

    for uid in (UID, OWNER_UID):
        link = path(url_of(tap(db, t, uid, "vpn:setup:android"), "Get my config"))
        assert client.get(link).status_code == 200 and client.get(link).status_code == 200  # opened twice: one person
        assert client.post(link).status_code == 201
    dev = db.scalar(select(VpnDevice).where(VpnDevice.account_id == vpn.account_of(db, tg.member_of(db, UID)).id))
    now = utcnow()
    fake.peers[dev.public_key].update({"rx_bytes": 10, "tx_bytes": 10, "latest_handshake": int(now.timestamp())})
    vpn.sync_all(db, now)
    st = {x["stage"]: x["people"] for x in launch.conversion(db, now)["stages"]}
    assert st == {"opened": 2, "registered": 2, "link": 1, "page": 1, "configured": 1, "connected": 1}  # the owner is never in it
    r = client.get("/api/vpn/admin/telegram").json()
    assert r["conversion"]["per_day"][-1]["opened"] == 2 and r["conversion"]["per_day"][-1]["connected"] == 1
    assert [x["stage"] for x in r["conversion"]["stages"]] == ["opened", "registered", "link", "page", "configured", "connected"]
    assert r["conversion"]["stages"][1]["from_previous"] == 1.0 and r["conversion"]["stages"][2]["from_previous"] == 0.5
    assert r["active"]["dau"] == 1  # the funnel is separate: opening /vpn twice never made anyone "active"


def test_retention_cohorts_by_registration_day(db: Session) -> None:
    now = dt.datetime(2026, 12, 31, 12, tzinfo=dt.timezone.utc)
    today = now.date()
    ms = []
    for i in range(3):
        m = Member(public_id=f"p{i}", username=f"u{i}", username_key=f"u{i}")
        db.add(m)
        db.flush()
        ms.append(m)
    regs = [today - dt.timedelta(days=30), today - dt.timedelta(days=30), today - dt.timedelta(days=3)]
    accts = [VpnAccount(member_id=m.id, created_at=dt.datetime.combine(r, dt.time(9), tzinfo=dt.timezone.utc)) for m, r in zip(ms, regs)]
    db.add_all(accts)
    db.flush()
    for a, offs in ((accts[0], (0, 1, 7, 30)), (accts[1], (0, 1)), (accts[2], (1,))):
        r = a.created_at.date()
        for o in offs:
            db.add(VpnActiveDay(day=r + dt.timedelta(days=o), account_id=a.id))
    db.commit()
    c = launch.cohorts(db, now, exclude=set(), days=31)
    assert c["d1"] == {"cohort": 3, "returned": 3, "rate": 1.0}
    assert c["d7"] == {"cohort": 2, "returned": 1, "rate": 0.5} and c["d30"] == {"cohort": 2, "returned": 1, "rate": 0.5}
    row = next(x for x in c["cohorts"] if x["day"] == regs[0].isoformat())
    assert row == {"day": regs[0].isoformat(), "registered": 2, "connected": 2, "d1": 2, "d7": 1, "d30": 1}
    late = next(x for x in c["cohorts"] if x["day"] == regs[2].isoformat())
    assert late["d1"] == 1 and late["d7"] is None and late["d30"] is None  # not measurable yet: None, never 0


def test_server_metrics_capacity_and_bandwidth_per_day(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, fi = open_community(db, fake)
    t = TG()
    a = vpn.account_of(db, registered(db, t, UID))
    owner_chat(db)
    t.members[OWNER_UID] = "member"
    own = vpn.account_of(db, registered(db, t, OWNER_UID))
    now = dt.datetime.combine(utcnow().date(), dt.time(12), tzinfo=dt.timezone.utc)
    if now.day == 1:
        now += dt.timedelta(days=1)
    _use(db, a.id, de.id, now)
    _use(db, a.id, fi.id, now - dt.timedelta(hours=1))
    _use(db, own.id, de.id, now)
    launch.record_traffic(db, now - dt.timedelta(days=1))  # yesterday's month-to-date (same rows: what was there by then)
    db.commit()
    d = db.scalar(select(VpnDevice).where(VpnDevice.account_id == a.id, VpnDevice.server_id == de.id))
    d.rx_bytes += 5_000_000
    db.commit()
    launch.record_traffic(db, now)
    db.commit()
    rows = {r["id"]: r for r in launch.server_metrics(db, now)}
    assert rows[de.id]["active_today"] == 1 and rows[de.id]["connected_now"] == 1 and rows[de.id]["live_tunnels"] == 2  # the owner is load, not a user
    assert rows[fi.id]["active_today"] == 1 and rows[fi.id]["connected_now"] == 0
    assert rows[de.id]["devices"] == 2 and rows[de.id]["safe_devices"] == 100 and rows[de.id]["devices_left"] == 98  # capacity 100 < 150
    assert rows[de.id]["concurrent_left"] == launch.SAFE_CONCURRENT - 2
    assert rows[de.id]["bytes_today"] == 5_000_000 and rows[de.id]["bytes_month"] == 2 * 1100 + 5_000_000
    assert rows[de.id]["allowance_gb"] == 20000 and rows[de.id]["allowance_assumed"] is True
    assert rows[de.id]["per_day"][-3]["bytes"] is None  # a day that wasn't recorded: unknown, not 0


def test_windows_and_phone_onboarding_paths(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    from tests.test_vpn_telegram_20261217 import path, tap, url_of

    open_community(db, fake)
    t = TG()
    registered(db, t, UID)
    win = tap(db, t, UID, "vpn:setup:windows")
    assert url_of(win, "Vortex VPN for Windows") == "https://pricechat.live/downloads/KiwiVPN-Setup.exe" and "signed installer" in win[2]
    wg = tap(db, t, UID, "vpn:setup:wgwin")
    assert "Windows PC" in wg[2] and "Import tunnel(s) from file" in wg[2]
    link = path(url_of(wg, "Get my config"))
    page = client.get(link).text
    assert "Get WireGuard for Windows" in page and "wireguard.com/install" in page
    done = client.post(link).text
    assert "Import tunnel(s) from file" in done and "download=" in done
    ios = path(url_of(tap(db, t, UID, "vpn:setup:ios"), "Get my config"))
    assert "Open in Safari" in client.get(ios).text  # Telegram's in-app browser may not save files: said BEFORE the one-time press
