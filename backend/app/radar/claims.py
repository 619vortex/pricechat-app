"""R4 of the Intelligence Radar: the Claim & Outcome Tracker (owner, 2026-12-01).

Extract  measurable public claims, predictions and promises from what the radar remembers (rd_items): rules first (price targets with a
         deadline need no model), the owner's PC for the rest (radar.think, after the AI editor, never the cloud). Every field the PC gives
         is checked against the headline: the speaker, the figure and the deadline must be in its words, or the field is dropped.
Track    each claim's deadline and what happened after: later items about the same speaker and subject are added as evidence.
Resolve  fulfilled | partially_fulfilled | contradicted | overdue | unresolved:
         - price claims on an instrument Terminal measures: by its daily closes (fulfilled if a close reached the target by the deadline;
           partly if it moved at least half of the way; otherwise contradicted once the deadline has passed);
         - other claims: a later on-record delay or cancellation contradicts it by rule; otherwise the PC judges the evidence after the
           deadline, citing only items from the list, and only on-record evidence can settle it;
         - no evidence: overdue for 30 days after the deadline, then unresolved (no deadline: unresolved after 180 days).
         The owner's call always wins.
Record   a track record for every speaker: how many claims came true, partly, did not, are overdue or unresolved.
Findings when a significant claim is resolved, an original finding in the Findings queue (internal unless every source behind it is
         cleared for publication; the owner approves anything that goes out).

Language: an outcome says what happened, never why. An incorrect prediction is not dishonesty: no text here (rules or PC) may call anyone
a liar, dishonest, misleading or similar; such PC answers are refused (neutral()).
"""

from __future__ import annotations

import calendar
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.radar import RdClaim, RdItem, RdThread
from app.radar import entities as ent
from app.radar import pc

# owner, 2026-12-01: delayed, cancelled, incorrect (contradicted) and unresolved are kept apart. A delay is not a failed promise: a delayed
# claim stays tracked against its new date, and can still come true.
OUTCOMES = ("fulfilled", "partially_fulfilled", "delayed", "cancelled", "contradicted", "overdue", "unresolved")
ACTIVE = ("open", "overdue", "delayed")  # still followed
SETTLED = ("fulfilled", "partially_fulfilled", "cancelled", "contradicted")  # a final outcome (unresolved is final, but settles nothing)
STATUSES = ("open", *OUTCOMES, "dismissed")
OVERDUE_FOR = timedelta(days=30)
NO_DEADLINE_HORIZON = timedelta(days=180)
KEEP_AFTER = timedelta(days=5 * 365)  # owner, 2026-12-01: public claims, outcomes and supporting metadata for 5 years, subject to source permissions
EXTRACT_LOOKBACK = timedelta(days=3)
EXTRACT_PER_TICK = 6
PARTIAL_SHARE = 0.5
MIN_RECORD = 5  # resolved claims before a track record is shown as a rate

LABEL = {"open": "Open", "fulfilled": "Came true", "partially_fulfilled": "Partly came true", "delayed": "Delayed: new date being tracked",
         "cancelled": "Cancelled", "contradicted": "Incorrect: did not happen as stated",
         "overdue": "Overdue: no evidence yet", "unresolved": "Unresolved", "dismissed": "Not a claim"}

# speaker entity -> the instrument Terminal measures (app/newsdesk/marketlane INSTRUMENTS)
INSTRUMENT = {"asset:BTC": "BTC", "asset:ETH": "ETH", "asset:SOL": "SOL", "asset:XRP": "XRP", "asset:GOLD": "GOLD", "asset:SILVER": "SILVER",
              "asset:COPPER": "COPPER", "asset:SPX": "SPX", "asset:OIL": "BRENT", "asset:NATGAS": "NATGAS", "company:Nvidia": "NVDA",
              "company:Tesla": "TSLA", "company:Apple": "AAPL", "company:Microsoft": "MSFT", "company:Meta": "META", "company:Alphabet": "GOOGL",
              "company:Amazon": "AMZN", "company:Coinbase": "COIN", "company:MicroStrategy": "MSTR"}

# --- words ------------------------------------------------------------------------------------------------------------------------

PREDICT = r"predicts?|forecasts?|expects?|sees|projects?|calls? for|bets?|warns?|says? .{1,40}? will|believes?"
PROMISE = r"promises?|pledges?|vows?|commits? to|plans? to|aims? to|intends? to|will (launch|release|ship|deliver|complete|list|begin|start|cut|raise)|to launch|set to launch"
TARGET = r"targets?|price target|eyes"
GUIDANCE = r"guides?|guidance|raises? (its )?(forecast|outlook)|cuts? (its )?(forecast|outlook)|reaffirms?"
CUE = re.compile(rf"\b({PREDICT}|{PROMISE}|{TARGET}|{GUIDANCE})\b", re.I)
WILL = re.compile(r"\b(will|won't|to (hit|reach|launch|cut|raise|approve))\b", re.I)
SAYS = re.compile(r"\b(says?|said|tells?|told)\b", re.I)


