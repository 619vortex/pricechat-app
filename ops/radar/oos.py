"""Out-of-sample replay (docs/intel-radar/OOS-PROTOCOL.md). Two steps, so the run never sees the labels:

    cd backend && python ../ops/radar/oos.py run   PERIOD.json RUN.json      # replay the frozen radar over the period
    cd backend && python ../ops/radar/oos.py score PERIOD.json RUN.json LABELS.json OUT.json

Throwaway SQLite; nothing leaves the machine; the PC and the cloud are off (rules only, as in the first replay).
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
from collections import Counter
from datetime import timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def run(period: str, out: str) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="radar-oos-")) / "oos.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{tmp.as_posix()}"
    os.environ.setdefault("SCHEDULER_ENABLED", "false")
    os.environ.setdefault("TELEGRAM_BOT_TOKEN", "")
    sys.path.insert(0, str(ROOT / "backend"))
    from sqlalchemy import select

    from app.config.settings import get_settings
    from app.db.session import SessionLocal, init_db
    from app.models.radar import RdContradiction, RdEarly, RdItem, RdNarrative
    from app.radar import briefing, replay
    from app.radar.memory import story_key

    init_db()
    s = get_settings()
    s.radar_mode, s.intel_enabled = "shadow", False
    d = json.loads(Path(period).read_text(encoding="utf-8"))
    events, posts = d["items"], d.get("benchmark_posts") or []
    missing: dict[int, str] = {}  # thread id -> first time listed as "competitors are missing"
    values: dict[int, float] = {}  # thread id -> highest value score it reached while listed (exclusive or ignored)
    top_threads: dict[int, str] = {}  # Top intelligence (the first thing the owner sees): thread id / item key -> first time shown
    top_keys: dict[str, str] = {}
    top_kind: dict[Any, str] = {}

    def observe(db, t):  # type: ignore[no-untyped-def]
        from app.radar import top

        gaps = briefing.competitors_missing(db, t)
        for r_ in top.rank(db, t, [m for m in gaps if m.get("class") == "exclusive"][:8]):
            o = r_.get("open") or {}
            if o.get("thread"):
                top_threads.setdefault(o["thread"], t.isoformat())
                top_kind.setdefault(o["thread"], r_["kind"])
            if o.get("key"):
                top_keys.setdefault(o["key"], t.isoformat())
                top_kind.setdefault(o["key"], r_["kind"])
        for m in briefing.competitors_missing(db, t):
            if "value" in m:
                values[m["thread"]] = max(values.get(m["thread"], 0.0), float(m["value"]))
            if m.get("class", "exclusive") == "exclusive":
                missing.setdefault(m["thread"], t.isoformat())

    with SessionLocal() as db:
        r = replay.run(db, s, events, step=timedelta(minutes=30), posts=posts, observe=observe)
        ev = replay.evaluate(db, events)
        items = {i.key: i for i in db.scalars(select(RdItem).where(RdItem.key.like("story:%")))}
        n_ev = {e["item"] for n in db.scalars(select(RdNarrative)) for e in (n.evidence or []) if e.get("item")}
        e_ev = {e["item"] for w in db.scalars(select(RdEarly)) for e in (w.evidence or []) if e.get("item")}
        per = {}
        for e in events:
            if e.get("kind") != "news":
                continue
            its = [items[k] for k in (story_key(x["url"]) for x in e.get("sources") or [] if x.get("url")) if k in items]
            ids = {i.id for i in its}
            tids = {i.thread_id for i in its if i.thread_id}
            per[e["id"]] = {"narrative_evidence": bool(ids & n_ev), "early_evidence": bool(ids & e_ev),
                            "missing_at": min((missing[t] for t in tids if t in missing), default=None),
                            "value": max((values[t] for t in tids if t in values), default=None),
                            "top_kind": next(iter([top_kind[t] for t in tids if t in top_kind] + [top_kind[i.key] for i in its if i.key in top_kind]), None),
                            "top_at": min([top_threads[t] for t in tids if t in top_threads] + [top_keys[i.key] for i in its if i.key in top_keys], default=None)}
        signals = [{"title": w.title, "kind": w.kind, "status": w.status, "why": w.why, "detected_at": w.detected_at.isoformat()} for w in db.scalars(select(RdEarly))]
        cx = [{"kind": c.kind, "status": c.status, "a": (c.detail or {}).get("a", {}).get("title"), "b": (c.detail or {}).get("b", {}).get("title")}
              for c in db.scalars(select(RdContradiction))]
        narrs = [{"title": n.title, "level": n.level, "confidence": n.confidence, "first_at": n.first_at.isoformat(), "discovered_at": n.discovered_at.isoformat(),
                  "competitor": n.competitor} for n in db.scalars(select(RdNarrative))]
    Path(out).write_text(json.dumps({"run": r, "evaluate": ev, "per_event": per, "signals": signals, "contradictions": cx, "narratives": narrs}, default=str),
                         encoding="utf-8")
    print(json.dumps({k: ev[k] for k in ("events", "desk_releases", "totals", "look_ahead_violations")}, default=str))


def score(period: str, run_f: str, labels_f: str, out: str) -> None:
    from datetime import datetime

    d = json.loads(Path(period).read_text(encoding="utf-8"))
    rr = json.loads(Path(run_f).read_text(encoding="utf-8"))
    lab = {x["id"]: x for x in json.loads(Path(labels_f).read_text(encoding="utf-8"))}
    rows = {r["id"]: r for r in rr["evaluate"]["rows"]}
    posts = [(datetime.fromisoformat(p["posted_at"].replace(" ", "T")).replace(tzinfo=None), p["headline"]) for p in d.get("benchmark_posts") or []]
    news = {e["id"]: e for e in d["items"] if e["kind"] == "news" and e["id"] in lab}

    def t(s):  # type: ignore[no-untyped-def]
        return datetime.fromisoformat(str(s).replace(" ", "T")).replace(tzinfo=None) if s else None

    def covered_later(e, since):  # type: ignore[no-untyped-def]
        from app.terminal.edmemory import lexical  # word overlap, as the briefing uses

        hits = [pt for pt, h in posts if pt >= since - timedelta(hours=12) and lexical(h, e["title"]) >= 0.25]
        return min(hits) if hits else None

    sys.path.insert(0, str(ROOT / "backend"))
    imp = [i for i in news if lab[i]["tier"] in ("M", "S")]
    surfaced = [i for i in news if rr["per_event"].get(str(i), rr["per_event"].get(i, {})) and any(
        (rr["per_event"].get(str(i)) or rr["per_event"].get(i) or {}).get(k) for k in ("narrative_evidence", "early_evidence", "missing_at"))]
    flagged = [i for i in news if (rows.get(i) or {}).get("flagged_at")]

    def pe(i):  # type: ignore[no-untyped-def]
        return rr["per_event"].get(str(i)) or rr["per_event"].get(i) or {}

    missing = [i for i in news if pe(i).get("missing_at")]
    excl = {"genuine_exclusive": [], "ignored_by_desks": [], "later_covered": [], "important_not_relevant": []}
    for i in missing:
        e, l = news[i], lab[i]
        at = t(pe(i)["missing_at"])
        c = covered_later(e, at) if at else None
        if c and at and c > at + timedelta(hours=24):
            excl["later_covered"].append(e["title"])
        elif l["tier"] in ("M", "S") and l["fin"]:
            excl["genuine_exclusive"].append(e["title"])
        elif l["tier"] in ("N", "X") or not l["fin"]:
            excl["ignored_by_desks"].append(e["title"])
        else:
            excl["important_not_relevant"].append(e["title"])
    def pct(a, b):  # type: ignore[no-untyped-def]
        return round(100 * a / b, 1) if b else None
    valued = [i for i in news if pe(i).get("value") is not None]
    by_level = {}
    for name, lo, hi in (("high", 60, 101), ("medium", 40, 60), ("low", 0, 40)):
        v = [i for i in valued if lo <= pe(i)["value"] < hi]
        by_level[name] = {"n": len(v), "important_pct": pct(sum(1 for i in v if lab[i]["tier"] in ("M", "S")), len(v)),
                          "fin_pct": pct(sum(1 for i in v if lab[i]["fin"]), len(v))}
    by_route = {k: [i for i in news if pe(i).get(k)] for k in ("narrative_evidence", "early_evidence", "missing_at")}
    res = {
        "labelled_news": len(news), "tiers": dict(Counter(lab[i]["tier"] for i in news)), "fin": sum(1 for i in news if lab[i]["fin"]),
        "recall": {"important": len(imp), "flagged": sum(1 for i in imp if i in flagged), "flagged_pct": pct(sum(1 for i in imp if i in flagged), len(imp)),
                   "surfaced": sum(1 for i in imp if i in surfaced), "surfaced_pct": pct(sum(1 for i in imp if i in surfaced), len(imp)),
                   "missed_important": [news[i]["title"] for i in imp if i not in flagged]},
        "precision": {"surfaced": len(surfaced), "important": sum(1 for i in surfaced if i in imp), "important_pct": pct(sum(1 for i in surfaced if i in imp), len(surfaced)),
                      "fin": sum(1 for i in surfaced if lab[i]["fin"]), "fin_pct": pct(sum(1 for i in surfaced if lab[i]["fin"]), len(surfaced)),
                      "by_route": {k: {"n": len(v), "fin_pct": pct(sum(1 for i in v if lab[i]["fin"]), len(v)), "important_pct": pct(sum(1 for i in v if i in imp), len(v))}
                                   for k, v in by_route.items()}},
        "false_positives": {"not_news_X": [news[i]["title"] for i in surfaced if lab[i]["tier"] == "X"],
                            "not_financial": [news[i]["title"] for i in surfaced if not lab[i]["fin"]]},
        "flagged_precision": {"n": len(flagged), "fin_pct": pct(sum(1 for i in flagged if lab[i]["fin"]), len(flagged)),
                              "important_pct": pct(sum(1 for i in flagged if i in imp), len(flagged))},
        "exclusives": {k: {"n": len(v), "examples": v[:6]} for k, v in excl.items()},
        "early_signals": dict(Counter(s["status"] for s in rr["signals"])), "contradictions": rr["contradictions"],
        "desk_releases": rr["evaluate"]["desk_releases"], "look_ahead": rr["evaluate"]["look_ahead_violations"],
        "baseline_desk": {"released": sum(1 for i in news if news[i].get("status") == "released"),
                          "released_fin_pct": pct(sum(1 for i in news if news[i].get("status") == "released" and lab[i]["fin"]),
                                                  sum(1 for i in news if news[i].get("status") == "released")),
                          "released_important_pct": pct(sum(1 for i in news if news[i].get("status") == "released" and i in imp),
                                                        sum(1 for i in news if news[i].get("status") == "released"))},
        "value_levels": by_level,
        "top_intelligence": {"shown": len([i for i in news if pe(i).get("top_at")]),
                             "important_recall_pct": pct(sum(1 for i in imp if pe(i).get("top_at")), len(imp)),
                             "fin_pct": pct(sum(1 for i in news if pe(i).get("top_at") and lab[i]["fin"]), len([i for i in news if pe(i).get("top_at")])),
                             "important_pct": pct(sum(1 for i in news if pe(i).get("top_at") and i in imp), len([i for i in news if pe(i).get("top_at")])),
                             "by_kind": {k: {"n": len(v), "fin_pct": pct(sum(1 for i in v if lab[i]["fin"]), len(v)), "important_pct": pct(sum(1 for i in v if i in imp), len(v))}
                                         for k, v in __import__("itertools").groupby(sorted([i for i in news if pe(i).get("top_kind")], key=lambda i: pe(i)["top_kind"]), key=lambda i: pe(i)["top_kind"])
                                         for v in [list(v)]},
                             "not_relevant": [news[i]["title"] for i in news if pe(i).get("top_at") and not lab[i]["fin"]][:10]},
        "median_latency_min": rr["evaluate"]["important"].get("median_minutes_first_report_to_flag"),
    }
    Path(out).write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("labelled_news", "tiers", "fin", "recall", "precision", "flagged_precision", "early_signals", "desk_releases", "look_ahead",
                                          "baseline_desk", "value_levels", "top_intelligence") if k in res}, ensure_ascii=False, default=str)[:3000])
    print({k: v["n"] for k, v in res["exclusives"].items()})
    _ = statistics


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3])
    else:
        score(*sys.argv[2:6])
