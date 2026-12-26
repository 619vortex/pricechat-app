"""Kiwi AI services in the bot's private chat (step 2, owner 2026-12-17): AI Assistant, Company Research, Images, Audio, Documents
(2026-12-19: Stock Analysis, Transcribe, Deep Research, Video).

Path: the person opens a service from the Kiwi Services menu (svc:o:<key>) -> the bot waits for their next private message or file (a
short in-memory session) -> checks (private chat, Passport, allowance, one job in flight per kind, the worker online for that kind
with a passing security report, the image safety filter, the document's type and size) -> a kiwi_jobs row is queued and ONE status
message is shown and edited in place while it waits ("●○○ Queued · 0:04" with a Cancel button, then "●●○ Working on it… · 0:12")
-> the Spark's customer worker claims it over HTTPS and posts the result -> deliver() removes the status message and sends the result
as a new message (so the person gets a notification), writes the ledger row (timings, GPU seconds, tokens, model, cost from Admin's
prices) and wipes the job's text and file.

Nothing is used from an allowance unless a result is delivered. A refused, failed, expired or cancelled job says so plainly and
offers "Try again". A worker that is offline (or whose security check failed) means "temporarily unavailable" before anything is
queued; a queued job whose worker goes away expires within about a minute (jobs.expire_stale), with a message and nothing used.

Documents (doc.analyze): a PDF, DOCX or TXT up to jobs.MAX_DOC is downloaded from Telegram, checked by its first bytes, and held in
the job's file column only until the worker's result (the worker fetches it from GET /api/kiwi/worker/jobs/{id}/input while it holds
the lease). The summary uses one "documents" unit; up to MAX_DOC_QUESTIONS follow-up questions about it are free. For follow-ups the
worker returns the document's extracted text ("context"), kept in THIS process's memory only with the session (never the database).

Memory (AI Assistant chat, the document's text, the last input for "Try again"): in this process's memory only, cleared on "New
chat", on leaving (any /command or the menu) and after IDLE without a message. Never written to the database or logs.
"""

import asyncio
import html as htmlmod
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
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
MAX_RESEARCH = 300
MAX_DOC_QUESTION = 500
MAX_DOC_QUESTIONS = 5  # free follow-up questions per document
DOC_CONTEXT = 20_000  # characters of a document's text kept (in memory) for follow-up questions
ACTION_EVERY = 4.5  # Telegram shows a chat action for about 5 s; the status message is checked this often
TICK = 10.0  # the status message's clock is refreshed at most this often
TRACK_FOR = 51 * 60.0  # the longest a status message is kept up to date (queue, 20 min for a video + paused for the owner 20 min + the
#                       longest lease, video.generate 600 s)
ACTIONS = {"ai": "typing", "sec": "typing", "images": "upload_photo", "audio": "record_voice", "docs": "typing", "stocks": "typing",
           "transcribe": "typing", "research": "typing", "video": "upload_video"}
UNIT = {"ai": "message", "sec": "report", "images": "picture", "audio": "clip", "docs": "document", "stocks": "analysis",
        "transcribe": "transcript", "research": "answer", "video": "video"}
MENU_BACK = [{"text": "‹ Vortex AI Services", "callback_data": "svc:menu"}]
RESULT_BACK = [{"text": "‹ Vortex AI Services", "callback_data": "svc:m"}]  # under a result: a new menu card, the result stays
NEW_CHAT = {"text": "🆕 New chat", "callback_data": "svc:new:ai"}
NEW_DOC = {"text": "📄 New document", "callback_data": "svc:new:docs"}
NEW_RESEARCH = {"text": "🔎 New question", "callback_data": "svc:new:research"}
NEW_STOCK = {"text": "🔎 Another company", "callback_data": "svc:new:stocks"}
WORKING = {"ai": "Thinking…", "sec": "Reading the SEC filings…", "images": "Painting your picture…",
           "audio": "Recording your clip…", "docs": "Reading your document…", "stocks": "Going through the filings…",
           "transcribe": "Listening…", "research": "Searching and reading… this takes a minute or two.",
           "video": "Filming your clip… this takes a few minutes."}
