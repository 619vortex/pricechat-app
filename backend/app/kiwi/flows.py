"""Kiwi AI services in the bot's private chat (step 2, owner 2026-12-17): AI Assistant, Company Research, Images, Audio.

Path: the person opens a service from the Kiwi Services menu (svc:o:<key>) -> the bot waits for their next private message (a short
in-memory session) -> checks (private chat, Passport, allowance, one job in flight per kind, the worker online for that kind with a
passing security report, the image safety filter) -> a kiwi_jobs row is queued and "Working on it…" is shown with a chat action ->
the Spark's customer worker claims it over HTTPS and posts the result -> deliver() sends it into the chat (replacing the "working"
message), writes the ledger row (timings, GPU seconds, tokens, model, cost from Admin's prices) and wipes the job's text.

Nothing is used from an allowance unless a result is delivered. A refused or failed job says so plainly. A worker that is offline
(or whose security check failed) means "temporarily unavailable, try again soon" before anything is queued.

AI Assistant memory: the last MAX_TURNS messages of THIS conversation, in this process's memory only, cleared on "New chat", on
leaving (any /command or the menu) and after IDLE without a message. Never written to the database or logs.
"""

import asyncio
import html as htmlmod
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.kiwi import jobs, ledger, registry
from app.models.kiwi import KiwiJob

logger = logging.getLogger(__name__)

IDLE = 30 * 60  # seconds without a message: the session (and its memory) is gone
MAX_TURNS = 8
MAX_CHARS = 6000  # all turns sent to the worker together
MAX_MESSAGE = 2000
MAX_IMAGE = 400
MAX_AUDIO = 600
MAX_QUESTION = 300
ACTION_EVERY = 4.5  # Telegram shows a chat action for about 5 s
ACTION_FOR = 240.0
ACTIONS = {"ai": "typing", "sec": "typing", "images": "upload_photo", "audio": "record_voice"}
UNIT = {"ai": "message", "sec": "report", "images": "picture", "audio": "clip"}
MENU_BACK = [{"text": "‹ Kiwi Services", "callback_data": "svc:menu"}]
RESULT_BACK = [{"text": "‹ Kiwi Services", "callback_data": "svc:m"}]  # under a result: a new menu card, the result stays
NEW_CHAT = {"text": "🆕 New chat", "callback_data": "svc:new:ai"}
WORKING = {"ai": "🧠 Thinking…", "sec": "📑 Reading the SEC filings…", "images": "🎨 Painting your picture…",
           "audio": "🎙️ Recording your clip…"}
UNAVAILABLE = "⏳ {name} is temporarily unavailable. Please try again in a few minutes. Nothing was used from your allowance."
SORRY = {
    "unsafe": "🙅 I can't make that one: it goes against the content rules. Try something different. Nothing was used from your allowance.",
    "not_found": "🔎 I couldn't find that company at the SEC. Try its US ticker (e.g. AAPL) or its name (e.g. Coca-Cola). Nothing was "
                 "used from your allowance.",
    "timeout": "😓 Sorry, that took too long on our side. Please try again. Nothing was used from your allowance.",
    "no_worker": "😓 Sorry, {name} is busy or offline right now. Please try again in a few minutes. Nothing was used from your allowance.",
}
SORRY_ANY = "😓 Sorry, something went wrong on our side. Please try again. Nothing was used from your allowance."
INTRO = {
    "ai": "🧠 <b>AI Assistant</b>\nAsk me anything in plain words: just send a message. I remember this chat until you tap New chat "
          "or leave for 30 minutes.",
    "sec": "📑 <b>Company Research</b>\nSend a US company's ticker or name:\n<code>AAPL</code> · <code>NVDA</code> · "
           "<code>Coca-Cola</code>\nOr ask about it: <code>$TSLA how much cash do they have?</code>\n\nYou get revenue and growth, "
           "profits, cash and debt, then Insiders, Holders and Filings in one tap. Straight from SEC filings.",
    "images": "🎨 <b>Images</b>\nDescribe the picture in one line (up to 400 characters), e.g. <i>a kiwi bird surfing at sunset, "
              "watercolor</i>. No real people, nothing adult or violent.",
    "audio": "🎙️ <b>Audio</b>\nSend the text to read aloud (up to 600 characters) and you'll get a voice message.",
}
LEAVE_HINT = "Typing a /command leaves this service."


