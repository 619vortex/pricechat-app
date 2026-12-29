"""Pulse candidates (owner, 2026-12-03), run by the newsdesk.pulse job while PULSE_MODE is shadow or approval.

Inputs (our permitted, non-Telegram sources only): Trending Topics' topics (their own score and growth), the Intelligence Radar's early
themes, News Desk events the Terminal's relevance filters skipped for the markets channel, and the owner's manual submissions (dashboard
or the owner-only /pulse command, investigated by app/pulse/investigate). Inputs that tell the same story (checks.same_event) are ONE
candidate with one unified score and a stage (app/pulse/ranking).

Per candidate, in order, each step logged with its reason (pl_decisions):
1. scope (app/pulse/scope): in scope, or excluded and why;
2. verification (app/pulse/verify): 2 independent reliable outlets or 1 primary source; signals never count. Sources come from the inputs
   and from the News Desk's own stories that tell the same event;
3. draft (app/pulse/draft): our words through every existing accuracy gate (the proposed headline is shown before verification too, from
   the rules writer; the model writer only once verified); a draft that fails is held with the reason;
4. the adaptive limit (app/pulse/limits): publish now, wait, or skip;
5. shadow: record "would publish at" and never send anything. approval: queue the draft (picture + caption) for the owner; only the
   owner's approval sends it (app/pulse/publish). No mode publishes automatically.
Coverage: covered (we posted it in any lane), missed (verified, in scope, not posted within MISS_HOURS), skipped (why); and detection to
(would-)publication minutes.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent, NdPost, NdStory, NdTelegramPost
from app.models.pulse import PlCandidate, PlDecision
from app.pulse import limits, modes, ranking, scope
from app.pulse import verify as pv

logger = logging.getLogger(__name__)

WINDOW = timedelta(hours=12)  # inputs newer than this are followed
FOLLOW = timedelta(hours=24)  # a candidate is decided on for this long after it was first seen
WAIT_MAX = timedelta(hours=6)  # waiting longer than this after verification: skipped (stale)
MISS_HOURS = 3  # verified and in scope, not posted by any lane within this many hours: missed
GROWTH_POINTS = 48
MODEL_DRAFTS_PER_DAY = 20  # the model writer's own daily cap for Pulse drafts
COUNTED = ("delivered", "publishing", "uncertain")
FINAL = ("published", "rejected", "skipped", "would_publish")
MANUAL_SOURCE = "Telegram News (manual)"
MANUAL_MOMENTUM = ranking.MANUAL_MOMENTUM
# a manual link from one of these is a reliable outlet; any other site is a signal until an outlet or a primary source backs it
DOMAINS = {"reuters.com": "Reuters", "apnews.com": "AP", "bbc.co.uk": "BBC", "bbc.com": "BBC", "bloomberg.com": "Bloomberg", "ft.com": "Financial Times",
           "wsj.com": "Wall Street Journal", "cnbc.com": "CNBC", "nytimes.com": "New York Times", "theguardian.com": "The Guardian",
           "aljazeera.com": "Al Jazeera", "axios.com": "Axios", "politico.com": "Politico", "washingtonpost.com": "Washington Post",
           "economist.com": "The Economist", "npr.org": "NPR", "dw.com": "DW", "france24.com": "France 24", "nikkei.com": "Nikkei Asia",
           "coindesk.com": "CoinDesk", "theblock.co": "The Block", "decrypt.co": "Decrypt", "techcrunch.com": "TechCrunch", "theverge.com": "The Verge",
           "arstechnica.com": "Ars Technica", "wired.com": "Wired", "nature.com": "Nature", "science.org": "Science", "marketwatch.com": "MarketWatch",
           "fortune.com": "Fortune", "forbes.com": "Forbes", "businessinsider.com": "Business Insider", "cnn.com": "CNN", "nbcnews.com": "NBC News",
           "cbsnews.com": "CBS News", "abcnews.go.com": "ABC News", "skynews.com": "Sky News", "news.sky.com": "Sky News", "afp.com": "AFP"}


def _aware(d: datetime | None) -> datetime | None:
    return None if d is None else (d if d.tzinfo else d.replace(tzinfo=timezone.utc))


def log(db: Session, c: PlCandidate | None, kind: str, ok: bool, reason: str, now: datetime, **inputs: Any) -> None:
    db.add(PlDecision(candidate_id=c.id if c is not None else None, at=now, kind=kind, ok=ok, reason=reason[:2000], inputs=inputs))


def outlet_for(url: str | None) -> str | None:
    host = (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    return next((v for k, v in DOMAINS.items() if host == k or host.endswith("." + k)), None)


# ------------------------------------------------------------------ one story, many inputs

class Stories:
    """The active candidates, found by any input's key or by telling the same event."""

    def __init__(self, db: Session, now: datetime) -> None:
        self.db, self.now = db, now
        self.rows = list(db.scalars(select(PlCandidate).where(PlCandidate.last_seen >= now - FOLLOW)))
        self.by_key: dict[str, PlCandidate] = {}
        for c in self.rows:
            self.by_key[c.key] = c
            for o in c.origins or []:
                self.by_key[str(o.get("key"))] = c

    def find(self, key: str, title: str) -> PlCandidate | None:
        from app.newsdesk import checks

        if key in self.by_key:
            return self.by_key[key]
        mine = checks.tokens(title)
        for c in self.rows:
            if c.status in ("published", "rejected"):
                continue
            if len(mine & checks.tokens(c.title)) >= 2 and checks.same_event(title, c.title):
                return c
        return None

    def upsert(self, key: str, origin: str, title: str, *, momentum: float, sources: list[dict[str, Any]], first_seen: datetime | None = None,
               summary: str = "") -> PlCandidate:
        now = self.now
        c = self.find(key, title)
        if c is None:
            c = PlCandidate(key=key[:200], origin=origin, title=title[:300], summary=summary or "", category="", momentum=0.0, peak=0.0, growth=[],
                            origins=[], score=0.0, stage="", why="", independent=0, investigation={}, sources=[], first_seen=first_seen or now,
                            last_seen=now, verified_by=[], draft={}, decision={}, covered_by={}, status="watching", coverage="open",
                            created_at=now, updated_at=now)
            self.db.add(c)
            self.rows.append(c)
        elif first_seen is not None and _aware(first_seen) < _aware(c.first_seen):  # type: ignore[operator]
            c.first_seen = first_seen
        self.by_key[key] = c
        origins = [o for o in (c.origins or []) if o.get("key") != key]
        origins.append({"origin": origin, "key": key[:200], "momentum": round(float(momentum), 1), "at": now.isoformat(), "title": title[:200]})
        c.origins = origins[-12:]
        if summary and not c.summary:
            c.summary = summary
        c.last_seen = now
        c.momentum = max(float(o.get("momentum") or 0) for o in c.origins)
        c.peak = max(float(c.peak or 0), c.momentum)
        c.sources = merge_sources(list(c.sources or []), sources)
        return c