UNAVAILABLE = "⏳ {name} is temporarily offline. Please try again in a few minutes. Nothing was used from your allowance."
NOTHING_USED = "Nothing was used from your allowance."
SORRY = {
    "unsafe": "🙅 I can't make that one: it goes against the content rules. Try something different.",
    "not_found": "🔎 I couldn't find that company at the SEC. Try its US ticker (e.g. AAPL) or its name (e.g. Coca-Cola).",
    "timeout": "😓 Sorry, that took too long on our side. Please try again.",
    "no_worker": "😓 Sorry, {name} is busy or offline right now. Please try again in a few minutes.",
    "gpu_busy": "😓 Sorry, {name} is very busy right now. Please try again in a minute.",
    "too_long": "📄 That document is too long for me (over {pages} pages or too much text). Try a shorter one.",
    "unsupported_format": "📄 I couldn't read that file. Send a PDF, Word (.docx) or .txt file.",
    "empty_doc": "📄 I couldn't find any text in that file. Scanned pages (pictures of text) aren't supported yet.",
    "no_speech": "🔇 I couldn't hear any speech in that recording.",
    "source_error": "🔎 I couldn't find enough to answer that well. Try other words, or a more specific question.",
    "bad_file": "😓 Sorry, something went wrong with the result. Please try again.",
    "unavailable": "😓 Sorry, {name} is busy right now. Please try again in a few minutes.",
}
SORRY_ANY = "😓 Sorry, something went wrong on our side. Please try again."
PREVIEW_NOTE = "🧪 <i>Preview: you're one of the first to try it.</i>"
INTRO = {
    "ai": "🧠 <b>AI Assistant</b>\nAsk me anything in plain words: just type your message.\nI remember this chat until you tap "
          "🆕 New chat.",
    "sec": "📑 <b>Company Research</b>\nSend a US company's ticker or name:\n<code>AAPL</code> · <code>NVDA</code> · "
           "<code>Coca-Cola</code>\nOr ask about it: <code>$TSLA how much cash do they have?</code>\n\nYou get revenue and growth, "
           "profits, cash and debt, then Insiders, Holders and Filings in one tap. Straight from SEC filings.",
    "stocks": "📊 <b>Stock Analysis</b>\nSend a US company's ticker or name:\n<code>AAPL</code> · <code>NVDA</code> · <code>Coca-Cola</code>\n\n"
              "You get what is going well and what to watch: sales, profit, cash, debt and share count, in plain words. From the company's own "
              "SEC filings. Share price and valuation are not included, and it is not financial advice.",
    "images": "🎨 <b>Images</b>\nDescribe a picture in one line and I'll paint it.\nNo real people, nothing adult, violent or hateful.",
    "audio": "🎙️ <b>Audio</b>\nSend some text (up to 600 characters) and get it back as a natural voice message.",
    "docs": "📄 <b>Documents</b>\nSend a PDF, Word (.docx) or .txt file, up to 10 MB and 40 pages.\nYou'll get a short summary and "
            "the key points, then you can ask me about it.\n🔒 The file is deleted once your summary is ready.",
    "transcribe": "📝 <b>Transcribe</b>\nSend or forward a voice message or an audio file (MP3, M4A, WAV, OGG) and get the words as text. Many "
                  "languages, up to 10 minutes and 19 MB.\n🔒 The recording is deleted once your text is ready.",
    "research": "🔎 <b>Deep Research</b>\nAsk one question. I search, read several pages and answer with numbered sources you can open. It takes a "
                "minute or two.\nI look in research papers and a small index of web pages, not the whole web, today's news or live prices.",
    "video": "🎬 <b>Video</b>\nDescribe one scene in a line and I'll make a short silent clip. It takes a few minutes.\nNo real people, nothing "
             "adult, violent or hateful.",
}
EXAMPLES: dict[str, tuple[str, ...]] = {
    "ai": ("Explain the Bitcoin halving in simple words", "Write a friendly reminder to a client who hasn't paid"),
    "images": ("A lighthouse at dawn, watercolour", "A cozy cabin in snowy mountains at night, digital art"),
    "audio": ("Good morning! Here's a quick reminder: the team call starts at ten.",),
    "research": ("What does research say about coffee and sleep?", "How do proof of work and proof of stake differ?"),
    "video": ("A red fox walking through fresh snow in a pine forest", "Waves rolling onto a beach at sunset, seen from above"),
}
DOC_TYPES = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             "txt": "text/plain"}


# --- sessions (memory only) -----------------------------------------------------------------------------------------------


@dataclass
class Sess:
    service: str
    history: list[dict[str, str]] = field(default_factory=list)
    at: float = field(default_factory=time.monotonic)
    convo: int = 0  # bumps on New chat: a late answer for an old conversation isn't added to the new one
    last: dict[str, Any] | None = None  # the last input queued (for "Try again"); never a file
    doc: dict[str, Any] | None = None  # Documents: {"name", "text", "asked"} after a summary, for follow-up questions


_SESS: dict[int, Sess] = {}
_CONTEXT: dict[str, str] = {}  # doc.analyze job id -> the document's text from the worker, until delivery (memory only)


def _live(uid: int) -> Sess | None:
    s = _SESS.get(int(uid))
    if s is not None and time.monotonic() - s.at > IDLE:
        _SESS.pop(int(uid), None)
        return None
    return s


def awaiting(uid: int) -> bool:
    """The person is inside a Kiwi AI service: their next plain private message (or file) is its input."""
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


def stock_input(text: str) -> dict[str, str] | None:
    """A message in Stock Analysis -> the company only: the analysis is the same whatever else the message asks."""
    got = sec_input(text)
    return None if got is None else {k: v for k, v in got.items() if k in ("ticker", "company")}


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
    """svc:sec:n -> the Company Research card (a new message); svc:sec:<code>:<TICKER> -> that section as a new job, through
    queue() (one in flight, the allowance unless the section is free, the worker online; each refusal sends its own message).
    Returns a screen to show, or None when queue() has already answered (the status message, or why nothing was queued)."""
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
    data = {"ticker": ticker, "question": "", "section": SEC_SECTIONS[code]}
    await queue(db, client, chat_id, uid, member, "sec", data, units=sec_units(data))
    return None


async def _send_sec(db: Session, client: Any, job: KiwiJob, text: str, foot: str) -> None:
    """The report (a new message: deliver() has dropped the status message), then the chart if the worker sent one (a PNG, checked from its bytes), with the
    follow-up buttons under the last message."""
    data = job.input or {}
    body = clean_html(text)
    await _send_report(client, job, body, foot, sec_buttons(sec_ticker(body, data), sec_section(data)))


async def _send_report(client: Any, job: KiwiJob, body: str, foot: str, kb: list[list[dict[str, str]]]) -> None:
    chart = job.file if job.file and _mime_ok("image.generate", job.file) else None
    if chart is None:
        await _send_text(client, job.chat_id, body, foot, kb)
        return
    await _send_text(client, job.chat_id, body, "", None)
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
    """Under a successful result: AI Assistant's New chat, Documents' New document, Images' Another one; always the way back."""
    back = RESULT_BACK if result else MENU_BACK
    if not result:
        return [back]
    extra = {"ai": NEW_CHAT, "docs": NEW_DOC, "stocks": NEW_STOCK, "images": {"text": "🔁 Another one", "callback_data": "svc:r:images"},
             "research": NEW_RESEARCH}.get(service)
    return [[extra], back] if extra else [back]


