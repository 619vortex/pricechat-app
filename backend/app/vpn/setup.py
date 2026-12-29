"""Kiwi VPN's one-time setup links (owner, 2026-12-17: "never expose private keys in Telegram messages").

The bot never sends a WireGuard config. It sends a link to pricechat.live/api/members/vpn/setup/<token>:
- the token is 32 random characters; only its SHA-256 is stored, with the account, the chosen server and the device's name;
- it lasts 15 minutes and works once; an account has at most MAX_OPEN unused links (a new one retires the oldest);
- opening the link (GET) only shows a button: Telegram's link preview and scanners open links, and must not use it up;
- pressing the button (a same-site POST) spends the token in one conditional UPDATE (two presses can't both win), re-checks
  everything create_device checks (the account, the community group, the device limit, the monthly cap, the server) and returns
  ONE page with the config as a QR code and a download button. The private key exists only in that response: never stored,
  never logged (the request log has the route's template, not the token), never cached (no-store) and never indexed.
"""

import base64
import hashlib
import html
import logging
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow
from app.models.members import Member
from app.models.vpn import VpnAccount, VpnDevice, VpnServer, VpnSetupToken
from app.vpn import keys

logger = logging.getLogger(__name__)

TTL = timedelta(minutes=15)
MAX_OPEN = 3
PLATFORMS = {"android": "Android", "ios": "iPhone", "windows": "Windows PC"}  # windows: WireGuard for Windows + the .conf (the
# signed KiwiVPN app is the first choice on Windows and needs no setup link: it signs in itself)
PATH = "/api/members/vpn/setup/"
EXPIRED = "This link has expired. Open /vpn in Telegram for a new one."
APPS = {"android": "https://play.google.com/store/apps/details?id=com.wireguard.android",
        "ios": "https://apps.apple.com/app/wireguard/id1441195209",
        "windows": "https://www.wireguard.com/install/"}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(d: datetime | None) -> datetime | None:
    from datetime import timezone

    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def base_url() -> str:
    return (get_settings().members_public_url or "https://pricechat.live").rstrip("/")


def device_name(db: Session, account_id: int, platform: str) -> str:
    """"iPhone", then "iPhone 2", "iPhone 3"... so each of the member's devices has its own name."""
    label = PLATFORMS[platform]
    taken = {n.lower() for n in db.scalars(select(VpnDevice.name).where(VpnDevice.account_id == account_id))}
    taken |= {n.lower() for n in db.scalars(select(VpnSetupToken.device_name).where(VpnSetupToken.account_id == account_id,
                                                                                  VpnSetupToken.used_at.is_(None),
                                                                                  VpnSetupToken.expires_at > utcnow()))}
    if label.lower() not in taken:
        return label
    n = 2
    while f"{label} {n}".lower() in taken:
        n += 1
    return f"{label} {n}"


def open_tokens(db: Session, account_id: int, now: datetime | None = None) -> list[VpnSetupToken]:
    now = now or utcnow()
    return list(db.scalars(select(VpnSetupToken).where(VpnSetupToken.account_id == account_id, VpnSetupToken.used_at.is_(None),
                                                       VpnSetupToken.expires_at > now).order_by(VpnSetupToken.created_at, VpnSetupToken.id)))


def create(db: Session, acct: VpnAccount, platform: str, server_id: int | None, preview: bool = False, now: datetime | None = None,
           name: str | None = None) -> tuple[str, VpnSetupToken]:
    """(the link, its row). At most MAX_OPEN open links per account: making another retires the oldest at once."""
    if platform not in PLATFORMS:
        raise ValueError(platform)
    now = now or utcnow()
    mine = open_tokens(db, acct.id, now)
    for old in mine[: max(0, len(mine) - MAX_OPEN + 1)]:
        old.expires_at = now  # retired: it shows the expired page from now on
    token = secrets.token_urlsafe(24)
    row = VpnSetupToken(token_hash=_hash(token), account_id=acct.id, member_id=acct.member_id, server_id=server_id, platform=platform,
                        device_name=name or device_name(db, acct.id, platform), preview=preview, created_at=now, expires_at=now + TTL)
    db.add(row)
    db.flush()
    return f"{base_url()}{PATH}{token}", row


