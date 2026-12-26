"""Kiwi VPN in the Price Chat Telegram bot (owner, 2026-12-17): register with your Telegram account and get VPN access in a few taps.

One message per member, edited in place (callbacks "vpn:*"):
- not in @thepricechat: join, then "I've joined" (a live getChatMember on that person's own id);
- a member without Kiwi VPN yet: a short pitch and "Activate": re-checks the group live, signs in with the Telegram identity
  (members.service.sign_in_with: an existing link is reused, never a second Passport) and makes the VPN account
  (service.account_of) - the same account the website and the apps use;
- the dashboard: status, location, this month's data, devices; set up a device (a one-time setup link, app/vpn/setup.py: no
  config and no key is ever sent in Telegram), pick the location for new setups, remove devices, help.

VPN_TELEGRAM_MODE: off (the old /vpn text, with setup links), preview (this for the owner and VPN testers only), live (everyone).
Nothing here is a second VPN system: access, devices, caps, servers and revocation are app/vpn/service.py's.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import brand
from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.members import LinkedIdentity, Member
from app.models.predictions import PredTgUser
from app.models.vpn import VpnAccount, VpnDevice, VpnServer
from app.vpn import community, launch, setup

logger = logging.getLogger(__name__)

PREFIX = "vpn:"
SITE = "https://pricechat.live"
DEFAULT_CAP_GB = 50  # shown while Admin has no monthly cap set (the admin endpoint flags it; nothing is changed silently)
GB = 1024 ** 3
START = "vpn"  # /start vpn, /start vpn_<src>
SRC_OK = set("abcdefghijklmnopqrstuvwxyz0123456789_")
APPS = setup.APPS
BACK = [{"text": "‹ Back", "callback_data": "vpn:home"}]


def mode() -> str:
    m = str(getattr(get_settings(), "vpn_telegram_mode", "off") or "off")
    return m if m in ("off", "preview", "live") else "off"


def member_of(db: Session, uid: int) -> Member | None:
    li = db.scalar(select(LinkedIdentity).where(LinkedIdentity.platform == "telegram", LinkedIdentity.status == "active",
                                                LinkedIdentity.platform_user_id == str(uid)))
    m = db.get(Member, li.member_id) if li is not None else None
    return m if m is not None and m.status == "active" else None


def is_owner(db: Session, uid: int) -> bool:
    from app.members.gummy_welcome import is_owner_tg

    try:
        return is_owner_tg(db, uid)
    except Exception:  # noqa: BLE001
        return False


def is_tester(db: Session, uid: int) -> bool:
    from app.vpn import service as vpn

    m = member_of(db, uid)
    acct = db.scalar(select(VpnAccount).where(VpnAccount.member_id == m.id)) if m is not None else None
    return acct is not None and vpn.is_tester(acct)


TESTER_COMMANDS = {"/vpntester"}  # owner 2026-12-27 ("lets work on getting it test mode"): add VPN testers from Telegram


def is_tester_command(text: str) -> bool:
    return bool(text) and text.strip().split()[0].split("@")[0].lower() in TESTER_COMMANDS


def _member_named(db: Session, name: str) -> Member | None:
    """A Price Chat username, or the @username of a linked Telegram account."""
    from sqlalchemy import func

    name = name.strip().lstrip("@").lower()
    m = db.scalar(select(Member).where(func.lower(Member.username) == name))
    if m is None:
        li = db.scalar(select(LinkedIdentity).where(LinkedIdentity.platform == "telegram", LinkedIdentity.status == "active",
                                                    func.lower(LinkedIdentity.username) == name))
        m = db.get(Member, li.member_id) if li is not None else None
    return m


def tester_reply(db: Session, uid: int, text: str, group: bool) -> str | None:
    """/vpntester (the list), /vpntester @name [days] (default 14, at most 90; 0 ends it). The owner only, in a private chat only:
    anyone else gets nothing back. The same rule as Admin > System > VPN > Testers (service.set_tester)."""
    if group or not is_owner(db, uid):
        return None
    from app.vpn import service as vpn

    parts = text.strip().split()[1:]
    if not parts:
        rows = db.execute(select(Member.username, VpnAccount.tester_until).join(VpnAccount, VpnAccount.member_id == Member.id)
                          .where(VpnAccount.tester_until > utcnow()).order_by(VpnAccount.tester_until)).all()
        if not rows:
            return "No VPN testers yet. Add one: /vpntester @username 14"
        return "VPN testers:\n" + "\n".join(f"• {escape(u or '?')} until {t:%b} {t.day}" for u, t in rows) + "\n\nEnd one: /vpntester @username 0"
    try:
        days = int(parts[1]) if len(parts) > 1 else 14
    except ValueError:
        return "Days must be a number: /vpntester @username 14"
    m = _member_named(db, parts[0])
    if m is None:
        return f"Nobody called {escape(parts[0])} has a Price Chat account yet. They need to open the bot and sign in once (/start)."
    try:
        out = vpn.set_tester(db, m.username, days)
    except vpn.VpnError as e:
        return escape(str(e))
    if out["tester_until"] is None:
        return f"{escape(m.username)} is no longer a VPN tester."
    return f"✅ {escape(m.username)} is a VPN tester for {days} days. They can open /vpn in this bot now."


async def handle_tester_command(db: Session, client: Any, chat_id: int, user_id: int, text: str, group: bool) -> None:
    msg = tester_reply(db, user_id, text, group)
    if msg:
        await client.send_message(chat_id, msg, html=True)


def open_for(db: Session, uid: int) -> bool:
    """Who gets the new /vpn: everyone (live), the owner and VPN testers (preview), nobody (off)."""
    m = mode()
    return m == "live" or (m == "preview" and (is_owner(db, uid) or is_tester(db, uid)))


def bot_name(db: Session) -> str:
    from app.telegram.ingestion import get_bot_state

    try:
        return get_bot_state(db).bot_username or "cryptopricechatbot"
    except Exception:  # noqa: BLE001
        return "cryptopricechatbot"


def start_url(db: Session, src: str) -> str:
    return f"https://t.me/{bot_name(db)}?start=vpn_{src}"


def parse_start(payload: str) -> str | None:
    """'vpn' -> 'start', 'vpn_promo' -> 'promo'; anything else None."""
    p = (payload or "").strip().lower()
    if p == START:
        return "start"
    if p.startswith(START + "_") and 1 <= len(p) - 4 <= 20 and set(p[4:]) <= SRC_OK:
        return p[4:]
    return None


# --- group membership, live -------------------------------------------------------------------------------------------


async def in_group(db: Session, client: Any, uid: int, member_id: int | None, force: bool = False) -> bool | None:
    """Is this Telegram account in the community group? A "yes" checked in the last few hours is trusted (community.CHECK_EVERY),
    anything else is asked now. Telegram failing: the last answer, or None when there is none. Stored on the same cache the
    5-minute sync reads (pred_tg_users), so leaving the group ends access through the existing path."""
    from app.telegram.errors import TelegramRequestError

    now = utcnow()
    row = db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == uid))
    checked = row.group_checked_at.replace(tzinfo=timezone.utc) if row is not None and row.group_checked_at is not None and row.group_checked_at.tzinfo is None else (row.group_checked_at if row is not None else None)
    if not force and row is not None and row.in_group and checked is not None and now - checked < community.CHECK_EVERY:
        return True
    try:
        info = await client.get_chat_member(community.group(), uid)
        yes = community.in_group(info if isinstance(info, dict) else {})
    except TelegramRequestError as e:
        if not any(k in str(e).lower() for k in community.NOT_FOUND):
            logger.info("vpn tg: membership check failed, last answer kept (%s)", type(e).__name__)
            return row.in_group if row is not None else None
        yes = False
    except Exception as e:  # noqa: BLE001 - Telegram down: the last answer stays
        logger.info("vpn tg: membership check failed, last answer kept (%s)", type(e).__name__)
        return row.in_group if row is not None else None
    if row is None:
        row = PredTgUser(tg_user_id=uid, first_name="", note=f"linked:{member_id}" if member_id else "vpn")
        db.add(row)
    row.in_group, row.group_checked_at = yes, now
    db.commit()
    return yes


# --- screens (text, buttons) -------------------------------------------------------------------------------------------


def _servers(db: Session, acct: VpnAccount | None) -> list[VpnServer]:
    from app.vpn import service as vpn

    return [v for v in db.scalars(select(VpnServer).where(VpnServer.enabled.is_(True)).order_by(VpnServer.name, VpnServer.id)) if vpn.sees(acct, v)]


def location(db: Session, acct: VpnAccount) -> VpnServer | None:
    """The member's pick if it can still be used, else the recommended server (online, not full, lowest load)."""
    from app.vpn import service as vpn

    servers = _servers(db, acct)
    counts = vpn.device_counts(db)
    pick = next((v for v in servers if v.id == acct.preferred_server_id), None)
    if pick is not None and pick.online and counts.get(pick.id, 0) < pick.capacity:
        return pick
    best = vpn.recommended_id(servers, counts)
    return next((v for v in servers if v.id == best), None)