def cue(title: str) -> bool:
    """A headline that may carry a claim: a claim verb, or "... will ..., X says"."""
    return bool(CUE.search(title or "") or (WILL.search(title or "") and SAYS.search(title or "")))


KIND_OF = [("guidance", re.compile(rf"\b({GUIDANCE})\b", re.I)), ("target", re.compile(rf"\b({TARGET})\b", re.I)),
           ("promise", re.compile(rf"\b({PROMISE})\b", re.I)), ("prediction", re.compile(rf"\b({PREDICT})\b", re.I))]
PRICE = re.compile(r"\b(to|will|could|can|at)\s+(hit|reach|top|surpass|exceed|break|cross|climb to|rise to|rally to|fall to|drop to|sink to|slide to|"
                   r"tumble to)?\s*\$?\s?(?P<value>\d[\d,]*(?:\.\d+)?)\s?(?P<mult>k|K|m|M|bn|billion|million|trillion|tn)?\b", re.I)
DOWNWARD = re.compile(r"\b(fall|drop|sink|slide|tumble|crash|plunge)\w*\b", re.I)
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
DEADLINE = re.compile(r"\b(by|before|until|in|within|to|into|end of|by the end of|by end of|next|this|in early|in late|in mid)\s+"
                      r"(?P<what>(the )?(end of )?(the )?(year|20\d\d|q[1-4](\s*20\d\d)?|(first|second|third|fourth) quarter|h[12](\s*20\d\d)?|"
                      r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*(\s+20\d\d)?|\d+\s+(days?|weeks?|months?|years?)|week|month|"
                      r"summer|year-end))\b", re.I)
SAYER = re.compile(r"^(?P<who>(?:[A-Z][\w.&'’-]+|of|the|de|van)(?:\s+(?:[A-Z][\w.&'’-]+|of|the|de|van)){0,4}?)(?:'s|’s)?\s+"
                   rf"(?:CEO\s+)?(?={PREDICT}|{PROMISE}|{TARGET}|{GUIDANCE}|says)", re.I)
DELAY = re.compile(r"\b(delays?|delayed|postpones?|postponed|pushes? back|pushed back|reschedul\w*|misses? (its |the )?(deadline|target)|"
                   r"slips? to|now (expected|due|set) (in|for|by))\b", re.I)
CANCEL = re.compile(r"\b(scraps?|scrapped|cancels?|cancell?ed|abandons?|abandoned|withdraws?|withdrawn|shelves|shelved|calls? off|called off|"
                    r"halts? plans?|drops? plans?|ends? plans?|terminates?|terminated)\b", re.I)
# never in anything Terminal writes about a claim's outcome (owner, 2026-12-01: "Never infer dishonesty from an incorrect prediction")
BLAME = re.compile(r"\b(li(e|ed|es|ar|ars)|lying|dishonest\w*|deceiv\w*|deceit\w*|misled|mislead\w*|fraud\w*|scam\w*|con\s?man|bogus|fake|"
                   r"broke (his|her|their|its) (promise|word)|broken promise|false promise|bad faith|hoax|grift\w*)\b", re.I)


# hedging that weakens a claim ("plans to", "expects", "aims to" are the claim itself, not a hedge)
CLAIM_HEDGE = re.compile(r"\b(reportedly|report(s|ed)? say|sources? (say|said)|people familiar|according to (a )?(report|sources)|rumou?rs?|"
                         r"unconfirmed|may|might|could|considering|weighs?|mulls?|in talks)\b|\?", re.I)


def neutral(text: str) -> bool:
    return not BLAME.search(text or "")


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _end_of_month(y: int, m: int) -> datetime:
    return datetime(y, m, calendar.monthrange(y, m)[1], 23, 59, tzinfo=timezone.utc)


def deadline_of(text: str, made: datetime) -> tuple[datetime | None, str]:
    """(the deadline, the words that gave it) from a headline, read against the date it was made. None when it names none."""
    m = DEADLINE.search(text or "")
    if not m:
        return None, ""
    said, what, lead = m.group(0), m.group("what").lower().replace("the ", "").strip(), m.group(1).lower()
    year = int(y.group(0)) if (y := re.search(r"20\d\d", what)) else made.year
    if lead == "next" and what in ("year",):
        year = made.year + 1
    out: datetime | None = None
    if what in ("year", "end of year", "year-end", f"{year}", f"end of {year}") or re.fullmatch(r"(end of )?20\d\d", what):
        out = datetime(year, 12, 31, 23, 59, tzinfo=timezone.utc)
    elif q := re.match(r"(q([1-4])|(first|second|third|fourth) quarter)", what):
        n = int(q.group(2)) if q.group(2) else ["first", "second", "third", "fourth"].index(q.group(3)) + 1
        out = _end_of_month(year, 3 * n)
    elif h := re.match(r"h([12])", what):
        out = _end_of_month(year, 6 * int(h.group(1)))
    elif n := re.match(r"(\d+)\s+(day|week|month|year)s?", what):
        k, unit = int(n.group(1)), n.group(2)
        out = made + (timedelta(days=k) if unit == "day" else timedelta(weeks=k) if unit == "week" else timedelta(days=30 * k) if unit == "month" else timedelta(days=365 * k))
    elif what == "week":
        out = made + timedelta(days=7 if lead in ("next", "within") else 7 - made.weekday())
    elif what == "month":
        out = _end_of_month(made.year + (made.month == 12), made.month % 12 + 1) if lead == "next" else _end_of_month(made.year, made.month)
    elif what == "summer":
        out = datetime(year, 9, 22, 23, 59, tzinfo=timezone.utc)
    else:
        word = what.split()[0][:3]
        if word in MONTHS:
            mo = MONTHS[word]
            yr = year if re.search(r"20\d\d", what) or mo >= made.month else made.year + 1
            out = _end_of_month(yr, mo)
    if out is None or out <= made or out > made + timedelta(days=3660):
        return None, ""
    return out, said[:60]


