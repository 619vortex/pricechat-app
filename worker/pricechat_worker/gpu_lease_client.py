#!/usr/bin/env python3
# VORTEX_GPU_LEASE_CLIENT_V1 — the one client for the Spark GPU broker.
"""gpu_lease_client.py — ask the Spark's GPU broker for a lease.

VENDOR THIS FILE VERBATIM. It is stdlib only and imports nothing from the Vortex
repo, so the Kiwi worker, the Price Chat workers and the Kiwi Ollama proxy can
copy it into their own trees and still speak exactly the broker's protocol.

The broker (gpu_broker.py) listens on a Unix socket, default
/run/vortex-gpu/broker.sock (override: VORTEX_GPU_BROKER). It identifies the
caller by the kernel (SO_PEERCRED uid of the connection), never by anything
this client sends, so there is no credential here to leak or forge.

    import gpu_lease_client as glc

    # a whole job: lease held, renewed in the background, released at the end
    # (and released by the broker if this process dies: the socket closes)
    with glc.lease("service", mem_mb=8192, kind="image", timeout=120) as l:
        run_job(keep_alive=l.keep_alive)

    # the Kiwi Ollama proxy, for X-GPU-Lease (fail closed: any error is False)
    if not glc.lease_is_valid(header_token, tenant="kiwi"):
        refuse()

Errors: Unavailable (no broker / connection lost), Refused (policy said no: the
`code` says why, e.g. quota_exhausted, class_not_allowed, not_yours) and Busy
(no lease within the timeout; `code` == "timeout", the message says what it
waited behind).

Wire protocol (one JSON object per line, each way, on one connection):
    -> {"v": 1, "op": "acquire", "cls": "service", "mem_mb": 8192, "kind": "image",
        "timeout": 120, "lease_s": 900, "label": "job-42"}
    <- {"ok": true, "token": "...", "expires_at": 1.7e9, "keep_alive": "10m", ...}
    <- {"ok": false, "error": "quota_exhausted", "message": "..."}
ops: ping, acquire, renew, release, status, validate, pause.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
from contextlib import contextmanager

BUILD = "VORTEX_GPU_LEASE_CLIENT_V1"
PROTOCOL = 1
DEFAULT_SOCKET = "/run/vortex-gpu/broker.sock"
ENV_SOCKET = "VORTEX_GPU_BROKER"
MAX_LINE = 1 << 20
CALL_TIMEOUT_S = 10.0
log = logging.getLogger("vortex.gpu_lease_client")


class BrokerError(RuntimeError):
    def __init__(self, message, code="error"):
        super().__init__(message)
        self.code = code


class Unavailable(BrokerError):
    """No broker answered, or the connection to it was lost."""


class Refused(BrokerError):
    """The broker's policy refused the request; waiting will not change it."""


class Busy(BrokerError):
    """No lease could be granted within the caller's timeout."""


def socket_path(path=None) -> str:
    return str(path or os.environ.get(ENV_SOCKET) or DEFAULT_SOCKET)


def _error(resp) -> BrokerError:
    code = str(resp.get("error") or "error")
    msg = str(resp.get("message") or code)
    return (Busy if code == "timeout" else Refused)(msg, code)


class Connection:
    """One connection to the broker. Leases granted on it are tied to it: when
    it closes (or the process holding it dies) the broker releases them."""

    def __init__(self, path=None, timeout=CALL_TIMEOUT_S, bind=None):
        self.path = socket_path(path)
        self._timeout = float(timeout)
        self._lock = threading.Lock()
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            if bind:                       # tests: a named client end the broker can see
                s.bind(bind)
            s.settimeout(self._timeout)
            s.connect(self.path)
        except OSError as e:
            s.close()
            raise Unavailable("GPU broker not reachable at %s (%s)"
                              % (self.path, type(e).__name__), "unavailable") from None
        self._sock = s
        self._rf = s.makefile("rb")

    def call(self, op, timeout=None, **args) -> dict:
        req = dict(args, op=op, v=PROTOCOL)
        with self._lock:
            if self._sock is None:
                raise Unavailable("connection to the GPU broker is closed", "unavailable")
            try:
                self._sock.settimeout(self._timeout if timeout is None else float(timeout))
                self._sock.sendall(json.dumps(req).encode("utf-8") + b"\n")
                line = self._rf.readline(MAX_LINE)
            except OSError as e:
                self._close_locked()
                raise Unavailable("GPU broker connection failed (%s)" % type(e).__name__,
                                  "unavailable") from None
            if not line:
                self._close_locked()
                raise Unavailable("the GPU broker closed the connection", "unavailable")
        try:
            resp = json.loads(line.decode("utf-8"))
        except ValueError:
            raise Unavailable("the GPU broker sent an unreadable answer", "unavailable") from None
        if not resp.get("ok"):
            raise _error(resp)
        return resp

    def _close_locked(self):
        s, self._sock = self._sock, None
        if s is not None:
            try:
                self._rf.close()
            finally:
                s.close()

    def close(self):
        with self._lock:
            self._close_locked()

    @property
    def closed(self):
        return self._sock is None