def merge_sources(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    old = [dict(s) for s in old]
    index = {(str(s.get("name") or "").lower(), str(s.get("url") or "")): s for s in old}
    seen = set(index)
    for s in new:
        k = (str(s.get("name") or "").lower(), str(s.get("url") or ""))
        if k in index:  # the same report again: keep what it adds (the article's own summary from the desk's feed)
            for x in ("title", "summary"):
                if s.get(x) and not index[k].get(x):
                    index[k][x] = s[x]
            continue
        if k not in seen and (s.get("name") or s.get("url")):
            seen.add(k)
            old.append({x: s.get(x) for x in ("name", "url", "kind", "title", "summary", "at", "reliable") if s.get(x) not in (None, "")})
    return old[:24]


def from_trending(st: Stories) -> int:
    from app.models.trending import TtTopic

    n = 0
    for t in st.db.scalars(select(TtTopic).where(TtTopic.last_seen >= st.now - WINDOW, TtTopic.status != "dismissed").order_by(TtTopic.score.desc()).limit(40)):
        srcs = []
        for s in t.sources or []:
            kind = "primary" if s.get("source") == "status" else "outlet" if s.get("reliable") and s.get("source") == "news" else "signal"
            srcs.append({"name": s.get("outlet") or s.get("source"), "url": s.get("url"), "kind": kind, "title": s.get("title"), "at": s.get("at")})
        st.upsert(f"tt:{t.key}", "trending", t.title, momentum=float(t.score or 0), sources=srcs, first_seen=_aware(t.first_seen))
        n += 1
    return n


def from_radar(st: Stories) -> int:
    from app.models.radar import RdEarly, RdItem

    n = 0
    for e in st.db.scalars(select(RdEarly).where(RdEarly.detected_at >= st.now - WINDOW, RdEarly.status.in_(("watching", "useful")))):
        srcs = []
        for ev in e.evidence or []:
            item = st.db.get(RdItem, int(ev["item"])) if str(ev.get("item") or "").isdigit() else None
            tier = int(ev.get("tier", 2))
            srcs.append({"name": ev.get("source"), "url": item.url if item is not None else None, "title": ev.get("title"), "at": ev.get("at"),
                         "kind": "primary" if tier == 0 else "outlet" if tier in (1, 2) and ev.get("kind") in ("news", "update") else "signal"})
        st.upsert(f"rd:{e.id}", "radar", e.title, momentum=min(100.0, float(e.strength or 0) * 100), sources=srcs, first_seen=_aware(e.first_at or e.detected_at))
        n += 1
    return n


def from_desk(st: Stories) -> int:
    """Events the Terminal's relevance filters kept off the markets channel ("market-first: ..."), not the market moves it leaves to the
    market lane."""
    n = 0
    for ev in st.db.scalars(select(NdEvent).where(NdEvent.created_at >= st.now - WINDOW, NdEvent.tg_status == "skipped", NdEvent.kind.in_(("news", "update")))):
        note = ev.tg_note or ""
        if not note.startswith("market-first:") or "market lane covers" in note:
            continue
        srcs = [{"name": s.get("name"), "url": s.get("url"), "kind": "outlet", "title": ev.title, "at": s.get("at")} for s in ev.sources or []]
        st.upsert(f"nd:{ev.id}", "desk", ev.title, momentum=min(100.0, float(ev.virality or 0)), sources=srcs, summary=ev.summary or "",
                  first_seen=_aware(ev.first_seen or ev.created_at))
        n += 1
    return n


def manual_sources(link: str | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"name": MANUAL_SOURCE, "kind": "signal"}]
    if link:
        host = (urlparse(link).hostname or "").lower().removeprefix("www.")
        name = outlet_for(link)
        if name:
            out.append({"name": name, "url": link, "kind": "outlet"})
        else:
            out.append({"name": host or link[:60], "url": link, "kind": "primary" if host and pv.PRIMARY_URL.search(host) else "signal"})
    return out