def retry_buttons(service: str) -> list[list[dict[str, str]]]:
    """Under a failed, expired or cancelled job: Try again (the same input; a document has to be sent again) and the way back."""
    if service == "transcribe":  # the recording is gone: the person sends it again, the service is still open
        return [RESULT_BACK]
    again = NEW_DOC if service == "docs" else {"text": "🔁 Try again", "callback_data": f"svc:r:{service}"}
    return [[again], RESULT_BACK]


def _clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 60}:{s % 60:02d}"


def status_text(key: str, state: str, elapsed: float, ahead: int = 0) -> str:
    """The one status message, edited in place: ●○○ Queued -> ●●○ Working on it -> (the result replaces it)."""
    s = registry.BY_KEY[key]
    head = f"{s.emoji} <b>{htmlmod.escape(s.name)}</b>"
    if state == "working":
        return f"{head}\n●●○ {WORKING[key]} · {_clock(elapsed)}\nIt will arrive right here."
    if state == "paused":
        return (f"{head}\n●○○ Paused · {_clock(elapsed)}\nOur machine is busy for a moment. Your request keeps its place and "
                "continues by itself. Nothing is used while it waits; you can cancel.")
    place = f"{ahead} ahead of you." if ahead else "You're next."
    return f"{head}\n●○○ Queued · {_clock(elapsed)}\n{place} You can cancel while it waits."


def status_buttons(job_id: str, state: str) -> list[list[dict[str, str]]] | None:
    return [[{"text": "✖️ Cancel", "callback_data": f"svc:x:{job_id}"}]] if state in ("queued", "paused") else None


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
        return (s.name, "Back soon", f"{s.emoji} <b>{htmlmod.escape(s.name)}</b> is temporarily offline.\nPlease try again in a few "
                "minutes. Nothing was used from your allowance.", [MENU_BACK])
    start(uid, key)
    line = allowance_line(db, member, key)
    busy = kiwi_tg.queue_word(jobs.queue_state(db).get(registry.KINDS[key]))
    preview = registry.status(db, key) == "preview"
    parts = [INTRO[key]]
    if EXAMPLES.get(key):
        parts.append("Type your own, or tap an example:")
    if line:
        parts.append(f"<i>{line}</i>")
    parts.append(f"⏳ Queue: {busy}" if busy else "⏱ Queue: free now")
    if preview:
        parts.append(PREVIEW_NOTE)
    kb = [[{"text": f"💡 {ex}"[:60], "callback_data": f"svc:ex:{key}:{i}"}] for i, ex in enumerate(EXAMPLES.get(key, ()))]
    return s.name, "Preview" if preview else "Open", "\n".join(parts), kb + [MENU_BACK]


def new_screen(db: Session, uid: int, key: str = "ai") -> tuple[str, str, str, list[list[dict[str, str]]]]:
    """AI Assistant's New chat (forgets the conversation) / Documents' New document (forgets the last document)."""
    old = _live(uid)
    leave(uid)
    screen = open_screen(db, uid, key)
    s = _live(uid)
    if s is not None and old is not None:
        s.convo = old.convo + 1
    return screen


def new_chat_screen(db: Session, uid: int) -> tuple[str, str, str, list[list[dict[str, str]]]]:
    return new_screen(db, uid, "ai")


# --- a message inside a service ----------------------------------------------------------------------------------------------


async def _entry(db: Session, client: Any, chat_id: int, uid: int) -> tuple[Sess, Any] | None:
    """The common checks before an input is read: inside a session, private chat, the service still open to them, a Passport."""
    from app.kiwi import tg as kiwi_tg
    from app.vpn import tg as vpn_tg

    sess = _live(uid)
    if sess is None or int(chat_id) != int(uid):
        return None
    key = sess.service
    s = registry.BY_KEY[key]
    if not registry.open_for(db, uid) or not kiwi_tg.usable(db, key, uid):  # closed meanwhile (Admin) or mode off
        leave(uid)
        await client.send_message(chat_id, f"{s.emoji} {htmlmod.escape(s.name)} is closed right now.", [MENU_BACK], html=True)
        return sess, None
    sess.at = time.monotonic()
    member = vpn_tg.member_of(db, uid)
    if member is None:
        leave(uid)
        await client.send_message(chat_id, "👤 Activate your account first.", [[{"text": "✅ Activate", "callback_data": "svc:act"}], MENU_BACK])
        return sess, None
    return sess, member


