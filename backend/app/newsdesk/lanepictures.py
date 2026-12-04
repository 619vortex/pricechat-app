"""One picture pipeline for every lane (owner, 2026-12-04: "Restore professional image selection for Trending, Pulse and Findings using the
existing image pipeline", under the mandatory rule NO IMAGE = NO PUBLICATION).

for_story() is the News Desk's own choice, for a story that is not a News Desk event (a trend, a Pulse candidate, a Terminal finding):
1. A market move the story is about (the instrument named as the subject, with a move verb), or a finding's own measured move: the Price
   Chat Terminal V4 card (marketlane.v4_card) drawn from Hyperliquid's own candles. The card shows what the data shows: if the last 24 hours
   ran the other way from the words, there is no chart (the story's photograph instead). Never Yahoo (TERMINAL_UNCLEARED_MARKET_DATA).
2. The Visual Editor's licensed photograph of the actual person, company, place or event (visual.for_event, clean style: the library, the
   people library, licensed Commons searches; every licence read live; editor.review's final look), for a stand-in event never stored.
3. Nothing: held (the story is skipped). Owner, 2026-12-04 (URGENT): "Article previews are NOT acceptable as images", on Telegram or X.
4. Never: Never a drawn poster or template stand-in (owner, 2026-12-01), never an AI image, never a publisher's image re-uploaded.

simulate() is the same choice with nothing sent: (kind, credit, a PNG path or "", why).
"""

from __future__ import annotations

import logging
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# headline words for each Hyperliquid instrument (marketlane.INSTRUMENTS keys); the instrument must be the story's subject
ALIASES: dict[str, str] = {
    "BTC": r"bitcoin|btc", "ETH": r"ether|ethereum|eth", "SOL": r"solana|sol", "XRP": r"xrp|ripple",
    "GOLD": r"gold", "SILVER": r"silver", "COPPER": r"copper", "SPX": r"s&p 500|s&p|sp500",
    "NVDA": r"nvidia|nvda", "TSLA": r"tesla|tsla", "AAPL": r"apple|aapl", "MSFT": r"microsoft|msft", "META": r"meta platforms|meta",
    "GOOGL": r"alphabet|google|googl", "AMZN": r"amazon|amzn", "AMD": r"amd", "COIN": r"coinbase", "MSTR": r"strategy|microstrategy|mstr",
    "WTI": r"wti|crude oil|oil prices?|oil", "BRENT": r"brent", "NATGAS": r"natural gas|natgas",
    "EURUSD": r"euro|eur/usd", "USDJPY": r"yen|usd/jpy", "GBPUSD": r"pound|sterling|gbp/usd",
}
SUBJECT_WITHIN = 40  # characters: "Bitcoin plunges 12%" is about Bitcoin; "... as bitcoin slips" deep in a headline is not


@dataclass
class LanePicture:
    image: bytes = b""  # an uploadable picture (photo or chart), b"" when none
    kind: str = "held"  # chart | photo | link_preview | held
    credit: str = ""  # the photo's credit line, the chart's data source, or the preview's site
    preview: str = ""  # Telegram only: the article whose large preview is the picture
    why: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.image or self.preview)


def move_of(text: str) -> tuple[str, bool] | None:
    """(instrument key, up?) when the words are about a move of an instrument we hold Hyperliquid prices for, as the subject. None else."""
    from app.newsdesk import chaos

    t = text or ""
    down, up = chaos.DOWN.search(t), chaos.UP.search(t)
    if not (down or up):
        return None
    best: tuple[int, str] | None = None
    for key, words in ALIASES.items():
        m = re.search(rf"(?<![\w$]){words}(?!\w)", t, re.I)
        if m and m.start() <= SUBJECT_WITHIN and (best is None or m.start() < best[0]):
            best = (m.start(), key)
    if best is None:
        return None
    if down and up:  # "Bitcoin falls after record high": the first move word is the story's
        return best[1], up.start() < down.start()
    return best[1], bool(up)


def default_reader() -> Any:
    """Hyperliquid's public info API (marketlane.Reader). Tests replace it (tests/conftest.py keeps them offline)."""
    from app.newsdesk import marketlane as ml

    return ml.Reader()


def _series(reader: Any, coin: str, start: datetime, end: datetime) -> list[tuple[float, float]]:
    try:
        rows = reader.candles(coin, "15m", start, end)
    except Exception:  # noqa: BLE001 - no chart, never a crash
        rows = []
    pts = [(r["t"] / 1000, float(r["o"])) for r in rows[:1]] + [(r["T"] / 1000, float(r["c"])) for r in rows]
    return [p for p in pts if p[1] > 0]