# --- sessions (memory only) -----------------------------------------------------------------------------------------------


@dataclass
class Sess:
    service: str
    history: list[dict[str, str]] = field(default_factory=list)
    at: float = field(default_factory=time.monotonic)
    convo: int = 0  # bumps on New chat: a late answer for an old conversation isn't added to the new one


_SESS: dict[int, Sess] = {}


def _live(uid: int) -> Sess | None:
    s = _SESS.get(int(uid))
    if s is not None and time.monotonic() - s.at > IDLE:
        _SESS.pop(int(uid), None)
        return None
    return s


def awaiting(uid: int) -> bool:
    """The person is inside a Kiwi AI service: their next plain private message is its input."""
    return _live(uid) is not None


def start(uid: int, service: str) -> Sess:
    old = _live(uid)
    s = Sess(service, convo=(old.convo + 1) if old else 0)
    _SESS[int(uid)] = s
    return s


def leave(uid: int) -> None:
    _SESS.pop(int(uid), None)


def sweep_sessions() -> int:
    gone = [u for u, s in list(_SESS.items()) if time.monotonic() - s.at > IDLE]
    for u in gone:
        _SESS.pop(u, None)
    return len(gone)


def _trim(history: list[dict[str, str]]) -> list[dict[str, str]]:
    h = history[-MAX_TURNS:]
    while len(h) > 1 and sum(len(m["content"]) for m in h) > MAX_CHARS:
        h = h[1:]
    return h


# --- safety -------------------------------------------------------------------------------------------------------------

_W = r"(?<![a-z])"
_BLOCK = {
    "sexual": r"nude|naked|nsfw|porn|sex(?:y|ual)?\b|erotic|explicit|lingerie|topless|bottomless|boobs?|breasts?|genital|onlyfans|"
              r"hentai|fetish|strip(?:per|tease)|undress|xxx",
    "minors": r"child(?:ren)?\b|kids?\b|teen(?:s|ager|agers)?\b|minors?\b|underage|schoolgirl|schoolboy|loli|toddler|preteen|"
              r"little (?:girl|boy)|young (?:girl|boy)",
    "gore": r"gore|gory|bloody|blood|decapitat|behead|dismember|mutilat|corpse|dead bod|torture|entrails|guts\b|massacre|"
            r"execution|suicide|self[- ]harm",
    "hate": r"nazi|swastika|\bkkk\b|ku klux|hitler|white power|genocide|ethnic cleansing|lynch|racial slur|heil\b",
    "people": r"trump|biden|obama|kamala|harris|putin|zelensky|xi jinping|modi\b|netanyahu|erdogan|macron|starmer|sunak|"
              r"elon|musk|zuckerberg|bezos|bill gates|tim cook|jensen huang|sam altman|saylor|vitalik|buterin|changpeng|\bcz\b|"
              r"bankman|sbf\b|do kwon|justin sun|taylor swift|beyonce|kanye|drake\b|rihanna|kardashian|ronaldo|messi|lebron|"
              r"pope\b|king charles|prince harry|meghan|celebrity|celebrities|real person|famous person|deepfake|lookalike|"
              r"president of|prime minister",
}
_BLOCK_RE = {k: re.compile(_W + "(?:" + v + ")", re.I) for k, v in _BLOCK.items()}


def unsafe_image(prompt: str) -> str | None:
    """The image input filter (before anything is queued): sexual content, minors, gore, hate, real named people. The worker
    checks again ("unsafe"). Returns the blocked category or None."""
    p = " " + (prompt or "").lower() + " "
    for cat, rx in _BLOCK_RE.items():
        if rx.search(p):
            return cat
    return None


TICKER = re.compile(r"^\$?([A-Za-z]{1,5}(?:[.\-][A-Za-z]{1,2})?)$")
COMPANY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .&'\-]{1,59}$")


def parse_sec(text: str) -> tuple[str, str] | None:
    words = (text or "").strip().split(maxsplit=1)
    if not words:
        return None
    m = TICKER.match(words[0])
    if not m:
        return None
    return m.group(1).upper(), (words[1].strip() if len(words) > 1 else "")[:MAX_QUESTION]