async def handle_text(db: Session, client: Any, chat_id: int, uid: int, text: str) -> bool:
    """A plain private message while the person is inside a Kiwi AI service. True when it was ours (always, inside a session)."""
    got = await _entry(db, client, chat_id, uid)
    if got is None:
        return False
    sess, member = got
    if member is None:
        return True
    key = sess.service
    text = (text or "").strip()
    units = 1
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
        units = sec_units(data)
    elif key == "stocks":
        got = stock_input(text)
        if got is None:
            await client.send_message(chat_id, "📊 Send a ticker or a company name, e.g. <code>AAPL</code> or <code>Coca-Cola</code>.", html=True)
            return True
        data = got
    elif key == "transcribe":
        await client.send_message(chat_id, "📝 Send or forward a voice message or an audio file, and I'll write down what is said.")
        return True
    elif key == "research":
        if not 4 <= len(text) <= MAX_RESEARCH:
            await client.send_message(chat_id, f"🔎 Please ask one question of 4 to {MAX_RESEARCH} characters.")
            return True
        data = {"question": text}
    elif key in ("images", "video"):
        if len(text) > MAX_IMAGE:
            await client.send_message(chat_id, f"✂️ Please keep the description under {MAX_IMAGE} characters.")
            return True
        if unsafe_image(text):
            ledger.consume(db, member, key, 1, UNIT[key], "blocked", tg_user_id=uid, meta={"reason": "input_filter"})
            db.commit()
            await client.send_message(chat_id, f"🙅 I can't make that {'picture' if key == 'images' else 'clip'}: no real people, nothing adult, violent or hateful, "
                                               "and no children. Try a different description.", buttons(key, True))
            return True
        data = {"prompt": text, "size": "1024x1024"} if key == "images" else {"prompt": text}
    elif key == "docs":
        if sess.doc is None:
            await client.send_message(chat_id, "📄 Send me a file first: a PDF, Word (.docx) or .txt document, as a file.")
            return True
        if sess.doc["asked"] >= MAX_DOC_QUESTIONS:
            await client.send_message(chat_id, f"📄 That's {MAX_DOC_QUESTIONS} questions about this document. Send a new document "
                                               "to keep going.", [[NEW_DOC], RESULT_BACK])
            return True
        if len(text) > MAX_DOC_QUESTION:
            await client.send_message(chat_id, f"✂️ Please keep a question under {MAX_DOC_QUESTION} characters.")
            return True
        data = {"mode": "ask", "filename": sess.doc["name"], "question": text, "context": sess.doc["text"],
                "history": sess.history[-4:]}
        units = 0  # follow-up questions about a summarised document are free (up to MAX_DOC_QUESTIONS)
    else:  # audio
        if len(text) > MAX_AUDIO:
            await client.send_message(chat_id, f"✂️ Please keep it under {MAX_AUDIO} characters (yours has {len(text)}).")
            return True
        data = {"text": text, "voice": "default"}
    job = await queue(db, client, chat_id, uid, member, key, data, units=units)
    if job is not None:
        if key == "ai":
            sess.history = data["messages"]
        elif key == "docs":
            sess.history = [*sess.history, {"role": "user", "content": text}][-8:]
    return True


async def queue(db: Session, client: Any, chat_id: int, uid: int, member: Any, key: str, data: dict[str, Any], units: int = 1,
                file: bytes | None = None, mime: str = "") -> KiwiJob | None:
    """The checks every request passes before it is queued: one in flight per kind, the allowance (unless the request is free),
    the worker online for the kind. A refusal is told plainly and nothing is queued or used."""
    from app.kiwi import tg as kiwi_tg

    kind = registry.KINDS[key]
    name = registry.BY_KEY[key].name
    if jobs.in_flight(db, uid, kind):
        await client.send_message(chat_id, "⏳ Still working on your last one: one moment, please.")
        return None
    if units:
        chk = ledger.check(db, member, key, units)
        if not chk["ok"]:
            ledger.consume(db, member, key, units, UNIT[key], "limited", tg_user_id=uid)
            db.commit()
            leave(uid)
            title, sub, caption, kb = kiwi_tg.limit_screen(db, key, chk)
            await client.send_message(chat_id, caption, kb, html=True)
            return None
    if not jobs.kind_online(db, kind):
        await client.send_message(chat_id, UNAVAILABLE.format(name=htmlmod.escape(name)), retry_buttons(key), html=True)
        sess = _live(uid)
        if sess is not None and file is None:
            sess.last = dict(data)
        return None
    sess = _live(uid)
    if sess is not None:
        sess.last = dict(data) if file is None else None
    if jobs.full(db, kind):
        await client.send_message(chat_id, f"😓 {htmlmod.escape(name)} has a long line right now. Please try again in a few minutes. "
                                           + NOTHING_USED, retry_buttons(key), html=True)
        return None
    return await submit(db, client, chat_id, uid, member.id, key, data, file=file, mime=mime)


async def submit(db: Session, client: Any, chat_id: int, uid: int, member_id: int | None, key: str, data: dict[str, Any],
                 file: bytes | None = None, mime: str = "") -> KiwiJob:
    job = jobs.create(db, key, member_id, uid, chat_id, data, file=file, mime=mime)
    db.commit()
    jobs.wake()
    try:
        sent = await client.send_message(chat_id, status_text(key, "queued", 0, jobs.ahead(db, job.id)), status_buttons(job.id, "queued"), html=True)
        job.status_msg_id = (sent or {}).get("message_id")
        db.commit()
    except Exception as e:  # noqa: BLE001 - the job still runs; the result comes as a new message
        db.rollback()
        logger.warning("Kiwi: status message not sent (%s)", type(e).__name__)
    _start_tracking(client, chat_id, job.id, key, job.status_msg_id)
    logger.info("Kiwi job queued: %s %s", job.kind, job.id)  # never the text
    return job


TEST_SERVICES = ("ai", "sec", "docs", "stocks", "audio", "images", "transcribe", "research", "video")


