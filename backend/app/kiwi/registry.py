"""The Kiwi Services registry: every planned service, in the menu's order, and whether it is open.

A service's status is "available" (public), "preview" (working only for the owner and Kiwi VPN testers, Coming Soon for everyone
else) or "soon", stored in ex_settings "kiwi_services" (Admin › Kiwi Services). The guard: a service
can only be "available" when a handler for it exists in code (HANDLERS). Today only KiwiVPN (and My Account) have one, so nothing
else can be switched on by mistake, and a stored "available" without a handler (say, after a rollback) still reads "soon": an
unavailable service is never advertised as working.

The AI services (ai, sec, images, audio, docs; step 2) run on the Spark's customer worker (app/kiwi/jobs.py). "preview" needs only their
handler; "available" (public AI access) additionally needs the owner's explicit confirmation in the request AND the worker online for
that service's kind with a passing security report (owner: public AI access only after testing and his approval).

KIWI_SERVICES_MODE: off (nothing; the VPN-only bot as before) | preview (the owner and Kiwi VPN testers) | live (everyone).
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app import brand
from app.config.settings import get_settings
from app.db.base import utcnow

STATE_KEY = "kiwi_services"
STATUSES = ("available", "preview", "soon")


@dataclass(frozen=True)
class Service:
    key: str
    emoji: str
    name: str  # as on the menu button
    line: str  # one honest line of what it will do (Coming Soon card)
    unit: str = ""  # what one allowance unit is, plural ("AI messages")
    next: bool = False  # the next one to open: its card says "coming next"
    short: str = ""  # a few words for the menu's list
    example: str = ""  # what to send, for Examples and limits


SERVICES: tuple[Service, ...] = (
    Service("vpn", brand.VPN_MARK, brand.VPN, "Private browsing on your phone and PC, set up in a minute.", "GB",
            short="private browsing", example=f"Tap {brand.VPN} and pick your device"),
    Service("ai", "🧠", "AI Assistant", "Ask anything in plain words and get a clear answer in seconds, right here in Telegram.", "AI messages",
            short="ask anything", example="Explain the Bitcoin halving in simple words"),
    Service("research", "🔎", "Deep Research", "Ask a question: it searches, reads several pages and answers with its sources.", "research answers",
            short="an answer with sources", example="What does research say about coffee and sleep?"),
    Service("stocks", "📊", "Stock Analysis", "A US company's sales, profit, cash and debt in plain words, from its own SEC filings.", "stock analyses",
            short="a US company in plain words", example="AAPL"),
    Service("sec", "📑", "Company Research", "Type a ticker and get the latest 8-K, 10-Q and insider filings in plain words, straight from the SEC.",
            "company reports", next=True, short="SEC filings and insiders", example="$TSLA how much cash do they have?"),
    Service("images", "🎨", "Images", "Describe a picture in one line and it arrives in the chat.", "pictures",
            short="text to picture", example="A lighthouse at dawn, watercolour"),
    Service("video", "🎬", "Video", "Short silent video clips from a one-line description.", "videos",
            short="text to a short clip", example="A red fox walking through fresh snow"),
    Service("audio", "🎙️", "Audio", "Turn a few lines of text into a natural voice clip.", "audio clips",
            short="text to voice", example="Good morning! The team call starts at ten."),
    Service("transcribe", "📝", "Transcribe", "Send a voice message or an audio file and get the words back as text.", "transcripts",
            short="voice to text", example="Forward any voice message"),
    Service("docs", "📄", "Documents", "Send a PDF, Word or text file and get a short summary and the key points, then ask about it.",
            "documents", short="summary and questions", example="Send a PDF, then ask about it"),
    Service("account", "👤", "My Account", f"Your {brand.PASSPORT}, plan, usage and alerts."),
)
BY_KEY = {s.key: s for s in SERVICES}
TOOLS = tuple(s.key for s in SERVICES if s.key != "account")  # the services proper (My Account is not one)

# The guard: where each service's handler lives in code. Only these can ever be "available".
HANDLERS: dict[str, str] = {
    "vpn": "app.vpn.tg.open_dashboard",
    "account": "app.kiwi.tg.account_screen",
    "ai": "app.kiwi.flows.submit",  # ai.chat on the Spark's customer worker
    "sec": "app.kiwi.flows.submit",  # sec.research
    "stocks": "app.kiwi.flows.submit",  # stock.analyze
    "images": "app.kiwi.flows.submit",  # image.generate
    "audio": "app.kiwi.flows.submit",  # audio.tts
    "docs": "app.kiwi.flows.handle_document",  # doc.analyze (an uploaded PDF / DOCX / TXT)
    "transcribe": "app.kiwi.flows.handle_document",  # audio.stt (a voice message or an audio file)
    "research": "app.kiwi.flows.submit",  # research.deep
    "video": "app.kiwi.flows.submit",  # video.generate
}
# The services that run as jobs on the customer worker, and the job kind of each (docs/kiwi/WORKER_CONTRACT.md).
KINDS: dict[str, str] = {"ai": "ai.chat", "sec": "sec.research", "images": "image.generate", "audio": "audio.tts", "docs": "doc.analyze",
                         "stocks": "stock.analyze", "transcribe": "audio.stt", "research": "research.deep", "video": "video.generate"}
SERVICE_OF_KIND = {v: k for k, v in KINDS.items()}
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


def stored_status(db: Session, key: str, data: dict[str, Any] | None = None) -> str:
    """Admin's choice for a service, before the guards in status()."""
    return str(((data if data is not None else stored(db)).get("status") or {}).get(key, DEFAULT_STATUS[key]))