def place(server: VpnServer | None) -> str:
    return f"{setup.flag(server.country_code)} {setup.country(server)}" if server is not None else "No location online right now"


def countries_line(db: Session) -> str:
    """'🇩🇪 Germany · 🇫🇮 Finland' from the public servers that are switched on: never a country we don't serve."""
    seen: list[str] = []
    for v in sorted(_servers(db, None), key=lambda v: v.id):  # the order they were added (Germany, then Finland)
        p = place(v)
        if p not in seen:
            seen.append(p)
    return " · ".join(seen)


def cap_gb(db: Session) -> int:
    from app.vpn import service as vpn

    return vpn.settings(db).monthly_cap_gb or DEFAULT_CAP_GB


def bar(used: float, cap: float, n: int = 10) -> str:
    full = 0 if cap <= 0 else min(n, round(n * used / cap))
    if used > 0 and full == 0:
        full = 1
    return "▰" * full + "▱" * (n - full)


def ago(at: datetime | None, now: datetime) -> str:
    if at is None:
        return "not connected yet"
    at = at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at
    s = (now - at).total_seconds()
    if s < 120:
        return "last connected just now"
    if s < 3600:
        return f"last connected {int(s // 60)} min ago"
    if s < 86400:
        return f"last connected {int(s // 3600)} h ago"
    return f"last connected {int(s // 86400)} days ago"


