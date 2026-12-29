"""Intel worker, offline: the signature (fixed vector, same as the server's), query-purpose embedding prefix, job validation, and the
loop's back-off when Railway is unreachable. The full round trip against the real routes is backend/tests/test_intel_worker_roundtrip.py."""

import hashlib
import hmac
import json
from typing import Any

import httpx
import pytest

from pricechat_worker import intel

TOKEN = "pci_" + "k" * 43


def test_sign_matches_the_wire_format() -> None:
    obj = {"error": "x", "a": [1, 2.5]}
    expected = hmac.new(TOKEN.encode(), b'3\nn0nce\n{"a":[1,2.5],"error":"x"}', hashlib.sha256).hexdigest()
    assert intel.sign(TOKEN, 3, "n0nce", obj) == expected


def _ollama(seen: list[Any]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "nomic-embed-text:latest"}]})
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": [[1.0] * 768]})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_query_embedding_uses_query_prefix() -> None:
    seen: list[Any] = []
    cfg = intel.Config(server="https://x.invalid", token=TOKEN)
    out = intel.do_job({"id": 1, "kind": "intel.embed", "text": "btc etf", "purpose": "query", "dim": 768}, intel.Ollama(cfg, _ollama(seen)), cfg, 10)
    assert seen[0]["input"] == "search_query: btc etf" and len(out["output"]) == 768


def test_bad_jobs_are_job_errors() -> None:
    cfg = intel.Config(server="https://x.invalid", token=TOKEN)
    ol = intel.Ollama(cfg, _ollama([]))
    for j in ({"kind": "intel.other"}, {"kind": "intel.analyze", "user": "u"}, {"kind": "intel.embed", "text": " "}):
        with pytest.raises(intel.JobError):
            intel.do_job(j, ol, cfg, 10)


def test_run_backs_off_when_railway_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def down(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise httpx.ConnectError("unreachable", request=request)

    slept: list[float] = []

    def sleep(s: float) -> None:
        slept.append(s)
        if sum(slept) > 40:
            monkeypatch.setattr(intel, "STOP", True)

    monkeypatch.setattr(intel, "STOP", False)
    monkeypatch.setattr(intel.Worker, "_beat_loop", lambda self: None)  # no background thread in the test
    cfg = intel.Config(server="https://x.invalid", token=TOKEN, poll_s=5)
    w = intel.Worker(cfg, server_http=httpx.Client(transport=httpx.MockTransport(down)), ollama_http=_ollama([]), sleep=sleep)
    assert w.run() == 0
    assert calls and all(p.endswith("/heartbeat") for p in calls) and w.backoff > 5  # backed off, never crashed


def test_growth_write_uses_the_chat_model_with_the_jobs_schema() -> None:
    """growth.write (Growth Engine Originals writer): same Ollama chat path as intel.analyze, JSON {"text"} with {vN} placeholders."""
    seen: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": json.dumps({"text": "Bitcoin {v1} in {v2} days."})}})

    cfg = intel.Config(server="https://x.invalid", token=TOKEN, model="qwen3.8:27b")
    schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
    out = intel.do_job({"id": 2, "kind": "growth.write", "system": "s", "user": "u", "schema": schema},
                       intel.Ollama(cfg, httpx.Client(transport=httpx.MockTransport(handler))), cfg, 10)
    assert out["output"] == {"text": "Bitcoin {v1} in {v2} days."} and out["model"] == "qwen3.8:27b"
    assert seen[0]["format"] == schema and seen[0]["think"] is False and seen[0]["messages"][1]["content"] == "u"
    with pytest.raises(intel.JobError):
        intel.do_job({"id": 3, "kind": "growth.write", "user": "u"}, intel.Ollama(cfg, httpx.Client(transport=httpx.MockTransport(handler))), cfg, 10)


class FakeGuard(intel.ollama_guard.Guard):
    def __init__(self, up: bool) -> None:
        self.t = 0.0
        super().__init__("http://127.0.0.1:11434", clock=lambda: self.t)
        self.enabled, self.up, self.did = True, up, []

    def listening(self) -> bool:
        return self.up

    def stop(self) -> bool:
        self.did.append("stop")
        return True

    def start(self) -> bool:
        self.did.append("start")
        return True


def test_ollama_that_is_down_is_started_after_a_minute_then_backs_off() -> None:
    g = FakeGuard(up=False)
    got = []
    for _ in range(40):  # 20 minutes of heartbeats, never coming back
        got.append(g.check(False))
        g.t += 30
    assert got[:2] == ["", ""] and got[2] == "started"
    assert g.did == ["start"] * 3  # at 1, 6 and 16 minutes: no restart loop
    g.ok()
    assert g.cooldown == intel.ollama_guard.COOLDOWN_S


def test_a_blip_is_left_alone() -> None:
    g = FakeGuard(up=False)
    assert g.check(False) == ""
    g.t += 30
    assert g.check(True) == "" and g.down_since is None and g.did == []


def test_a_hung_model_is_restarted_only_on_proof() -> None:
    g = FakeGuard(up=True)
    g.timed_out()
    g.t += 100
    g.timed_out()
    assert g.check(True) == ""
    g.ok()  # an answer in between clears it
    for _ in range(3):
        g.timed_out()
        g.t += 100
    assert g.check(True) == "restarted" and g.did == ["stop", "start"]


def test_only_a_local_ollama_is_managed(monkeypatch: pytest.MonkeyPatch) -> None:
    assert intel.ollama_guard.Guard("http://10.0.0.5:11434").enabled is False
    monkeypatch.setenv("INTEL_OLLAMA_GUARD", "off")
    assert intel.ollama_guard.Guard("http://127.0.0.1:11434").enabled is False


def test_a_stuck_worker_is_ended_and_a_sleeping_pc_is_not() -> None:
    t, ended = [0.0], []
    w = intel.Watchdog({"heartbeat": 300.0, "main loop": 900.0}, clock=lambda: t[0], end=ended.append)
    for _ in range(9):
        t[0] += 30
        w.alive("main loop")
        assert w.check() == ""
    t[0] += 4 * 3600  # the PC slept
    assert w.check() == "" and not ended
    for _ in range(11):  # the heartbeat thread never comes back
        t[0] += 30
        w.alive("main loop")
        w.check()
    assert ended == [3]


def test_the_heartbeat_tells_the_pc_s_start_and_its_model(monkeypatch: pytest.MonkeyPatch) -> None:
    w = intel.Worker(intel.Config(token="pci_x", model="m:1"))
    w.models = ["m:1"]
    assert w.info()["model_ok"] is True and w.info()["ollama_restarts"] == 0
    w.models = ["other:1"]
    assert w.info()["model_ok"] is False
    if intel.sys.platform == "win32":
        assert intel.datetime.fromisoformat(w.info()["boot_at"]) < intel.datetime.now(intel.timezone.utc)
