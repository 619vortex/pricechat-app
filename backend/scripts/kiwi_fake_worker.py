"""A fake Kiwi customer worker for testing WITHOUT the DGX Spark (docs/kiwi/WORKER_CONTRACT.md): it heartbeats, long-polls for jobs
and answers each with a canned result (a short text, a tiny PNG, a short silent OGG; for a document it fetches the upload and
reports its size and first words, so the upload path is exercised end to end), so the whole Telegram flow can be shown before
the real worker is installed.

    KIWI_WORKER_TOKEN=<customer token> python scripts/kiwi_fake_worker.py http://localhost:8000 [--once] [--kinds ai.chat,audio.tts]

The token is read from the environment only (never an argument, never printed). It refuses production-looking hosts
(pricechat.live, *.railway.app): point it at a local or staging API. Its security block reports passed=true with one check,
"fake_worker": "warn", and the summary "FAKE worker", so Admin › Kiwi Services shows plainly that it is not the Spark. It never logs
a job's input or answer.
"""

import argparse
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.request
import uuid
import zlib
from typing import Any

KINDS = ["ai.chat", "sec.research", "image.generate", "audio.tts", "doc.analyze"]
BLOCKED_HOSTS = ("pricechat.live", "railway.app")


def tiny_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\x00\xe5\x8f" * 8 for _ in range(8))  # 8x8, Kiwi green
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def tiny_ogg() -> bytes:
    return b"OggS" + b"\x00" * 60  # enough for Price Chat's type check; Telegram may refuse it as a real voice message


def answer(job: dict[str, Any], doc: bytes | None = None) -> tuple[dict[str, Any], tuple[str, bytes, str] | None]:
    kind, inp = job["kind"], job.get("input") or {}
    meta: dict[str, Any] = {"ok": True, "error": None, "timings": {"run_ms": 1200, "gpu_ms": 900}, "gpu_seconds": 0.9,
                            "usage": {"tokens_in": 100, "tokens_out": 40}, "model": "fake-worker"}
    if kind == "ai.chat":
        n = len(inp.get("messages") or [])
        meta["text"] = f"(Fake worker) I got your message. This conversation has {n} message(s) so far."
        return meta, None
    if kind == "sec.research":
        # the first line is "<emoji> <b>Name</b> · TICKER[ · section]" like the real worker's (follow-up buttons read it)
        ticker = str(inp.get("ticker") or "FAKE").upper()[:10] or "FAKE"
        section = str(inp.get("section") or "overview")
        meta["text"] = (f"📑 <b>Fake Company</b> · {ticker} · {section}\nRevenue: n/a (fake worker, no SEC data)\n"
                        '<a href="https://www.sec.gov/edgar/search/">SEC EDGAR</a>')
        meta["gpu_seconds"], meta["timings"]["gpu_ms"] = 0, 0  # SEC research uses no GPU unless a question is asked
        return meta, None
    if kind == "doc.analyze":
        if inp.get("mode") == "ask":
            meta["text"] = f"(Fake worker) You asked about {inp.get('filename', 'the document')}; it has {len(inp.get('context') or '')} characters."
            return meta, None
        if doc is None:
            return {**meta, "ok": False, "error": "bad_input", "text": ""}, None
        words = doc[:4000].decode("utf-8", "replace").split() if inp.get("format") == "txt" else []
        meta["text"] = (f"<b>Summary</b> (fake worker)\nA {inp.get('format', '?').upper()} file of {len(doc)} bytes.\n"
                        "<b>Key points</b>\n• This is a canned answer: the real worker reads the document.")
        meta["context"] = " ".join(words[:300]) or f"(fake) {len(doc)} bytes"
        meta["pages"] = 1
        return meta, None
    if kind == "image.generate":
        meta["text"] = ""
        return meta, ("image.png", tiny_png(), "image/png")
    meta["text"] = ""
    return meta, ("voice.ogg", tiny_ogg(), "audio/ogg")