async def owner_test(db: Session, client: Any, key: str, text: str) -> dict[str, Any]:
    """Admin › Kiwi Services › Send a test request (owner 2026-12-18: "test the complete production request lifecycle" without a
    second Telegram poller): the request goes into the queue exactly as if the owner had typed it in the bot's private chat:
    the same open / preview / Passport checks and the same queue() (one in flight, allowance, worker online). The worker's
    result reaches the owner's private chat through the normal delivery and is counted in Admin like any member's request.
    Only the owner's own Telegram account (Admin › Settings › Owner alerts), never anyone else's. Raises ValueError when it
    can't be sent; the reason is plain text for Admin."""
    from app.alerts import owner_chat
    from app.kiwi import tg as kiwi_tg
    from app.vpn import tg as vpn_tg

    if key not in TEST_SERVICES:
        raise ValueError("Test requests are for " + ", ".join(registry.BY_KEY[k].name for k in TEST_SERVICES) + ".")
    raw = (owner_chat(db) or "").strip()
    if not raw.isdigit():
        raise ValueError("Your Telegram isn't linked: Admin › Settings › Owner alerts › Link my Telegram (a private chat, not a group).")
    uid = int(raw)
    name = registry.BY_KEY[key].name
    if not registry.open_for(db, uid) or not kiwi_tg.usable(db, key, uid):
        raise ValueError(f"{name} isn't open for you: set it to Preview first (and KIWI_SERVICES_MODE must not be off).")
    member = vpn_tg.member_of(db, uid)
    if member is None:
        raise ValueError("Your account isn't activated: open the bot, Vortex AI Services › My Account › Activate.")
    text = (text or "").strip()
    file: bytes | None = None
    mime = ""
    units = 1
    if key == "ai":
        if not text or len(text) > MAX_MESSAGE:
            raise ValueError(f"Write a question of 1 to {MAX_MESSAGE} characters.")
        data: dict[str, Any] = {"messages": [{"role": "user", "content": text}], "lang": "en"}
    elif key == "sec":
        got = sec_input(text)
        if got is None:
            raise ValueError("Write a ticker or a company name, e.g. AAPL or Coca-Cola.")
        data, units = got, sec_units(got)
    elif key == "stocks":
        stock = stock_input(text)
        if stock is None:
            raise ValueError("Write a ticker or a company name, e.g. AAPL or Coca-Cola.")
        data = stock
    elif key == "audio":
        if not text or len(text) > MAX_AUDIO:
            raise ValueError(f"Write a text of 1 to {MAX_AUDIO} characters.")
        data = {"text": text, "voice": "default"}
    elif key == "transcribe":  # a short clip that ships with the code ("Hello, this is Kiwi...")
        file, mime = TEST_CLIP.read_bytes(), AUDIO_TYPES["ogg"]
        data = {"filename": "admin-test.ogg"}
    elif key == "research":
        if not 4 <= len(text) <= MAX_RESEARCH:
            raise ValueError(f"Write one question of 4 to {MAX_RESEARCH} characters.")
        data = {"question": text}
    elif key in ("images", "video"):
        if not text or len(text) > MAX_IMAGE or unsafe_image(text):
            raise ValueError(f"Describe it in 1 to {MAX_IMAGE} characters: no real people, nothing adult, violent or hateful, no children.")
        data = {"prompt": text, "size": "1024x1024"} if key == "images" else {"prompt": text}
    else:  # docs: the text is the document (a .txt file), as if it had been sent as a file
        file = text.encode("utf-8")
        if not text or len(file) > jobs.MAX_DOC or not doc_bytes_ok("txt", file):
            raise ValueError("Paste the document's text (up to 10 MB).")
        data, mime = {"mode": "summary", "filename": "admin-test.txt", "format": "txt", "question": ""}, DOC_TYPES["txt"]
    await client.send_message(uid, f"🧪 <b>Admin test</b> · {htmlmod.escape(name)}: the answer follows here.", html=True)
    job = await queue(db, client, uid, uid, member, key, data, units=units, file=file, mime=mime)
    if job is None:
        return {"queued": False, "detail": "Not queued: the reason was sent to your Telegram (one already running, no allowance left, "
                                           "or the Spark worker is offline for it)."}
    return {"queued": True, "job_id": job.id, "kind": job.kind,
            "detail": f"Queued. {name}'s answer comes to your Telegram; this page counts it under Requests when it's done."}

# --- Documents ---------------------------------------------------------------------------------------------------------------


def doc_format(name: str, mime: str) -> str | None:
    """pdf | docx | txt from the file's name or declared type (checked again from its bytes after the download)."""
    n, m = (name or "").lower(), (mime or "").lower()
    if n.endswith(".pdf") or m == DOC_TYPES["pdf"]:
        return "pdf"
    if n.endswith(".docx") or m == DOC_TYPES["docx"]:
        return "docx"
    if n.endswith((".txt", ".md", ".csv")) or m in ("text/plain", "text/markdown", "text/csv"):
        return "txt"
    return None


def doc_bytes_ok(fmt: str, blob: bytes) -> bool:
    """The file really is what it says: a PDF header, a Word zip (word/document.xml inside), or readable text."""
    if not blob:
        return False
    if fmt == "pdf":
        return blob[:5] == b"%PDF-"
    if fmt == "docx":
        return blob[:4] == b"PK\x03\x04" and b"word/document.xml" in blob
    if b"\x00" in blob[:4096] and not blob.startswith((b"\xff\xfe", b"\xfe\xff")):
        return False
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            blob[:65536].decode(enc)
            return True
        except UnicodeDecodeError:
            continue
    return False


def safe_name(name: str, fmt: str) -> str:
    base = re.sub(r"[^\w .()\-]+", "_", (name or "").strip())[:80].strip(" ._") or "document"
    return base if base.lower().endswith("." + fmt) or fmt == "txt" else f"{base}.{fmt}"