def _value(m: re.Match[str]) -> float:
    v = float(m.group("value").replace(",", ""))
    mult = (m.group("mult") or "").lower()
    return v * {"k": 1e3, "m": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9, "trillion": 1e12, "tn": 1e12}.get(mult, 1)


def speaker_of(title: str, keys: list[str]) -> tuple[str, str] | None:
    """(as named, key) for who made the claim: the name in front of the claim verb. An entity when it is one, else person:<Name>."""
    m = SAYER.search(title or "")
    if not m:
        return None
    who = m.group("who").strip(" ,:")
    if not who or len(who) > 80:
        return None
    for k in ent.entities_of(who):
        return who, k
    if any(w[0].isupper() for w in who.split()):
        return who, f"person:{who}"[:80]
    return None


def rule_claim(it: RdItem) -> dict[str, Any] | None:
    """A claim the rules can read whole: a named speaker, a claim verb, and either a price target on a measured instrument or a deadline."""
    title = it.title
    if not cue(title):
        return None
    sp = speaker_of(title, it.entities or [])
    if sp is None:
        return None
    kind = next((k for k, rx in KIND_OF if rx.search(title)), "prediction")
    made = _utc(it.at) or datetime.now(timezone.utc)
    deadline, said = deadline_of(title, made)
    out: dict[str, Any] = {"kind": kind, "speaker": sp[0], "speaker_key": sp[1], "claim": title[:300], "comparator": "happens", "value": None,
                           "unit": "", "asset": None, "deadline": deadline, "deadline_text": said}
    subj = [k for k in (it.entities or []) if k != sp[1]]
    inst = next((INSTRUMENT[k] for k in subj if k in INSTRUMENT), None)
    pm = PRICE.search(title)
    if inst and pm and kind in ("prediction", "target"):
        out.update(asset=inst, value=_value(pm), unit="USD", comparator="at_most" if DOWNWARD.search(pm.group(0)) else "at_least")
    if out["asset"] is None and deadline is None:
        return None  # nothing to measure it by: the PC may still read it
    return out


# --- the PC's reading --------------------------------------------------------------------------------------------------------------

EXTRACT_SYSTEM = ("You read one financial news headline and say whether it reports a measurable public claim, prediction or promise made by a "
                  "named speaker (a person, company, institution or government): something that can later be checked. Copy the speaker's name and "
                  "any figure and deadline exactly as written in the headline; leave a field empty when the headline does not give it. Never add "
                  "facts. kind: prediction (what will happen), promise (what the speaker will do), target (a price or level), guidance (a company's "
                  "own forecast). Answer in JSON.")
OUTCOME_SYSTEM = ("You check whether a public claim came true, using ONLY the later news items listed. fulfilled: an item reports it happened as "
                  "stated by the deadline. partially_fulfilled: part of it happened. contradicted: an item reports it did not happen, was delayed "
                  "past the deadline, cancelled, or the opposite happened. no_evidence: the items don't say. Cite the item numbers you rely on. Say "
                  "what happened, never why; never suggest anyone lied or acted in bad faith: a wrong prediction is not dishonesty. delayed: it was "
                  "postponed to a later date (not a failure). cancelled: it was called off. Answer in JSON.")
CLAIM_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["is_claim", "kind", "speaker", "claim", "value", "deadline_text", "hedged"],
    "properties": {"is_claim": {"type": "boolean"}, "kind": {"type": "string", "enum": ["prediction", "promise", "target", "guidance", "none"]},
                   "speaker": {"type": "string", "maxLength": 80}, "claim": {"type": "string", "maxLength": 240},
                   "value": {"type": "string", "maxLength": 24}, "deadline_text": {"type": "string", "maxLength": 60}, "hedged": {"type": "boolean"}}}
OUTCOME_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["outcome", "evidence", "why"],
    "properties": {"outcome": {"type": "string", "enum": ["fulfilled", "partially_fulfilled", "delayed", "cancelled", "contradicted", "no_evidence"]},
                   "evidence": {"type": "array", "items": {"type": "integer"}, "maxItems": 6}, "why": {"type": "string", "maxLength": 240}}}


