"""The AI editor's learning memory (owner, 2026-11-30: "Improve learning memory with semantic matching, confidence scores and measurable
lesson effectiveness").

Semantic matching
- Every story title gets an embedding from the owner's PC (job intel.embed, nomic-embed-text, the Intelligence Engine's channel; free),
  stored on ed_decisions.vec as int8 (base64, ~1 KB). Similar past decisions are found by cosine similarity, so "Fed holds rates" and
  "FOMC leaves benchmark unchanged" match although they share no word.
- While a story has no embedding yet (the PC is off), a lexical similarity stands in: words and word pairs with tickers and names
  normalised (BTC = Bitcoin), light stemming, plus character 4-grams for spelling variants. similarity() says which one it used.

Lessons (ed_lessons)
- Drawn daily from the labelled record per scope (a beat, or a lane such as filings or market moves): "missed" (it held back stories that
  mattered), "noise" (it chose stories nobody cared about), "original" (it backed stories no desk had, and they mattered: reinforced).
- confidence = the Wilson lower bound (90%) of the error share in that scope: a lesson from 2 of 3 is weaker than one from 20 of 30, and
  the prompt shows the number.
- Measured effect: when a lesson becomes active, the scope's error rate over the previous 14 days is its baseline. Every decision records
  which lessons were in its prompt (facts.lessons); the error rate on those decisions is "after". effect = before - after, with the counts.
- A lesson that hasn't helped after RETIRE_AFTER decisions in its scope is retired (with the reason); the editor stops seeing it. A retired
  lesson can come back only on stronger evidence (REACTIVATE).
"""

from __future__ import annotations

import base64
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.benchmark import EdDecision, EdLesson

WINDOW = timedelta(days=14)
ACTIVATE = 0.20  # confidence needed to show a lesson to the editor
REACTIVATE = 0.35
RETIRE_AFTER = 12  # decisions in scope that saw the lesson before it is judged
MIN_ERRORS = {"missed": 2, "noise": 3, "original": 2}
PROMPT_LESSONS = 6
READER_LESSONS = 3
EMBED_PER_TICK = 30
SIM_EXAMPLE = 0.55  # combined similarity needed for a past decision to count as similar
Z = 1.645  # 90% one-sided

STOP = set("a an the of to in on for and or with at by from as is are was were be been it its this that after before over under into than "
           "amid says said new report reports reported says will would could may might up down per vs via about more most".split())
ALIASES = [(re.compile(r"\$?\bbtc\b", re.I), "bitcoin"), (re.compile(r"\$?\beth\b|\bethereum\b", re.I), "ether"), (re.compile(r"\$?\bsol\b", re.I), "solana"),
           (re.compile(r"\bfomc\b|\bfederal reserve\b|\bthe fed\b", re.I), "fed"), (re.compile(r"\bs&p\s*500\b|\bspx\b", re.I), "sp500"),
           (re.compile(r"\bsec\b|\bsecurities and exchange commission\b", re.I), "sec"), (re.compile(r"\betfs?\b", re.I), "etf"),
           (re.compile(r"\bmicrostrategy\b|\bsaylor\b", re.I), "strategy"), (re.compile(r"\binterest rates?\b|\brates\b", re.I), "rate"),
           (re.compile(r"\btariffs?\b", re.I), "tariff")]


# ------------------------------------------------------------------ vectors

def encode(vec: list[float]) -> str:
    v = np.asarray(vec, dtype=np.float32)
    n = float(np.linalg.norm(v)) or 1.0
    q = np.clip(np.round(v / n * 127.0), -127, 127).astype(np.int8)
    return base64.b64encode(q.tobytes()).decode()


_CACHE: dict[str, np.ndarray] = {}


def decode(s: str | None) -> np.ndarray | None:
    if not s:
        return None
    v = _CACHE.get(s)
    if v is None:
        try:
            v = np.frombuffer(base64.b64decode(s), dtype=np.int8).astype(np.float32)
        except (ValueError, TypeError):
            return None
        n = float(np.linalg.norm(v))
        if not n:
            return None
        v = v / n
        if len(_CACHE) > 5000:
            _CACHE.clear()
        _CACHE[s] = v
    return v


