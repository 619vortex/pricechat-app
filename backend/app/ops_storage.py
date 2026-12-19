"""Storage report (2026-11-29 resource audit): one log line at startup with what takes space on the data volume and in the database,
so the disk can be audited without a shell on the server. Read-only: it lists sizes; it never deletes anything.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
TOP_N = 12


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    total = 0
    for root, _dirs, files in os.walk(p, onerror=lambda e: None):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return total


def volume(root: Path) -> list[tuple[str, int]]:
    """The volume's top-level entries (one level down inside a big directory such as cache/), largest first."""
    out: list[tuple[str, int]] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return out
    for e in entries:
        size = _size(e)
        if e.is_dir() and size > 50 * 1024 * 1024:
            try:
                for sub in e.iterdir():
                    out.append((f"{e.name}/{sub.name}", _size(sub)))
                continue
            except OSError:
                pass
        out.append((e.name, size))
    return sorted(out, key=lambda x: -x[1])


def tables(db_path: str) -> list[tuple[str, int]]:
    """Largest tables by bytes (SQLite dbstat), else by rows."""
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return []
    try:
        try:
            rows = con.execute("SELECT name, SUM(pgsize) FROM dbstat GROUP BY name ORDER BY 2 DESC LIMIT ?", (TOP_N,)).fetchall()
            return [(str(n), int(b)) for n, b in rows]
        except sqlite3.Error:
            names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            counts = []
            for n in names:
                try:
                    counts.append((f"{n} (rows)", int(con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0])))
                except sqlite3.Error:
                    continue
            return sorted(counts, key=lambda x: -x[1])[:TOP_N]
    finally:
        con.close()


def report(settings: Any) -> dict[str, Any]:
    url = str(getattr(settings, "database_url", "") or "")
    db_path = url.split("sqlite:///", 1)[1] if url.startswith("sqlite:///") else ""
    root = Path(os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or (Path(db_path).parent if db_path else "."))
    vol = volume(root)
    tabs = tables(db_path) if db_path else []
    mb = lambda b: f"{b / 1048576:,.0f} MB" if b >= 1048576 else f"{b / 1024:,.0f} KB"  # noqa: E731
    logger.info("Storage report: volume %s: %s | database tables: %s", root, "; ".join(f"{n} {mb(s)}" for n, s in vol[:TOP_N]),
                "; ".join(f"{n} {mb(s) if not n.endswith('(rows)') else s}" for n, s in tabs))
    return {"volume": vol, "tables": tabs}
