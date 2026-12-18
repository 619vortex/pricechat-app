"""GPU admission for Price Chat's workers on the DGX Spark: through the Spark's ONE resource manager, the gpu_lease broker.

Owner decision 2026-12-17: "Make gpu_lease the single resource manager for all Spark workloads ... Do not allow isolated workers to
modify another tenant's leases or bypass resource admission." The broker (619vortex/BRAIN gpu_broker.py, docs/platform/GPU_BROKER.md)
listens on /run/vortex-gpu/broker.sock and knows the caller by its uid (pricechat-worker -> tenant "pricechat"); it applies owner
priority, memory reservations, concurrency, class priorities with aging, tenant quotas and lease recovery (a dead process's
socket closes and its lease ends). This module replaces the earlier file gate (/run/spark-gate heavy.lock + breaking flags and the
patch to the Kiwi worker), keeping its interface so the workers barely change:

  heavy(timeout, required, ...)  one GPU unit under a broker lease. Breaking work (required=False, or inside breaking()) asks for
                                 class "service", which the broker serves ahead of "batch". When no lease comes within the timeout,
                                 or the broker refuses or can't be reached, it raises GateBusy: work NEVER runs unadmitted on the
                                 Spark (the old gate let breaking work go ahead without the lock after 120 s; the News Desk then
                                 uses the post's own visual, as for any failed picture).
  lease(kind, timeout, ...)      the same for any other GPU job (the intel worker's Ollama calls: kind "llm").
  breaking(name)                 marks the current thread's work as breaking (class "service"); no files any more.
  ollama_headers()               the headers for an Ollama call that loads a model: {"X-GPU-Lease": <this thread's lease token>}.
                                 On the Spark the workers reach Ollama only through Price Chat's own Ollama proxy (uid pricechat-ollama,
                                 127.0.0.1:11436; 619vortex/BRAIN tools/install_pricechat_proxy.sh), which forwards chat/generate/show/embed
                                 only with a LIVE "pricechat" lease. With no lease held by this thread it raises GateBusy, so the call
                                 is never made (fail closed). Off the Spark: {}.
  batch_wait_reason(me)          only the owner-busy flag now (a hint to not CLAIM a job that would just wait); the broker does the
                                 real arbitration, including breaking-over-batch.

Off the Spark (Windows PC, tests, a box without the broker socket) everything is a no-op and the workers behave as before.
PCW_GATE=off turns it off on purpose. gpu_lease_client.py next to this file is vendored VERBATIM from 619vortex/BRAIN
(test_spark.py pins its checksum).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from pricechat_worker import gpu_lease_client as glc

log = logging.getLogger("spark_gate")

DEFAULT_OWNER_FLAG = "/run/kiwi-owner/busy"
OWNER_TTL_S = 900.0  # the broker's owner_busy_ttl_s and Kiwi's Pressure(owner_flag_ttl_s=900)

# What a lease reserves, by kind (MB). The broker refuses a lease over the tenant's mem_cap_mb, so these must fit the "pricechat"
# tenant in /etc/vortex-gpu/tenants.json. Peaks from install_spark_workers.sh: Qwen-Image-2512 ~42-45 GB, FLUX.2-klein-4B ~17 GB.
# The intel worker's model lives in ollama.service (already resident), so its lease is the broker's minimum.
MEM_MB = {"image:qwen": 46080, "image:klein": 18432, "image": 46080, "llm": 1024}


LEASE_HEADER = "X-GPU-Lease"


class GateBusy(Exception):
    """No GPU admission: the broker gave no lease in time, refused it, or can't be reached."""


def mem_for(kind: str) -> int:
    """Lease size for `kind`; PCW_GPU_MEM_MB_<KIND> (':' -> '_', upper) overrides, e.g. PCW_GPU_MEM_MB_IMAGE_QWEN=44000."""
    env = os.environ.get("PCW_GPU_MEM_MB_" + kind.replace(":", "_").upper())
    if env and env.strip().isdigit():
        return int(env)
    return MEM_MB.get(kind, MEM_MB.get(kind.split(":", 1)[0], 1024))