def find(db: Session, token: str, now: datetime | None = None) -> VpnSetupToken | None:
    """The open token, or None (unknown, used or expired: all look the same to the visitor)."""
    if not token or len(token) > 64:
        return None
    row = db.scalar(select(VpnSetupToken).where(VpnSetupToken.token_hash == _hash(token)))
    if row is None or row.used_at is not None or _aware(row.expires_at) <= (now or utcnow()):  # type: ignore[operator]
        return None
    return row


def consume(db: Session, token: str, now: datetime | None = None) -> VpnSetupToken | None:
    """Spends the token: one UPDATE that only an open token matches, so only one of two simultaneous presses wins."""
    now = now or utcnow()
    if not token or len(token) > 64:
        return None
    done = db.execute(update(VpnSetupToken).where(VpnSetupToken.token_hash == _hash(token), VpnSetupToken.used_at.is_(None),
                                                  VpnSetupToken.expires_at > now).values(used_at=now))
    db.commit()
    if done.rowcount != 1:
        return None
    return db.scalar(select(VpnSetupToken).where(VpnSetupToken.token_hash == _hash(token)))


def make_device(db: Session, token: str, now: datetime | None = None) -> tuple[int, str, dict[str, Any] | None]:
    """POST: (HTTP status, message, result). result = {"config", "filename", "device", "server", "platform"} on success.
    A refusal after the token was spent gives the token back, so the member can fix it (delete a device) and press again."""
    from app.security.rate_limit import LIMITS
    from app.vpn import launch
    from app.vpn import service as vpn

    row = consume(db, token, now)
    if row is None:
        return 410, EXPIRED, None
    acct = db.get(VpnAccount, row.account_id)
    member = db.get(Member, row.member_id) if row.member_id is not None else None
    if acct is None or member is None or member.status != "active":
        return 403, "This account can't use Vortex VPN.", None

    def give_back() -> None:
        db.rollback()
        db.execute(update(VpnSetupToken).where(VpnSetupToken.id == row.id).values(used_at=None))
        db.commit()

    server_id = row.server_id
    server = db.get(VpnServer, server_id) if server_id is not None else None
    if server is None or not server.enabled or not server.online or not vpn.sees(acct, server):
        best = _recommended(db, acct)
        if best is None:
            give_back()
            return 503, "No Vortex VPN location is online right now. Please try again in a few minutes.", None
        server_id = best
    try:
        vpn.device_precheck(db, member, row.device_name, server_id, row.preview, "bot")
    except vpn.VpnError as e:
        give_back()
        return e.status, str(e), None
    if LIMITS["vpn_device"].hit(str(member.id)) is not None:
        give_back()
        return 429, "Too many new devices. Please wait a few minutes and press the button again.", None
    try:
        dev, config, filename = vpn.create_device(db, member, row.device_name, server_id, row.preview, None, via="bot")
    except vpn.VpnError as e:
        give_back()
        return e.status, str(e), None
    row = db.get(VpnSetupToken, row.id)
    row.device_id = dev.id
    uid = _tg_of(db, member.id)
    launch.record_once(db, "first_setup", uid, member.id, acct.id, src=row.platform)
    db.commit()
    srv = db.get(VpnServer, server_id)
    return 201, "ok", {"config": config, "filename": filename, "device": dev.name, "server": _place(srv), "platform": row.platform}


def _tg_of(db: Session, member_id: int) -> int | None:
    from app.vpn import community

    return community.telegram_ids(db, [member_id]).get(member_id)


def _recommended(db: Session, acct: VpnAccount) -> int | None:
    from app.vpn import service as vpn

    servers = [v for v in db.scalars(select(VpnServer).where(VpnServer.enabled.is_(True)).order_by(VpnServer.id)) if vpn.sees(acct, v)]
    return vpn.recommended_id(servers, vpn.device_counts(db))