def _day(d: datetime) -> str:
    return f"{d.day} {d:%b}"


def join_screen(db: Session) -> tuple[str, list[list[dict[str, str]]]]:
    url = community.join_url() or "https://t.me/thepricechat"
    return ("🛡️ <b>Vortex VPN</b> is for Price Chat members.\nJoin the group, then tap Check.",
            [[{"text": "Join Price Chat", "url": url}], [{"text": "✅ I've joined", "callback_data": "vpn:check"}]])


def unknown_screen() -> tuple[str, list[list[dict[str, str]]]]:
    return ("🛡️ <b>Vortex VPN</b>\nI couldn't check your Price Chat membership just now. Please try again in a moment.",
            [[{"text": "Try again", "callback_data": "vpn:check"}]])


def pitch_screen(db: Session) -> tuple[str, list[list[dict[str, str]]]]:
    where = countries_line(db)
    lines = ["🛡️ <b>Vortex VPN for Price Chat members</b>", " · ".join(x for x in [f"{cap_gb(db)} GB every month", where] if x),
             "Windows, Android and iPhone", "Your Telegram account becomes your Price Chat Passport.", "",
             f"<a href=\"{SITE}/vpn/terms\">Terms</a> · <a href=\"{SITE}/vpn/privacy\">Privacy</a>"]
    return "\n".join(lines), [[{"text": "🛡️ Activate Vortex VPN", "callback_data": "vpn:activate"}]]


