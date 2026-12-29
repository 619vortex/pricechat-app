"""Kiwi VPN in the Telegram bot (owner, 2026-12-17): app/vpn/tg.py, setup.py, promo.py, launch.py.

Register with a Telegram account in a few taps, a dashboard edited in place, one-time setup links instead of configs in Telegram,
a once-a-day promo with real numbers, real daily active users from the sync, and the admin launch report."""

import asyncio
import datetime as dt
import html
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config.settings import Settings, get_settings
from app.db.base import utcnow
from app.members import service as members
from app.members.service import MemberError
from app.models.members import LinkedIdentity, Member
from app.models.predictions import PredTgUser
from app.models.vpn import VpnAccount, VpnActiveDay, VpnDevice, VpnSetupToken, VpnTgEvent
from app.tradingos import bot
from app.vpn import community, launch, promo, setup, tg
from app.vpn import service as vpn
from tests.test_production import prod  # noqa: F401  (fixture)
from tests.test_vpn import FakeNode, add_server, fake, member_at  # noqa: F401

UID, OTHER, OWNER_UID = 7001, 7002, 9999


class TG:
    """TEST FIXTURE: the bot's Telegram calls. `members`: Telegram id -> getChatMember status in the community group."""

    def __init__(self, members: dict[int, Any] | None = None) -> None:
        self.members = members if members is not None else {}
        self.out: list[tuple] = []
        self.toasts: list[str] = []
        self.asked: list[int] = []

    async def get_chat_member(self, chat: Any, uid: int) -> dict[str, Any]:
        self.asked.append(uid)
        a = self.members.get(uid, "left")
        if isinstance(a, Exception):
            raise a
        return {"status": a, "user": {"id": uid}}

    async def send_message(self, chat_id: Any, text: str, buttons: Any = None, html: bool = False, reply_to: Any = None, **kw: Any) -> dict[str, Any]:
        self.out.append(("msg", chat_id, text, buttons))
        return {"message_id": len(self.out)}

    async def edit_message_text(self, chat_id: Any, message_id: int, text: str, html: bool = False, buttons: Any = None) -> dict[str, Any]:
        self.out.append(("edit", chat_id, text, buttons))
        return {}

    async def answer_callback(self, callback_id: Any, text: str, alert: bool = False, url: str | None = None) -> None:
        self.toasts.append(text)

    async def send_photo(self, chat_id: Any, png: bytes, caption: str, buttons: Any = None, reply_to: Any = None, html: bool = False, silent: bool = False) -> dict[str, Any]:
        self.out.append(("photo", chat_id, caption, buttons, png))
        return {"message_id": len(self.out)}

    async def send_document(self, chat_id: Any, content: bytes, filename: str, caption: str = "", html: bool = False, **kw: Any) -> dict[str, Any]:
        self.out.append(("doc", chat_id, filename, content, caption))
        return {"message_id": len(self.out)}

    @property
    def last(self) -> tuple:
        return self.out[-1]

    def everything(self) -> str:
        return "\n".join(str(x[2]) + str(x[3]) + (x[3].decode(errors="replace") if isinstance(x[3], bytes) else "") + (str(x[4]) if len(x) > 4 and not isinstance(x[4], bytes) else "") for x in self.out)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def cq(uid: int, data: str, chat_type: str = "private", chat: int | None = None) -> dict[str, Any]:
    return {"id": "cb", "from": {"id": uid, "first_name": "Kiwi", "username": f"u{uid}"}, "data": data,
            "message": {"message_id": 5, "chat": {"id": chat if chat is not None else uid, "type": chat_type}}}


def tap(db: Session, t: TG, uid: int, data: str) -> tuple:
    run(tg.handle_callback(db, t, cq(uid, data)))
    return t.last


def buttons(screen: tuple) -> list[dict[str, str]]:
    return [b for row in (screen[3] or []) for b in row]


def url_of(screen: tuple, text: str) -> str:
    return next(b["url"] for b in buttons(screen) if text in b["text"] and b.get("url"))


def path(url: str) -> str:
    return url[url.index("/api/"):]


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "live", raising=False)
    monkeypatch.setattr(get_settings(), "vpn_free_scope", "community", raising=False)
    monkeypatch.setattr(get_settings(), "vpn_community_group", "", raising=False)


