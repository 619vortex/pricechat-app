"""The fast wire as scheduled jobs (2026-12-19): continuous discovery with its state in the database. Shadow: it stores drafts, never publishes.

    intel.wire       every minute: liquidations; every 2: market moves and the board; every 15: price records
    intel.wire_docs  every minute: the official feeds that are due
    intel.wire_crypto  every minute: crypto feeds and status pages; every 3: exchange notices (Upbit answers 429 to more); every 5 to 15: votes, filings, the chain, search leads (app.intel.crypto)
    intel.wire_discover  every 5 minutes: every US-listed company's filings; every 10: insiders' trades and new large holders; every 15: new quarters against
                     the company's history; every 6 hours: futures positioning (app.intel.edgar, app.intel.positioning)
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

import re
import hashlib
import logging
import threading
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.intel import crypto as CR
from app.intel import edgar as ED
from app.intel import liquidations as LQ
from app.intel import markets as MK
from app.intel import official as OF
from app.intel import positioning as PO
from app.intel import wire as W
from app.models.investigations import InvCase, InvDraft

log = logging.getLogger(__name__)
LOOKBACK = timedelta(hours=72)
BREAK = timedelta(minutes=10)  # passes further apart than this: the watch was interrupted
LANES = {"fast": {"liquidations": 60, "market": 120, "records": 900}, "docs": {"official": 60}, "slow": {"filings": 600, "daily": 21600},
         "crypto": {"exchanges": 180, "crypto": 60, "votes": 600, "crypto_filings": 300, "rules": 900, "chain": 900, "leads": 900},
         "discover": {"insider_history": 86400, "companies": 300, "insiders": 600, "stakes": 600, "quarters": 900, "positions": 21600}}  # the history first: without it no purchase is "the most since"
KEY = {"fast": "intel.wire", "docs": "intel.wire_docs", "slow": "intel.wire_slow", "crypto": "intel.wire_crypto", "discover": "intel.wire_discover"}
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


def _recheck(t: dict[str, Any], db: Session, now: datetime) -> dict[str, int]:
    """Stories held for corroboration: read the company's results release again; verified when it agrees, rejected when it never comes."""
    from app.intel import editorial as ED

    def one(c: Any) -> dict[str, Any] | None:
        ev = (c.finding or {}).get("evidence") or {}
        if not ev.get("cik") or not ev.get("period_end") or not ev.get("revenue"):
            return None
        try:
            subs = t["fetch"].json(f"https://data.sec.gov/submissions/CIK{int(ev['cik']):010d}.json")
        except Exception:  # noqa: BLE001 - asked again next pass
            return None
        rel = ED.find_release(t["fetch"], subs, int(ev["cik"]), ev["period_end"], datetime.fromisoformat(c.trigger["at"]))
        return ED.corroborate(ev, rel[0], rel[1]) if rel else {"ok": False, "note": "no results release found yet"}

    return ED.recheck(db, now, one)


def _filings(t: dict[str, Any], st: dict[str, Any], now: datetime, ask: Any) -> Iterator[dict[str, Any]]:
    subs = OF.submissions(t["fetch"])
    if not subs:
        raise RuntimeError("no company's filing list could be read")
    yield from _documents(t, st, now, ask, OF.eightk_items(subs, now, back=LOOKBACK, seen=set(st["seen"])))
    yield from W.filing_finds(t["fetch"], now, back=LOOKBACK, subs=subs)


# --- every company's filings ------------------------------------------------------------------------------------------------------------


def _universe(t: dict[str, Any]) -> dict[int, tuple[int, str, str]]:
    got = t.get("universe")
    if got is None or _now() - got[0] > timedelta(hours=24):
        got = t["universe"] = (_now(), ED.universe(t["fetch"]))
    return got[1]


