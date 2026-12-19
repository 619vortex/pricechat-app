"""Price Chat Invite Manager in the admin panel (owner, 2026-11-29): the desktop app on the owner's PC keeps running its Telegram
accounts; the admin panel's Community › Invite Manager tab shows and controls it through this relay.

How it works (nothing on the PC is opened to the internet):
- The desktop app's panel link (app/panel_link.py in C:\\AI\\price-chat-invite-manager) long-polls GET /api/invite-manager/pc/next with
  its own bearer token, takes the next request the panel made, runs it against the app's own local API (127.0.0.1) and POSTs the answer
  to /api/invite-manager/pc/result.
- The panel's tab loads the desktop app's own interface (built with its API base set to /api/invite-manager/relay), so every call the
  interface makes, e.g. GET /api/state, arrives here as /api/invite-manager/relay/api/state, waits for the PC's answer and returns it.
- Admin-only: /api/invite-manager/relay/* and /status need the owner's login (admin_guard). Only /api/invite-manager/pc/* is public, and
  it needs the PC token (its SHA-256 is INVITE_MANAGER_PC_TOKEN_SHA256 on the server; the token itself is only on the PC).
- Telegram logins, sessions and the contact database never leave the PC. Requests are held in memory (one server process): a restart
  drops the requests in flight and the panel simply retries.

Refused through the panel: restoring a database backup (it replaces the whole contact database; do it on the PC).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import itertools
import re
import time
from dataclasses import dataclass, field
from typing import Any

PC_WAIT = 25.0  # the PC's long poll
ANSWER_WAIT = 45.0  # how long the panel waits for the PC to answer one request
MAX_QUEUE = 200
REFUSED = (re.compile(r"^api/settings/restore$"),)
ALLOWED = re.compile(r"^api/[A-Za-z0-9_\-/.]{1,200}$")
PHOTOS = "/api/photos/"
RELAY_BASE = "/api/invite-manager/relay"


@dataclass
class Job:
    id: int
    method: str
    path: str
    query: str
    body: str | None
    created: float = field(default_factory=time.monotonic)
    done: asyncio.Future[dict[str, Any]] | None = None


class Relay:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[Job] | None = None
        self.jobs: dict[int, Job] = {}
        self.ids = itertools.count(1)
        self.last_seen: float | None = None  # monotonic
        self.last_seen_wall: float | None = None
        self.agent: dict[str, Any] = {}

    def _q(self) -> asyncio.Queue[Job]:
        if self.queue is None:
            self.queue = asyncio.Queue(MAX_QUEUE)
        return self.queue

    def online(self) -> bool:
        return self.last_seen is not None and time.monotonic() - self.last_seen < PC_WAIT + 20

    def status(self) -> dict[str, Any]:
        return {"online": self.online(), "last_seen": self.last_seen_wall, "agent": self.agent, "waiting": len(self.jobs)}

    async def ask(self, method: str, path: str, query: str, body: str | None) -> dict[str, Any]:
        """One request from the panel: queued for the PC, answered when it replies (or a 503/504 the interface shows)."""
        if not self.online():
            return {"status": 503, "content_type": "application/json",
                    "body": '{"detail": "The Invite Manager on your PC is offline: open Price Chat Invite Manager on the PC."}'}
        job = Job(next(self.ids), method, path, query, body, done=asyncio.get_running_loop().create_future())
        self.jobs[job.id] = job
        try:
            self._q().put_nowait(job)
        except asyncio.QueueFull:
            self.jobs.pop(job.id, None)
            return {"status": 503, "content_type": "application/json", "body": '{"detail": "Too many requests waiting for the PC. Try again."}'}
        try:
            assert job.done is not None
            return await asyncio.wait_for(job.done, ANSWER_WAIT)
        except TimeoutError:
            return {"status": 504, "content_type": "application/json", "body": '{"detail": "The PC did not answer in time. Try again."}'}
        finally:
            self.jobs.pop(job.id, None)

    async def next(self, agent: dict[str, Any] | None = None) -> Job | None:
        """The PC's long poll: the next request, or None after PC_WAIT seconds."""
        self.last_seen, self.last_seen_wall = time.monotonic(), time.time()
        if agent:
            self.agent = {k: str(v)[:80] for k, v in agent.items() if k in ("version", "port", "accounts")}
        q = self._q()
        deadline = time.monotonic() + PC_WAIT
        while (left := deadline - time.monotonic()) > 0:
            try:
                job = await asyncio.wait_for(q.get(), left)
            except TimeoutError:
                break
            if job.id in self.jobs and job.done is not None and not job.done.done():
                return job
        self.last_seen, self.last_seen_wall = time.monotonic(), time.time()
        return None

    def answer(self, job_id: int, status: int, content_type: str, body_b64: str) -> bool:
        self.last_seen, self.last_seen_wall = time.monotonic(), time.time()
        job = self.jobs.get(job_id)
        if job is None or job.done is None or job.done.done():
            return False
        raw = base64.b64decode(body_b64.encode()) if body_b64 else b""
        if content_type.startswith("application/json"):
            text = raw.decode("utf-8", "replace").replace(PHOTOS, RELAY_BASE + PHOTOS)  # pictures load through the relay too
            job.done.set_result({"status": status, "content_type": content_type, "body": text})
        else:
            job.done.set_result({"status": status, "content_type": content_type or "application/octet-stream", "raw": raw})
        return True


RELAY = Relay()


def path_problem(path: str) -> str:
    """Why the panel may not relay this path ("" = it may)."""
    if not ALLOWED.match(path) or ".." in path:
        return "Not an Invite Manager address."
    if any(r.match(path) for r in REFUSED):
        return "Restoring a database backup is only possible on the PC itself."
    return ""


def token_ok(settings: Any, authorization: str | None) -> bool:
    want = str(getattr(settings, "invite_manager_pc_token_sha256", "") or "").strip().lower()
    if not want or not authorization or not authorization.startswith("Bearer "):
        return False
    got = hashlib.sha256(authorization[len("Bearer "):].strip().encode()).hexdigest()
    return hmac.compare_digest(got, want)