def norm_words(text: str) -> list[str]:
    t = text or ""
    for rx, rep in ALIASES:
        t = rx.sub(rep, t)
    words = re.findall(r"[a-z0-9][a-z0-9&.\-']*", t.lower())
    out = []
    for w in words:
        w = w.strip(".'-")
        if not w or w in STOP or len(w) < 2:
            continue
        for suf in ("ing", "ed", "es", "s"):
            if len(w) > len(suf) + 3 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        out.append(w)
    return out


def lexical(a: str, b: str) -> float:
    """Cosine over words, word pairs and character 4-grams (0..1)."""
    def feats(t: str) -> Counter[str]:
        w = norm_words(t)
        c: Counter[str] = Counter(w)
        c.update(f"{x}_{y}" for x, y in zip(w, w[1:]))
        for x in w:
            if len(x) >= 5:
                c.update(f"#{x[i:i + 4]}" for i in range(len(x) - 3))
        return c
    fa, fb = feats(a), feats(b)
    if not fa or not fb:
        return 0.0
    dot = sum(v * fb.get(k, 0) for k, v in fa.items())
    return dot / math.sqrt(sum(v * v for v in fa.values()) * sum(v * v for v in fb.values()))


def similarity(a_title: str, a_vec: str | None, b_title: str, b_vec: str | None) -> tuple[float, str]:
    """(0..1, "semantic" | "lexical"). Embeddings: nomic cosine rescaled (unrelated news titles sit near 0.45, the same story near 0.85+),
    blended with the lexical score; without both embeddings, lexical alone (rescaled so the same thresholds hold)."""
    lex = lexical(a_title, b_title)
    va, vb = decode(a_vec), decode(b_vec)
    if va is not None and vb is not None and va.shape == vb.shape:
        cos = float(np.dot(va, vb))
        sem = max(0.0, min(1.0, (cos - 0.45) / 0.4))
        return round(0.75 * sem + 0.25 * lex, 3), "semantic"
    return round(min(1.0, lex * 1.4), 3), "lexical"


def embed_queue(db: Session, now: datetime, settings: Any) -> dict[str, int]:
    """Ask the PC for embeddings of recent stories without one (only while it is online: these are free but not urgent), and collect answers."""
    from app.intel import channel, router
    from app.models.intel import IntelJob

    got = 0
    waiting = list(db.scalars(select(EdDecision).where(EdDecision.vec.is_(None), EdDecision.first_seen >= now - WINDOW)
                              .order_by(EdDecision.id.desc()).limit(400)))
    pending = {int((d.facts or {}).get("vec_job") or 0): d for d in waiting if (d.facts or {}).get("vec_job")}
    if pending:
        for j in db.scalars(select(IntelJob).where(IntelJob.id.in_(list(pending)))):
            d = pending[j.id]
            if j.status != "done" and j.status not in ("failed", "expired"):
                continue
            out = (j.result or {}).get("output") if j.result_by == "pc" else None
            if isinstance(out, list) and out:
                d.vec = encode([float(x) for x in out])
                got += 1
            d.facts = {k: v for k, v in (d.facts or {}).items() if k != "vec_job"}
    asked = 0
    if channel.pc_online(db, now, settings):
        for d in waiting:
            if asked >= EMBED_PER_TICK:
                break
            if d.vec or (d.facts or {}).get("vec_job"):
                continue
            job = router.enqueue(db, "intel.embed", {"text": d.title[:300], "purpose": "document"}, "bulk", key=f"edvec:{d.id}", now=now, settings=settings)
            if job is None:
                break
            d.facts = {**(d.facts or {}), "vec_job": job.id}
            asked += 1
    db.flush()
    return {"embedded": got, "asked": asked}


def similar(db: Session, d: EdDecision, k: int = 4) -> list[dict[str, Any]]:
    """The most similar judged past decisions, mistakes and originals first among equals: the editor's memory, with the similarity shown."""
    past = list(db.scalars(select(EdDecision).where(EdDecision.label.isnot(None), EdDecision.id != (d.id or 0))
                           .order_by(EdDecision.id.desc()).limit(800)))
    scored = []
    for p in past:
        s, how = similarity(d.title, d.vec, p.title, p.vec)
        if s < SIM_EXAMPLE:
            continue
        orig = (p.outcome or {}).get("original")
        scored.append((s + (0.08 if not p.correct else 0.0) + (0.05 if orig else 0.0), s, how, p))
    scored.sort(key=lambda x: -x[0])
    return [{"id": p.id, "title": p.title[:140], "decided": p.decision, "outcome": (p.outcome or {}).get("summary", ""), "right": bool(p.correct),
             "similarity": s, "how": how, "original": (p.outcome or {}).get("original"), "lane": p.lane} for _, s, how, p in scored[:k]]