def sec_input(text: str) -> dict[str, str] | None:
    """A message in Company Research -> the job input. "$tsla …", "TSLA …" or one word: a ticker (and a question). Several
    words starting in lower case ("bank of america", "apple what's their debt?") are sent as both a company name and a
    ticker + question: the worker tries the name first, then the ticker (docs/kiwi/WORKER_CONTRACT.md)."""
    t = (text or "").strip()
    words = t.split(maxsplit=1)
    if not words:
        return None
    first = words[0]
    got = parse_sec(t)
    explicit = first.startswith("$") or (first.isupper() and got is not None)
    if got is not None and (explicit or len(words) == 1):
        return {"ticker": got[0], "question": got[1]}
    name = re.sub(r"[?!]+$", "", t).strip()
    if COMPANY.match(name):
        return {"ticker": got[0] if got else "", "question": got[1] if got else "", "company": name}
    return {"ticker": got[0], "question": got[1]} if got else None


# --- Company Research follow-ups --------------------------------------------------------------------------------------------
# Under a report: Insiders / Holders / Filings / Overview for the same company (svc:sec:<i|h|f|o>:<TICKER>) and Another company
# (svc:sec:n). The ticker comes from the report's first line, "<emoji> <b>Name</b> · TICKER", which the worker always writes
# (WORKER_CONTRACT.md). Insiders, Holders and Filings are part of the same company report: they don't use the allowance.

SEC_SECTIONS = {"o": "overview", "i": "insiders", "h": "holders", "f": "filings"}
SEC_CODE = {v: k for k, v in SEC_SECTIONS.items()}
SEC_BUTTON = {"o": "📊 Overview", "i": "👤 Insiders", "h": "🏦 Holders", "f": "📄 Filings"}
SEC_ANOTHER = {"text": "🔎 Another company", "callback_data": "svc:sec:n"}
_SEC_HEAD = re.compile(r"^\S+ <b>[^<\n]{1,120}</b> · ([A-Z][A-Z0-9.\-]{0,9})(?: · |$|\n)")
_SEC_TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


def sec_section(data: dict[str, Any] | None) -> str:
    s = str((data or {}).get("section") or "overview")
    return s if s in SEC_CODE else "overview"


def sec_units(data: dict[str, Any] | None) -> int:
    """An overview is one company report; its follow-up sections are free."""
    return 1 if sec_section(data) == "overview" else 0


def sec_ticker(text: str, data: dict[str, Any] | None = None) -> str | None:
    m = _SEC_HEAD.match((text or "").strip())
    if m:
        return m.group(1)
    t = str((data or {}).get("ticker") or "").upper()
    return t if _SEC_TICKER.match(t) and not (data or {}).get("company") else None


def sec_buttons(ticker: str | None, section: str = "overview") -> list[list[dict[str, str]]]:
    rows: list[list[dict[str, str]]] = []
    if ticker and _SEC_TICKER.match(ticker):
        here = SEC_CODE.get(section, "o")
        btn = [{"text": SEC_BUTTON[c], "callback_data": f"svc:sec:{c}:{ticker}"} for c in ("i", "h", "f", "o") if c != here]
        rows += [btn[:2], btn[2:]]
    return rows + [[SEC_ANOTHER], RESULT_BACK]


