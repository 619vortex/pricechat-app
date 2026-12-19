"""The AI editor (owner, 2026-11-29: "Make AI the editorial decision-maker, with deterministic verification and safety rules ... Start in
shadow mode and validate before granting AI publishing authority. Target 70% relevant coverage and under 5 minutes from independent
confirmation to publication").

Division of labour
- EDITORIAL (the model): is this story worth a Price Chat post, how urgent, which beat, why, the angle. One decision per story, made
  again when the story develops (a new source, independent confirmation). Model: the owner's PC worker (qwen via the intel queue, job
  kind "editor.decide"), Claude Haiku when the PC can't answer (same key and daily cap as the intel engine, plus EDITOR_CLOUD_DAY_USD).
- VERIFICATION AND SAFETY (deterministic, floor()): independent confirmation (an official source, or two independent reporting
  organisations: trending.sensitive.independent), no hedge/rumour wording (intel.classes.hedge_words), approval-only sensitive subjects
  (trending.sensitive), never the same event twice (rank.related within DUP_WINDOW), the emergency stop, a hard daily ceiling and a minimum
  gap. The floor never decides that a story is interesting, only whether it may go out yet.

The editor DECIDES before confirmation; the floor releases at confirmation. So "independent confirmation -> publication" is the floor's
latency plus one tick, which is how the 5-minute target is met.

What the model sees (pack()): the story and its sources with times and tiers, whether it is confirmed, how old it is, whether Watcher.Guru
or another benchmark desk already posted it (and when), the linked market's move since the story appeared (the market lane's own price
memory), our last posts (novelty), today's count, the lessons from its own record and the most similar past decisions with their outcomes.

Learning (label(), lessons()): every decision is labelled after LABEL_AFTER hours from what happened: did Watcher.Guru (or two benchmark
desks) carry it, did the linked market react beyond its own 1-hour line, the owner's verdict (which always wins), a correction. Mistakes
become lessons in the prompt and examples for similar stories. Nothing else changes by itself.

SHADOW ONLY (settings.terminal_editor: off | shadow). In shadow it records what it WOULD publish and when; News Desk and Trending publish
exactly as before. Publishing authority is a separate, later change, granted on the record shown in Terminal > Settings > AI Editor.

2026-11-30 (owner: "Continue building the AI Editor"):
- Primary intelligence (app/terminal/signals.py): SEC 8-K filings, exchange announcements and listings, market moves, anomalies, records
  and cross-asset patterns become stories of their own (lanes filing / exchange / market / anomaly / record / cross), confirmed by the
  primary source or our two price readings; a filing or exchange notice that matches an open news story confirms it as an official source.
  Every story's prompt carries the cross-asset board (the biggest moves against their own lines); a market story carries the news about it.
- Availability: while no model can answer (the PC asleep, no cloud key), stories wait for the PC (bulk) instead of being dropped, and a
  story that got no answer is asked again once a model is back. Availability is measured and shown.
- Memory (app/terminal/edmemory.py): semantic matching on the PC's embeddings, lessons with confidence and measured effect.
- Original intelligence: a story we would have released before any benchmark desk posted it, and that mattered, is "first"; one no desk
  carried at all and that mattered (market reaction or the owner) is "exclusive". Both are rewarded in lessons and examples.
- Accuracy: every released story is drafted and claim-checked by the publishing pipeline (app/terminal/edpublish.py, switch off); a later
  source that denies or corrects it, or the owner's "inaccurate", counts against factual accuracy.
- Publishing pipeline behind TERMINAL_EDITOR_PUBLISH (off | telegram), refused for the first 7 days of shadow. Never X.
"""

from __future__ import annotations

import logging
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.benchmark import EdDecision, TbPost

logger = logging.getLogger(__name__)

KIND = "editor.decide"
PROMPT_VERSION = "ed2"
SETTINGS_KEY = "terminal.editor"
CLUSTER_WINDOW = timedelta(hours=12)  # a new feed item joins a story first seen within this window
DECIDE_PER_TICK = 25
EXPIRE = timedelta(hours=24)
LABEL_AFTER = timedelta(hours=6)  # outcomes are judged from 6 h (a market reaction, a desk) and final at 24 h
LABEL_FINAL = timedelta(hours=24)
DUP_WINDOW = timedelta(hours=24)
DAILY_CEILING = 40  # a safety ceiling, not an editorial target
MIN_GAP = timedelta(minutes=3)
EDITOR_CLOUD_DAY_USD = 1.0  # Claude spend by the editor per UTC day; above it decisions wait for the PC (bulk)
LESSONS_MAX = 6
EXAMPLES = 4
DECISIONS = ("publish", "watch", "skip")
BEATS = ("crypto", "markets", "macro", "commodities", "regulation", "geopolitics", "company", "tech", "other")
BENCH_DESK = "benchmark"
PRIMARY_LANES = ("filing", "exchange", "market", "anomaly", "record", "cross")
MARKET_LANES = ("market", "anomaly", "record", "cross")
# Stale stories (owner, 2026-11-30: "Ensure stale stories recovered after outages cannot become breaking news"): a story is breaking only
# within BREAKING_MAX_AGE of the first report, whatever the model says or when it was decided or confirmed; a story older than STALE_AFTER
# is never released unless it is still developing (a new source within STALE_FRESH_SOURCE).
BREAKING_MAX_AGE = timedelta(minutes=30)
STALE_AFTER = timedelta(hours=3)
STALE_FRESH_SOURCE = timedelta(hours=1)
RETRY_AFTER = timedelta(minutes=5)  # a story no model answered is asked again this long after, once a model is available
RETRIES = 12  # with back-off (5, 10, 20, 40, then every 80 min) until the story expires at 24 h: nothing is dropped while it can still be decided
DENIAL = re.compile(r"\b(denies|denied|deny|refutes?|false report|fake|not true|retracts?|retracted|correction|debunk(ed|s)?|walks? back|"
                    r"no plans? to|clarif(y|ies|ied) that)\b", re.I)

SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "required": ["decision", "urgency", "priority", "beat", "why", "angle", "confidence"],
    "properties": {
        "decision": {"type": "string", "enum": list(DECISIONS)},
        "urgency": {"type": "string", "enum": ["breaking", "normal"]},
        "priority": {"type": "integer", "minimum": 0, "maximum": 100},
        "beat": {"type": "string", "enum": list(BEATS)},
        "why": {"type": "string", "maxLength": 300},
        "angle": {"type": "string", "maxLength": 160},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
}

SYSTEM = """You are the editor of Price Chat Terminal, a fast financial news desk on Telegram and X for traders and crypto investors.
Your job: decide whether ONE story deserves a Price Chat post, and how urgently.

Publish what our readers would want to know now: market-moving events, big price levels and moves, crypto and company actions with
money attached, regulation and court decisions, central banks and macro data, outages and hacks, geopolitics with a market consequence,
records and firsts. Skip: opinion, previews, explainers, round-ups, minor follow-ups to something we already posted, celebrity or politics
with no market link, and anything our readers already got from us.

Speed matters: when a story is worth posting, mark it "publish" now even if it is not yet confirmed. A separate checker verifies every
story and only releases it after independent confirmation; you never need to verify facts and you must not add facts.
Use "watch" for a story that is not worth a post yet but could become one if it develops.
urgency "breaking" = post the moment it is confirmed; "normal" = can wait a few minutes for spacing.
Watcher.Guru and the other benchmark desks posting a story is evidence that readers care about it, not a reason to copy them.
Some stories come straight from primary sources: an SEC filing, an exchange's own announcement or listing, or our own market data (a move
past the asset's usual range, an anomaly, a price record, several markets moving together). These are already confirmed. Original
stories that no other desk has yet are valuable when they matter to traders; routine filings, minor listings and small moves are not.
Use the market board to judge whether a story is moving markets right now.
Reply with JSON only."""


# ------------------------------------------------------------------ settings and state

def mode(settings: Any) -> str:
    return str(getattr(settings, "terminal_editor", "off") or "off")