# ------------------------------------------------------------------ lessons

def wilson_lower(k: int, n: int, z: float = Z) -> float:
    if n <= 0:
        return 0.0
    p = k / n
    den = 1 + z * z / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - spread) / den)


def _scopes(d: EdDecision) -> list[tuple[str, str]]:
    out = [("beat", d.beat or "other")]
    if d.lane not in ("news",):
        out.append(("lane", d.lane))
    return out


def _err(kind: str, ds: list[EdDecision]) -> tuple[int, int, list[EdDecision]]:
    """(errors, base, the error cases) for a lesson kind over these labelled decisions."""
    if kind == "missed":
        base = [d for d in ds if d.label]
        errs = [d for d in base if d.decision != "publish"]
    elif kind == "noise":
        base = [d for d in ds if d.decision == "publish"]
        errs = [d for d in base if not d.label]
    else:  # original: share of its publish calls that were stories no desk had first, and mattered
        base = [d for d in ds if d.decision == "publish"]
        errs = [d for d in base if d.label and (d.outcome or {}).get("original")]
    return len(errs), len(base), errs


LANE_WORDS = {"filing": "SEC filings", "exchange": "exchange announcements", "market": "market moves", "anomaly": "market anomalies",
              "record": "price records", "cross": "cross-asset moves", "lead": "stories Watcher.Guru had first"}


def _text(kind: str, scope: tuple[str, str], k: int, n: int, eg: list[EdDecision]) -> str:
    what = LANE_WORDS.get(scope[1], scope[1]) if scope[0] == "lane" else f"{scope[1]} stories"
    ex = "; ".join(f"\"{x.title[:70]}\"" + (f" ({(x.outcome or {}).get('summary', '')[:60]})" if kind != "noise" else "") for x in eg[:2])
    if kind == "missed":
        return f"You held back {k} of {n} {what} that mattered (e.g. {ex}). Publish confirmed {what} like these."
    if kind == "noise":
        return f"{k} of your {n} publish calls on {what} were stories no desk carried and markets ignored (e.g. {ex}). Be stricter on {what}."
    return f"{k} of your {n} publish calls on {what} were stories we had before any other desk, and they mattered (e.g. {ex}). Keep backing confirmed {what} early."


def _rate(kind: str, ds: list[EdDecision]) -> dict[str, Any]:
    k, n, _ = _err(kind, ds)
    return {"n": n, "k": k, "rate": round(k / n, 3) if n else None}