async def handle_document(db: Session, client: Any, chat_id: int, uid: int, document: tuple[str, str, str, int], caption: str = "") -> bool:
    """A file sent privately while the person is inside a Kiwi service. Documents: checked, downloaded, queued as doc.analyze.
    Any other service: told where files go. True when it was ours."""
    got = await _entry(db, client, chat_id, uid)
    if got is None:
        return False
    sess, member = got
    if member is None:
        return True
    if sess.service == "transcribe":
        await _recording(db, client, chat_id, uid, member, document)
        return True
    if sess.service != "docs":
        s = registry.BY_KEY[sess.service]
        await client.send_message(chat_id, f"📄 {htmlmod.escape(s.name)} doesn't read files. For documents, open "
                                           "<b>Documents</b> in Vortex AI Services.", [MENU_BACK], html=True)
        return True
    file_id, name, mime, size = document
    fmt = doc_format(name, mime)
    if fmt is None:
        await client.send_message(chat_id, "📄 I can read PDF, Word (.docx) and .txt files. Please send one of those, as a file.")
        return True
    if size > jobs.MAX_DOC:
        await client.send_message(chat_id, f"📄 That file is {size / 1024 / 1024:.1f} MB. The limit is {jobs.MAX_DOC // (1024 * 1024)} MB: "
                                           "please send a smaller one.")
        return True
    kind = registry.KINDS["docs"]
    if jobs.in_flight(db, uid, kind):  # before the download: one document at a time
        await client.send_message(chat_id, "⏳ Still working on your last one: one moment, please.")
        return True
    try:
        blob = await client.download_file(file_id, jobs.MAX_DOC)
    except Exception as e:  # noqa: BLE001 - too big after all, gone, or Telegram unreachable
        logger.warning("Kiwi: document not downloaded (%s)", type(e).__name__)
        await client.send_message(chat_id, "😓 I couldn't download that file. Please send it again.")
        return True
    if not doc_bytes_ok(fmt, blob):
        await client.send_message(chat_id, f"📄 That doesn't look like a real {fmt.upper()} file. Please check it and send it again.")
        return True
    data = {"mode": "summary", "filename": safe_name(name, fmt), "format": fmt, "question": (caption or "").strip()[:MAX_DOC_QUESTION]}
    job = await queue(db, client, chat_id, uid, member, "docs", data, file=blob, mime=DOC_TYPES[fmt])
    if job is not None:
        sess.doc, sess.history = None, []  # a new document: the old one's text and questions are forgotten
    return True


AUDIO_TYPES = {"ogg": "audio/ogg", "mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4", "flac": "audio/flac"}
TEST_CLIP = Path(__file__).resolve().parent / "assets" / "test-clip.ogg"


def audio_format(b: bytes) -> str | None:
    """ogg | mp3 | wav | m4a | flac from the file's first bytes (its name and declared type aren't trusted); None = something else."""
    if b[:4] == b"OggS":
        return "ogg"
    if b[:4] == b"RIFF" and b[8:12] == b"WAVE":
        return "wav"
    if b[4:8] == b"ftyp":
        return "m4a"
    if b[:4] == b"fLaC":
        return "flac"
    if b[:3] == b"ID3" or (len(b) > 1 and b[0] == 0xFF and (b[1] & 0xE6) in (0xE2, 0xE6)):
        return "mp3"
    return None


async def _recording(db: Session, client: Any, chat_id: int, uid: int, member: Any, document: tuple[str, str, str, int]) -> None:
    """A voice message or an audio file in Transcribe: checked, downloaded, queued as audio.stt."""
    file_id, name, _, size = document
    if size > jobs.MAX_AUDIO_IN:
        await client.send_message(chat_id, f"📝 That recording is {size / 1024 / 1024:.1f} MB. The limit is {jobs.MAX_AUDIO_IN // (1024 * 1024)} MB.")
        return
    if jobs.in_flight(db, uid, registry.KINDS["transcribe"]):  # before the download: one at a time
        await client.send_message(chat_id, "⏳ Still working on your last one: one moment, please.")
        return
    try:
        blob = await client.download_file(file_id, jobs.MAX_AUDIO_IN)
    except Exception as e:  # noqa: BLE001 - gone, or Telegram unreachable
        logger.warning("Kiwi: recording not downloaded (%s)", type(e).__name__)
        await client.send_message(chat_id, "😓 I couldn't download that recording. Please send it again.")
        return
    fmt = audio_format(blob)
    if fmt is None:
        await client.send_message(chat_id, "📝 I can read voice messages and MP3, M4A, WAV, OGG or FLAC files. Please send one of those.")
        return
    await queue(db, client, chat_id, uid, member, "transcribe", {"filename": safe_name(name, fmt) if name else "voice message"}, file=blob,
                mime=AUDIO_TYPES[fmt])


def remember_context(job: KiwiJob, meta: dict[str, Any]) -> None:
    """The worker's result for a document summary may carry "context": the document's text, for follow-up questions. Kept in this
    process's memory until delivery moves it into the session (never the database, never logged)."""
    ctx = meta.get("context") if isinstance(meta, dict) else None
    if job.kind != "doc.analyze" or job.status != "done" or not isinstance(ctx, str) or not ctx.strip():
        return
    if len(_CONTEXT) > 200:
        _CONTEXT.pop(next(iter(_CONTEXT)))
    _CONTEXT[job.id] = ctx[:DOC_CONTEXT]


# --- examples, Try again, Cancel (buttons) --------------------------------------------------------------------------------


async def example(db: Session, client: Any, chat_id: int, uid: int, key: str, i: int) -> bool:
    """An example button under a service's card: sent as if the person had typed it. False when there is no such example."""
    ex = EXAMPLES.get(key, ())
    if not 0 <= i < len(ex):
        return False
    s = _live(uid)
    if s is None or s.service != key:
        start(uid, key)
    return await handle_text(db, client, chat_id, uid, ex[i])