def dashboard_screen(db: Session, member: Member, acct: VpnAccount, preview: bool = False, now: datetime | None = None) -> tuple[str, list[list[dict[str, str]]]]:
    from app.vpn import service as vpn

    now = now or utcnow()
    s = vpn.settings(db)
    ok, reason = vpn.eligibility(db, acct, preview)
    cap = cap_gb(db)
    used = vpn.account_usage(db, acct.id, now)
    paused = vpn.usage_out(db, acct, s, now)["paused_until"]
    over = s.monthly_cap_gb > 0 and (paused is not None or used >= s.monthly_cap_gb * GB)
    if over:
        status = f"⏸ Paused until {_day(vpn.next_month(now))} (this month's data is used up)"
    elif ok:
        status = "✅ Active"
    else:
        why = reason or "not available right now"
        if "free" in why.lower():  # the website's trial / payment wording (trial and payments are off in community mode): never "free" here
            why = f"not available on your account right now. Details: {SITE}/vpn"
        status = f"⏸ Paused · {escape(why)}"
    devices = list(db.scalars(select(VpnDevice).where(VpnDevice.account_id == acct.id)))
    last = max((d.last_handshake for d in devices if d.last_handshake is not None), default=None)
    max_dev = vpn.OWNER_MAX_DEVICES if acct.is_owner else s.max_devices
    dev_line = f"📱 Devices: {len(devices)} of {max_dev} · " + (ago(last, now) if devices else "set one up below")
    text = "\n".join([f"🛡️ <b>Vortex VPN</b> · {status}", f"📍 {place(location(db, acct))}",
                      f"📊 This month: {used / GB:.1f} of {cap} GB", f"{bar(used / GB, cap)} · resets {_day(vpn.next_month(now))}", dev_line])
    kb = [[{"text": "📲 Set up a device", "callback_data": "vpn:setup"}, {"text": "📍 Location", "callback_data": "vpn:loc"}],
          [{"text": "📱 My devices", "callback_data": "vpn:devs"}, {"text": "❓ Help", "callback_data": "vpn:help"}]]
    return text, kb


def setup_menu() -> tuple[str, list[list[dict[str, str]]]]:
    return ("📲 <b>Set up a device</b>\nWhich device?",
            [[{"text": "🤖 Android", "callback_data": "vpn:setup:android"}, {"text": "🍎 iPhone", "callback_data": "vpn:setup:ios"},
              {"text": "🪟 Windows", "callback_data": "vpn:setup:windows"}], BACK])


WINDOWS_APP = f"{SITE}/downloads/KiwiVPN-Setup.exe"  # the signed KiwiVPN for Windows installer (frontend/public/downloads)


def windows_screen() -> tuple[str, list[list[dict[str, str]]]]:
    return ("🪟 <b>Windows</b>\n1. Download Vortex VPN for Windows (signed installer) and run it.\n2. Sign in with your Telegram account.\n"
            "3. Press Connect.\nAlready use WireGuard? Get a config file instead.",
            [[{"text": "⬇️ Vortex VPN for Windows", "url": WINDOWS_APP}],
             [{"text": "Use WireGuard instead", "callback_data": "vpn:setup:wgwin"}], BACK])


def phone_screen(platform: str, url: str, server: VpnServer | None, name: str) -> tuple[str, list[list[dict[str, str]]]]:
    store = {"android": "Play Store", "ios": "App Store", "windows": "website"}[platform]
    icon = {"android": "🤖", "ios": "🍎", "windows": "🪟"}[platform]
    text = (f"{icon} <b>{escape(name)}</b> · 📍 {place(server)}\n"
            f"1. Install <a href=\"{APPS[platform]}\">WireGuard</a> from the {store}.\n"
            "2. Tap 🔐 Get my config (works once, for 15 minutes).\n"
            + ("3. Open the file in WireGuard and switch it on." if platform != "windows" else "3. In WireGuard: Import tunnel(s) from file, then Activate."))
    return text, [[{"text": "🔐 Get my config", "url": url}], [{"text": f"⬇️ WireGuard ({store})", "url": APPS[platform]}], BACK]


def load_word(server: VpnServer, count: int) -> str:
    if not server.online:
        return "Offline"
    share = count / server.capacity if server.capacity > 0 else 1.0
    return "Quiet" if share < 0.6 else "Busy" if share < 0.95 else "Full"