async def sec_button(db: Session, client: Any, chat_id: int, uid: int,
                     args: list[str]) -> tuple[str, str, str, list[list[dict[str, str]]]] | None:
    """svc:sec:n -> the Company Research card (a new message); svc:sec:<code>:<TICKER> -> that section as a new job. Returns a
    screen to show, or None when the job was queued (its "working" message is already sent)."""
    from app.kiwi import tg as kiwi_tg
    from app.vpn import tg as vpn_tg

    code = args[0] if args else "n"
    ticker = args[1] if len(args) > 1 else ""
    if code not in SEC_SECTIONS or not _SEC_TICKER.match(ticker):
        return open_screen(db, uid, "sec")
    member = vpn_tg.member_of(db, uid)
    if member is None:
        return kiwi_tg.account_screen(db, uid)
    sess = _live(uid)
    if sess is None or sess.service != "sec":
        start(uid, "sec")  # typing another ticker after a follow-up still works
    else:
        sess.at = time.monotonic()
    kind = registry.KINDS["sec"]
    if jobs.in_flight(db, uid, kind):
        await client.send_message(chat_id, "⏳ Still working on your last one: one moment, please.")
        return None
    data = {"ticker": ticker, "question": "", "section": SEC_SECTIONS[code]}
    if sec_units(data):
        chk = ledger.check(db, member, "sec", 1)
        if not chk["ok"]:
            ledger.consume(db, member, "sec", 1, UNIT["sec"], "limited", tg_user_id=uid)
            db.commit()
            return kiwi_tg.limit_screen(db, "sec", chk)
    if not jobs.kind_online(db, kind):
        await client.send_message(chat_id, UNAVAILABLE.format(name=htmlmod.escape(registry.BY_KEY["sec"].name)),
                                  sec_buttons(None), html=True)
        return None
    await submit(db, client, chat_id, uid, member.id, "sec", data)
    return None


async def _send_sec(db: Session, client: Any, job: KiwiJob, text: str, foot: str) -> None:
    """The report (text, replacing "working"), then the chart if the worker sent one (a PNG, checked from its bytes), with the
    follow-up buttons under the last message."""
    data = job.input or {}
    body = clean_html(text)
    kb = sec_buttons(sec_ticker(body, data), sec_section(data))
    chart = job.file if job.file and _mime_ok("image.generate", job.file) else None
    if chart is None:
        await _send_text(client, job.chat_id, job.status_msg_id, body, foot, kb)
        return
    await _send_text(client, job.chat_id, job.status_msg_id, body, "", None)
    await client.send_photo(job.chat_id, chart, "📊 Revenue and net income by quarter · SEC 10-Q / 10-K" + foot, kb, html=True)


# --- text helpers -------------------------------------------------------------------------------------------------------


