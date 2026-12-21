"""Reference "intel.think" worker (docs/intel/THINK_CONTRACT.md): a pull-only process for the DGX Spark (primary) or the owner's PC (fallback).

It only ever calls OUT: to Price Chat's /api/intel-worker/* (heartbeat, claim, signed result) and to a local Ollama-compatible endpoint
(/api/chat with OpenAI-style `tools`). Nothing listens; no port is opened. Standard library only, so it runs on a bare Python 3.11+.

    INTEL_API=https://api.pricechat.live INTEL_TOKEN=pci_... OLLAMA=http://127.0.0.1:11434 INTEL_MODEL=qwen3.8:27b python intel_think_worker.py

Token: on the Spark use the think-only token (Railway knows its SHA-256 as INTEL_THINK_TOKEN_SHA256; it can claim intel.think jobs and
nothing else). Never the Kiwi customer token, never the customer channel.

think_once() is also what the local shadow runner (backend/scripts/intel_investigate.py) calls directly, so the CLI and the worker answer
with the same code.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

VERSION = "think-worker 0.1.1"  # 0.1.1: one context size for every call (no Ollama reload between think and polish)

# ONE context size for every call this worker makes: Ollama reloads a model whose num_ctx changes ("runner options changed"), and the
# 2026-12-18 shadow run alternated 8192 (think) and 4096 (polish): 134 reloads of qwen3.8:27b in 45 minutes. INTEL_NUM_CTX=0 sends none, so
# the server's OLLAMA_CONTEXT_LENGTH applies: on the Spark that is the size every other caller of the shared model gets too (32768).
NUM_CTX = int(os.environ.get("INTEL_NUM_CTX", "8192"))


def _options(temperature: float) -> dict[str, Any]:
    return {"temperature": temperature, **({"num_ctx": NUM_CTX} if NUM_CTX > 0 else {})}


def _post(url: str, body: dict[str, Any], headers: dict[str, str] | None = None, timeout: float = 120.0) -> tuple[int, Any]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **(headers or {})}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed http(s) endpoints from the operator's config
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, None


def think_once(job: dict[str, Any], *, base: str = "http://127.0.0.1:11434", model: str = "qwen3.8:27b", timeout: float = 180.0) -> dict[str, Any]:
    """One next action for a claimed intel.think job: native tool calling first, the job's JSON schema as the fallback. Returns the raw
    action ({"name", "arguments"} for a tool call, or {"action": ...}); Railway validates it (app.intel.think.validate)."""
    messages = job.get("messages") or [{"role": "system", "content": job.get("system", "")}, {"role": "user", "content": job.get("user", "")}]
    body: dict[str, Any] = {"model": model, "messages": messages, "tools": job.get("tools") or [], "stream": False, "think": False,
                            "options": _options(0), "keep_alive": "10m"}
    status, data = _post(base.rstrip("/") + "/api/chat", body, timeout=timeout)
    if status != 200 or not isinstance(data, dict):
        raise RuntimeError(f"ollama /api/chat HTTP {status}")
    tokens = int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0)
    msg = data.get("message") or {}
    calls = msg.get("tool_calls") or []
    if calls:
        fn = calls[0].get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        return {"name": fn.get("name"), "arguments": args or {}, "_tokens": tokens}
    content = (msg.get("content") or "").strip()
    try:  # some models answer with the JSON in the text
        out = json.loads(content[content.find("{"): content.rfind("}") + 1]) if "{" in content else None
    except json.JSONDecodeError:
        out = None
    if isinstance(out, dict):
        out["_tokens"] = tokens
        return out
    if job.get("schema"):  # structured output with the job's schema
        body2 = {"model": model, "messages": messages, "format": job["schema"], "stream": False, "think": False, "options": _options(0)}
        status, data = _post(base.rstrip("/") + "/api/chat", body2, timeout=timeout)
        if status == 200 and isinstance(data, dict):
            try:
                out = json.loads(((data.get("message") or {}).get("content") or "").strip())
                if isinstance(out, dict):
                    out["_tokens"] = tokens + int(data.get("prompt_eval_count") or 0) + int(data.get("eval_count") or 0)
                    return out
            except json.JSONDecodeError:
                pass
    raise RuntimeError("the model answered with neither a tool call nor a JSON action")


def polish_once(headline: str, text: str, *, base: str = "http://127.0.0.1:11434", model: str = "qwen3.8:27b", timeout: float = 120.0) -> str | None:
    """An optional headline re-wording. Railway (or the shadow runner) refuses it if it adds any number or fails the figures gate."""
    prompt = ("Rewrite this market headline to be sharper and plainer, at most 100 characters. Keep every number exactly as written; add no "
              "number, no new fact, no cause and no prediction. Answer with the headline only.\n\nHeadline: " + headline + "\n\nFull text: " + text)
    status, data = _post(base.rstrip("/") + "/api/chat", {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False, "think": False,
                                                          "options": _options(0.2)}, timeout=timeout)
    if status != 200 or not isinstance(data, dict):
        return None
    out = ((data.get("message") or {}).get("content") or "").strip().strip('"').splitlines()
    return out[0].strip() if out else None


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def sign(token: str, job_id: int, nonce: str, obj: Any) -> str:
    return hmac.new(token.encode(), f"{job_id}\n{nonce}\n".encode() + canonical(obj), hashlib.sha256).hexdigest()


def main() -> int:  # pragma: no cover - the long-running loop
    api, token = os.environ["INTEL_API"].rstrip("/"), os.environ["INTEL_TOKEN"]
    base, model = os.environ.get("OLLAMA", "http://127.0.0.1:11434"), os.environ.get("INTEL_MODEL", "qwen3.8:27b")
    auth = {"Authorization": f"Bearer {token}"}
    while True:
        _post(f"{api}/api/intel-worker/heartbeat", {"models": [model], "info": {"version": VERSION, "busy": False}}, auth, 20)
        status, got = _post(f"{api}/api/intel-worker/claim", {"max": 1}, auth, 30)
        if status != 200 or not got:
            time.sleep(5)
            continue
        for job in got.get("jobs") or []:
            jid, nonce = int(job["id"]), str(job["nonce"])
            if job.get("kind") != "intel.think":
                err = {"error": f"this worker answers intel.think only, not {job.get('kind')}"}
                _post(f"{api}/api/intel-worker/jobs/{jid}/fail", {"nonce": nonce, "signature": sign(token, jid, nonce, err), **err}, auth, 20)
                continue
            t0 = time.perf_counter()
            try:
                out = think_once(job, base=base, model=model)
                out.pop("_tokens", None)
                result = {"output": out, "model": model, "seconds": round(time.perf_counter() - t0, 2)}
                _post(f"{api}/api/intel-worker/jobs/{jid}/result", {"nonce": nonce, "signature": sign(token, jid, nonce, result), "result": result}, auth, 20)
            except Exception as e:  # noqa: BLE001
                err = {"error": f"{type(e).__name__}: {e}"[:400]}
                _post(f"{api}/api/intel-worker/jobs/{jid}/fail", {"nonce": nonce, "signature": sign(token, jid, nonce, err), **err}, auth, 20)


if __name__ == "__main__":
    sys.exit(main())
