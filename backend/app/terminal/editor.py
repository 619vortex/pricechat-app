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
"""

from __future__ import annotations

import logging
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import EdDecision, TbPost

logger = logging.getLogger(__name__)

KIND = "editor.decide"
PROMPT_VERSION = "ed1"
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
    return dict(counts)


def add_source(d: EdDecision, member: dict[str, Any], now: datetime) -> None:
    was = d.confirmed_at is not None
    d.sources = [*(d.sources or []), member][:30]
    _confirm(d, now)
    if d.status in ("decided", "no_ai") and (not was and d.confirmed_at is not None or d.decision == "watch"):
        d.status = "redecide"  # it developed: confirmation, or a watched story with a new source


def _confirm(d: EdDecision, now: datetime) -> None:
    ok, when, how = confirmation(d.sources or [])
    if ok and d.confirmed_at is None:
        d.confirmed_at = _utc(datetime.fromisoformat(str(when))) if when else now
        d.facts = {**(d.facts or {}), "confirmed_by": how}
    d.facts = {**(d.facts or {}), "families": families(d.sources or [])[:8], "official": any(int(m.get("tier", 2)) == 0 for m in d.sources or [])}


def leads(db: Session, now: datetime) -> dict[str, int]:
    """A Watcher.Guru (primary benchmark) post in our subjects that matches none of our stories becomes a story of its own: the editor
    decides whether to chase it; the floor holds it until our own sources confirm it."""
    from app.terminal import benchmark as bench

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
    line = ((state.get("lines") or {}).get(asset) or {}).get("1h") if isinstance(state.get("lines"), dict) else None
    floor = float(line or (inst.floors.get("h1") or inst.floors.get("day") or 1.0) if inst else 1.0)
    return {"asset": asset, "name": inst.name if inst else asset, "pct": pct, "line": round(floor, 2), "reacted": abs(pct) >= floor}


def benchmark_hits(db: Session, title: str, at: datetime) -> list[dict[str, Any]]:
    from app.terminal import benchmark as bench

    rows = list(db.scalars(select(TbPost).where(TbPost.posted_at >= at - timedelta(hours=12), TbPost.posted_at <= at + timedelta(hours=12))))
    idx = bench.Index([{"at": _utc(r.posted_at), "titles": [r.headline], "ref": r} for r in rows])
    out = []
    for h in idx.matches(title, at - timedelta(hours=12), at + timedelta(hours=12)):
        r = h["ref"]
        out.append({"desk": bench.COMPETITORS.get(r.source, {}).get("name", r.source), "source": r.source, "at": _utc(r.posted_at).isoformat(),  # type: ignore[union-attr]
                    "min": round(((_utc(r.posted_at) or at) - at).total_seconds() / 60)})
    return out


def _words(t: str) -> set[str]:
    from app.newsdesk import checks

    return checks.tokens(t)


def examples(db: Session, d: EdDecision, k: int = EXAMPLES) -> list[dict[str, Any]]:
    """The most similar labelled past decisions (word overlap), mistakes first: the editor's memory."""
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
    return {
        "story": {"title": d.title, "summary": (d.summary or "")[:400], "lane": d.lane, "age_min": round((now - first).total_seconds() / 60)},
        "sources": [{"name": m.get("name"), "official": int(m.get("tier", 2)) == 0, "min_after_first": round(((_utc(datetime.fromisoformat(m["at"])) or first) - first).total_seconds() / 60)}
                    for m in (d.sources or [])[:8] if m.get("at")],
        "confirmed": d.confirmed_at is not None, "confirmed_by": (d.facts or {}).get("confirmed_by", ""),
        "benchmark": benchmark_hits(db, d.title, first)[:4],
        "market": move,
        "our_recent": [o["titles"][0][:120] for o in ours[:10]],
        "today": {"would_publish": int((state.get("today") or {}).get(now.date().isoformat(), 0))},
        "lessons": [x["text"] for x in (state.get("lessons") or [])][:LESSONS_MAX],
        "examples": examples(db, d),
    }


def prompt(p: dict[str, Any]) -> str:
    s = p["story"]
    lines = [f"STORY ({s['lane']}, first seen {s['age_min']} min ago): {s['title']}"]
    if s["summary"]:
        lines.append(f"Summary: {s['summary']}")
    lines.append("Sources: " + ("; ".join(f"{x['name']}{' (official)' if x['official'] else ''} +{x['min_after_first']}m" for x in p["sources"]) or "none of ours yet"))
    lines.append(f"Independently confirmed: {'yes, ' + p['confirmed_by'] if p['confirmed'] else 'not yet'}")
    if p["benchmark"]:
        lines.append("Benchmark desks: " + "; ".join(f"{b['desk']} posted it {abs(b['min'])} min {'after' if b['min'] >= 0 else 'before'} we first saw it" for b in p["benchmark"]))
    else:
        lines.append("Benchmark desks: none has posted it")
    m = p.get("market")
    if m:
        lines.append(f"Market: {m['name']} {m['pct']:+.2f}% since the story appeared (its 1-hour line is {m['line']}%)")
    lines.append(f"Posts we would have made today so far: {p['today']['would_publish']}")
    if p["our_recent"]:
        lines.append("Our last posts (avoid repeating): " + " | ".join(p["our_recent"]))
    if p["lessons"]:
        lines.append("Lessons from your own record:\n- " + "\n- ".join(p["lessons"]))
    if p["examples"]:
        lines.append("Similar past decisions:\n- " + "\n- ".join(
            f"\"{e['title']}\": you said {e['decided']}; outcome: {e['outcome'] or 'unknown'} ({'right' if e['right'] else 'MISTAKE'})" for e in p["examples"]))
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
    release(db, d, now, settings, state)


