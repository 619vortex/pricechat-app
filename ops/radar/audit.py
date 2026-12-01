"""Infrastructure audit of the Intelligence Radar (owner, 2026-12-01 overnight brief: "Audit database growth, memory, API costs and job
scheduling"). Replays the first three days of the real News Desk week on a throwaway SQLite file and measures:

- each pass's time per step (the job runs every 300 s with a 240 s timeout);
- rows and bytes per radar table, and growth per day;
- peak memory of the process.

    cd backend && python ../ops/radar/audit.py [--out ../docs/intel-radar/audit-2026-12-01.json]
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = Path(tempfile.mkdtemp(prefix="radar-audit-")) / "audit.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TMP.as_posix()}"
os.environ.setdefault("SCHEDULER_ENABLED", "false")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "")
sys.path.insert(0, str(ROOT / "backend"))
TABLES = ("rd_items", "rd_entities", "rd_mentions", "rd_threads", "rd_narratives", "rd_contradictions", "rd_claims", "rd_early", "rd_viral", "rd_edges", "rd_catalysts")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=72)
    ap.add_argument("--out", default=str(ROOT / "docs" / "intel-radar" / "audit-2026-12-01.json"))
    a = ap.parse_args()
    from sqlalchemy import text

    from app.config.settings import get_settings
    from app.db.session import SessionLocal, init_db
    from app.radar import engine, replay

    init_db()
    s = get_settings()
    s.radar_mode, s.intel_enabled = "shadow", False
    events = replay.load()
    feed = replay.rows(events)
    start = feed[0][0].replace(minute=0, second=0, microsecond=0)
    end = start + timedelta(hours=a.hours)
    tracemalloc.start()
    steps: dict[str, list[float]] = defaultdict(list)
    totals: list[float] = []
    orig = engine.tick

    def timed(db, now, settings):  # type: ignore[no-untyped-def]
        out = orig(db, now, settings)
        for k, v in (out.get("_seconds") or {}).items():
            steps[k].append(v)
        totals.append(sum((out.get("_seconds") or {}).values()))
        return out

    engine.tick = timed  # type: ignore[assignment]
    t0 = time.perf_counter()
    with SessionLocal() as db:
        run = replay.run(db, s, [e for e in events if (replay._t(e.get("first_seen")) or start) <= end], step=timedelta(minutes=30), end=end)
        counts = {t: db.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar() for t in TABLES}
        sizes = {}
        for t in TABLES:
            cols = [r[1] for r in db.execute(text(f"PRAGMA table_info({t})")).all()]
            expr = " + ".join(f"COALESCE(LENGTH(CAST({c} AS TEXT)), 0)" for c in cols)
            sizes[t] = int(db.execute(text(f"SELECT COALESCE(SUM({expr}), 0) FROM {t}")).scalar() or 0)
    _, peak = tracemalloc.get_traced_memory()
    days = a.hours / 24
    out = {"replayed_hours": a.hours, "ticks": run["ticks"], "reports": run["reports"], "wall_seconds": round(time.perf_counter() - t0, 1),
           "pass_seconds": {"median": round(statistics.median(totals), 3) if totals else None, "p95": round(sorted(totals)[int(0.95 * (len(totals) - 1))], 3) if totals else None,
                            "max": round(max(totals), 3) if totals else None},
           "slowest_steps": sorted(((k, round(statistics.median(v), 3), round(max(v), 3)) for k, v in steps.items()), key=lambda x: -x[2])[:8],
           "rows": counts, "bytes": sizes, "rows_per_day": {t: round(counts[t] / days, 1) for t in TABLES},
           "bytes_per_day": {t: int(sizes[t] / days) for t in TABLES}, "db_file_bytes": TMP.stat().st_size, "peak_python_memory_mb": round(peak / 1e6, 1)}
    Path(a.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("ticks", "wall_seconds", "pass_seconds", "slowest_steps", "rows_per_day", "db_file_bytes", "peak_python_memory_mb")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