COUNTRIES = {"DE": "Germany", "FI": "Finland", "NL": "Netherlands", "US": "United States", "SG": "Singapore", "GB": "United Kingdom",
             "FR": "France", "SE": "Sweden", "CH": "Switzerland", "JP": "Japan", "AE": "United Arab Emirates"}


def flag(cc: str) -> str:
    cc = (cc or "").upper()
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in cc) if len(cc) == 2 and cc.isalpha() else "🌍"


def country(server: VpnServer | None) -> str:
    if server is None:
        return "?"
    return COUNTRIES.get((server.country_code or "").upper()) or server.region or server.name


def _place(server: VpnServer | None) -> str:
    return f"{flag(server.country_code if server else '')} {country(server)}"


# --- the pages -----------------------------------------------------------------------------------------------------------------


def headers(nonce: str) -> dict[str, str]:
    return {"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Content-Security-Policy": (f"default-src 'none'; style-src 'nonce-{nonce}'; img-src data:; form-action 'self'; "
                                        "base-uri 'none'; frame-ancestors 'none'")}


CSS = """*{box-sizing:border-box}body{margin:0;background:#070b09;color:#f6f8f4;font:16px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:440px;margin:0 auto;padding:28px 20px 40px}.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:20px}
.dot{width:36px;height:36px;border-radius:50%;display:block}
.card{background:#0d1d15;border:1px solid rgba(0,229,143,.18);border-radius:16px;padding:20px;margin-top:18px}
h1{font-size:22px;margin:0 0 6px}p{margin:8px 0;color:#bcc7bf}ol{padding-left:20px;color:#bcc7bf}li{margin:6px 0}
.btn{display:block;width:100%;text-align:center;border:0;border-radius:12px;padding:14px;font-weight:700;font-size:17px;
background:#00e58f;color:#03140c;text-decoration:none;cursor:pointer;margin-top:14px}.btn.alt{background:#1a3726;color:#f6f8f4}
.qr{display:block;margin:12px auto;background:#fff;padding:10px;border-radius:12px;max-width:100%;image-rendering:pixelated}
.warn{font-size:14px;color:#ff9f5a}.muted{font-size:13px;color:#84918a}"""


def _badge() -> str:
    """The canonical Kiwi on its #00e58f disc, inline (the CSP allows img-src data: only: nothing is fetched)."""
    from app.kiwi.cards import badge_data_uri

    return badge_data_uri(72)


def _page(nonce: str, title: str, body: str) -> str:
    return (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<meta name=\"referrer\" content=\"no-referrer\"><meta name=\"robots\" content=\"noindex,nofollow\"><title>{html.escape(title)}</title>"
            f"<style nonce=\"{nonce}\">{CSS}</style></head><body><main><div class=\"brand\"><img class=\"dot\" src=\"{_badge()}\" alt=\"\" width=\"36\" height=\"36\">Vortex VPN</div>{body}</main></body></html>")


def bot_link() -> str:
    from app.db.session import SessionLocal
    from app.telegram.ingestion import get_bot_state

    try:
        with SessionLocal() as db:
            name = get_bot_state(db).bot_username or "cryptopricechatbot"
    except Exception:  # noqa: BLE001 - a page never fails over the bot's name
        name = "cryptopricechatbot"
    return f"https://t.me/{name}?start=vpn"


def expired_page(nonce: str, message: str = EXPIRED, bot: str | None = None) -> str:
    bot = bot or "https://t.me/cryptopricechatbot?start=vpn"
    return _page(nonce, "Vortex VPN", f"<div class=\"card\"><h1>Link not available</h1><p>{html.escape(message)}</p>"
                                    f"<a class=\"btn\" href=\"{html.escape(bot)}\">Open Vortex VPN in Telegram</a></div>")