def _utc(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def _state(db: Session, now: datetime) -> tuple[Any, dict[str, Any]]:
    from app.models.exchange import ExSetting

    st = db.get(ExSetting, SETTINGS_KEY)
    if st is None:
        st = ExSetting(key=SETTINGS_KEY, value={}, updated_at=now)
        db.add(st)
        db.flush()
    return st, dict(st.value or {})


def _save(st: Any, state: dict[str, Any], now: datetime) -> None:
    st.value, st.updated_at = state, now


# ------------------------------------------------------------------ stories (clusters of feed items)

def _excluded(title: str) -> str:
    """Format filters only (not editorial): an explainer, a round-up or a non-news page never becomes a story."""
    from app.newsdesk import checks, quality

    t = title or ""
    if checks.is_explainer(t):
        return "explainer"
    if quality.is_roundup(t):
        return "round-up"
    return ""  # hedged / "reportedly" stories still reach the editor: the floor holds them (checks.NOT_NEWS would drop them unseen)


def families(sources: list[dict[str, Any]]) -> list[str]:
    """Independent reporting organisations among a story's sources (benchmark desks are never a source)."""
    from app.trending import sensitive

    names = [str(s.get("name") or "") for s in sources if s.get("kind") != BENCH_DESK]
    return [n for n in sensitive.independent(names) if n.strip()]


def confirmation(sources: list[dict[str, Any]]) -> tuple[bool, str | None, str]:
    """(confirmed, when, how): an official source, or a second independent organisation. `when` is the time of the source that did it."""
    seen: list[str] = []
    for s in sorted((s for s in sources if s.get("kind") != BENCH_DESK), key=lambda s: str(s.get("at") or "")):
        if int(s.get("tier", 2)) == 0:
            return True, s.get("at"), f"official: {s.get('name')}"
        seen.append(str(s.get("name") or ""))
        fam = families([{"name": n} for n in seen])
        if len(fam) >= 2:
            return True, s.get("at"), f"two organisations: {', '.join(fam[:3])}"
    return False, None, ""


def _member(story: Any) -> dict[str, Any]:
    return {"name": story.source, "tier": int(story.tier), "at": _utc(story.created_at).isoformat(), "title": story.title[:200],  # type: ignore[union-attr]
            "link": story.link, "id": int(story.id)}


def cluster(db: Session, now: datetime, state: dict[str, Any]) -> dict[str, int]:
    """New feed items join an open story or start one. A story that gains a source is decided again; one that becomes confirmed is
    released (if the editor said publish) at that moment."""
    from app.models.newsdesk import NdStory
    from app.terminal import benchmark as bench

    cursor = int(state.get("story_cursor") or 0)
    if not cursor:  # first run: start from the last hour, never the whole archive
        first = db.scalar(select(NdStory.id).where(NdStory.created_at >= now - timedelta(hours=1)).order_by(NdStory.id).limit(1))
        cursor = (first or (db.scalar(select(NdStory.id).order_by(NdStory.id.desc()).limit(1)) or 0) + 1) - 1
    rows = list(db.scalars(select(NdStory).where(NdStory.id > cursor).order_by(NdStory.id).limit(400)))
    open_ = list(db.scalars(select(EdDecision).where(EdDecision.first_seen >= now - CLUSTER_WINDOW)))
    idx = bench.Index([{"at": _utc(d.first_seen), "titles": [d.title, *[m.get("title", "") for m in (d.sources or [])[:6]]], "ref": d} for d in open_])
    counts: Counter[str] = Counter()
    for s in rows:
        cursor = max(cursor, int(s.id))
        if _excluded(s.title):
            counts["excluded"] += 1
            continue
        at = _utc(s.created_at) or now
        hits = idx.matches(s.title, at - CLUSTER_WINDOW, at + timedelta(minutes=5))
        if hits:
            d = hits[-1]["ref"]
            if any(m.get("link") == s.link for m in d.sources or []):
                continue
            add_source(d, _member(s), now)
            counts["joined"] += 1
            continue
        d = EdDecision(key=f"story:{s.id}", lane="news", title=s.title[:300], summary=(s.summary or "")[:600], first_seen=at, sources=[_member(s)],
                       status="new", version=0, facts={}, outcome={})
        _confirm(d, now)
        db.add(d)
        db.flush()
        idx.items.append({"at": at, "titles": [d.title], "ref": d})
        for tok in bench._tokens(d.title):
            idx.by[tok].append(len(idx.items) - 1)
        idx.names.append(set())
        counts["new"] += 1
    state["story_cursor"] = cursor
    counts.update(leads(db, now))
    counts.update(from_signals(db, now, state))
    return dict(counts)


def from_signals(db: Session, now: datetime, state: dict[str, Any]) -> dict[str, int]:
    """New primary signals (app/terminal/signals.py) become stories, or confirm an open news story they match (filings, exchange notices).
    Market signals are always stories of their own: a price move is not "the same story" as a headline by wording."""
    from app.models.benchmark import EdSignal
    from app.terminal import benchmark as bench

    if "signal_cursor" not in state:  # first run only: skip history older than 6 h, read everything newer
        state["signal_cursor"] = int(db.scalar(select(EdSignal.id).where(EdSignal.at < now - timedelta(hours=6)).order_by(EdSignal.id.desc()).limit(1)) or 0)
    cur = int(state.get("signal_cursor") or 0)
    sigs = list(db.scalars(select(EdSignal).where(EdSignal.id > cur).order_by(EdSignal.id).limit(200)))
    if not sigs:
        state["signal_cursor"] = cur
        return {}
    open_ = list(db.scalars(select(EdDecision).where(EdDecision.first_seen >= now - CLUSTER_WINDOW, EdDecision.lane.in_(("news", "lead")))))
    idx = bench.Index([{"at": _utc(d.first_seen), "titles": [d.title, *[m.get("title", "") for m in (d.sources or [])[:6]]], "ref": d} for d in open_])
    c: Counter[str] = Counter()
    for sg in sigs:
        cur = max(cur, int(sg.id))
        at = _utc(sg.at) or now
        member = {"name": sg.source, "tier": 0, "kind": "primary", "at": at.isoformat(), "title": sg.title[:200], "link": sg.url, "signal": int(sg.id)}
        if sg.kind in ("filing", "exchange"):
            hits = idx.matches(sg.title, at - CLUSTER_WINDOW, at + timedelta(minutes=30))
            if hits:
                d = hits[-1]["ref"]
                add_source(d, member, now)
                sg.decision_id = d.id
                c["confirmed_by_signal"] += 1
                continue
        d = EdDecision(key=f"signal:{sg.id}", lane=sg.kind[:10], title=sg.title[:300], summary=str((sg.facts or {}).get("statement") or "")[:600],
                       first_seen=at, sources=[member], status="new", version=0, facts={"signal": int(sg.id), "signal_facts": sg.facts or {}}, outcome={})
        _confirm(d, now)
        db.add(d)
        db.flush()
        sg.decision_id = d.id
        c[f"signal_{sg.kind}"] += 1
    state["signal_cursor"] = cur
    db.flush()
    return dict(c)


def add_source(d: EdDecision, member: dict[str, Any], now: datetime) -> None:
    was = d.confirmed_at is not None
    d.sources = [*(d.sources or []), member][:30]
    _confirm(d, now)
    if d.status in ("decided", "no_ai") and (not was and d.confirmed_at is not None or d.decision == "watch"):
        d.status = "redecide"  # it developed: confirmation, or a watched story with a new source


def _confirm(d: EdDecision, now: datetime) -> None:
    if d.lane in MARKET_LANES and d.confirmed_at is None:  # our own price data, two readings: confirmed when measured
        d.confirmed_at = _utc(d.first_seen) or now
        d.facts = {**(d.facts or {}), "confirmed_by": "market data: two Hyperliquid readings"}
    ok, when, how = confirmation(d.sources or [])
    if ok and d.confirmed_at is None:
        d.confirmed_at = _utc(datetime.fromisoformat(str(when))) if when else now
        d.facts = {**(d.facts or {}), "confirmed_by": how}
    d.facts = {**(d.facts or {}), "families": families(d.sources or [])[:8], "official": any(int(m.get("tier", 2)) == 0 for m in d.sources or [])}


def leads(db: Session, now: datetime) -> dict[str, int]:
    """A Watcher.Guru (primary benchmark) post in our subjects that matches none of our stories becomes a story of its own: the editor
    decides whether to chase it; the floor holds it until our own sources confirm it."""
    from app.terminal import benchmark as bench

    if not bench.reads_on():  # paused (Telegram's terms): no Telegram-derived leads, however recent the stored posts
        return {}
    posts = list(db.scalars(select(TbPost).where(TbPost.source == "WatcherGuru", TbPost.posted_at >= now - timedelta(hours=2),
                                                 TbPost.outcome.in_(("pending", "not_seen")))))
    if not posts:
        return {}
    have = {d.key for d in db.scalars(select(EdDecision).where(EdDecision.key.in_([f"lead:{p.source}:{p.message_id}" for p in posts])))}
    open_ = list(db.scalars(select(EdDecision).where(EdDecision.first_seen >= now - CLUSTER_WINDOW)))
    idx = bench.Index([{"at": _utc(d.first_seen), "titles": [d.title], "ref": d} for d in open_])
    n = 0
    for p in posts:
        key = f"lead:{p.source}:{p.message_id}"
        at = _utc(p.posted_at) or now
        if key in have or not bench.in_scope(p.headline, (p.features or {}).get("subject"))[0]:
            continue
        if idx.matches(p.headline, at - CLUSTER_WINDOW, at + timedelta(hours=1)):
            continue
        db.add(EdDecision(key=key, lane="lead", title=p.headline[:300], summary="", first_seen=at, status="new", version=0, facts={"lead": p.source},
                          sources=[{"name": bench.COMPETITORS.get(p.source, {}).get("name", p.source), "kind": BENCH_DESK, "tier": 3, "at": at.isoformat(),
                                    "title": p.headline[:200], "link": f"https://t.me/{p.source}/{p.message_id}"}], outcome={}))
        n += 1
    db.flush()
    return {"leads": n}


# ------------------------------------------------------------------ what the model sees

ASSETS: list[tuple[str, re.Pattern[str]]] = [
    ("BTC", re.compile(r"\b(bitcoin|btc)\b", re.I)), ("ETH", re.compile(r"\b(ether(eum)?|eth)\b", re.I)), ("SOL", re.compile(r"\b(solana|sol)\b", re.I)),
    ("XRP", re.compile(r"\bxrp\b", re.I)), ("GOLD", re.compile(r"\bgold\b", re.I)), ("SILVER", re.compile(r"\bsilver\b", re.I)),
    ("BRENT", re.compile(r"\b(oil|crude|brent|opec|hormuz)\b", re.I)), ("NATGAS", re.compile(r"\bnatural gas\b", re.I)),
    ("NVDA", re.compile(r"\bnvidia\b|\$nvda\b", re.I)), ("TSLA", re.compile(r"\btesla\b|\$tsla\b", re.I)), ("AAPL", re.compile(r"\bapple\b", re.I)),
    ("MSFT", re.compile(r"\bmicrosoft\b", re.I)), ("META", re.compile(r"\bmeta\b", re.I)), ("AMZN", re.compile(r"\bamazon\b", re.I)),
    ("COIN", re.compile(r"\bcoinbase\b", re.I)), ("MSTR", re.compile(r"\b(strategy|microstrategy|saylor)\b", re.I)),
    ("SPX", re.compile(r"\b(s&p|stocks?|wall street|nasdaq|dow|equities)\b", re.I)), ("USDJPY", re.compile(r"\b(yen|boj|bank of japan)\b", re.I)),
    ("EURUSD", re.compile(r"\b(euro|ecb)\b", re.I)),
]


def asset_of(text: str) -> str | None:
    for key, rx in ASSETS:
        if rx.search(text or ""):
            return key
    return None


def market_move(db: Session, asset: str | None, since: datetime, until: datetime) -> dict[str, Any] | None:
    """The linked market's move between two times from the market lane's own price memory (Hyperliquid oracle readings, no extra reads),
    and whether it passed the market's 1-hour line (or the class floor)."""
    if not asset:
        return None
    from app.newsdesk import marketlane

    row = marketlane.state_row(db)
    state = row.state or {}
    a, b = marketlane.from_history(state, asset, since, timedelta(minutes=15)), marketlane.from_history(state, asset, until, timedelta(minutes=15))
    if not a or not b:
        return None
    pct = round(100.0 * (b - a) / a, 2)
    inst = marketlane.INSTRUMENTS.get(asset)
    line = (((state.get("cal") or {}).get(asset) or {}).get("lines") or {}).get("1h")  # the lane's own calibrated 1-hour line
    floor = float(line or (inst.floors.get("h1") or inst.floors.get("day") or 1.0) if inst else 1.0)
    return {"asset": asset, "name": inst.name if inst else asset, "pct": pct, "line": round(floor, 2), "reacted": abs(pct) >= floor}


def benchmark_hits(db: Session, title: str, at: datetime) -> list[dict[str, Any]]:
    """Who else carried this story, minutes from `at`. Reads on: the benchmark desks' Telegram posts. Paused (TELEGRAM_PREVIEW_READS=off):
    never Telegram data; the independent-outlet reference instead (app/terminal/reference: two or more owners carried it, from our feeds)."""
    from app.terminal import benchmark as bench

    if not bench.reads_on():  # paused: no Telegram-derived data in the model's prompts or lessons
        from app.terminal import reference

        return reference.hits(db, title, at)
    rows = list(db.scalars(select(TbPost).where(TbPost.posted_at >= at - timedelta(hours=12), TbPost.posted_at <= at + timedelta(hours=12))))
    idx = bench.Index([{"at": _utc(r.posted_at), "titles": [r.headline], "ref": r} for r in rows])
    out = []
    for h in idx.matches(title, at - timedelta(hours=12), at + timedelta(hours=12)):
        r = h["ref"]
        out.append({"desk": bench.COMPETITORS.get(r.source, {}).get("name", r.source), "source": r.source, "at": _utc(r.posted_at).isoformat(),  # type: ignore[union-attr]
                    "min": round(((_utc(r.posted_at) or at) - at).total_seconds() / 60)})
    return out


def _bench_on() -> bool:
    from app.terminal import benchmark as bench

    return bench.reads_on()


def _words(t: str) -> set[str]:
    from app.newsdesk import checks

    return checks.tokens(t)


def examples(db: Session, d: EdDecision, k: int = EXAMPLES) -> list[dict[str, Any]]:
    """The most similar judged past decisions (semantic when both have embeddings, else lexical): app/terminal/edmemory.similar."""
    from app.terminal import edmemory

    return edmemory.similar(db, d, k)


def examples_v1(db: Session, d: EdDecision, k: int = EXAMPLES) -> list[dict[str, Any]]:
    """ed1's word-overlap memory (kept for comparison)."""
    past = list(db.scalars(select(EdDecision).where(EdDecision.label.isnot(None), EdDecision.id != (d.id or 0))
                           .order_by(EdDecision.id.desc()).limit(600)))
    mine = _words(d.title)
    if not mine:
        return []
    scored = []
    for p in past:
        w = _words(p.title)
        j = len(mine & w) / len(mine | w) if w else 0.0
        if j >= 0.15:
            scored.append((j + (0.2 if not p.correct else 0.0), p))
    scored.sort(key=lambda x: -x[0])
    return [{"title": p.title[:140], "decided": p.decision, "outcome": (p.outcome or {}).get("summary", ""), "right": bool(p.correct)} for _, p in scored[:k]]


def pack(db: Session, d: EdDecision, now: datetime, state: dict[str, Any]) -> dict[str, Any]:
    from app.terminal import benchmark as bench

    first = _utc(d.first_seen) or now
    since = now - timedelta(hours=12)
    ours = sorted(bench.published(db, since, now), key=lambda o: o["at"], reverse=True)
    move = market_move(db, asset_of(f"{d.title} {d.summary}"), first, now)
    from app.terminal import edmemory

    lessons_now = edmemory.for_prompt(db, d)
    return {
        "story": {"title": d.title, "summary": (d.summary or "")[:400], "lane": d.lane, "age_min": round((now - first).total_seconds() / 60)},
        "board": market_board(db, now),
        "related": related_news(db, d, now) if d.lane in MARKET_LANES else [],
        "primary": _primary(d),
        "lesson_ids": [lz.id for lz in lessons_now],
        "lessons_v2": [{"text": lz.text, "confidence": lz.confidence, "kind": lz.kind} for lz in lessons_now],
        "sources": [{"name": m.get("name"), "official": int(m.get("tier", 2)) == 0, "min_after_first": round(((_utc(datetime.fromisoformat(m["at"])) or first) - first).total_seconds() / 60)}
                    for m in (d.sources or [])[:8] if m.get("at")],
        "confirmed": d.confirmed_at is not None, "confirmed_by": (d.facts or {}).get("confirmed_by", ""),
        "benchmark": benchmark_hits(db, d.title, first)[:4], "benchmark_on": _bench_on(),
        "market": move,
        "our_recent": [o["titles"][0][:120] for o in ours[:10]],
        "today": {"would_publish": int((state.get("today") or {}).get(now.date().isoformat(), 0))},
        "lessons": [] if lessons_now else [x["text"] for x in (state.get("lessons") or [])][:LESSONS_MAX],
        "examples": examples(db, d),
    }


def market_board(db: Session, now: datetime, k: int = 8) -> list[dict[str, Any]]:
    """The cross-asset board from the signals job (the market lane's readings): the biggest moves against their own lines."""
    from app.models.exchange import ExSetting
    from app.terminal import signals

    st = db.get(ExSetting, signals.STATE_KEY)
    v = (st.value or {}) if st else {}
    if not v.get("board_at") or now - datetime.fromisoformat(v["board_at"]) > timedelta(minutes=20):
        return []
    out = []
    for r in (v.get("board") or [])[:k]:
        bits = [f"{w} {r[w]['pct']:+.2f}% ({r[w]['ratio']:.1f}x its line)" for w in ("1h", "24h") if r.get(w)]
        if bits:
            out.append({"asset": r["asset"], "name": r["name"], "text": f"{r['name']}: " + ", ".join(bits)})
    return out


def related_news(db: Session, d: EdDecision, now: datetime, k: int = 4) -> list[str]:
    """For a market story: the news about that asset in the last 2 hours (feed items), so the editor sees the why behind the move."""
    from app.models.newsdesk import NdStory

    f = (d.facts or {}).get("signal_facts") or {}
    names = [str(f.get("name") or ""), str(f.get("asset") or "")] + [str(a.get("asset")) for a in (f.get("assets") or [])[:4]]
    rx = [r for key, r in ASSETS if key in names] or [re.compile(rf"\b{re.escape(n)}\b", re.I) for n in names if len(n) >= 3]
    if not rx:
        return []
    out = []
    for s in db.scalars(select(NdStory).where(NdStory.created_at >= now - timedelta(hours=2)).order_by(NdStory.id.desc()).limit(300)):
        if any(r.search(s.title or "") for r in rx):
            out.append(f"{s.title[:140]} ({s.source})")
            if len(out) >= k:
                break
    return out


def _primary(d: EdDecision) -> str:
    f = (d.facts or {}).get("signal_facts") or {}
    if not f:
        return ""
    if d.lane == "filing":
        return (f"SEC filing {f.get('form')} by {f.get('company')}: " + "; ".join(f"Item {k}: {v}" for k, v in sorted((f.get("items") or {}).items())))[:300]
    if d.lane == "exchange":
        return f"{f.get('exchange')}'s own {f.get('type', 'announcement')} notice" + (f" ({f.get('detected')})" if f.get("detected") else "")
    if d.lane in ("market", "anomaly"):
        extra = []
        if f.get("isolated"):
            extra.append("its asset class is flat")
        if f.get("extreme"):
            extra.append("extreme for this market")
        return (f"{f.get('name')} {float(f.get('pct') or 0):+.2f}% over {f.get('window')} = {f.get('ratio')}x its usual line ({f.get('line')}%)"
                + (f"; {', '.join(extra)}" if extra else ""))
    if d.lane == "record":
        return str(f.get("statement") or "")[:300]
    if d.lane == "cross":
        return f"{f.get('pattern')}: " + ", ".join(f"{a.get('asset')} {float(a.get('pct') or 0):+.2f}%" for a in (f.get("assets") or [])[:6])
    return ""


def prompt(p: dict[str, Any]) -> str:
    s = p["story"]
    lines = [f"STORY ({s['lane']}, first seen {s['age_min']} min ago): {s['title']}"]
    if s["summary"]:
        lines.append(f"Summary: {s['summary']}")
    lines.append("Sources: " + ("; ".join(f"{x['name']}{' (official)' if x['official'] else ''} +{x['min_after_first']}m" for x in p["sources"]) or "none of ours yet"))
    lines.append(f"Independently confirmed: {'yes, ' + p['confirmed_by'] if p['confirmed'] else 'not yet'}")
    outlets = [b for b in p["benchmark"] if b.get("source") == "outlets"]
    desks = [b for b in p["benchmark"] if b.get("source") != "outlets"]
    if outlets:  # from our own news feeds, not Telegram
        b = outlets[0]
        when = datetime.fromisoformat(b["at"])
        lines.append(f"Independent outlets: carried by {b['outlets']} independent outlets ({', '.join(b['names'][:4])}), first at {when:%H:%M} UTC, "
                     f"{abs(b['min'])} min {'after' if b['min'] >= 0 else 'before'} we first saw it")
    if desks:
        lines.append("Benchmark desks: " + "; ".join(f"{b['desk']} posted it {abs(b['min'])} min {'after' if b['min'] >= 0 else 'before'} we first saw it" for b in desks))
    elif not outlets and p.get("benchmark_on", True):
        lines.append("Benchmark desks: none has posted it")
    if p.get("primary"):
        lines.append(f"Primary source: {p['primary']}")
    m = p.get("market")
    if m:
        lines.append(f"Market: {m['name']} {m['pct']:+.2f}% since the story appeared (its 1-hour line is {m['line']}%)")
    if p.get("related"):
        lines.append("News about this market in the last 2 hours: " + " | ".join(p["related"]))
    if p.get("board"):
        lines.append("Market board now (biggest moves against their usual range): " + "; ".join(b["text"] for b in p["board"]))
    if s["age_min"] > BREAKING_MAX_AGE.total_seconds() / 60:
        lines.append(f"This story is {s['age_min']} min old: it can't be breaking now (urgency must be normal); judge whether it is still news.")
    lines.append(f"Posts we would have made today so far: {p['today']['would_publish']}")
    if p["our_recent"]:
        lines.append("Our last posts (avoid repeating): " + " | ".join(p["our_recent"]))
    if p.get("lessons_v2"):
        lines.append("Lessons from your own record (confidence from the evidence, 0-1):\n- " + "\n- ".join(
            f"{x['text']} (confidence {x['confidence']:.2f})" for x in p["lessons_v2"]))
    elif p["lessons"]:
        lines.append("Lessons from your own record:\n- " + "\n- ".join(p["lessons"]))
    if p["examples"]:
        lines.append("Similar past decisions:\n- " + "\n- ".join(
            f"\"{e['title']}\"" + (f" ({round(100 * e['similarity'])}% similar)" if e.get("similarity") is not None else "")
            + f": you said {e['decided']}; outcome: {e['outcome'] or 'unknown'} ({'right' if e['right'] else 'MISTAKE'})"
            + (" [we had it first]" if e.get("original") else "") for e in p["examples"]))
    lines.append("Decide. JSON only.")
    return "\n".join(lines)


def validate(out: Any) -> dict[str, Any]:
    """The cleaned decision, or ValueError (never trusts the model or the PC)."""
    if not isinstance(out, dict):
        raise ValueError("decision is not an object")
    dec = str(out.get("decision") or "").lower()
    if dec not in DECISIONS:
        raise ValueError("decision must be publish, watch or skip")
    beat = str(out.get("beat") or "other").lower()
    try:
        prio = max(0, min(100, int(out.get("priority") or 0)))
        conf = max(0.0, min(1.0, float(out.get("confidence") or 0)))
    except (TypeError, ValueError) as e:
        raise ValueError("priority / confidence must be numbers") from e
    return {"decision": dec, "urgency": "breaking" if str(out.get("urgency")) == "breaking" else "normal", "priority": prio,
            "beat": beat if beat in BEATS else "other", "why": str(out.get("why") or "")[:300], "angle": str(out.get("angle") or "")[:160],
            "confidence": round(conf, 2)}


# ------------------------------------------------------------------ the floor: verification and safety only

def floor(db: Session, d: EdDecision, now: datetime, settings: Any, state: dict[str, Any]) -> tuple[str, str]:
    """(verdict, reason). verdict: release | wait | block. Only facts, safety and duplicates: never whether a story is interesting."""
    from app.intel import classes
    from app.terminal import benchmark as bench
    from app.trending import sensitive

    text = f"{d.title} {d.summary or ''}"
    hedge = classes.hedge_words(d.title)
    if hedge:
        return "block", f"hedged or rumour wording ({hedge}): never automatic"
    sens = sensitive.classify(text)
    if sens and sens.get("tier") == "approval":
        return "block", f"sensitive subject ({sens.get('label')}): owner approval only"
    for o in bench.published(db, now - DUP_WINDOW, now):
        if any(bench.same(d.title, t) for t in o["titles"][:2]):
            return "block", f"already published ({o['where']} {o['at']:%H:%M} UTC)"
    if d.confirmed_at is None:
        return "wait", "waiting for independent confirmation (an official source or a second organisation)"
    first = _utc(d.first_seen) or now
    if now - first > STALE_AFTER:
        latest = max((datetime.fromisoformat(str(m["at"])) for m in (d.sources or []) if m.get("at")), default=first)
        if now - _utc(latest) > STALE_FRESH_SOURCE:  # type: ignore[operator]
            return "block", f"stale: first seen {int((now - first).total_seconds() // 3600)} h ago and no new source in the last hour"
    day = now.date().isoformat()
    if int((state.get("today") or {}).get(day, 0)) >= DAILY_CEILING:
        return "wait", f"daily safety ceiling ({DAILY_CEILING}) reached"
    last = state.get("last_release")
    if last and now - datetime.fromisoformat(last) < MIN_GAP:
        return "wait", f"minimum gap ({int(MIN_GAP.total_seconds() // 60)} min)"
    try:
        from app.newsdesk import engine as desk

        if desk.emergency_stop(db):
            return "wait", "emergency stop is on"
    except Exception:  # noqa: BLE001 - the stop check failing never releases anything by itself
        return "wait", "emergency stop could not be read"
    return "release", "confirmed and safe"


def apply(db: Session, d: EdDecision, out: dict[str, Any], now: datetime, settings: Any, state: dict[str, Any]) -> None:
    d.decision, d.urgency, d.priority, d.beat = out["decision"], out["urgency"], out["priority"], out["beat"]
    d.why, d.angle, d.confidence = out["why"], out["angle"], out["confidence"]
    d.decided_at, d.status = now, "decided"
    _no_late_breaking(d, now)
    release(db, d, now, settings, state)


def _no_late_breaking(d: EdDecision, now: datetime) -> None:
    """Breaking only within BREAKING_MAX_AGE of the first report (a story recovered after an outage, or confirmed late, is normal)."""
    first = _utc(d.first_seen) or now
    if d.urgency == "breaking" and now - first > BREAKING_MAX_AGE:
        d.urgency = "normal"
        d.facts = {**(d.facts or {}), "breaking_refused": f"first seen {int((now - first).total_seconds() // 60)} min before"}


def release(db: Session, d: EdDecision, now: datetime, settings: Any, state: dict[str, Any]) -> None:
    """Shadow: the moment the editor's "publish" would have gone out (or why it is held). Live publishing is not wired."""
    if d.decision != "publish" or d.would_publish_at is not None:
        if d.decision != "publish":
            d.floor, d.floor_reason = None, None
        return
    verdict, reason = floor(db, d, now, settings, state)
    d.floor, d.floor_reason = verdict, reason[:300]
    if verdict == "release":
        _no_late_breaking(d, now)
        d.would_publish_at = now
        day = now.date().isoformat()
        today = dict(state.get("today") or {})
        today[day] = int(today.get(day, 0)) + 1
        state["today"] = {k: v for k, v in today.items() if k >= (now - timedelta(days=3)).date().isoformat()}
        state["last_release"] = now.isoformat()
        from app.terminal import edpublish

        try:
            edpublish.prepare(db, d, now, settings, state)  # the exact post it would send, claim-checked (shadow: never sent)
        except Exception as e:  # noqa: BLE001 - a drafting problem never undoes a release record
            d.facts = {**(d.facts or {}), "pipeline": {"status": "held", "holds": [f"draft failed: {type(e).__name__}"], "at": now.isoformat()}}


# ------------------------------------------------------------------ the queue

def _cloud_spent_today(db: Session, now: datetime) -> float:
    from app.models.intel import IntelJob

    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    total = 0.0
    for r in db.scalars(select(IntelJob).where(IntelJob.kind == KIND, IntelJob.result_by == "cloud", IntelJob.finished_at >= start)):
        total += float((r.result or {}).get("cost_usd") or 0)
    return total


def cloud_ok(settings: Any) -> bool:
    """Can Railway answer an editor job itself? (the editor's own key, else the shared intel key)."""
    from app.intel import anthropic_client

    return bool(anthropic_client._key(settings, "terminal_editor_api_key") or anthropic_client._key(settings))


def pc_alive(db: Session, now: datetime, settings: Any) -> bool:
    """The PC is there and has its models, even while busy on a job. channel.pc_online says "not online" while the worker reports busy
    (right for offering it a new job), which made the editor's availability flicker every other pass (2026-11-30 05:48 UTC)."""
    from app.intel import channel
    from app.models.intel import IntelWorker

    configured = (channel._settings(settings).intel_worker_token_sha256 or "").strip().lower()
    if not configured:
        return False
    w = db.scalar(select(IntelWorker).where(IntelWorker.token_hash == configured, IntelWorker.enabled.is_(True)))
    return bool(w is not None and channel.fresh(w, now) and (w.info or {}).get("models"))


def availability(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    from app.intel import channel

    pc = channel.pc_online(db, now, settings) or pc_alive(db, now, settings)
    key = cloud_ok(settings)
    cloud = key and _cloud_spent_today(db, now) < EDITOR_CLOUD_DAY_USD
    return {"pc": bool(pc), "cloud": bool(cloud), "any": bool(pc or cloud), "cloud_key": bool(key)}


def enqueue(db: Session, now: datetime, settings: Any, state: dict[str, Any]) -> int:
    """Ask the model about new and developed stories. PC online: it has 3 minutes (then the cloud, if there is a key). PC offline with a
    usable cloud key: the cloud answers at once. Neither: the job waits for the PC (bulk) instead of failing, and stories that got no
    answer earlier are asked again once a model is back."""
    from app.intel import router

    av = availability(db, now, settings)
    todo = list(db.scalars(select(EdDecision).where(EdDecision.status.in_(("new", "redecide")), EdDecision.first_seen >= now - EXPIRE)))
    if av["any"]:
        for d in db.scalars(select(EdDecision).where(EdDecision.status == "no_ai", EdDecision.first_seen >= now - EXPIRE)):
            f = d.facts or {}
            wait = RETRY_AFTER * (2 ** min(int(f.get("retries") or 0), 4))
            if int(f.get("retries") or 0) < RETRIES and (not f.get("no_ai_at") or now - datetime.fromisoformat(f["no_ai_at"]) >= wait):
                d.facts = {**f, "retries": int(f.get("retries") or 0) + 1}
                todo.append(d)
    todo.sort(key=lambda d: (d.confirmed_at is None, d.status == "no_ai", d.lane == "lead", -(_utc(d.first_seen).timestamp() if d.first_seen else 0)))  # type: ignore[union-attr]
    # A claim deadline only helps when the cloud can take over after it; otherwise the job waits for the PC (still claimed ahead of
    # background work: channel.claim ranks editor.decide with slot jobs). 2026-11-30: with no key, a busy PC missed 3-minute deadlines and
    # half the decisions came back empty.
    priority = "slot" if av["cloud"] else "bulk"
    n = 0
    for d in todo[:DECIDE_PER_TICK]:
        p = pack(db, d, now, state)
        d.version = int(d.version or 0) + 1
        job = router.enqueue(db, KIND, {"system": SYSTEM, "user": prompt(p), "schema": SCHEMA, "prompt_version": PROMPT_VERSION, "text": d.title},
                             priority, key=f"editor:{d.id}:{d.version}", now=now, settings=settings)
        if job is None:
            break  # intel off: nothing can decide
        d.job_id, d.status = job.id, "asked"
        d.facts = {**(d.facts or {}), "pack": {k: p[k] for k in ("confirmed", "benchmark", "market")}, "lessons": p["lesson_ids"],
                   "asked_with": "pc or cloud" if av["any"] else "waiting for the PC"}
        if p["lesson_ids"]:
            from app.models.benchmark import EdLesson

            for lz in db.scalars(select(EdLesson).where(EdLesson.id.in_(p["lesson_ids"]))):
                lz.shown = int(lz.shown or 0) + 1
        n += 1
    db.commit()
    return n


def collect(db: Session, now: datetime, settings: Any, state: dict[str, Any]) -> dict[str, int]:
    from app.models.intel import IntelJob

    asked = list(db.scalars(select(EdDecision).where(EdDecision.status == "asked", EdDecision.job_id.isnot(None))))
    jobs = {j.id: j for j in db.scalars(select(IntelJob).where(IntelJob.id.in_([d.job_id for d in asked])))} if asked else {}
    c: Counter[str] = Counter()
    for d in asked:
        j = jobs.get(d.job_id)
        if j is None or j.status not in ("done", "failed", "expired"):
            continue
        out = (j.result or {}).get("output") if j.result_by in ("pc", "cloud") else None
        d.model = str((j.result or {}).get("model") or j.result_by or "")[:60]
        d.latency_ms = j.latency_ms
        if out is None:
            d.status = "no_ai"
            d.facts = {**(d.facts or {}), "no_ai_at": now.isoformat(), "no_ai_why": (j.error or j.status or "")[:120]}
            c["no_ai"] += 1
            continue
        try:
            apply(db, d, validate(out), now, settings, state)
            c[d.decision or "?"] += 1
        except ValueError as e:
            d.status, d.why = "no_ai", f"invalid answer: {e}"[:300]
            c["invalid"] += 1
    # stories that were decided "publish" and became confirmed / free since: the floor runs again every tick
    for d in db.scalars(select(EdDecision).where(EdDecision.decision == "publish", EdDecision.would_publish_at.is_(None),
                                                 EdDecision.floor == "wait", EdDecision.first_seen >= now - EXPIRE)):
        release(db, d, now, settings, state)
        if d.would_publish_at:
            c["released"] += 1
    for d in db.scalars(select(EdDecision).where(EdDecision.status.in_(("new", "redecide", "asked")), EdDecision.first_seen < now - EXPIRE)):
        d.status = "expired"
    db.commit()
    return dict(c)


# ------------------------------------------------------------------ outcomes, labels, lessons

def relevant_by_data(d: EdDecision) -> tuple[bool, str]:
    """For stories from our own market data, "it mattered" can't be "the market moved" (that IS the story): an extreme or isolated move,
    a cross-asset move across 4+ markets, a record reaching back 90+ days."""
    f = (d.facts or {}).get("signal_facts") or {}
    if d.lane in ("market", "anomaly"):
        r = float(f.get("ratio") or 0)
        return r >= 2.0, f"{r:.1f}x its line"
    if d.lane == "cross":
        n = len(f.get("assets") or [])
        return n >= 4, f"{n} markets together"
    if d.lane == "record":
        back = int(f.get("days_back") or (f.get("stat") or {}).get("sessions") or 0)
        return back >= 90, f"{back} days back"
    return False, ""


def contradiction(db: Session, d: EdDecision, first: datetime) -> str:
    """A later source in the story that denies or corrects it, or a benchmark desk deleting its post on it: the story may have been wrong."""
    for m in (d.sources or [])[1:]:
        if DENIAL.search(str(m.get("title") or "")) and not DENIAL.search(d.title):
            return f"later source: {m.get('name')}: {str(m.get('title'))[:100]}"
    from app.terminal import benchmark as bench

    if not bench.reads_on():  # paused: an outlet's correction on the reference story (our feeds), never a Telegram deletion
        from app.terminal import reference

        fix = next((h["corrected"] for h in reference.hits(db, d.title, first) if h.get("corrected")), None)
        return f"{fix['outlet']} ran a correction: {str(fix.get('title'))[:100]}" if fix else ""
    for r in db.scalars(select(TbPost).where(TbPost.removed_at.isnot(None), TbPost.posted_at >= first - timedelta(hours=6),
                                             TbPost.posted_at <= first + timedelta(hours=24))):
        from app.terminal import benchmark as bench

        if bench.same(d.title, r.headline):
            return f"{r.source} deleted its post on it"
    return ""


def label(db: Session, now: datetime) -> int:
    """What happened to each story: benchmark desks, the market, our own posts, the owner's verdict. relevant = the owner said so, or
    Watcher.Guru / two benchmark desks carried it, or the linked market moved past its 1-hour line within the hour (market-data stories:
    relevant_by_data). Also: original intelligence (first / exclusive), and factual accuracy (contradicted later, the owner's "inaccurate")."""
    from app.terminal import benchmark as bench

    rows = list(db.scalars(select(EdDecision).where(EdDecision.decision.isnot(None), EdDecision.label_final.is_(False),
                                                    EdDecision.first_seen <= now - LABEL_AFTER)))
    n = 0
    for d in rows:
        first = _utc(d.first_seen) or now
        hits = benchmark_hits(db, d.title, first)
        wg = [h for h in hits if h["source"] == "WatcherGuru"]
        ref = [h for h in hits if h["source"] == bench.REFERENCE]  # paused: two or more independent owners carried it (our feeds)
        desks = sorted({h["desk"] for h in hits})
        move = None if d.lane in MARKET_LANES else market_move(db, asset_of(f"{d.title} {d.summary}"), first, first + timedelta(hours=1))
        ours = [o for o in bench.published(db, first - timedelta(hours=2), first + timedelta(hours=24)) if any(bench.same(d.title, t) for t in o["titles"][:2])]
        owner = (d.outcome or {}).get("owner")
        data_ok, data_why = relevant_by_data(d) if d.lane in MARKET_LANES else (False, "")
        if owner in ("right", "wrong", "inaccurate"):
            relevant = (d.decision == "publish") == (owner == "right")
        else:
            relevant = bool(wg) or bool(ref) or len(desks) >= 2 or bool(move and move["reacted"]) or data_ok or (d.lane in PRIMARY_LANES and len(desks) >= 1)
        bits = []
        if wg:
            bits.append(f"Watcher.Guru posted it ({wg[0]['min']:+d} min)")
        elif ref:
            bits.append(f"carried by {ref[0]['outlets']} independent outlets ({ref[0]['min']:+d} min)")
        elif desks:
            bits.append(f"{', '.join(desks)} posted it")
        if move:
            bits.append(f"{move['name']} {move['pct']:+.2f}% in the hour (line {move['line']}%)")
        if data_ok:
            bits.append(f"market data: {data_why}")
        if ours:
            bits.append(f"we posted it ({ours[0]['where']})")
        if owner:
            bits.append(f"owner: {owner}")
        # original intelligence: when we would have released it against the first benchmark desk
        desk_at = min((first + timedelta(minutes=h["min"]) for h in hits), default=None)
        ours_at = _utc(d.would_publish_at)
        original, lead_min = None, None
        if relevant and ours_at is not None:
            if desk_at is None:
                original = "exclusive"
            elif ours_at < desk_at - timedelta(minutes=1):
                original, lead_min = "first", round((desk_at - ours_at).total_seconds() / 60)
        seen_first = bool(relevant and desk_at is not None and first < desk_at - timedelta(minutes=1) and ours_at is None)
        other = "independent outlet" if not bench.reads_on() else "desk"
        if original == "first":
            bits.append(f"we had it {lead_min} min before any {other}")
        elif original == "exclusive":
            bits.append(f"no {other} had it")
        wrong = contradiction(db, d, first)
        acc = "inaccurate (owner)" if owner == "inaccurate" else (f"contradicted: {wrong}" if wrong else "ok")
        d.outcome = {**(d.outcome or {}), "desks": desks, "wg_min": wg[0]["min"] if wg else None, "market": move, "data": data_why or None,
                     "reference": "outlets" if not bench.reads_on() else "desks", "outlets": ref[0]["outlets"] if ref else None,
                     "ours_at": ours[0]["at"].isoformat() if ours else None, "original": original, "lead_min": lead_min, "seen_first": seen_first,
                     "desk_at": desk_at.isoformat() if desk_at else None, "accuracy": acc,
                     "summary": "; ".join(bits) or "no desk carried it, no market reaction"}
        d.label = bool(relevant)
        d.correct = (d.decision == "publish") == bool(relevant)
        d.label_final = owner in ("right", "wrong", "inaccurate") or now - first >= LABEL_FINAL
        n += 1
    db.commit()
    return n


def lessons(db: Session, now: datetime, days: int = 14) -> list[dict[str, Any]]:
    """The editor's lessons from its own labelled record: the beats where it most often skipped what mattered, or published what didn't.
    Written as plain instructions with counts and examples; recomputed daily and shown in the Terminal."""
    rows = list(db.scalars(select(EdDecision).where(EdDecision.label.isnot(None), EdDecision.first_seen >= now - timedelta(days=days))))
    missed: dict[str, list[EdDecision]] = defaultdict(list)
    noise: dict[str, list[EdDecision]] = defaultdict(list)
    for d in rows:
        if d.correct:
            continue
        (missed if d.label else noise)[d.beat or "other"].append(d)
    out: list[dict[str, Any]] = []
    for beat, ds in sorted(missed.items(), key=lambda kv: -len(kv[1])):
        if len(ds) >= 2:
            eg = "; ".join(f"\"{x.title[:70]}\" ({(x.outcome or {}).get('summary', '')[:60]})" for x in ds[:2])
            out.append({"kind": "missed", "beat": beat, "n": len(ds),
                        "text": f"You held back {len(ds)} {beat} stories that mattered (e.g. {eg}). Publish confirmed {beat} stories like these."})
    for beat, ds in sorted(noise.items(), key=lambda kv: -len(kv[1])):
        if len(ds) >= 3:
            eg = "; ".join(f"\"{x.title[:70]}\"" for x in ds[:2])
            out.append({"kind": "noise", "beat": beat, "n": len(ds),
                        "text": f"You chose {len(ds)} {beat} stories that no desk carried and markets ignored (e.g. {eg}). Be stricter on {beat}."})
    out.sort(key=lambda x: -x["n"])
    return out[:LESSONS_MAX]


# ------------------------------------------------------------------ the job

LESSONS_EVERY = timedelta(hours=6)


def _stage(state: dict[str, Any], name: str, fn: Any, default: Any) -> Any:
    """One part of the pass; a failure is logged and recorded, and the other parts (learning above all) still run."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        logger.exception("ai editor: %s failed", name)
        errs = dict(state.get("errors") or {})
        errs[name] = {"at": datetime.now(timezone.utc).isoformat(), "error": f"{type(e).__name__}: {str(e)[:160]}"}
        state["errors"] = errs
        return default


async def tick(db: Session, now: datetime, settings: Any, client: Any = None) -> dict[str, Any]:
    from app.terminal import edhealth, edmemory, edpublish

    st, state = _state(db, now)
    state.setdefault("started_at", now.isoformat())
    made = _stage(state, "stories", lambda: cluster(db, now, state), {})
    got = _stage(state, "collect", lambda: collect(db, now, settings, state), {})
    av = availability(db, now, settings)
    moved = _stage(state, "switch", lambda: edhealth.reroute(db, now, settings, av), 0)
    asked = _stage(state, "ask", lambda: enqueue(db, now, settings, state), 0)
    emb = _stage(state, "embeddings", lambda: edmemory.embed_queue(db, now, settings), {})
    stuck_n = _stage(state, "stuck", lambda: edhealth.stuck(db, now), 0)
    healthy = av["any"] and not stuck_n
    edhealth.track(state, now, healthy, "no model available" if not av["any"] else f"{stuck_n} editor jobs stuck over {int(edhealth.STUCK_AFTER.total_seconds() // 60)} min")
    waiting = int(db.scalar(select(func.count()).select_from(EdDecision).where(EdDecision.first_seen >= now - EXPIRE,
                                                                                EdDecision.status.in_(("new", "asked", "redecide", "no_ai")))) or 0)
    alerted = ""
    try:
        alerted = await edhealth.alert(db, now, settings, state, av, waiting)
    except Exception:  # noqa: BLE001 - an alert problem never stops the pass
        logger.exception("ai editor: no-model alert failed")
    day = now.date().isoformat()
    avail = dict(state.get("avail") or {})
    a = dict(avail.get(day) or {"ticks": 0, "pc": 0, "cloud": 0, "none": 0})
    a["ticks"] += 1
    a["pc" if av["pc"] else "cloud" if av["cloud"] else "none"] += 1
    avail[day] = a
    state["avail"] = {k: v for k, v in avail.items() if k >= (now - timedelta(days=14)).date().isoformat()}
    labelled = 0
    if not state.get("labelled_at") or now - datetime.fromisoformat(state["labelled_at"]) >= timedelta(minutes=15):
        labelled = _stage(state, "labels", lambda: label(db, now), 0)
        state["labelled_at"] = now.isoformat()
    if not state.get("lessons_at") or now - datetime.fromisoformat(state["lessons_at"]) >= LESSONS_EVERY:
        state["lessons"] = _stage(state, "lessons_v1", lambda: lessons(db, now), state.get("lessons") or [])  # ed1's, shown only when no ed_lessons lesson is active
        state["lesson_changes"] = _stage(state, "lessons", lambda: edmemory.refresh_lessons(db, now), {})
        state["lessons_at"] = now.isoformat()
        if state.get("lessons_day") != day:
            state["lessons_day"] = day
            hist = list(state.get("lesson_history") or [])
            from app.models.benchmark import EdLesson

            hist.append({"day": day, "n": len(state["lessons"]),
                         "active": int(db.scalar(select(func.count()).select_from(EdLesson).where(EdLesson.status == "active")) or 0)})
            state["lesson_history"] = hist[-60:]
    report = ""
    try:
        from app.terminal import edreport

        report = await edreport.tick(db, now, settings, state)  # daily report and improvement trend (needs no model)
    except Exception:  # noqa: BLE001 - the report never stops the pass
        logger.exception("ai editor: daily report failed")
    sent = 0
    ok, _ = edpublish.armed(settings, state, now)
    if ok and client is not None:  # never in shadow week; never X
        for d in db.scalars(select(EdDecision).where(EdDecision.would_publish_at >= now - timedelta(minutes=30))):
            if ((d.facts or {}).get("pipeline") or {}).get("status") == "ready":
                res = await edpublish.send(db, d, now, settings, state, client)
                sent += int(bool(res.get("sent")))
                db.commit()
    state["last_pass"] = {"at": now.isoformat(), "stories": made, "decisions": got, "asked": asked, "labelled": labelled, "embeddings": emb,
                          "model": "pc" if av["pc"] else "cloud" if av["cloud"] else "none (waiting for the PC)", "sent": sent, "to_cloud": moved,
                          "waiting": waiting, "alert": alerted, "healthy": healthy, "report": report}
    _save(st, state, now)
    db.commit()
    logger.info("ai editor pass (shadow): stories=%s decisions=%s asked=%s labelled=%s model=%s embeddings=%s", made, got, asked, labelled,
                state["last_pass"]["model"], emb)
    return state["last_pass"]


# ------------------------------------------------------------------ the record (Terminal > Settings > AI Editor)

def _pct(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 1) if d else None


def _median(xs: list[float]) -> float | None:
    return round(statistics.median(xs), 1) if xs else None


def coverage(db: Session, since: datetime, now: datetime) -> dict[str, Any]:
    """Of Watcher.Guru's in-scope stories, how many the AI editor would have published (it decided publish on a matching story and the
    floor released it), against what we actually published (the rules)."""
    from app.terminal import benchmark as bench

    if bench.reads_on():
        name = "Watcher.Guru"
        wg: list[Any] = [r for r in db.scalars(select(TbPost).where(TbPost.source == "WatcherGuru", TbPost.posted_at >= since,
                                                                    TbPost.posted_at <= now - timedelta(hours=3)))
                         if r.outcome not in ("pending", "out_of_scope")]
    else:  # paused (Telegram's terms): the independent-outlet reference stands in for Watcher.Guru
        from app.terminal import reference

        name = reference.NAME
        wg = [r for r in reference.rows(db, since, now - timedelta(hours=3)) if r.outcome not in ("pending", "out_of_scope")]
    pubs = [d for d in db.scalars(select(EdDecision).where(EdDecision.would_publish_at.isnot(None), EdDecision.first_seen >= since - timedelta(hours=12)))]
    idx = bench.Index([{"at": _utc(d.first_seen), "titles": [d.title, *[m.get("title", "") for m in (d.sources or [])[:4]]], "ref": d} for d in pubs])
    ai = rules = 0
    for r in wg:
        at = _utc(r.posted_at)
        if idx.matches(r.headline, at - timedelta(hours=24), at + timedelta(hours=24)):  # type: ignore[operator]
            ai += 1
        if r.outcome in ("we_first", "we_later"):
            rules += 1
    seen_idx = bench.Index([{"at": _utc(d.first_seen), "titles": [d.title, *[m.get("title", "") for m in (d.sources or [])[:4]]], "ref": d}
                            for d in db.scalars(select(EdDecision).where(EdDecision.first_seen >= since - timedelta(hours=12)))])
    unseen = [r for r in wg if not seen_idx.matches(r.headline, _utc(r.posted_at) - timedelta(hours=24), _utc(r.posted_at) + timedelta(hours=24))]  # type: ignore[operator]
    return {"reference": name, "wg_in_scope": len(wg), "ai": ai, "rules": rules, "ai_pct": _pct(ai, len(wg)), "rules_pct": _pct(rules, len(wg)),
            "unseen": len(unseen), "unseen_examples": [{"headline": r.headline[:140], "at": _utc(r.posted_at).isoformat()} for r in unseen[:8]]}  # type: ignore[union-attr]


def _record_ed1(db: Session, now: datetime, days: int = 7, settings: Any = None) -> dict[str, Any]:
    since = now - timedelta(days=days)
    rows = list(db.scalars(select(EdDecision).where(EdDecision.first_seen >= since).order_by(EdDecision.first_seen.desc())))
    decided = [d for d in rows if d.decision]
    labelled = [d for d in decided if d.label is not None]
    pub = [d for d in labelled if d.decision == "publish"]
    rel = [d for d in labelled if d.label]
    speed = [((_utc(d.would_publish_at) - _utc(d.confirmed_at)).total_seconds() / 60.0) for d in rows  # type: ignore[operator]
             if d.would_publish_at and d.confirmed_at and d.would_publish_at >= d.confirmed_at]
    actual = []
    for d in labelled:
        oa = (d.outcome or {}).get("ours_at")
        if oa and d.confirmed_at:
            m = (datetime.fromisoformat(oa) - _utc(d.confirmed_at)).total_seconds() / 60.0  # type: ignore[operator]
            if m >= 0:
                actual.append(m)
    daily: dict[str, Counter[str]] = defaultdict(Counter)
    for d in labelled:
        day = _utc(d.first_seen).date().isoformat()  # type: ignore[union-attr]
        daily[day]["n"] += 1
        daily[day]["correct"] += int(bool(d.correct))
        if d.decision == "publish":
            daily[day]["pub"] += 1
            daily[day]["pub_ok"] += int(bool(d.label))
        if d.label:
            daily[day]["rel"] += 1
            daily[day]["rel_hit"] += int(d.decision == "publish")
    _, state = _state(db, now)
    floor_blocks = Counter((d.floor_reason or "").split(" (")[0].split(":")[0] for d in decided if d.floor in ("block", "wait") and not d.would_publish_at)
    cov = coverage(db, since, now)
    from app.terminal import edhealth

    gate = {"days_in_shadow": int(edhealth.eval_days(state, now)),  # counted from reliable operation (edhealth.track), not the deploy
            "coverage_ok": (cov["ai_pct"] or 0) >= 70.0, "precision_ok": (_pct(sum(1 for d in pub if d.label), len(pub)) or 0) >= 60.0,
            "speed_ok": (_median(speed) or 99) <= 5.0, "labelled_ok": len(labelled) >= 200}
    gate["ready"] = all(v for k, v in gate.items() if k.endswith("_ok")) and gate["days_in_shadow"] >= 7

    item = _item

    return {"mode": mode(settings), "days": days, "prompt_version": PROMPT_VERSION, "last_pass": state.get("last_pass"),
            "counts": {"stories": len(rows), "decided": len(decided), "publish": sum(1 for d in decided if d.decision == "publish"),
                       "watch": sum(1 for d in decided if d.decision == "watch"), "skip": sum(1 for d in decided if d.decision == "skip"),
                       "would_publish": sum(1 for d in rows if d.would_publish_at), "no_ai": sum(1 for d in rows if d.status == "no_ai"),
                       "labelled": len(labelled)},
            "coverage": cov,
            "accuracy": {"precision_pct": _pct(sum(1 for d in pub if d.label), len(pub)), "recall_pct": _pct(sum(1 for d in rel if d.decision == "publish"), len(rel)),
                         "agreement_pct": _pct(sum(1 for d in labelled if d.correct), len(labelled)), "owner_overrides": sum(1 for d in labelled if (d.outcome or {}).get("owner")),
                         "floor_held": dict(floor_blocks.most_common(6))},
            "speed": {"ai_median_min": _median(speed), "ai_p90_min": round(sorted(speed)[int(0.9 * (len(speed) - 1))], 1) if speed else None,
                      "actual_median_min": _median(actual), "target_min": 5},
            "daily": [{"day": k, **dict(v)} for k, v in sorted(daily.items())],
            "lessons": state.get("lessons") or [], "lesson_history": state.get("lesson_history") or [],
            "authority": {**gate, "criteria": "7 days in shadow, ≥200 labelled decisions, coverage ≥70% of Watcher.Guru's in-scope stories, "
                                              "precision ≥60%, median confirmation→release ≤5 min; then the owner grants publishing"},
            "recent": [item(d) for d in decided[:40]],
            "misses": [item(d) for d in labelled if d.label and d.decision != "publish"][:15],
            "noise": [item(d) for d in labelled if not d.label and d.decision == "publish"][:15]}


def _item(d: EdDecision) -> dict[str, Any]:
    o = d.outcome or {}
    pipe = (d.facts or {}).get("pipeline") or {}
    return {"id": d.id, "title": d.title, "lane": d.lane, "first_seen": _utc(d.first_seen).isoformat(), "decision": d.decision,  # type: ignore[union-attr]
            "urgency": d.urgency, "priority": d.priority, "beat": d.beat, "why": d.why, "angle": d.angle, "confidence": d.confidence,
            "confirmed_at": _utc(d.confirmed_at).isoformat() if d.confirmed_at else None, "confirmed_by": (d.facts or {}).get("confirmed_by"),
            "floor": d.floor, "floor_reason": d.floor_reason, "would_publish_at": _utc(d.would_publish_at).isoformat() if d.would_publish_at else None,
            "status": d.status, "model": d.model, "label": d.label, "correct": d.correct, "outcome": o.get("summary"),
            "owner": o.get("owner"), "sources": len(d.sources or []), "original": o.get("original"), "accuracy": o.get("accuracy"),
            "draft": pipe.get("text"), "draft_status": pipe.get("status"), "draft_holds": pipe.get("holds") or [],
            "decided_at": _utc(d.decided_at).isoformat() if d.decided_at else None}


def record(db: Session, now: datetime, days: int = 7, settings: Any = None) -> dict[str, Any]:
    """The editor's full record: ed1's coverage / accuracy / speed / authority, plus false positives, missed stories (held back, seen
    before the desks, never seen), factual accuracy, original intelligence, results per lane, model availability, lessons with their
    confidence and measured effect, primary signals and the publishing pipeline (shadow drafts)."""
    from app.terminal import edmemory, edpublish
    from app.terminal import signals as sig

    base = _record_ed1(db, now, days, settings)
    since = now - timedelta(days=days)
    rows = list(db.scalars(select(EdDecision).where(EdDecision.first_seen >= since).order_by(EdDecision.first_seen.desc())))
    decided = [d for d in rows if d.decision]
    labelled = [d for d in decided if d.label is not None]
    pub = [d for d in labelled if d.decision == "publish"]
    rel = [d for d in labelled if d.label]
    released = [d for d in rows if d.would_publish_at]
    rel_judged = [d for d in released if d.label is not None]
    contradicted = [d for d in rel_judged if str((d.outcome or {}).get("accuracy") or "ok") != "ok"]
    claim_held = [d for d in released if ((d.facts or {}).get("pipeline") or {}).get("claim_problems")]
    firsts = [d for d in labelled if (d.outcome or {}).get("original") == "first"]
    exclusives = [d for d in labelled if (d.outcome or {}).get("original") == "exclusive"]
    seen_first = [d for d in labelled if (d.outcome or {}).get("seen_first")]
    seen_to_release = [(_utc(d.would_publish_at) - _utc(d.first_seen)).total_seconds() / 60.0 for d in released]  # type: ignore[operator]
    vs_desk = []
    for d in rel_judged:
        o = d.outcome or {}
        if o.get("desk_at"):
            vs_desk.append(((_utc(d.would_publish_at) - datetime.fromisoformat(o["desk_at"])).total_seconds()) / 60.0)  # type: ignore[operator]
    lanes: dict[str, Counter[str]] = defaultdict(Counter)
    for d in decided:
        c = lanes[d.lane]
        c["decided"] += 1
        c["publish"] += int(d.decision == "publish")
        if d.label is not None:
            c["judged"] += 1
            c["right"] += int(bool(d.correct))
    _, state = _state(db, now)
    av_days = {k: v for k, v in (state.get("avail") or {}).items() if k >= since.date().isoformat()}
    ticks = sum(int(v.get("ticks", 0)) for v in av_days.values())
    none = sum(int(v.get("none", 0)) for v in av_days.values())
    cov = base["coverage"]
    base.update({
        "false_positives": {"n": len(pub) - sum(1 for d in pub if d.label), "of": len(pub), "pct": _pct(len(pub) - sum(1 for d in pub if d.label), len(pub)),
                            "cases": base.get("noise", [])[:10]},
        "missed": {"held_back": sum(1 for d in rel if d.decision != "publish"), "seen_before_desks": len(seen_first),
                   "never_seen": cov.get("unseen", 0), "never_seen_examples": cov.get("unseen_examples", [])},
        "factual": {"released": len(released), "judged": len(rel_judged), "contradicted": len(contradicted), "claim_held": len(claim_held),
                    "accuracy_pct": _pct(len(rel_judged) - len(contradicted), len(rel_judged)), "cases": [_item(d) for d in contradicted[:8]]},
        "originals": {"first": len(firsts), "exclusive": len(exclusives), "of_relevant_publishes": sum(1 for d in pub if d.label),
                      "share_pct": _pct(len(firsts) + len(exclusives), sum(1 for d in pub if d.label)),
                      "median_lead_min": _median([float((d.outcome or {}).get("lead_min") or 0) for d in firsts]),
                      "examples": [_item(d) for d in (firsts + exclusives)[:10]]},
        "speed_more": {"seen_to_release_median_min": _median(seen_to_release), "vs_first_desk_median_min": _median(vs_desk)},
        "lanes": {k: {**dict(v), "right_pct": _pct(v["right"], v["judged"])} for k, v in sorted(lanes.items())},
        "availability": {"decided_pct": _pct(len(decided), len(rows)), "no_model_pct": _pct(none, ticks),
                         "now": availability(db, now, settings) if settings is not None else None,
                         "waiting": sum(1 for d in rows if d.status in ("asked", "no_ai") and not d.decision), "by_day": av_days,
                         "cloud_key": cloud_ok(settings) if settings is not None else None},
        "lessons_v2": edmemory.view(db),
        "pipeline": edpublish.view(db, now, settings, state, days),
        "signals": sig.view(db, now),
        "recent": [_item(d) for d in decided[:40]],
        "reports": _reports(state),
    })
    return base


def _reports(state: dict[str, Any]) -> dict[str, Any]:
    from app.terminal import edreport

    return edreport.view(state)


def live(db: Session, now: datetime, settings: Any = None) -> dict[str, Any]:
    """The Terminal's front-page band: what the editor is doing right now and how far it has learned."""
    from app.models.benchmark import EdLesson, EdSignal
    from app.terminal import edpublish

    _, state = _state(db, now)
    since = now - timedelta(days=7)
    rows = list(db.scalars(select(EdDecision).where(EdDecision.first_seen >= now - timedelta(hours=24))))
    acts: list[dict[str, Any]] = []
    for d in rows:
        if d.decided_at:
            acts.append({"at": _utc(d.decided_at).isoformat(), "kind": d.decision, "title": d.title, "lane": d.lane, "why": d.why,  # type: ignore[union-attr]
                         "confidence": d.confidence, "id": d.id, "urgency": d.urgency})
        if d.would_publish_at:
            acts.append({"at": _utc(d.would_publish_at).isoformat(), "kind": "release", "title": d.title, "lane": d.lane, "id": d.id,  # type: ignore[union-attr]
                         "why": ((d.facts or {}).get("pipeline") or {}).get("text") or d.angle, "draft_status": ((d.facts or {}).get("pipeline") or {}).get("status")})
    for sg in db.scalars(select(EdSignal).where(EdSignal.at >= now - timedelta(hours=6)).order_by(EdSignal.at.desc()).limit(10)):
        acts.append({"at": _utc(sg.at).isoformat(), "kind": "signal", "title": sg.title, "lane": sg.kind, "why": sg.source, "id": sg.decision_id})  # type: ignore[union-attr]
    acts.sort(key=lambda a: a["at"], reverse=True)
    week = list(db.scalars(select(EdDecision).where(EdDecision.first_seen >= since, EdDecision.label.isnot(None))))
    pub = [d for d in week if d.decision == "publish"]
    released = [d for d in db.scalars(select(EdDecision).where(EdDecision.first_seen >= since, EdDecision.would_publish_at.isnot(None),
                                                                EdDecision.confirmed_at.isnot(None)))]
    speed = [(_utc(d.would_publish_at) - _utc(d.confirmed_at)).total_seconds() / 60.0 for d in released if d.would_publish_at >= d.confirmed_at]  # type: ignore[operator]
    lessons = list(db.scalars(select(EdLesson).where(EdLesson.status == "active")))
    cov = coverage(db, since, now)
    from app import alerts
    from app.terminal import edhealth

    days = edpublish.shadow_days(state, now)
    av = availability(db, now, settings) if settings is not None else {"pc": False, "cloud": False, "any": False, "cloud_key": False}
    rel = state.get("reliability") or {}
    waiting = int(db.scalar(select(func.count()).select_from(EdDecision).where(EdDecision.first_seen >= now - EXPIRE,
                                                                                EdDecision.status.in_(("new", "asked", "redecide", "no_ai")))) or 0)
    today = now.date().isoformat()
    return {"mode": mode(settings), "publish_switch": edpublish.switch(settings), "shadow_days": round(days, 1), "shadow_needed": edpublish.SHADOW_DAYS,
            "model": "pc" if av["pc"] else "cloud" if av["cloud"] else "none", "waiting": waiting, "last_pass": state.get("last_pass"),
            "availability": {"pc": av["pc"], "cloud": av["cloud"], "cloud_key": av.get("cloud_key", False), "alert_open": alerts._is_open(db, edhealth.ALERT_KEY)},
            "usage": edhealth.usage(db, now, settings),
            "evaluation": {"started_at": rel.get("eval_started_at"), "up_since": rel.get("up_since"), "outage_since": rel.get("outage_since"),
                           "outage_why": rel.get("outage_why"), "resets": (rel.get("resets") or [])[-5:], "outages": (rel.get("outages") or [])[-5:],
                           "reliable_for_min": int(edhealth.RELIABLE_FOR.total_seconds() // 60), "reset_after_min": int(edhealth.OUTAGE_RESET.total_seconds() // 60)},
            "learning": {"labelled_at": state.get("labelled_at"), "lessons_at": state.get("lessons_at"), "errors": state.get("errors") or {}},
            "trend": {k: (state.get("trend") or {}).get(k) for k in ("verdict", "why", "slope_per_day")},
            "today": {"decided": sum(1 for d in rows if d.decided_at and _utc(d.decided_at).date().isoformat() == today),  # type: ignore[union-attr]
                      "would_publish": int((state.get("today") or {}).get(today, 0)),
                      "signals": int(db.scalar(select(func.count()).select_from(EdSignal).where(EdSignal.at >= now.replace(hour=0, minute=0, second=0, microsecond=0))) or 0)},
            "progress": {"judged": len(week), "judged_target": 200, "coverage_pct": cov["ai_pct"], "coverage_target": 70,
                         "precision_pct": _pct(sum(1 for d in pub if d.label), len(pub)), "precision_target": 60,
                         "speed_min": _median(speed), "speed_target": 5,
                         "originals": sum(1 for d in week if (d.outcome or {}).get("original")),
                         "lessons_active": len(lessons), "lessons_helping": sum(1 for lz in lessons if (lz.stats or {}).get("verdict") == "helping")},
            "activity": acts[:14]}


def owner_label(db: Session, decision_id: int, verdict: str, note: str, now: datetime) -> dict[str, Any]:
    """right | wrong (the editorial call) | inaccurate (the story was factually wrong: counts as wrong and against factual accuracy)."""
    if verdict not in ("right", "wrong", "inaccurate"):
        raise ValueError("verdict must be right, wrong or inaccurate")
    d = db.get(EdDecision, decision_id)
    if d is None or not d.decision:
        raise LookupError("no such decision")
    d.outcome = {**(d.outcome or {}), "owner": verdict, "owner_note": (note or "")[:300], "owner_at": now.isoformat()}
    d.label_final = False  # re-labelled on the next pass with the owner's verdict
    db.commit()
    label(db, now)
    return {"id": d.id, "label": d.label, "correct": d.correct}