def release(db: Session, d: EdDecision, now: datetime, settings: Any, state: dict[str, Any]) -> None:
    """Shadow: the moment the editor's "publish" would have gone out (or why it is held). Live publishing is not wired."""
    if d.decision != "publish" or d.would_publish_at is not None:
        if d.decision != "publish":
            d.floor, d.floor_reason = None, None
        return
    verdict, reason = floor(db, d, now, settings, state)
    d.floor, d.floor_reason = verdict, reason[:300]
    if verdict == "release":
        d.would_publish_at = now
        day = now.date().isoformat()
        today = dict(state.get("today") or {})
        today[day] = int(today.get(day, 0)) + 1
        state["today"] = {k: v for k, v in today.items() if k >= (now - timedelta(days=3)).date().isoformat()}
        state["last_release"] = now.isoformat()


# ------------------------------------------------------------------ the queue

def _cloud_spent_today(db: Session, now: datetime) -> float:
    from app.models.intel import IntelJob

    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    total = 0.0
    for r in db.scalars(select(IntelJob).where(IntelJob.kind == KIND, IntelJob.result_by == "cloud", IntelJob.finished_at >= start)):
        total += float((r.result or {}).get("cost_usd") or 0)
    return total


def enqueue(db: Session, now: datetime, settings: Any, state: dict[str, Any]) -> int:
    from app.intel import router

    todo = list(db.scalars(select(EdDecision).where(EdDecision.status.in_(("new", "redecide")), EdDecision.first_seen >= now - EXPIRE)))
    todo.sort(key=lambda d: (d.confirmed_at is None, d.lane == "lead", -(d.first_seen.timestamp() if d.first_seen else 0)))
    priority = "slot" if _cloud_spent_today(db, now) < EDITOR_CLOUD_DAY_USD else "bulk"
    n = 0
    for d in todo[:DECIDE_PER_TICK]:
        p = pack(db, d, now, state)
        d.version = int(d.version or 0) + 1
        job = router.enqueue(db, KIND, {"system": SYSTEM, "user": prompt(p), "schema": SCHEMA, "prompt_version": PROMPT_VERSION, "text": d.title},
                             priority, key=f"editor:{d.id}:{d.version}", now=now, settings=settings)
        if job is None:
            break  # intel off: nothing can decide
        d.job_id, d.status, d.facts = job.id, "asked", {**(d.facts or {}), "pack": {k: p[k] for k in ("confirmed", "benchmark", "market")}}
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

def label(db: Session, now: datetime) -> int:
    """What happened to each story: benchmark desks, the market, our own posts, the owner's verdict. relevant = the owner said so, or
    Watcher.Guru / two benchmark desks carried it, or the linked market moved past its 1-hour line within the hour."""
    from app.terminal import benchmark as bench

    rows = list(db.scalars(select(EdDecision).where(EdDecision.decision.isnot(None), EdDecision.label_final.is_(False),
                                                    EdDecision.first_seen <= now - LABEL_AFTER)))
    n = 0
    for d in rows:
        first = _utc(d.first_seen) or now
        hits = benchmark_hits(db, d.title, first)
        wg = [h for h in hits if h["source"] == "WatcherGuru"]
        desks = sorted({h["desk"] for h in hits})
        move = market_move(db, asset_of(f"{d.title} {d.summary}"), first, first + timedelta(hours=1))
        ours = [o for o in bench.published(db, first - timedelta(hours=2), first + timedelta(hours=24)) if any(bench.same(d.title, t) for t in o["titles"][:2])]
        owner = (d.outcome or {}).get("owner")
        if owner in ("right", "wrong"):
            relevant = (d.decision == "publish") == (owner == "right")
        else:
            relevant = bool(wg) or len(desks) >= 2 or bool(move and move["reacted"])
        bits = []
        if wg:
            bits.append(f"Watcher.Guru posted it ({wg[0]['min']:+d} min)")
        elif desks:
            bits.append(f"{', '.join(desks)} posted it")
        if move:
            bits.append(f"{move['name']} {move['pct']:+.2f}% in the hour (line {move['line']}%)")
        if ours:
            bits.append(f"we posted it ({ours[0]['where']})")
        if owner:
            bits.append(f"owner: {owner}")
        d.outcome = {**(d.outcome or {}), "desks": desks, "wg_min": wg[0]["min"] if wg else None, "market": move,
                     "ours_at": ours[0]["at"].isoformat() if ours else None, "summary": "; ".join(bits) or "no desk carried it, no market reaction"}
        d.label = bool(relevant)
        d.correct = (d.decision == "publish") == bool(relevant)
        d.label_final = owner in ("right", "wrong") or now - first >= LABEL_FINAL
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

