"""The fast wire as scheduled jobs (2026-12-19): continuous discovery with its state in the database. Shadow: it stores drafts, never publishes.

    intel.wire       every minute: liquidations; every 2: market moves and the board; every 15: price records
    intel.wire_docs  every minute: the official feeds that are due
    intel.wire_crypto  every minute: crypto feeds and status pages; every 3: exchange notices (Upbit answers 429 to more); every 5 to 15: votes, filings, the chain, search leads (app.intel.crypto)
    intel.wire_slow  every 10 minutes: SEC filings; every 6 hours: fixings and the US close (apart, so they never hold up an announcement)

State (one ex_settings row per job, so a restart or another server carries on where this one stopped):
    due        when each lane runs next                         seen / found   documents already handled / when each was first seen
    passes     the last pass, and since when they were unbroken  left           what was read and not used, with the reason (last 200)
Recovery: a document stays unseen until it is handled, so after an outage everything published meanwhile (up to LOOKBACK) is still picked up;
its label still goes by its own time, so late news is never called JUST IN. Liquidations re-read their last hour. A lane that fails waits one
interval longer each time and never holds up the others; a failure of the whole job backs off in the scheduler.

Latency is kept on every draft: event_at (the publisher's time, or the bar in which a move passed its line), found_at, drafted_at. Only events
that happened while the job was running without a break count (`live`): the first pass finds old news and says nothing about speed."""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.intel import crypto as CR
from app.intel import liquidations as LQ
from app.intel import markets as MK
from app.intel import official as OF
from app.intel import wire as W
from app.models.investigations import InvCase, InvDraft

log = logging.getLogger(__name__)
LOOKBACK = timedelta(hours=72)
BREAK = timedelta(minutes=10)  # passes further apart than this: the watch was interrupted
LANES = {"fast": {"liquidations": 60, "market": 120, "records": 900}, "docs": {"official": 60}, "slow": {"filings": 600, "daily": 21600},
         "crypto": {"exchanges": 180, "crypto": 60, "votes": 600, "crypto_filings": 300, "rules": 900, "chain": 900, "leads": 900}}
KEY = {"fast": "intel.wire", "docs": "intel.wire_docs", "slow": "intel.wire_slow", "crypto": "intel.wire_crypto"}
PER_PASS, PASS_S = 12, 45.0  # a pass stops starting documents after this long: the feeds are read again before the rest of a backlog
SEARCH: Any = None  # search(q), rest() and read(urls, seconds), set by scripts/intel_newsroom.py; None elsewhere
_LOCAL: dict[str, Any] = {}  # this process's venue clients and liquidation tape; rebuilt after a restart


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _tools(kind: str, make_fetch: Callable[[], Any]) -> dict[str, Any]:
    t = _LOCAL.get(kind)
    if t is None:
        from app.intel import tools_adapter as TA

        f = make_fetch()
        r = MK.Router(f)
        r.photo = TA.Ctx(f).photo  # type: ignore[attr-defined]
        t = _LOCAL[kind] = {"fetch": f, "router": r, "search": SEARCH, "tape": LQ.Tape(f, now=_now(), back=timedelta(minutes=62)), "lock": threading.Lock()}
    return t


def channel_ask(db: Session, settings: Any) -> Callable[[str, str, dict[str, Any]], Any]:
    """The caption model through the intel channel (kind intel.think, answered by the Spark's worker). The same question always finds its own
    job, so a pass asks, raises Waiting, and a later pass reads the answer. No worker, or no answer yet: the document simply stays in line."""
    from app.intel import router
    from app.intel.investigate import think_worker_online
    from app.models.intel import IntelJob

    def ask(system: str, user: str, schema: dict[str, Any]) -> Any:
        key = "wire:" + hashlib.sha256(f"{system}\n{user}".encode()).hexdigest()[:40]
        job = db.scalar(select(IntelJob).where(IntelJob.kind == "intel.think", IntelJob.key == key).order_by(IntelJob.id.desc()).limit(1))
        if job is not None and job.status == "done" and job.result_by == "pc" and job.result:
            return dict(job.result.get("output") or {})
        if job is not None and job.status not in ("done", "failed", "expired"):
            raise OF.Waiting("asked")
        if job is not None and job.status == "failed":
            raise RuntimeError("the worker could not answer")
        if think_worker_online(db, _now(), settings):
            router.enqueue(db, "intel.think", {"system": system, "user": user, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}], "tools": [],
                                               "schema": schema, "mode": "write", "text": "wire caption"}, "bulk", key=key, settings=settings)
        raise OF.Waiting("no worker" if job is None else "asked again")

    return ask


