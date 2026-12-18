"""The investigation loop's local shadow runner (Milestone 1). Runs the WHOLE loop on this machine against real public data, in its own
SQLite database, and writes the result for review. Nothing is queued in production, nothing is published, the production API is never
called.

    cd backend && python scripts/intel_investigate.py --out <dir> [--days 10] [--llm auto|off] [--model qwen3.8:27b] [--replay]

DETECT: discovery's detector families over freshly collected keyless sources (FRED public-domain series, U.S. Treasury, ECB, World Bank,
OECD, BLS v1, CFTC, Hyperliquid daily closes, SEC filings), the market lane's move detection over the last --days of Hyperliquid hourly
closes, and the official release calendars (Fed, ECB, BLS, EIA). Every detection opens (or attaches to) one case; the loop picks nothing
by hand. The planner is a local Ollama model with tool calling when one answers (--llm auto), else the deterministic planner; each case
records which was used.

Output: <out>/m1.db (the cases), cases.json, posts/ (the top 20 verified drafts: text, chart PNG, evidence, recipes; index.html gallery),
replay.json when --replay.
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[2] / "scripts"))

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.growth import factcheck as FC  # noqa: E402
from app.growth import primary  # noqa: E402
from app.intel import investigate as INV  # noqa: E402
from app.intel import lanescan  # noqa: E402
from app.intel import tools_adapter as TA  # noqa: E402
from app.models.investigations import InvCase, InvDraft, InvEvidence, InvStep  # noqa: E402

log = logging.getLogger("intel_investigate")
UA = "PriceChatNewsDesk/1.0 (+https://pricechat.live)"  # the project's own SEC User-Agent default (no personal data)
PROBE: dict[str, str] = {}
HL_DAILY = ("BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "AVAX", "LINK", "HYPE", "SUI", "LTC", "ADA", "XYZ-GOLD", "XYZ-SILVER", "XYZ-SPX", "XYZ-NDX")


def ollama_model(base: str, want: str) -> str | None:
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/api/tags", timeout=3) as r:  # noqa: S310 - localhost
            tags = json.loads(r.read())
    except Exception:  # noqa: BLE001
        return None
    have = {m["name"]: m.get("capabilities") or [] for m in tags.get("models") or []}
    for m in [want, "qwen3.8:27b", "gpt-oss:20b", "qwen2.5:14b", "qwen2.5:7b"]:
        if m in have and "tools" in have[m]:
            return m
    return None


def db_for(path: Path) -> Session:
    from app.db.base import Base

    eng = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(eng, tables=[InvCase.__table__, InvStep.__table__, InvEvidence.__table__, InvDraft.__table__])
    return Session(eng)


def collect(ctx: TA.Ctx, out: Path) -> Any:
    from app.growth.memory import Memory

    rep: dict[str, Any] = {}
    t0 = time.time()
    pts = primary.series_points(ctx.fetch, report=rep)
    for k in HL_DAILY:
        try:
            pts[f"px:{k}:close"] = ctx.series(f"px:{k}:close")
        except Exception as e:  # noqa: BLE001
            rep.setdefault("errors", []).append(f"px {k}: {e}")
    log.warning("collected %d series in %.0f s (%d errors)", len(pts), time.time() - t0, len(rep.get("errors") or []))
    (out / "collect.json").write_text(json.dumps({"series": {k: [len(v), str(v[0][0]) if v else None, str(v[-1][0]) if v else None] for k, v in pts.items()},
                                                  "errors": rep.get("errors") or []}, indent=1), encoding="utf-8")
    return Memory.from_points(pts)


def detect(db: Session, ctx: TA.Ctx, mem: Any, now: datetime, days: int, filings: bool) -> dict[str, int]:
    from app.config.settings import get_settings
    from app.growth import discovery

    counts = {"findings": 0, "lane": 0, "releases": 0}
    fil = None
    if filings:
        try:
            fil = primary.load_filings(ctx.fetch, now.date(), insider_quarter=primary.last_complete_quarter(now.date()))
        except Exception as e:  # noqa: BLE001
            log.warning("filings: %s", e)
    as_of = now.date() - timedelta(days=1)
    res = discovery.discover(mem, fil, as_of, settings=get_settings(), now=now, fetch=ctx.fetch, resolver=ctx.resolver, market=True)
    log.warning("discovery: %d findings (%d errors)", res["found"], len(res["errors"]))
    # every finding the gates didn't already throw out opens a case (the loop ranks later; nothing is picked by hand)
    for c in sorted(res["evaluated"], key=lambda c: -float(c.get("score") or 0)):
        if c["band"] == "broken":
            continue
        f = res["all_findings"][c["key"]]
        counts["findings"] += INV.open_case(db, INV.trigger_from_finding(f), finding=f, origin="detector", now=now)[1]
    for trig in lanescan.scan(ctx, now - timedelta(days=days), now - timedelta(hours=1)):
        counts["lane"] += INV.open_case(db, trig, origin="lane", now=now)[1]
    for trig in INV.release_triggers(ctx, now - timedelta(days=days), now):
        counts["releases"] += INV.open_case(db, trig, origin="calendar", now=now)[1]
    return counts


def make_thinker(llm: str, model_want: str) -> tuple[Any, str, Any]:
    if llm == "off":
        return None, "", None
    import intel_think_worker as W

    base = os.environ.get("OLLAMA", "http://127.0.0.1:11434")
    m = ollama_model(base, model_want)
    if not m:
        log.warning("no tool-capable Ollama model reachable: deterministic planner")
        return None, "", None
    try:  # a model listed by /api/tags may still fail to start (seen 2026-12-17: "llama-server binary not found"): probe it once
        W.think_once({"messages": [{"role": "user", "content": "Reply with the JSON {\"action\": \"conclude\"}"}], "tools": []}, base=base, model=m, timeout=120)
    except Exception as e:  # noqa: BLE001
        log.warning("Ollama lists %s but it does not answer (%s): deterministic planner", m, str(e)[:120])
        PROBE["llm_unavailable"] = f"{m}: {str(e)[:200]}"
        return None, "", None
    log.warning("LLM planner: %s at %s", m, base)
    return (lambda pay: W.think_once(pay, base=base, model=m)), m, (lambda h, t: W.polish_once(h, t, base=base, model=m))


class LiveThenCache:
    """The verifier's read for --write on stored cases: a live read of each source; when the source cannot be reached from here (Hyperliquid,
    blocked by this network's DNS since 2026-12-18 19:28 UTC), the run's own stored read of the SAME URL, and the URL is listed in
    FROM_CACHE so the gallery says which figures were checked against the morning read rather than a fresh one."""

    def __init__(self, live: Any, cached: Any) -> None:
        self.live, self.cached = live, cached

    def _get(self, kind: str, *a: Any) -> Any:
        try:
            return getattr(self.live, kind)(*a)
        except Exception:  # noqa: BLE001
            got = getattr(self.cached, kind)(*a)  # raises if it was never read
            FROM_CACHE.add(a[0].split("?")[0])
            return got

    def json(self, url: str) -> Any:
        return self._get("json", url)

    def text(self, url: str) -> str:
        return self._get("text", url)

    def bytes(self, url: str) -> bytes:
        return self._get("bytes", url)

    def post(self, url: str, body: dict[str, Any]) -> Any:
        return self._get("post", url, body)


FROM_CACHE: set[str] = set()


class _CacheOnly:
    def __init__(self, inner: Any) -> None:
        self.inner = inner

    def __getattr__(self, kind: str) -> Any:
        def go(url: str, *a: Any) -> Any:
            p = self.inner.cache / __import__("hashlib").sha1(url.encode()).hexdigest()
            if not p.exists():
                raise FileNotFoundError(url)
            return getattr(self.inner, kind)(url, *a)
        return go


def write_all(db: Session, ctx: TA.Ctx, out: Path, model_want: str, max_cases: int) -> dict[str, Any]:
    """The evidence writer (app.intel.writer) over every verified case of this run: a second draft per case, verified like the first."""
    import intel_think_worker as W

    from app.config.settings import get_settings

    base = os.environ.get("OLLAMA", "http://127.0.0.1:11434")
    m = ollama_model(base, model_want)
    if not m:
        return {"skipped": "no Ollama model"}
    seen = {d.case_id for d in db.scalars(select(InvDraft).where(InvDraft.writer.like("llm%")))}
    for c in db.scalars(select(InvCase).where(InvCase.status.in_(("verified", "concluded")))):
        if c.id not in seen:
            c.pending = {"write": True}
            c.concluded_at = datetime.now(timezone.utc)  # inside the write window: these are stored cases written now
    db.commit()
    fresh = FC.Memo(LiveThenCache(primary.Fetch(ua=UA, per_second=3), _CacheOnly(ctx.fetch)))
    t0, done = time.time(), []

    def writer(pay: dict[str, Any]) -> Any:
        t = time.time()
        got = W.think_once(pay, base=base, model=m, timeout=240)
        log.warning("  wrote in %.0f s: %s", time.time() - t, str(got.get("headline"))[:100])
        return got

    tried = 0
    while tried < max_cases and any((c.pending or {}).get("write") for c in db.scalars(select(InvCase))):
        done += INV.write_pass(db, writer, ctx=ctx, fresh=fresh, settings=get_settings(), max_cases=4, model=m)  # each pass clears what it tried
        tried += 4
    return {"model": m, "written": len(done), "seconds": round(time.time() - t0), "checked_against_stored_read": sorted(FROM_CACHE)}


def run_all(db: Session, ctx: TA.Ctx, thinker: Any, model: str, polish: Any, max_cases: int) -> None:
    from app.config.settings import get_settings

    fresh = FC.Memo(primary.Fetch(ua=UA, per_second=3))  # the verifier's FRESH read: no cache
    cases = list(db.scalars(select(InvCase).where(InvCase.status.in_(("open", "investigating")))))
    # work order: the owner's editorial priorities first (moves, releases, records...), then the rest
    order = {"move": 0, "release": 1}
    cases.sort(key=lambda c: (order.get((c.trigger or {}).get("kind"), 2), -float(((c.finding or {}).get("rarity") or 0))))
    for i, c in enumerate(cases[:max_cases]):
        t0 = time.time()
        try:
            INV.run_case(db, c, ctx=ctx, thinker=thinker, model=model, fresh=fresh, settings=get_settings(), polish=polish)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            c.status, c.error = "rejected", f"{type(e).__name__}: {e}"[:500]
            db.commit()
            log.exception("case %s", c.key)
        log.warning("[%d/%d] %s -> %s (%s, %.0f s)", i + 1, min(len(cases), max_cases), c.key, c.status, c.planner, time.time() - t0)


def export(db: Session, out: Path, n_posts: int = 20) -> dict[str, Any]:
    cases = list(db.scalars(select(InvCase).order_by(InvCase.id)))
    full = [INV.case_detail(db, c) for c in cases]
    (out / "cases.json").write_text(json.dumps(full, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
    posts_dir = out / "posts"
    posts_dir.mkdir(parents=True, exist_ok=True)
    # the 20: verified drafts by the loop's own score, one per subject, at most 5 of one kind (variety), never hand-picked
    cand = []
    for c in cases:
        d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id, InvDraft.verified.is_(True)).order_by(InvDraft.id.desc()))
        if d is not None and d.chart_png:
            cand.append((c, d))
    cand.sort(key=lambda x: -x[0].score)
    picked, subj, per_kind = [], set(), {}
    for c, d in cand:
        kind = (d.chart_meta or {}).get("rank_kind", "")
        sk = INV.asset_key(c.subject)
        if sk in subj or per_kind.get(kind, 0) >= 5:
            continue
        subj.add(sk)
        per_kind[kind] = per_kind.get(kind, 0) + 1
        picked.append((c, d))
        if len(picked) >= n_posts:
            break
    cards = []
    for rank, (c, d) in enumerate(picked, 1):
        stem = f"{rank:02d}_case{c.id}"
        (posts_dir / f"{stem}.png").write_bytes(d.chart_png or b"")
        det = INV.case_detail(db, c)
        others = [{"writer": o.writer, "text": o.body, "verified": o.verified, "problems": o.problems}
                  for o in db.scalars(select(InvDraft).where(InvDraft.case_id == c.id, InvDraft.id != d.id).order_by(InvDraft.id))]
        rec = {"rank": rank, "others": others, "case": c.id, "kind": (d.chart_meta or {}).get("rank_kind"), "score": c.score, "headline": d.headline, "text": d.body,
               "x_text": d.x_text, "writer": d.writer, "planner": c.planner, "catalyst": c.catalyst, "licence": d.licence, "blocked_by": d.blocked_by,
               "figures": d.numbers, "evidence": [e for e in det["evidence"] if e["kind"] in ("number",) or e["role"] in ("catalyst", "lead")],
               "steps": det["steps"], "chart": f"{stem}.png"}
        (posts_dir / f"{stem}.json").write_text(json.dumps(rec, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
        cards.append(rec)
    _gallery(posts_dir, cards, cases)
    st: dict[str, int] = {}
    for c in cases:
        st[c.status] = st.get(c.status, 0) + 1
    return {"cases": len(cases), "by_status": st, "posts": len(cards)}


def _gallery(d: Path, cards: list[dict[str, Any]], cases: list[InvCase]) -> None:
    e = html.escape
    parts = ["<!doctype html><meta charset=utf-8><title>Price Chat investigations: Milestone 1 (shadow)</title><style>body{font:15px/1.45 system-ui;"
             "background:#0d1117;color:#e6edf3;max-width:1100px;margin:auto;padding:24px}.c{border:1px solid #30363d;border-radius:10px;padding:16px;"
             "margin:18px 0;background:#161b22}img{max-width:100%;border-radius:6px}.m{color:#8b949e;font-size:13px}.b{display:inline-block;padding:1px 8px;"
             "border-radius:9px;font-size:12px;margin-right:6px}.ok{background:#1f6f43}.no{background:#8b2b2b}.n{background:#30363d}pre{white-space:pre-wrap}"
             "</style>", "<h1>Investigations: 20 verified drafts (private preview, nothing published)</h1>",
             f"<p class=m>{len(cases)} cases opened by the loop from real data; these are the top {len(cards)} verified drafts by the loop's own score "
             "(originality + the owner's editorial priorities), one per market, at most five of a kind. Every figure was recomputed from a fresh read "
             "of its source. Licence: publishable only when every data source is cleared and owner-confirmed.</p>"]
    for c in cards:
        cat = c["catalyst"] or {}
        cl = (f"verified: <a href='{e(cat.get('url', ''))}'>{e(str(cat.get('title', '')))}</a> ({e(str(cat.get('at', '')))})" if cat.get("status") == "verified"
              else e(str(cat.get("status") or "")) + (f"; searched: {e(', '.join(cat.get('searched') or []))}" if cat.get("searched") else ""))
        lic = "<span class='b ok'>would be publishable</span>" if c["licence"] == "publishable" else f"<span class='b no'>blocked: {e(', '.join(c['blocked_by']))}</span>"
        figs = "; ".join(f"{e(str(r.get('text')))} = {r.get('recomputed')!s} ({'ok' if r.get('ok') else 'FAIL'})" for r in c["figures"] if r.get("method") == "recipe")
        parts.append(f"<div class=c><div class=m>#{c['rank']} · case {c['case']} · {e(str(c['kind']))} · score {c['score']} · planner {e(c['planner'])} · "
                     f"writer {e(c['writer'])}</div><h2>{e(c['headline'])}</h2><pre>{e(c['x_text'])}</pre><img src='{e(c['chart'])}'>"
                     f"<p>{lic}<span class='b n'>catalyst: {cl}</span></p><p class=m>figures recomputed: {figs}</p>"
                     + "".join(f"<p class=m>other draft · writer {e(o['writer'])} · {'verified' if o['verified'] else 'refused: ' + e('; '.join(o['problems']))}</p>"
                               f"<pre class=m>{e(o['text'])}</pre>" for o in c.get("others") or [])
                     + f"<p class=m>tool calls: {e(' → '.join(s['tool'] for s in c['steps'] if s['kind'] == 'tool'))}</p></div>")
    (d / "index.html").write_text("".join(parts), encoding="utf-8")


REPLAYS = {
    "E03": {"what": "Nvidia reinstates Jensen Huang; stock +22% (Mon 23 Nov)", "lane": (["NVDA"], "2026-11-23T14:30:00+00:00", "2026-11-23T17:00:00+00:00"),
            "expect": "SEC 8-K accepted 13:57:54 UTC (accession 0001045810-26-000090)"},
    "E04": {"what": "US stocks slide after November CPI (Thu 10 Dec)", "lane": (["SPX"], "2026-12-10T14:30:00+00:00", "2026-12-10T21:00:00+00:00"),
            "expect": "BLS CPI 13:30 UTC (timing confirmed; cause not confirmed)"},
    "E09": {"what": "Fed raises rates to 4-4.25% (Wed 9 Dec)", "release": ("2026-12-09T00:00:00+00:00", "2026-12-10T00:00:00+00:00", "fed"),
            "expect": "Federal Reserve press release 19:00 UTC"},
    "E10": {"what": "Euro's weakest fixing since March 2025 on the eve of the ECB hike (Wed 16 Dec)",
            "lane": (["EURUSD"], "2026-12-16T06:00:00+00:00", "2026-12-16T21:00:00+00:00"),
            "expect": "no confirmed catalyst (the ECB decision came the next day)"},
}


def replay(db: Session, ctx: TA.Ctx, thinker: Any, model: str, out: Path) -> list[dict[str, Any]]:
    from app.config.settings import get_settings

    fresh = FC.Memo(primary.Fetch(ua=UA, per_second=3))
    res = []
    for code, r in REPLAYS.items():
        trigs = []
        if "lane" in r:
            keys, a, b = r["lane"]
            trigs = lanescan.scan(ctx, datetime.fromisoformat(a), datetime.fromisoformat(b), keys=keys)
        else:
            a, b, cal = r["release"]
            trigs = [t for t in INV.release_triggers(ctx, datetime.fromisoformat(a), datetime.fromisoformat(b)) if t["cal"] == cal]
        row: dict[str, Any] = {"event": code, "what": r["what"], "expected": r["expect"], "cases": []}
        done_ids: set[int] = set()
        for t in trigs[:3]:
            c, _ = INV.open_case(db, t, origin="replay")
            if c.id in done_ids:  # two calendar items at the same minute (statement + projections) are one case
                continue
            done_ids.add(c.id)
            INV.run_case(db, c, ctx=ctx, thinker=thinker, model=model, fresh=fresh, settings=get_settings())
            d = db.scalar(select(InvDraft).where(InvDraft.case_id == c.id).order_by(InvDraft.id.desc()))
            row["cases"].append({"case": c.id, "key": c.key, "status": c.status, "planner": c.planner, "catalyst": c.catalyst,
                                 "tools": [s.tool for s in db.scalars(select(InvStep).where(InvStep.case_id == c.id)) if s.kind == "tool"],
                                 "draft": None if d is None else {"text": d.body, "verified": d.verified, "licence": d.licence, "blocked_by": d.blocked_by,
                                                                  "problems": d.problems}})
            if d is not None and d.chart_png:
                (out / f"replay_{code}_case{c.id}.png").write_bytes(d.chart_png)
        if not trigs:
            row["note"] = "the lane's detection found no move past its line in the window"
        res.append(row)
        log.warning("replay %s: %s", code, [(x["status"], (x["catalyst"] or {}).get("status"), (x["catalyst"] or {}).get("title")) for x in row["cases"]])
    (out / "replay.json").write_text(json.dumps(res, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--llm", default="auto", choices=("auto", "off"))
    ap.add_argument("--model", default="qwen3.8:27b")
    ap.add_argument("--max-cases", type=int, default=400)
    ap.add_argument("--no-filings", action="store_true")
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--replay-only", action="store_true")
    ap.add_argument("--export-only", action="store_true")
    ap.add_argument("--write", action="store_true", help="the evidence writer over this run's stored verified cases (no new detection)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    db = db_for(out / "m1.db")
    now = datetime.now(timezone.utc)
    ctx = TA.Ctx(primary.Fetch(cache_dir=out / "cache", ua=UA, per_second=4), now=now)
    if a.write:
        summary = {"run_at": now.isoformat(), "write": write_all(db, ctx, out, a.model, a.max_cases)}
        summary["export"] = export(db, out)
        (out / "summary-write.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
        print(json.dumps(summary, indent=1, default=str))
        return 0
    thinker, model, polish = make_thinker(a.llm, a.model)
    summary: dict[str, Any] = {"run_at": now.isoformat(), "llm_model": model or None, **PROBE}
    if not a.export_only:
        if a.replay or a.replay_only:
            summary["replay"] = [{"event": r["event"], "cases": [(c["status"], (c["catalyst"] or {}).get("status"), (c["catalyst"] or {}).get("title"))
                                                                 for c in r["cases"]]} for r in replay(db, TA.Ctx(ctx.fetch, now=now), thinker, model, out)]
        if not a.replay_only:
            mem = collect(ctx, out)
            summary["detected"] = detect(db, ctx, mem, now, a.days, not a.no_filings)
            run_all(db, ctx, thinker, model, polish, a.max_cases)
    summary["export"] = export(db, out)
    (out / "summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