async def tick(db: Session, now: datetime, settings: Any) -> dict[str, Any]:
    st, state = _state(db, now)
    state.setdefault("started_at", now.isoformat())
    made = cluster(db, now, state)
    got = collect(db, now, settings, state)
    asked = enqueue(db, now, settings, state)
    labelled = 0
    if not state.get("labelled_at") or now - datetime.fromisoformat(state["labelled_at"]) >= timedelta(minutes=15):
        labelled = label(db, now)
        state["labelled_at"] = now.isoformat()
    if not state.get("lessons_day") or state["lessons_day"] != now.date().isoformat():
        state["lessons"] = lessons(db, now)
        state["lessons_day"] = now.date().isoformat()
        hist = list(state.get("lesson_history") or [])
        hist.append({"day": state["lessons_day"], "n": len(state["lessons"])})
        state["lesson_history"] = hist[-60:]
    state["last_pass"] = {"at": now.isoformat(), "stories": made, "decisions": got, "asked": asked, "labelled": labelled}
    _save(st, state, now)
    db.commit()
    logger.info("ai editor pass (shadow): stories=%s decisions=%s asked=%s labelled=%s", made, got, asked, labelled)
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

    wg = [r for r in db.scalars(select(TbPost).where(TbPost.source == "WatcherGuru", TbPost.posted_at >= since, TbPost.posted_at <= now - timedelta(hours=3)))
          if r.outcome not in ("pending", "out_of_scope")]
    pubs = [d for d in db.scalars(select(EdDecision).where(EdDecision.would_publish_at.isnot(None), EdDecision.first_seen >= since - timedelta(hours=12)))]
    idx = bench.Index([{"at": _utc(d.first_seen), "titles": [d.title, *[m.get("title", "") for m in (d.sources or [])[:4]]], "ref": d} for d in pubs])
    ai = rules = 0
    for r in wg:
        at = _utc(r.posted_at)
        if idx.matches(r.headline, at - timedelta(hours=24), at + timedelta(hours=24)):  # type: ignore[operator]
            ai += 1
        if r.outcome in ("we_first", "we_later"):
            rules += 1
    return {"wg_in_scope": len(wg), "ai": ai, "rules": rules, "ai_pct": _pct(ai, len(wg)), "rules_pct": _pct(rules, len(wg))}


def record(db: Session, now: datetime, days: int = 7, settings: Any = None) -> dict[str, Any]:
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
    gate = {"days_in_shadow": (now - datetime.fromisoformat(state["started_at"])).days if state.get("started_at") else 0,
            "coverage_ok": (cov["ai_pct"] or 0) >= 70.0, "precision_ok": (_pct(sum(1 for d in pub if d.label), len(pub)) or 0) >= 60.0,
            "speed_ok": (_median(speed) or 99) <= 5.0, "labelled_ok": len(labelled) >= 200}
    gate["ready"] = all(v for k, v in gate.items() if k.endswith("_ok")) and gate["days_in_shadow"] >= 7

    def item(d: EdDecision) -> dict[str, Any]:
        return {"id": d.id, "title": d.title, "lane": d.lane, "first_seen": _utc(d.first_seen).isoformat(), "decision": d.decision,  # type: ignore[union-attr]
                "urgency": d.urgency, "priority": d.priority, "beat": d.beat, "why": d.why, "angle": d.angle, "confidence": d.confidence,
                "confirmed_at": _utc(d.confirmed_at).isoformat() if d.confirmed_at else None, "confirmed_by": (d.facts or {}).get("confirmed_by"),
                "floor": d.floor, "floor_reason": d.floor_reason, "would_publish_at": _utc(d.would_publish_at).isoformat() if d.would_publish_at else None,
                "status": d.status, "model": d.model, "label": d.label, "correct": d.correct, "outcome": (d.outcome or {}).get("summary"),
                "owner": (d.outcome or {}).get("owner"), "sources": len(d.sources or [])}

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


def owner_label(db: Session, decision_id: int, verdict: str, note: str, now: datetime) -> dict[str, Any]:
    if verdict not in ("right", "wrong"):
        raise ValueError("verdict must be right or wrong")
    d = db.get(EdDecision, decision_id)
    if d is None or not d.decision:
        raise LookupError("no such decision")
    d.outcome = {**(d.outcome or {}), "owner": verdict, "owner_note": (note or "")[:300], "owner_at": now.isoformat()}
    d.label_final = False  # re-labelled on the next pass with the owner's verdict
    db.commit()
    label(db, now)
    return {"id": d.id, "label": d.label, "correct": d.correct}
