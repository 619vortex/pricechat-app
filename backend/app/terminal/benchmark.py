"""Terminal benchmark (owner, 2026-11-29: "make Price Chat Terminal an independent intelligence source ... compare their coverage
against ours continuously: missed stories, publishing delays, relevance and accuracy").

What it reads: other news desks' PUBLIC Telegram channels through t.me/s/<channel>, the web preview Telegram serves to anyone without
an account or login (one page of ~20 posts per channel, every BENCH_INTERVAL minutes: about one request a minute in all). No X reads:
the X pilot's budget and watchlist are untouched; Watcher.Guru posts the same headlines to Telegram and X, so its channel stands in.

What it never does: republish, quote or rewrite another desk's post. A competitor post is a LEAD: it tells us where to look. Our post
must rest on our own sources (app/newsdesk checks), and the lead list says when the competitor is still the only source, in which case
the post would need "via <desk>" (the rule is in LEAD_RULE).

Per competitor post (settled after SETTLE hours, until then re-checked every pass):
  out_of_scope     our own editorial judge (newsdesk.importance.judge) calls it noise: not a miss
  we_first         we published the same story before them (minutes ahead in match.lead_min)
  we_later         we published it after them (match.delay_min); match.seen_min says whether we had it earlier and sat on it
  seen_not_posted  a feed or event of ours had it, nothing went out (match.why: the gate or reason, from the event)
  not_seen         nothing of ours had it: a source gap
  pending          too new to judge (we may still publish)
Our own published posts that no benchmark desk carried within a day are "only us".

2026-12-03 (owner): reading t.me/s previews is paused for Telegram's terms (TELEGRAM_PREVIEW_READS=off, the default). While paused
nothing is read from the desks, and the same measurements run against independent outlets from our own feeds instead
(app/terminal/reference.py: stories two or more different owners carried); dashboard() shows that reference, and every "no desk carried
it" conclusion elsewhere says "paused" for the time after the stored desk data ends (desks_unknown()).

The learning loop (proposals()): every settled miss is put down to one cause (source gap by subject, the gate that held it, slot wait,
detection lag) and each cause with enough cases becomes a proposal with a metric, its baseline and a target. The owner accepts or
rejects it in the Terminal; accepted proposals keep their baseline and show the metric since. Nothing changes a rule by itself.
"""

from __future__ import annotations

import hashlib
import html as htmllib
import logging
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import TbPost

logger = logging.getLogger(__name__)

PREVIEW = "https://t.me/s/{channel}"
UA = "Mozilla/5.0 (compatible; pricechat-terminal/1.0)"
BENCH_INTERVAL = 5  # minutes between reads of one channel; delays use Telegram's own post time, so this doesn't change them
SETTLE = 24  # hours after their post before an outcome is final
PENDING_HOURS = 3  # a story younger than this with nothing of ours is "pending", not yet a miss
WINDOW_BEFORE = timedelta(hours=24)  # ours may be this much earlier than theirs and still be the same story
WINDOW_AFTER = timedelta(hours=24)
FIRST_TOLERANCE = timedelta(minutes=1)
SETTINGS_KEY = "terminal.benchmark"
BACKFILL_PAGES = 6  # pages (of ~20 posts) read back on a channel's first read
LEAD_RULE = ("A competitor's post is never a source. Write it as our report only from our own sources (an official statement or two "
             "independent outlets); while the competitor is the only source, the post needs \"via <desk>\" or it waits.")

# the desks we measure against. primary: shown first and used for the headline numbers
COMPETITORS: dict[str, dict[str, Any]] = {
    "WatcherGuru": {"name": "Watcher.Guru", "primary": True, "x": "WatcherGuru"},
    "whale_alert_io": {"name": "Whale Alert", "primary": False, "x": "whale_alert"},
    "wublockchainenglish": {"name": "Wu Blockchain", "primary": False, "x": "WuBlockchain"},
    "cointelegraph": {"name": "Cointelegraph", "primary": False, "x": "Cointelegraph"},
}
OURS_CHANNEL = "Pricechatupdates"

PREFIX = re.compile(r"^\s*(?:[\W_]*\s*)?(JUST IN|BREAKING|NEW|UPDATE|LATEST|ALERT|NOW)\s*[:\-–—]\s*", re.I)
EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF️‍]")
CASHTAG = re.compile(r"(?<![\w$])\$[A-Za-z]{2,6}\b")
URL = re.compile(r"https?://\S+")
SUBJECTS: list[tuple[str, re.Pattern[str]]] = [
    ("crypto", re.compile(r"\b(bitcoin|btc|ether(eum)?|eth|solana|sol|xrp|crypto\w*|stablecoin\w*|token\w*|blockchain|defi|nft|binance|coinbase|"
                          r"tether|usdt|usdc|wallet\w*|exchange hack|airdrop|memecoin|altcoin\w*|on-?chain|whale\w*|saylor|microstrategy|strategy inc)\b|\$[a-z]{2,6}\b", re.I)),
    ("macro", re.compile(r"\b(fed|federal reserve|fomc|powell|rate (cut|hike)s?|interest rates?|inflation|cpi|pce|jobs report|payrolls|unemployment|"
                         r"gdp|treasur(y|ies)|yields?|ecb|boj|bank of (japan|england)|recession|tariffs?|debt ceiling|imf)\b", re.I)),
    ("stocks", re.compile(r"\b(stocks?|shares?|s&p|nasdaq|dow|nvidia|apple|tesla|microsoft|amazon|meta|alphabet|google|earnings|ipo|market cap|"
                          r"trillion|wall street|index|indices)\b", re.I)),
    ("commodities", re.compile(r"\b(gold|silver|oil|brent|wti|crude|natural gas|copper|opec|commodit\w*)\b", re.I)),
    ("regulation", re.compile(r"\b(sec|cftc|regulat\w*|lawsuit|court|judge|ban(s|ned)?|bill|senate|congress|law|etf|approv\w*|licen[cs]e\w*|"
                              r"sanction\w*|arrest\w*|charged|indict\w*)\b", re.I)),
    ("geopolitics", re.compile(r"\b(war|missile\w*|strike\w*|attack\w*|military|troops|iran|israel|russia|ukraine|china|taiwan|nato|"
                               r"ceasefire|nuclear|houthi\w*|hormuz)\b", re.I)),
    ("people", re.compile(r"\b(trump|musk|elon|biden|cz|vitalik|saylor|buffett|dimon|bezos|zuckerberg)\b", re.I)),
]