def location_screen(db: Session, acct: VpnAccount) -> tuple[str, list[list[dict[str, str]]]]:
    from app.vpn import service as vpn

    servers = _servers(db, acct)
    counts = vpn.device_counts(db)
    now_at = location(db, acct)
    names = [place(v) for v in servers]
    rows = []
    for v, p in zip(servers, names):
        label = p if names.count(p) == 1 else f"{p} · {v.name}"
        rows.append([{"text": f"{label} · {load_word(v, counts.get(v.id, 0))}{' ✓' if now_at is not None and v.id == now_at.id else ''}",
                      "callback_data": f"vpn:loc:{v.id}"}])
    text = (f"📍 <b>Location</b>\nNow: {place(now_at)}\nNew setups use this location. To move a device, set it up again.")
    return text, rows + [BACK]


def devices_screen(db: Session, acct: VpnAccount, now: datetime | None = None) -> tuple[str, list[list[dict[str, str]]]]:
    now = now or utcnow()
    devices = list(db.scalars(select(VpnDevice).where(VpnDevice.account_id == acct.id).order_by(VpnDevice.created_at, VpnDevice.id)))
    if not devices:
        return "📱 <b>My devices</b>\nNo devices yet. Tap Set up a device to add one.", [[{"text": "📲 Set up a device", "callback_data": "vpn:setup"}], BACK]
    servers = {v.id: v for v in db.scalars(select(VpnServer))}
    lines = ["📱 <b>My devices</b>"] + [f"• <b>{escape(d.name)}</b> · {place(servers.get(d.server_id))} · {ago(d.last_handshake, now)}" for d in devices]
    kb = [[{"text": f"🗑 Remove {d.name}"[:60], "callback_data": f"vpn:rm:{d.id}"}] for d in devices]
    return "\n".join(lines), kb + [BACK]


def confirm_screen(dev: VpnDevice) -> tuple[str, list[list[dict[str, str]]]]:
    return (f"Remove <b>{escape(dev.name)}</b>? It stops working at once.",
            [[{"text": "🗑 Yes, remove", "callback_data": f"vpn:rmok:{dev.id}"}, {"text": "Cancel", "callback_data": "vpn:devs"}]])


def help_screen(db: Session) -> tuple[str, list[list[dict[str, str]]]]:
    from app.vpn import service as vpn

    text = ("❓ <b>Vortex VPN help</b>\n"
            f"• Up to {vpn.settings(db).max_devices} devices and {cap_gb(db)} GB a month, reset on the 1st.\n"
            "• It's for Price Chat members: stay in @thepricechat to keep it.\n"
            "• A config link works once, for 15 minutes. Need another? Set up a device again.\n"
            "• New location for a device? Remove it, pick the location, set it up again.\n"
            f"<a href=\"{SITE}/vpn/terms\">Terms</a> · <a href=\"{SITE}/vpn/privacy\">Privacy</a>")
    return text, [[{"text": "💬 Support", "url": f"{SITE}/contact"}], BACK]


def message_screen(text: str, back: str = "vpn:home") -> tuple[str, list[list[dict[str, str]]]]:
    return text, [[{"text": "‹ Back", "callback_data": back}]]


# --- the flow ---------------------------------------------------------------------------------------------------------


def _account(db: Session, member: Member | None) -> VpnAccount | None:
    return db.scalar(select(VpnAccount).where(VpnAccount.member_id == member.id)) if member is not None else None


async def home(db: Session, client: Any, uid: int, force: bool = False) -> tuple[str, list[list[dict[str, str]]]]:
    """The right screen for this Telegram user now: join, pitch or dashboard (with "‹ Kiwi Services" once that menu is open to them)."""
    from app.kiwi import registry

    member = member_of(db, uid)
    yes = await in_group(db, client, uid, member.id if member else None, force)
    acct = _account(db, member)
    if yes is None:
        out = unknown_screen()
    elif not yes:
        out = join_screen(db)
    elif member is None or acct is None:
        out = pitch_screen(db)
    else:
        out = dashboard_screen(db, member, acct, is_owner(db, uid))
        db.commit()
    if registry.open_for(db, uid):
        out = (out[0], [*out[1], [{"text": "‹ Vortex AI Services", "callback_data": "svc:menu"}]])
    return out


