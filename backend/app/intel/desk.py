"""The newsroom's editorial memory (2026-12-20): what is worth telling, learned from the owner's verdicts and from readers, and why.

Every find gets one decision before it is drafted: lead, run, hold or reject, with a score of 0 to 100 and the reasons in words. Nothing is
thrown away: a held or rejected story keeps its draft, so a verdict on it teaches as much as one on a lead. Decisions never touch accuracy or
rights: a story must already be verified, and the licence gate decides apart whether it could ever be published.

    score = what the story weighs by itself (kind, size, how long ago it last happened, the filing's importance)
          + what was learned about stories like it (owner's verdicts, readers' views), a fifth of the scale at most
          - what has been told about the same company or market lately

The memory is the database: the verdicts are on the drafts, the readers' numbers are the owner's readings of the channel's statistics. learned()
reads them afresh, so nothing can drift, and a verdict changed later changes the lesson. One ex_settings row keeps the day-by-day progress."""

from __future__ import annotations

import math
import re
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.investigations import InvCase, InvDraft

LEAD, RUN, HOLD = 72, 55, 40
PULL = 20.0  # the most that learning can add or take
PRIOR = 3.0  # verdicts a feature needs before it counts for half
SAME = timedelta(hours=72)
KEY = "intel.desk"
STOP = set("the a an of to in on for and or as at by with from its it is are was be than that this since reports report company shares after over into first quarter quarterly".split())
WORDS = {"deal": r"\b(acquir\w+|merg\w+|takeover|buyout|to buy|agrees? to sell|stake|divest\w*)\b", "results": r"\b(revenue|profit|loss|earnings|sales)\b", "people": r"\b(chief executive|ceo|cfo|finance chief|chair(man|woman)?|resigns?|steps? down|appoints?|names?)\b",
         "trouble": r"\b(bankruptcy|chapter 11|default\w*|delist\w*|restat\w+|cyber\w*|breach|recall\w*|investigat\w+|fraud|fined?|lawsuit)\b", "buyback": r"\b(buyback|repurchas\w+|dividend)\b",
         "record": r"\b(record|highest|lowest|most|largest|biggest) (since|in|on)\b|\bsince (january|february|march|april|may|june|july|august|september|october|november|december|\d)", "rates": r"\b(rates?|basis points|inflation|cpi)\b"}


def features(kind: str, t: dict[str, Any], text: str, licences: list[str] | None = None) -> list[str]:
    out = [f"kind:{kind}", f"market:{t.get('cls') or 'macro'}", *(f"about:{k}" for k, rx in WORDS.items() if re.search(rx, text, re.I))]
    out += [f"source:{x}" for x in dict.fromkeys(licences or [])][:2]
    if t.get("ticker"):
        out.append(f"company:{t['ticker']}")
    return out


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9.%-]+", s.lower().replace(",", "")) if w.rstrip(".") not in STOP}


def similar(a: str, b: str) -> float:
    x, y = {w.rstrip(".") for w in _words(a)}, {w.rstrip(".") for w in _words(b)}
    return len(x & y) / max(1, min(len(x), len(y)))


def _who(trigger: dict[str, Any] | None, subject: str) -> str:
    """The company or institution a story is about: a company's 8-K ("8k:MU") and its quarterly report ("MU") are one company."""
    return str((trigger or {}).get("ticker") or subject or "")


RESULTS = re.compile(WORDS["results"] + r".*\b(quarter\w*|annual|year|fiscal)\b|\b(quarter\w*|annual|year|fiscal)\b.*" + WORDS["results"], re.I)


def _told(f: dict[str, Any], r: Any, one: bool) -> bool:
    """Whether an earlier story already told this one. `one`: both are about the same company or institution."""
    if f["kind"] == "exchange" and (a := set(re.findall(r"\b[A-Z0-9]{2,}\b", f["text"]))) != set(re.findall(r"\b[A-Z0-9]{2,}\b", r.headline)) and a:
        return False  # the same sentence about another coin is another story
    if one and f["trigger"].get("ticker") and {f["kind"], (r.chart_meta or {}).get("kind_of_news")} <= {"official", "filing"} and RESULTS.search(f["text"]) and RESULTS.search(r.headline):
        return True  # one set of results: the press release and the report filed after it
    return similar(f["text"], r.headline) >= (0.6 if one else 0.8)