def open_community(db: Session, fake: FakeNode, cap: int = 50) -> tuple[Any, Any]:  # noqa: F811
    de = add_server(db, fake, "Nuremberg")
    fi = add_server(db, fake, "Helsinki")
    fi.country_code = "FI"
    db.commit()
    vpn.update_settings(db, {"enabled": True, "trial_enabled": False, "payments_enabled": False, "monthly_cap_gb": cap})
    return de, fi


def registered(db: Session, t: TG, uid: int = UID) -> Member:
    t.members[uid] = "member"
    tap(db, t, uid, "vpn:activate")
    return tg.member_of(db, uid)  # type: ignore[return-value]


def owner_chat(db: Session, chat: int = OWNER_UID) -> None:
    from app import alerts

    row = alerts.settings_row(db)
    row.telegram_chat, row.enabled = str(chat), True
    db.commit()


# --- modes --------------------------------------------------------------------------------------------------------------


def test_modes(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings.model_fields["vpn_telegram_mode"].default == "off"
    assert Settings.model_fields["vpn_promo_utc_hour"].default == 14 and Settings.model_fields["vpn_promo_min_users"].default == 10
    assert Settings.model_fields["vpn_promo_min_active"].default == 5
    owner_chat(db)
    tester = member_at(db, "egg", "tester", paid=False)
    members.link_identity(db, tester, "telegram", str(OTHER), "t", None)
    vpn.set_tester(db, "tester", 7)
    assert tg.mode() == "off" and not tg.open_for(db, OWNER_UID) and not tg.open_for(db, UID)
    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "preview", raising=False)
    assert tg.open_for(db, OWNER_UID) and tg.open_for(db, OTHER) and not tg.open_for(db, UID)
    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "live", raising=False)
    assert tg.open_for(db, UID)
    assert [c for c, _ in bot.private_menu()][-3:] == ["services", "vpn", "help"] and "Vortex VPN" in dict(bot.private_menu())["vpn"]
    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "off", raising=False)
    assert bot.private_menu() == bot.MENU_PRIVATE


def test_parse_start_payloads() -> None:
    assert tg.parse_start("vpn") == "start" and tg.parse_start("vpn_promo") == "promo" and tg.parse_start("VPN_group") == "group"
    assert tg.parse_start("vpnx") is None and tg.parse_start("vpn_") is None and tg.parse_start("vpn_a-b") is None and tg.parse_start("pc_x") is None


def test_off_mode_start_vpn_is_the_normal_welcome_and_buttons_are_inert(db: Session) -> None:
    t = TG()
    run(bot.handle_command(db, t, UID, UID, "/start vpn_promo"))
    assert "Price Chat bot" in t.last[2] and not any("vpn:" in str(b) for b in buttons(t.last))
    run(tg.handle_callback(db, t, cq(UID, "vpn:activate")))
    assert t.toasts == [""] and db.scalar(select(func.count()).select_from(Member)) == 0
    assert db.scalar(select(func.count()).select_from(VpnTgEvent)) == 0


def test_preview_only_for_owner_and_testers(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "preview", raising=False)
    owner_chat(db)
    t = TG({OWNER_UID: "member"})
    run(bot.handle_command(db, t, UID, UID, "/vpn"))  # an ordinary member: the old text
    assert "Link your Price Chat Passport" in t.last[2]
    run(bot.handle_command(db, t, OWNER_UID, OWNER_UID, "/vpn"))
    assert "Vortex VPN for Price Chat members" in t.last[2] and buttons(t.last)[0]["callback_data"] == "vpn:activate"
    run(bot.handle_command(db, t, -100, UID, "/vpn", group=True, reply_to=3))  # the group in preview: no public button yet
    assert "privately" in t.last[2]


# --- entry points and the membership gate ----------------------------------------------------------------------------------


def test_group_vpn_answers_with_a_private_link_and_registers_nobody(db: Session, live: None) -> None:
    t = TG()
    run(bot.handle_command(db, t, -100123, UID, "/vpn", group=True, reply_to=9))
    assert "set it up in a private chat" in t.last[2] and url_of(t.last, "Get VPN") == "https://t.me/cryptopricechatbot?start=vpn_group"
    assert t.asked == [] and db.scalar(select(func.count()).select_from(Member)) == 0


