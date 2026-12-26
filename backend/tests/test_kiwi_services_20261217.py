"""Kiwi Services, step 1 (owner, 2026-12-17): app/kiwi/ (registry, ledger, cards, tg, notify, admin), the promo's services slot, and
the Vortex customer-token separation (a customer token can never see an owner "ask" job)."""

import datetime as dt
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config.settings import Settings, get_settings
from app.kiwi import cards, ledger, notify, registry
from app.kiwi import tg as ktg
from app.models.kiwi import KiwiActiveDay, KiwiEvent, KiwiNotify, KiwiUsage
from app.models.vpn import VpnAccount, VpnActiveDay, VpnTgEvent
from app.tradingos import bot
from app.vpn import promo
from app.vpn import tg as vtg
from tests.test_production import prod  # noqa: F401  (fixture)
from tests.test_vpn import FakeNode, fake  # noqa: F401
from tests.test_vpn_telegram_20261217 import OTHER, OWNER_UID, TG, UID, live, open_community, owner_chat, registered, run  # noqa: F401

UTC = dt.timezone.utc
MON = dt.datetime(2026, 12, 14, 14, 5, tzinfo=UTC)  # a Monday, inside the promo window


class KTG(TG):
    """TEST FIXTURE: TG plus the photo edits and deletes the menu uses."""

    def __init__(self, members: dict[int, Any] | None = None) -> None:
        super().__init__(members)
        self.deleted: list[int] = []
        self.fail_send: Exception | None = None

    async def edit_photo(self, chat_id: Any, message_id: int, png: bytes, caption: str, buttons: Any = None, html: bool = False) -> None:
        self.out.append(("photo_edit", chat_id, caption, buttons, png))

    async def delete_message(self, chat_id: Any, message_id: int) -> None:
        self.deleted.append(message_id)

    async def send_message(self, chat_id: Any, text: str, buttons: Any = None, html: bool = False, reply_to: Any = None, **kw: Any) -> dict[str, Any]:
        if self.fail_send is not None:
            raise self.fail_send
        return await super().send_message(chat_id, text, buttons, html, reply_to, **kw)


def scq(uid: int, data: str, photo: bool = True) -> dict[str, Any]:
    msg: dict[str, Any] = {"message_id": 5, "chat": {"id": uid, "type": "private"}}
    if photo:
        msg["photo"] = [{"file_id": "x"}]
    return {"id": "cb", "from": {"id": uid, "first_name": "Kiwi", "username": f"u{uid}"}, "data": data, "message": msg}


def stap(db: Session, t: KTG, uid: int, data: str, photo: bool = True) -> tuple:
    run(ktg.handle_callback(db, t, scq(uid, data, photo)))
    return t.last


def kb_texts(screen: tuple) -> list[list[str]]:
    return [[b["text"] for b in row] for row in (screen[3] or [])]


@pytest.fixture
def svc_live(monkeypatch: pytest.MonkeyPatch, live: None) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "live", raising=False)


@pytest.fixture
def svc_preview(monkeypatch: pytest.MonkeyPatch, live: None) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "preview", raising=False)


def future_handler(monkeypatch: pytest.MonkeyPatch, key: str = "video") -> None:
    """A service built in a later step: its handler registered in code."""
    monkeypatch.setitem(registry.HANDLERS, key, f"app.future.{key}")


# --- the registry and its guard --------------------------------------------------------------------------------------------


def test_mode_default_off_and_services_in_the_menu_order(db: Session, live: None) -> None:
    assert Settings.model_fields["kiwi_services_mode"].default == "off" and registry.mode() == "off"
    assert [s.key for s in registry.SERVICES] == ["vpn", "ai", "research", "stocks", "sec", "images", "video", "audio", "transcribe", "docs", "account"]
    assert registry.statuses(db) == {s.key: "available" if s.key in ("vpn", "account") else "soon" for s in registry.SERVICES}
    assert [s.key for s in registry.SERVICES if s.next] == ["sec"]  # Company Research is the next to open


