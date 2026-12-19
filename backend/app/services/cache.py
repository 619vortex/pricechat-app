"""Shared in-process single-flight cache: one build per key at a time, generation-based invalidation, optional
serve-stale-while-refreshing and refresh-ahead. Used by the website, arbitrage and YouTube routes.

Keys whose first element is "base" are treated as heavy whole-dataset builds: they never run side by side and release
memory before and after building."""

import logging
import threading
import time as _time
from contextlib import contextmanager
from typing import Any, Iterator

_log = logging.getLogger(__name__)

_lock = threading.Lock()
_generation = 0
_cache: dict[Any, tuple[int, float, Any]] = {}
CACHE_TTL = 60.0  # seconds: "now"-relative values (ages, changes) stay fresh
CACHE_MAX = 512


def invalidate() -> None:
    global _generation
    with _lock:
        _generation += 1
        _cache.clear()


def forget(key: Any) -> None:
    """Drop one small cached value (no memory release pass)."""
    with _lock:
        _cache.pop(key, None)


def evict(match: Any) -> int:
    """Drop cached entries whose key matches (frees memory held by large cached values)."""
    with _lock:
        gone = [k for k in _cache if match(k)]
        for k in gone:
            _cache.pop(k, None)
    if gone:
        release_memory()
    return len(gone)


def release_memory() -> None:
    """Collect garbage and give freed heap pages back to the operating system. CPython keeps freed memory for reuse, so
    after a 200-400 MB build the process would otherwise stay at its peak (and creep towards the container limit)."""
    import gc
    import sys

    gc.collect()
    if sys.platform.startswith("linux"):
        try:
            import ctypes

            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except (OSError, AttributeError):
            pass


def is_cached(key: Any, ttl: float = CACHE_TTL) -> bool:
    return _fresh(key, ttl)[0]


_building: dict[Any, list[Any]] = {}  # key -> [lock, callers using it]: one build per key at a time
_heavy = threading.Lock()  # whole-catalogue builds ("base" rows) never run side by side: each needs ~200-400 MB


def _fresh(key: Any, ttl: float) -> tuple[bool, Any]:
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] == _generation and _time.monotonic() - hit[1] < ttl:
            return True, hit[2]
    return False, None


def cached(key: Any, build: Any, ttl: float = CACHE_TTL, stale: float = 0.0) -> Any:
    """Cached value for `key`, built at most once at a time: concurrent callers wait for the first build and reuse it
    (several page requests after a sync must not each build the 50k-card rows at once: that runs a small server out of
    memory).

    stale > 0 (serve stale, refresh in the background): for `stale` seconds past `ttl` an expired value (same data
    generation; a sync / import still clears it at once) is returned straight away and ONE background thread rebuilds
    it, so no request waits for that rebuild. `build` must then not use the caller's request session (it can run after
    the request has ended): it opens a session of its own."""
    ok, value = _fresh(key, ttl)
    if ok:
        return value
    if stale > 0:
        ok, value = _fresh(key, ttl + stale)
        if ok:
            _refresh_in_background(key, build, ttl)
            return value
    with _locked(key):
        return _build(key, build, ttl)


@contextmanager
def _locked(key: Any) -> Iterator[None]:
    """The key's build lock (one build per key at a time; later callers wait for it, then reuse what it built)."""
    with _lock:
        entry = _building.setdefault(key, [threading.Lock(), 0])
        entry[1] += 1
    try:
        with entry[0]:
            yield
    finally:
        with _lock:  # the last caller drops the lock: keys carry the minute / query, so they'd otherwise pile up forever
            entry[1] -= 1
            if not entry[1] and _building.get(key) is entry:
                del _building[key]


def refresh(key: Any, build: Any, ttl: float = CACHE_TTL, older_than: float = 0.0, keep_stale: bool = True) -> Any:
    """Refresh-ahead (the warm-up job): rebuild `key` when its value is older than `older_than` seconds (or missing, or
    cleared by a sync) while callers keep getting the current value; no request waits. One build per key at a time,
    shared with cached(): callers that find no value at all wait for this build instead of starting their own."""
    ok, value = _fresh(key, older_than)
    if ok:
        return value
    with _locked(key):
        ok, value = _fresh(key, older_than)  # refreshed by the caller we waited for
        if ok:
            return value
        return _store(key, build, keep_stale=keep_stale)


_refreshing: set[Any] = set()  # keys a background refresh is rebuilding right now


def _refresh_in_background(key: Any, build: Any, ttl: float) -> None:
    with _lock:
        if key in _refreshing:
            return
        _refreshing.add(key)

    def run() -> None:
        try:
            refresh(key, build, ttl, older_than=ttl)
        except Exception:  # noqa: BLE001 - visitors keep the stale value; the next request (or the warm-up job) tries again
            _log.exception("background refresh of %s failed", key[:2] if isinstance(key, tuple) else key)
        finally:
            with _lock:
                _refreshing.discard(key)

    threading.Thread(target=run, name="cache-refresh", daemon=True).start()


def _build(key: Any, build: Any, ttl: float) -> Any:
    ok, value = _fresh(key, ttl)  # built by the caller we waited for
    if ok:
        return value
    return _store(key, build, keep_stale=False)


def _store(key: Any, build: Any, keep_stale: bool) -> Any:
    """Build and cache. keep_stale: the current value stays servable during the rebuild (refresh-ahead); otherwise a
    whole catalogue's stale copy goes first, so a cold rebuild never holds two catalogues in memory."""
    heavy = isinstance(key, tuple) and bool(key) and key[0] == "base"
    with _lock:
        gen = _generation
        if heavy and not keep_stale:
            _cache.pop(key, None)  # the stale copy goes BEFORE the rebuild: never two whole catalogues in memory
    now = _time.monotonic()
    if heavy:
        with _heavy:
            release_memory()
            value = build()
        release_memory()  # the build's temporary objects (ORM cards, loaded rows) back to the OS
    else:
        value = build()
    with _lock:
        if gen == _generation:
            if key not in _cache and len(_cache) >= CACHE_MAX:
                _cache.pop(next(iter(_cache)))
            _cache[key] = (gen, now, value)
    if heavy and keep_stale:
        release_memory()  # the replaced catalogue back to the OS
    return value