def submit(db: Session, now: datetime, *, headline: str = "", link: str | None = None, note: str | None = None, via: str = "dashboard") -> PlCandidate:
    """A manual "seen in Telegram News" submission: a candidate like any other, through the same verification (joined to an existing
    story when it tells the same event)."""
    headline = " ".join((headline or "").split())[:300]
    link = (link or "").strip()[:500] or None
    if not headline and not link:
        raise ValueError("a headline or a link is needed")
    key = "manual:" + hashlib.sha1((link or headline).lower().encode()).hexdigest()[:20]
    st = Stories(db, now)
    c = st.upsert(key, "manual", headline or link or "", momentum=MANUAL_MOMENTUM, sources=manual_sources(link))
    if c.origin == "manual":
        c.link = link
    c.note = (note or "")[:1000] or c.note
    db.flush()
    log(db, c, "submit", True, f"submitted via {via}" + (f": {link}" if link else ""), now)
    db.commit()
    return c


def corroborate(c: PlCandidate, now: datetime, stories: list[NdStory]) -> int:
    """The News Desk's own stories (its feeds, with their tiers) that tell the same event become sources."""
    from app.newsdesk import checks

    mine = checks.tokens(c.title)
    add = []
    for s in stories:
        if len(mine & checks.tokens(s.title)) < 2 or not checks.same_event(c.title, s.title):
            continue
        add.append({"name": s.source, "url": s.link, "title": s.title, "summary": (s.summary or "")[:400], "at": (_aware(s.published_at or s.created_at) or now).isoformat(),
                    "kind": "primary" if s.tier == 0 else "outlet"})
    before = len(c.sources or [])
    if add:
        c.sources = merge_sources(list(c.sources or []), add)
    return len(c.sources or []) - before