def validate(output: dict[str, Any]) -> dict[str, Any]:
    """app.radar.pc.validate for the two R4 answers. Shapes only; the fields are checked against the headline in from_pc()."""
    if "is_claim" in output:
        kind = output.get("kind")
        if kind not in ("prediction", "promise", "target", "guidance", "none"):
            raise ValueError("kind must be prediction | promise | target | guidance | none")
        return {"is_claim": bool(output.get("is_claim")), "kind": kind, "speaker": str(output.get("speaker") or "")[:80].strip(),
                "claim": str(output.get("claim") or "")[:240].strip(), "value": str(output.get("value") or "")[:24].strip(),
                "deadline_text": str(output.get("deadline_text") or "")[:60].strip(), "hedged": bool(output.get("hedged"))}
    oc = output.get("outcome")
    if oc not in ("fulfilled", "partially_fulfilled", "delayed", "cancelled", "contradicted", "no_evidence"):
        raise ValueError("outcome must be fulfilled | partially_fulfilled | delayed | cancelled | contradicted | no_evidence")
    ev = [int(x) for x in output.get("evidence") or [] if isinstance(x, int) and not isinstance(x, bool)][:6]
    why = str(output.get("why") or "")[:240].strip()
    if not neutral(why):
        raise ValueError("an outcome never suggests dishonesty")
    return {"outcome": oc, "evidence": ev, "why": why}


def _in(words: str, title: str) -> bool:
    return bool(words) and words.lower() in title.lower()


def from_pc(it: RdItem, out: dict[str, Any]) -> dict[str, Any] | None:
    """The PC's reading, kept only where the headline says it: the speaker must be named in it, a figure must be one of its figures, a
    deadline must be its own words; a claim without a speaker in the headline is dropped."""
    if not out.get("is_claim") or out.get("kind") == "none":
        return None
    title = it.title
    who = out.get("speaker", "")
    if not _in(who, title):
        return None
    made = _utc(it.at) or datetime.now(timezone.utc)
    deadline, said = (None, "")
    if out.get("deadline_text") and _in(out["deadline_text"], title):
        deadline, said = deadline_of(out["deadline_text"] if DEADLINE.search(out["deadline_text"]) else f"by {out['deadline_text']}", made)
    value = None
    if (v := out.get("value")) and (vm := re.search(r"\d[\d,]*(?:\.\d+)?", v)) and vm.group(0) in title:
        pm = PRICE.search(title)
        value = _value(pm) if pm and vm.group(0) in pm.group(0) else float(vm.group(0).replace(",", ""))
    key = next(iter(ent.entities_of(who)), None) or f"person:{who}"[:80]
    subj = [k for k in (it.entities or []) if k != key]
    inst = next((INSTRUMENT[k] for k in subj if k in INSTRUMENT), None)
    price = inst is not None and value is not None and out["kind"] in ("prediction", "target")
    if deadline is None and not price:
        return None  # not measurable: nothing could ever settle it
    claim = out.get("claim") or title
    return {"kind": out["kind"], "speaker": who, "speaker_key": key, "claim": claim[:300], "asset": inst if price else None, "value": value,
            "unit": "USD" if price else "", "comparator": ("at_most" if DOWNWARD.search(title) else "at_least") if price else "happens",
            "deadline": deadline, "deadline_text": said, "hedged": bool(out.get("hedged"))}


# --- storing --------------------------------------------------------------------------------------------------------------------------

def _source(it: RdItem) -> dict[str, Any]:
    return {"item": it.id, "key": it.key, "title": it.title, "name": it.source, "url": it.url, "tier": it.tier, "at": _utc(it.at).isoformat()}  # type: ignore[union-attr]


def _closes(db: Session, now: datetime) -> dict[str, list[list[Any]]]:
    from app.terminal.signals import CLOSES_KEY, _setting

    _, closes = _setting(db, CLOSES_KEY, now)
    return {k: (v or {}).get("closes") or [] for k, v in closes.items()}


def _close_on(series: list[list[Any]], day: str) -> float | None:
    prior = [c for d, c in series if d <= day]
    return float(prior[-1]) if prior else None


def significant(c: RdClaim, it: RdItem | None, db: Session) -> bool:
    """Worth an original finding when it resolves: on the record (a primary source or major outlet), measurable, from an institution,
    company, country or a person, and either a price call on a measured market or part of a developing story."""
    if c.source.get("tier", 2) > 1 or c.hedged:
        return False
    if c.asset:
        return True
    th = db.get(RdThread, it.thread_id) if it is not None and it.thread_id else None
    return ent.type_of(c.speaker_key) in ("inst", "company", "country") or bool(th and th.items_n >= 3)


