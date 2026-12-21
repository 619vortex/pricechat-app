"""The live shadow newsroom on this machine: the app's own scheduler (app/scheduler) running only the discovery jobs, on its own SQLite
database, with a page at http://127.0.0.1:8791 that shows what they find. It publishes nothing: no bot, channel or social account is
configured, and those variables are blanked before the app loads.

    python scripts/intel_newsroom.py --home ~/pricechat-newsroom/data [--port 8791] [--lease-client DIR] [--no-model]

Jobs: intel.wire, intel.wire_docs, intel.wire_slow, intel.wire_crypto, intel.wire_discover (app.intel.wirejobs), intel.investigate (the existing loop) and growth.history (once a day).
Restart-safe: job rows, queues and what was already told are in the database; the scheduler lease keeps a second copy on standby.
The model (--model) runs on this machine under a GPU broker lease, taken when a document needs it and given back after 15 idle seconds;
while the owner is using the GPU the documents wait in line. The page listens on the loopback address only."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND.parent / "scripts")]
UA = "research-client/1.0"
OLLAMA = os.environ.get("OLLAMA", "http://127.0.0.1:11434")
IDLE_S = 15.0
log = logging.getLogger("newsroom")


def environment(home: Path) -> None:
    """This process's settings. Anything that could reach production or an account is blanked, whatever the shell had."""
    if any(os.environ.get(k) for k in ("RAILWAY_PROJECT_ID", "RAILWAY_SERVICE_ID", "RAILWAY_ENVIRONMENT_ID")):
        raise SystemExit("not on a hosting platform: this is the local shadow newsroom")
    for k in list(os.environ):
        if k.endswith(("_TOKEN", "_API_KEY", "_SECRET", "_PASSWORD_HASH")) or k.startswith(("TELEGRAM_", "X_", "SCHEDULER_")):
            os.environ.pop(k)
    home.mkdir(parents=True, exist_ok=True)
    os.environ.update(DATABASE_URL=f"sqlite:///{(home / 'newsroom.db').as_posix()}", SECRETS_FILE=str(home / "unused.secrets"), ENVIRONMENT="development", TELEGRAM_BOT_TOKEN="",
                      ANTHROPIC_API_KEY="", OPENAI_API_KEY="", INTEL_WIRE="shadow", INTEL_INVESTIGATE="shadow", GROWTH_HISTORY_ENABLED="true", INTEL_ENABLED="false")