def independent_names(c: PlCandidate) -> list[str]:
    by: dict[str, str] = {}
    for s in c.sources or []:
        if pv.kind_of(s) in ("outlet", "primary"):
            by.setdefault(pv.owner_of(s), str(s.get("name") or ""))
    return list(by.values())


def rank(c: PlCandidate, now: datetime) -> None:
    """The unified score, the stage and why, from the story's signals (app/pulse/ranking)."""
    names = independent_names(c)
    c.independent = len(names)
    g = list(c.growth or [])
    if not g or g[-1][1] != c.momentum or (len(g[-1]) > 2 and g[-1][2] != c.independent) or datetime.fromisoformat(g[-1][0]) <= now - timedelta(minutes=30):
        g.append([now.isoformat(), c.momentum, c.independent])
    c.growth = g[-GROWTH_POINTS:]
    r = ranking.rates(c.growth, now)
    origins = [str(o.get("origin")) for o in c.origins or []]
    maj = ranking.majors(names)
    c.stage = ranking.stage(c.independent, maj, r, _aware(c.first_seen), now)  # type: ignore[arg-type]
    c.score = ranking.score([float(o.get("momentum") or 0) for o in c.origins or []] or [c.momentum], c.independent, len(set(origins)), r)
    c.why = ranking.why(c.stage, c.independent, names, maj, r, origins, c.momentum)


def signals_of(c: PlCandidate, now: datetime) -> dict[str, Any]:
    r = ranking.rates(list(c.growth or []), now)
    names = independent_names(c)
    return {"independent": len(names), "independent_names": names, "majors": ranking.majors(names), "inputs": sorted({str(o.get("origin")) for o in c.origins or []}),
            "momentum_per_hour": round(r.m1, 1), "momentum_per_hour_before": round(r.m0, 1), "new_sources_per_hour": r.r1,
            "new_sources_per_hour_before": r.r0, "new_sources_2h": r.new_2h,
            "signals": sorted({str(s.get("name")) for s in c.sources or [] if pv.kind_of(s) == "signal"})}


# ------------------------------------------------------------------ load and coverage

def load(db: Session, now: datetime, mode: str) -> limits.Load:
    def count(since: datetime) -> int:
        return int(db.scalar(select(func.count()).select_from(NdTelegramPost).where(NdTelegramPost.status.in_(COUNTED), NdTelegramPost.created_at >= since)) or 0)

    def hyp(since: datetime) -> int:  # shadow: Pulse's would-be posts count toward the load as if they had gone out
        return int(db.scalar(select(func.count()).select_from(PlCandidate).where(PlCandidate.would_publish_at >= since)) or 0) if mode == "shadow" else 0

    def pulse(since: datetime) -> int:
        real = int(db.scalar(select(func.count()).select_from(NdTelegramPost).where(NdTelegramPost.status.in_(COUNTED), NdTelegramPost.created_at >= since,
                                                                                    NdTelegramPost.story_link.like("pulse:%"))) or 0)
        return real + hyp(since)

    last_real = _aware(db.scalar(select(func.max(NdTelegramPost.created_at)).where(NdTelegramPost.status.in_(COUNTED))))
    last_hyp = _aware(db.scalar(select(func.max(PlCandidate.would_publish_at)))) if mode == "shadow" else None
    last = max([d for d in (last_real, last_hyp) if d is not None], default=None)
    return limits.Load(last_1h=count(now - timedelta(hours=1)) + hyp(now - timedelta(hours=1)),
                       last_3h=count(now - timedelta(hours=3)) + hyp(now - timedelta(hours=3)),
                       last_24h=count(now - timedelta(hours=24)) + hyp(now - timedelta(hours=24)),
                       pulse_3h=pulse(now - timedelta(hours=3)), pulse_24h=pulse(now - timedelta(hours=24)),
                       minutes_since_last=round((now - last).total_seconds() / 60, 1) if last is not None else None)