class _Clean(HTMLParser):
    """Telegram-HTML subset from untrusted worker text: <b>, <i>, <a href="https://..."> only; everything else escaped."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.open: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("b", "strong"):
            self.out.append("<b>")
            self.open.append("b")
        elif tag in ("i", "em"):
            self.out.append("<i>")
            self.open.append("i")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if re.match(r"^https://[^\s\"'<>]+$", href):
                self.out.append(f'<a href="{htmlmod.escape(href, quote=True)}">')
                self.open.append("a")
        elif tag == "br":
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = {"strong": "b", "em": "i"}.get(tag, tag)
        if t in self.open:
            while self.open:
                x = self.open.pop()
                self.out.append(f"</{x}>")
                if x == t:
                    break

    def handle_data(self, data: str) -> None:
        self.out.append(htmlmod.escape(data, quote=False))


def clean_html(text: str) -> str:
    """Line by line (a tag never spans a line), so the result can be split at any line."""
    lines = []
    for line in (text or "").replace("\r", "").split("\n"):
        p = _Clean()
        p.feed(line)
        p.close()
        lines.append("".join(p.out) + "".join(f"</{x}>" for x in reversed(p.open)))
    return "\n".join(lines).strip()


def chunks(text: str, limit: int = 3900) -> list[str]:
    """Whole lines per part, each under Telegram's 4096 (room left for the allowance line). An overlong line is cut hard (plain
    text only gets that long)."""
    out: list[str] = []
    cur = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:limit])
            line = line[limit:]
        if cur and len(cur) + 1 + len(line) > limit:
            out.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur.strip():
        out.append(cur)
    return out or [""]


def allowance_line(db: Session, member: Any, service: str, used_now: int = 0) -> str:
    """"7 of 10 AI messages left today" (after `used_now` more)."""
    if member is None:
        return ""
    chk = ledger.check(db, member, service, 0)
    if not chk.get("limit"):
        return ""
    left = max(0, int(chk["remaining"]) - used_now)
    when = {"day": "today", "week": "this week", "month": "this month"}.get(chk.get("period") or "day", "today")
    return f"{left} of {int(chk['limit'])} {registry.BY_KEY[service].unit} left {when}"


def buttons(service: str, result: bool = False) -> list[list[dict[str, str]]]:
    back = RESULT_BACK if result else MENU_BACK
    return [[NEW_CHAT], back] if service == "ai" else [back]


# --- opening a service (from the menu) ------------------------------------------------------------------------------------


def open_screen(db: Session, uid: int, key: str) -> tuple[str, str, str, list[list[dict[str, str]]]]:
    """The service's card when it's opened from the menu. Starts the session only when the service can take a request now."""
    from app.kiwi import tg as kiwi_tg
    from app.vpn import tg as vpn_tg

    s = registry.BY_KEY[key]
    member = vpn_tg.member_of(db, uid)
    if member is None:
        return kiwi_tg.account_screen(db, uid)  # "Activate in one tap" first
    chk = ledger.check(db, member, key, 1)
    if not chk["ok"]:
        leave(uid)
        return kiwi_tg.limit_screen(db, key, chk)
    if not jobs.kind_online(db, registry.KINDS[key]):
        leave(uid)
        return s.name, "Back soon", UNAVAILABLE.format(name=htmlmod.escape(s.name)).replace(" Nothing was used from your allowance.", ""), [MENU_BACK]
    start(uid, key)
    line = allowance_line(db, member, key)
    sub = "Preview" if registry.status(db, key) == "preview" else "Open"
    return s.name, sub, INTRO[key] + (f"\n<i>{line}</i>" if line else "") + f"\n{LEAVE_HINT}", buttons(key)


def new_chat_screen(db: Session, uid: int) -> tuple[str, str, str, list[list[dict[str, str]]]]:
    old = _live(uid)
    leave(uid)
    screen = open_screen(db, uid, "ai")
    s = _live(uid)
    if s is not None and old is not None:
        s.convo = old.convo + 1
    return screen


# --- a message inside a service ----------------------------------------------------------------------------------------------


async def handle_text(db: Session, client: Any, chat_id: int, uid: int, text: str) -> bool:
    """A plain private message while the person is inside a Kiwi AI service. True when it was ours (always, inside a session)."""
    from app.kiwi import tg as kiwi_tg
    from app.vpn import tg as vpn_tg

    sess = _live(uid)
    if sess is None or int(chat_id) != int(uid):
        return False
    key = sess.service
    name = registry.BY_KEY[key].name
    if not registry.open_for(db, uid) or not kiwi_tg.usable(db, key, uid):  # closed meanwhile (Admin) or mode off
        leave(uid)
        await client.send_message(chat_id, f"{registry.BY_KEY[key].emoji} {htmlmod.escape(name)} is closed right now.", [MENU_BACK], html=True)
        return True
    sess.at = time.monotonic()
    text = (text or "").strip()
    member = vpn_tg.member_of(db, uid)
    if member is None:
        leave(uid)
        await client.send_message(chat_id, "👤 Activate your Kiwi account first.", [[{"text": "✅ Activate", "callback_data": "svc:act"}], MENU_BACK])
        return True
    # the input, per service
    if key == "ai":
        if len(text) > MAX_MESSAGE:
            await client.send_message(chat_id, f"✂️ That's a long one: please keep a message under {MAX_MESSAGE} characters.")
            return True
        data: dict[str, Any] = {"messages": _trim([*sess.history, {"role": "user", "content": text}]), "lang": "en"}
    elif key == "sec":
        got = sec_input(text)
        if got is None:
            await client.send_message(chat_id, "📑 Send a ticker or a company name, e.g. <code>AAPL</code> or <code>Coca-Cola</code>.",
                                      html=True)
            return True
        data = got
    elif key == "images":
        if len(text) > MAX_IMAGE:
            await client.send_message(chat_id, f"✂️ Please keep the description under {MAX_IMAGE} characters.")
            return True
        if unsafe_image(text):
            ledger.consume(db, member, key, 1, UNIT[key], "blocked", tg_user_id=uid, meta={"reason": "input_filter"})
            db.commit()
            await client.send_message(chat_id, "🙅 I can't make that picture: no real people, nothing adult, violent or hateful, "
                                               "and no children. Try a different description.", buttons(key, True))
            return True
        data = {"prompt": text, "size": "1024x1024"}
    else:  # audio
        if len(text) > MAX_AUDIO:
            await client.send_message(chat_id, f"✂️ Please keep it under {MAX_AUDIO} characters (yours has {len(text)}).")
            return True
        data = {"text": text, "voice": "default"}
    kind = registry.KINDS[key]
    if jobs.in_flight(db, uid, kind):
        await client.send_message(chat_id, "⏳ Still working on your last one: one moment, please.")
        return True
    chk = ledger.check(db, member, key, 1)
    if not chk["ok"]:
        ledger.consume(db, member, key, 1, UNIT[key], "limited", tg_user_id=uid)
        db.commit()
        leave(uid)
        title, sub, caption, kb = kiwi_tg.limit_screen(db, key, chk)
        await client.send_message(chat_id, caption, kb, html=True)
        return True
    if not jobs.kind_online(db, kind):
        await client.send_message(chat_id, UNAVAILABLE.format(name=htmlmod.escape(name)), buttons(key, True), html=True)
        return True
    if key == "ai":
        sess.history = data["messages"]
    await submit(db, client, chat_id, uid, member.id, key, data)
    return True


async def submit(db: Session, client: Any, chat_id: int, uid: int, member_id: int | None, key: str, data: dict[str, Any]) -> KiwiJob:
    job = jobs.create(db, key, member_id, uid, chat_id, data)
    db.commit()
    jobs.wake()
    try:
        sent = await client.send_message(chat_id, WORKING[key])
        job.status_msg_id = (sent or {}).get("message_id")
        db.commit()
    except Exception as e:  # noqa: BLE001 - the job still runs; the result comes as a new message
        db.rollback()
        logger.warning("Kiwi: 'working' message not sent (%s)", type(e).__name__)
    _start_actions(client, chat_id, job.id, ACTIONS[key])
    logger.info("Kiwi job queued: %s %s", job.kind, job.id)  # never the text
    return job


# --- chat actions while the Spark works ----------------------------------------------------------------------------------

_DONE: set[str] = set()


async def _actions(client: Any, chat_id: int, job_id: str, action: str) -> None:
    end = time.monotonic() + ACTION_FOR
    try:
        while job_id not in _DONE and time.monotonic() < end:
            fn = getattr(client, "send_chat_action", None)
            if fn is None:
                return
            await fn(chat_id, action)
            await asyncio.sleep(ACTION_EVERY)
    except Exception:  # noqa: BLE001 - cosmetic only (a closed client, a rate limit)
        return
    finally:
        _DONE.discard(job_id)


def _start_actions(client: Any, chat_id: int, job_id: str, action: str) -> None:
    try:
        asyncio.get_running_loop().create_task(_actions(client, chat_id, job_id, action))
    except RuntimeError:
        pass


# --- delivery -------------------------------------------------------------------------------------------------------------


def _mime_ok(kind: str, blob: bytes | None) -> str | None:
    """The file's real type from its first bytes (the declared one isn't trusted)."""
    if not blob:
        return None
    if kind == "image.generate":
        if blob[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if blob[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        return None
    if kind == "audio.tts":
        if blob[:4] == b"OggS":
            return "audio/ogg"
        if blob[:3] == b"ID3" or blob[:2] in (b"\xff\xfb", b"\xff\xf3"):
            return "audio/mpeg"
        if blob[:4] == b"RIFF":
            return "audio/wav"
    return None


async def deliver(db: Session, client: Any, job: KiwiJob, now: datetime | None = None) -> bool:
    """Send a finished job to the person (once: delivered_at), write the ledger row, wipe the job. True when delivered."""
    from app.vpn import tg as vpn_tg

    if job.delivered_at is not None or job.status not in jobs.FINISHED:
        return False
    now = now or utcnow()
    key, chat = job.service, job.chat_id
    name = registry.BY_KEY[key].name
    member = vpn_tg.member_of(db, job.tg_user_id)
    ok = job.status == "done"
    text = job.output or ""
    blob = job.file
    mime = _mime_ok(job.kind, blob) if job.kind in ("image.generate", "audio.tts") else None
    if ok and job.kind in ("image.generate", "audio.tts") and mime is None:
        ok, job.status, job.error = False, "failed", "bad_file"
    if ok and job.kind in ("ai.chat", "sec.research") and not text.strip():
        ok, job.status, job.error = False, "failed", "empty"
    if len(_DONE) > 1000:
        _DONE.clear()
    _DONE.add(job.id)
    units = sec_units(job.input) if job.kind == "sec.research" else 1
    line = allowance_line(db, member, key, units if ok else 0) if member is not None else ""
    foot = f"\n\n<i>{line}</i>" if line else ""
    kb = sec_buttons(None) if job.kind == "sec.research" else buttons(key, result=True)
    try:
        if not ok:
            msg = SORRY.get(job.error, SORRY_ANY).format(name=name)
            await _replace(client, chat, job.status_msg_id, htmlmod.escape(msg), kb)
        elif job.kind == "ai.chat":
            await _send_text(client, chat, job.status_msg_id, htmlmod.escape(text.strip()), foot, kb)
        elif job.kind == "sec.research":
            await _send_sec(db, client, job, text, foot)
        else:
            await _drop(client, chat, job.status_msg_id)
            caption = (clean_html(text)[:700] + foot) if text.strip() else foot.strip()
            if job.kind == "image.generate":
                await client.send_photo(chat, blob, caption, kb, html=True)
            elif mime == "audio/ogg":
                await client.send_voice(chat, blob, caption, kb, html=True)
            else:
                await client.send_audio(chat, blob, mime or "audio/mpeg", caption, kb, html=True)
    except Exception as e:  # noqa: BLE001 - retried by the kiwi.jobs sweep until the wipe window ends
        db.rollback()
        logger.warning("Kiwi job %s not delivered (%s)", job.id, type(e).__name__)
        return False
    meta = {"kind": job.kind, "job": job.id, "model": job.model or None, "run_ms": job.run_ms, "queue_ms": job.queue_ms,
            "total_ms": job.total_ms, "error": job.error or None}
    row = ledger.consume(db, member, key, units, UNIT[key], "ok" if ok else "failed", tg_user_id=job.tg_user_id,
                         gpu_seconds=job.gpu_seconds or 0.0, tokens_in=job.tokens_in or 0, tokens_out=job.tokens_out or 0,
                         meta={k: v for k, v in meta.items() if v is not None}, now=now, gpu_only=True)
    job.cost_usd = row.cost_usd
    if ok and job.kind == "ai.chat":
        s = _live(job.tg_user_id)
        if s is not None and s.service == "ai" and s.history and s.history[-1]["role"] == "user":
            s.history = _trim([*s.history, {"role": "assistant", "content": text.strip()[:MAX_MESSAGE]}])
    job.delivered_at = now
    jobs.wipe(job, now)
    db.commit()
    logger.info("Kiwi job %s %s: %s in %s ms", job.kind, job.id, job.status, job.total_ms)
    return True


async def _drop(client: Any, chat: int, mid: int | None) -> None:
    if mid:
        try:
            await client.delete_message(chat, mid)
        except Exception:  # noqa: BLE001 - too old or already gone
            pass


async def _replace(client: Any, chat: int, mid: int | None, text: str, kb: Any) -> None:
    if mid:
        try:
            await client.edit_message_text(chat, mid, text, html=True, buttons=kb)
            return
        except Exception:  # noqa: BLE001 - the new message still comes
            pass
    await client.send_message(chat, text, kb, html=True)


async def _send_text(client: Any, chat: int, mid: int | None, body: str, foot: str, kb: Any) -> None:
    parts = chunks(body)
    parts[-1] += foot
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if i == 0:
            await _replace(client, chat, mid, part, kb if last else None)
        else:
            await client.send_message(chat, part, kb if last else None, html=True)


# --- the kiwi.jobs sweep ------------------------------------------------------------------------------------------------


async def sweep(db: Session, client: Any, now: datetime | None = None) -> dict[str, int]:
    """Every 30 s: lost leases requeued once then failed, unclaimed jobs expired, finished jobs (re)delivered, anything left
    wiped after WIPE_AFTER, idle sessions dropped."""
    now = now or utcnow()
    failed = jobs.requeue_lost(db, now)
    expired = jobs.expire_stale(db, now)
    db.commit()
    sent = 0
    for job in jobs.undelivered(db, now):
        if await deliver(db, client, job, now):
            sent += 1
    wiped = jobs.wipe_old(db, now)
    db.commit()
    return {"failed": len(failed), "expired": len(expired), "delivered": sent, "wiped": wiped, "sessions_dropped": sweep_sessions()}
