"""Run the Intelligence Radar's historical replay over the full week (2026-11-16 .. 11-23) on a throwaway SQLite database.

    cd backend && python ../ops/radar/replay.py [--step-min 30] [--out ../docs/intel-radar/replay-2026-11-16.json]

Nothing touches production: the database is a temporary file, the PC and the cloud are off (rules only), and nothing is sent anywhere.
Writes the full measurement (JSON) and prints the headline numbers.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = Path(tempfile.mkdtemp(prefix="radar-replay-")) / "replay.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TMP.as_posix()}"
os.environ.setdefault("SCHEDULER_ENABLED", "false")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "")
sys.path.insert(0, str(ROOT / "backend"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--step-min", type=int, default=30)
    ap.add_argument("--out", default=str(ROOT / "docs" / "intel-radar" / "replay-2026-11-16.json"))
    a = ap.parse_args()
    from app.config.settings import get_settings
    from app.db.session import SessionLocal, init_db
    from app.radar import replay

    init_db()
    s = get_settings()
    s.radar_mode = "shadow"  # in this process only
    s.intel_enabled = False  # rules only: no PC, no cloud
    t0 = time.perf_counter()
    with SessionLocal() as db:
        run = replay.run(db, s, step=timedelta(minutes=a.step_min))
        m = replay.evaluate(db)
    m["run"] = {**run, "seconds": round(time.perf_counter() - t0, 1), "step_min": a.step_min}
    Path(a.out).write_text(json.dumps(m, indent=1, default=str), encoding="utf-8")
    imp, so, rel = m["important"], m["stay_out"], m["desk_releases"]
    print(f"ticks {run['ticks']} · reports {run['reports']} · {m['run']['seconds']} s · look-ahead {m['look_ahead_violations']}")
    print(f"important {imp['flagged']}/{imp['n']} flagged ({imp['in_narrative']} in a narrative, {imp['early_signal']} with an early signal), "
          f"median {imp['median_minutes_first_report_to_flag']} min from first report")
    print(f"stay_out escalated {len(so['escalated'])}/{so['n']} · desk releases flagged before release {rel['flagged_before_release']}/{rel['n']} "
          f"(median lead {rel['median_lead_min']} min)")
    print("totals", json.dumps(m["totals"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
