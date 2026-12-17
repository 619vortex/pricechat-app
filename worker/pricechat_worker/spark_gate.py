"""The DGX Spark's shared resource gate, Price Chat's side (owner, 2026-12-17: "Reuse the shared resource manager").

There is ONE gate on the Spark, and it is the Kiwi worker's (619vortex/BRAIN kiwi_worker/gpu.py: Pressure, OllamaGuard, the owner-busy
flag). This module only speaks its file protocol, so Price Chat's workers and the Kiwi worker coordinate without a second manager:

  /run/kiwi-owner/busy        the owner-busy flag (Kiwi's, unchanged). Touched by the owner's Vortex; valid for 900 s after its last
                              touch. Batch work of every tenant does not START while it is set. Breaking intel is not paused by it
                              (docs: scratchpad plan2/resources.md G2): it runs on a small, already-resident model.
  /run/spark-gate/heavy.lock  flock(2): ONE heavy in-process GPU unit at a time across tenants (Price Chat pictures, Kiwi image.generate).
                              Root-owned, mode 0644: every tenant opens it read-only; flock needs no write access.
  /run/spark-gate/breaking.*  "breaking work is running": one file per writer (breaking.intel, breaking.images), touched at start and every
                              30 s while it runs, removed at the end; stale after 120 s (a crashed writer can't hold it). Batch work
                              (Qwen slot pictures, Kiwi image.generate and doc.analyze) does not START a new unit while one is fresh.
                              Anti-starvation: a writer may hold it at most 40 % of any rolling hour; past that it stops touching
                              (breaking work still runs, batch is just no longer asked to wait).

The directory is created by worker/spark/install_spark_workers.sh (tmpfiles.d: 0775 root:pricechat-worker), so only Price Chat's
worker user can write breaking flags. Without the directory (Windows PC, tests, a box without the installer) every call is a no-op and
the workers behave exactly as before.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

log = logging.getLogger("spark_gate")
DEFAULT_DIR = "/run/spark-gate"
DEFAULT_OWNER_FLAG = "/run/kiwi-owner/busy"
OWNER_TTL_S = 900.0  # the same TTL as Kiwi's Pressure(owner_flag_ttl_s=900)
BREAKING_TTL_S = 120.0
REFRESH_S = 30.0
HOUR_CAP = 0.40  # share of a rolling hour one writer may hold its breaking flag


class GateBusy(Exception):
    """The heavy lock did not come free within the wait budget."""


class Gate:
    def __init__(self, path: str | None = None, owner_flag: str | None = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep, poll_s: float = 0.25) -> None:
        self.path = Path(path if path is not None else (os.environ.get("PCW_GATE_DIR") or DEFAULT_DIR))
        self.owner_flag = owner_flag if owner_flag is not None else (os.environ.get("PCW_OWNER_FLAG") or DEFAULT_OWNER_FLAG)
        self.clock, self.sleep, self.poll_s = clock, sleep, poll_s
        self.enabled = fcntl is not None and os.environ.get("PCW_GATE", "on") != "off" and self.path.is_dir()
        self._held: list[list[float]] = []  # [start, end] of this process's breaking holds (end = inf while held)
        self._mu = threading.Lock()
        self._capped_logged = False
        self.heavy_held = False

    # ------------------------------------------------------------------ reading
    def _fresh(self, p: Path | str, ttl: float) -> bool:
        try:
            return (self.clock() - os.stat(p).st_mtime) <= ttl
        except OSError:
            return False

    def owner_busy(self) -> bool:
        if not self.enabled or not self.owner_flag:
            return False
        return self._fresh(self.owner_flag, OWNER_TTL_S)

    def breaking_active(self, ignore: str | None = None) -> str | None:
        """The name of a fresh breaking flag other than `ignore`, else None."""
        if not self.enabled:
            return None
        try:
            names = sorted(p.name for p in self.path.glob("breaking.*"))
        except OSError:
            return None
        for n in names:
            who = n.split(".", 1)[1]
            if who != ignore and self._fresh(self.path / n, BREAKING_TTL_S):
                return who
        return None

    def batch_wait_reason(self, me: str | None = None) -> str | None:
        """Why batch work must not start a unit now (None = go)."""
        if self.owner_busy():
            return "owner priority (owner-busy flag)"
        who = self.breaking_active(ignore=me)
        return f"breaking work running ({who})" if who else None

    def state(self) -> dict[str, object]:
        if not self.enabled:
            return {"enabled": False}
        return {"enabled": True, "owner_busy": self.owner_busy(), "breaking": self.breaking_active(), "heavy_held": self.heavy_held}

    # ------------------------------------------------------------------ the breaking flag
    def _held_last_hour(self, now: float) -> float:
        start = now - 3600.0
        self._held = [h for h in self._held if h[1] > start]
        return sum(min(h[1], now) - max(h[0], start) for h in self._held)

    def _touch(self, name: str) -> bool:
        now = self.clock()
        with self._mu:
            if self._held_last_hour(now) > HOUR_CAP * 3600.0:
                if not self._capped_logged:
                    log.warning("breaking flag held over %d%% of the last hour: not raised (batch is not asked to wait)", HOUR_CAP * 100)
                    self._capped_logged = True
                return False
            self._capped_logged = False
        try:
            p = self.path / f"breaking.{name}"
            with open(p, "a"):
                pass
            os.utime(p, None)
            return True
        except OSError as e:
            log.warning("breaking flag not written (%s)", type(e).__name__)
            return False

    @contextmanager
    def breaking(self, name: str) -> Iterator[bool]:
        """Mark breaking work as running for the duration (refreshed every 30 s). Yields whether the flag is up."""
        if not self.enabled:
            yield False
            return
        up = self._touch(name)
        hold = [self.clock(), float("inf")]
        if up:
            with self._mu:
                self._held.append(hold)
        done = threading.Event()

        def refresh() -> None:
            while not done.wait(REFRESH_S):
                self._touch(name)

        t = threading.Thread(target=refresh, name=f"breaking-{name}", daemon=True)
        if up:
            t.start()
        try:
            yield up
        finally:
            done.set()
            hold[1] = self.clock()
            if up:
                try:
                    os.unlink(self.path / f"breaking.{name}")
                except OSError:
                    pass

    # ------------------------------------------------------------------ the heavy lock
    @contextmanager
    def heavy(self, timeout: float, required: bool = True, stop: Callable[[], bool] | None = None) -> Iterator[bool]:
        """Hold the cross-tenant heavy-GPU lock. Waits up to `timeout` s. When it stays taken: GateBusy if `required`, else go on
        without it (yields False; used by breaking work, which must not wait behind a stuck batch unit)."""
        if not self.enabled:
            yield False
            return
        fd = None
        try:
            fd = os.open(self.path / "heavy.lock", os.O_RDONLY)
        except OSError as e:
            log.warning("heavy.lock unavailable (%s): going on without it", type(e).__name__)
        got = False
        if fd is not None:
            deadline = self.clock() + max(0.0, timeout)
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[union-attr]
                    got = True
                    break
                except BlockingIOError:
                    pass
                if self.clock() >= deadline or (stop is not None and stop()):
                    break
                self.sleep(self.poll_s)
        try:
            if fd is not None and not got:
                if required:
                    raise GateBusy(f"the Spark's heavy-GPU lock stayed taken for {timeout:.0f}s")
                log.warning("heavy-GPU lock still taken after %.0fs: breaking work goes ahead without it", timeout)
            self.heavy_held = got
            yield got
        finally:
            self.heavy_held = False
            if fd is not None:
                if got:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_UN)  # type: ignore[union-attr]
                    except OSError:
                        pass
                os.close(fd)


_GATE: Gate | None = None


def get() -> Gate:
    """The process-wide gate (built on first use from PCW_GATE_DIR / PCW_OWNER_FLAG)."""
    global _GATE
    if _GATE is None:
        _GATE = Gate()
    return _GATE