async def open_dashboard(db: Session, client: Any, chat_id: int, uid: int, src: str = "command") -> None:
    """Sends the Kiwi VPN message for this person (the entry point other menus call: /vpn, /start vpn_<src>, a future Kiwi
    Services menu). Records the click (with its source) and the view. Private chats only."""
    if int(chat_id) != int(uid):
        return
    launch.record(db, "click", uid, src=src)
    launch.record(db, "view", uid, src=src)
    db.commit()
    text, kb = await home(db, client, uid)
    await client.send_message(chat_id, text, kb, html=True)


async def group_reply(db: Session, client: Any, chat_id: int, reply_to: int | None = None) -> None:
    """/vpn in a group: one short line and a button that opens the bot privately. Nothing is registered in the group."""
    await client.send_message(chat_id, "🛡️ <b>Vortex VPN</b> for Price Chat members: set it up in a private chat with me.",
                              [[{"text": "🛡️ Get VPN", "url": start_url(db, "group")}]], html=True, reply_to=reply_to)


def _has_button(screen: tuple[str, list[list[dict[str, str]]]], data: str) -> bool:
    """Which screen this is, by its buttons: callback data never changes, names and emoji do."""
    return any(b.get("callback_data") == data for row in screen[1] for b in row)


async def _edit(client: Any, chat_id: int, message_id: int, screen: tuple[str, list[list[dict[str, str]]]]) -> None:
    try:
        await client.edit_message_text(chat_id, message_id, screen[0], html=True, buttons=screen[1])
    except Exception as e:  # noqa: BLE001 - "message is not modified" and friends: the screen is already right
        if "not modified" not in str(e).lower():
            raise


LINK_BROKEN = f"Your Telegram is linked to a Price Chat Passport that can't be used here. Open {SITE}/passport to check it."


async def passport_for(db: Session, client: Any, uid: int, user: dict[str, Any]) -> Member | str | None:
    """The one activation path (Kiwi VPN and Kiwi Services): a live group check, then the Telegram identity signs in (an existing
    link is reused: never a second Passport). The Member; None when not in the group; a short refusal otherwise."""
    from app.members.service import MemberError, sign_in_with

    if not await in_group(db, client, uid, None, force=True):
        return None
    try:
        member = sign_in_with(db, {"platform": "telegram", "id": uid, "username": user.get("username"),
                                   "display_name": " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x) or None}, "login", None)
    except MemberError as e:
        db.rollback()
        return str(e)
    if member_of(db, uid) is None or member_of(db, uid).id != member.id:  # type: ignore[union-attr]
        return LINK_BROKEN
    row = db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == uid))
    if row is not None and row.note == "vpn":
        row.note = f"linked:{member.id}"
    return member


async def activate(db: Session, client: Any, uid: int, user: dict[str, Any]) -> tuple[str, list[list[dict[str, str]]]] | str:
    """One tap: passport_for (group check + Passport), then the VPN account is made. Returns the dashboard, or a short refusal
    for the callback's toast."""
    from app.vpn import service as vpn

    member = await passport_for(db, client, uid, user)
    if member is None:
        return join_screen(db)
    if member == LINK_BROKEN:
        return message_screen(LINK_BROKEN)
    if isinstance(member, str):
        return member
    new = _account(db, member) is None
    acct = vpn.account_of(db, member)
    if new:
        launch.record_once(db, "registered", uid, member.id, acct.id, src="bot")
    db.commit()
    out = dashboard_screen(db, member, acct, is_owner(db, uid))
    db.commit()
    return out


async def make_link(db: Session, uid: int, platform: str) -> tuple[str, list[list[dict[str, str]]]]:
    from app.security.rate_limit import LIMITS
    from app.vpn import service as vpn

    member = member_of(db, uid)
    acct = _account(db, member)
    if member is None or acct is None:
        return pitch_screen(db)
    server = location(db, acct)
    if server is None:
        return message_screen("No Vortex VPN location is online right now. Please try again in a few minutes.", "vpn:setup")
    preview = is_owner(db, uid)
    name = setup.device_name(db, acct.id, platform)
    try:
        vpn.device_precheck(db, member, name, server.id, preview, "bot")
    except vpn.VpnError as e:
        return message_screen(escape(str(e)), "vpn:setup")
    if LIMITS["vpn_setup_link"].hit(str(uid)) is not None:
        return message_screen("Too many setup links. Please wait a few minutes.", "vpn:setup")
    url, row = setup.create(db, acct, platform, server.id, preview)
    launch.record(db, "setup_link", uid, member.id, acct.id, src=platform)
    db.commit()
    return phone_screen(platform, url, server, row.device_name)