def get_page(db: Session, token: str, nonce: str) -> tuple[int, str]:
    """GET: never spends the token. Shows what will be set up and one button (a form POST to this same address)."""
    from app.vpn import launch

    row = find(db, token)
    if row is None:
        return 410, expired_page(nonce, bot=bot_link())
    try:  # the funnel's "opened the setup page" (Telegram id and account only); never stops the page
        launch.record(db, "link_open", _tg_of(db, row.member_id) if row.member_id is not None else None, row.member_id, row.account_id, src=row.platform)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
    server = db.get(VpnServer, row.server_id) if row.server_id is not None else None
    label = {"windows": "Windows"}.get(row.platform, PLATFORMS.get(row.platform, row.platform))
    tip = {"ios": "<p class=\"warn\">Opened inside Telegram? Tap the Safari icon (or ⋯ › Open in Safari) first, so the download "
                  "can be saved. Then press the button.</p>",
           "android": "<p class=\"muted\">If the download doesn't start inside Telegram, tap ⋮ › Open in Chrome first.</p>",
           "windows": ""}.get(row.platform, "")
    body = (f"<div class=\"card\"><h1>Set up {html.escape(row.device_name)}</h1><p>📍 {html.escape(_place(server))}</p>"
            f"<ol><li>Install WireGuard (once).</li><li>Press <b>Get my config</b>.</li><li>Open the file in WireGuard and switch it on.</li></ol>"
            f"<a class=\"btn alt\" href=\"{APPS[row.platform]}\">Get WireGuard for {label}</a>{tip}"
            "<form method=\"post\"><button class=\"btn\" type=\"submit\">🔐 Get my config</button></form>"
            "<p class=\"muted\">The config is made when you press the button and is shown only once. This link works once and "
            "for 15 minutes.</p></div>")
    return 200, _page(nonce, "Vortex VPN setup", body)


def post_page(db: Session, token: str, nonce: str) -> tuple[int, str]:
    status, message, out = make_device(db, token)
    if out is None:
        if status == 410:
            return 410, expired_page(nonce, bot=bot_link())
        return status, expired_page(nonce, message, bot_link())
    import segno

    qr = segno.make(out["config"], error="m").png_data_uri(scale=5, border=2)
    data = base64.b64encode(out["config"].encode()).decode()
    fn = html.escape(out["filename"])
    if out["platform"] == "windows":
        steps = ("<li>Click <b>Download</b> to save the file.</li>"
                 "<li>In WireGuard click <b>Import tunnel(s) from file</b> and pick it.</li>"
                 "<li>Click <b>Activate</b>.</li>")
    elif out["platform"] == "ios":
        steps = ("<li>Tap <b>Download</b>, then <b>Open in WireGuard</b> (or open the file from Files and share it to WireGuard).</li>"
                 "<li>Or on another screen: in WireGuard tap <b>+</b> › <b>Create from QR code</b> and scan the code.</li>"
                 "<li>Allow the VPN configuration, then switch it on.</li>")
    else:
        steps = ("<li>Tap <b>Download</b>. In WireGuard tap <b>+</b> › <b>Import from file or archive</b> and pick the file.</li>"
                 "<li>Or on another screen: in WireGuard tap <b>+</b> › <b>Scan from QR code</b> and scan the code.</li>"
                 "<li>Allow the connection request, then switch it on.</li>")
    body = (f"<div class=\"card\"><h1>✅ {html.escape(out['device'])} is ready</h1><p>📍 {html.escape(out['server'])}</p>"
            f"<a class=\"btn\" href=\"data:application/octet-stream;base64,{data}\" download=\"{fn}\">⬇️ Download {fn}</a>"
            f"<img class=\"qr\" alt=\"Your WireGuard config as a QR code\" width=\"300\" src=\"{qr}\">"
            f"<ol>{steps}</ol><p class=\"warn\">Shown once. It holds your private key: don't share it or screenshot it for anyone. "
            "Lost it? Remove the device in /vpn and set it up again.</p></div>")
    return 201, _page(nonce, "Vortex VPN setup", body)