def store(db: Session, it: RdItem, got: dict[str, Any], by: str, now: datetime, n: int = 0) -> RdClaim | None:
    key = f"{it.key}:{n}"
    if db.scalar(select(RdClaim.id).where(RdClaim.key == key)) is not None:
        return None
    made = _utc(it.at) or now
    c = RdClaim(key=key, kind=got["kind"], speaker=got["speaker"][:120], speaker_key=got["speaker_key"][:80], claim=got["claim"][:300],
                subject=[k for k in (it.entities or []) if k != got["speaker_key"]][:6], asset=got.get("asset"), comparator=got.get("comparator") or "happens",
                value=got.get("value"), unit=got.get("unit") or "", deadline=got.get("deadline"), deadline_text=got.get("deadline_text") or "",
                made_at=made, source=_source(it), hedged=bool(got.get("hedged") or CLAIM_HEDGE.search(it.title)), extracted_by=by, status="open",
                resolution={}, evidence=[])
    if c.asset:
        c.baseline = _close_on(_closes(db, now).get(c.asset, []), made.date().isoformat())
    c.significant = significant(c, it, db)
    db.add(c)
    db.flush()
    return c


def extract(db: Session, now: datetime, settings: Any) -> dict[str, int]:
    """New claims from the last three days of items: rules at once; the PC for cue-bearing headlines the rules can't read whole."""
    ruled = asked = taken = 0
    for it in db.scalars(select(RdItem).where(RdItem.at >= now - EXTRACT_LOOKBACK, RdItem.kind.in_(("news", "update", "signal")))
                         .order_by(RdItem.at.desc()).limit(600)):
        f = dict(it.facts or {})
        if f.get("claim_done"):
            continue
        if f.get("claim_job"):
            how, out = pc.answer(db, f["claim_job"])
            if how == "pending":
                continue
            if how == "pc" and isinstance(out, dict) and (got := from_pc(it, out)) and store(db, it, got, "pc", now):
                taken += 1
            it.facts = {**f, "claim_done": True, "claim_job": None}
            continue
        if not cue(it.title):
            it.facts = {**f, "claim_done": True}
            continue
        got = rule_claim(it)
        if got:
            if store(db, it, got, "rules", now):
                ruled += 1
            it.facts = {**f, "claim_done": True}
            continue
        if asked < EXTRACT_PER_TICK and pc.may_queue(db, now, settings) and pc.in_flight(db, "radar.think") < pc.MAX_THINK_IN_FLIGHT:
            job = pc.think(db, f"rd:k:{it.id}", EXTRACT_SYSTEM, f"Headline ({it.source}, {_utc(it.at):%Y-%m-%d}): {it.title}", CLAIM_SCHEMA, "claim", now, settings)  # type: ignore[str-format]
            if job is not None:
                it.facts = {**f, "claim_job": job.id}
                asked += 1
                continue
        if now - (_utc(it.at) or now) > timedelta(days=2):
            it.facts = {**f, "claim_done": True}  # the PC never got to it: let it go rather than hold the queue
    db.commit()
    return {"rules": ruled, "pc": taken, "asked": asked}


# --- tracking and resolving -------------------------------------------------------------------------------------------------------

def _ev(it: RdItem, role: str) -> dict[str, Any]:
    return {"item": it.id, "key": it.key, "title": it.title, "source": it.source, "url": it.url, "tier": it.tier, "at": _utc(it.at).isoformat(), "role": role}  # type: ignore[union-attr]


def developments(db: Session, c: RdClaim, now: datetime) -> list[RdItem]:
    """Later items about the same speaker and subject (or in the claim's own developing story)."""
    src = db.get(RdItem, int(c.source.get("item") or 0))
    tid = src.thread_id if src is not None else None
    later = list(db.scalars(select(RdItem).where(RdItem.at > _utc(c.made_at), RdItem.at <= now, RdItem.id != (src.id if src else -1))  # type: ignore[arg-type]
                            .order_by(RdItem.at).limit(2000)))
    want = {c.speaker_key, *[k for k in (c.subject or []) if ent.type_of(k) in ent.STRONG]}
    return [i for i in later if (tid and i.thread_id == tid) or (c.speaker_key in (i.entities or []) and len(want & set(i.entities or [])) >= min(2, len(want)))][:40]


def _add_evidence(c: RdClaim, items: list[RdItem], role: str = "development") -> None:
    """New items appended; an item already kept as a plain development takes the stronger role (supports / contradicts)."""
    ev = [dict(e) for e in c.evidence or []]
    have = {e.get("item"): e for e in ev}
    changed = False
    for i in items:
        if i.id in have:
            if role != "development" and have[i.id].get("role") == "development":
                have[i.id]["role"] = role
                changed = True
            continue
        ev.append(_ev(i, role))
        changed = True
    if changed:
        c.evidence = ev[-30:]


def _settle(c: RdClaim, status: str, now: datetime, how: dict[str, Any]) -> None:
    if c.status == "delayed" and status in ("fulfilled", "partially_fulfilled"):
        how = {**how, "after_delay": True}
    c.status, c.resolved_at = status, now
    text = str(how.get("why") or "")
    how = {**how, "why": text if neutral(text) else LABEL[status]}
    c.resolution = {**(c.resolution or {}), **how, "at": now.isoformat()}


