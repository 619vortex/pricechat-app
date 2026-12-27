"""Print the owner's executive report (app/terminal/dailyops) without sending it or writing anything.

    python scripts/owner_report_preview.py                      # the database the app's settings point at
    python scripts/owner_report_preview.py --db /path/copy.db   # a SQLite file (opened read-only, immutable)
    python scripts/owner_report_preview.py --now 2026-12-26T11:45:00Z --numbers

The database is opened read-only: SQLite with a mode=ro&immutable=1 URI (no -wal/-shm files are created), Postgres with
default_transaction_read_only. No migration runs, no Telegram client is made, the once-a-day sent-marker is never touched (tick() is not
called). Owner settings that decide what is measured (TERMINAL_FINDINGS, PULSE_OWN_METRICS, SCHEDULER_DISABLED_JOBS ...) come from the
environment, as in the app.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _engine(url: str):  # type: ignore[no-untyped-def]
    from sqlalchemy import create_engine, event

    if url.startswith("sqlite"):
        path = url.split("///", 1)[1] if "///" in url else ""
        if not path or path == ":memory:" or not os.path.exists(path):
            raise SystemExit(f"no SQLite file at {path!r}")
        eng = create_engine(f"sqlite:///file:{quote(os.path.abspath(path))}?mode=ro&immutable=1&uri=true")

        @event.listens_for(eng, "connect")
        def _ro(conn, _rec):  # type: ignore[no-untyped-def]
            conn.execute("PRAGMA query_only = ON")

        return eng
    eng = create_engine(url, connect_args={"options": "-c default_transaction_read_only=on"} if url.startswith("postgres") else {})

    @event.listens_for(eng, "begin")
    def _ro_tx(conn):  # type: ignore[no-untyped-def]
        if conn.dialect.name == "postgresql":
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")

    return eng


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", help="a SQLite file to read instead of the app's DATABASE_URL")
    ap.add_argument("--now", help="render as of this UTC time (ISO 8601), e.g. 2026-12-26T11:45:00Z")
    ap.add_argument("--numbers", action="store_true", help="also print the collected numbers (JSON) and which sections had no data")
    a = ap.parse_args()

    from sqlalchemy.orm import Session

    from app.config.settings import get_settings
    from app.terminal import dailyops

    settings = get_settings()
    url = f"sqlite:///{a.db}" if a.db else str(settings.database_url)
    now = datetime.fromisoformat(a.now.replace("Z", "+00:00")) if a.now else datetime.now(timezone.utc)
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    with Session(_engine(url)) as db:
        data = dailyops.collect(db, now, settings)
        text = dailyops.render(data, now)
        db.rollback()  # nothing was written; never commit
    print(text)
    print(f"\n({len(text)} characters)")
    if a.numbers:
        missing = [k for k in ("tg", "x", "news", "ads", "community", "awaiting", "needs") if data.get(k) is None]
        print("\nno data:", ", ".join(missing) or "none", "| failed:", ", ".join(data["failed"]) or "none")
        print(json.dumps({k: v for k, v in data.items()}, default=str, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