class Gate:
    def __init__(self, socket: str | None = None, owner_flag: str | None = None, clock: Callable[[], float] = time.time,
                 client: Any = glc) -> None:
        self.client = client
        self.socket = client.socket_path(socket)
        self.owner_flag = owner_flag if owner_flag is not None else (os.environ.get("PCW_OWNER_FLAG") or DEFAULT_OWNER_FLAG)
        self.clock = clock
        # on the Spark the socket exists: from then on, no lease = no GPU work (fail closed)
        self.enabled = os.environ.get("PCW_GATE", "on") != "off" and os.path.exists(self.socket)
        self._local = threading.local()
        self.heavy_held = False
        self.last_lease: dict[str, Any] = {}

    # ------------------------------------------------------------------ reading
    def owner_busy(self) -> bool:
        if not self.enabled or not self.owner_flag:
            return False
        try:
            return (self.clock() - os.stat(self.owner_flag).st_mtime) <= OWNER_TTL_S
        except OSError:
            return False

    def batch_wait_reason(self, me: str | None = None) -> str | None:
        """Why batch work should not CLAIM a job now (None = go). Breaking-over-batch is the broker's job (class priority)."""
        return "owner priority (owner-busy flag)" if self.owner_busy() else None

    def state(self) -> dict[str, object]:
        if not self.enabled:
            return {"enabled": False}
        try:
            self.client.ping(self.socket)
            broker = "ok"
        except Exception as e:  # noqa: BLE001 - reported, not raised
            broker = getattr(e, "code", None) or type(e).__name__
        return {"enabled": True, "manager": "gpu_broker", "broker": broker, "owner_busy": self.owner_busy(),
                "heavy_held": self.heavy_held, "last_lease": dict(self.last_lease)}

    # ------------------------------------------------------------------ breaking (class "service")
    @contextmanager
    def breaking(self, name: str) -> Iterator[bool]:
        """Leases taken by this thread inside the block are breaking work (class "service"). Yields whether the gate is on."""
        prev = getattr(self._local, "breaking", None)
        self._local.breaking = name
        try:
            yield self.enabled
        finally:
            self._local.breaking = prev

    def _breaking(self) -> bool:
        return getattr(self._local, "breaking", None) is not None

    # ------------------------------------------------------------------ leases
    @contextmanager
    def lease(self, kind: str, timeout: float, cls: str | None = None, mem_mb: int | None = None, label: str = "") -> Iterator[bool]:
        """Hold a broker lease for the block (renewed in the background, released at the end or when the process dies).
        Yields True on the Spark, False off it. GateBusy when there is no admission: the caller fails the job."""
        if not self.enabled:
            yield False
            return
        cls = cls or ("service" if self._breaking() else "batch")
        mem = mem_for(kind) if mem_mb is None else int(mem_mb)
        try:
            held = self.client.acquire(cls, mem_mb=mem, kind=kind.split(":", 1)[0], timeout=max(1.0, float(timeout)),
                                       label=label[:80], path=self.socket)
        except self.client.Busy as e:
            raise GateBusy(f"no GPU lease within {timeout:.0f}s ({cls}, {mem} MB): {e}") from None
        except self.client.Refused as e:
            raise GateBusy(f"GPU lease refused by the broker ({e.code}): {e}") from None
        except self.client.BrokerError as e:  # Unavailable and anything else the protocol reports
            raise GateBusy(f"GPU broker unavailable ({e.code}): {e}") from None
        except OSError as e:
            raise GateBusy(f"GPU broker unavailable ({type(e).__name__})") from None
        held.start_renewing()
        prev_token = getattr(self._local, "token", None)
        self._local.token = held.token          # this thread's Ollama calls carry it (ollama_headers)
        self.heavy_held = True
        self.last_lease = {"cls": cls, "kind": kind, "mem_mb": mem, "waited_ms": held.waited_ms, "at": int(self.clock())}
        try:
            yield True
        finally:
            self._local.token = prev_token
            self.heavy_held = False
            try:
                held.release()
            except Exception:  # noqa: BLE001 - the broker also ends it when the socket closes
                log.warning("gpu lease release failed; the broker ends it at socket close or expiry")

    def ollama_headers(self) -> dict[str, str]:
        """{"X-GPU-Lease": token} inside lease()/heavy() on this thread; {} off the Spark. GateBusy on the Spark without a lease:
        the caller does not make the Ollama call (the proxy would refuse it anyway)."""
        if not self.enabled:
            return {}
        token = getattr(self._local, "token", None)
        if not token:
            raise GateBusy("no GPU lease held: an Ollama call that loads a model is not made without one")
        return {LEASE_HEADER: token}

    @contextmanager
    def heavy(self, timeout: float, required: bool = True, stop: Callable[[], bool] | None = None, kind: str = "image",
              mem_mb: int | None = None, label: str = "") -> Iterator[bool]:
        """One heavy GPU unit (the earlier heavy-lock interface). `required=False` marks breaking work: class "service"; it no
        longer means "go ahead without the lock" (no work bypasses admission). `stop` is kept for callers; a shutdown closes the
        socket, which ends the wait."""
        cls = "service" if (not required or self._breaking()) else "batch"
        with self.lease(kind, timeout, cls=cls, mem_mb=mem_mb, label=label) as got:
            yield got


_GATE: Gate | None = None


def ollama_headers() -> dict[str, str]:
    """The process-wide gate's ollama_headers()."""
    return get().ollama_headers()


def get() -> Gate:
    """The process-wide gate (VORTEX_GPU_BROKER / PCW_OWNER_FLAG / PCW_GATE read on first use)."""
    global _GATE
    if _GATE is None:
        _GATE = Gate()
    return _GATE
