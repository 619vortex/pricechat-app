"""R3 of the Intelligence Radar: contradictions inside one developing story (owner, 2026-12-01: "Distinguish confirmed contradictions from
speculation").

Rules find candidate pairs among a thread's items within 72 hours of each other:
- price:     a headline says an asset rose (fell) while Terminal's own measured move for it, within 3 hours, went the other way (>= 1 %);
- denial:    one item denies what another asserts (same entity);
- direction: two headlines about the same asset, within 3 hours, say opposite things;
- figure:    the same event told with sums that differ by more than 30 %.

Status:
- speculative: either side is hedged ("reportedly", "may", "sources say", a question), or comes from an unverified source (X, community);
  a claim that isn't on the record can't be contradicted as fact;
- confirmed:   both sides on the record (primary source or major outlet, not hedged) and checked: by measured data (price), by the PC's
  judgement (it says they can't both be true), or by the owner;
- pending:     both on the record, waiting for the PC's check (the PC never sees speculative pairs: no point);
- dismissed:   the PC or the owner found them compatible.
Nothing here is published. A confirmed contradiction lowers its narrative's confidence.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.radar import RdContradiction, RdItem
from app.radar import entities as ent
from app.radar import pc

WINDOW = timedelta(hours=72)
INCREMENT = re.compile(r"\b(another|more|again|additional|further|so far|in total|total|now at|rises? to|climbs? to|extends?)\b", re.I)
DENY_WORDS = re.compile(r"\b(denies|denied|deny|dismiss(es|ed)?|rejects?|refutes?|false|untrue|fake|baseless|no truth)\b", re.I)
CLOSE = timedelta(hours=3)
MIN_MOVE = 1.0
FIGURE_GAP = 0.30
JUDGE_SYSTEM = ("You check two financial news items about the same story. Say whether both can be true at the same time. 'contradiction' only "
                "when they cannot both be true; 'compatible' when they can (different times, different measures, an update, one adds detail); "
                "'unclear' when you can't tell from the words. both_on_record: true only if neither item is hedged, anonymous or a rumour. "
                "Answer in JSON. Never add facts that are not in the two items.")


def _utc(t: datetime | None) -> datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def on_record(it: RdItem) -> bool:
    return it.tier <= 1 and not (it.facts or {}).get("hedged")


def _shared_asset(a: RdItem, b: RdItem) -> list[str]:
    return [k for k in (a.entities or []) if k in (b.entities or []) and ent.type_of(k) in ("asset", "company")]


def candidates(a: RdItem, b: RdItem) -> tuple[str, dict[str, Any]] | None:
    """(kind, detail) when these two items conflict, else None. `a` is the earlier one."""
    fa, fb = a.facts or {}, b.facts or {}
    gap = abs((_utc(b.at) - _utc(a.at)).total_seconds())  # type: ignore[operator]
    shared = _shared_asset(a, b)
    measured = [x for x in (a, b) if (x.facts or {}).get("measured")]
    if shared and len(measured) == 1 and gap <= CLOSE.total_seconds():
        m = measured[0]
        n = b if m is a else a
        pct, said = float((m.facts or {}).get("pct") or 0), (n.facts or {}).get("dir")
        if said and abs(pct) >= MIN_MOVE and (said == "up") != (pct > 0):
            return "price", {"asset": shared[0], "said": said, "measured_pct": pct}
    # beyond the measured-price check, only two news reports can contradict each other: a market data series (hourly liquidations, moves)
    # gives a new reading every time, which is a new measurement, not a conflicting claim (replay 2026-11-16: 8,029 false "figure" pairs)
    if a.kind not in ("news", "update") or b.kind not in ("news", "update"):
        return None
    from app.terminal.edmemory import lexical

    alike = lexical(ent.without_names(a.title), ent.without_names(b.title))  # the same story told twice, not two stories on one asset
    # a denial must answer the claim: similar words, not another story in the same thread (replay: "Iran dismisses report of a dirty bomb"
    # against "U.S. issues warning for Americans in Bahrain")
    # both deny the same report ("SpaceX denies report…", "SpaceX says report is 'patently false'"): they agree (out-of-sample replay 11-23..30)
    if DENY_WORDS.search(a.title) and DENY_WORDS.search(b.title):
        return None
    if bool(fa.get("denial")) != bool(fb.get("denial")) and set(ent.strong(a.entities or [])) & set(ent.strong(b.entities or [])) and alike >= 0.2:
        return "denial", {"denies": "b" if fb.get("denial") else "a"}
    if INCREMENT.search(a.title) or INCREMENT.search(b.title):
        return None  # "moves another $142M", then "another $248M": two events, not two answers to one question
    if shared and gap <= CLOSE.total_seconds() and fa.get("dir") and fb.get("dir") and fa["dir"] != fb["dir"] and alike >= 0.25:
        return "direction", {"asset": shared[0], "a": fa["dir"], "b": fb["dir"]}
    ua, ub = fa.get("usd"), fb.get("usd")
    if ua and ub and set(ent.strong(a.entities or [])) & set(ent.strong(b.entities or [])) and abs(ua - ub) / max(ua, ub) > FIGURE_GAP and alike >= 0.4:
        from app.newsdesk import newsworthy

        if newsworthy.same_event(newsworthy.event_of(a.title), newsworthy.event_of(b.title)):
            return "figure", {"a_usd": ua, "b_usd": ub}
    return None


def first_status(kind: str, a: RdItem, b: RdItem) -> tuple[str, str, str]:
    """(status, decided_by, why) from the rules alone."""
    if not on_record(a) or not on_record(b):
        weak = [x for x in (a, b) if not on_record(x)]
        why = "; ".join(f"{x.source}: {'hedged' if (x.facts or {}).get('hedged') else 'unverified source'}" for x in weak)
        return "speculative", "rules", f"not on the record ({why})"
    if kind == "price":
        return "confirmed", "rules", "the measured move contradicts the headline"
    return "pending", "", "both on the record: waiting for the PC's check"


def scan(db: Session, thread_ids: list[int], now: datetime) -> dict[str, int]:
    made = 0
    for tid in thread_ids:
        # the latest 60 items of the story at most: pairs grow with the square of a story's size (audit 2026-12-01)
        items = list(db.scalars(select(RdItem).where(RdItem.thread_id == tid, RdItem.at >= now - timedelta(days=10)).order_by(RdItem.at.desc()).limit(60)))[::-1]
        seen_titles = {frozenset(((c.detail or {}).get("a", {}).get("title", "").lower(), (c.detail or {}).get("b", {}).get("title", "").lower()))
                       for c in db.scalars(select(RdContradiction).where(RdContradiction.thread_id == tid))}
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                if (_utc(b.at) - _utc(a.at)) > WINDOW:  # type: ignore[operator]
                    break
                key = f"{a.id}:{b.id}"
                if db.scalar(select(RdContradiction.id).where(RdContradiction.key == key)) is not None:
                    continue
                pair = frozenset((a.title.lower(), b.title.lower()))
                if pair in seen_titles:
                    continue  # the same two headlines under other links: one contradiction, not six
                hit = candidates(a, b)
                if hit is None:
                    continue
                seen_titles.add(pair)
                kind, detail = hit
                status, by, why = first_status(kind, a, b)
                db.add(RdContradiction(key=key, thread_id=tid, a_item=a.id, b_item=b.id, kind=kind, status=status, decided_by=by,
                                       detail={**detail, "why": why, "a": {"title": a.title, "source": a.source, "tier": a.tier, "on_record": on_record(a)},
                                               "b": {"title": b.title, "source": b.source, "tier": b.tier, "on_record": on_record(b)}}))
                made += 1
    db.commit()
    return {"found": made}


def judge(db: Session, now: datetime, settings: Any) -> dict[str, int]:
    """Ask the PC about pending pairs (two at a time, after the editor), and apply its answers."""
    applied = asked = 0
    for c in db.scalars(select(RdContradiction).where(RdContradiction.status == "pending", RdContradiction.judge_job.isnot(None))):
        how, out = pc.answer(db, c.judge_job)
        if how == "pending":
            continue
        c.judge_job = None
        if how == "pc" and isinstance(out, dict) and out.get("verdict"):
            v = out["verdict"]
            c.status = ("confirmed" if out.get("both_on_record") else "speculative") if v == "contradiction" else "dismissed" if v == "compatible" else "speculative"
            c.decided_by = "pc"
            c.detail = {**(c.detail or {}), "why": out.get("why") or c.detail.get("why"), "pc": v}
            applied += 1
        else:
            c.detail = {**(c.detail or {}), "tries": int((c.detail or {}).get("tries", 0)) + 1}
    db.commit()
    if pc.may_queue(db, now, settings):
        room = pc.MAX_THINK_IN_FLIGHT - pc.in_flight(db, "radar.think")
        for c in db.scalars(select(RdContradiction).where(RdContradiction.status == "pending", RdContradiction.judge_job.is_(None))
                            .order_by(RdContradiction.id.desc()).limit(10)):
            if room <= 0:
                break
            if int((c.detail or {}).get("tries", 0)) >= 3:
                continue
            a, b = db.get(RdItem, c.a_item), db.get(RdItem, c.b_item)
            if a is None or b is None:
                continue
            user = (f"Item A ({a.source}, {_utc(a.at):%Y-%m-%d %H:%M} UTC): {a.title}\n"  # type: ignore[str-format]
                    f"Item B ({b.source}, {_utc(b.at):%Y-%m-%d %H:%M} UTC): {b.title}\n"  # type: ignore[str-format]
                    f"Possible conflict: {c.kind}.")
            job = pc.think(db, f"rd:c:{c.id}", JUDGE_SYSTEM, user, pc.JUDGE_SCHEMA, "judge", now, settings)
            if job is None:
                break
            c.judge_job = job.id
            asked += 1
            room -= 1
        db.commit()
    return {"applied": applied, "asked": asked}


def decide(db: Session, cid: int, status: str, note: str, now: datetime) -> RdContradiction:
    """The owner's call: always wins."""
    c = db.get(RdContradiction, cid)
    if c is None:
        raise LookupError("no such contradiction")
    if status not in ("confirmed", "speculative", "dismissed"):
        raise ValueError("status must be confirmed | speculative | dismissed")
    c.status, c.decided_by = status, "owner"
    c.detail = {**(c.detail or {}), "owner_note": note[:300], "owner_at": now.isoformat()}
    db.commit()
    return c