def _utc(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def _minutes(a: datetime, b: datetime) -> float:
    return round((a - b).total_seconds() / 60.0, 1)


# ---------------------------------------------------------------- reading

def parse_preview(page: str, source: str) -> list[dict[str, Any]]:
    """The posts on one t.me/s page: [{source, message_id, text, posted_at, edited, media, links}], oldest first. Posts with no text
    (a photo alone, a poll, a service line) are left out."""
    out: list[dict[str, Any]] = []
    for block in page.split('<div class="tgme_widget_message_wrap')[1:]:
        m = re.search(r'data-post="([^"/]+)/(\d+)"', block)
        if not m:
            continue
        tm = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', block, re.S)
        when = re.search(r'<time datetime="([^"]+)"', block)
        if not tm or not when:
            continue
        raw = tm.group(1)
        links = [htmllib.unescape(u) for u in re.findall(r'<a href="(https?://[^"]+)"', raw)]
        text = re.sub(r"<br\s*/?>", "\n", raw)
        text = htmllib.unescape(re.sub(r"<[^>]+>", "", text)).strip()
        if not text:
            continue
        try:
            at = datetime.fromisoformat(when.group(1)).astimezone(timezone.utc)
        except ValueError:
            continue
        out.append({"source": source, "message_id": int(m.group(2)), "text": text[:4000], "posted_at": at,
                    "edited": "tgme_widget_message_edited" in block or ">edited<" in block,
                    "media": "tgme_widget_message_photo" in block or "tgme_widget_message_video" in block,
                    "links": [u for u in links if "t.me/" not in u][:5]})
    out.sort(key=lambda p: p["message_id"])
    return out


def older_than(page: str) -> int | None:
    """The id to page back from (Telegram's "load more" marker), or None at the channel's start."""
    m = re.search(r'tme_messages_more[^>]*data-before="(\d+)"', page)
    return int(m.group(1)) if m else None


def headline_of(text: str) -> str:
    """The claim alone, for matching and for counting length: first paragraph, no "JUST IN:" label, emoji, links or hashtags."""
    first = next((ln for ln in (text or "").split("\n") if ln.strip()), "")
    first = URL.sub("", EMOJI.sub("", first))
    first = re.sub(r"(?<!\w)#\w+", "", first)
    first = PREFIX.sub("", first.strip())
    return re.sub(r"\s+", " ", first).strip(" -–—:|")[:300]


def features_of(post: dict[str, Any]) -> dict[str, Any]:
    text = post.get("text") or ""
    m = PREFIX.match(EMOJI.sub("", text).strip())
    head = headline_of(text)
    return {"prefix": m.group(1).upper() if m else "", "chars": len(head), "words": len(head.split()), "emoji": len(EMOJI.findall(text)),
            "cashtags": len(CASHTAG.findall(text)), "links": len(post.get("links") or []), "media": bool(post.get("media")),
            "edited": bool(post.get("edited")), "subject": subject_of(head), "hour": post["posted_at"].hour if post.get("posted_at") else None}


def subject_of(headline: str) -> str:
    for name, rx in SUBJECTS:
        if rx.search(headline or ""):
            return name
    return "other"


PAUSED = "paused: Telegram terms (TELEGRAM_PREVIEW_READS=off)"
# While the reads are paused the Terminal measures itself against independent outlets instead (app/terminal/reference.py): stories
# that two or more outlets with different owners carried, read from the News Desk's own feeds.
REFERENCE = "outlets"
REFERENCE_NAME = "Independent outlets"


def desk_name(source: str) -> str:
    return REFERENCE_NAME if source == REFERENCE else COMPETITORS.get(source, {}).get("name", source)


def post_url(r: Any) -> str:
    """Where a reference story or a desk post can be read: the outlet's own article for the reference, the desk's post otherwise."""
    return getattr(r, "url", None) or f"https://t.me/{r.source}/{r.message_id}"


def desks_until(db: Session) -> datetime | None:
    """While Telegram reads are paused: when the stored benchmark-desk data ends (its newest post; the epoch when there is none). None
    while reads are on (the data is current)."""
    if reads_on():
        return None
    from sqlalchemy import func

    return _utc(db.scalar(select(func.max(TbPost.posted_at)))) or datetime(1970, 1, 1, tzinfo=timezone.utc)


def desks_unknown(db: Session, until: datetime) -> bool:
    """Whether "no benchmark desk carried it" can't be said for a window ending at `until`: the reads are paused and the desk data stops
    before then. Callers then say "paused" instead of concluding that nobody posted it."""
    end = desks_until(db)
    return end is not None and (_utc(until) or until) > end


def reads_on(settings: Any = None) -> bool:
    """Whether t.me/s previews may be read at all (TELEGRAM_PREVIEW_READS; owner, 2026-12-03: paused pending Telegram's terms)."""
    if settings is None:
        from app.config.settings import get_settings

        settings = get_settings()
    return str(getattr(settings, "telegram_preview_reads", "off")) == "on"


async def fetch(client: httpx.AsyncClient, channel: str, before: int | None = None) -> tuple[str | None, str | None]:
    if not reads_on():
        return None, PAUSED
    url = PREVIEW.format(channel=channel) + (f"?before={before}" if before else "")
    try:
        r = await client.get(url, headers={"User-Agent": UA, "Accept": "text/html"}, follow_redirects=False, timeout=15.0)
    except httpx.HTTPError as e:
        return None, f"{type(e).__name__}"
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    if "tgme_widget_message" not in r.text:
        return None, "no public preview (the channel hides it, or Telegram changed the page)"
    return r.text, None


def store(db: Session, source: str, posts: list[dict[str, Any]], now: datetime) -> dict[str, int]:
    """Insert new posts; mark the ones that vanished from the range this page covers as removed (a deletion: a correction signal);
    note edits. Returns counts."""
    if not posts:
        return {"new": 0, "removed": 0, "edited": 0}
    lo, hi = posts[0]["message_id"], posts[-1]["message_id"]
    have = {r.message_id: r for r in db.scalars(select(TbPost).where(TbPost.source == source, TbPost.message_id >= lo, TbPost.message_id <= hi))}
    seen_ids = {p["message_id"] for p in posts}
    new = edited = removed = 0
    for p in posts:
        row = have.get(p["message_id"])
        if row is None:
            db.add(TbPost(source=source, message_id=p["message_id"], text=p["text"], headline=headline_of(p["text"]) or p["text"][:300],
                          posted_at=p["posted_at"], features=features_of(p), outcome="pending", match={}))
            new += 1
        elif p["text"] != row.text and not (row.features or {}).get("edited_text"):
            row.features = {**(row.features or {}), "edited": True, "edited_text": p["text"][:4000], "edited_seen": now.isoformat()}
            edited += 1
        if row is not None and row.removed_at is not None:
            row.removed_at = None  # back on the page (a slow page, not a deletion)
    for mid, row in have.items():
        if mid not in seen_ids and row.removed_at is None:
            row.removed_at = now
            removed += 1
    db.flush()
    return {"new": new, "removed": removed, "edited": edited}


async def read_all(db: Session, client: httpx.AsyncClient, now: datetime, state: dict[str, Any]) -> dict[str, Any]:
    """One pass: every competitor's latest page, and on a channel's first read up to BACKFILL_PAGES older pages."""
    out: dict[str, Any] = {}
    health = state.setdefault("health", {})
    for channel in COMPETITORS:
        h = health.setdefault(channel, {})
        last = h.get("read_at")
        if last and (now - datetime.fromisoformat(last)).total_seconds() < BENCH_INTERVAL * 60 - 30:
            continue
        page, problem = await fetch(client, channel)
        h["read_at"] = now.isoformat()
        if problem or page is None:
            h["problem"], h["failures"] = problem, int(h.get("failures") or 0) + 1
            out[channel] = problem
            continue
        posts = parse_preview(page, channel)
        counts = store(db, channel, posts, now)
        pages = 0
        if not h.get("backfilled"):
            before = older_than(page)
            while before and pages < BACKFILL_PAGES:
                older, problem = await fetch(client, channel, before)
                if older is None:
                    break
                got = parse_preview(older, channel)
                store(db, channel, got, now)
                pages += 1
                before = older_than(older)
            h["backfilled"] = True
        h.update(problem=None, failures=0, last_count=len(posts), newest=posts[-1]["message_id"] if posts else h.get("newest"))
        out[channel] = {**counts, "backfill_pages": pages}
    return out


# ---------------------------------------------------------------- ours

def published(db: Session, since: datetime, until: datetime) -> list[dict[str, Any]]:
    """Everything Price Chat put out (Telegram channel, News Desk on X, Trending on X), with its time."""
    from app.models.newsdesk import NdEvent, NdPost, NdTelegramPost
    from app.models.trending import TtPost, TtTopic

    out: list[dict[str, Any]] = []
    for r in db.scalars(select(NdTelegramPost).where(NdTelegramPost.status == "delivered", NdTelegramPost.delivered_at >= since,
                                                     NdTelegramPost.delivered_at <= until)):
        out.append({"at": _utc(r.delivered_at), "where": "telegram", "ref": f"tg:{r.id}", "titles": [r.headline, r.title], "url": r.url})
    for r in db.scalars(select(NdPost).where(NdPost.status == "published", NdPost.published_at >= since, NdPost.published_at <= until)):
        f = r.facts or {}
        out.append({"at": _utc(r.published_at), "where": "x", "ref": f"ndx:{r.id}",
                    "titles": [str(f.get("headline") or ""), str(f.get("title") or ""), (r.text or "").split("\n")[0]],
                    "url": f"https://x.com/i/status/{r.x_id}" if r.x_id else None})
    topics: dict[int, str] = {}
    posts = list(db.scalars(select(TtPost).where(TtPost.status == "published", TtPost.published_at >= since, TtPost.published_at <= until)))
    if posts:
        topics = {t.id: t.title for t in db.scalars(select(TtTopic).where(TtTopic.id.in_({p.topic_id for p in posts})))}
    for r in posts:
        out.append({"at": _utc(r.published_at), "where": "x", "ref": f"trend:{r.id}", "titles": [(r.text or "").split("\n")[0], topics.get(r.topic_id, "")],
                    "url": f"https://x.com/i/status/{r.x_id}" if r.x_id else None})
    # events the channel carried that have no NdTelegramPost row (the market lane's measured moves)
    for e in db.scalars(select(NdEvent).where(NdEvent.released_at >= since, NdEvent.released_at <= until, NdEvent.tg_status == "delivered",
                                              NdEvent.tg_post_id.is_(None))):
        out.append({"at": _utc(e.released_at), "where": "telegram", "ref": f"event:{e.id}", "titles": [e.headline, e.title], "url": None})
    for o in out:
        o["titles"] = [t for t in o["titles"] if t and t.strip()]
    return [o for o in out if o["at"] and o["titles"]]


def seen(db: Session, since: datetime, until: datetime) -> list[dict[str, Any]]:
    """Everything our pipeline read or considered: feed items (nd_stories) and editorial events with the reason they did or didn't go out."""
    from app.models.newsdesk import NdEvent, NdStory

    out: list[dict[str, Any]] = []
    for r in db.execute(select(NdStory.id, NdStory.title, NdStory.source, NdStory.tier, NdStory.created_at, NdStory.published_at, NdStory.score)
                        .where(NdStory.created_at >= since, NdStory.created_at <= until)):
        out.append({"at": _utc(r.created_at), "kind": "story", "ref": f"story:{r.id}", "titles": [r.title], "source": r.source, "tier": r.tier,
                    "score": r.score})
    for e in db.scalars(select(NdEvent).where(NdEvent.created_at >= since, NdEvent.created_at <= until)):
        out.append({"at": _utc(e.first_seen or e.created_at), "kind": "event", "ref": f"event:{e.id}", "titles": [e.title, e.headline],
                    "status": e.status, "why": e.why or e.tg_note or e.x_note or "", "sources": [s.get("name") for s in (e.sources or []) if isinstance(s, dict)]})
    return [o for o in out if o["at"]]


# ---------------------------------------------------------------- matching

def _tokens(t: str) -> set[str]:
    from app.newsdesk import checks

    return checks.tokens(alias(t))


ALIASES = [(re.compile(r"(?<![\w$])\$?BTC\b", re.I), "Bitcoin"), (re.compile(r"(?<![\w$])\$?ETH\b", re.I), "Ether"),
           (re.compile(r"\bEthereum\b", re.I), "Ether"), (re.compile(r"(?<![\w$])\$SOL\b", re.I), "Solana"),
           (re.compile(r"(?<![\w$])\$?XRP\b", re.I), "XRP"), (re.compile(r"\s*\(?\$[A-Z]{2,6}\)?(?=[\s.,]|$)"), "")]


def alias(t: str) -> str:
    """Tickers as names for matching ("457 BTC" = "457 Bitcoin"; "Nvidia $NVDA" = "Nvidia")."""
    for rx, name in ALIASES:
        t = rx.sub(name, t or "")
    return t


def same(a: str, b: str) -> bool:
    """One specific event, by the desk's strict related-headline rule (app/trending/rank.related: the same subject AND the same action
    or amount). Not coordinate.same_story: its checks.same_event half only says nothing contradicts, which joins every Nvidia story."""
    from app.trending import rank

    try:
        return rank.related(alias(a), alias(b))
    except Exception:  # noqa: BLE001 - a headline the matchers can't read is simply not a match
        return False


RARE_NAME_SHARE = 0.005  # a name in at most 0.5% of the week's feed items (min RARE_NAME_MIN) is distinctive: "Megaspeed" 16 of 3,970, "Nvidia" 392
RARE_NAME_MIN = 5
RARE_NAME_WINDOW = timedelta(hours=12)


def _names(t: str) -> set[str]:
    from app.newsdesk import checks

    try:
        return set(checks.distinctive_names(t))
    except Exception:  # noqa: BLE001
        return set()


class Index:
    """Our items by token, so each competitor headline is compared only with items sharing two or more words.

    rare_df: also accept a rare distinctive name plus one more shared word within RARE_NAME_WINDOW ("US blacklists Megaspeed over
    Nvidia chips" and "Trump administration imposes sanctions on Megaspeed ... Nvidia scandal" are one story in different words). Rarity
    is measured on the week's feed items (rare_df: name -> items naming it). Used for our few published posts, where a missed match would
    wrongly count as a miss; never for the feed items themselves, where it would join unrelated stories."""

    def __init__(self, items: list[dict[str, Any]], rare_df: Counter[str] | None = None, corpus: int = 0) -> None:
        self.items = items
        self.rare_names = rare_df is not None
        self.rare_max = max(RARE_NAME_MIN, int(RARE_NAME_SHARE * corpus))
        self.corpus_df = rare_df or Counter()
        self.by: dict[str, list[int]] = defaultdict(list)
        self.names: list[set[str]] = []
        for i, it in enumerate(items):
            for tok in set().union(*(_tokens(t) for t in it["titles"])):
                self.by[tok].append(i)
            self.names.append(set().union(*(_names(t) for t in it["titles"])) if self.rare_names else set())

    def matches(self, headline: str, lo: datetime, hi: datetime) -> list[dict[str, Any]]:
        hits: Counter[int] = Counter()
        for tok in _tokens(headline):
            for i in self.by.get(tok, ()):
                hits[i] += 1
        out = []
        for i, n in hits.items():
            it = self.items[i]
            if n < 2 or not (lo <= it["at"] <= hi):
                continue
            if any(same(headline, t) for t in it["titles"]):
                out.append(it)
        if self.rare_names:
            mid = lo + (hi - lo) / 2
            mine = {n for n in _names(headline) if self.corpus_df.get(n, 0) <= self.rare_max}
            for i, it in enumerate(self.items):
                if it in out or hits.get(i, 0) < 2 or not mine & self.names[i] or abs(it["at"] - mid) > RARE_NAME_WINDOW:
                    continue
                out.append(it)
        return sorted(out, key=lambda it: it["at"])


def name_df(feed: list[dict[str, Any]]) -> Counter[str]:
    df: Counter[str] = Counter()
    for it in feed:
        if it.get("kind") == "story":
            df.update(_names(it["titles"][0]))
    return df


def index_pair(ours: list[dict[str, Any]], feed: list[dict[str, Any]]) -> tuple[Index, Index]:
    """(our published posts, our feed items and events), the first with rare-name matching measured on the second."""
    return Index(ours, rare_df=name_df(feed), corpus=sum(1 for it in feed if it.get("kind") == "story")), Index(feed)


# a wallet-transfer alert (Whale Alert's "5,024 #BTC transferred from unknown wallet to Coinbase"): data, not a story; never a miss
DATA_ALERT = re.compile(r"^[\d,.]+\s+\$?#?[A-Za-z]{2,6}\b.*\b(transferred|minted|burned|unlocked)\b|\b(transferred from|minted at|burned at)\b", re.I)
FEATURE = re.compile(r"\b(price (analysis|prediction)s?|how to|what is|explained|opinion|guide|here'?s why|\d+ (reasons|things|ways))\b|\?$", re.I)
SCOPE = {"crypto", "macro", "stocks", "commodities", "regulation", "geopolitics"}  # Price Chat's subjects; "people" alone and "other" are not


def judge(headline: str) -> tuple[bool, str]:
    """(our editorial judge calls it noise, its verdict). Backtest 11-20..11-26: the judge called 70 of Watcher.Guru's 119 posts noise,
    among them "$1T wiped out from the US stock market at open" and "Bitcoin reclaims $61,000", so the judge does NOT decide scope: its
    refusals are a measured cause of their own (proposal kind "judge")."""
    from app.newsdesk import importance

    try:
        d = importance.judge(headline)
    except Exception as e:  # noqa: BLE001
        return False, f"judge failed ({type(e).__name__})"
    return d.tier == importance.NOISE, f"{d.tier}: {d.reason}"


def in_scope(headline: str, subject: str | None = None) -> tuple[bool, str, bool]:
    """(in scope, the judge's verdict, judge says noise). In scope: one of our subjects and one story (not a round-up or a timeline)."""
    noise, verdict = judge(headline)
    subject = subject or subject_of(headline)
    roundup = "round-up" in verdict or bool(re.match(r"^(morning|evening|weekly|daily) recap|^timeline\b", headline.strip(), re.I))
    feature = "feature or explainer" in verdict or bool(FEATURE.search(headline))
    return subject in SCOPE and not roundup and not feature and not DATA_ALERT.search(headline), verdict, noise


def classify(row: TbPost, pub: Index, saw: Index, now: datetime) -> tuple[str, dict[str, Any]]:
    at = _utc(row.posted_at)
    assert at is not None
    ok, verdict, noise = in_scope(row.headline, (row.features or {}).get("subject"))
    match: dict[str, Any] = {"judge": verdict, "judge_noise": noise}
    if not ok:
        return "out_of_scope", match
    ours = pub.matches(row.headline, at - WINDOW_BEFORE, at + WINDOW_AFTER)
    had = saw.matches(row.headline, at - WINDOW_BEFORE, at + WINDOW_AFTER)
    if had:
        first = had[0]
        match["seen"] = {"at": first["at"].isoformat(), "ref": first["ref"], "source": first.get("source") or first.get("kind")}
        match["seen_min"] = _minutes(first["at"], at)  # negative: we had it before they posted
        match["sources"] = sorted({str(h.get("source")) for h in had if h.get("source")})[:6]
        match["official"] = any(h.get("tier") == 0 for h in had)
        ev = next((h for h in reversed(had) if h["kind"] == "event"), None)
        if ev:
            match["event"] = {"ref": ev["ref"], "status": ev.get("status"), "why": (ev.get("why") or "")[:240]}
    if ours:
        first = ours[0]
        match["ours"] = {"at": first["at"].isoformat(), "ref": first["ref"], "where": first["where"], "url": first.get("url"), "title": first["titles"][0][:200]}
        if first["at"] <= at + FIRST_TOLERANCE:
            match["lead_min"] = _minutes(at, first["at"])
            return "we_first", match
        match["delay_min"] = _minutes(first["at"], at)
        if had:
            match["stages"] = {"detect_min": match["seen_min"], "decide_min": _minutes(first["at"], had[0]["at"])}
        return "we_later", match
    if (now - at) < timedelta(hours=PENDING_HOURS):
        return "pending", match
    if had:
        ev = match.get("event")
        match["why"] = (ev or {}).get("why") or "never became an editorial event: read from a feed only"
        return "seen_not_posted", match
    return "not_seen", match


def compare(db: Session, now: datetime, horizon: timedelta = timedelta(hours=SETTLE + 2)) -> dict[str, int]:
    """Re-judge every post that isn't settled yet (younger than SETTLE hours, or never judged)."""
    since = now - horizon
    rows = list(db.scalars(select(TbPost).where((TbPost.posted_at >= since) | (TbPost.outcome == "pending"))))
    if not rows:
        return {}
    lo = min(_utc(r.posted_at) for r in rows) - WINDOW_BEFORE  # type: ignore[type-var]
    hi = min(now, max(_utc(r.posted_at) for r in rows) + WINDOW_AFTER)  # type: ignore[type-var]
    feed = seen(db, lo, hi)
    pub, saw = index_pair(published(db, lo, hi), feed)
    counts: Counter[str] = Counter()
    for r in rows:
        outcome, match = classify(r, pub, saw, now)
        if (now - _utc(r.posted_at)) > timedelta(hours=SETTLE) and outcome == "pending":  # type: ignore[operator]
            outcome = "not_seen"
        r.outcome, r.match = outcome, match
        counts[outcome] += 1
    db.flush()
    return dict(counts)


# ---------------------------------------------------------------- the dashboard

def _pct(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 1) if d else None


def _median(xs: list[float]) -> float | None:
    return round(statistics.median(xs), 1) if xs else None


def _p75(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(round(0.75 * (len(s) - 1))))], 1)


