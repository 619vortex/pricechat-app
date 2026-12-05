"""Replay the real News Desk week (2026-11-16 .. 11-23) through the radar, then save what each Terminal view would have shown at the end
of the week: the briefing, narratives, early signals, contradictions, claims, the calendar, an entity profile, hidden connections and
the learning scorecard. Used for the visual preview with actual examples. Throwaway SQLite; nothing leaves the machine.

    cd backend && python ../ops/radar/preview_data.py OUT_DIR
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = Path(tempfile.mkdtemp(prefix="radar-preview-")) / "preview.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TMP.as_posix()}"
os.environ.setdefault("SCHEDULER_ENABLED", "false")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "")
sys.path.insert(0, str(ROOT / "backend"))


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    out.mkdir(parents=True, exist_ok=True)
    from app.config.settings import get_settings
    from app.db.session import SessionLocal, init_db
    from app.radar import briefing, early, graph, learning, replay, view

    init_db()
    s = get_settings()
    s.radar_mode, s.intel_enabled = "shadow", False
    with SessionLocal() as db:
        run = replay.run(db, s, step=timedelta(minutes=30))
        end = replay._t(run["end"])
        dirs = graph.directory(db, end)
        top = dirs[0]["key"] if dirs else None
        views = {"briefing": briefing.build(db, end, s), "radar": view.memory_view(db, end), "narratives": view.narratives_view(db, end),
                 "contradictions": view.contradictions_view(db, end), "claims": view.claims_view(db, end), "early": early.view(db, end),
                 "entities": {"entities": dirs, "connections": graph.connections(db, end)}, "entity": graph.profile(db, top, end) if top else None,
                 "learning": learning.view(db, end)}
    for k, v in views.items():
        (out / f"{k}.json").write_text(json.dumps(v, default=str), encoding="utf-8")
    print(json.dumps({"end": run["end"], "entity": top, "files": sorted(views)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