def price_outcome(c: RdClaim, series: list[list[Any]], now: datetime) -> tuple[str, dict[str, Any]] | None:
    """By daily closes from the day it was made to the deadline (or today)."""
    made = _utc(c.made_at).date().isoformat()  # type: ignore[union-attr]
    end = min(now, _utc(c.deadline) or now).date().isoformat()  # type: ignore[type-var]
    window = [(d, float(x)) for d, x in series if made <= d <= end]
    if not window or c.value is None:
        return None
    up = c.comparator != "at_most"
    best_d, best = (max if up else min)(window, key=lambda r: r[1])
    hit = best >= c.value if up else best <= c.value
    base = c.baseline if c.baseline is not None else window[0][1]
    span = c.value - base
    share = (best - base) / span if span else (1.0 if hit else 0.0)
    measured = {"instrument": c.asset, "baseline": base, "target": c.value, "best": best, "best_on": best_d, "share_of_move": round(max(-9.9, min(9.9, share)), 3),
                "closes": len(window), "data": "daily closes (Hyperliquid)"}
    if hit:
        return "fulfilled", {"how": "measured", "by": "rules", "measured": measured,
                             "why": f"{c.asset} closed at {best:,.2f} on {best_d}, {'at or above' if up else 'at or below'} the {c.value:,.2f} stated"}
    deadline = _utc(c.deadline)
    if deadline is None or now < deadline:
        c.resolution = {**(c.resolution or {}), "progress": measured}  # still open: how far it has come
        return None
    if share >= PARTIAL_SHARE:
        return "partially_fulfilled", {"how": "measured", "by": "rules", "measured": measured,
                                       "why": f"by {deadline.date()} {c.asset} got {round(100 * share)}% of the way, best close {best:,.2f} on {best_d}; the {c.value:,.2f} stated was not reached"}
    return "contradicted", {"how": "measured", "by": "rules", "measured": measured,
                            "why": f"by {deadline.date()} {c.asset}'s best close was {best:,.2f} ({best_d}); the {c.value:,.2f} stated was not reached"}


def resolve(db: Session, now: datetime, settings: Any) -> dict[str, int]:
    done = Counter()
    closes: dict[str, list[list[Any]]] | None = None
    for c in db.scalars(select(RdClaim).where(RdClaim.status.in_(ACTIVE))):
        if (c.resolution or {}).get("by") == "owner":
            continue
        items = developments(db, c, now)
        _add_evidence(c, items)
        deadline = _utc(c.deadline)
        if c.asset and c.value is not None:
            closes = closes if closes is not None else _closes(db, now)
            got = price_outcome(c, closes.get(c.asset, []), now)
            if got:
                _settle(c, got[0], now, got[1])
                done[got[0]] += 1
                continue
        # a later on-record cancellation by the same speaker ends a promise (rule); a delay moves it to its new date and it stays followed
        if c.kind in ("promise", "guidance") and (deadline is not None or c.status == "delayed"):
            mine = [i for i in items if i.tier <= 1 and c.speaker_key in (i.entities or [])]
            stop = next((i for i in mine if CANCEL.search(i.title)), None)
            if stop is not None:
                _add_evidence(c, [stop], "contradicts")
                _settle(c, "cancelled", now, {"how": "reported", "by": "rules", "evidence": [stop.id], "why": f"{stop.source} reported: {stop.title}"})
                done["cancelled"] += 1
                continue
            seen = {d.get("item") for d in (c.resolution or {}).get("delays") or []}
            late = next((i for i in mine if DELAY.search(i.title) and i.id not in seen), None)
            if late is not None:
                delay(c, late, now)
                done["delayed"] += 1
                continue
        # after the deadline: the PC reads the evidence
        if c.judge_job:
            how, out = pc.answer(db, c.judge_job)
            if how == "pending":
                continue
            c.judge_job = None
            if how == "pc" and isinstance(out, dict) and out.get("outcome") in ("fulfilled", "partially_fulfilled", "delayed", "cancelled", "contradicted"):
                listed = (c.resolution or {}).get("asked_items") or []
                cited = [listed[n - 1] for n in out.get("evidence") or [] if 1 <= n <= len(listed)]
                cited_items = [i for i in (db.get(RdItem, x) for x in cited) if i is not None]
                if cited_items and any(i.tier <= 1 for i in cited_items):
                    if out["outcome"] == "delayed":
                        delay(c, max((i for i in cited_items if i.tier <= 1), key=lambda i: _utc(i.at)), now, by="pc", why=out.get("why", ""))  # type: ignore[arg-type,return-value]
                        done["delayed"] += 1
                        continue
                    _add_evidence(c, cited_items, "supports" if out["outcome"] in ("fulfilled", "partially_fulfilled") else "contradicts")
                    how_ = {"how": "judged", "by": "pc", "evidence": [i.id for i in cited_items], "why": out.get("why", "")}
                    if c.status == "delayed":
                        how_["after_delay"] = True
                    _settle(c, out["outcome"], now, how_)
                    done[out["outcome"]] += 1
                    continue
                c.resolution = {**(c.resolution or {}), "pc_note": "the PC's reading rested on no on-record source"}
        if deadline is not None and now > deadline:
            if items and not c.judge_job and pc.may_queue(db, now, settings) and pc.in_flight(db, "radar.think") < pc.MAX_THINK_IN_FLIGHT:
                listed = [i.id for i in items[-12:]]
                lines = "\n".join(f"{n}. ({i.source}, {_utc(i.at):%Y-%m-%d}) {i.title}" for n, i in enumerate(items[-12:], 1))  # type: ignore[str-format]
                user = (f"Claim by {c.speaker} on {_utc(c.made_at):%Y-%m-%d}: {c.claim}\nDeadline: {deadline:%Y-%m-%d} ({c.deadline_text})\n"  # type: ignore[str-format]
                        f"Later items:\n{lines}")
                job = pc.think(db, f"rd:o:{c.id}", OUTCOME_SYSTEM, user, OUTCOME_SCHEMA, "outcome", now, settings)
                if job is not None:
                    c.judge_job = job.id
                    c.resolution = {**(c.resolution or {}), "asked_items": listed}
            if c.status in ("open", "delayed") and now - deadline <= OVERDUE_FOR:
                c.status = "overdue"
                c.resolution = {**(c.resolution or {}), "why": f"the deadline ({deadline.date()}) has passed and no report says whether it happened"}
                done["overdue"] += 1
            elif now - deadline > OVERDUE_FOR:
                _settle(c, "unresolved", now, {"how": "no evidence", "by": "rules", "why": f"no report settled it within {OVERDUE_FOR.days} days of the deadline"})
                done["unresolved"] += 1
        elif deadline is None and now - (_utc(c.resolved_at) if c.status == "delayed" and c.resolved_at else _utc(c.made_at)) > NO_DEADLINE_HORIZON:  # type: ignore[operator]
            _settle(c, "unresolved", now, {"how": "no evidence", "by": "rules", "why": f"no report settled it within {NO_DEADLINE_HORIZON.days} days"})
            done["unresolved"] += 1
    db.commit()
    return dict(done)