def _new(t: dict[str, Any], st: dict[str, Any], form: str, now: datetime, keep: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
    """Filings of a form not handled yet, newest first, one row each. `upto` moves only when a pass has handled everything (_handled)."""
    last = st.setdefault("upto", {}).get(form)
    upto = max(_dt(last) - timedelta(minutes=20), now - LOOKBACK) if last else now - LOOKBACK
    rows = {r["accn"]: r for r in ED.since_outage(t["fetch"], form, upto, now, set(st.setdefault("filings", []))) if keep(r)}
    return sorted(rows.values(), key=lambda r: r["at"] or upto, reverse=True)


def _handled(st: dict[str, Any], accn: str) -> None:
    st["filings"] = [*st["filings"], accn][-9000:]


def _companies(t: dict[str, Any], st: dict[str, Any], now: datetime, ask: Any) -> Iterator[dict[str, Any]]:
    uni, seen = _universe(t), set()
    rows = _new(t, st, "8-K", now, lambda r: ED.wanted(r, uni))
    its = ED.items(t["fetch"], rows, uni, seen)
    for a in seen:
        _handled(st, a)
    if len(rows) <= 40:
        st["upto"]["8-K"] = now.isoformat()
    tick = {x[1]: c for c, x in uni.items()}
    for f in _documents(t, st, now, ask, its):
        yield _with_background(t, f, tick.get(f["trigger"].get("ticker") or ""))


def current(chart: dict[str, Any], at: datetime, days: int = 60) -> bool:
    """Whether a chart's last figure is recent enough to stand beside news of `at`: its period ended no more than `days` before."""
    rows = chart.get("rows") or []
    try:
        last = datetime.fromisoformat(str(rows[-1][0])[:10]).date()
    except (IndexError, ValueError):
        return False
    return 0 <= (at.date() - last).days <= days


def _with_background(t: dict[str, Any], f: dict[str, Any], cik: int | None) -> dict[str, Any]:
    """The company's own figures beside its news: a line of context, and a chart where no photograph or logo shows the company."""
    if cik and f["trigger"].get("kind") == "filing":
        try:
            b = ED.background(t["fetch"], cik, f["trigger"].get("name") or "")
        except Exception as e:  # noqa: BLE001 - the story stands without it
            log.info("wire: no background for %s: %s", cik, type(e).__name__)
            b = None
        place = _universe(t).get(cik, (None,))[0]
        f["evidence"] = {**f["evidence"], "place": place}
        if b:
            name = f["trigger"].get("name") or ""
            said = re.search(rf"(?i)\b{re.escape(name)}\b", f.get("text") or "") if name else None  # BlackBerry, as it writes itself
            f["context"] = b["line"].replace(name, said[0], 1) if said else b["line"]
            about = any(w in f["evidence"].get("title", "") for w in ("results", "acquisition"))
            if not f["trigger"].get("chart") and about and current(b["chart"], f["at"]):
                # Only beside news about the figures, and only when it holds them: a revenue chart beside a chief executive's departure said
                # nothing, and one ending a quarter before the results told showed $10.6 billion beside a headline of $12.5 billion.
                f["trigger"] = {**f["trigger"], "chart": {**b["chart"], "spare": False}}
    return f


def _insiders(t: dict[str, Any], st: dict[str, Any], db: Session, now: datetime) -> Iterator[dict[str, Any]]:
    from app.growth import store

    uni = _universe(t)
    rows = _new(t, st, "4", now, lambda r: r["role"] in ("Issuer", "") and uni.get(r["cik"], (10**6,))[0] <= ED.MIDDLE)
    buys = [{**b, "day": _dt(b["day"]).date() if "T" in b["day"] else datetime.fromisoformat(b["day"]).date()} for b in st.get("buys") or []]
    t0, filed = _now(), st.get("first_filed") or {}
    for r in reversed(rows):  # as they were filed
        if (_now() - t0).total_seconds() > 400:
            return
        text = ED.submission(t["fetch"], r)
        _handled(st, r["accn"])
        r["at"] = r["at"] or ED.accepted(text)
        f4 = ED.form4(text)
        if f4 is None or r["at"] is None or now - r["at"] > LOOKBACK:
            continue
        f = ED.insider_find(f4, r, [b for b in buys if b["cik"] == f4["cik"]], store.load(db, ED.insider_series(f4["cik"])) if f4["buys"] else [],
                            datetime.fromisoformat(d).date() if (d := filed.get(str(f4["cik"]))) else None, uni)
        usd = sum(x[2] for x in f4["buys"])
        if usd and f4["owners"]:
            buys.append({"cik": f4["cik"], "who": f4["owners"][0][0], "usd": usd, "day": max(x[0] for x in f4["buys"])})
        st["buys"] = [{**b, "day": b["day"].isoformat()} for b in buys if (now.date() - b["day"]).days <= ED.WINDOW]
        if f:
            yield _with_background(t, f, f4["cik"])
    st["upto"]["4"] = now.isoformat()


def _stakes(t: dict[str, Any], st: dict[str, Any], now: datetime) -> Iterator[dict[str, Any]]:
    for r in reversed(_new(t, st, "SCHEDULE 13D", now, lambda r: True)):
        text = ED.submission(t["fetch"], r)
        _handled(st, r["accn"])
        if (f := ED.stake(text, r, _universe(t))):
            cik = next((c for c, x in _universe(t).items() if x[1] == f["trigger"]["ticker"]), None)
            yield _with_background(t, f, cik)
    st["upto"]["SCHEDULE 13D"] = now.isoformat()
    uni = _universe(t)
    for r in reversed(_new(t, st, "SCHEDULE 13D/A", now, lambda r: r["role"] == "Subject" and uni.get(r["cik"], (10**6,))[0] <= ED.MIDDLE)):
        text = ED.submission(t["fetch"], r)
        each = ED.holdings(text)
        before = ED.earlier(t["fetch"], r["cik"], r["accn"], ED.holder_name(max(each)[1])) if each else None
        _handled(st, r["accn"])
        if (f := ED.moved(text, r, uni, before)):
            yield _with_background(t, f, r["cik"])
    st["upto"]["SCHEDULE 13D/A"] = now.isoformat()


def _quarters(t: dict[str, Any], st: dict[str, Any], now: datetime) -> Iterator[dict[str, Any]]:
    uni = _universe(t)
    for form in ("10-Q", "10-K"):
        for r in reversed(_new(t, st, form, now, lambda r: uni.get(r["cik"], (10**6,))[0] <= 2000)):
            if r["at"] is None:
                ED.complete(t["fetch"], r)
            if r["at"] is None or now - r["at"] < timedelta(minutes=20):  # the SEC's figures follow the filing by some minutes
                continue
            f = ED.quarter_find(t["fetch"], r, form, uni)
            _handled(st, r["accn"])
            if f:
                yield f
        st["upto"][form] = (now - timedelta(minutes=30)).isoformat()


def _insider_history(t: dict[str, Any], st: dict[str, Any], db: Session, now: datetime) -> list[dict[str, Any]]:
    """The SEC's insider data set, a quarter at a time and each read once, back five years: days on which a company's insiders bought $100,000 or more."""
    from app.growth import store

    uni, have = {ED.insider_series(c) for c, x in _universe(t).items() if x[0] <= ED.MIDDLE}, st.setdefault("quarters", [])
    if "first_filed" not in st:  # read before the first filings were kept: once more
        have.clear()
    filed = st.setdefault("first_filed", {})
    y, q = now.year, (now.month + 2) // 3
    for _ in range(21):
        y, q = (y, q - 1) if q > 1 else (y - 1, 4)
        name = f"{y}q{q}"
        if name in have:
            continue
        try:
            rows, firsts = ED.past_purchases(t["fetch"], name)
        except Exception as e:  # noqa: BLE001 - the newest quarter appears some weeks after its end
            log.info("wire: insider data %s: %s", name, type(e).__name__)
            continue
        for c, d in firsts.items():
            if ED.insider_series(c) in uni and d.isoformat() < filed.get(str(c), "9"):
                filed[str(c)] = d.isoformat()
        by: dict[str, list[Any]] = {"ins:all": []}
        total: dict[Any, float] = {}
        for s, d, v in rows:
            if s in uni and v >= 100_000:
                by.setdefault(s, []).append((d, v))
                total[d] = total.get(d, 0.0) + v
        by["ins:all"] = [(d, v) for d, v in total.items() if d >= datetime(y, 3 * q - 2, 1).date()]
        for s, p in by.items():
            store.upsert(db, s, p, "sec_edgar")
        db.commit()
        have.append(name)
    return []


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
            "chain": lambda: CR.difficulty_finds(t["fetch"], now, LOOKBACK),
            "companies": lambda: _companies(t, st, now, ask), "insiders": lambda: _insiders(t, st, db, now), "stakes": lambda: _stakes(t, st, now), "quarters": lambda: _quarters(t, st, now),
            "positions": lambda: PO.finds(t["fetch"], now), "insider_history": lambda: _insider_history(t, st, db, now)}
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
            wait = min(every * (1 + h["fails"]), 6 * every) if h["fails"] or lane != "companies" or not st.get("queue") else 60  # documents still waiting are read on the next pass
            h["due"] = (now + timedelta(seconds=wait - 5)).isoformat()
        if "filings" in LANES[kind]:
            try:
                st["corroboration"] = _recheck(t, db, now)
            except Exception as e:  # noqa: BLE001
                db.rollback()
                log.warning("wire: corroboration recheck failed: %s: %s", type(e).__name__, e)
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
            JobSpec("intel.wire_discover", "Wire: discovery (shadow)", "Every minute, and works when something is due: filings of every US-listed company, insiders' trades, new large holders, quarters that "
                    "break a company's own history, futures positioning. Never publishes", 60, job("discover"), initial_delay_seconds=60, timeout_seconds=1800, own_lane=True, max_backoff_seconds=600),
            JobSpec("intel.wire_crypto", "Wire: crypto (shadow)", "Every minute: protocols, network incidents and regulators; every 3: exchange listings and delistings; every 5 to 15: DAO votes, "
                    "SEC filings about crypto, sanctions, the chain and search leads. Never publishes", 60, job("crypto"), initial_delay_seconds=50, timeout_seconds=1200, own_lane=True, max_backoff_seconds=600)]


__all__ = ["KEY", "LANES", "channel_ask", "latency", "run", "specs"]