def posted(db: Session, since: datetime) -> list[dict[str, Any]]:
    """Everything any lane posted since: the channel (each lane) and X (News Desk, Trending)."""
    from app.models.trending import TtPost
    from app.pulse.metrics import lane_of

    out = []
    for p in db.scalars(select(NdTelegramPost).where(NdTelegramPost.status.in_(COUNTED), NdTelegramPost.created_at >= since)):
        out.append({"where": "telegram", "lane": lane_of(p), "at": _aware(p.delivered_at or p.created_at), "titles": [p.headline, p.title], "post": p.id})
    for p in db.scalars(select(NdPost).where(NdPost.status == "published", NdPost.created_at >= since)):
        out.append({"where": "x", "lane": "x_desk", "at": _aware(p.updated_at or p.created_at), "titles": [p.text.split("\n")[0]], "post": p.id})
    for p in db.scalars(select(TtPost).where(TtPost.status == "published", TtPost.created_at >= since)):
        out.append({"where": "x", "lane": "x_trending", "at": _aware(p.published_at or p.created_at), "titles": [p.text.split("\n")[0]], "post": p.id})
    return out


def coverage(db: Session, now: datetime, cands: list[PlCandidate]) -> None:
    from app.newsdesk import checks

    done = sorted(posted(db, now - FOLLOW - timedelta(hours=6)), key=lambda p: p["at"])
    for c in cands:
        if c.coverage == "covered":
            continue
        if c.status == "published" and c.published_at is not None:
            c.coverage, c.coverage_reason = "covered", "Pulse published it"
            c.covered_by = {"lane": "pulse", "where": "telegram", "at": _aware(c.published_at).isoformat(), "post": c.tg_post_id}  # type: ignore[union-attr]
            c.lead_minutes = round((_aware(c.published_at) - _aware(c.first_seen)).total_seconds() / 60, 1)  # type: ignore[operator]
            continue
        start = _aware(c.first_seen) - timedelta(hours=2)  # type: ignore[operator]
        hit = next((p for p in done if p["at"] and p["at"] >= start and any(t and checks.same_event(c.title, t) for t in p["titles"])), None)
        if hit is not None:
            c.coverage, c.coverage_reason = "covered", f"posted by {hit['lane']} ({hit['where']})"
            c.covered_by = {"lane": hit["lane"], "where": hit["where"], "at": hit["at"].isoformat(), "post": hit["post"]}
            continue
        if not c.scope_ok and c.scope_reason:
            c.coverage, c.coverage_reason = "skipped", c.scope_reason[:300]
        elif c.status == "rejected":
            c.coverage, c.coverage_reason = "skipped", "rejected by the owner"
        elif c.status == "skipped":
            c.coverage, c.coverage_reason = "skipped", (c.hold_reason or (c.decision or {}).get("reason") or "skipped")[:300]
        elif c.verified and c.scope_ok and c.verified_at is not None and _aware(c.verified_at) <= now - timedelta(hours=MISS_HOURS):  # type: ignore[operator]
            c.coverage, c.coverage_reason = "missed", f"verified and in scope, not posted by any lane within {MISS_HOURS} hours"
        else:
            c.coverage, c.coverage_reason = "open", ""


# ------------------------------------------------------------------ the pass

def _model_drafts_today(db: Session, now: datetime) -> int:
    from app.pulse.metrics import state_row

    return int(((state_row(db).state or {}).get("model_drafts") or {}).get(now.date().isoformat(), 0))


