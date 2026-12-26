"""Pre-start housekeeping (runs before uvicorn): free space in the SQLite database when the volume is full.

Before anything else is running, this reports what's on the volume, clears the API cache when space is critically low, and
truncates the WAL so SQLite has free pages to reuse. It never deletes database rows (the retired Pokemon / paper exchange
tables are kept as history). Always exits 0: the app starts either way.

    python -m app.db_reclaim
"""

import os
import sqlite3
import sys


def _path() -> str | None:
    url = os.environ.get("DATABASE_URL", "")
    return url[len("sqlite:///"):] if url.startswith("sqlite:///") else None


def main() -> None:
    path = _path()
    if not path or not os.path.exists(path):
        return
    d = os.path.dirname(path)
    st = os.statvfs(d)
    print(f"db_reclaim: {st.f_bavail * st.f_frsize / 1e6:.1f} MB free in {d}", flush=True)
    # what's on the volume (sizes only), so space problems can be diagnosed from the deploy log
    for name in sorted(os.listdir(d)):
        p = os.path.join(d, name)
        size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(p) for f in fs) if os.path.isdir(p) else os.path.getsize(p)
        print(f"db_reclaim: volume {name}: {size / 1e6:.1f} MB", flush=True)
    # emergency: under 50 MB free, SQLite can't grow its write-ahead log and every write fails. The API cache is only a copy
    # of provider answers (re-fetched on demand), so all of it goes before the app starts.
    if st.f_bavail * st.f_frsize < 50e6:
        cache, gone = os.path.join(d, "cache"), 0
        for root, _, files in os.walk(cache) if os.path.isdir(cache) else []:
            for f in files:
                p = os.path.join(root, f)
                try:
                    gone += os.path.getsize(p)
                    os.remove(p)
                except OSError:
                    pass
        st = os.statvfs(d)
        print(f"db_reclaim: low space: cleared {gone / 1e6:.1f} MB of API cache; {st.f_bavail * st.f_frsize / 1e6:.1f} MB free", flush=True)
    c = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        print("db_reclaim: checkpoint", c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone(), flush=True)
    except sqlite3.Error as e:
        print(f"db_reclaim: checkpoint failed: {e}", file=sys.stderr, flush=True)
    finally:
        c.close()


if __name__ == "__main__":
    main()
