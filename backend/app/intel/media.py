"""Which picture a wire post gets, if any (owner, 2026-12-19: "a real-time financial newswire, not an AI-generated magazine ... an
intelligent media-selection system that chooses the appropriate visual for each event").

`plan` says what fits the event, in order; `choose` takes the first option that can really be supplied and records why every earlier one
was refused. Nothing is drawn or fetched here: the caller hands in what it has (`Offer`), so the choice is a pure, testable decision.

    move          one market moved            candles from the move's own market, else text
    market_wide   many markets moved          heatmap with logos, else candles of the leading market, else text
    liquidation   forced closures             a long/short bar chart, else text
    corporate     a company                   a photograph of it (its building, its sign, its chief), else its logo, else text
    official      a government, central bank  a photograph of the person named, else the institution, else the subject (a port for trade)
    notice        a listing, a schedule       text only

Rules no option can skip:
- market pictures come only from real market data, dense enough to read (MIN_CANDLES, MIN_TILES) and covering the event itself;
- a photograph must be real, licensed (the licence was read by app.newsdesk.photos, never assumed) and OF the subject; an AI picture is
  never offered for anything (AI_PROVIDERS): this desk shows documents, people and places;
- the same photograph is not used twice within photos.USED_DAYS;
- a story that says who did wrong (photos.is_sensitive) never carries a person;
- no picture is a normal answer. A weak picture is worse than none."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

TYPES = ("move", "market_wide", "liquidation", "corporate", "official", "notice")
KINDS = ("chart", "candles", "heatmap", "liquidations", "photo", "logo", "none")
MIN_POINTS = 4  # fewer is a sentence, not a chart
MIN_CANDLES, MAX_CANDLES = 20, 90  # fewer says nothing; more is mush on a phone
MIN_TILES = 12
MIN_BARS = 12
AI_PROVIDERS = ("ai", "flux", "generated", "zimage", "klein", "qwen")
INTERVALS = ((3 * 60, 5), (12 * 60, 15), (48 * 60, 60), (14 * 24 * 60, 240))  # (the move lasted up to, minutes per candle)


@dataclass(frozen=True)
class Event:
    type: str
    headline: str
    symbols: tuple[str, ...] = ()
    subjects: tuple[str, ...] = ()  # who or what the picture may show, best first: "Christine Lagarde", "European Central Bank"
    start: datetime | None = None  # the move's own window
    end: datetime | None = None


@dataclass(frozen=True)
class Offer:
    """One picture the caller can supply. `subject` is what it shows; `data` is what a market picture is drawn from."""

    kind: str
    subject: str = ""
    licence: str = ""  # a photograph's or logo's verified licence name ("" = not verified)
    provider: str = ""
    url: str = ""
    person: bool = False
    clear: bool = True  # the subject is recognisable at phone size (the vision check's or an editor's answer)
    data: dict[str, Any] = field(default_factory=dict)  # times: [datetime], count: int


@dataclass(frozen=True)
class Choice:
    kind: str
    offer: Offer | None
    why: str
    refused: tuple[str, ...] = ()


def interval_for(start: datetime, end: datetime) -> int:
    """Minutes per candle for a move of this length: short moves get short candles."""
    mins = max(1.0, (end - start).total_seconds() / 60)
    return next((m for top, m in INTERVALS if mins <= top), 1440)


def plan(ev: Event) -> tuple[str, ...]:
    if ev.type not in TYPES:
        raise ValueError(f"unknown event type {ev.type!r}")
    return {"move": ("candles",), "market_wide": ("heatmap", "candles"), "liquidation": ("liquidations",),
            "corporate": ("chart", "photo", "logo"), "official": ("chart", "photo"), "notice": ()}[ev.type]


def _norm(s: str) -> str:
    return " ".join(str(s or "").lower().replace("’", "'").split())


def _covers(ev: Event, times: list[datetime], minutes: int = 0) -> bool:
    """`minutes`: how long each bar lasts (its time is when it opened)."""
    if ev.start is None or ev.end is None:
        return True
    return bool(times) and min(times) <= ev.start and max(times) + timedelta(minutes=minutes) >= ev.end


def problem(ev: Event, o: Offer, used: frozenset[str]) -> str:
    """Why this offer can't illustrate this event, or ""."""
    if o.provider.lower() in AI_PROVIDERS:
        return "an AI picture is never news photography"
    if o.kind in ("photo", "logo"):
        if not o.licence:
            return "licence not verified"
        if _norm(o.subject) not in {_norm(s) for s in ev.subjects}:
            return f"shows {o.subject or 'an unnamed subject'}, which is not what the story is about"
        if not o.clear:
            return f"{o.subject} is not recognisable in it"
        if o.kind == "photo" and o.url in used:
            return "used recently"
        if o.person:
            from app.newsdesk import photos

            if photos.is_sensitive(ev.headline):
                return "a person in a story about wrongdoing"
        return ""
    times = list(o.data.get("times") or [])
    if o.kind == "candles":
        if ev.symbols and o.subject not in ev.symbols:
            return f"candles of {o.subject}, not of the market that moved"
        if not MIN_CANDLES <= len(times) <= MAX_CANDLES:
            return f"{len(times)} candles (needs {MIN_CANDLES} to {MAX_CANDLES})"
        return "" if _covers(ev, times, int(o.data.get("minutes") or 0)) else "the candles don't cover the move"
    if o.kind == "heatmap":
        got = int(o.data.get("count") or 0)
        return "" if got >= MIN_TILES else f"only {got} markets"
    if o.kind == "liquidations":
        if len(times) < MIN_BARS:
            return f"only {len(times)} bars"
        return "" if _covers(ev, times, int(o.data.get("minutes") or 0)) else "the bars don't cover the event"
    if o.kind == "chart":
        got = len(o.data.get("rows") or [])
        return "" if got >= MIN_POINTS else f"only {got} points"
    return f"unknown kind {o.kind!r}"


def choose(ev: Event, offers: Iterable[Offer], used: Iterable[str] = ()) -> Choice:
    """The picture for this event. Offers of one kind are tried in the order the event names its subjects."""
    offers, gone, refused = list(offers), frozenset(used), []
    want = plan(ev)
    if not want:
        return Choice("none", None, "a notice: the text is the news")
    rank = {_norm(s): i for i, s in enumerate(ev.subjects)}
    for kind in want:
        for o in sorted((o for o in offers if o.kind == kind), key=lambda o: rank.get(_norm(o.subject), len(rank))):
            why = problem(ev, o, gone)
            if not why:
                return Choice(kind, o, WHY[kind].format(subject=o.subject), tuple(refused))
            refused.append(f"{kind}: {why}")
    return Choice("none", None, "nothing suitable: text only beats a weak picture", tuple(refused))


WHY = {"chart": "the figures the story is about, against their own history", "candles": "one market moved: its own candles", "heatmap": "many markets moved together: the whole board",
       "liquidations": "forced closures: longs against shorts, minute by minute", "photo": "a licensed photograph of {subject}",
       "logo": "no suitable photograph of {subject}: its logo"}

__all__ = ["Choice", "Event", "INTERVALS", "KINDS", "Offer", "TYPES", "choose", "interval_for", "plan", "problem"]