def scorecard(rows: list[TbPost]) -> dict[str, Any]:
    settled = [r for r in rows if r.outcome != "pending"]
    scope = [r for r in settled if r.outcome != "out_of_scope"]
    c = Counter(r.outcome for r in scope)
    both = c["we_first"] + c["we_later"]
    delays = [float(r.match["delay_min"]) for r in scope if r.outcome == "we_later" and "delay_min" in r.match]
    leads = [float(r.match["lead_min"]) for r in scope if r.outcome == "we_first" and "lead_min" in r.match]
    return {"posts": len(rows), "settled": len(settled), "in_scope": len(scope), "out_of_scope": len(settled) - len(scope),
            "pending": len(rows) - len(settled), "outcomes": dict(c),
            "coverage_pct": _pct(both, len(scope)), "first_pct": _pct(c["we_first"], both),
            "missed": c["seen_not_posted"] + c["not_seen"], "delay_median_min": _median(delays), "delay_p75_min": _p75(delays),
            "lead_median_min": _median(leads), "removed": sum(1 for r in rows if r.removed_at), "edited": sum(1 for r in rows if (r.features or {}).get("edited"))}


def style(rows: list[TbPost], days: float) -> dict[str, Any]:
    if not rows:
        return {}
    f = [r.features or {} for r in rows]
    n = len(f)
    hours = Counter(x.get("hour") for x in f if x.get("hour") is not None)
    return {"per_day": round(n / max(days, 1e-9), 1), "median_chars": _median([float(x.get("chars") or 0) for x in f]),
            "median_words": _median([float(x.get("words") or 0) for x in f]),
            "prefix_pct": _pct(sum(1 for x in f if x.get("prefix")), n), "prefixes": dict(Counter(x["prefix"] for x in f if x.get("prefix")).most_common(4)),
            "emoji_pct": _pct(sum(1 for x in f if x.get("emoji")), n), "cashtag_pct": _pct(sum(1 for x in f if x.get("cashtags")), n),
            "link_pct": _pct(sum(1 for x in f if x.get("links")), n), "media_pct": _pct(sum(1 for x in f if x.get("media")), n),
            "subjects": {k: _pct(v, n) for k, v in Counter(x.get("subject") or "other" for x in f).most_common()},
            "busiest_hours": [h for h, _ in hours.most_common(4)]}


