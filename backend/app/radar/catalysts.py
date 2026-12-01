"""R8 of the Intelligence Radar: the Catalyst Radar (owner, 2026-12-01 overnight brief).

An upcoming financial events calendar, from official sources first:
- central banks:       the Federal Reserve's FOMC meeting calendar (federalreserve.gov, parsed from its official page);
- economic releases:   the BEA's release dates (GDP, personal income and outlays with the PCE price index, trade; apps.bea.gov JSON);
- regulatory deadlines and promised dates: open claims with a deadline from the claim tracker (an SEC decision, a launch date);
- crypto events:       dated exchange notices (listings, delistings, maintenance) from the AI editor's primary signals (read only);
- earnings:            dated earnings announcements reported in the news (marked "reported, not official": no free official earnings
                       calendar exists; the BLS and the ECB block or script their calendars, see docs).
Each catalyst is connected to the narratives about its subjects, carries what was expected (the claims and narrative about it, never a
licensed consensus number) and, once it has happened, what actually followed (on-record reports within a day, and the measured move of
the related instruments). Read and compare only: nothing is published.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.radar import RdCatalyst, RdClaim, RdItem, RdNarrative
from app.radar import entities as ent

FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
BEA_URL = "https://apps.bea.gov/API/signup/release_dates.json"
UA = "Mozilla/5.0 (compatible; calendar-reader/1.0)"
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
BEA_SUBJECTS = {"Gross Domestic Product": ["theme:GDP"], "Personal Income and Outlays": ["theme:Inflation", "theme:GDP"],
                "U.S. International Trade in Goods and Services": ["theme:Trade", "theme:Tariffs"]}
MACRO_INSTRUMENTS = ("SPX", "BTC", "GOLD")
DATED = re.compile(r"\b(on|from|at|by)\s+(?P<d>(20\d\d-\d\d-\d\d)|((jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(,?\s+20\d\d)?))", re.I)
EXCHANGE_EVENT = re.compile(r"\b(list|listing|delist|delisting|maintenance|upgrade|hard fork|airdrop|unlock|launch(es)?|trading (starts|begins))\b", re.I)
EARNINGS = re.compile(r"\b(earnings|results|quarterly report)\b", re.I)


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ official parsers

def parse_fomc(html: str) -> list[dict[str, Any]]:
    """FOMC meetings from the Fed's calendar page: one per meeting, dated on its second day (the decision, 2:00 pm ET = 19:00 UTC), with
    "projections" for the starred meetings (a Summary of Economic Projections)."""
    out: list[dict[str, Any]] = []
    heads = [(m.start(), int(m.group(1))) for m in re.finditer(r"(\d{4}) FOMC Meetings", html)]
    for i, (pos, year) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else pos + 25000
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html[pos:end]))
        text = text.split("Back to Top")[0].split("Last Update")[0]  # the page's footer is not the calendar
        for m in re.finditer(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)(?:/(January|February|March|April|May|June|July|August|September|October|November|December))?\s+(\d{1,2})-(\d{1,2})(\*)?", text):
            month = MONTHS.index((m.group(2) or m.group(1)).lower()) + 1
            day = int(m.group(4))
            # "Note: A two-day meeting is scheduled for January 25-26, 2028": a date with its own year belongs to that year (tentative)
            own = re.match(r",\s*(20\d\d)", text[m.end():m.end() + 8])
            yr = int(own.group(1)) if own else year
            strategy = "strategy meeting" in text[max(0, m.start() - 40):m.start()].lower()
            try:
                at = datetime(yr, month, day, 19, 0, tzinfo=timezone.utc)
            except ValueError:
                continue
            label = "FOMC monetary policy strategy meeting" if strategy else "FOMC decision"
            out.append({"key": f"fomc:{at:%Y-%m-%d}", "kind": "central_bank",
                        "title": f"{label} ({m.group(0).rstrip('*')}, {yr})" + (" with projections" if m.group(5) else "") + (" (tentative)" if own else ""),
                        "at": at, "source": "Federal Reserve", "source_url": FOMC_URL, "official": True, "entities": ["inst:Fed", "theme:Rates"]})
    seen: dict[str, dict[str, Any]] = {}
    for c in out:
        seen.setdefault(c["key"], c)
    return sorted(seen.values(), key=lambda c: c["at"])


def parse_bea(body: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for name, info in (body or {}).items():
        if not isinstance(info, dict) or name not in BEA_SUBJECTS:
            continue  # the file's own notes, and the releases markets don't trade on (satellite accounts, county data)
        for raw in sorted(set(info.get("release_dates") or [])):
            try:
                at = datetime.fromisoformat(str(raw))
            except ValueError:
                continue
            out.append({"key": f"bea:{name[:40]}:{at:%Y-%m-%dT%H%M}", "kind": "economic", "title": f"BEA: {name}", "at": _utc(at), "source": "BEA",
                        "source_url": "https://www.bea.gov/news/schedule", "official": True, "entities": BEA_SUBJECTS.get(name, ["theme:GDP"])})
    return out


async def fetch_official(client: Any) -> dict[str, Any]:
    """Read the official calendars (free public pages). Each source on its own: one failing never stops the others."""
    got: dict[str, Any] = {"events": [], "sources": {}}
    for name, url, parse in (("Federal Reserve", FOMC_URL, lambda r: parse_fomc(r.text)), ("BEA", BEA_URL, lambda r: parse_bea(r.json()))):
        try:
            r = await client.get(url, headers={"User-Agent": UA}, timeout=20)
            r.raise_for_status()
            ev = parse(r)
            got["events"] += ev
            got["sources"][name] = {"ok": True, "events": len(ev)}
        except Exception as e:  # noqa: BLE001 - a calendar page down or changed: say so, keep the rest
            got["sources"][name] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"}
    return got


# ------------------------------------------------------------------ derived catalysts (Terminal's own data)

def _date_in(text: str, ref: datetime) -> datetime | None:
    m = DATED.search(text or "")
    if not m:
        return None
    d = m.group("d").replace(".", "")
    try:
        if re.match(r"20\d\d-\d\d-\d\d", d):
            return datetime.fromisoformat(d).replace(hour=12, tzinfo=timezone.utc)
        parts = re.match(r"([a-z]+)\s+(\d{1,2})(?:,?\s+(20\d\d))?", d, re.I)
        mo = next(i for i, n in enumerate(MONTHS, 1) if n.startswith(parts.group(1).lower()[:3]))  # type: ignore[union-attr]
        yr = int(parts.group(3)) if parts.group(3) else ref.year  # type: ignore[union-attr]
        at = datetime(yr, mo, int(parts.group(2)), 12, tzinfo=timezone.utc)  # type: ignore[union-attr]
        if not parts.group(3) and at < ref - timedelta(days=30):  # type: ignore[union-attr]
            at = at.replace(year=yr + 1)
        return at
    except (ValueError, StopIteration, AttributeError):
        return None


def derived(db: Session, now: datetime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in db.scalars(select(RdClaim).where(RdClaim.status.in_(("open", "delayed")), RdClaim.deadline.isnot(None))):
        dl = _utc(c.deadline)
        if dl is None or dl < now - timedelta(days=2) or dl > now + timedelta(days=120):
            continue
        out.append({"key": f"claim:{c.id}", "kind": "regulatory" if ent.type_of(c.speaker_key) == "inst" else "deadline", "title": f"Deadline: {c.claim[:180]}",
                    "at": dl, "source": f"claim by {c.speaker}", "source_url": (c.source or {}).get("url"), "official": False,
                    "entities": list(dict.fromkeys([c.speaker_key, *(c.subject or [])]))[:5], "claim_id": c.id})
    for it in db.scalars(select(RdItem).where(RdItem.at >= now - timedelta(days=14))):
        if it.kind == "signal" and it.lane == "exchange" and EXCHANGE_EVENT.search(it.title):
            at = _date_in(it.title, _utc(it.at))  # type: ignore[arg-type]
            if at and now - timedelta(days=2) <= at <= now + timedelta(days=90):
                out.append({"key": f"exch:{it.key}", "kind": "crypto", "title": it.title[:200], "at": at, "source": it.source, "source_url": it.url,
                            "official": True, "entities": it.entities or []})
        elif it.kind in ("news", "update") and EARNINGS.search(it.title) and any(ent.type_of(e) == "company" for e in it.entities or []):
            at = _date_in(it.title, _utc(it.at))  # type: ignore[arg-type]
            if at and now - timedelta(days=2) <= at <= now + timedelta(days=90):
                co = next(e for e in it.entities if ent.type_of(e) == "company")
                out.append({"key": f"earn:{co}:{at:%Y-%m-%d}", "kind": "earnings", "title": f"{ent.name_of(co)} earnings (reported by {it.source})",
                            "at": at, "source": f"{it.source} (reported, not official)", "source_url": it.url, "official": False, "entities": [co]})
    return out


# ------------------------------------------------------------------ store, connect, expectations, outcomes

def store(db: Session, events: list[dict[str, Any]], now: datetime) -> int:
    made = 0
    for e in events:
        c = db.scalar(select(RdCatalyst).where(RdCatalyst.key == e["key"][:160]))
        if c is None:
            c = RdCatalyst(key=e["key"][:160], status="upcoming", narrative_ids=[], expectation={}, outcome={})
            db.add(c)
            made += 1
        c.kind, c.title, c.at, c.source, c.source_url = e["kind"], e["title"][:240], e["at"], e["source"][:80], (e.get("source_url") or None)
        c.official, c.entities, c.claim_id = bool(e.get("official")), e.get("entities") or [], e.get("claim_id")
    db.commit()
    return made


def connect(db: Session, now: datetime) -> int:
    narr = list(db.scalars(select(RdNarrative).where(RdNarrative.state != "fading")))
    n = 0
    for c in db.scalars(select(RdCatalyst).where(RdCatalyst.at >= now - timedelta(days=3), RdCatalyst.at <= now + timedelta(days=120))):
        ids = [x.id for x in narr if set(c.entities or []) & set(x.entities or [])][:5]
        if ids != (c.narrative_ids or []):
            c.narrative_ids = ids
            n += 1
        if c.status == "upcoming":
            c.expectation = expectation(db, c, now)
    db.commit()
    return n


def expectation(db: Session, c: RdCatalyst, now: datetime) -> dict[str, Any]:
    """What was expected: open predictions about its subjects due around it (the claim tracker), and the narratives about it. Never a
    licensed consensus figure."""
    window = (_utc(c.at) - timedelta(days=45), _utc(c.at) + timedelta(days=2))  # type: ignore[operator]
    preds = [x for x in db.scalars(select(RdClaim).where(RdClaim.kind.in_(("prediction", "guidance")), RdClaim.made_at >= window[0], RdClaim.made_at <= now))
             if set(c.entities or []) & ({x.speaker_key} | set(x.subject or [])) and (x.deadline is None or window[0] <= _utc(x.deadline) <= window[1] + timedelta(days=30))][:5]  # type: ignore[operator]
    return {"claims": [{"id": x.id, "speaker": x.speaker, "claim": x.claim, "status": x.status, "source": (x.source or {}).get("name")} for x in preds],
            "narratives": [n.title for n in db.scalars(select(RdNarrative).where(RdNarrative.id.in_(c.narrative_ids or [-1])))]}


def outcome(db: Session, c: RdCatalyst, now: datetime) -> dict[str, Any]:
    """What actually followed, a day on: on-record reports about its subjects, and the move of related instruments over the day."""
    from app.radar.claims import INSTRUMENT, _closes

    at = _utc(c.at)
    reports = [i for i in db.scalars(select(RdItem).where(RdItem.at >= at, RdItem.at <= at + timedelta(hours=24), RdItem.tier <= 1))  # type: ignore[operator]
               if set(c.entities or []) & set(i.entities or [])][:8]
    insts = [INSTRUMENT[e] for e in c.entities or [] if e in INSTRUMENT] or (list(MACRO_INSTRUMENTS) if c.kind in ("central_bank", "economic") else [])
    closes = _closes(db, now)
    moves = {}
    day0, day1 = (at - timedelta(days=1)).date().isoformat(), (at + timedelta(days=1)).date().isoformat()  # type: ignore[operator]
    for inst in insts:
        s = closes.get(inst) or []
        a = [x for d, x in s if d <= day0]
        b = [x for d, x in s if d <= day1]
        if a and b and a[-1]:
            moves[inst] = round(100 * (float(b[-1]) / float(a[-1]) - 1), 2)
    claims = [{"id": x["id"], "claim": x["claim"], "status": db.get(RdClaim, x["id"]).status if db.get(RdClaim, x["id"]) else x["status"]}  # type: ignore[union-attr]
              for x in (c.expectation or {}).get("claims") or []]
    return {"reports": [{"key": i.key, "title": i.title, "source": i.source, "at": _utc(i.at).isoformat(), "url": i.url} for i in reports],  # type: ignore[union-attr]
            "moves_pct": moves, "expectations": claims, "checked_at": now.isoformat()}


def settle(db: Session, now: datetime) -> int:
    n = 0
    for c in db.scalars(select(RdCatalyst).where(RdCatalyst.status == "upcoming", RdCatalyst.at <= now - timedelta(hours=24))):
        c.outcome = outcome(db, c, now)
        c.status = "done"
        n += 1
    db.commit()
    return n


def tick(db: Session, now: datetime) -> dict[str, int]:
    """The derived catalysts, links, expectations and outcomes (the official calendars are read by their own job)."""
    return {"derived": store(db, derived(db, now), now), "connected": connect(db, now), "settled": settle(db, now)}


async def refresh(db: Session, now: datetime, client: Any) -> dict[str, Any]:
    got = await fetch_official(client)
    events = [e for e in got["events"] if now - timedelta(days=30) <= e["at"] <= now + timedelta(days=400)]
    return {"stored": store(db, events, now), "sources": got["sources"]}


def out(c: RdCatalyst) -> dict[str, Any]:
    return {"id": c.id, "key": c.key, "kind": c.kind, "title": c.title, "at": _utc(c.at).isoformat(), "source": c.source, "source_url": c.source_url,  # type: ignore[union-attr]
            "official": c.official, "entities": [{"key": k, "name": ent.name_of(k)} for k in c.entities or []], "narrative_ids": c.narrative_ids,
            "expectation": c.expectation, "outcome": c.outcome, "status": c.status, "claim_id": c.claim_id}


def view(db: Session, now: datetime, days: int = 30) -> dict[str, Any]:
    up = list(db.scalars(select(RdCatalyst).where(RdCatalyst.at >= now - timedelta(hours=6), RdCatalyst.at <= now + timedelta(days=days)).order_by(RdCatalyst.at)))
    done = list(db.scalars(select(RdCatalyst).where(RdCatalyst.status == "done").order_by(RdCatalyst.at.desc()).limit(20)))
    return {"upcoming": [out(c) for c in up], "recent": [out(c) for c in done],
            "next_48h": [out(c) for c in up if _utc(c.at) <= now + timedelta(hours=48)]}  # type: ignore[operator]


def prune(db: Session, now: datetime) -> int:
    old = list(db.scalars(select(RdCatalyst).where(RdCatalyst.at < now - timedelta(days=5 * 365))))
    for c in old:
        db.delete(c)
    db.commit()
    return len(old)