def _market(t: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    return W.market_finds(t["router"], now) + W.board_finds(t["router"], t["router"].snapshot(), now)


def _liquidations(t: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    t["tape"].poll(now)
    return W.liquidation_finds(t["tape"], now)


def _official(t: dict[str, Any], st: dict[str, Any], now: datetime, ask: Any, all_feeds: tuple[OF.Feed, ...] | None = None, more: list[dict[str, Any]] | None = None) -> Iterator[dict[str, Any]]:
    due = st.setdefault("feeds", {})
    feeds = tuple(f for f in (OF.FEEDS if all_feeds is None else all_feeds) if now >= _dt(due.get(f.key)))
    items, errors = OF.poll(t["fetch"], now, back=LOOKBACK, seen=set(st["seen"]), feeds=feeds)
    for f in feeds:
        bad = f.key in errors
        count = st.setdefault("fails", {})
        fails = int(count.get(f.key) or 0) + 1 if bad else 0
        count[f.key] = fails
        due[f.key] = (now + timedelta(seconds=min(f.every * (1 + fails), 3600) - 5)).isoformat()
    st["errors"] = {**{k: v for k, v in (st.get("errors") or {}).items() if k not in {f.key for f in feeds}}, **errors}
    yield from _documents(t, st, now, ask, items + (more or []))


def _documents(t: dict[str, Any], st: dict[str, Any], now: datetime, ask: Any, items: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Queue what is new (with the moment it was first seen), then read and caption the waiting documents one at a time, each stored before the
    next is read: what has just been published first, then any backlog in the order it was published."""
    q = st.setdefault("queue", {})
    for i in items:
        q.setdefault(OF.uid(i), {**{k: i[k] for k in ("title", "url", "summary", "timed", "ticker", "name", "document") if k in i}, "at": i["at"].isoformat(), "feed": i["feed"].key, "found": _now().isoformat()})
    for u in [u for u, x in q.items() if now - _dt(x["at"]) > LOOKBACK]:
        q.pop(u)
    feeds = {**CR.BY_KEY, **{f.key: f for f in OF.FEEDS}}
    t0 = _now()
    for u, x in sorted(q.items(), key=lambda kv: (now - _dt(kv[1]["at"]) > W.JUST_IN, kv[1]["at"]))[:PER_PASS]:
        if (_now() - t0).total_seconds() > PASS_S:
            break
        f = feeds.get(x["feed"]) or (OF.Feed(x["feed"], f"{x['name']} 8-K, SEC", x["url"], "sec_edgar", "", topic="crypto" if x.get("document") else "") if x["feed"].startswith("8k:") else None)
        if f is None:  # a feed that has been removed since
            q.pop(u)
            continue
        seen: set[str] = set()
        finds, left, _ = W.official_finds(t["fetch"], now, ask, seen=seen, items=[{**x, "at": _dt(x["at"]), "found": _dt(x["found"]), "feed": f}])
        if seen:  # handled; otherwise the model hasn't answered and it keeps its place
            q.pop(u)
            st["seen"] = [*st["seen"], u][-4000:]
        st["left"] = [*(st.get("left") or []), *({**y, "read_at": _now().isoformat()} for y in left)][-200:]
        yield from finds


def _crypto(t: dict[str, Any], st: dict[str, Any], now: datetime, ask: Any) -> Iterator[dict[str, Any]]:
    more, bad = CR.incidents(t["fetch"], now, LOOKBACK, set(st["seen"]))
    errors = st.setdefault("errors", {})
    for k in [k for k in errors if k.startswith("st:")]:
        errors.pop(k)
    errors.update(bad)
    yield from _official(t, st, now, ask, CR.FEEDS, more)


def _exchanges(t: dict[str, Any], st: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    finds, bad = CR.exchange_finds(t["fetch"], now, LOOKBACK)
    st["errors"] = {**{k: v for k, v in (st.get("errors") or {}).items() if not k.startswith("ex:")}, **bad}
    return finds


def _leads(t: dict[str, Any], st: dict[str, Any], now: datetime, ask: Any) -> Iterator[dict[str, Any]]:
    if t["search"] is not None:  # only where this machine has the search engine (the Spark)
        yield from _documents(t, st, now, ask, CR.leads(t["search"], st, now, LOOKBACK, set(st["seen"])))


def _filings(t: dict[str, Any], st: dict[str, Any], now: datetime, ask: Any) -> Iterator[dict[str, Any]]:
    subs = OF.submissions(t["fetch"])
    if not subs:
        raise RuntimeError("no company's filing list could be read")
    yield from _documents(t, st, now, ask, OF.eightk_items(subs, now, back=LOOKBACK, seen=set(st["seen"])))
    yield from W.filing_finds(t["fetch"], now, back=LOOKBACK, subs=subs)


def _dt(s: Any) -> datetime:
    return datetime.fromisoformat(s) if s else datetime.min.replace(tzinfo=timezone.utc)


def run(kind: str, db: Session, settings: Any = None, *, ask: Any = None, make_fetch: Callable[[], Any] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """One pass of a job (a key of KEY). Never publishes. `ask` is the caption model; None = through the intel channel."""
    from app.growth import primary
    from app.terminal.signals import _setting

    if str(getattr(settings, "intel_wire", "off") or "off") == "off":
        return {"skipped": "intel_wire off"}
    t = _tools(kind, make_fetch or primary.Fetch)
    with t["lock"]:
        now = now or _now()
        row, st = _setting(db, KEY[kind], now)
        db.commit()  # the reads below take seconds: no transaction is held open over them
        st.setdefault("seen", [])
        p = st.setdefault("passes", {})
        if not p.get("last") or now - _dt(p["last"]) > BREAK:
            p["since"] = now.isoformat()  # the watch starts here, or started again after a break
            p["breaks"] = int(p.get("breaks") or 0) + (1 if p.get("last") else 0)
        ask = ask or channel_ask(db, settings)
        lanes: dict[str, Callable[[], Iterable[dict[str, Any]]]] = {
            "liquidations": lambda: _liquidations(t, now), "market": lambda: _market(t, now), "records": lambda: W.record_finds(t["router"], now),
            "official": lambda: _official(t, st, now, ask), "filings": lambda: _filings(t, st, now, ask),
            "daily": lambda: W.official_record_finds(t["fetch"], now) + W.us_close_find(t["router"], now),
            "exchanges": lambda: _exchanges(t, st, now), "crypto": lambda: _crypto(t, st, now, ask), "leads": lambda: _leads(t, st, now, ask),
            "votes": lambda: _documents(t, st, now, ask, CR.votes(t["fetch"], now, LOOKBACK, set(st["seen"]))),
            "crypto_filings": lambda: _documents(t, st, now, ask, CR.filings(t["fetch"], now, LOOKBACK, set(st["seen"]))),
            "rules": lambda: _documents(t, st, now, ask, CR.rules(t["fetch"], now, LOOKBACK, set(st["seen"])) + CR.sanctions(t["fetch"], now, LOOKBACK, set(st["seen"]))),
            "chain": lambda: CR.difficulty_finds(t["fetch"], now, LOOKBACK)}
        health, made = st.setdefault("lanes", {}), []
        for lane, every in LANES[kind].items():
            h = health.setdefault(lane, {"fails": 0})
            if now < _dt(h.get("due")):
                continue
            t0 = _now()
            try:
                for f in lanes[lane]():
                    try:
                        if kind == "crypto" and not W.already(db, f, now):
                            f["market"] = CR.reaction(t["router"], f, now)
                        d = W.store(db, f, t["router"], _now(), settings, since=_dt(p["since"]))
                    except Exception as e:  # noqa: BLE001 - and one find failing never loses the next
                        db.rollback()
                        log.warning("wire: %s not stored: %s: %s", f["key"], type(e).__name__, e)
                        continue
                    if d is not None:
                        made.append(d.id)
                h.update(fails=0, ok_at=_now().isoformat(), error="")
            except Exception as e:  # noqa: BLE001 - one lane failing never stops the others
                db.rollback()
                h.update(fails=h["fails"] + 1, error=f"{type(e).__name__}: {e}"[:200])
                log.warning("wire: %s failed: %s", lane, h["error"])
            h["seconds"] = round((_now() - t0).total_seconds(), 1)
            h["due"] = (now + timedelta(seconds=min(every * (1 + h["fails"]), 6 * every) - 5)).isoformat()
        p["last"] = now.isoformat()
        st["venues"] = t["router"].status()
        row, _ = _setting(db, KEY[kind], now)
        row.value, row.updated_at = st, _now()
        db.commit()
        return {"drafts": made, "lanes": {k: {"ok": not health[k]["fails"], "s": health[k].get("seconds")} for k in health}, "waiting": len(st.get("queue") or {})}


# --- latency --------------------------------------------------------------------------------------------------------------------------


def _pct(v: list[float], q: float) -> float | None:
    v = sorted(v)
    return round(v[min(len(v) - 1, int(q * len(v)))], 1) if v else None


def latency(db: Session, now: datetime | None = None, hours: float = 24) -> dict[str, Any]:
    """Seconds from event to detection and from detection to draft, per kind of news. Only events seen live with a real time of their own count
    toward detection; every draft counts toward drafting."""
    now = now or _now()
    rows: dict[str, dict[str, list[float]]] = {}
    for m in db.scalars(select(InvDraft.chart_meta).join(InvCase, InvCase.id == InvDraft.case_id).where(InvCase.origin == "wire", InvCase.opened_at >= now - timedelta(hours=hours))):
        if not (m or {}).get("drafted_at"):
            continue
        ev, found, made = (_dt(m[k]) for k in ("event_at", "found_at", "drafted_at"))
        for k in (str(m.get("kind_of_news") or ""), "all"):
            r = rows.setdefault(k, {"detect": [], "draft": []})
            r["draft"].append((made - found).total_seconds())
            if m.get("live"):
                r["detect"].append((found - ev).total_seconds())
    return {k: {"drafts": len(r["draft"]), "live": len(r["detect"]), "detect_p50": _pct(r["detect"], 0.5), "detect_p95": _pct(r["detect"], 0.95),
                "draft_p50": _pct(r["draft"], 0.5), "draft_p95": _pct(r["draft"], 0.95)} for k, r in sorted(rows.items())}


def specs(settings: Any, *, ask: Any = None, make_fetch: Callable[[], Any] | None = None) -> list[Any]:
    """The scheduler's jobs, for production (app.jobs) and for the local shadow newsroom alike. [] while INTEL_WIRE is off."""
    import asyncio

    from app.scheduler.scheduler import JobSpec

    if str(getattr(settings, "intel_wire", "off") or "off") == "off":
        return []

    def job(kind: str) -> Any:
        async def go(ctx: Any) -> dict[str, Any]:
            return await asyncio.to_thread(run, kind, ctx.db, settings, ask=ask, make_fetch=make_fetch)

        return go

    return [JobSpec("intel.wire", "Wire: markets (shadow)", "Every minute: forced liquidations, market moves shown by two venues, the crypto board and price records, stored as drafts with "
                    "their picture and licence verdict. Never publishes", 60, job("fast"), initial_delay_seconds=20, timeout_seconds=600, own_lane=True, max_backoff_seconds=600),
            JobSpec("intel.wire_docs", "Wire: announcements (shadow)", "Every minute: central banks, regulators, statistics offices, companies and SEC filings; one factual line each, "
                    "checked against its document. Never publishes", 60, job("docs"), initial_delay_seconds=25, timeout_seconds=1200, own_lane=True, max_backoff_seconds=600),
            JobSpec("intel.wire_slow", "Wire: filings and fixings (shadow)", "Every minute, and works when something is due: SEC filings every 10 minutes, official fixings and the US close every "
                    "6 hours. Never publishes", 60, job("slow"), initial_delay_seconds=40, timeout_seconds=1200, own_lane=True, max_backoff_seconds=600),
            JobSpec("intel.wire_crypto", "Wire: crypto (shadow)", "Every minute: protocols, network incidents and regulators; every 3: exchange listings and delistings; every 5 to 15: DAO votes, "
                    "SEC filings about crypto, sanctions, the chain and search leads. Never publishes", 60, job("crypto"), initial_delay_seconds=50, timeout_seconds=1200, own_lane=True, max_backoff_seconds=600)]


__all__ = ["KEY", "LANES", "channel_ask", "latency", "run", "specs"]