def our_style(items: list[dict[str, Any]], days: float) -> dict[str, Any]:
    tg = [i for i in items if i["where"] == "telegram"]
    if not tg:
        return {}
    heads = [i["titles"][0] for i in tg]
    n = len(heads)
    return {"per_day": round(n / max(days, 1e-9), 1), "median_chars": _median([float(len(headline_of(h))) for h in heads]),
            "median_words": _median([float(len(headline_of(h).split())) for h in heads]),
            "prefix_pct": _pct(sum(1 for h in heads if PREFIX.match(h)), n), "cashtag_pct": _pct(sum(1 for h in heads if CASHTAG.search(h)), n),
            "subjects": {k: _pct(v, n) for k, v in Counter(subject_of(h) for h in heads).most_common()}}


def only_us(items: list[dict[str, Any]], theirs: list[TbPost]) -> list[dict[str, Any]]:
    """Our posts that no benchmark desk carried within a day either side (stories we had alone)."""
    idx = Index([{"at": _utc(r.posted_at), "titles": [r.headline], "ref": f"{r.source}/{r.message_id}"} for r in theirs])
    out: list[dict[str, Any]] = []
    for it in stories(items):
        if not any(idx.matches(t, it["at"] - WINDOW_AFTER, it["at"] + WINDOW_BEFORE) for t in it["titles"][:2]):
            out.append({"at": it["at"].isoformat(), "where": it["where"], "title": it["titles"][0][:200], "url": it.get("url")})
    return out