async def handle_callback(db: Session, client: Any, cq: dict[str, Any]) -> None:
    from app.security.rate_limit import LIMITS
    from app.vpn import service as vpn

    user = cq.get("from") or {}
    uid = int(user.get("id") or 0)
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    data = str(cq.get("data") or "")[len(PREFIX):]
    if not uid or chat.get("type") != "private" or int(chat.get("id") or 0) != uid or not open_for(db, uid):
        await client.answer_callback(cq.get("id"), "")
        return
    if LIMITS["vpn_tg"].hit(str(uid)) is not None:
        await client.answer_callback(cq.get("id"), "One moment, please.")
        return
    chat_id, mid = chat["id"], msg.get("message_id")
    parts = data.split(":")
    toast = ""
    if parts[0] == "open":  # a button elsewhere (the /start welcome, a future services menu): a new message
        await client.answer_callback(cq.get("id"), "")
        await open_dashboard(db, client, chat_id, uid, parts[1] if len(parts) > 1 and set(parts[1]) <= SRC_OK else "menu")
        return
    if parts[0] in ("home", "check"):
        screen = await home(db, client, uid, force=parts[0] == "check")
        if parts[0] == "check" and screen == join_screen(db):  # what the screen is, never its brand text
            toast = "Not in the group yet."
    elif parts[0] == "activate":
        if LIMITS["vpn_tg_activate"].hit(str(uid)) is not None:
            await client.answer_callback(cq.get("id"), "One moment, please.")
            return
        got = await activate(db, client, uid, user)
        if isinstance(got, str):
            await client.answer_callback(cq.get("id"), got[:200], alert=True)
            return
        screen = got
        toast = f"✅ {brand.VPN} is ready" if _has_button(got, "vpn:setup") else ""  # the dashboard
    else:
        member = member_of(db, uid)
        acct = _account(db, member)
        if member is None or acct is None:
            screen = await home(db, client, uid)
        elif parts[0] == "setup" and len(parts) == 1:
            screen = setup_menu()
        elif parts[0] == "setup" and parts[1] == "windows":
            screen = windows_screen()
        elif parts[0] == "setup" and parts[1] == "wgwin":  # WireGuard for Windows with a config file
            screen = await make_link(db, uid, "windows")
        elif parts[0] == "setup" and parts[1] in setup.PLATFORMS:
            screen = await make_link(db, uid, parts[1])
        elif parts[0] == "loc" and len(parts) == 1:
            screen = location_screen(db, acct)
        elif parts[0] == "loc" and parts[1].isdigit():
            server = next((v for v in _servers(db, acct) if v.id == int(parts[1])), None)
            if server is None or load_word(server, vpn.device_counts(db).get(server.id, 0)) in ("Offline", "Full"):
                toast = "That location isn't available right now."
            else:
                acct.preferred_server_id = server.id
                db.commit()
                toast = f"New setups use {setup.country(server)}."
            screen = location_screen(db, acct)
        elif parts[0] == "devs":
            screen = devices_screen(db, acct)
        elif parts[0] in ("rm", "rmok") and len(parts) > 1 and parts[1].isdigit():
            dev = db.get(VpnDevice, int(parts[1]))
            if dev is None or dev.account_id != acct.id:
                toast = "That device is already gone."
                screen = devices_screen(db, acct)
            elif parts[0] == "rm":
                screen = confirm_screen(dev)
            else:
                name = dev.name
                await asyncio.to_thread(vpn.delete_device, db, member, dev.id)  # off the server now (the sync retries a failure)
                toast = f"{name} removed."
                screen = devices_screen(db, acct)
        elif parts[0] == "help":
            screen = help_screen(db)
        else:
            screen = await home(db, client, uid)
    await client.answer_callback(cq.get("id"), toast)
    if mid is not None:
        await _edit(client, chat_id, mid, screen)
    else:
        await client.send_message(chat_id, screen[0], screen[1], html=True)
    db.commit()