class Model:
    """The local model under one broker lease at a time. Raises official.Waiting when the GPU isn't free, so documents keep their place."""

    def __init__(self, name: str, client_dir: str) -> None:
        self.name, self.lock, self.held, self.used = name, threading.RLock(), None, 0.0
        sys.path.insert(0, client_dir)
        import gpu_lease_client

        self.glc = gpu_lease_client
        threading.Thread(target=self._idle, daemon=True, name="gpu-idle").start()

    def customers(self) -> bool:
        """A Kiwi or Price Chat customer holds the GPU or waits for it."""
        with contextlib.suppress(Exception):
            return any(t.get("holders") or t.get("waiting") for t in self.glc.status()["tenants"].values() if not t.get("owner"))
        return False  # the broker can't be asked: acquire() below says the same, as Waiting

    def _hold(self) -> None:
        from app.intel.official import Waiting

        if self.customers():  # customers come first: this work can always wait
            self.drop()
            raise Waiting("customers are using the GPU")
        if self.held is not None and self.held.expires_at - time.time() < 2:  # its renewal was refused: the GPU went to someone else
            self.drop()
        if self.held is None:
            try:
                self.held = self.glc.acquire("batch", mem_mb=24000, kind="intel.shadow", timeout=20, label="shadow-newsroom").start_renewing()
            except Exception as e:  # noqa: BLE001 - busy, paused or refused: later
                raise Waiting(f"no GPU now ({type(e).__name__})") from e

    def drop(self) -> None:
        import httpx

        if self.held is not None:
            with contextlib.suppress(Exception):
                httpx.post(f"{OLLAMA}/api/generate", json={"model": self.name, "keep_alive": 0}, timeout=20)
            self.held.release()
            self.held = None

    def _idle(self) -> None:
        while True:
            time.sleep(3)
            if self.held is not None and time.monotonic() - self.used > IDLE_S and self.lock.acquire(blocking=False):
                try:
                    self.drop()
                finally:
                    self.lock.release()

    def ask(self, system: str, user: str, schema: dict[str, Any]) -> Any:
        import httpx

        with self.lock:
            self._hold()
            try:
                r = httpx.post(f"{OLLAMA}/api/chat", timeout=180, json={"model": self.name, "stream": False, "think": False, "format": schema, "keep_alive": "2m",
                               "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 400}, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
                r.raise_for_status()
                return json.loads(r.json()["message"]["content"])
            finally:
                self.used = time.monotonic()

    def think(self, payload: dict[str, Any]) -> Any:
        """An investigation step or a written draft; None when the GPU is busy (the plain planner takes the step)."""
        import intel_think_worker as IT

        from app.intel.official import Waiting

        with self.lock:
            try:
                self._hold()
                return IT.think_once(payload, base=OLLAMA, model=self.name)
            except Waiting:
                return None
            finally:
                self.used = time.monotonic()


class Search:
    """The Spark's installed SearXNG and Crawl4AI (/opt/kiwi-worker/research), run as this service's own short-lived processes on a private Unix
    socket in its own folder. Nothing is shared with the customer worker: not its process, its queue or what customers ask."""

    def __init__(self, root: str, home: Path) -> None:
        sys.path.append(root)
        from kiwi_worker.handlers.research import Web  # type: ignore[import-not-found]

        self.web = Web(str(Path(root) / "research"), str(home))

    def search(self, q: str) -> list[dict[str, Any]]:
        return self.web.search(q)

    def read(self, urls: list[str], timeout: int) -> list[dict[str, Any]]:
        return self.web.read(urls, timeout)

    def rest(self) -> None:
        self.web.side.stop()


class Saving:
    """Saves what a job has written so far before each slow call (a page, the model), so no write lock is held while it waits: the other
    jobs share this one SQLite file. Only from the job's own thread: a session is not shared between threads."""

    def __init__(self, db: Any, target: Any) -> None:
        self._db, self._target, self._thread = db, target, threading.get_ident()

    def _save(self) -> None:
        if threading.get_ident() == self._thread:
            self._db.commit()

    def __call__(self, *a: Any, **k: Any) -> Any:
        self._save()
        return self._target(*a, **k)

    def __getattr__(self, name: str) -> Any:
        got = getattr(self._target, name)
        return Saving._method(self, got) if callable(got) else got

    def _method(self, fn: Any) -> Any:
        def call(*a: Any, **k: Any) -> Any:
            self._save()
            return fn(*a, **k)
        return call


def page_server(port: int, compare: tuple[Path, Path, datetime] | None = None) -> ThreadingHTTPServer:
    """The loopback page. `compare` = (this newsroom's database, another newsroom's database, from when): the Comparison tab, read only."""
    from app.db.session import SessionLocal
    from app.intel import investigate, newsroom
    from app.models.investigations import InvDraft

    html = (BACKEND / "app" / "intel" / "newsroom.html").read_bytes()
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Page(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.headers.get("Host") not in hosts:  # another site's page can't read this one through a rebound name
                return self._send(403, "text/plain", b"")
            path = self.path.split("?")[0]
            if path == "/":
                return self._send(200, "text/html; charset=utf-8", html)
            if path == "/compare":
                if compare is None:
                    return self._send(404, "text/plain", b"")
                from app.intel import compare as CMP

                own, other, since = compare
                return self._send(200, "application/json", json.dumps(CMP.build(other, own, since), ensure_ascii=False, default=str).encode())
            with SessionLocal() as db:
                if path == "/state":
                    return self._send(200, "application/json", json.dumps(newsroom.snapshot(db), ensure_ascii=False, default=str).encode())
                if path.startswith("/picture/") and path[9:].isdigit():
                    d = db.get(InvDraft, int(path[9:]))
                    if d is not None and d.chart_png:
                        return self._send(200, "image/png", d.chart_png)
            return self._send(404, "text/plain", b"")

        def do_POST(self) -> None:  # noqa: N802
            """One thing only: the owner's verdict on a story. Feedback for the editorial memory; it publishes nothing."""
            if self.headers.get("Host") not in hosts or self.headers.get("Origin", "").removeprefix("http://") not in hosts or self.headers.get("Content-Type") != "application/json":
                return self._send(403, "text/plain", b"")
            if self.path != "/review" or not 0 < int(self.headers.get("Content-Length") or 0) < 4000:
                return self._send(404, "text/plain", b"")
            try:
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with SessionLocal() as db:
                    investigate.review(db, int(b["id"]), str(b["verdict"]), str(b.get("reason") or ""))
            except (KeyError, ValueError, TypeError) as e:
                return self._send(422, "text/plain", str(e).encode())
            return self._send(200, "application/json", b"{}")

        def _send(self, code: int, kind: str, body: bytes) -> None:
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "private, max-age=86400" if kind == "image/png" else "no-store"),
                         ("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a: Any) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Page)


async def serve(a: argparse.Namespace) -> None:
    from app.config.settings import get_settings
    from app.db.session import SessionLocal, init_db
    from app.growth import longhistory, primary
    from app.intel import investigate, wirejobs
    from app.newsdesk import photos
    from app.scheduler.lease import SchedulerLeaseHolder
    from app.scheduler.scheduler import JobSpec, Scheduler

    init_db()
    s = get_settings()
    photos.UA = {"User-Agent": UA}  # a research run never names the project to an outside service
    model = None if a.no_model else Model(a.model, a.lease_client)

    def fetch() -> Any:
        return primary.Fetch(ua=UA, timeout=30, on_result=lambda *_a, **_k: None)

    async def investigations(ctx: Any) -> dict[str, Any]:
        def work() -> Any:
            think = Saving(ctx.db, model.think) if model else None
            return investigate.tick(ctx.db, s, ctx.now, fetch=Saving(ctx.db, fetch()), thinker=think, writer=think, model=a.model if model else "", max_cases=2)

        r = await asyncio.to_thread(work)
        return json.loads(json.dumps(r, default=str))

    async def history(ctx: Any) -> dict[str, Any]:
        return await asyncio.to_thread(longhistory.collect, ctx.db, settings=s, fetch=primary.Fetch(ua=UA, timeout=120, on_result=lambda *_a, **_k: None))

    if (Path(a.search_root) / "research").is_dir():
        try:
            wirejobs.SEARCH = Search(a.search_root, Path(a.home).expanduser())
        except Exception as e:  # noqa: BLE001 - no search engine means no leads; every other source still works
            log.warning("newsroom: no search: %s: %s", type(e).__name__, e)

    specs = wirejobs.specs(s, ask=model.ask if model else None, make_fetch=fetch) + [
        JobSpec("intel.investigate", "Investigations (shadow)", "The existing investigation loop, two cases a pass", 300, investigations, initial_delay_seconds=120, timeout_seconds=1800, own_lane=True),
        JobSpec("growth.history", "Long history", "Once a day", 86400, history, initial_delay_seconds=5, timeout_seconds=3600, retry_failed_seconds=3600, own_lane=True)]
    sched = Scheduler(SessionLocal, specs, lease=SchedulerLeaseHolder(SessionLocal, name="newsroom"))
    cmp = None
    if a.compare_with:
        since = datetime.fromisoformat(a.compare_since.replace("Z", "+00:00")) if a.compare_since else datetime.now(timezone.utc)
        cmp = (Path(a.home).expanduser() / "newsroom.db", Path(a.compare_with).expanduser(), since if since.tzinfo else since.replace(tzinfo=timezone.utc))
    server = page_server(a.port, cmp)
    threading.Thread(target=server.serve_forever, daemon=True, name="page").start()
    sched.start()
    log.warning("newsroom: http://127.0.0.1:%s, jobs: %s", a.port, ", ".join(sched.specs))
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    await stop.wait()
    await sched.stop()
    server.shutdown()
    if wirejobs.SEARCH is not None:
        wirejobs.SEARCH.rest()
    if model:
        model.drop()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--model", default="qwen3.8:27b")
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--lease-client", default=str(Path.home() / "vortex" / "robot-brain-lab"))
    ap.add_argument("--search-root", default="/opt/kiwi-worker")
    ap.add_argument("--compare-with", default="", help="another newsroom's database, read only, for the Comparison tab")
    ap.add_argument("--compare-since", default="", help="when the comparison starts (ISO time); default: when this newsroom starts")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    environment(Path(a.home).expanduser())
    asyncio.run(serve(a))
    os._exit(0)  # a worker thread may still be inside a slow read; everything is committed per find, and the lease is released


if __name__ == "__main__":
    main()