def call(base: str, token: str, path: str, body: dict[str, Any] | None = None, multipart: tuple[bytes, str] | None = None,
         timeout: float = 40) -> tuple[int, Any]:
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "kiwi-fake-worker/1.0"}
    if multipart is not None:
        data, ctype = multipart
        headers["Content-Type"] = ctype
    else:
        data = json.dumps(body or {}).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base.rstrip("/") + "/api/kiwi/worker" + path, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, None


def get_bytes(base: str, token: str, path: str, timeout: float = 40) -> tuple[int, bytes]:
    req = urllib.request.Request(base.rstrip("/") + path, headers={"Authorization": f"Bearer {token}", "User-Agent": "kiwi-fake-worker/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def form(meta: dict[str, Any], file: tuple[str, bytes, str] | None) -> tuple[bytes, str]:
    b = uuid.uuid4().hex
    out = [f'--{b}\r\nContent-Disposition: form-data; name="meta"\r\nContent-Type: application/json\r\n\r\n'.encode(), json.dumps(meta).encode(), b"\r\n"]
    if file is not None:
        name, blob, mime = file
        out += [f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: {mime}\r\n\r\n'.encode(), blob, b"\r\n"]
    out.append(f"--{b}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={b}"


def heartbeat(base: str, token: str, worker: str, kinds: list[str]) -> Any:
    return call(base, token, "/heartbeat", {
        "worker_id": worker, "version": "fake-1.0", "kinds": kinds, "models": {k: "fake-worker" for k in kinds},
        "gpu": {"name": "none (fake worker)", "util_pct": 0, "mem_used_mb": 0, "mem_total_mb": 0},
        "security": {"passed": True, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "checks": {"fake_worker": "warn"}, "summary": "FAKE worker for testing: no real security checks"}})


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("api", help="the Price Chat API base URL, e.g. http://localhost:8000")
    ap.add_argument("--kinds", default=",".join(KINDS))
    ap.add_argument("--worker-id", default="fake-kiwi-1")
    ap.add_argument("--once", action="store_true", help="answer at most one job, then stop")
    a = ap.parse_args(argv)
    if any(h in a.api.lower() for h in BLOCKED_HOSTS):
        print("Refusing: this looks like production. The fake worker is for local or staging APIs only.")
        return 2
    token = os.environ.get("KIWI_WORKER_TOKEN", "").strip()
    if not token:
        print("Set KIWI_WORKER_TOKEN to the customer token (VORTEX_CUSTOMER_TOKEN of that API).")
        return 2
    kinds = [k for k in a.kinds.split(",") if k in KINDS]
    last_hb = 0.0
    while True:
        if time.monotonic() - last_hb > 30:
            code, got = heartbeat(a.api, token, a.worker_id, kinds)
            if code != 200:
                print(f"heartbeat refused: HTTP {code}")
                return 1
            print(f"heartbeat ok; Price Chat wants: {', '.join(got.get('accept_kinds') or []) or 'nothing yet (switch a service to preview)'}")
            last_hb = time.monotonic()
        code, got = call(a.api, token, "/claim", {"worker_id": a.worker_id, "kinds": kinds})
        if code == 204:
            continue
        if code != 200:
            print(f"claim refused: HTTP {code}")
            time.sleep(5)
            continue
        job = got["job"]
        doc = None
        if job.get("file"):  # doc.analyze: the upload, fetched while this worker holds the lease
            code, doc = get_bytes(a.api, token, f"{job['file']['url']}?worker_id={a.worker_id}")
            doc = doc if code == 200 else None
        meta, file = answer(job, doc)
        meta["worker_id"] = a.worker_id
        code, _ = call(a.api, token, f"/jobs/{job['id']}/result", multipart=form(meta, file))
        print(f"{job['kind']} {job['id']}: result HTTP {code}")  # never the input or the answer
        if a.once:
            return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
