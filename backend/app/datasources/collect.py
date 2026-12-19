"""Scheduled collection for sources added in Admin (declarative, app/datasources/spec.py): each enabled source with schedule_seconds > 0
and an endpoint that declares a series is collected into Market Memory (mm_series, source = the source's key) when it is due.

The built-in sources keep their own jobs (growth.collect, growth.discovery); this job only runs Admin-added ones. It is registered as
"datasources.collect" only when DATASOURCES_COLLECT_ENABLED is true (default off). Nothing here publishes.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.datasources import health, licence, registry, spec, tools


def due(row: Any, now: datetime) -> bool:
    if row.builtin or not row.enabled or int(row.schedule_seconds or 0) <= 0:
        return False
    last = ((row.meta or {}).get("last_collect") or {}).get("at")
    if not last:
        return True
    return (now - datetime.fromisoformat(last)).total_seconds() >= int(row.schedule_seconds)


def run_due(db: Any, settings: Any = None, now: datetime | None = None, fetch: Any = None) -> dict[str, Any]:
    from app.growth import store

    now = now or datetime.now(timezone.utc)
    out: dict[str, Any] = {"sources": 0, "written": {}, "errors": [], "skipped": []}
    for r in registry.rows(db):
        if not due(r, now):
            continue
        if not licence.allowed(r.key, "internal", settings):
            out["skipped"].append(f"{r.key}: licence ({licence.decide(r.key, 'internal', settings).reason})")
            continue
        c = spec.SpecCollector(r)
        pts = c.points(fetch or tools._new_fetch())
        for k, v in pts.items():
            out["written"][k] = store.upsert(db, k, v, r.key[:30])
        out["errors"] += [f"{r.key}: {e}" for e in c.errors]
        r.meta = {**(r.meta or {}), "last_collect": {"at": now.isoformat(), "series": len(pts), "errors": len(c.errors)}}
        out["sources"] += 1
    health.flush(db)
    db.commit()
    return out