class Lease:
    """A granted lease. Holds its connection open for its whole life."""

    def __init__(self, conn, grant):
        self.conn = conn
        self.token = grant["token"]
        self.expires_at = float(grant["expires_at"])
        self.keep_alive = grant.get("keep_alive")
        self.cls = grant.get("cls")
        self.mem_mb = grant.get("mem_mb")
        self.lease_s = float(grant.get("lease_s") or 60)
        self.waited_ms = grant.get("waited_ms")
        self.tenant = grant.get("tenant")
        self.released = None               # the release answer (metering), once released
        self._stop = threading.Event()
        self._thread = None

    def renew(self, lease_s=None) -> dict:
        r = self.conn.call("renew", token=self.token, lease_s=lease_s)
        self.expires_at = float(r["expires_at"])
        return r

    def release(self) -> dict:
        """Give the lease back. Returns the broker's metering ({"held_s": ...})."""
        self._stop.set()
        if self.released is not None:
            return self.released
        try:
            self.released = self.conn.call("release", token=self.token)
        except BrokerError as e:
            # a closed connection already released it on the broker side
            self.released = {"ok": False, "error": e.code}
        finally:
            self.conn.close()
        return self.released

    def start_renewing(self, every=None):
        """Renew in a background thread every `every` s (default a third of
        the lease) until released. A refused renewal stops the thread; the
        lease then ends at its expiry."""
        every = float(every or max(1.0, self.lease_s / 3.0))

        def loop():
            while not self._stop.wait(every):
                try:
                    self.renew()
                except BrokerError as e:
                    log.warning("event=gpu_lease_renew_failed code=%s", e.code)
                    return
        self._thread = threading.Thread(target=loop, name="gpu-lease-renew", daemon=True)
        self._thread.start()
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


def acquire(cls="batch", mem_mb=0, kind="", timeout=60.0, lease_s=None, label="",
            path=None, bind=None) -> Lease:
    """Wait up to `timeout` s for a lease. The returned Lease keeps its socket
    open; release() it (or use lease()) when done."""
    conn = Connection(path, bind=bind)
    try:
        grant = conn.call("acquire", timeout=float(timeout) + 15.0, cls=cls,
                          mem_mb=int(mem_mb or 0), kind=str(kind or ""),
                          wait=float(timeout), lease_s=lease_s, label=str(label or ""))
    except BaseException:
        conn.close()
        raise
    return Lease(conn, grant)


@contextmanager
def lease(cls="batch", mem_mb=0, kind="", timeout=60.0, lease_s=None, label="",
          path=None, renew_every=None, bind=None):
    """with lease("service", mem_mb=4096, kind="tts"): ... — renewed in the
    background while the block runs, released when it ends."""
    held = acquire(cls, mem_mb=mem_mb, kind=kind, timeout=timeout, lease_s=lease_s,
                   label=label, path=path, bind=bind)
    held.start_renewing(renew_every)
    try:
        yield held
    finally:
        held.release()


def _once(op, path=None, bind=None, **args) -> dict:
    conn = Connection(path, bind=bind)
    try:
        return conn.call(op, **args)
    finally:
        conn.close()


def ping(path=None) -> dict:
    return _once("ping", path)


def status(path=None) -> dict:
    """The owner sees everything; any other tenant sees its own leases and
    aggregate totals."""
    return _once("status", path)


def release(token, path=None) -> dict:
    """Release by token from a new connection (same tenant only)."""
    return _once("release", path, token=str(token))


def pause(on=True, ttl_s=None, path=None) -> dict:
    """Owner only: stop (or resume) granting new customer leases."""
    return _once("pause", path, on=bool(on), ttl_s=ttl_s)


def validate(token, tenant, path=None) -> dict:
    """For a configured validator uid (the Kiwi Ollama proxy): is `token` a live
    lease of `tenant`? -> {"live": bool, ...}."""
    return _once("validate", path, token=str(token or ""), tenant=str(tenant or ""))


def lease_is_valid(token, tenant, path=None) -> bool:
    """validate() that never raises: any error, a missing token or a broker
    that is down all answer False (fail closed)."""
    if not token or not tenant:
        return False
    try:
        return validate(token, tenant, path).get("live") is True
    except Exception:
        return False


if __name__ == "__main__":
    import sys
    op = sys.argv[1] if len(sys.argv) > 1 else "status"
    print(json.dumps({"ping": ping, "status": status}[op](), indent=2))