def status(db: Session, key: str, data: dict[str, Any] | None = None, online: set[str] | None = None) -> str:
    """What a service is right now. Two guards (owner 2026-12-18, public launch): a service without a handler in code is "soon",
    whatever is stored; and an AI service stored as "available" is "soon" (Coming Soon, with Notify me) whenever the customer worker
    isn't online for its kind with a passing security report: it reopens by itself when the worker is back. Preview is unaffected
    (the owner's own testing)."""
    if key not in BY_KEY:
        raise KeyError(key)
    if key == "vpn" and stored_status(db, key, data) == "available":  # members can only use it once the bot's VPN is live
        from app.vpn import tg as vpn_tg

        return {"live": "available", "preview": "preview"}.get(vpn_tg.mode(), "soon")
    want = ((data if data is not None else stored(db)).get("status") or {}).get(key, DEFAULT_STATUS[key])
    if want not in ("available", "preview") or key not in HANDLERS:
        return "soon"
    if want == "available" and key in KINDS:
        if online is None:
            from app.kiwi import jobs

            online = jobs.online_kinds(db)
        if KINDS[key] not in online:
            return "soon"
    return want


def statuses(db: Session) -> dict[str, str]:
    from app.kiwi import jobs

    data = stored(db)
    online = jobs.online_kinds(db)
    return {k: status(db, k, data, online) for k in BY_KEY}


def available(db: Session, key: str) -> bool:
    """Open to everyone (public). A "preview" service is not: it is never advertised, notified or promoted."""
    return status(db, key) == "available"


def preview_user(db: Session, uid: int) -> bool:
    """The owner and Kiwi VPN testers: the people who see "preview" services as working."""
    from app.vpn import tg as vpn_tg

    return vpn_tg.is_owner(db, uid) or vpn_tg.is_tester(db, uid)


def usable_by(db: Session, key: str, uid: int) -> bool:
    """This service works for this person: public, or preview and they are a preview user."""
    st = status(db, key)
    return st == "available" or (st == "preview" and preview_user(db, uid))


def set_status(db: Session, key: str, value: str, confirm_public: bool = False) -> None:
    """Admin: open, preview or close a service. Refused for an unknown service, My Account, preview / available without a handler
    in code, and, for an AI service, "available" without the owner's confirmation or while its kind isn't online on the customer
    worker with a passing security report."""
    if key not in BY_KEY:
        raise StatusError(f"Unknown service: {key}.")
    if key == "account":
        raise StatusError("My Account is always available.")
    if value not in STATUSES:
        raise StatusError("Status must be available, preview or soon.")
    if value in ("available", "preview") and key not in HANDLERS:
        raise StatusError(f"{BY_KEY[key].name} can't be opened yet: it isn't built (no handler in code).")
    if value == "available" and key in KINDS:
        from app.kiwi import jobs

        if not confirm_public:
            raise StatusError(f"Opening {BY_KEY[key].name} to everyone needs your explicit confirmation (public AI access).")
        if not jobs.kind_online(db, KINDS[key]):
            raise StatusError(f"{BY_KEY[key].name} can't be public: the customer worker isn't online for it with a passing security check.")
    cur = dict(stored(db).get("status") or {})
    cur[key] = value
    save(db, status=cur)


def label(key: str, data_status: str) -> str:
    """A menu button: 🟢 works for this person now, 🟡 upcoming."""
    return f"{'🟢' if data_status in ('available', 'preview') else '🟡'} {BY_KEY[key].name}"