def chart(key: str, up: bool | None, now: datetime, *, reader: Any = None, end: datetime | None = None, hours: float = 24.0,
          sub: str = "") -> tuple[bytes, dict[str, Any]] | None:
    """The V4 card for the instrument's last `hours` up to `end` (default now), or None: unreadable candles, too few points, or the data ran
    the other way from the words (up given)."""
    from app.newsdesk import marketlane as ml

    inst = ml.INSTRUMENTS.get(key)
    if inst is None:
        return None
    reader = reader or default_reader()
    end = end or now
    pts = _series(reader, inst.coin, end - timedelta(hours=hours), end)
    if len(pts) < 8:
        return None
    first, last = pts[0][1], pts[-1][1]
    pct = (last / first - 1) * 100
    if up is not None and (pct > 0) != up:
        return None  # the card shows what the data shows: never a chart that contradicts the words
    span = pts[-1][0] - pts[0][0]
    words = sub or f"{ml.CLASSES[inst.cls]}  ·  {'Last 24 hours' if abs(hours - 24) < 0.01 else f'Last {hours:g} hours'}"
    from app.newsdesk import movecard

    row = movecard.Row(inst.key, inst.name, ml.ticker_line(inst), pct, ml.price_text(inst, last), ml.price_text(inst, first), pts)
    window = "Last 24 hours" if abs(hours - 24) < 0.01 else f"Last {hours:g} hours"
    move = ml.Move(inst, "24h", pct, last, first, end, 0.0, None)
    png = movecard.single(row, sub or window, ml.source_line([move]), end)
    src = "Hyperliquid perpetual" if ml.perp(inst) else "Hyperliquid"
    return png, {"kind": "chart", "layout": "move", "instrument": key, "pct": round(pct, 2), "source": src, "points": len(pts), "span": span}


def stand_in(title: str, summary: str, sources: list[dict[str, Any]], category: str, facts: dict[str, Any] | None, now: datetime, key: str) -> Any:
    """A News Desk event that is never stored, so the Visual Editor can judge the story exactly as it judges the desk's own."""
    from app.models.newsdesk import NdEvent

    return NdEvent(key=key[:200], kind="news", title=title[:300], headline=title[:300], summary=summary or "", topic="", label="", evidence="",
                   category=category or "news", sources=[{"name": str(x.get("name") or ""), "url": str(x.get("url") or "")} for x in sources or []],
                   facts=dict(facts or {}), released_at=now, first_seen=now)


async def for_story(title: str, summary: str = "", sources: list[dict[str, Any]] | None = None, category: str = "news",
                    facts: dict[str, Any] | None = None, *, platform: str = "telegram", db: Any = None, now: datetime | None = None,
                    transport: Any = None, reader: Any = None, key: str = "lane", pin: dict[str, Any] | None = None,
                    move: tuple[str, bool | None, datetime | None, float] | None = None) -> LanePicture:
    """The picture for a story from any lane (module docstring). move: (instrument, up, end, hours) when the lane measured the move itself
    (a Terminal finding); else the words decide whether it is a move. pin: the owner's Terminal Regenerate choice (visual.PIN_KEY)."""
    from app.newsdesk import preview, visual

    now = now or datetime.now(timezone.utc)
    sources = list(sources or [])
    why: list[str] = []
    m = (move[0], move[1]) if move else move_of(title)
    if m is not None:
        end, hours = (move[2], move[3]) if move else (None, 24.0)
        got = chart(m[0], m[1], now, reader=reader, end=end, hours=hours)
        if got is not None:
            return LanePicture(got[0], "chart", got[1]["source"], "", f"a V4 chart of {m[0]}'s move", got[1])
        why.append(f"no V4 chart for {m[0]} (unreadable, too short, or the data ran the other way)")
    ev = stand_in(title, summary, sources, category, {**(facts or {}), **({visual.PIN_KEY: pin} if isinstance(pin, dict) else {})}, now, key)
    try:
        image, meta = await visual.for_event(ev, db=db, platform=platform, style="clean", now=now, transport=transport)
    except Exception as e:  # noqa: BLE001 - no picture is a hold, never a crash
        logger.info("lane pictures: picture step failed for %r (%s)", title[:80], type(e).__name__)
        image, meta = b"", {"why": f"the picture step failed ({type(e).__name__})"}
    finally:
        if db is not None and ev in db:
            db.expunge(ev)
    if image:
        return LanePicture(image, str(meta.get("kind") or "photo"), str(meta.get("credit_line") or meta.get("credit") or ""), "",
                           "the Visual Editor's licensed photograph", meta or {})
    why.append(str((meta or {}).get("why") or "no licensed photograph passed the Visual Editor"))
    # owner, 2026-12-04 (URGENT): "Article previews are NOT acceptable as images ... If a suitable, permitted standalone image is
    # unavailable, skip the story." On every platform the picture is uploaded or the story is held; an article's link preview never counts.
    why.append("no standalone picture to upload (article previews are not pictures)")
    return LanePicture(b"", "held", "", "", "; ".join(w for w in why if w)[:500], {"kind": "held"})


async def simulate(title: str, summary: str = "", sources: list[dict[str, Any]] | None = None, category: str = "news",
                   facts: dict[str, Any] | None = None, *, platform: str = "telegram", out_dir: str | None = None, **kw: Any) -> tuple[str, str, str, str]:
    """The same choice with nothing sent: (kind, credit, a PNG path or the preview URL ("" when held), why)."""
    pic = await for_story(title, summary, sources, category, facts, platform=platform, **kw)
    where = pic.preview
    if pic.image:
        d = Path(out_dir or tempfile.mkdtemp(prefix="lanepic-"))
        d.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^a-z0-9]+", "-", title.lower())[:50].strip("-") or "picture"
        p = d / f"{stem}-{pic.kind}.png"
        p.write_bytes(pic.image)
        where = str(p)
    return pic.kind, pic.credit, where, pic.why