def decide(db: Session, cid: int, status: str, note: str, now: datetime) -> RdClaim:
    """The owner's call on an outcome (or "dismissed": not a claim). Always wins; the rules and the PC never change it again."""
    if status not in STATUSES or status == "open":
        raise ValueError(f"status must be one of {', '.join(s for s in STATUSES if s != 'open')}")
    c = db.get(RdClaim, cid)
    if c is None:
        raise LookupError("no such claim")
    if not neutral(note):
        raise ValueError("a note about an outcome never suggests dishonesty")
    c.status, c.resolved_at = status, now
    c.resolution = {**(c.resolution or {}), "by": "owner", "why": note[:300] or LABEL[status], "at": now.isoformat()}
    db.commit()
    return c


# --- track records and findings ---------------------------------------------------------------------------------------------------

def record(db: Session, speaker_key: str) -> dict[str, Any]:
    """A speaker's track record. A rate is shown only with enough resolved claims; it describes outcomes, never intent."""
    rows = list(db.scalars(select(RdClaim).where(RdClaim.speaker_key == speaker_key, RdClaim.status != "dismissed").order_by(RdClaim.made_at.desc())))
    c = Counter(r.status for r in rows)
    settled = sum(c[s] for s in SETTLED)  # delayed claims are still being followed: never counted as a failure
    by_kind: dict[str, dict[str, int]] = {}
    for r in rows:
        by_kind.setdefault(r.kind, Counter())[r.status] += 1  # type: ignore[index]
    rate = round(100 * (c["fulfilled"] + 0.5 * c["partially_fulfilled"]) / settled, 1) if settled >= MIN_RECORD else None
    return {"speaker_key": speaker_key, "speaker": rows[0].speaker if rows else ent.name_of(speaker_key), "claims": len(rows), "counts": dict(c),
            "settled": settled, "came_true_pct": rate, "enough": settled >= MIN_RECORD,
            "note": None if settled >= MIN_RECORD else f"Too few settled claims to judge ({settled} of {MIN_RECORD} needed).",
            "by_kind": {k: dict(v) for k, v in by_kind.items()}, "first_at": _utc(rows[-1].made_at).isoformat() if rows else None}  # type: ignore[union-attr]


FINDING_TEXT = {"fulfilled": "came true", "partially_fulfilled": "partly came true", "contradicted": "did not happen as stated", "cancelled": "was cancelled"}


