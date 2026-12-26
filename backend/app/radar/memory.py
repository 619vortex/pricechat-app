"""R1 of the Intelligence Radar: Terminal's persistent memory (owner, 2026-12-01).

ingest()  every new thing Terminal sees becomes one compact rd_items row (headline, source, link, time, sector, entities). Only
          permitted metadata: never an article's text or summary. Feed items are kept only when they are about markets (a financial
          category or a named asset, company, institution or country).
embed()   asks the owner's PC for nomic vectors (app/radar/pc.py: after the AI editor, never the cloud) and collects them.
thread()  joins each item to the developing story it belongs to (vector + shared entities + time), or starts a new one, and keeps
          each thread's state, lead lane and a log of what really changed.
prune()   180 days for items, 30 days for vectors.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.models.benchmark import EdSignal
from app.models.community import CommunityTopic
from app.models.findings import TmFinding
from app.models.newsdesk import NdEvent, NdStory
from app.models.radar import RdContradiction, RdEntity, RdItem, RdMention, RdThread
from app.radar import entities as ent
from app.radar import pc

KEEP = timedelta(days=180)
KEEP_VEC = timedelta(days=30)
THREAD_LOOKBACK = timedelta(days=21)
WAIT_FOR_VEC = timedelta(minutes=20)  # an item waits this long for its vector before it is threaded on words alone
JOIN = 0.55
MIN_TEXT = 0.32
EMBED_PER_TICK = 40
INGEST_LIMIT = 500
FINANCIAL = {"crypto", "stocks", "commodities", "economics"}

HEDGE = re.compile(r"\b(reportedly|report(s|ed)? say|sources? (say|said)|people familiar|according to (a )?(report|sources)|"
                   r"may|might|could|considering|weighs?|mulls?|rumou?rs?|unconfirmed|speculat\w*|expected to|plans? to|in talks)\b|\?", re.I)
DENIAL = re.compile(r"\b(denies|denied|deny|refutes?|false report|fake|not true|retracts?|retracted|debunk(ed|s)?|walks? back|"
                    r"no plans? to|rejects? (the )?report|dismiss(es|ed)? (the )?report)\b", re.I)
UP = re.compile(r"\b(soar\w*|surg\w*|jump\w*|rall(y|ies|ied)|climb\w*|ris(e|es|ing)|rose|gain\w*|spik\w*|record high|all-time high|"
                r"rebound\w*|up \d)", re.I)
DOWN = re.compile(r"\b(plung\w*|tumbl\w*|crash\w*|slump\w*|fall\w*|fell|drop\w*|sink\w*|sank|slid(e|es)?|sell-?off|declin\w*|"
                  r"down \d|lows?\b)", re.I)
MONEY = re.compile(r"\$\s?(\d+(?:\.\d+)?)\s?(billion|bn|b|million|m|trillion|tn|k)?\b", re.I)


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _state(db: Session, now: datetime) -> tuple[Any, dict[str, Any]]:
    from app.models.exchange import ExSetting

    st = db.get(ExSetting, "radar.state")
    if st is None:
        st = ExSetting(key="radar.state", value={}, updated_at=now)
        db.add(st)
        db.flush()
    return st, dict(st.value or {})


def _save(st: Any, value: dict[str, Any], now: datetime) -> None:
    st.value = value
    st.updated_at = now


# ------------------------------------------------------------------ what an item says

def direction(text: str) -> str:
    up, down = bool(UP.search(text or "")), bool(DOWN.search(text or ""))
    return "up" if up and not down else "down" if down and not up else ""


def money(text: str) -> float | None:
    m = MONEY.search(text or "")
    if not m:
        return None
    mult = {"billion": 1e9, "bn": 1e9, "b": 1e9, "million": 1e6, "m": 1e6, "trillion": 1e12, "tn": 1e12, "k": 1e3}.get((m.group(2) or "").lower(), 1)
    return float(m.group(1)) * mult


def reading(title: str) -> dict[str, Any]:
    """What the headline asserts, in the few ways the radar compares items: direction, a sum, hedged or a denial."""
    out: dict[str, Any] = {}
    if d := direction(title):
        out["dir"] = d
    if (v := money(title)) is not None:
        out["usd"] = v
    if HEDGE.search(title or ""):
        out["hedged"] = True
    if DENIAL.search(title or ""):
        out["denial"] = True
    return out


def story_key(link: str) -> str:
    return "story:" + hashlib.sha1(link.encode()).hexdigest()[:24]


# ------------------------------------------------------------------ ingest

def _add(db: Session, key: str, now: datetime, **kw: Any) -> RdItem | None:
    if db.scalar(select(RdItem.id).where(RdItem.key == key)) is not None:
        return None
    it = RdItem(key=key, **kw)
    db.add(it)
    db.flush()
    _mention(db, it, now)
    return it


def _mention(db: Session, it: RdItem, now: datetime) -> None:
    for k in it.entities or []:
        e = db.scalar(select(RdEntity).where(RdEntity.key == k))
        if e is None:
            e = RdEntity(key=k, type=ent.type_of(k)[:12], name=ent.name_of(k)[:80], first_at=it.at, last_at=it.at, mentions=0)
            db.add(e)
            db.flush()
        e.mentions += 1
        e.last_at = max(_utc(e.last_at), _utc(it.at))  # type: ignore[type-var]
        e.first_at = min(_utc(e.first_at), _utc(it.at))  # type: ignore[type-var]
        if db.scalar(select(RdMention.id).where(RdMention.item_id == it.id, RdMention.entity_id == e.id)) is None:
            db.add(RdMention(item_id=it.id, entity_id=e.id, at=it.at))


def _community_reuse() -> bool:
    """Community Radar findings (Telegram topics and members' questions) feed the PC's embeddings and prompts only with COMMUNITY_AI_REUSE=on."""
    from app.community import ai_consent

    return ai_consent.reuse_on()


def ingest(db: Session, now: datetime) -> dict[str, int]:
    st, s = _state(db, now)
    got = Counter()
    # feed items: only those about markets, before the News Desk's 7-day purge removes them
    for row in db.scalars(select(NdStory).where(NdStory.id > int(s.get("story", 0))).order_by(NdStory.id).limit(INGEST_LIMIT)):
        s["story"] = row.id
        keys = ent.entities_of(row.title)
        if not (row.category in FINANCIAL or ent.strong(keys) or row.tier == 0):
            continue
        at = _utc(row.published_at) or _utc(row.created_at) or now
        if _add(db, story_key(row.link), now, kind="news", lane=row.category or "", source=row.source[:60], tier=int(row.tier), title=row.title[:300],
                url=row.link[:500], at=min(at, now), sector=ent.sector_of(keys, row.category), entities=keys, facts={**reading(row.title), "story": row.id}):
            got["news"] += 1
    # News Desk decisions: a follow-up marks its story; a measured market move is an item of its own
    for ev in db.scalars(select(NdEvent).where(NdEvent.first_seen >= now - timedelta(hours=48)).order_by(NdEvent.id).limit(INGEST_LIMIT)):
        link = ev.key.split(":", 1)[1] if ev.key.startswith(("story:", "update:")) else None
        if link:
            it = db.scalar(select(RdItem).where(RdItem.key == story_key(link)))
            if it is not None:
                f = dict(it.facts or {})
                new = {"event": ev.id, "released": ev.status == "released"}
                if ev.kind == "update" or ev.parent_id:
                    new["parent_event"] = ev.parent_id
                if any(f.get(k) != v for k, v in new.items()):
                    it.facts = {**f, **new}
                    if ev.kind == "update" or ev.parent_id:
                        it.kind = "update"
            continue
        keys = ent.entities_of(f"{ev.headline} {ev.title}", ev.facts)
        if _add(db, f"event:{ev.id}", now, kind="market", lane=ev.kind[:16], source="market data", tier=1, title=(ev.headline or ev.title)[:300],
                url=None, at=_utc(ev.first_seen) or now, sector=ent.sector_of(keys, ev.category), entities=keys,
                facts={**reading(ev.headline or ev.title), "event": ev.id}):
            got["market"] += 1
    # the AI editor's primary signals (read only: the radar never writes ed_*)
    for sg in db.scalars(select(EdSignal).where(EdSignal.id > int(s.get("signal", 0))).order_by(EdSignal.id).limit(INGEST_LIMIT)):
        s["signal"] = sg.id
        f = sg.facts or {}
        keys = ent.entities_of(sg.title, f)
        facts: dict[str, Any] = {**reading(sg.title), "signal": sg.id}
        if isinstance(f.get("pct"), (int, float)):
            facts["pct"] = float(f["pct"])
            facts["dir"] = "up" if f["pct"] > 0 else "down"
            facts["measured"] = True
        sector = "stocks" if sg.kind == "filing" else "crypto" if sg.kind == "exchange" else ent.sector_of(keys, None, f.get("cls"))
        if _add(db, f"signal:{sg.id}", now, kind="signal", lane=sg.kind[:16], source=sg.source[:60], tier=0 if sg.kind in ("filing", "exchange") else 1,
                title=sg.title[:300], url=sg.url, at=_utc(sg.at) or now, sector=sector, entities=keys, facts=facts):
            got["signal"] += 1
    for fd in db.scalars(select(TmFinding).where(TmFinding.id > int(s.get("finding", 0))).order_by(TmFinding.id).limit(INGEST_LIMIT)):
        s["finding"] = fd.id
        if fd.status == "rejected" or fd.kind in ("weekly", "original", "outcome", "research") or (fd.kind == "radar" and not _community_reuse()):  # outcome, research: the radar's own (claims, research)
            continue
        keys = ent.entities_of(f"{fd.subject} {fd.headline}", {"subject": fd.subject, **(fd.facts or {})})
        if _add(db, f"finding:{fd.id}", now, kind="finding", lane=fd.kind[:16], source="Terminal", tier=1 if fd.kind != "radar" else 3, title=fd.headline[:300],
                url=None, at=_utc(fd.found_at) or now, sector=ent.sector_of(keys, None, (fd.facts or {}).get("cls")), entities=keys,
                facts={**reading(fd.headline), "finding": fd.id}):
            got["finding"] += 1
    # Community Radar: one item per topic and day while it is busy (tier 3: what members say is a lead, never a fact)
    day = now.strftime("%Y%m%d")
    from app.community import ai_consent

    for t in (db.scalars(select(CommunityTopic).where(CommunityTopic.last_seen_at >= now - timedelta(days=1), CommunityTopic.canonical_id.is_(None),
                                                      CommunityTopic.count_24h >= 5)) if ai_consent.reuse_on() else []):  # COMMUNITY_AI_REUSE
        keys = ent.entities_of(f"{t.name} {' '.join(t.keywords or [])}")
        if _add(db, f"community:{t.id}:{day}", now, kind="community", lane=str(t.trend)[:16], source="Community", tier=3, title=t.name[:300], url=None,
                at=_utc(t.last_seen_at) or now, sector=ent.sector_of(keys), entities=keys, facts={"topic": t.id, "count_24h": t.count_24h}):
            got["community"] += 1
    _save(st, s, now)
    db.commit()
    return dict(got)


# ------------------------------------------------------------------ vectors on the PC

def embed(db: Session, now: datetime, settings: Any) -> dict[str, int]:
    got = asked = 0
    for it in db.scalars(select(RdItem).where(RdItem.vec_job.isnot(None)).limit(400)):
        how, out = pc.answer(db, it.vec_job)
        if how == "pending":
            continue
        if how == "pc" and isinstance(out, list) and out:
            from app.terminal.edmemory import encode

            it.vec = encode(pc.truncate(out))
            got += 1
        else:
            it.facts = {**(it.facts or {}), "vec_tries": int((it.facts or {}).get("vec_tries", 0)) + 1}
        it.vec_job = None
    db.commit()
    if pc.may_queue(db, now, settings):
        room = min(EMBED_PER_TICK, pc.MAX_EMBED_IN_FLIGHT - pc.in_flight(db, "intel.embed"))
        if room > 0:
            for it in db.scalars(select(RdItem).where(RdItem.vec.is_(None), RdItem.vec_job.is_(None), RdItem.at >= now - KEEP_VEC)
                                 .order_by(RdItem.at.desc()).limit(room * 2)):
                if asked >= room or int((it.facts or {}).get("vec_tries", 0)) >= 3:
                    continue
                job = pc.embed(db, it.id, it.title, now, settings)
                if job is None:
                    break
                it.vec_job = job.id
                asked += 1
            db.commit()
    return {"embedded": got, "asked": asked}


# ------------------------------------------------------------------ threads

def _vec(s: str | None) -> np.ndarray | None:
    from app.terminal.edmemory import decode

    return decode(s)


def text_similarity(a_title: str, a_vec: str | None, b_title: str, b_vec: str | None) -> float:
    """Vectors when both have one (blended with words, as the editor does); on words alone, the names are taken out first, so "Bitcoin
    jumps on ETF inflows" and "Bitcoin falls after hack" don't look alike just for saying Bitcoin (the load test of 2026-12-01 merged a
    whole day of unrelated Bitcoin headlines into one thread before this)."""
    from app.terminal.edmemory import lexical, similarity

    score, how = similarity(a_title, a_vec, b_title, b_vec)
    if how == "semantic":
        return score
    return round(min(1.0, 1.4 * lexical(ent.without_names(a_title), ent.without_names(b_title))), 3)


_RECENT: dict[tuple[int, int], list[RdItem]] = {}  # per pass: a thread's latest items (cleared when the thread changes, and each pass)


def _recent_titles(db: Session, th: RdThread, k: int = 6) -> list[RdItem]:
    key = (th.id, k)
    if key not in _RECENT:
        _RECENT[key] = list(db.scalars(select(RdItem).where(RdItem.thread_id == th.id).order_by(RdItem.at.desc()).limit(k)))
    return _RECENT[key]


def match(db: Session, it: RdItem, candidates: list[RdThread]) -> tuple[RdThread | None, float]:
    """The thread this item continues, and the score. Shared entities alone never join two stories (two Nvidia stories, its CEO's scandal
    and its earnings, are two threads): the words or the vector must agree too."""
    from app.newsdesk import newsworthy

    mine = set(ent.strong(it.entities or []))
    ev = newsworthy.event_of(it.title)
    best, top = None, 0.0
    for th in candidates:
        shared = mine & set(th.entities or [])
        if mine and not shared:
            continue
        recent = _recent_titles(db, th)
        text = max([text_similarity(it.title, it.vec, th.title, th.centroid)] + [text_similarity(it.title, it.vec, r.title, r.vec) for r in recent])
        text = max(text, _linked_without_words(it, th, recent, shared))
        if text < MIN_TEXT:
            continue
        overlap = len(shared) / max(1, min(3, len(mine))) if mine else 0.0
        gap_days = max(0.0, (_utc(it.at) - _utc(th.last_at)).total_seconds() / 86400)  # type: ignore[operator]
        same = any(newsworthy.same_event(ev, newsworthy.event_of(r.title)) for r in recent[:3])
        score = 0.6 * text + 0.3 * min(1.0, overlap) + 0.1 * math.exp(-gap_days / 7) + (0.12 if same else 0.0)
        if score > top:
            best, top = th, score
    return (best, round(top, 3)) if top >= JOIN else (None, round(top, 3))


def _measured(i: RdItem) -> bool:
    return bool((i.facts or {}).get("measured")) or i.kind == "market"


def _linked_without_words(it: RdItem, th: RdThread, recent: list[RdItem], shared: set[str]) -> float:
    """Two links that share no words but belong together (0.5 = enough to join on entities and time; 0 = no such link):
    - a measured market move and a story about the same asset within 3 hours of each other (either way round);
    - a primary filing or exchange notice from a company whose story is developing (its main subject, active in the last 48 hours)."""
    assets = {e for e in shared if ent.type_of(e) in ("asset", "company")}
    if not assets:
        return 0.0
    at = _utc(it.at)
    for r in recent:
        if abs((at - _utc(r.at)).total_seconds()) <= 3 * 3600 and _measured(it) != _measured(r) and set(r.entities or []) & assets:  # type: ignore[operator]
            return 0.5
    if it.tier == 0 and it.kind == "signal" and (th.entities or [None])[0] in assets and at - _utc(th.last_at) <= timedelta(hours=48):  # type: ignore[operator]
        return 0.5
    return 0.0


def _centroid(old: str | None, n_old: int, new: str | None) -> str | None:
    from app.terminal.edmemory import encode

    a, b = _vec(old), _vec(new)
    if b is None:
        return old
    if a is None or a.shape != b.shape:
        return new
    return encode(list((a * n_old + b) / (n_old + 1)))


def _what_changed(db: Session, th: RdThread, it: RdItem) -> str:
    from app.newsdesk import newsworthy

    before = [r for r in _recent_titles(db, th, 12) if r.id != it.id]
    if not before:
        return ""
    lanes = {r.kind for r in before}
    if it.kind == "signal" and "signal" not in lanes:
        return f"first primary signal: {it.lane or 'signal'} ({it.source})"
    if it.kind == "market" and "market" not in lanes and "signal" not in lanes:
        return "the market moved on it"
    if it.tier == 0 and all(r.tier > 0 for r in before):
        return f"first official / primary source: {it.source}"
    if (it.facts or {}).get("denial"):
        return f"denial: {it.title[:120]}"
    told = newsworthy.development(newsworthy.event_of(it.title), [newsworthy.event_of(r.title) for r in before], it.title)
    return told


def _state_of(th: RdThread, now: datetime) -> str:
    last, first = _utc(th.last_at), _utc(th.first_at)
    span_h = (last - first).total_seconds() / 3600  # type: ignore[operator]
    idle_h = (now - last).total_seconds() / 3600  # type: ignore[operator]
    if idle_h > 72:
        return "dormant"
    if span_h >= 72 and th.items_n >= 6:
        return "established"
    if span_h >= 6 and th.items_n >= 3 and idle_h <= 24:
        return "developing"
    return "emerging"


def _refresh(db: Session, th: RdThread, now: datetime) -> None:
    items = list(db.scalars(select(RdItem).where(RdItem.thread_id == th.id).order_by(RdItem.at)))
    if not items:
        return
    th.items_n = len(items)
    th.sources_n = len({(i.source or i.kind).lower() for i in items})
    th.first_at, th.last_at = items[0].at, max(i.at for i in items)
    counts = Counter(k for i in items for k in ent.strong(i.entities or []))
    themes = Counter(k for i in items for k in (i.entities or []) if k not in counts)
    th.entities = [k for k, _ in counts.most_common(5)] + [k for k, n in themes.most_common(2) if n >= 2]
    lead: dict[str, str] = {}
    for i in items:
        lead.setdefault(i.kind, _utc(i.at).isoformat())  # type: ignore[union-attr]
    th.lead = lead
    best = min(items, key=lambda i: (i.tier, i.at))
    th.title = best.title
    sectors = Counter(i.sector for i in items)
    th.sector = sectors.most_common(1)[0][0]
    th.state = _state_of(th, now)


def thread(db: Session, now: datetime) -> dict[str, int]:
    """Join new items to threads (oldest first). An item waits up to 20 minutes for its vector, then goes on words alone."""
    joined = started = 0
    _RECENT.clear()
    waiting = list(db.scalars(select(RdItem).where(RdItem.thread_id.is_(None)).order_by(RdItem.at).limit(400)))
    touched: set[int] = set()
    for it in waiting:
        if it.vec is None and it.vec_job is not None and now - _utc(it.created_at) < WAIT_FOR_VEC:  # type: ignore[operator]
            continue
        if (not it.entities and it.kind == "news") or it.kind == "market":
            # nothing to follow it by, or the desk's own market data (hourly liquidations, moves): a reading, not a story. Kept on the
            # radar, never threaded (replay: a liquidation series became a "story" whose "development" was a new hourly sum)
            it.thread_id = 0
            continue
        cands = list(db.scalars(select(RdThread).where(RdThread.last_at >= _utc(it.at) - THREAD_LOOKBACK, RdThread.state != "dormant")  # type: ignore[operator]
                                .order_by(RdThread.last_at.desc()).limit(300)))
        th, score = match(db, it, cands)
        if th is None:
            th = RdThread(title=it.title, state="emerging", sector=it.sector, entities=list(it.entities or [])[:6], centroid=it.vec, first_at=it.at,
                          last_at=it.at, items_n=0, sources_n=0, lead={}, changes=[])
            db.add(th)
            db.flush()
            started += 1
        else:
            joined += 1
            what = _what_changed(db, th, it)
            if what:
                th.changes = (list(th.changes or []) + [{"at": _utc(it.at).isoformat(), "item": it.id, "what": what[:200]}])[-30:]  # type: ignore[union-attr]
            th.centroid = _centroid(th.centroid, th.items_n, it.vec)
        it.thread_id = th.id
        it.facts = {**(it.facts or {}), "match": score}
        for key in [k for k in _RECENT if k[0] == th.id]:
            del _RECENT[key]  # the thread just changed
        db.flush()
        _refresh(db, th, now)
        touched.add(th.id)
    # states age even without new items
    for th in db.scalars(select(RdThread).where(RdThread.state != "dormant", RdThread.last_at < now - timedelta(hours=24))):
        if th.id not in touched:
            th.state = _state_of(th, now)
    db.commit()
    return {"joined": joined, "started": started, "touched": len(touched)}


# ------------------------------------------------------------------ retention

def prune(db: Session, now: datetime) -> dict[str, int]:
    old = now - KEEP
    gone = [i for i in db.scalars(select(RdItem.id).where(RdItem.at < old))]
    if gone:
        db.execute(delete(RdMention).where(RdMention.item_id.in_(gone)))
        db.execute(delete(RdItem).where(RdItem.id.in_(gone)))
    unvec = db.execute(update(RdItem).where(RdItem.at < now - KEEP_VEC, RdItem.vec.isnot(None)).values(vec=None)
                       .execution_options(synchronize_session=False)).rowcount  # type: ignore[attr-defined]
    th = db.execute(delete(RdThread).where(RdThread.last_at < old)).rowcount  # type: ignore[attr-defined]
    cx = db.execute(delete(RdContradiction).where(RdContradiction.created_at < old)).rowcount  # type: ignore[attr-defined]
    db.commit()
    return {"items": len(gone), "vectors": int(unvec or 0), "threads": int(th or 0), "contradictions": int(cx or 0)}