def test_only_a_service_with_a_handler_can_be_available(db: Session, live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(registry.HANDLERS, "video")  # all are built by now: one that isn't
    for key in ("video",):
        with pytest.raises(registry.StatusError, match="isn't built"):
            registry.set_status(db, key, "available")
    with pytest.raises(registry.StatusError):
        registry.set_status(db, "account", "soon")
    with pytest.raises(registry.StatusError):
        registry.set_status(db, "nope", "soon")
    registry.set_status(db, "vpn", "soon")
    assert registry.status(db, "vpn") == "soon"
    registry.set_status(db, "vpn", "available")
    # a stored "available" with no handler (e.g. after a rollback) is still shown as coming soon: never advertised as working
    registry.save(db, status={"video": "available"})
    assert registry.status(db, "video") == "soon"
    future_handler(monkeypatch)
    assert registry.status(db, "video") == "soon"  # its worker isn't online
    monkeypatch.setattr("app.kiwi.jobs.online_kinds", lambda db: {"video.generate"})
    assert registry.status(db, "video") == "available"


# --- the menu ---------------------------------------------------------------------------------------------------------------


def test_services_command_off_does_nothing_new(db: Session) -> None:
    t = KTG()
    run(bot.handle_command(db, t, UID, UID, "/services"))
    assert not [x for x in t.out if x[0] == "photo"]


def test_menu_photo_with_two_buttons_a_row_and_green_or_yellow(db: Session, svc_live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = KTG()
    run(bot.handle_command(db, t, UID, UID, "/services"))
    kind, chat, caption, kb, png = t.last
    assert kind == "photo" and chat == UID and png[:8] == b"\x89PNG\r\n\x1a\n"
    head, _, tail = caption.partition("\n\n🟡 <b>Upcoming</b>\n")
    assert re.fullmatch(r"🌀 <b>Vortex AI Services</b>\nFree for Price Chat members\. Your Telegram is your account\.\n\n🟢 <b>Available</b>\n"
                        r"🛡️ <b>Vortex VPN</b>: private browsing · \d+ GB a month", head)
    assert [ln.split("</b>")[0].split("<b>")[-1] for ln in tail.split("\n\n")[0].splitlines()] == [
        registry.BY_KEY[k].name for k in registry.TOOLS if k != "vpn"] and " a day" not in tail  # limits only for what works now
    assert tail.endswith("Tap a green one to start. Tap a yellow one to hear when it opens.")
    assert kb_texts(t.last) == [["🟢 Vortex VPN", "🟡 AI Assistant"], ["🟡 Deep Research", "🟡 Stock Analysis"], ["🟡 Company Research", "🟡 Images"],
                                ["🟡 Video", "🟡 Audio"], ["🟡 Transcribe", "🟡 Documents"], ["📖 Examples and limits", "👤 My Account"]]
    assert all(len(b["callback_data"].encode()) <= 64 for row in kb for b in row)
    run(bot.handle_command(db, t, UID, UID, "/start services_promo"))
    run(bot.handle_command(db, t, UID, UID, "/start services"))
    src = [e.src for e in db.scalars(select(KiwiEvent).where(KiwiEvent.kind == "click").order_by(KiwiEvent.id))]
    assert src == ["command", "promo", "start"]


def test_menu_in_a_group_points_to_a_private_chat(db: Session, svc_live: None) -> None:
    t = KTG()
    run(bot.handle_command(db, t, -100123, UID, "/services", group=True, reply_to=9))
    assert t.last[0] == "msg" and t.last[3][0][0]["url"] == "https://t.me/cryptopricechatbot?start=services_group"
    assert not db.scalar(select(func.count()).select_from(KiwiEvent))


def test_preview_is_for_the_owner_only(db: Session, svc_preview: None) -> None:
    owner_chat(db)
    t = KTG()
    run(bot.handle_command(db, t, OTHER, OTHER, "/services"))
    assert not [x for x in t.out if x[0] == "photo"]
    run(bot.handle_command(db, t, OWNER_UID, OWNER_UID, "/services"))
    assert t.last[0] == "photo"
    stap(db, t, OTHER, "svc:o:ai")  # a stranger's button does nothing
    assert t.toasts[-1] == "" and t.last[0] == "photo"


def test_coming_soon_cards_and_notify_toggle(db: Session, svc_live: None) -> None:
    t = KTG()
    s = stap(db, t, UID, "svc:o:ai")
    assert s[0] == "photo_edit" and s[2].startswith("🧠 <b>AI Assistant</b> · 🟡 Upcoming\nAsk anything in plain words")
    assert kb_texts(s) == [["🔔 Notify me"], ["‹ Vortex AI Services"]]
    s = stap(db, t, UID, "svc:o:sec")
    assert "· 🟡 Upcoming" in s[2] and "next Vortex AI service to open" in s[2]
    s = stap(db, t, UID, "svc:n:ai")
    assert t.toasts[-1] == ktg.NOTIFY_ON and kb_texts(s)[0] == ["🔕 Stop the alert"] and "one message when it opens" in s[2]
    assert db.scalar(select(func.count()).select_from(KiwiNotify)) == 1
    stap(db, t, UID, "svc:n:ai")
    assert t.toasts[-1] == ktg.NOTIFY_OFF and db.scalar(select(func.count()).select_from(KiwiNotify)) == 0
    stap(db, t, UID, "svc:n:ai")
    stap(db, t, UID, "svc:n:images")
    assert sorted(db.scalars(select(KiwiNotify.service))) == ["ai", "images"]
    s = stap(db, t, UID, "svc:menu")
    assert s[0] == "photo_edit" and s[2].startswith("🌀 <b>Vortex AI Services</b>")
    for key in registry.TOOLS[1:]:
        assert "free" not in stap(db, t, UID, f"svc:o:{key}")[2].lower()


def test_kiwivpn_opens_the_dashboard_with_a_way_back(db: Session, svc_live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = KTG({UID: "member"})
    registered(db, t)
    stap(db, t, UID, "svc:o:vpn")
    assert t.deleted == [5]  # the menu message makes way for the dashboard
    kind, _, text, kb = t.last[:4]
    assert kind == "msg" and text.startswith("🛡️ <b>Vortex VPN</b> · ✅ Active") and kb[-1] == [{"text": "‹ Vortex AI Services", "callback_data": "svc:menu"}]
    assert ("click", "services") in {(e.kind, e.src) for e in db.scalars(select(VpnTgEvent))}
    stap(db, t, UID, "svc:menu", photo=False)  # back from a text message: a new photo menu replaces it
    assert t.last[0] == "photo" and t.deleted == [5, 5]


# --- My Account -------------------------------------------------------------------------------------------------------------


def test_account_activate_in_one_tap_with_the_group_check(db: Session, svc_live: None) -> None:
    t = KTG()
    s = stap(db, t, UID, "svc:acct")
    assert "Not activated yet" in s[2] and kb_texts(s)[0] == ["✅ Activate"]
    s = stap(db, t, UID, "svc:act")  # not in the group
    assert "for Price Chat members" in s[2] and vtg.member_of(db, UID) is None
    t.members[UID] = "member"
    s = stap(db, t, UID, "svc:act")
    assert t.toasts[-1] == "✅ Your account is ready"
    assert s[2].startswith("👤 <b>My Account</b>\nPrice Chat Passport · linked to this Telegram\nPlan: Member")
    assert "🟡 More services: upcoming" in s[2] and "opens soon" not in s[2] and "🕘 Last 7 days: no use yet" in s[2]
    stap(db, t, UID, "svc:act")  # again: the same Passport, one registration
    assert db.scalar(select(func.count()).select_from(KiwiEvent).where(KiwiEvent.kind == "registered")) == 1
    assert ledger.registered(db) == {"accounts": 1, "eligible": 1}


def test_account_shows_vpn_use_days_alerts_and_history(db: Session, svc_live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = KTG({UID: "member"})
    member = registered(db, t)
    acct = db.scalar(select(VpnAccount).where(VpnAccount.member_id == member.id))
    today = dt.datetime.now(UTC).date()
    for i in (0, 1, 3):
        db.add(VpnActiveDay(day=today - dt.timedelta(days=i), account_id=acct.id))
    db.commit()
    stap(db, t, UID, "svc:n:sec")
    s = stap(db, t, UID, "svc:acct")
    assert "🛡️ Vortex VPN: 0.0 of 50 GB this month" in s[2] and "🕘 Last 7 days: 3 VPN days" in s[2]
    assert "🔔 Alerts on: Company Research" in s[2]
    h = stap(db, t, UID, "svc:hist")
    lines = h[2].split("\n")
    assert lines[0] == "🕘 <b>Usage history</b> · last 7 days" and len(lines) == 9
    assert lines[1].endswith("· 🛡️ Vortex VPN") and lines[3].endswith("· —") and kb_texts(h) == [["‹ My Account"]]


# --- the ledger, allowances and costs -----------------------------------------------------------------------------------------


def _member(db: Session, t: KTG, uid: int = UID) -> Any:
    t.members[uid] = "member"
    run(vtg.passport_for(db, t, uid, {"first_name": "K"}))
    db.commit()
    return vtg.member_of(db, uid)


def test_allowance_check_and_consume(db: Session) -> None:
    m = _member(db, KTG())
    now = dt.datetime(2026, 12, 17, 18, 0, tzinfo=UTC)
    c = ledger.check(db, m, "ai", 1, now)
    assert c == {"ok": True, "limit": 10, "used": 0.0, "remaining": 10.0, "period": "day", "reset_at": "2026-12-18T00:00:00+00:00",
                 "tier": "member", "unit": "AI messages"}
    for _ in range(10):
        ledger.consume(db, m, "ai", 1, "message", now=now)
    db.commit()
    c = ledger.check(db, m, "ai", 1, now)
    assert c["ok"] is False and c["remaining"] == 0
    ledger.consume(db, m, "ai", 1, "message", "limited", now=now)
    db.commit()
    assert db.scalar(select(func.count()).select_from(KiwiEvent).where(KiwiEvent.kind == "limit")) == 1
    assert ledger.check(db, m, "ai", 1, now + dt.timedelta(hours=7))["ok"] is True  # a new UTC day
    assert db.scalar(select(func.count()).select_from(KiwiActiveDay)) == 1  # one genuine-use day, however many jobs
    v = ledger.check(db, m, "video", 1, now)
    assert v["limit"] == 1 and v["period"] == "week" and v["reset_at"] == "2026-12-21T00:00:00+00:00"  # next Monday
    assert {k: v["limit"] for k, v in ledger.DEFAULT_ALLOWANCES["member"].items()} == {"ai": 10, "sec": 3, "images": 3, "audio": 3, "video": 1, "docs": 2, "stocks": 3,
                                                                                               "transcribe": 5, "research": 2}
    assert ledger.check(db, m, "stocks", 4, now)["ok"] is False
    assert ledger.tier_of(db, m) == "member" and not ledger.TIERS["plus"]["active"] and not ledger.TIERS["pro"]["active"]


def test_ledger_never_keeps_text_and_never_guesses_a_cost(db: Session) -> None:
    m = _member(db, KTG())
    row = ledger.consume(db, m, "ai", 1, "message", gpu_seconds=12, tokens_in=500, tokens_out=200,
                         meta={"prompt": "secret question", "text": "x", "model": "gemma3:12b", "q": "a long user question", "ms": 812})
    db.commit()
    assert row.meta == {"model": "gemma3:12b", "ms": 812, "tokens_in": 500, "tokens_out": 200} and row.cost_usd is None
    ledger.set_costs(db, {"gpu_usd_per_hour": 1.8, "usd_per_mtok_in": 0.0, "usd_per_mtok_out": 0.0})
    row = ledger.consume(db, m, "ai", 1, "message", gpu_seconds=12, tokens_in=500, tokens_out=200)
    assert row.cost_usd == pytest.approx(1.8 * 12 / 3600)
    assert ledger.vpn_cost_per_gb(db) is None
    ledger.set_costs(db, {"vpn_server_usd_month": 20.0, "vpn_included_tb": 20})
    assert ledger.vpn_cost_per_gb(db) == pytest.approx(20 / 20480)
    with pytest.raises(ValueError):
        ledger.set_costs(db, {"gpu_usd_per_hour": -1})
    with pytest.raises(ValueError):
        ledger.set_allowance(db, "member", "vpn", 10, "day")  # VPN's allowance is its cap in Admin › Kiwi VPN


def test_genuine_active_is_the_union_of_kiwi_and_vpn_days(db: Session, svc_live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = KTG({UID: "member", OTHER: "member"})
    a = registered(db, t, UID)
    b = _member(db, t, OTHER)
    acct = db.scalar(select(VpnAccount).where(VpnAccount.member_id == a.id))
    db.add(VpnActiveDay(day=dt.datetime.now(UTC).date(), account_id=acct.id))
    ledger.consume(db, a, "ai", 1, "message")
    ledger.consume(db, b, "sec", 1, "report")
    ktg.ledger.event(db, "view", OTHER, service="services")  # opening a menu never counts
    db.commit()
    assert ledger.active_members(db, 1) == 2 and ledger.active_members(db, 1, service="vpn") == 1
    assert ledger.member_days(db, a.id) == {"vpn": 1, "ai": 1}
    assert ledger.registered(db)["eligible"] == 1  # only the member with a Kiwi account (b only has a Passport)


def test_limit_screen_and_kiwi_plus_interest(db: Session, svc_live: None) -> None:
    m = _member(db, KTG())
    now = dt.datetime(2026, 12, 17, 18, 0, tzinfo=UTC)
    for _ in range(10):
        ledger.consume(db, m, "ai", 1, "message", now=now)
    title, sub, caption, kb = ktg.limit_screen(db, "ai", ledger.check(db, m, "ai", 1, now), now)
    assert (title, sub) == ("See you tomorrow", "Daily allowance used")
    assert caption == ("🧠 That's all your AI messages for today (10 of 10 used).\nThey're back at 00:00 UTC (in 6 h).\n"
                       "Vortex AI Plus with higher limits is coming. Want to hear first?")
    assert kb[0][0] == {"text": "✨ Tell me about Vortex AI Plus", "callback_data": "svc:plus"}
    t = KTG()
    n = len(t.out)
    run(ktg.handle_callback(db, t, scq(UID, "svc:plus")))
    run(ktg.handle_callback(db, t, scq(UID, "svc:plus")))
    assert t.toasts[-1] == ktg.PLUS_TOAST and len(t.out) == n  # a toast only: nothing sold, no message
    assert db.scalar(select(func.count()).select_from(KiwiEvent).where(KiwiEvent.kind == "plus_interest")) == 1


# --- Notify me --------------------------------------------------------------------------------------------------------------


def test_notify_sends_exactly_one_message_when_a_service_opens(db: Session, svc_preview: None, monkeypatch: pytest.MonkeyPatch) -> None:
    owner_chat(db)
    for uid in (OWNER_UID, UID):
        db.add(KiwiNotify(tg_user_id=uid, service="ai", created_at=dt.datetime.now(UTC)))
    db.commit()
    t = KTG()
    from app.kiwi import jobs as kjobs

    monkeypatch.setattr(kjobs, "online_kinds", lambda db, now=None: {"ai.chat"})  # public needs the worker online (2026-12-18)
    assert run(notify.run(db, t, pause=0)) == "sent 0"  # still coming soon: nothing
    registry.save(db, status={"ai": "available"})  # public (Admin's guard for AI services: test_kiwi_ai_20261217.py)
    db.commit()
    assert run(notify.run(db, t, pause=0)) == "sent 1" and t.last[1] == OWNER_UID  # preview: the owner only
    assert t.last[2].startswith("🧠 <b>AI Assistant</b> is open now.") and t.last[3][0][0]["callback_data"] == "svc:o:ai"
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "live", raising=False)
    t.fail_send = RuntimeError("timeout")
    assert "stopped on a send error" in run(notify.run(db, t, pause=0))
    assert db.scalar(select(KiwiNotify.notified_at).where(KiwiNotify.tg_user_id == UID)) is None  # retried later
    t.fail_send = None
    assert run(notify.run(db, t, pause=0)) == "sent 1" and t.last[1] == UID
    assert run(notify.run(db, t, pause=0)) == "sent 0"  # never twice
    assert db.scalar(select(func.count()).select_from(KiwiEvent).where(KiwiEvent.kind == "notify_sent")) == 2


def test_notify_job_is_registered() -> None:
    from app.jobs import build_jobs
    from app.services.runtime import AppRuntime

    names = {s.name: s for s in build_jobs(AppRuntime.from_settings(get_settings(), None, None, False))}
    assert names["kiwi.notify"].interval_seconds == 120


# --- the promo ----------------------------------------------------------------------------------------------------------------


def test_promo_rotates_vpn_and_services_rests_on_sunday_and_never_repeats(db: Session, svc_live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    registry.save(db, promo={"rest_days": [6]})  # Admin chose Sunday (none by default since 2026-12-19)
    t = KTG()
    posted = []
    day = MON
    for i in range(14):
        out = run(promo.run(db, t, day + dt.timedelta(days=i)))
        posted.append(out)
    assert posted[6] == "rest day: no post" and posted[13] == "rest day: no post"  # Sundays
    slots = [re.match(r"posted (\w+)", p).group(1) for p in posted if p.startswith("posted")]
    assert slots == ["vpn", "services"] * 6  # eight variants per slot since step 2: no skipped day (60 days: test_kiwi_promo_20261217.py)
    captions = [x[2] for x in t.out if x[0] == "photo"]
    assert len(captions) == len(set(captions)) == 12  # never the same caption within 14 days
    svc = next(x for x in t.out if x[0] == "photo" and "Vortex AI Services" in x[2])
    assert svc[3] == [[{"text": "🌀 Explore Services", "url": "https://t.me/cryptopricechatbot?start=services_promo"}]]
    assert "Vortex VPN is open now" in captions[1] and "free" not in " ".join(captions).lower()
    assert db.scalar(select(func.count()).select_from(KiwiEvent).where(KiwiEvent.kind == "promo_post")) == 12


def test_promo_numbers_are_kiwi_numbers_or_none(db: Session, svc_live: None, fake: FakeNode, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    open_community(db, fake)
    t = KTG({UID: "member", OTHER: "member"})
    assert promo.kiwi_numbers(db) == []
    a = registered(db, t, UID)
    _member(db, t, OTHER)
    stap(db, t, OTHER, "svc:act")
    assert promo.kiwi_numbers(db) == []  # the defaults (10 registered, 5 today): two members are too few to publish
    monkeypatch.setattr(get_settings(), "vpn_promo_min_users", 1, raising=False)
    monkeypatch.setattr(get_settings(), "vpn_promo_min_active", 1, raising=False)
    assert promo.kiwi_numbers(db) == [("2", "members registered")]  # nobody used anything today: no "0 used"
    ledger.consume(db, a, "ai", 1, "message")
    db.commit()
    assert promo.kiwi_numbers(db) == [("2", "members registered"), ("1", "used Vortex AI today")]
    monkeypatch.setattr(get_settings(), "vpn_promo_min_users", 5, raising=False)
    assert promo.kiwi_numbers(db) == []
    out = run(promo.run(db, t, MON + dt.timedelta(days=1)))
    assert out.startswith("posted vpn")


def test_services_slot_needs_services_on_and_preview_stays_private(db: Session, monkeypatch: pytest.MonkeyPatch, live: None) -> None:  # noqa: F811
    assert not promo.eligible(db, "services", "live")  # KIWI_SERVICES_MODE off: VPN-only as before
    monkeypatch.setattr(get_settings(), "kiwi_services_mode", "preview", raising=False)
    assert promo.eligible(db, "services", "preview") and not promo.eligible(db, "services", "live")
    registry.set_status(db, "vpn", "soon")
    assert not promo.eligible(db, "vpn", "live")  # a slot is only eligible while its service is available


def test_cards_use_the_canonical_mascot() -> None:
    import hashlib
    from pathlib import Path

    canonical = Path(__file__).resolve().parents[2] / "frontend" / "public" / "brand" / "kiwi.webp"
    if canonical.exists():
        assert hashlib.sha256(cards.MASCOT.read_bytes()).digest() == hashlib.sha256(canonical.read_bytes()).digest()
    assert cards.GREEN == "#00e58f"
    png = cards.screen_card("Vortex AI Services", "One account · Price Chat members")
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and cards.screen_card("Vortex AI Services", "One account · Price Chat members") is png  # cached


# --- the bot's menus ---------------------------------------------------------------------------------------------------------


def test_bot_menu_and_welcome(db: Session, svc_live: None) -> None:
    menu = bot.private_menu()
    cmds = [c for c, _ in menu]
    assert cmds[-3:] == ["services", "vpn", "help"] and len(menu) == 12 and "leaderboard" not in cmds  # owner 12-17: both in the menu
    t = KTG()
    run(bot.handle_command(db, t, UID, UID, "/start"))
    assert [b["text"] for b in t.last[3][-1]] == ["🛡️ Get VPN", "🌀 Vortex AI Services"]


# --- Admin --------------------------------------------------------------------------------------------------------------------


def test_admin_report_and_settings(client: TestClient, db: Session, svc_live: None, monkeypatch: pytest.MonkeyPatch) -> None:
    r = client.get("/api/kiwi/admin")
    assert r.status_code == 200
    d = r.json()
    assert {"settings", "registered", "active", "services", "vpn", "cost", "limits", "promo", "notify", "health", "vortex"} <= set(d)
    assert len(d["registered"]["per_day"]) == 14 and d["active"] == {"dau": 0, "wau": 0, "mau": 0}
    assert d["cost"]["has_data"] is False and [f["slot"] for f in d["promo"]["funnel"]] == ["vpn", "services", "ai"]
    assert d["settings"]["statuses"]["ai"] == "soon" and d["settings"]["handlers"] == sorted(s.key for s in registry.SERVICES)
    monkeypatch.delitem(registry.HANDLERS, "video")
    r = client.put("/api/kiwi/admin/settings", json={"status": {"video": "available"}})
    assert r.status_code == 400 and "isn't built" in r.json()["detail"]
    r = client.put("/api/kiwi/admin/settings", json={"allowances": {"member": {"ai": {"limit": 5, "period": "day"}}},
                                                       "costs": {"gpu_usd_per_hour": 2.0}, "rest_days": [6, 5]})
    assert r.status_code == 200
    s = r.json()
    assert s["allowances"]["member"]["ai"] == {"limit": 5, "period": "day"} and s["costs"]["gpu_usd_per_hour"] == 2.0 and s["rest_days"] == [5, 6]
    r = client.put("/api/kiwi/admin/settings", json={"allowances": {"member": {"sec": {"limit": 9, "period": "day"}}}, "status": {"docs": "available"}})
    assert r.status_code == 400 and registry.stored(db).get("allowances", {}).get("member", {}).get("sec") is None  # all or nothing


def test_admin_needs_the_login(prod: TestClient) -> None:  # noqa: F811
    assert prod.get("/api/kiwi/admin").status_code == 401
    assert prod.put("/api/kiwi/admin/settings", json={}).status_code in (401, 403)


# --- Vortex: customer and owner jobs ---------------------------------------------------------------------------------------

OWNER_TOK = "vx_" + "o1" * 20
CUST_TOK = "vc_" + "c2" * 20


@pytest.fixture
def tokens() -> None:
    from app.security.credentials import secret_store

    secret_store().set("vortex_assist_token", OWNER_TOK)
    secret_store().set("vortex_customer_token", CUST_TOK)


def _claim(client: TestClient, tok: str) -> list[dict[str, Any]]:
    r = client.post("/api/vortex/claim", json={"wait": 0, "max": 10}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200
    return r.json()["jobs"]


def _jobs(db: Session) -> tuple[str, str]:
    from app.committee import remote

    ask = remote.create(db, role="owner", tier="fast", system="s", prompt="the owner's private question", schema=None, max_tokens=10,
                        temperature=0.1, audience="owner")
    pub = remote.create(db, role="bull", tier="fast", system="s", prompt="committee", schema=None, max_tokens=10, temperature=0.1)
    return ask.public_id, pub.public_id


def test_customer_token_never_sees_an_owner_ask(client: TestClient, db: Session, tokens: None) -> None:
    ask, pub = _jobs(db)
    got = _claim(client, CUST_TOK)
    assert [j["id"] for j in got] == [pub] and "the owner's private question" not in str(got)
    h = {"Authorization": f"Bearer {CUST_TOK}"}
    assert client.post(f"/api/vortex/jobs/{ask}/answer", json={"text": "x"}, headers=h).status_code == 404
    assert client.post(f"/api/vortex/jobs/{ask}/fail", json={}, headers=h).status_code == 404
    assert client.post(f"/api/vortex/jobs/{pub}/answer", json={"text": "fine"}, headers=h).status_code == 200
    assert [j["id"] for j in _claim(client, OWNER_TOK)] == [ask]  # the owner's Vortex still gets its own ask


def test_by_default_the_owner_token_never_sees_a_customer_job(client: TestClient, db: Session, tokens: None) -> None:
    ask, pub = _jobs(db)
    assert [j["id"] for j in _claim(client, OWNER_TOK)] == [ask]
    h = {"Authorization": f"Bearer {OWNER_TOK}"}
    for path, body in (("answer", {"text": "x"}), ("fail", {})):
        assert client.post(f"/api/vortex/jobs/{pub}/{path}", json=body, headers=h).status_code == 404
    assert [j["id"] for j in _claim(client, CUST_TOK)] == [pub]


def test_a_kiwi_heartbeat_alone_does_not_promise_a_trade_check(client: TestClient, db: Session, tokens: None) -> None:
    """It only says the Kiwi queue is served. Counting it as "online" left /help on "Vortex is thinking..." until the job expired."""
    from app.tradingos import assist

    r = client.post("/api/kiwi/worker/heartbeat", json={"worker_id": "w1", "kinds": ["ai.chat"]}, headers={"Authorization": f"Bearer {CUST_TOK}"})
    assert r.status_code == 200 and not assist.online(db)
    _claim(client, OWNER_TOK)  # the owner's own Vortex being around changes nothing for customers
    assert not assist.online(db)
    _claim(client, CUST_TOK)
    db.expire_all()
    assert assist.online(db)


def test_owner_token_takes_public_jobs_only_while_the_transition_setting_is_on(client: TestClient, db: Session, tokens: None,
                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings.model_fields["vortex_public_on_owner_token"].default is False  # customer jobs never reach the owner's Vortex
    ask, pub = _jobs(db)
    monkeypatch.setattr(get_settings(), "vortex_public_on_owner_token", False, raising=False)
    assert [j["id"] for j in _claim(client, OWNER_TOK)] == [ask]
    assert client.post(f"/api/vortex/jobs/{pub}/answer", json={"text": "x"}, headers={"Authorization": f"Bearer {OWNER_TOK}"}).status_code == 404
    monkeypatch.setattr(get_settings(), "vortex_public_on_owner_token", True, raising=False)
    assert [j["id"] for j in _claim(client, OWNER_TOK)] == [pub]


def test_owner_ask_waits_for_the_owners_vortex_not_the_customer_worker(client: TestClient, db: Session, tokens: None) -> None:
    from app.tradingos import assist

    _claim(client, CUST_TOK)
    assert assist.customer_online(db) and not assist.owner_online(db) and assist.online(db)
    r = client.post("/api/tradingos/admin/vortex/ask", json={"question": "hi"})
    assert r.status_code == 409 and "away" in r.json()["detail"]


def test_same_value_for_both_tokens_is_treated_as_the_customer(client: TestClient, db: Session) -> None:
    from app.security.credentials import secret_store

    secret_store().set("vortex_assist_token", CUST_TOK)
    secret_store().set("vortex_customer_token", CUST_TOK)
    ask, pub = _jobs(db)
    assert [j["id"] for j in _claim(client, CUST_TOK)] == [pub]


def test_wrong_token_still_401(client: TestClient, tokens: None) -> None:
    assert client.post("/api/vortex/claim", json={"wait": 0}, headers={"Authorization": "Bearer nope-nope-nope"}).status_code == 401