def findings(db: Session, now: datetime, settings: Any) -> dict[str, int]:
    """An original finding for every significant claim that settled (came true, partly, or not as stated), once. Internal unless every
    source behind it is cleared for publication; publishing still needs the owner's approval (app/terminal/findings.approve)."""
    from app.terminal import findings as tf

    made = 0
    ok = tf.confirmed_sources(settings)
    for c in db.scalars(select(RdClaim).where(RdClaim.status.in_(tuple(FINDING_TEXT)), RdClaim.significant.is_(True), RdClaim.finding_id.is_(None))):
        when = f"{_utc(c.made_at):%b} {_utc(c.made_at).day}, {_utc(c.made_at):%Y}"  # type: ignore[union-attr,str-format]
        head = f"{c.speaker}'s {c.kind} of {when} {FINDING_TEXT[c.status]}"
        why = str((c.resolution or {}).get("why") or "")
        deadline = f" Deadline: {_utc(c.deadline):%Y-%m-%d}." if c.deadline else ""  # type: ignore[str-format]
        body = (f"{head}. The claim, as reported by {c.source.get('name')} on {when}: \"{c.claim}\".{deadline} Outcome: {why}. "
                f"An outcome records what happened, not intent.")
        if not (neutral(head) and neutral(why)):  # Terminal's own words (the claim itself is quoted as reported)
            continue
        sources = sorted({str(c.source.get("name") or "")} | {str(e.get("source") or "") for e in c.evidence or [] if e.get("role") in ("supports", "contradicts")}
                         | ({"Hyperliquid"} if (c.resolution or {}).get("how") == "measured" else set()) - {""})
        cleared = all(s.lower() in ok for s in sources)
        row = tf._add(db, f"outcome:{c.id}", "outcome", head, body, subject=c.speaker[:80],
                      facts={"claim": c.id, "speaker_key": c.speaker_key, "status": c.status, "made_at": _utc(c.made_at).isoformat(),  # type: ignore[union-attr]
                             "deadline": _utc(c.deadline).isoformat() if c.deadline else None, "resolution": c.resolution, "source": c.source},  # type: ignore[union-attr]
                      sources=sources, origin=f"rd_claim:{c.id}", cleared=cleared, score=70.0 if c.status != "partially_fulfilled" else 55.0,
                      found_at=now, status="pending")
        if row is not None:
            c.finding_id = row.id
            made += 1
    db.commit()
    return {"findings": made}


def source_limits(settings: Any) -> dict[str, int]:
    """Sources whose terms allow keeping their metadata for less time than the radar's 5 years: RADAR_SOURCE_RETENTION, "Name:days,Name:days"."""
    out: dict[str, int] = {}
    for part in str(getattr(settings, "radar_source_retention", "") or "").split(","):
        name, _, days = part.partition(":")
        if name.strip() and days.strip().isdigit():
            out[name.strip().lower()] = int(days)
    return out


def _redact(entry: dict[str, Any], name_key: str) -> dict[str, Any]:
    return {k: v for k, v in entry.items() if k not in ("title", "url")} | {"redacted": "source permission"}


def prune(db: Session, now: datetime, settings: Any = None) -> int:
    """5 years after a claim settled (or after its deadline, for one never settled); open and delayed claims are kept. Subject to source
    permissions: a source listed in RADAR_SOURCE_RETENTION has its headline and link removed from the claim and its evidence once its
    limit has passed (the outlet's name and the date stay, so the outcome still says who reported it and when)."""
    limits = source_limits(settings)
    gone = 0
    for c in db.scalars(select(RdClaim)):
        end = _utc(c.resolved_at) or _utc(c.deadline) or _utc(c.made_at)
        if c.status not in ("open", "delayed") and end is not None and now - end > KEEP_AFTER:
            db.delete(c)
            gone += 1
            continue
        if not limits:
            continue

        def expired(entry: dict[str, Any], name_key: str) -> bool:
            days = limits.get(str(entry.get(name_key) or "").lower())
            at = entry.get("at")
            return bool(days is not None and at and "redacted" not in entry and now - datetime.fromisoformat(str(at)) > timedelta(days=days))

        if expired(c.source or {}, "name"):
            if c.claim == (c.source or {}).get("title"):
                c.claim = f"(claim reported by {c.source.get('name')}; headline removed under the source's terms)"
            c.source = _redact(dict(c.source), "name")
        ev = [_redact(dict(e), "source") if expired(e, "source") else e for e in c.evidence or []]
        if ev != (c.evidence or []):
            c.evidence = ev
    db.commit()
    return gone


def delay(c: RdClaim, item: RdItem, now: datetime, by: str = "rules", why: str = "") -> None:
    """A delay is not a failed promise (owner, 2026-12-01): the claim is marked delayed, keeps its original deadline on record, takes the
    new date when the report gives one, and stays followed: it can still come true (or be cancelled, or prove incorrect)."""
    made = _utc(item.at) or now
    new, said = deadline_of(item.title, made)
    res = dict(c.resolution or {})
    res.setdefault("original_deadline", _utc(c.deadline).isoformat() if c.deadline else None)  # type: ignore[union-attr]
    res["delays"] = list(res.get("delays") or []) + [{"item": item.id, "at": made.isoformat(), "source": item.source, "title": item.title,
                                                    "new_deadline": new.isoformat() if new else None, "by": by}]
    res["why"] = (why if why and neutral(why) else f"{item.source} reported a delay: {item.title}") + ("" if new else "; no new date given")
    res["by"] = by
    c.resolution = res
    if new is not None:
        c.deadline, c.deadline_text = new, said
    else:
        c.deadline, c.deadline_text = None, "no new date given"  # followed for up to 180 days from the delay, then unresolved
    c.status, c.resolved_at = "delayed", now  # resolved_at: when the delay was recorded (a delayed claim is still followed)
    _add_evidence(c, [item], "delays")