async def retry(db: Session, client: Any, chat_id: int, uid: int, key: str) -> bool:
    """"Try again" / "Another one": the last input of this service again, when it's still in memory. False when it isn't (the caller
    opens the service's card instead)."""
    from app.vpn import tg as vpn_tg

    s = _live(uid)
    if s is None or s.service != key or not s.last or int(chat_id) != int(uid):
        return False
    member = vpn_tg.member_of(db, uid)
    if member is None:
        return False
    s.at = time.monotonic()
    data = dict(s.last)
    units = 0 if key == "docs" and data.get("mode") == "ask" else sec_units(data) if key == "sec" else 1
    if key == "ai":  # the conversation as it is now, then the question that didn't get an answer
        if not data.get("messages"):
            return False
        h = list(s.history)
        while h and h[-1]["role"] == "user":
            h.pop()
        data["messages"] = _trim([*h, data["messages"][-1]])
    job = await queue(db, client, chat_id, uid, member, key, data, units=units)
    if job is not None and key == "ai":
        s.history = data["messages"]
    return True


async def cancel(db: Session, client: Any, chat_id: int, uid: int, job_id: str, mid: int | None) -> str:
    """The Cancel button on a waiting job's status message: only the person's own job, only while it's queued or paused. Returns the
    toast."""
    try:
        job = jobs.cancel(db, job_id, uid)
    except jobs.NotFound:
        db.rollback()
        return "That request is gone."
    except jobs.Conflict:
        db.rollback()
        return "Too late to cancel: it's already being made."
    db.commit()
    _DONE.add(job.id)
    s = _live(uid)
    if s is not None and s.service == job.service and job.service in ("ai", "docs") and s.history and s.history[-1]["role"] == "user":
        s.history = s.history[:-1]  # the cancelled question isn't part of the conversation
    text = f"✖️ Cancelled. {NOTHING_USED}"
    try:
        if mid:
            await client.edit_message_text(chat_id, mid, text, buttons=retry_buttons(job.service))
        else:
            await client.send_message(chat_id, text, retry_buttons(job.service))
    except Exception:  # noqa: BLE001 - the job is cancelled either way
        pass
    logger.info("Kiwi job cancelled: %s %s", job.kind, job.id)
    return "Cancelled"


# --- the status message while the Spark works -----------------------------------------------------------------------------

_DONE: set[str] = set()  # jobs delivered or cancelled in this process: their status message is no longer touched


def _peek_db(job_id: str) -> str | None:
    from app.db import session as dbs

    db = dbs.SessionLocal()
    try:
        return jobs.status_of(db, job_id)
    finally:
        db.close()


_PEEK = _peek_db  # tests replace this


def _ahead_db(job_id: str) -> int:
    """How many are in front of it, in a session of its own (the tracker outlives the request's)."""
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        return jobs.ahead(db, job_id)


_AHEAD = _ahead_db


async def _track(client: Any, chat_id: int, job_id: str, key: str, mid: int | None) -> None:
    """Keeps the status message true: Queued (with Cancel) -> Working on it, with the elapsed time, and the chat action while the
    worker runs. Stops when the job is delivered, cancelled or finished, or after TRACK_FOR. Cosmetic only: never raises."""
    t0 = time.monotonic()
    shown, shown_at = "queued", t0
    try:
        while time.monotonic() - t0 < TRACK_FOR:
            await asyncio.sleep(ACTION_EVERY)
            if job_id in _DONE:
                return
            st = await asyncio.to_thread(_PEEK, job_id)
            if job_id in _DONE or st is None or st in jobs.FINISHED:
                return
            state = "working" if st == "leased" else ("paused" if st == "paused" else "queued")
            if state == "working":
                fn = getattr(client, "send_chat_action", None)
                if fn is not None:
                    await fn(chat_id, ACTIONS[key])
            now = time.monotonic()
            if mid and (state != shown or now - shown_at >= TICK) and job_id not in _DONE:
                try:
                    front = await asyncio.to_thread(_AHEAD, job_id) if state == "queued" else 0
                    await client.edit_message_text(chat_id, mid, status_text(key, state, now - t0, front), html=True,
                                                   buttons=status_buttons(job_id, state))
                except Exception:  # noqa: BLE001 - "not modified", a rate limit, or the message is already gone
                    pass
                shown, shown_at = state, now
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - cosmetic only (a closed client, the database busy)
        return
    finally:
        if len(_DONE) > 1000:
            _DONE.clear()


def _start_tracking(client: Any, chat_id: int, job_id: str, key: str, mid: int | None) -> None:
    try:
        asyncio.get_running_loop().create_task(_track(client, chat_id, job_id, key, mid))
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
    if kind == "video.generate" and blob[4:8] == b"ftyp":
        return "video/mp4"
    return None


def _sorry(job: KiwiJob, name: str) -> str:
    msg = SORRY.get(job.error, SORRY_ANY).format(name=name, pages=jobs.LIMITS["doc.analyze"]["max_pages"])
    return f"{msg}\n{NOTHING_USED}"