def stories(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Our posts as stories: the Telegram and X copies of one story (same headline, any case, within 6 hours) count once, earliest kept,
    "where" listing both."""
    out: list[dict[str, Any]] = []
    for it in sorted(items, key=lambda i: i["at"]):
        key = {t.strip().lower() for t in it["titles"]}
        twin = next((o for o in out if abs(o["at"] - it["at"]) <= timedelta(hours=6)
                     and (key & {t.strip().lower() for t in o["titles"]} or any(same(a, b) for a in it["titles"][:1] for b in o["titles"][:1]))), None)
        if twin is None:
            out.append({**it})
        elif it["where"] not in twin["where"]:
            twin["where"] = f"{twin['where']}+{it['where']}"
    return out


def _cause(r: TbPost) -> tuple[str, str]:
    """(kind, key) of one miss or late story, for grouping into proposals."""
    m = r.match or {}
    if r.outcome == "not_seen":
        return "source_gap", (r.features or {}).get("subject") or "other"
    if r.outcome == "seen_not_posted":
        why = str(m.get("why") or "")
        key = re.split(r"[;:(]| - |, ", why, maxsplit=1)[0].strip().lower()[:60] or "no reason recorded"
        key = re.sub(r"\d+(\.\d+)?", "N", key)
        return "held", key
    st = m.get("stages") or {}
    if (st.get("detect_min") or 0) > 15:
        return "slow_detect", (r.features or {}).get("subject") or "other"
    return "slow_decide", "slot or gate wait"


PROPOSAL_TEXT = {
    "judge": ("Editorial judge: \"{key}\"", "Our judge calls {n} in-scope stories {desk} posted \"{key}\": they could never go out, even when our feeds had them.",
              "in-scope benchmark stories our judge calls noise for this reason", "Replay the {n} headlines against importance.judge; add the missing event patterns (market moves stated as value wiped or added, levels reclaimed, bills advanced) with tests, and keep the false-positive replay green."),
    "source_gap": ("Source gap: {key}", "{n} {key} stories {desk} posted never reached any of our feeds.",
                   "share of in-scope {key} stories never seen", "Find a free, licensed primary source for {key} (official feeds, exchange or agency notices) and add it to the desk's feeds."),
    "held": ("Gate review: \"{key}\"", "{n} stories {desk} posted were held by us with \"{key}\".",
             "stories held for this reason that a benchmark desk posted", "Replay these {n} stories against the rule; loosen it only where the replay shows no false positives."),
    "slow_detect": ("Slow detection: {key}", "We published {n} {key} stories later than {desk} because our first feed item arrived over 15 min after their post.",
                    "median minutes from their post to our first feed item ({key})", "Poll the fastest primary source for {key} more often, or add an official feed with push timing."),
    "slow_decide": ("Slow release after detection", "{n} stories we had in time went out late (slot or gate wait after our first feed item).",
                    "median minutes from our first feed item to our post", "Let verified majors skip the slot wait (as the market lane does) and measure the delay again."),
}


def proposals(rows: list[TbPost], decided: dict[str, Any], min_cases: int = 2) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[TbPost]] = defaultdict(list)
    for r in rows:
        if r.outcome in ("not_seen", "seen_not_posted") or (r.outcome == "we_later" and float((r.match or {}).get("delay_min") or 0) > 15):
            groups[_cause(r)].append(r)
        if r.outcome not in ("pending", "out_of_scope", "we_first", "we_later") and (r.match or {}).get("judge_noise"):
            reason = str((r.match or {}).get("judge") or "").split(":", 1)[-1].strip()
            key = re.split(r"[;:(]| - |, ", reason, maxsplit=1)[0].strip().lower()[:60] or "noise"
            groups[("judge", key)].append(r)
    scope = [r for r in rows if r.outcome not in ("pending", "out_of_scope")]
    out = []
    for (kind, key), rs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(rs) < min_cases:
            continue
        pid = hashlib.sha1(f"{kind}:{key}".encode()).hexdigest()[:10]
        title, finding, metric, action = PROPOSAL_TEXT[kind]
        desks = Counter(desk_name(r.source) for r in rs)
        desk = " / ".join(d for d, _ in desks.most_common(2))
        if kind == "source_gap":
            base_n = sum(1 for r in scope if (r.features or {}).get("subject") == key)
            baseline, target, unit = _pct(len(rs), base_n), max(0.0, round((_pct(len(rs), base_n) or 0) / 2, 1)), "%"
        elif kind in ("held", "judge"):
            baseline, target, unit = float(len(rs)), float(len(rs) // 2), "stories / period"
        elif kind == "slow_detect":
            vals = [float(r.match["stages"]["detect_min"]) for r in rs]
            baseline, target, unit = _median(vals), 10.0, "min"
        else:
            vals = [float(r.match["stages"]["decide_min"]) for r in rs if (r.match or {}).get("stages")]
            baseline, target, unit = _median(vals), 15.0, "min"
        d = decided.get(pid) or {}
        out.append({"id": pid, "kind": kind, "key": key, "title": title.format(key=key), "finding": finding.format(n=len(rs), key=key, desk=desk),
                    "action": action.format(n=len(rs), key=key), "metric": metric.format(key=key), "unit": unit, "baseline": d.get("baseline", baseline),
                    "now": baseline, "target": d.get("target", target), "cases": len(rs), "status": d.get("status", "open"), "decided_at": d.get("at"),
                    "examples": [{"desk": desk_name(r.source), "at": _utc(r.posted_at).isoformat(),  # type: ignore[union-attr]
                                  "headline": r.headline[:160], "url": post_url(r), "why": (r.match or {}).get("why")}
                                 for r in sorted(rs, key=lambda r: r.posted_at, reverse=True)[:4]]})
    return out


def leads(rows: list[TbPost], now: datetime, hours: int = 6) -> list[dict[str, Any]]:
    """Recent in-scope stories a benchmark desk has and we haven't published: where to look, with what of ours already backs them."""
    out = []
    for r in sorted(rows, key=lambda r: r.posted_at, reverse=True):
        at = _utc(r.posted_at)
        if at is None or (now - at) > timedelta(hours=hours) or r.outcome not in ("pending", "not_seen", "seen_not_posted") or r.removed_at:
            continue
        m = r.match or {}
        sources = m.get("sources") or []
        desk = desk_name(r.source)
        if m.get("official") or len(sources) >= 2:
            state, note = "confirmed", f"Our own sources have it ({', '.join(sources[:3])}): it can be written as our report."
        elif sources:
            state, note = "one_source", f"One source of ours ({sources[0]}): needs a second outlet or an official statement."
        else:
            state, note = "unverified", f"Only {desk} so far: find the primary source; until then a post would need \"via {desk}\"."
        out.append({"desk": desk, "at": at.isoformat(), "age_min": round((now - at).total_seconds() / 60), "headline": r.headline,
                    "url": post_url(r), "state": state, "note": note, "why_not_ours": m.get("why") or (m.get("event") or {}).get("why")})
    return out[:25]


def dashboard(db: Session, now: datetime, days: int = 7) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    if not reads_on():  # paused: the same dashboard against independent outlets; desk data is never shown as current
        from app.terminal import reference

        return reference.dashboard(db, now, days)
    since = now - timedelta(days=days)
    rows = list(db.scalars(select(TbPost).where(TbPost.posted_at >= since).order_by(TbPost.posted_at)))
    by_src: dict[str, list[TbPost]] = defaultdict(list)
    for r in rows:
        by_src[r.source].append(r)
    ours = published(db, since, now)
    st = db.get(ExSetting, SETTINGS_KEY)
    state = dict(st.value) if st else {}
    span = max(1e-9, min(days, max(((now - _utc(rows[0].posted_at)).total_seconds() / 86400.0) if rows else days, 1 / 24)))  # type: ignore[operator]
    desks = []
    for ch, meta in COMPETITORS.items():
        rs = by_src.get(ch, [])
        desks.append({"channel": ch, "name": meta["name"], "primary": meta["primary"], "x": meta.get("x"),
                      "health": (state.get("health") or {}).get(ch, {}), "score": scorecard(rs), "style": style(rs, span)})
    primary = next((d for d in desks if d["primary"]), desks[0])
    settled = [r for r in rows if r.outcome != "pending"]
    missed = [r for r in settled if r.outcome in ("not_seen", "seen_not_posted")]
    first = [r for r in settled if r.outcome == "we_first"]
    later = [r for r in settled if r.outcome == "we_later"]

    def item(r: TbPost) -> dict[str, Any]:
        m = r.match or {}
        return {"desk": desk_name(r.source), "at": _utc(r.posted_at).isoformat(),  # type: ignore[union-attr]
                "headline": r.headline, "url": post_url(r), "outcome": r.outcome, "subject": (r.features or {}).get("subject"),
                "delay_min": m.get("delay_min"), "lead_min": m.get("lead_min"), "seen_min": m.get("seen_min"), "why": m.get("why"),
                "ours": m.get("ours"), "judge": m.get("judge")}

    # the same story carried by several desks counts once in "missed opportunities": keep the earliest post per story
    uniq: list[TbPost] = []
    for r in sorted(missed, key=lambda r: r.posted_at):
        if not any(same(r.headline, u.headline) for u in uniq[-60:]):
            uniq.append(r)
    daily: dict[str, Counter[str]] = defaultdict(Counter)
    for r in settled:
        if r.source == primary["channel"] and r.outcome != "out_of_scope":
            daily[_utc(r.posted_at).date().isoformat()][r.outcome] += 1  # type: ignore[union-attr]
    return {"generated_at": now.isoformat(), "days": days, "rule": LEAD_RULE, "primary": primary["channel"], "desks": desks,
            "ours": {"published": len(ours), "stories": len(stories(ours)), "telegram": sum(1 for o in ours if o["where"] == "telegram"), "x": sum(1 for o in ours if o["where"] == "x"),
                     "style": our_style(ours, span)},
            "missed": [item(r) for r in sorted(uniq, key=lambda r: r.posted_at, reverse=True)[:40]],
            "first": [item(r) for r in sorted(first, key=lambda r: r.posted_at, reverse=True)[:25]],
            "later": [item(r) for r in sorted(later, key=lambda r: -float((r.match or {}).get("delay_min") or 0))[:25]],
            "only_us": only_us(ours, rows)[:25],
            "daily": [{"day": d, **dict(c)} for d, c in sorted(daily.items())],
            "leads": leads(rows, now), "proposals": proposals(settled, state.get("proposals") or {}),
            "last_pass": state.get("last_pass")}


def decide(db: Session, proposal_id: str, decision: str, now: datetime, baseline: float | None = None, target: float | None = None) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    if decision not in ("accepted", "rejected", "open", "done"):
        raise ValueError("decision must be accepted, rejected, done or open")
    st = db.get(ExSetting, SETTINGS_KEY)
    if st is None:
        st = ExSetting(key=SETTINGS_KEY, value={}, updated_at=now)
        db.add(st)
    value = dict(st.value or {})
    props = dict(value.get("proposals") or {})
    entry = {**props.get(proposal_id, {}), "status": decision, "at": now.isoformat()}
    if baseline is not None:
        entry["baseline"] = baseline
    if target is not None:
        entry["target"] = target
    props[proposal_id] = entry
    value["proposals"] = props
    st.value, st.updated_at = value, now
    db.flush()
    return entry


async def tick(db: Session, now: datetime, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """The job: read the channels that are due, re-judge unsettled posts, remember the pass."""
    from app.models.exchange import ExSetting

    st = db.get(ExSetting, SETTINGS_KEY)
    if st is None:
        st = ExSetting(key=SETTINGS_KEY, value={}, updated_at=now)
        db.add(st)
    state = dict(st.value or {})
    own = client is None
    client = client or httpx.AsyncClient()
    try:
        read = await read_all(db, client, now, state)
    finally:
        if own:
            await client.aclose()
    counts = compare(db, now)
    state["last_pass"] = {"at": now.isoformat(), "read": read, "outcomes": counts}
    if not reads_on():  # paused: measure against independent outlets (our own feeds) instead
        from app.terminal import reference

        state["last_pass"]["reference"] = reference.tick(db, now)
    st.value, st.updated_at = state, now
    db.commit()
    logger.info("terminal benchmark pass: read=%s outcomes=%s", {k: (v if isinstance(v, str) else v.get("new")) for k, v in read.items()}, counts)
    return state["last_pass"]
