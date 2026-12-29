"""Per-source health, recorded on every request made through growth.primary.Fetch (the one HTTP client of the data layer).

note() is cheap and in memory (Fetch calls it on every response, from any thread); flush(db) folds the notes into data_sources.health:

    last_success_at, last_error, last_error_at, last_status, error_streak, calls, errors, p50_ms (median of the last 50 latencies),
    rate_limit: {limited, last_429_at, retry_after_s, until}, recent: the last 20 requests [{at, ok, status, ms}]

A host no source declares (registry.source_for_url) is not recorded. Errors are stored redacted (growth.primary.redact): never a key.
"""

from __future__ import annotations

import statistics
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

_lock = threading.Lock()
_pending: dict[str, list[dict[str, Any]]] = {}
MAX_PENDING = 500  # per source, between flushes
RECENT = 20
LATENCIES = 50


def _now() -> datetime:
    return datetime.now(timezone.utc)


def note(key: str, *, ok: bool, status: int | None = None, ms: float | None = None, error: str = "", retry_after: float | None = None,
         at: datetime | None = None) -> None:
    from app.growth.primary import redact

    ev = {"at": (at or _now()).isoformat(), "ok": bool(ok), "status": status, "ms": None if ms is None else round(float(ms), 1),
          "error": redact(error)[:300] if error else "", "retry_after": retry_after}
    with _lock:
        q = _pending.setdefault(key, [])
        q.append(ev)
        if len(q) > MAX_PENDING:
            del q[: len(q) - MAX_PENDING]


def note_url(url: str, *, ok: bool, status: int | None = None, ms: float | None = None, error: str = "", headers: Any = None) -> None:
    """Fetch's hook: attribute a response (or a network failure) to its source by host."""
    from app.datasources import registry

    key = registry.source_for_url(url)
    if key is None:
        return
    retry_after = None
    if headers is not None and status == 429:
        try:
            retry_after = float(headers.get("Retry-After") or headers.get("retry-after") or 0) or None
        except (TypeError, ValueError, AttributeError):
            retry_after = None
    note(key, ok=ok, status=status, ms=ms, error=error, retry_after=retry_after)


def pending(key: str | None = None) -> dict[str, list[dict[str, Any]]]:
    with _lock:
        return {k: list(v) for k, v in _pending.items() if key is None or k == key}


def reset() -> None:
    with _lock:
        _pending.clear()


def fold(h: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    """The new health dict after these events (pure)."""
    h = dict(h or {})
    lat = list(h.get("latencies") or [])
    recent = list(h.get("recent") or [])
    rl = dict(h.get("rate_limit") or {})
    for ev in events:
        h["calls"] = int(h.get("calls") or 0) + 1
        h["last_run_at"] = ev["at"]
        h["last_status"] = ev.get("status")
        if ev.get("ms") is not None:
            lat.append(ev["ms"])
        if ev["ok"]:
            h["last_success_at"] = ev["at"]
            h["error_streak"] = 0
        else:
            h["errors"] = int(h.get("errors") or 0) + 1
            h["error_streak"] = int(h.get("error_streak") or 0) + 1
            h["last_error"] = ev.get("error") or (f"HTTP {ev.get('status')}" if ev.get("status") else "error")
            h["last_error_at"] = ev["at"]
        if ev.get("status") == 429:
            ra = ev.get("retry_after")
            rl = {"limited": True, "last_429_at": ev["at"], "retry_after_s": ra,
                  "until": (datetime.fromisoformat(ev["at"]) + timedelta(seconds=float(ra or 60))).isoformat()}
        elif ev["ok"] and rl.get("limited"):
            rl = {**rl, "limited": False}
        recent.append({k: ev.get(k) for k in ("at", "ok", "status", "ms")})
    lat = lat[-LATENCIES:]
    h["latencies"] = lat
    h["p50_ms"] = round(statistics.median(lat), 1) if lat else None
    h["recent"] = recent[-RECENT:]
    h["rate_limit"] = rl
    return h


def rate_limited(h: dict[str, Any] | None, now: datetime | None = None) -> bool:
    """A 429 told us to wait and that wait isn't over."""
    rl = (h or {}).get("rate_limit") or {}
    if not rl.get("limited") or not rl.get("until"):
        return False
    try:
        return datetime.fromisoformat(rl["until"]) > (now or _now())
    except ValueError:
        return False


def flush(db: Any) -> int:
    """Write the pending notes into data_sources.health (seeding a built-in row if it has none yet). Returns the sources updated."""
    from app.datasources import registry

    with _lock:
        batch = {k: v for k, v in _pending.items() if v}
        _pending.clear()
    if not batch:
        return 0
    n = 0
    try:
        for key, events in batch.items():
            r = registry.row(db, key)
            if r is None:
                if registry.get(key) is None:
                    continue
                registry.seed(db)
                r = registry.row(db, key)
                if r is None:
                    continue
            r.health = fold(r.health or {}, events)
            n += 1
        db.flush()
    except Exception:
        with _lock:  # keep them for the next flush
            for k, v in batch.items():
                _pending.setdefault(k, [])[:0] = v
        raise
    return n


def flush_quietly(db: Any = None) -> int:
    """flush() that never raises (the data path must not fail because health couldn't be written); commits its own session."""
    import logging

    try:
        if db is not None:  # inside the caller's transaction, in a savepoint: a failure here never spoils the caller's own writes
            with db.begin_nested():
                return flush(db)
        from app.db.session import SessionLocal

        with SessionLocal() as s:
            n = flush(s)
            s.commit()
            return n
    except Exception as e:  # noqa: BLE001
        logging.getLogger(__name__).debug("health flush failed: %s", e)
        return 0
