"""The Kiwi Services registry: every planned service, in the menu's order, and whether it is open.

A service's status is "available" or "soon", stored in ex_settings "kiwi_services" (Admin › Kiwi Services). The guard: a service
can only be "available" when a handler for it exists in code (HANDLERS). Today only KiwiVPN (and My Account) have one, so nothing
else can be switched on by mistake, and a stored "available" without a handler (say, after a rollback) still reads "soon": an
unavailable service is never advertised as working.

KIWI_SERVICES_MODE: off (nothing; the VPN-only bot as before) | preview (the owner and Kiwi VPN testers) | live (everyone).
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.db.base import utcnow

STATE_KEY = "kiwi_services"
STATUSES = ("available", "soon")


@dataclass(frozen=True)
class Service:
    key: str
    emoji: str
    name: str  # as on the menu button
    line: str  # one honest line of what it will do (Coming Soon card)
    unit: str = ""  # what one allowance unit is, plural ("AI messages")
    next: bool = False  # the next one to open: its card says "coming next"


SERVICES: tuple[Service, ...] = (
    Service("vpn", "🛡️", "KiwiVPN", "Private browsing on your phone and PC, set up in a minute.", "GB"),
    Service("ai", "🧠", "AI Assistant", "Ask anything in plain words and get a clear answer in seconds, right here in Telegram.", "AI messages"),
    Service("stocks", "📊", "Stock Analysis", "Plain-words analysis of US stocks.", "stock analyses"),
    Service("sec", "📑", "Company Research", "Type a ticker and get the latest 8-K, 10-Q and insider filings in plain words, straight from the SEC.",
            "company reports", next=True),
    Service("images", "🎨", "Images", "Describe a picture in one line and it arrives in the chat.", "pictures"),
    Service("video", "🎬", "Video", "Short video clips from a one-line description.", "videos"),
    Service("audio", "🎙️", "Audio", "Turn a few lines of text into a natural voice clip.", "audio clips"),
    Service("docs", "📝", "Documents", "Send a document and get a short, clear summary of it.", "document analyses"),
    Service("account", "👤", "My Account", "Your Kiwi Passport, plan, usage and alerts."),
)
BY_KEY = {s.key: s for s in SERVICES}
TOOLS = tuple(s.key for s in SERVICES if s.key != "account")  # the services proper (My Account is not one)

# The guard: where each service's handler lives in code. Only these can ever be "available".
HANDLERS: dict[str, str] = {
    "vpn": "app.vpn.tg.open_dashboard",
    "account": "app.kiwi.tg.account_screen",
}
DEFAULT_STATUS = {k: ("available" if k in ("vpn", "account") else "soon") for k in BY_KEY}


class StatusError(ValueError):
    pass


def mode() -> str:
    m = str(getattr(get_settings(), "kiwi_services_mode", "off") or "off")
    return m if m in ("off", "preview", "live") else "off"


def open_for(db: Session, uid: int) -> bool:
    """Who sees Kiwi Services: everyone (live), the owner and Kiwi VPN testers (preview), nobody (off)."""
    from app.vpn import tg as vpn_tg

    m = mode()
    return m == "live" or (m == "preview" and (vpn_tg.is_owner(db, uid) or vpn_tg.is_tester(db, uid)))


def state(db: Session) -> Any:
    """The ex_settings row (created empty when missing; the caller commits)."""
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, STATE_KEY)
    if row is None:
        row = ExSetting(key=STATE_KEY, value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def stored(db: Session) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, STATE_KEY)
    return dict(row.value or {}) if row is not None else {}


def save(db: Session, **parts: Any) -> None:
    row = state(db)
    row.value, row.updated_at = {**(row.value or {}), **parts}, utcnow()


def status(db: Session, key: str, data: dict[str, Any] | None = None) -> str:
    if key not in BY_KEY:
        raise KeyError(key)
    want = ((data if data is not None else stored(db)).get("status") or {}).get(key, DEFAULT_STATUS[key])
    return "available" if want == "available" and key in HANDLERS else "soon"


def statuses(db: Session) -> dict[str, str]:
    data = stored(db)
    return {k: status(db, k, data) for k in BY_KEY}


def available(db: Session, key: str) -> bool:
    return status(db, key) == "available"


def set_status(db: Session, key: str, value: str) -> None:
    """Admin: open or close a service. Refused for an unknown service, My Account, or "available" without a handler in code."""
    if key not in BY_KEY:
        raise StatusError(f"Unknown service: {key}.")
    if key == "account":
        raise StatusError("My Account is always available.")
    if value not in STATUSES:
        raise StatusError("Status must be available or soon.")
    if value == "available" and key not in HANDLERS:
        raise StatusError(f"{BY_KEY[key].name} can't be opened yet: it isn't built (no handler in code).")
    cur = dict(stored(db).get("status") or {})
    cur[key] = value
    save(db, status=cur)


def label(key: str, data_status: str) -> str:
    s = BY_KEY[key]
    return f"{s.emoji} {s.name}" + ("" if data_status == "available" else " ⏳")