def _count_model_draft(db: Session, now: datetime) -> None:
    from app.pulse.metrics import set_state

    set_state(db, model_drafts={now.date().isoformat(): _model_drafts_today(db, now) + 1})


async def redraft(db: Session, settings: Any, c: PlCandidate, now: datetime) -> dict[str, Any]:
    """The proposed headline. Before verification: the rules writer (free). Once verified: the model writer within its daily cap."""
    from app.pulse import draft

    # owner 2026-12-03: "No additional spending": the paid model writer only when PULSE_MODEL_DRAFTS=on; otherwise the rules writer
    use_model = str(getattr(settings, "pulse_model_drafts", "off")) == "on" and bool(c.verified) and _model_drafts_today(db, now) < MODEL_DRAFTS_PER_DAY
    d = await draft.make(settings, c, use_model=use_model)
    if d.get("writer") == "model":
        _count_model_draft(db, now)
    d["n_sources"] = len(c.sources or [])
    d["verified"] = bool(c.verified)
    c.draft = d
    log(db, c, "draft", bool(d["ok"]), d["reason"] or f"draft ready ({d['writer']})", now, writer=d["writer"])
    return d


def assess(c: PlCandidate, now: datetime, stories: list[NdStory], db: Session) -> dict[str, Any]:
    """Scope and verification (no network, no sending): also used by the /pulse investigation."""
    sc = scope.classify(c.title, c.summary)
    if bool(sc["ok"]) != bool(c.scope_ok) or sc["reason"] != c.scope_reason:
        log(db, c, "scope", bool(sc["ok"]), sc["reason"], now, category=sc.get("category"))
    c.scope_ok, c.scope_reason, c.category = bool(sc["ok"]), sc["reason"][:300], sc.get("category") or c.category or ""
    corroborate(c, now, stories)
    v = pv.verify(list(c.sources or []))
    if v["reason"] != c.verify_reason:
        log(db, c, "verify", bool(v["verified"]), v["reason"], now, outlets=v["outlets"], signals=v["signals"])
    c.verify_reason = v["reason"][:300]
    if v["verified"] and not c.verified:
        c.verified, c.verified_at = True, now
    if v["verified"]:
        c.verified_by = [{"how": v["how"], "by": v["by"]}]
    rank(c, now)
    return v


async def step(db: Session, settings: Any, c: PlCandidate, now: datetime, mode: str, perf: dict[str, Any] | None, stories: list[NdStory]) -> None:
    """One candidate through scope, verification, draft, the limit and the mode's action. Never sends anything."""
    if c.status in FINAL or c.status == "awaiting_approval":
        rank(c, now)
        return
    if _aware(c.first_seen) < now - FOLLOW and c.status != "waiting":  # type: ignore[operator]
        c.status = "skipped"
        c.hold_reason = c.hold_reason or "expired: not ready within 24 hours"
        return
    assess(c, now, stories, db)
    if not c.scope_ok:
        c.status = "out_of_scope"
        return
    d = c.draft or {}
    stale = int(d.get("n_sources") or 0) != len(c.sources or []) or bool(d.get("verified")) != bool(c.verified)
    has_lead = any(pv.kind_of(s) in ("outlet", "primary") for s in c.sources or [])
    if has_lead and (not d.get("text") or (stale and c.status in ("watching", "held", "out_of_scope"))):
        await redraft(db, settings, c, now)  # the proposed headline: first, or again when new sources arrived or it was verified
    if not c.verified:
        c.status = "watching"
        return
    if not (c.draft or {}).get("ok"):
        c.status, c.hold_reason = "held", (c.draft or {}).get("reason") or "no draft yet"
        return
    if c.status == "waiting" and c.verified_at is not None and _aware(c.verified_at) < now - WAIT_MAX:  # type: ignore[operator]
        c.status, c.hold_reason = "skipped", f"waited over {int(WAIT_MAX.total_seconds() // 3600)} hours for room on the channel: stale"
        log(db, c, "limit", False, c.hold_reason, now)
        return
    dec = limits.decide(float(c.score), load(db, now, mode), perf)
    c.decision = {k: dec[k] for k in ("ok", "action", "reason", "need", "strength")} | {"at": now.isoformat()}
    log(db, c, "limit", bool(dec["ok"]), dec["reason"], now, **dec["inputs"])
    if dec["action"] == "skip":
        c.status, c.hold_reason = "skipped", dec["reason"]
        return
    if not dec["ok"]:
        c.status = "waiting"
        return
    if mode == "shadow":
        c.status, c.would_publish_at = "would_publish", now
        c.lead_minutes = round((now - _aware(c.first_seen)).total_seconds() / 60, 1)  # type: ignore[operator]
        logger.info("pulse SHADOW: would publish candidate %s now: %s", c.id, (c.draft.get("text") or "")[:120])
        return
    if mode == "approval":
        from app.pulse import draft

        png, meta = await draft.fetch_picture(c.draft.get("text") or "", c, now=now)
        c.image_png = png
        c.draft = {**c.draft, "image": meta}
        c.status, c.queued_at = "awaiting_approval", now
        shown = {"chart": " with a V4 chart", "photo": " with a licensed photo", "link_preview": " with the article's preview"}.get(str(meta.get("kind")),
                                                                                                                                 " (no picture yet: it can't be sent without one)")
        log(db, c, "queue", True, "queued for the owner's approval" + shown, now)
        await _owner_preview(db, settings, c, now)