# --- what was learned -----------------------------------------------------------------------------------------------------------------


def _rows(db: Session, since: datetime | None = None) -> list[Any]:
    q = select(InvDraft.id, InvDraft.review, InvDraft.review_reason, InvDraft.reviewed_at, InvDraft.chart_meta, InvDraft.headline, InvCase.trigger, InvCase.subject).join(InvCase, InvCase.id == InvDraft.case_id)
    return list(db.execute(q.where(InvDraft.review != "pending") if since is None else q.where(InvDraft.created_at >= since)))


def _tags(r: Any) -> list[str]:
    m = r.chart_meta or {}
    return list((m.get("desk") or {}).get("features") or features(str(m.get("kind_of_news") or ""), r.trigger or {}, r.headline))


def readers(db: Session) -> dict[str, tuple[float, int]]:
    """{feature: (log of views against the channel's usual, posts)} from the owner's readings of the channel's own statistics; {} where there are none."""
    from app.models.newsdesk import NdReaderReading, NdTelegramPost

    best: dict[int, tuple[str, int]] = {}
    for mid, views, text in db.execute(select(NdReaderReading.message_id, NdReaderReading.views, NdTelegramPost.headline).join(NdTelegramPost, NdTelegramPost.message_id == NdReaderReading.message_id).order_by(NdReaderReading.read_at)):
        best[mid] = (text, views)
    if len(best) < 10:
        return {}
    usual = statistics.median(v for _, v in best.values()) or 1
    by: dict[str, list[float]] = {}
    for text, v in best.values():
        for f in features("", {"cls": ""}, text):
            if f.startswith("about:"):
                by.setdefault(f, []).append(math.log(max(v, 1) / usual))
    return {f: (statistics.fmean(x), len(x)) for f, x in by.items() if len(x) >= 3}


def learned(db: Session) -> dict[str, dict[str, Any]]:
    """{feature: {weight: -1..1, good, bad, readers}}. A feature's weight is how much more often than not its stories were wanted, shrunk toward
    nothing while verdicts are few."""
    out: dict[str, dict[str, Any]] = {}
    for r in _rows(db):
        for f in _tags(r):
            x = out.setdefault(f, {"good": 0, "bad": 0})
            x["good" if r.review == "good" else "bad"] += 1
    for x in out.values():
        n = x["good"] + x["bad"]
        x["weight"] = (x["good"] - x["bad"]) / (n + PRIOR)
    for f, (lift, n) in readers(db).items():
        x = out.setdefault(f, {"good": 0, "bad": 0, "weight": 0.0})
        x.update(readers=round(lift, 2), posts=n)
        x["weight"] = max(-1.0, min(1.0, x["weight"] + 0.5 * math.tanh(lift) * n / (n + PRIOR)))
    return out


# --- the decision ----------------------------------------------------------------------------------------------------------------------


def weigh(f: dict[str, Any]) -> tuple[float, list[str]]:
    """What a story weighs by itself."""
    ev, kind, why = f.get("evidence") or {}, f["kind"], []
    place = ev.get("place")
    fame = 0 if not place else 14 if place <= 100 else 9 if place <= 500 else 4 if place <= 1200 else -4
    if kind == "official":
        s = 10.0 * float(f["size"] or 0) - 4 + fame / 3
        why.append(f"importance {f['size']:.0f} of 10 in the document")
    elif kind == "insider":
        s = 30 + 15 * math.log10(max(float(ev.get("usd") or 1), 1) / 1e6) + fame
        why.append("an insider's own money" if ev.get("role") != "holder" else "a large holder adds")
        if ev.get("role") in ("chief executive", "chair", "finance chief"):
            s, _ = s + 8, why.append(f"by the {ev['role']}")
        if len(ev.get("people") or ()) >= 3:
            s, _ = s + 12, why.append("several insiders at once")
        if ev.get("record_since"):
            s, _ = s + 8, why.append("the largest there for a long time")
        if f["text"].find(" sells ") > 0:
            s, _ = s - 20 - (10 if ev.get("plan") else 0), why.append("a sale says less than a purchase")
    elif kind == "stake":
        s = 44 + min(float(ev.get("percent") or 0), 30) * 0.5 + fame
        why.append("a new holder above 5%")
    elif kind == "quarter":
        s = 52 + fame + min(abs(float(ev.get("quarters") or 12)) / 4, 8)
        why.append("a break with the company's own history")
    elif kind == "positioning":
        s = 45 + 9 * math.log2(max(float(ev.get("back") or 180), 90) / 180)
        why.append(f"not seen for {float(ev.get('back') or 0) / 365:.1f} years")
    elif kind == "record":
        s = 46 + 9 * math.log2(max(float(f["size"]), 30) / 60)
        why.append("a price record")
    elif kind == "liquidation":
        s = 60 + (15 if f.get("major") else 0)
    elif kind in ("move", "board"):
        s = 58.0
    else:
        s = 56.0
    if f.get("major"):
        s, _ = s + 14, why.append("a decision or shock that moves markets")
    return s, why