def refresh_lessons(db: Session, now: datetime) -> dict[str, int]:
    """Recompute every lesson from the last WINDOW of labelled decisions, activate, measure and retire."""
    rows = list(db.scalars(select(EdDecision).where(EdDecision.label.isnot(None), EdDecision.first_seen >= now - 2 * WINDOW)))
    recent = [d for d in rows if _aware(d.first_seen) >= now - WINDOW]
    groups: dict[tuple[str, str], list[EdDecision]] = {}
    for d in recent:
        for sc in _scopes(d):
            groups.setdefault(sc, []).append(d)
    have = {lz.key: lz for lz in db.scalars(select(EdLesson).where(EdLesson.kind != "readers"))}
    counts: Counter[str] = Counter()
    for sc, ds in groups.items():
        for kind in ("missed", "noise", "original"):
            k, n, errs = _err(kind, ds)
            key = f"{kind}:{sc[0]}:{sc[1]}"[:120]
            lz = have.get(key)
            conf = round(wilson_lower(k, n), 3)
            if lz is None:
                if k < MIN_ERRORS[kind]:
                    continue
                lz = EdLesson(key=key, kind=kind, scope={sc[0]: sc[1]}, text="", status="candidate", evidence_n=0, errors_n=0, confidence=0.0, shown=0, stats={})
                db.add(lz)
                have[key] = lz
            lz.evidence_n, lz.errors_n, lz.confidence = n, k, conf
            if k >= MIN_ERRORS[kind]:
                lz.text = _text(kind, sc, k, n, errs)
            if lz.status == "candidate" and k >= MIN_ERRORS[kind] and conf >= ACTIVATE:
                _activate(lz, rows, sc, now)
                counts["activated"] += 1
            elif lz.status == "retired" and k >= MIN_ERRORS[kind] and conf >= REACTIVATE and lz.retired_at and now - _aware(lz.retired_at) >= timedelta(days=7):
                _activate(lz, rows, sc, now)
                counts["reactivated"] += 1
    for lz in have.values():
        if lz.status != "active" or lz.kind == "readers":  # readers' lessons are validated by app/newsdesk/readers on their own record
            continue
        sc = next(iter((lz.scope or {}).items()), ("beat", "other"))
        saw = [d for d in rows if lz.id in ((d.facts or {}).get("lessons") or []) and _in_scope(d, sc)]
        after = _rate(lz.kind, saw)
        before = (lz.stats or {}).get("before") or {"n": 0, "k": 0, "rate": None}
        effect = round(before["rate"] - after["rate"], 3) if before.get("rate") is not None and after.get("rate") is not None else None
        if lz.kind == "original":  # reinforcement: higher is better
            effect = -effect if effect is not None else None
        verdict = "measuring" if after["n"] < RETIRE_AFTER else ("helping" if (effect or 0) > 0.02 else "not helping")
        lz.stats = {**(lz.stats or {}), "after": after, "effect": effect, "verdict": verdict, "measured_at": now.isoformat()}
        if verdict == "not helping":
            lz.status, lz.retired_at = "retired", now
            lz.retire_reason = (f"no improvement after {after['n']} decisions (error rate {before.get('rate')} before, {after['rate']} after)")[:200]
            counts["retired"] += 1
    db.flush()
    return dict(counts)


def _aware(v: datetime) -> datetime:
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v


def _in_scope(d: EdDecision, sc: tuple[str, str]) -> bool:
    return (d.beat or "other") == sc[1] if sc[0] == "beat" else d.lane == sc[1]


def _activate(lz: EdLesson, rows: list[EdDecision], sc: tuple[str, str], now: datetime) -> None:
    base = [d for d in rows if _in_scope(d, sc) and now - WINDOW <= _aware(d.first_seen) <= now]
    lz.status, lz.activated_at, lz.retired_at, lz.retire_reason = "active", now, None, None
    lz.stats = {"before": _rate(lz.kind, base), "after": {"n": 0, "k": 0, "rate": None}, "effect": None, "verdict": "measuring"}


def for_prompt(db: Session, d: EdDecision | None = None, limit: int = PROMPT_LESSONS) -> list[EdLesson]:
    """Active lessons for one story: its own scopes first, then the strongest others; at most 2 reinforcement lessons."""
    act = [lz for lz in db.scalars(select(EdLesson).where(EdLesson.status == "active"))]
    mine = set(_scopes(d)) if d is not None else set()

    def rank(lz: EdLesson) -> tuple[int, float]:
        sc = next(iter((lz.scope or {}).items()), ("", ""))
        return (0 if tuple(sc) in mine else 1, -lz.confidence)
    act.sort(key=rank)
    out, orig, readers = [], 0, 0
    for lz in act:
        if lz.kind == "original":
            if orig >= 2:
                continue
            orig += 1
        if lz.kind == "readers":  # what readers enjoy (app/newsdesk/readers, live only): at most READER_LESSONS, after the story's own scope
            if readers >= READER_LESSONS:
                continue
            readers += 1
        out.append(lz)
        if len(out) >= limit:
            break
    return out


def view(db: Session) -> list[dict[str, Any]]:
    rows = list(db.scalars(select(EdLesson).order_by(EdLesson.status, EdLesson.confidence.desc())))
    return [{"id": lz.id, "kind": lz.kind, "scope": lz.scope, "text": lz.text, "status": lz.status, "confidence": lz.confidence,
             "evidence": lz.evidence_n, "errors": lz.errors_n, "shown": lz.shown, "before": (lz.stats or {}).get("before"),
             "after": (lz.stats or {}).get("after"), "effect": (lz.stats or {}).get("effect"), "verdict": (lz.stats or {}).get("verdict"),
             "activated_at": _aware(lz.activated_at).isoformat() if lz.activated_at else None, "retire_reason": lz.retire_reason}
            for lz in rows if lz.text and not (lz.kind == "readers" and lz.status == "candidate")]