def test_start_payload_records_the_click_and_a_non_member_is_asked_to_join(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = TG()
    run(bot.handle_command(db, t, UID, UID, "/start vpn_promo"))
    assert t.last[2].startswith("🛡️ <b>Vortex VPN</b> is for Price Chat members") and url_of(t.last, "Join") == "https://t.me/thepricechat"
    assert [b.get("callback_data") for b in buttons(t.last)][-1] == "vpn:check"
    ev = {(e.kind, e.src) for e in db.scalars(select(VpnTgEvent))}
    assert ev == {("click", "promo"), ("view", "promo")}
    tap(db, t, UID, "vpn:check")
    assert t.toasts[-1] == "Not in the group yet."
    t.members[UID] = "member"  # joined
    screen = tap(db, t, UID, "vpn:check")
    assert screen[0] == "edit" and "Vortex VPN for Price Chat members" in screen[2] and "50 GB every month · 🇩🇪 Germany · 🇫🇮 Finland" in screen[2]
    assert "Your Telegram account becomes your Price Chat Passport." in screen[2] and "/vpn/terms" in screen[2] and "/vpn/privacy" in screen[2]
    assert db.scalar(select(PredTgUser.in_group).where(PredTgUser.tg_user_id == UID)) is True


def test_telegram_down_with_no_answer_yet_is_not_access(db: Session, live: None) -> None:
    from app.telegram.errors import TelegramUnavailableError

    t = TG({UID: TelegramUnavailableError("down")})
    run(tg.open_dashboard(db, t, UID, UID))
    assert "couldn't check" in t.last[2] and buttons(t.last)[0]["callback_data"] == "vpn:check"


# --- one-click registration ------------------------------------------------------------------------------------------------


def test_one_tap_registration_is_idempotent_and_makes_one_passport(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = TG({UID: "member"})
    screen = tap(db, t, UID, "vpn:activate")
    assert screen[2].startswith("🛡️ <b>Vortex VPN</b> · ✅ Active") and t.toasts[-1] == "✅ Vortex VPN is ready"
    assert "📊 This month: 0.0 of 50 GB" in screen[2] and "▱▱▱▱▱▱▱▱▱▱ · resets 1 " in screen[2] and "📱 Devices: 0 of 3" in screen[2]
    assert [b["text"] for b in buttons(screen)] == ["📲 Set up a device", "📍 Location", "📱 My devices", "❓ Help"]
    for _ in range(3):
        tap(db, t, UID, "vpn:activate")
    assert db.scalar(select(func.count()).select_from(Member)) == 1
    assert db.scalar(select(func.count()).select_from(LinkedIdentity)) == 1
    assert db.scalar(select(func.count()).select_from(VpnAccount)) == 1
    assert db.scalar(select(func.count()).select_from(VpnTgEvent).where(VpnTgEvent.kind == "registered")) == 1
    assert vpn.eligibility(db, vpn.account_of(db, tg.member_of(db, UID)))[0] is True  # the same account the website and apps use


def test_activate_rechecks_the_group_live(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = TG({UID: "member"})
    run(tg.open_dashboard(db, t, UID, UID))
    t.members[UID] = "left"  # left between the pitch and the tap
    screen = tap(db, t, UID, "vpn:activate")
    assert "Join the group" in screen[2] and db.scalar(select(func.count()).select_from(Member)) == 0


def test_an_existing_passport_is_reused_never_a_second_one(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    m = member_at(db, "egg", "web", paid=False)
    members.link_identity(db, m, "telegram", str(UID), "web", None)
    db.commit()
    assert registered(db, TG(), UID).id == m.id
    assert db.scalar(select(func.count()).select_from(Member)) == 1


def test_no_duplicate_accounts_across_telegram_identities(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = TG()
    m = registered(db, t, UID)
    with pytest.raises(MemberError):  # a second Telegram account can't attach to the same Passport
        members.link_identity(db, m, "telegram", str(OTHER), "other", None)
    db.rollback()
    other = registered(db, t, OTHER)  # it gets its own Passport and VPN account
    assert other.id != m.id and db.scalar(select(func.count()).select_from(VpnAccount)) == 2
    assert db.scalar(select(func.count()).select_from(LinkedIdentity).where(LinkedIdentity.platform_user_id == str(UID))) == 1


def test_a_banned_passport_gets_a_refusal(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    m = member_at(db, "egg", "banned", paid=False)
    members.link_identity(db, m, "telegram", str(UID), "b", None)
    m.status = "banned"
    db.commit()
    t = TG({UID: "member"})
    run(tg.handle_callback(db, t, cq(UID, "vpn:activate")))
    assert "suspended" in t.toasts[-1] and db.scalar(select(func.count()).select_from(VpnAccount)) == 0


def test_callbacks_only_in_the_private_chat_of_who_tapped(db: Session, live: None) -> None:
    t = TG({UID: "member"})
    run(tg.handle_callback(db, t, cq(UID, "vpn:activate", chat_type="supergroup", chat=-100)))
    run(tg.handle_callback(db, t, cq(UID, "vpn:activate", chat=OTHER)))
    assert t.out == [] and db.scalar(select(func.count()).select_from(Member)) == 0


# --- the screens: no "free", never a key ---------------------------------------------------------------------------------


def all_screens(db: Session, t: TG, de: Any) -> list[tuple]:  # noqa: ARG001
    out = []
    run(tg.open_dashboard(db, t, UID, UID))
    out.append(t.last)
    registered(db, t)
    for data in ("vpn:home", "vpn:setup", "vpn:setup:android", "vpn:setup:ios", "vpn:setup:windows", "vpn:loc", "vpn:devs", "vpn:help"):
        out.append(tap(db, t, UID, data))
    return out


def test_screens_never_say_free_and_never_hold_a_key(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, _ = open_community(db, fake)
    t = TG()
    t.members[UID] = "member"
    screens = all_screens(db, t, de)
    texts = [tg.join_screen(db), tg.unknown_screen(), tg.pitch_screen(db)] + [(s[2], s[3]) for s in screens]
    for text, kb in texts:
        blob = text + str(kb)
        assert not re.search(r"\bfree\b", blob, re.I), blob
        assert "PrivateKey" not in blob and "[Interface]" not in blob
    android = screens[3]
    assert "Install <a href=\"https://play.google.com/store/apps/details?id=com.wireguard.android\">WireGuard</a>" in android[2]
    assert "/api/members/vpn/setup/" in url_of(android, "Get my config")
    assert "App Store" in screens[4][2] and url_of(screens[5], "Vortex VPN for Windows") == "https://pricechat.live/downloads/KiwiVPN-Setup.exe"


def test_no_private_key_ever_goes_through_telegram(client: TestClient, db: Session, live: None, fake: FakeNode, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """The whole flow, both bots (new dashboard and the old /vpn add): no document, no config, no key in anything sent."""
    open_community(db, fake)
    t = TG()
    t.members[UID] = "member"
    registered(db, t)
    link = url_of(tap(db, t, UID, "vpn:setup:ios"), "Get my config")
    made = client.post(path(link))
    assert made.status_code == 201
    key = re.search(r"data:application/octet-stream;base64,([A-Za-z0-9+/=]+)", made.text)
    import base64

    conf = base64.b64decode(key.group(1)).decode()  # type: ignore[union-attr]
    private = re.search(r"PrivateKey = (\S+)", conf).group(1)  # type: ignore[union-attr]
    for data in ("vpn:home", "vpn:devs", "vpn:help", "vpn:loc"):
        tap(db, t, UID, data)
    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "off", raising=False)  # the old text bot
    run(bot.handle_command(db, t, UID, UID, "/vpn add laptop"))
    run(bot.handle_command(db, t, UID, UID, "/vpn"))
    assert not any(x[0] == "doc" for x in t.out)
    sent = t.everything()
    assert private not in sent and "PrivateKey" not in sent and "[Interface]" not in sent
    assert db.scalar(select(func.count()).select_from(VpnDevice)) == 1  # the old /vpn add made no device: only a link


# --- the setup link -------------------------------------------------------------------------------------------------------


def test_setup_link_get_never_spends_post_spends_once_with_safe_headers(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = TG({UID: "member"})
    registered(db, t)
    link = url_of(tap(db, t, UID, "vpn:setup:android"), "Get my config")
    assert link.startswith(get_settings().members_public_url.rstrip("/") + "/api/members/vpn/setup/")
    token = link.rsplit("/", 1)[1]
    row = db.scalars(select(VpnSetupToken)).one()
    assert row.token_hash != token and len(row.token_hash) == 64 and row.device_name == "Android"  # only the hash is stored
    for _ in range(3):  # link previews and scanners: nothing used up
        r = client.get(path(link))
        assert r.status_code == 200 and "Get my config" in r.text and "<form method=\"post\">" in r.text and "PrivateKey" not in r.text
    assert db.scalar(select(func.count()).select_from(VpnDevice)) == 0
    r = client.post(path(link))
    assert r.status_code == 201 and "data:image/png;base64," in r.text and "download=\"vortex-vpn-" in r.text and "Shown once" in r.text
    h = r.headers
    assert h["cache-control"].startswith("no-store") and h["referrer-policy"] == "no-referrer" and "noindex" in h["x-robots-tag"]
    csp = h["content-security-policy"]
    assert "default-src 'none'" in csp and "script-src" not in csp and "form-action 'self'" in csp and "frame-ancestors 'none'" in csp
    dev = db.scalars(select(VpnDevice)).one()
    assert dev.created_via == "bot" and dev.name == "Android" and len(fake.peers) == 1
    again = client.post(path(link))
    assert again.status_code == 410 and "This link has expired. Open /vpn in Telegram for a new one." in again.text
    assert client.get(path(link)).status_code == 410 and db.scalar(select(func.count()).select_from(VpnDevice)) == 1
    assert client.get("/api/members/vpn/setup/nonsense").status_code == 410
    kinds = [e.kind for e in db.scalars(select(VpnTgEvent).order_by(VpnTgEvent.id))]
    assert kinds.count("setup_link") == 1 and kinds.count("first_setup") == 1


def test_setup_link_expires_and_at_most_three_are_open(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = TG({UID: "member"})
    registered(db, t)
    links = [url_of(tap(db, t, UID, "vpn:setup:ios"), "Get my config") for _ in range(4)]
    acct = vpn.account_of(db, tg.member_of(db, UID))
    assert len(setup.open_tokens(db, acct.id)) == setup.MAX_OPEN
    assert client.get(path(links[0])).status_code == 410  # the oldest was retired
    assert [r.device_name for r in setup.open_tokens(db, acct.id)] == ["iPhone 2", "iPhone 3", "iPhone 4"]
    row = setup.find(db, links[1].rsplit("/", 1)[1])
    row.expires_at = utcnow() - dt.timedelta(seconds=1)
    db.commit()
    assert client.post(path(links[1])).status_code == 410 and db.scalar(select(func.count()).select_from(VpnDevice)) == 0


def test_setup_link_refuses_over_the_cap_or_after_leaving_and_gives_the_token_back(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake, cap=1)
    t = TG({UID: "member"})
    m = registered(db, t)
    link = url_of(tap(db, t, UID, "vpn:setup:android"), "Get my config")
    # over the monthly cap
    acct = vpn.account_of(db, m)
    vpn.update_settings(db, {"max_devices": 5})
    from app.models.vpn import VpnBrowser

    db.add(VpnBrowser(account_id=acct.id, server_id=db.scalars(select(VpnDevice.server_id)).first() or 1, username="u" * 24, secret_hash="0" * 64,
                      usage_month=utcnow().strftime("%Y-%m"), rx_bytes=2 * vpn.GB))
    db.commit()
    r = client.post(path(link))
    assert r.status_code == 403 and "used this month's 1 GB" in html.unescape(r.text) and db.scalar(select(func.count()).select_from(VpnDevice)) == 0
    assert setup.find(db, link.rsplit("/", 1)[1]) is not None  # given back: works once they can use it again
    assert "⏸ Paused until 1 " in tap(db, t, UID, "vpn:home")[2]
    db.query(VpnBrowser).delete()
    db.commit()
    # left the group: the cache the sync and the page use says no
    run(community.check(db, TG({UID: "left"}), [(m.id, UID)]))
    r = client.post(path(link))
    assert r.status_code == 403 and "Price Chat community members" in r.text and db.scalar(select(func.count()).select_from(VpnDevice)) == 0


def test_device_limit_refuses_before_making_a_link(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, _ = open_community(db, fake)
    vpn.update_settings(db, {"max_devices": 1})
    t = TG({UID: "member"})
    m = registered(db, t)
    vpn.create_device(db, m, "laptop", de.id)
    screen = tap(db, t, UID, "vpn:setup:android")
    assert "up to 1 devices" in screen[2] and db.scalar(select(func.count()).select_from(VpnSetupToken)) == 0


# --- location and devices --------------------------------------------------------------------------------------------------


def test_location_choice_is_used_for_new_setups(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, fi = open_community(db, fake)
    t = TG({UID: "member"})
    registered(db, t)
    screen = tap(db, t, UID, "vpn:loc")
    assert "New setups use this location. To move a device, set it up again." in screen[2]
    labels = [b["text"] for b in buttons(screen)]
    assert "🇫🇮 Finland · Quiet" in labels and "🇩🇪 Germany · Quiet ✓" in labels  # alphabetical by server name; Nuremberg recommended (lowest id)
    tap(db, t, UID, f"vpn:loc:{fi.id}")
    assert t.toasts[-1] == "New setups use Finland." and vpn.account_of(db, tg.member_of(db, UID)).preferred_server_id == fi.id
    assert "📍 🇫🇮 Finland" in tap(db, t, UID, "vpn:home")[2]
    link = url_of(tap(db, t, UID, "vpn:setup:android"), "Get my config")
    assert client.post(path(link)).status_code == 201
    assert db.scalars(select(VpnDevice)).one().server_id == fi.id
    fi.online = False  # an offline pick: not selectable, and new setups go to the recommended server
    db.commit()
    tap(db, t, UID, f"vpn:loc:{fi.id}")
    assert t.toasts[-1] == "That location isn't available right now."
    assert "📍 🇩🇪 Germany" in tap(db, t, UID, "vpn:home")[2]


def test_remove_a_device_with_confirmation(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = TG({UID: "member"})
    registered(db, t)
    assert client.post(path(url_of(tap(db, t, UID, "vpn:setup:ios"), "Get my config"))).status_code == 201
    dev = db.scalars(select(VpnDevice)).one()
    screen = tap(db, t, UID, "vpn:devs")
    assert "<b>iPhone</b> · 🇩🇪 Germany · not connected yet" in screen[2] and buttons(screen)[0]["callback_data"] == f"vpn:rm:{dev.id}"
    confirm = tap(db, t, UID, f"vpn:rm:{dev.id}")
    assert "stops working at once" in confirm[2] and db.get(VpnDevice, dev.id) is not None
    after = tap(db, t, UID, f"vpn:rmok:{dev.id}")
    assert t.toasts[-1] == "iPhone removed." and "No devices yet" in after[2]
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(VpnDevice)) == 0 and fake.peers == {}
    # someone else's device: never removable from here
    other = registered(db, t, OTHER)
    theirs, _, _ = vpn.create_device(db, other, "pc", db.scalars(select(vpn.VpnServer.id)).first())
    tap(db, t, UID, f"vpn:rmok:{theirs.id}")
    assert db.get(VpnDevice, theirs.id) is not None
    assert t.toasts[-1] == "That device is already gone."


# --- leaving the group revokes ---------------------------------------------------------------------------------------------


def test_leaving_the_group_switches_devices_off_at_the_next_sync(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, _ = open_community(db, fake)
    t = TG({UID: "member"})
    m = registered(db, t)
    dev, _, _ = vpn.create_device(db, m, "phone", de.id, via="bot")
    assert dev.public_key in fake.peers
    run(community.check(db, TG({UID: "left"}), [(m.id, UID)]))  # the vpn.community job (every 6 h per member) or any open of /vpn
    vpn.sync_all(db)
    assert dev.public_key not in fake.peers  # off the server; the row is kept for 30 days in case they come back
    assert "⏸ Paused" in tg.dashboard_screen(db, m, vpn.account_of(db, m))[0]


# --- real usage: vpn_active_days ----------------------------------------------------------------------------------------------


def test_daily_active_comes_from_the_sync_not_from_the_bot(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, fi = open_community(db, fake)
    fi.enabled = False  # both test servers share one fake agent: syncing the second would remove the first one's peers as unknown
    db.commit()
    t = TG({UID: "member"})
    m = registered(db, t)
    for data in ("vpn:home", "vpn:help", "vpn:devs"):
        tap(db, t, UID, data)
    dev, _, _ = vpn.create_device(db, m, "phone", de.id, via="bot")
    vpn.sync_all(db)
    assert db.scalar(select(func.count()).select_from(VpnActiveDay)) == 0  # a device that never connected isn't usage
    now = utcnow()
    fake.peers[dev.public_key].update({"rx_bytes": 5000, "tx_bytes": 700, "latest_handshake": int(now.timestamp())})
    vpn.sync_all(db, now)
    vpn.sync_all(db, now + dt.timedelta(minutes=5))
    rows = db.scalars(select(VpnActiveDay)).all()
    assert len(rows) == 1 and rows[0].day == now.date() and rows[0].account_id == dev.account_id
    assert launch.active_users(db, 1, now) == 1 and launch.connected_now(db, now) == 1
    fc = db.scalars(select(VpnTgEvent).where(VpnTgEvent.kind == "first_connect")).all()
    assert len(fc) == 1 and fc[0].tg_user_id == UID
    fake.peers[dev.public_key].update({"rx_bytes": 9000})  # the next day
    vpn.sync_all(db, now + dt.timedelta(days=1))
    assert db.scalar(select(func.count()).select_from(VpnActiveDay)) == 2 and launch.active_users(db, 7, now + dt.timedelta(days=1)) == 1
    assert db.scalar(select(func.count()).select_from(VpnTgEvent).where(VpnTgEvent.kind == "first_connect")) == 1


# --- the daily promo -------------------------------------------------------------------------------------------------------------


def _at(hour: int) -> dt.datetime:
    d = utcnow()
    return d.replace(hour=hour, minute=5, second=0, microsecond=0)


def test_promo_once_a_day_in_the_group_with_real_numbers(db: Session, live: None, fake: FakeNode, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "vpn_promo_min_users", 1, raising=False)  # the defaults (10 / 5) hide numbers this small
    monkeypatch.setattr(get_settings(), "vpn_promo_min_active", 1, raising=False)
    de, _ = open_community(db, fake)
    t = TG({UID: "member", OTHER: "member"})
    registered(db, t, UID)
    m2 = registered(db, t, OTHER)
    dev, _, _ = vpn.create_device(db, m2, "phone", de.id)
    launch.mark_active(db, {dev.account_id}, _at(13))
    db.commit()
    post = TG()
    assert run(promo.run(db, post, _at(10))) == "waiting for 14:00 UTC"
    assert run(promo.run(db, post, _at(14))) == "posted vpn (live) with numbers"
    kind, chat, caption, kb, png = post.last
    assert kind == "photo" and chat == "@thepricechat" and png[:8] == b"\x89PNG\r\n\x1a\n"
    assert url_of(post.last, "Get VPN") == "https://t.me/cryptopricechatbot?start=vpn_promo" and kb[0][0]["text"] == "🛡️ Get VPN"
    assert "free" not in caption.lower() and "Vortex VPN" in caption and "50 GB every month" in caption
    assert promo.vpn_numbers(db, _at(14)) == [("2", "members registered"), ("1", "used Vortex VPN today")]
    assert run(promo.run(db, post, _at(15))) == "already posted today" and len(post.out) == 1
    assert db.scalar(select(func.count()).select_from(VpnTgEvent).where(VpnTgEvent.kind == "promo_post")) == 1


def test_promo_preview_goes_to_the_owner_and_min_users_hides_numbers(db: Session, monkeypatch: pytest.MonkeyPatch, fake: FakeNode) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "preview", raising=False)
    monkeypatch.setattr(get_settings(), "vpn_promo_min_users", 5, raising=False)
    open_community(db, fake)
    post = TG()
    assert run(promo.run(db, post, _at(14))).startswith("no owner chat")
    owner_chat(db)
    assert run(promo.run(db, post, _at(14))) == "posted vpn (preview)"  # no numbers: fewer than 5 registered
    assert post.last[1] == str(OWNER_UID)
    assert promo.vpn_numbers(db) == []
    monkeypatch.setattr(get_settings(), "vpn_telegram_mode", "off", raising=False)
    assert run(promo.run(db, post, _at(14) + dt.timedelta(days=1))) == "off" and len(post.out) == 1


def test_promo_failure_is_retried_and_slots_take_turns(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)

    class Down(TG):
        async def send_photo(self, *a: Any, **kw: Any) -> dict[str, Any]:
            raise RuntimeError("telegram down")

    with pytest.raises(RuntimeError):
        run(promo.run(db, Down(), _at(14)))
    post = TG()
    assert run(promo.run(db, post, _at(14))).startswith("posted vpn")  # nothing went out: the next run tries again
    assert list(promo.SLOTS) == ["vpn", "services", "ai"] and promo.pick(db).key == "vpn"  # services joins only with KIWI_SERVICES_MODE on


def test_promo_job_is_registered() -> None:
    from app.jobs import build_jobs
    from app.services.runtime import AppRuntime

    names = {s.name: s for s in build_jobs(AppRuntime.from_settings(get_settings(), None, None, False))}
    assert names["vpn.promo"].interval_seconds == 600  # a vpn.* job: runs wherever the other Kiwi VPN jobs run


# --- admin -------------------------------------------------------------------------------------------------------------------


def test_admin_launch_report(client: TestClient, db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    de, fi = open_community(db, fake)
    de.traffic_included_gb = 20000
    db.commit()
    fi_id = fi.id
    t = TG({UID: "member", OTHER: "member"})
    run(bot.handle_command(db, t, UID, UID, "/start vpn_promo"))
    run(bot.handle_command(db, t, OTHER, OTHER, "/start vpn_group"))
    run(bot.handle_command(db, t, OTHER, OTHER, "/vpn"))
    m = registered(db, t, UID)
    registered(db, t, OTHER)
    dev, _, _ = vpn.create_device(db, m, "phone", de.id, via="bot")
    fake.peers[dev.public_key].update({"rx_bytes": 3 * vpn.GB, "tx_bytes": vpn.GB, "latest_handshake": int(utcnow().timestamp())})
    fi.enabled = False  # one fake agent behind both servers (see above)
    db.commit()
    vpn.sync_all(db)
    fi.enabled = True
    db.commit()
    assert fi_id
    r = client.get("/api/vpn/admin/telegram").json()
    assert r["mode"] == "live" and r["cap"] == {"monthly_cap_gb": 50, "cap_set": True, "warning": None}
    assert r["registered"]["total"] == 2 and r["registered"]["eligible"] == 2 and r["registered"]["via_bot"] == 2
    assert r["registered"]["per_day"][-1]["registrations"] == 2 and r["registered"]["per_day"][-1]["active"] == 1 and len(r["registered"]["per_day"]) == 14
    assert r["active"] == {"dau": 1, "wau": 1, "mau": 1, "connected_now": 1}
    assert r["bandwidth"]["total_bytes"] == 4 * vpn.GB
    srv = {s["name"]: s for s in r["bandwidth"]["servers"]}
    assert srv["Nuremberg"]["traffic_month_bytes"] == 4 * vpn.GB and srv["Nuremberg"]["traffic_included_gb"] == 20000 and srv["Helsinki"]["traffic_month_bytes"] == 0
    assert r["clicks"] == {"total": 3, "by_src": {"promo": 1, "group": 1, "command": 1}}
    assert r["funnel"]["clicked"] == 2 and r["funnel"]["registered"] == 2 and r["funnel"]["first_connect"] == 1
    assert r["funnel"]["click_to_registered"] == 1.0 and r["funnel"]["registered_to_connected"] == 0.5
    assert "servers" in r["fleet"] or "advice" in r["fleet"]
    vpn.update_settings(db, {"monthly_cap_gb": 0})
    r = client.get("/api/vpn/admin/telegram").json()
    assert r["cap"]["cap_set"] is False and "not set" in r["cap"]["warning"]
    assert "50 GB" in tg.dashboard_screen(db, m, vpn.account_of(db, m))[0]  # the bot still shows 50 GB, nothing changed silently


def test_admin_report_needs_the_owner_login_and_setup_pages_are_public(prod: TestClient) -> None:  # noqa: F811
    assert prod.get("/api/vpn/admin/telegram").status_code == 401
    r = prod.get("/api/members/vpn/setup/unknown-token")
    assert r.status_code == 410 and "This link has expired" in r.text and r.headers["cache-control"].startswith("no-store")
    assert prod.post("/api/members/vpn/setup/unknown-token", headers={"origin": "https://evil.example"}).status_code == 403  # cross-site form


def test_trial_wording_never_reaches_the_bot(db: Session, live: None, fake: FakeNode) -> None:  # noqa: F811
    open_community(db, fake)
    t = TG({UID: "member"})
    m = registered(db, t)
    vpn.update_settings(db, {"trial_enabled": True})  # the website's trial: members don't need it any more (owner 2026-12-18)
    text = tg.dashboard_screen(db, m, vpn.account_of(db, m))[0]
    assert "✅ Active" in text and "free" not in text.lower() and "trial" not in text.lower()
    vpn.account_of(db, m).status = "blocked"  # any refusal reads without trial or "free" wording
    db.commit()
    text = tg.dashboard_screen(db, m, vpn.account_of(db, m))[0]
    assert "⏸ Paused" in text and "free" not in text.lower()