def judge(db: Session, f: dict[str, Any], now: datetime, know: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    know = learned(db) if know is None else know
    tags = features(f["kind"], f["trigger"], f["text"], f.get("licences"))
    s, why = weigh(f)
    taught = [(t, know[t]) for t in tags if t in know and know[t]["weight"]]
    if taught:
        pull = PULL * sum(x["weight"] for _, x in taught) / math.sqrt(len(taught))
        pull = max(-PULL, min(PULL, pull))
        s += pull
        if abs(pull) >= 1:
            t, x = max(taught, key=lambda y: abs(y[1]["weight"]))
            why.append(f"{pull:+.0f} learned, mostly from {t.split(':', 1)[1]} ({x['good']} wanted, {x['bad']} not)")
    sub, same = _who(f["trigger"], str(f["trigger"].get("subject") or "")), 0
    copy = None
    for r in _rows(db, now - SAME):
        one = _who(r.trigger, r.subject) == sub
        desk = (r.chart_meta or {}).get("desk") or {}
        if desk.get("copy_of"):
            continue  # the first telling is the one to compare with
        if _told(f, r, one):
            copy = copy or r.id
        elif one and f["trigger"].get("ticker") and desk.get("decision") != "reject":
            same += 1
    if same:
        s, _ = s - 7 * min(same, 4), why.append(f"{same} stories on it in three days already")
    s = max(0.0, min(100.0, s))
    d = "lead" if s >= LEAD else "run" if s >= RUN else "hold" if s >= HOLD else "reject"
    if copy:
        d, why = "reject", [f"told already in story {copy}", *why]
    return {"decision": d, "score": round(s), "why": why, "features": tags, **({"copy_of": copy} if copy else {})}


# --- progress --------------------------------------------------------------------------------------------------------------------------


NAMES = {"kind": "kind", "market": "market", "about": "subject", "source": "source", "company": "company"}


def progress(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """What the memory holds, for the page: verdicts, how often the desk had agreed with them, and the strongest lessons."""
    now = now or datetime.now(timezone.utc)
    rows = [r for r in _rows(db) if (r.chart_meta or {}).get("desk")]
    judged = sorted(((r.reviewed_at, (r.chart_meta["desk"]["decision"] in ("lead", "run")) == (r.review == "good")) for r in rows if r.reviewed_at), key=lambda x: x[0])
    half = len(judged) // 2
    pct = lambda x: round(100 * sum(a for _, a in x) / len(x)) if x else None  # noqa: E731
    know = learned(db)
    top = sorted((k for k in know if know[k]["good"] + know[k]["bad"] >= 2 or know[k].get("posts")), key=lambda k: -abs(know[k]["weight"]))[:12]
    n = {k: 0 for k in ("lead", "run", "hold", "reject")}
    for r in _rows(db, now - timedelta(days=7)):
        d = ((r.chart_meta or {}).get("desk") or {}).get("decision")
        if d:
            n[d] += 1
    return {"verdicts": {"good": sum(r.review == "good" for r in _rows(db)), "rejected": sum(r.review == "rejected" for r in _rows(db))}, "agreement": pct(judged), "agreement_early": pct(judged[:half]) if half >= 5 else None,
            "agreement_late": pct(judged[half:]) if half >= 5 else None, "lessons": [{"about": k.split(":", 1)[1], "type": NAMES[k.split(":", 1)[0]], **{x: know[k].get(x) for x in ("good", "bad", "readers", "posts")}, "weight": round(know[k]["weight"], 2)} for k in top],
            "readers": bool(readers(db)), "week": n}


__all__ = ["features", "judge", "learned", "progress", "readers", "similar", "weigh"]