async def deliver(db: Session, client: Any, job: KiwiJob, now: datetime | None = None) -> bool:
    """Send a finished job to the person (once: delivered_at), write the ledger row, wipe the job. True when delivered.

    The status message is removed and the result comes as a NEW message: the person gets a notification, and a late edit of the
    status message can never overwrite the result."""
    from app.vpn import tg as vpn_tg

    if job.delivered_at is not None or job.status not in jobs.FINISHED or job.status == "canceled":
        return False
    now = now or utcnow()
    key, chat = job.service, job.chat_id
    name = registry.BY_KEY[key].name
    member = vpn_tg.member_of(db, job.tg_user_id)
    ok = job.status == "done"
    text = job.output or ""
    blob = job.file
    makes_file = job.kind in ("image.generate", "audio.tts", "video.generate")
    mime = _mime_ok(job.kind, blob) if makes_file else None
    if ok and makes_file and mime is None:
        ok, job.status, job.error = False, "failed", "bad_file"
    if ok and not makes_file and not text.strip():
        ok, job.status, job.error = False, "failed", "empty"
    ask = job.kind == "doc.analyze" and (job.input or {}).get("mode") == "ask"
    units = 0 if ask else sec_units(job.input) if job.kind == "sec.research" else 1  # SEC follow-up sections are free
    if len(_DONE) > 1000:
        _DONE.clear()
    _DONE.add(job.id)
    s = _live(job.tg_user_id)
    mine = s is not None and s.service == key
    if ask:
        left = max(0, MAX_DOC_QUESTIONS - ((s.doc or {}).get("asked", 0) + (1 if ok else 0))) if mine and s.doc else 0
        line = f"{left} question{'s' if left != 1 else ''} left about this document" if mine and s.doc else ""
    else:
        line = allowance_line(db, member, key, units if ok else 0) if member is not None else ""
    foot = f"\n\n<i>{line}</i>" if line else ""
    kb = buttons(key, result=True) if ok else retry_buttons(key)
    context = _CONTEXT.pop(job.id, "") if ok and job.kind == "doc.analyze" and not ask else ""
    try:
        await _drop(client, chat, job.status_msg_id)
        if not ok:
            await client.send_message(chat, htmlmod.escape(_sorry(job, name)), kb, html=True)
        elif job.kind == "audio.stt":
            await _send_text(client, chat, f"📝 <b>Your transcript</b>\n\n{clean_html(text)}", foot, kb)
        elif job.kind in ("ai.chat", "research.deep"):  # the contract's Telegram-HTML subset (<b>, <i>, <a href>); the rest escaped
            await _send_text(client, chat, clean_html(text), foot, kb)
        elif job.kind == "sec.research":  # the report, its chart (if any) and the follow-up buttons
            await _send_sec(db, client, job, text, foot)
        elif job.kind == "stock.analyze":
            await _send_report(client, job, clean_html(text), foot, kb)
        elif job.kind == "doc.analyze":
            fname = htmlmod.escape(str((job.input or {}).get("filename") or "your document"))
            if ask:
                body = clean_html(text)
            else:
                body = f"📄 <b>{fname}</b>\n\n{clean_html(text)}"
                if context and mine:
                    body += f"\n\n💬 Ask me anything about it: up to {MAX_DOC_QUESTIONS} questions, free."
            await _send_text(client, chat, body, foot, kb)
        else:
            caption = (clean_html(text)[:700] + foot) if text.strip() else foot.strip()
            if job.kind == "image.generate":
                await client.send_photo(chat, blob, caption, kb, html=True)
            elif job.kind == "video.generate":
                await client.send_video(chat, blob, caption, kb, html=True)
            elif mime == "audio/ogg":
                await client.send_voice(chat, blob, caption, kb, html=True)
            else:
                await client.send_audio(chat, blob, mime or "audio/mpeg", caption, kb, html=True)
    except Exception as e:  # noqa: BLE001 - retried by the kiwi.jobs sweep until the wipe window ends
        db.rollback()
        _DONE.discard(job.id)
        if context:
            _CONTEXT[job.id] = context
        logger.warning("Kiwi job %s not delivered (%s)", job.id, type(e).__name__)
        return False
    meta = {"kind": job.kind, "job": job.id, "model": job.model or None, "run_ms": job.run_ms, "queue_ms": job.queue_ms,
            "total_ms": job.total_ms, "error": job.error or None}
    row = ledger.consume(db, member, key, units, "question" if ask else UNIT[key], "ok" if ok else "failed", tg_user_id=job.tg_user_id,
                         gpu_seconds=job.gpu_seconds or 0.0, tokens_in=job.tokens_in or 0, tokens_out=job.tokens_out or 0,
                         meta={k: v for k, v in meta.items() if v is not None}, now=now, gpu_only=True)
    job.cost_usd = row.cost_usd
    if mine and key in ("ai", "docs") and s.history and s.history[-1]["role"] == "user":
        if ok:
            s.history = _trim([*s.history, {"role": "assistant", "content": text.strip()[:MAX_MESSAGE]}])
        else:
            s.history = s.history[:-1]  # the failed question isn't part of the conversation
    if mine and key == "docs" and ok:
        if ask and s.doc:
            s.doc["asked"] += 1
        elif not ask:
            s.doc = {"name": str((job.input or {}).get("filename") or "document"), "text": context, "asked": 0} if context else None
            s.history = []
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


async def _send_text(client: Any, chat: int, body: str, foot: str, kb: Any) -> None:
    parts = chunks(body)
    parts[-1] += foot
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        await client.send_message(chat, part, kb if last else None, html=True)


# --- the kiwi.jobs sweep ------------------------------------------------------------------------------------------------


async def sweep(db: Session, client: Any, now: datetime | None = None) -> dict[str, int]:
    """Every 30 s: lost leases requeued once then failed, unclaimed jobs expired (early when their worker is gone), finished jobs
    (re)delivered, anything left wiped after WIPE_AFTER, idle sessions dropped."""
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