async def _owner_preview(db: Session, settings: Any, c: PlCandidate, now: datetime) -> None:
    """Optional private preview to the owner's chat (alerts.owner_chat): never the channel."""
    from app import alerts

    try:
        db.commit()
        await alerts.notify_owner(db, f"pulse:queued:{c.id}", f"📡 Telegram Pulse: ready for your approval in Admin › Telegram Pulse\n\n{c.draft.get('text')}",
                                  settings=settings, now=now, cooldown=False)
    except Exception as e:  # noqa: BLE001 - a preview is optional
        db.rollback()
        logger.info("pulse: owner preview not sent (%s)", type(e).__name__)


async def tick(db: Session, settings: Any, now: datetime) -> dict[str, Any]:
    """The newsdesk.pulse job. Off: nothing. Shadow / approval: compute and record; this function has no Telegram client and cannot send."""
    from app.pulse import metrics

    m = modes.mode(settings)
    if m == "off":
        return {"mode": "off"}
    out: dict[str, Any] = {"mode": m}
    st = Stories(db, now)
    for name, fn in (("trending", from_trending), ("radar", from_radar), ("desk", from_desk)):
        try:
            out[name] = fn(st)
            db.flush()
        except Exception as e:  # noqa: BLE001 - one input failing never stops the others
            db.rollback()
            st = Stories(db, now)
            out[f"{name}_error"] = type(e).__name__
            logger.warning("pulse: %s input failed (%s)", name, type(e).__name__)
    db.commit()
    stories = list(db.scalars(select(NdStory).where(NdStory.created_at >= now - WINDOW)))
    perf = metrics.performance(db, now) if modes.own_metrics(settings) else None
    active = list(db.scalars(select(PlCandidate).where(PlCandidate.last_seen >= now - FOLLOW)))
    for c in active:
        rank(c, now)
    for c in sorted(active, key=lambda c: -(c.score or 0)):  # the strongest first: it claims the room on the channel
        try:
            await step(db, settings, c, now, m, perf, stories)
            db.commit()
        except Exception as e:  # noqa: BLE001
            db.rollback()
            logger.warning("pulse: candidate %s not processed (%s: %s)", c.id, type(e).__name__, str(e)[:200])
    recent = list(db.scalars(select(PlCandidate).where(PlCandidate.first_seen >= now - FOLLOW - timedelta(hours=24))))
    coverage(db, now, recent)
    metrics.set_state(db, last_run=now.isoformat(), last_mode=m)
    db.commit()
    out["candidates"] = len(active)
    out["by_status"] = {s: n for s, n in db.execute(select(PlCandidate.status, func.count()).group_by(PlCandidate.status)).all()}
    return out
