"""The DGX Spark runtime, offline: GPU admission through the gpu_lease broker (classes, lease sizes, no bypass, release), OllamaGuard's shared-model
rule in both workers, the Linux entry points (python -m ..., journal-only logging, no token = exit 2), the lease-aware retry stop, and
static checks of worker/spark (bash -n, LF only, sandbox directives, never touching Ollama's configuration)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from pricechat_worker import gpu_lease_client as glc
from pricechat_worker import intel, ollama_guard, spark_gate
from pricechat_worker import newsdesk_images as nd

WORKER = Path(__file__).resolve().parent.parent
SPARK = WORKER / "spark"


# ---------------------------------------------------------------- GPU admission: the Spark's gpu_lease broker


class Clock:
    def __init__(self) -> None:
        self.t = time.time()

    def __call__(self) -> float:
        return self.t


class FakeLease:
    waited_ms = 3

    def __init__(self, client: "FakeClient") -> None:
        self.client, self.renewing = client, False
        self.token = "lease-token-%d" % len(client.leases)

    def start_renewing(self, every: float | None = None) -> "FakeLease":
        self.renewing = True
        return self

    def release(self) -> dict:
        self.client.released += 1
        return {"ok": True}


class FakeClient:
    """The vendored client's surface, offline. Exceptions are the real classes, so `except` clauses are exercised."""
    BrokerError, Busy, Refused, Unavailable = glc.BrokerError, glc.Busy, glc.Refused, glc.Unavailable

    def __init__(self, sock: str) -> None:
        self.sock, self.calls, self.fail, self.released, self.leases = sock, [], None, 0, []

    def socket_path(self, path: str | None = None) -> str:
        return path or self.sock

    def ping(self, path: str | None = None) -> dict:
        if self.fail:
            raise self.fail
        return {"ok": True}

    def acquire(self, cls: str, **kw: Any) -> FakeLease:
        self.calls.append({"cls": cls, **kw})
        if self.fail:
            raise self.fail
        lease = FakeLease(self)
        self.leases.append(lease)
        return lease


@pytest.fixture()
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[spark_gate.Gate, FakeClient, Path, Clock]:
    monkeypatch.delenv("PCW_GATE", raising=False)
    sock = tmp_path / "broker.sock"
    sock.write_text("")  # the gate only checks that the socket exists; the fake client does the talking
    client, clock = FakeClient(str(sock)), Clock()
    g = spark_gate.Gate(socket=str(sock), owner_flag=str(tmp_path / "busy"), clock=clock, client=client)
    return g, client, tmp_path, clock


def test_gate_is_a_no_op_without_the_broker_socket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PCW_GATE", raising=False)
    client = FakeClient(str(tmp_path / "missing.sock"))
    g = spark_gate.Gate(socket=str(tmp_path / "missing.sock"), owner_flag=str(tmp_path / "busy"), client=client)
    assert not g.enabled and g.state() == {"enabled": False} and g.batch_wait_reason() is None
    with g.heavy(0.0) as held, g.breaking("intel") as up, g.lease("llm", 1.0) as l:
        assert held is False and up is False and l is False
    assert client.calls == []  # off the Spark (the PC, tests): the workers behave as before


def test_pcw_gate_off_disables_it_even_on_the_spark(gate: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _, client, tmp, _ = gate
    monkeypatch.setenv("PCW_GATE", "off")
    g = spark_gate.Gate(socket=client.sock, owner_flag=str(tmp / "busy"), client=client)
    assert not g.enabled


def test_owner_flag_defers_batch_claims_until_its_ttl(gate: Any) -> None:
    g, _, tmp, clock = gate
    assert g.batch_wait_reason(me="images") is None
    (tmp / "busy").write_text("")
    os.utime(tmp / "busy", (clock.t, clock.t))
    assert g.batch_wait_reason(me="images") == "owner priority (owner-busy flag)"
    clock.t += spark_gate.OWNER_TTL_S + 1  # a stale flag (the owner forgot it) expires, as the broker's does
    assert g.batch_wait_reason(me="images") is None


def test_batch_unit_holds_a_renewed_lease_sized_by_kind_and_releases_it(gate: Any) -> None:
    g, client, _, _ = gate
    with g.heavy(30.0, kind="image:qwen", label="newsdesk-7") as held:
        assert held is True and g.heavy_held and g.state()["heavy_held"] and client.leases[0].renewing
    assert not g.heavy_held and client.released == 1
    c = client.calls[0]
    assert (c["cls"], c["mem_mb"], c["kind"], c["label"], c["path"]) == ("batch", 46080, "image", "newsdesk-7", client.sock)
    with g.heavy(30.0, kind="image:klein"):
        pass
    assert client.calls[1]["mem_mb"] == 18432


def test_breaking_work_asks_for_class_service(gate: Any) -> None:
    g, client, _, _ = gate
    with g.heavy(120.0, required=False, kind="image:klein"):  # the image worker's breaking unit
        pass
    with g.breaking("intel") as up:  # the intel worker's breaking job
        assert up is True
        with g.lease("llm", 60.0):
            pass
    with g.lease("llm", 60.0):  # outside breaking() again: batch
        pass
    assert [c["cls"] for c in client.calls] == ["service", "service", "batch"]
    assert client.calls[1]["mem_mb"] == 1024 and client.calls[1]["kind"] == "llm"


@pytest.mark.parametrize("required", [True, False])
@pytest.mark.parametrize("err", [glc.Busy("waited behind owner", "timeout"), glc.Refused("over cap", "quota_exhausted"),
                                 glc.Unavailable("no broker", "unavailable"), ConnectionRefusedError()])
def test_no_lease_means_no_work_even_for_breaking(gate: Any, err: Exception, required: bool) -> None:
    """The owner's rule: no worker bypasses resource admission. The old gate let breaking work render without the lock."""
    g, client, _, _ = gate
    client.fail = err
    ran = []
    with pytest.raises(spark_gate.GateBusy):
        with g.heavy(1.0, required=required):
            ran.append(1)
    assert ran == [] and not g.heavy_held


def test_the_lease_is_released_when_the_job_crashes(gate: Any) -> None:
    g, client, _, _ = gate
    with pytest.raises(RuntimeError):
        with g.lease("llm", 5.0):
            raise RuntimeError("cuda oom")
    assert client.released == 1 and not g.heavy_held


def test_lease_sizes_can_be_overridden_per_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    assert spark_gate.mem_for("image:qwen") == 46080 and spark_gate.mem_for("video") == 1024
    monkeypatch.setenv("PCW_GPU_MEM_MB_IMAGE_QWEN", "44000")
    assert spark_gate.mem_for("image:qwen") == 44000


def test_state_reports_the_broker(gate: Any) -> None:
    g, client, _, _ = gate
    assert g.state()["broker"] == "ok" and g.state()["manager"] == "gpu_broker"
    client.fail = glc.Unavailable("down", "unavailable")
    assert g.state()["broker"] == "unavailable"


# The client is vendored VERBATIM from 619vortex/BRAIN gpu_lease_client.py (commit 8deae8c9). If this fails, copy the current
# file from BRAIN again (never edit it here) and update the checksum: the broker and its clients must speak one protocol.
VENDORED_CLIENT_SHA256 = "e88b8d9a7347a10d6d2dd87c7b2c5486ae28ded81f4b4f8b8101040f4324e916"


def test_the_broker_client_is_the_vendored_original() -> None:
    import hashlib

    src = (WORKER / "pricechat_worker" / "gpu_lease_client.py").read_bytes()
    assert hashlib.sha256(src).hexdigest() == VENDORED_CLIENT_SHA256
    assert b"VORTEX_GPU_LEASE_CLIENT_V1" in src


def test_shape_strips_keep_alive_and_num_ctx_only_on_shared_models() -> None:
    body = {"model": "gemma3:12b", "keep_alive": "2m", "options": {"temperature": 0, "num_ctx": 4096}}
    assert intel.shape(body, {"gemma3:12b"}) == {"model": "gemma3:12b", "options": {"temperature": 0}}
    assert intel.shape(body, {"qwen3.8:27b"}) == body
    assert intel.shape({"model": "nomic-embed-text", "keep_alive": "2m"}, {"nomic-embed-text:latest"}) == {"model": "nomic-embed-text"}
    assert intel.shape(body, {"*"})["options"] == {"temperature": 0}


def test_intel_chat_sends_the_shaped_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PCW_OLLAMA_SHARED_MODELS", "qwen3.8:27b")
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "{}"}})

    o = intel.Ollama(intel.Config(token="pci_x"), httpx.Client(transport=httpx.MockTransport(handler)))
    o.chat("qwen3.8:27b", "s", "u", {"type": "object"}, 10)
    assert "keep_alive" not in seen[0] and "num_ctx" not in seen[0]["options"] and seen[0]["think"] is False
    monkeypatch.setenv("PCW_OLLAMA_SHARED_MODELS", "")
    o.chat("qwen3.8:27b", "s", "u", {"type": "object"}, 10)
    assert seen[1]["keep_alive"] == "2m" and seen[1]["options"]["num_ctx"] == 4096  # the PC: unchanged


def test_copy_on_a_shared_model_never_changes_its_residency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PCW_OLLAMA_SHARED_MODELS", "gpt-oss:20b")
    calls: list[tuple[str, dict[str, Any]]] = []
    replies = [{"text": "a"}, {"ok": True, "problems": []}]

    def post(url: str, body: dict[str, Any]) -> dict[str, Any]:
        calls.append((url, body))
        return {"message": {"content": json.dumps(replies.pop(0))}}

    c = nd.write_copy({"system": "s", "user": "u"}, post=post, free_gb=lambda: 30.0)
    assert c["ok"] is True
    assert all("keep_alive" not in b for _, b in calls)
    assert not any(u.endswith("/api/generate") for u, _ in calls)  # no keep_alive=0 unload of the owner's model


def test_intel_reports_only_its_own_models_on_the_spark(monkeypatch: pytest.MonkeyPatch) -> None:
    w = intel.Worker(intel.Config(token="pci_x", model="qwen3.8:27b", embed_model="nomic-embed-text"))
    w.models = ["gemma3:12b", "llama-private:70b", "nomic-embed-text:latest", "qwen3.8:27b"]
    monkeypatch.delenv("INTEL_REPORT_MODELS", raising=False)
    assert w.reported_models() == w.models
    monkeypatch.setenv("INTEL_REPORT_MODELS", "own")
    assert w.reported_models() == ["nomic-embed-text:latest", "qwen3.8:27b"]


def test_ollama_guard_never_restarts_ollama_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    g = ollama_guard.Guard("http://127.0.0.1:11434", clock=lambda: 1e9)
    assert g.enabled is False and g.check(False) == ""


def test_every_intel_job_runs_under_a_lease_breaking_as_service(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("PCW_GATE", raising=False)
    sock = tmp_path / "broker.sock"
    sock.write_text("")
    client = FakeClient(str(sock))
    w = intel.Worker(intel.Config(token="pci_x"))
    w.gate = spark_gate.Gate(socket=str(sock), owner_flag=str(tmp_path / "busy"), client=client)
    w.models = [w.cfg.model]
    seen: list[bool] = []
    monkeypatch.setattr(intel, "do_job", lambda job, o, c, timeout: seen.append(w.gate.heavy_held) or {"output": {}, "model": "m", "seconds": 0.1})
    monkeypatch.setattr(w.server, "result", lambda job, res: httpx.Response(200))
    assert w.handle({"id": 1, "kind": "editor.decide", "priority": "breaking", "nonce": "n"}) == "done"
    assert w.handle({"id": 2, "kind": "editor.decide", "priority": "bulk", "nonce": "n"}) == "done"
    assert [c["cls"] for c in client.calls] == ["service", "batch"] and seen == [True, True] and client.released == 2
    assert [c["label"] for c in client.calls] == ["intel-1", "intel-2"]


def test_an_intel_job_without_a_lease_fails_and_never_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("PCW_GATE", raising=False)
    sock = tmp_path / "broker.sock"
    sock.write_text("")
    client = FakeClient(str(sock))
    client.fail = glc.Refused("tenant quota used up", "quota_exhausted")
    w = intel.Worker(intel.Config(token="pci_x"))
    w.gate = spark_gate.Gate(socket=str(sock), owner_flag=str(tmp_path / "busy"), client=client)
    w.models = [w.cfg.model]
    ran, failed = [], []
    monkeypatch.setattr(intel, "do_job", lambda *a, **k: ran.append(1))
    monkeypatch.setattr(w, "_report_fail", lambda job, msg: failed.append(msg))
    assert w.handle({"id": 3, "kind": "editor.decide", "priority": "breaking", "nonce": "n"}) == "failed"
    assert ran == [] and failed and "quota_exhausted" in failed[0]


# ---------------------------------------------------------------- lease-aware retries (a slower GPU)


def test_process_stops_retrying_when_the_lease_would_run_out() -> None:
    from PIL import Image

    class R:
        edits, repo = False, "fake/gen"

        def paint(self, *a: Any, **k: Any) -> Any:
            import random

            rnd = random.Random(1)
            img = Image.new("RGB", (1536, 864))
            img.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(1536 * 864)])
            return img, {"seconds": 1.0, "steps": 4, "seed": 1}

    class OCR:
        ok = True

        def lettering(self, img: Any, ignore_box: Any = None) -> list[str]:
            return ["BANK (0.9)"]

    t = [1000.0]

    def clock() -> float:
        t[0] += 100.0  # each look at the clock: 100 s later (a 100 s render)
        return t[0]

    with pytest.raises(nd.JobError, match="no lease time left"):
        nd.process({"prompt": "x", "seed": 3}, R(), OCR(), tries=3, deadline=1250.0, clock=clock)


# ---------------------------------------------------------------- Linux entry points


def _run(module: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "PYTHONPATH")}
    base.update(env)
    base["PYTHONPATH"] = os.pathsep.join([str(WORKER)] + [p for p in base.get("PYTHONPATH", "").split(os.pathsep) if p])
    return subprocess.run([sys.executable, "-m", module], env=base, capture_output=True, text=True, timeout=120, cwd=str(WORKER))


def test_entry_points_exit_2_without_a_token_and_log_to_the_journal_only(tmp_path: Path) -> None:
    for module, log in (("pricechat_worker.intel", "intel.log"), ("pricechat_worker.newsdesk_images", "newsdesk_images.log")):
        before = (WORKER / log).exists()
        r = _run(module, {"PCW_LOG_DIR": "-", "INTEL_WORKER_TOKEN": "", "PRICECHAT_WORKER_TOKEN": "", "PCW_GATE": "off"})
        assert r.returncode == 2, (module, r.stderr[-500:])
        assert (WORKER / log).exists() == before  # PCW_LOG_DIR=-: no log file next to the code (read-only on the Spark)


def test_log_handlers_follow_pcw_log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PCW_LOG_DIR", "-")
    assert len(intel.log_handlers("x.log")) == 1
    monkeypatch.setenv("PCW_LOG_DIR", str(tmp_path))
    hs = intel.log_handlers("x.log")
    assert len(hs) == 2 and Path(hs[1].baseFilename) == tmp_path / "x.log"  # type: ignore[attr-defined]
    hs[1].close()


def test_boot_at_is_known_on_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    if not sys.platform.startswith("linux"):
        pytest.skip("reads /proc/uptime")
    assert intel.boot_at().endswith("+00:00")


# ---------------------------------------------------------------- worker/spark static checks


SCRIPTS = ["install_spark_workers.sh", "pricechat-firewall.sh"]


def test_spark_files_are_lf_only() -> None:
    for p in sorted(SPARK.iterdir()) + [WORKER / "pricechat_worker" / "spark_gate.py"]:
        if p.is_file():
            assert b"\r" not in p.read_bytes(), p.name


@pytest.mark.skipif(shutil.which("bash") is None, reason="no bash")
def test_scripts_parse() -> None:
    for s in SCRIPTS:
        r = subprocess.run(["bash", "-n", str(SPARK / s)], capture_output=True, text=True)
        assert r.returncode == 0, (s, r.stderr)


def test_installer_sandbox_and_safety() -> None:
    s = (SPARK / "install_spark_workers.sh").read_text(encoding="utf-8")
    for d in ("ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes", "NoNewPrivileges=yes", "MemorySwapMax=0", "MemoryMax=48G",
              "MemoryMax=1G", "MemoryMax=52G", "Slice=pricechat.slice", "OOMScoreAdjust=700", "OOMScoreAdjust=300", "CPUQuota=",
              "ReadWritePaths=$STATE\n", "RestartPreventExitStatus=2", "read -r -s", "--check-only", "--uninstall", "--rotate-token",
              "InaccessiblePaths=", "/run/kiwi-owner",
              # GPU admission: the Spark's one broker; the installer refuses to go on without it
              "BROKER_SOCK=/run/vortex-gpu/broker.sock", "SupplementaryGroups=$GPU_CLIENTS", "usermod -aG $GPU_CLIENTS $U",
              "VORTEX_GPU_BROKER=$BROKER_SOCK", 'die gpu_broker "group $GPU_CLIENTS missing'):
        assert d in s, d
    # the retired file gate is not created any more (a second GPU arbiter beside the broker)
    for gone in ("heavy.lock", "PCW_GATE_DIR", "spark-gate.conf\" > ", "-$GATE"):
        assert gone not in s, gone
    assert not (SPARK / "kiwi-shared-gate.patch").exists()
    low = s.lower()
    for bad in ("restart ollama", "ollama.service.d", "systemctl stop ollama", "systemctl restart ollama", "git stash",
                "api-production-b1be", "vortex.service"):
        assert bad not in low, bad
    assert "useradd --system" in s and "/usr/sbin/nologin" in s
    fw = (SPARK / "pricechat-firewall.sh").read_text(encoding="utf-8")
    assert "PRICECHAT_WORKER_OUT" in fw and "--dport 443 -j ACCEPT" in fw and '--dport "$PROXY_PORT"' in fw


def test_isolation_check_runs_offline(tmp_path: Path) -> None:
    sys.path.insert(0, str(SPARK))
    try:
        import isolation_check as ic
    finally:
        sys.path.remove(str(SPARK))
    secret = tmp_path / "secret"
    secret.write_text("x")
    res = ic.run_checks(probes={"deny_read": [str(secret)], "deny_write": [], "loopback_ports": [], "lan_hosts": [],
                                "ollama_url": "http://127.0.0.1:1", "state_dir": str(tmp_path)}, network_only=False, env={})
    assert res["checks"]["owner_files_unreadable"] == "fail" and not res["passed"]  # we CAN read it here: the probe works
    assert res["checks"]["ollama_reachable"] == "fail"


def test_a_job_that_would_evict_a_model_is_handed_back(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": "owner-a:70b"}, {"name": "gemma3:12b"}, {"name": "x:1b"}]})

    o = intel.Ollama(intel.Config(token="pci_x"), httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.delenv("INTEL_MAX_LOADED", raising=False)
    assert o.would_evict("qwen3.8:27b") is None  # the PC: no rule
    monkeypatch.setenv("INTEL_MAX_LOADED", "3")
    assert "evict" in o.would_evict("qwen3.8:27b")
    assert o.would_evict("gemma3:12b") is None  # already resident: nothing is evicted
    monkeypatch.setenv("INTEL_MAX_LOADED", "4")
    assert o.would_evict("qwen3.8:27b") is None


# ---------------------------------------------------------------- the isolation check's broker probe


def _fake_broker(tmp_path: Path, answer: bytes) -> tuple[str, Any]:
    import socket
    import threading

    path = str(tmp_path / "b.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)

    def serve() -> None:
        c, _ = srv.accept()
        with c:
            c.recv(4096)
            c.sendall(answer)
        srv.close()

    threading.Thread(target=serve, daemon=True).start()
    return path, srv


def _iso() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location("pcw_isolation_check", SPARK / "isolation_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def test_isolation_probe_requires_the_broker_to_name_this_worker_pricechat(tmp_path: Path) -> None:
    iso = _iso()
    path, _ = _fake_broker(tmp_path, b'{"ok": true, "tenant": "pricechat", "protocol": 1}\n')
    assert iso._broker_tenant(path) == ("pricechat", "")


def test_isolation_probe_reports_the_owner_tenant_and_a_missing_broker(tmp_path: Path) -> None:
    iso = _iso()
    path, _ = _fake_broker(tmp_path, b'{"ok": true, "tenant": "owner"}\n')
    assert iso._broker_tenant(path)[0] == "owner"  # the check then fails: gpu_broker_tenant needs "pricechat"
    tenant, why = iso._broker_tenant(str(tmp_path / "none.sock"))
    assert tenant is None and "cannot reach the GPU broker" in why


# ---------------------------------------------------------------- Ollama only through Price Chat's own proxy, under a lease (2026-12-18)
# On the Spark the workers reach Ollama only through Price Chat's Ollama proxy (uid pricechat-ollama, 127.0.0.1:11436; 619vortex/BRAIN
# tools/install_pricechat_proxy.sh), which forwards chat/generate/show/embed only with a live "pricechat" lease in X-GPU-Lease.


def test_ollama_headers_carry_this_threads_lease_and_fail_closed_without_one(gate: Any) -> None:
    import threading

    g, client, tmp, _ = gate
    with pytest.raises(spark_gate.GateBusy):
        g.ollama_headers()  # the Spark, no lease: no Ollama call
    with g.lease("llm", 1.0):
        assert g.ollama_headers() == {"X-GPU-Lease": client.leases[0].token}
        other: list[Any] = []
        t = threading.Thread(target=lambda: other.append(pytest.raises(spark_gate.GateBusy, g.ollama_headers)))
        t.start()
        t.join()
        assert other  # another thread does not borrow this thread's lease
    with pytest.raises(spark_gate.GateBusy):
        g.ollama_headers()  # released: gone
    off = spark_gate.Gate(socket=str(tmp / "missing.sock"), owner_flag=str(tmp / "busy"), client=client)
    assert off.ollama_headers() == {}  # off the Spark (the PC): as before


def _recording_ollama(gate: spark_gate.Gate) -> tuple[intel.Ollama, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})
        return httpx.Response(200, json={"message": {"content": "{}"}})

    return intel.Ollama(intel.Config(token="pci_x"), httpx.Client(transport=httpx.MockTransport(handler)), gate=gate), seen


def test_an_ollama_post_without_a_lease_is_never_attempted(gate: Any) -> None:
    g, client, _, _ = gate
    o, seen = _recording_ollama(g)
    with pytest.raises(spark_gate.GateBusy):
        o.chat("qwen3.8:27b", "s", "u", {"type": "object"}, 10)
    with pytest.raises(spark_gate.GateBusy):
        o.embed("nomic-embed-text", "x", 10)
    assert seen == []  # nothing reached the proxy (it would refuse it anyway)
    with g.lease("llm", 1.0):
        o.chat("qwen3.8:27b", "s", "u", {"type": "object"}, 10)
        o.embed("nomic-embed-text", "x", 10)
    assert [r.url.path for r in seen] == ["/api/chat", "/api/embed"]
    assert {r.headers.get("X-GPU-Lease") for r in seen} == {client.leases[0].token}


def test_intel_jobs_send_the_lease_they_run_under(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("PCW_GATE", raising=False)
    sock = tmp_path / "broker.sock"
    sock.write_text("")
    client = FakeClient(str(sock))
    w = intel.Worker(intel.Config(token="pci_x"))
    w.gate = spark_gate.Gate(socket=str(sock), owner_flag=str(tmp_path / "busy"), client=client)  # the worker's gate is the Ollama's
    o, seen = _recording_ollama(w.gate)
    w.ollama.c = o.c
    w.models = [w.cfg.model]
    monkeypatch.setattr(intel, "do_job", lambda job, ol, c, timeout: ol.chat("m", "s", "u", {}, 5) and {"output": {}, "model": "m", "seconds": 0.1})
    monkeypatch.setattr(w.server, "result", lambda job, res: httpx.Response(200))
    assert w.handle({"id": 7, "kind": "editor.decide", "priority": "bulk", "nonce": "n"}) == "done"
    assert [r.headers.get("X-GPU-Lease") for r in seen] == [client.leases[0].token]


def test_news_desk_copy_runs_only_under_a_lease(gate: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    g, client, _, _ = gate
    monkeypatch.setattr(spark_gate, "_GATE", g)
    monkeypatch.setenv("PCW_OLLAMA_SHARED_MODELS", "")
    monkeypatch.delenv("INTEL_MAX_LOADED", raising=False)
    calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []
    replies: list[dict[str, Any]] = []

    def fake_post(url: str, json: dict[str, Any], timeout: float, headers: dict[str, str]) -> Any:  # noqa: A002
        calls.append((url, json, headers))
        return httpx.Response(200, json={"message": {"content": __import__("json").dumps(replies.pop(0) if replies else {})}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(nd.httpx, "post", fake_post)
    out = nd.write_copy({"system": "s", "user": "u"}, free_gb=lambda: 30.0)
    assert out["draft"] is None and "GateBusy" in out["error"] and calls == []  # no lease: no call, not even the unload
    with g.heavy(1.0, kind="image:klein"):
        replies[:] = [{"text": "a"}, {"ok": True, "problems": []}]
        out = nd.write_copy({"system": "s", "user": "u"}, free_gb=lambda: 30.0)
    assert out["ok"] is True
    assert [u.rsplit("/", 1)[1] for u, _, _ in calls] == ["chat", "chat", "generate"]  # draft, check, unload (keep_alive 0)
    assert {h.get("X-GPU-Lease") for _, _, h in calls} == {client.leases[0].token}
    assert calls[-1][1]["keep_alive"] == 0


def test_news_desk_writes_the_copy_inside_the_units_lease() -> None:
    src = (WORKER / "pricechat_worker" / "newsdesk_images.py").read_text(encoding="utf-8")
    main = src[src.index("def main("):]
    assert main.index("with gate.heavy(") < main.index("write_copy(job[\"copy_request\"]")


def _spark_unit_modules() -> set[str]:
    """Every pricechat_worker module the Spark units can load: their -m modules and, transitively, what those import."""
    s = (SPARK / "install_spark_workers.sh").read_text(encoding="utf-8")
    todo = re.findall(r"ExecStart=\S+ -m pricechat_worker\.(\w+)", s)
    assert todo, "no Spark worker units found"
    seen: set[str] = set()
    while todo:
        m = todo.pop()
        if m in seen or not (WORKER / "pricechat_worker" / f"{m}.py").exists():
            continue
        seen.add(m)
        src = (WORKER / "pricechat_worker" / f"{m}.py").read_text(encoding="utf-8")
        for names in re.findall(r"from pricechat_worker import ([\w ,]+)", src):
            todo += [n.split(" as ")[0].strip() for n in names.split(",")]
        todo += re.findall(r"from pricechat_worker\.(\w+) import", src) + re.findall(r"import pricechat_worker\.(\w+)", src)
    return seen


def test_every_ollama_inference_call_the_spark_units_can_make_carries_the_lease() -> None:
    """Invariant, not inventory: in any module a Spark unit can load, every HTTP POST to an Ollama route that loads a model sends
    X-GPU-Lease (spark_gate.ollama_headers / Ollama._lease), so a new call site or a new import can't bypass admission. The video
    worker's calls (llm, script2, story, assets, media) are outside: those modules are not loaded by any Spark unit."""
    mods = _spark_unit_modules()
    assert {"intel", "newsdesk_images", "spark_gate"} <= mods
    bad = []
    for m in sorted(mods):
        src = (WORKER / "pricechat_worker" / f"{m}.py").read_text(encoding="utf-8")
        for call in re.findall(r"(?:httpx|self\.c)\.post\((?:[^()]|\([^()]*\))*\)", src):
            if re.search(r"/api/(chat|generate|embed|show)", call) and not re.search(r"headers=(spark_gate\.ollama_headers|self\._lease)\(\)", call):
                bad.append(f"{m}: {call[:90]}")
    assert bad == []


def test_spark_workers_reach_ollama_only_through_the_proxy() -> None:
    s = (SPARK / "install_spark_workers.sh").read_text(encoding="utf-8")
    assert "PROXY_PORT=11436" in s and "PROXY=http://127.0.0.1:$PROXY_PORT" in s
    for k in ("INTEL_OLLAMA_URL", "PCW_OLLAMA_URL", "OLLAMA_URL"):
        assert f'echo "{k}=$PROXY"' in s, k
    assert not re.search(r'echo "\w*OLLAMA_URL=\$OLLAMA"', s)
    assert "PROXY_PORT=%s" in s and "OLLAMA_PORT=11434" not in s  # firewall.conf
    for unit in ("pricechat-intel.service", "pricechat-images.service"):
        u = s[s.index(f"cat > $SYSD/{unit}"):]
        u = u[:u.index("\nEOF\n")]
        assert "Requires=pricechat-firewall.service pricechat-ollama-proxy.service" in u, unit
    assert 'die ollama_proxy "' in s and s.index("die ollama_proxy") < s.index("# ================================================================ 3. install")
    fw = (SPARK / "pricechat-firewall.sh").read_text(encoding="utf-8")
    acc = [l for l in fw.splitlines() if "-o lo" in l and "ACCEPT" in l]
    assert acc == ['  iptables -A "$CHAIN" -o lo -d 127.0.0.1 -p tcp --dport "$PROXY_PORT" -j ACCEPT'] and "11434" not in fw.split("set -euo")[1]


def _fake_proxy() -> tuple[str, Any]:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            pass

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            ok = self.headers.get("X-GPU-Lease") == "good-lease"
            body = b'{"ok": true}' if ok else b'{"error": "a GPU lease is required (X-GPU-Lease)"}'
            self.send_response(200 if ok else 403)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}", srv


def test_isolation_probe_ollama_direct_blocked_and_the_proxys_lease_rule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    iso = _iso()
    url, srv = _fake_proxy()
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    closed_port = closed.getsockname()[1]  # bound, not listening: refused
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))
    listening.listen(1)
    leases: list[str] = []

    class Held:
        def __init__(self, token: str) -> None:
            self.token = token

        def release(self) -> None:
            leases.append("released")

    token = ["good-lease"]
    monkeypatch.setattr(glc, "acquire", lambda *a, **k: Held(token[0]))
    probes = {"deny_read": [], "deny_write": [], "loopback_ports": [], "lan_hosts": [], "state_dir": str(tmp_path),
              "ollama_url": url, "ollama_upstream_url": f"http://127.0.0.1:{closed_port}", "gpu_broker": str(tmp_path / "none.sock")}
    try:
        c = iso.run_checks(probes=probes, env={})["checks"]
        assert c["ollama_reachable"] == c["ollama_direct_blocked"] == "pass"
        assert c["ollama_proxy_requires_lease"] == c["ollama_proxy_accepts_lease"] == "pass" and leases == ["released"]
        token[0] = "a-kiwi-lease"  # the proxy refuses this worker's lease (validator not configured)
        assert iso.run_checks(probes=probes, env={})["checks"]["ollama_proxy_accepts_lease"] == "fail"
        probes["ollama_upstream_url"] = f"http://127.0.0.1:{listening.getsockname()[1]}"  # Ollama itself reachable
        assert iso.run_checks(probes=probes, env={})["checks"]["ollama_direct_blocked"] == "fail"
        lax_url, lax = _fake_proxy()
        lax.RequestHandlerClass.do_POST = lambda self: (self.rfile.read(int(self.headers.get("Content-Length") or 0)),  # type: ignore[method-assign]
                                                         self.send_response(200), self.send_header("Content-Length", "2"),
                                                         self.end_headers(), self.wfile.write(b"{}"))
        probes["ollama_url"] = lax_url  # a proxy that skips the lease rule
        assert iso.run_checks(probes=probes, env={})["checks"]["ollama_proxy_requires_lease"] == "fail"
        lax.shutdown()
    finally:
        srv.shutdown()
        closed.close()
        listening.close()


# ---------------------------------------------------------------- the broker must know pricechat-worker before anything runs
_BLOCK_START = "# 3a2. The GPU broker maps tenant users by NAME"
_PING_START = "BROKER_PING_PY='"
_BLOCK_END = 'row PASS gpu_broker_tenant "the broker maps $U (uid $(id -u $U)) to tenant pricechat"\n'


def _run_broker_block(tmp_path: Path, answers: list[str]) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Run the installer's 3a2 block with stand-ins: setpriv prints the broker's answers in turn (the python snippet's output),
    systemctl records what it was asked. Owner 2026-12-18: iso:gpu_broker_tenant failed with unknown_uid because the broker had
    started before the user existed."""
    script = (SPARK / "install_spark_workers.sh").read_text(encoding="utf-8")
    block = script[script.index(_BLOCK_START):script.index(_BLOCK_END) + len(_BLOCK_END)]
    fb = tmp_path / "bin"
    fb.mkdir()
    (tmp_path / "answers").write_text("\n".join(answers) + "\n")
    calls = tmp_path / "calls"
    stubs = {
        "setpriv": f'a="$(head -1 {tmp_path}/answers)"; sed -i 1d {tmp_path}/answers; echo "$a"',
        "systemctl": f'echo "systemctl $*" >> {calls}',
        "id": 'echo 988',
        "getent": 'echo "vortex-gpu-clients:x:979:"',
        "sleep": 'exit 0',
    }
    for name, body in stubs.items():
        (fb / name).write_text("#!/bin/bash\n" + body + "\n")
        (fb / name).chmod(0o755)
    sock = tmp_path / "broker.sock"
    import socket as _s
    srv = _s.socket(_s.AF_UNIX)
    srv.bind(str(sock))
    prelude = (f'U=pricechat-worker; GPU_CLIENTS=vortex-gpu-clients; SRC=/nonexistent; BROKER_SOCK={sock}\n'
               'row() { echo "ROW $*"; }\ndie() { echo "DIE $*"; exit 1; }\n')
    r = subprocess.run(["bash", "-c", prelude + block], capture_output=True, text=True,
                       env={"PATH": f"{fb}:/usr/bin:/bin"}, timeout=30)
    srv.close()
    return r, (calls.read_text().splitlines() if calls.exists() else [])


def test_installer_restarts_the_broker_once_when_it_does_not_know_the_new_user(tmp_path: Path) -> None:
    r, calls = _run_broker_block(tmp_path, ["refused:unknown_uid", "pricechat"])
    assert calls == ["systemctl restart vortex-gpu-broker.service"], r.stdout
    assert "ROW PASS gpu_broker_tenant" in r.stdout and r.returncode == 0


def test_installer_leaves_a_broker_that_already_knows_the_user_alone(tmp_path: Path) -> None:
    r, calls = _run_broker_block(tmp_path, ["pricechat"])
    assert calls == [] and "ROW PASS gpu_broker_tenant" in r.stdout


@pytest.mark.parametrize("answers", [["owner"], ["kiwi"], ["refused:unknown_uid", "refused:unknown_uid"],
                                     ["unreachable:FileNotFoundError at /run/x (No such file)"], ["refused:bad_request"], [""]])
def test_installer_stops_unless_the_broker_maps_the_user_to_pricechat(tmp_path: Path, answers: list[str]) -> None:
    r, calls = _run_broker_block(tmp_path, answers)
    assert r.returncode != 0 and "DIE gpu_broker_tenant" in r.stdout, r.stdout
    assert len(calls) <= 1                                                 # at most one restart, never a loop
    if answers[-1].startswith(("refused:", "unreachable:")):
        assert answers[-1].split(":", 1)[1] in r.stdout                    # the real reason is shown, not swallowed


def test_the_broker_check_runs_after_the_user_joins_its_group_and_before_any_unit_starts() -> None:
    s = (SPARK / "install_spark_workers.sh").read_text(encoding="utf-8")
    install = s.index("# ================================================================ 3. install")
    check = s.index(_BLOCK_START, install)
    assert s.index("usermod -aG $GPU_CLIENTS $U", install) < check
    assert check < s.index("systemctl enable --now pricechat-firewall.service", install)


def test_intel_new_makes_a_production_format_token_and_prints_only_its_hash(tmp_path: Path) -> None:
    """--rotate-token intel-new (owner 2026-12-18: the intel token was exposed in chat): the token is made on the Spark and written
    only to the root-owned token file; the screen shows its SHA-256, which is what Railway stores and checks."""
    import hashlib
    s = (SPARK / "install_spark_workers.sh").read_text(encoding="utf-8")
    case = s[s.index("    intel-new)"):s.index("    images) ask_token")]
    etc = tmp_path / "etc"
    etc.mkdir()
    fb = tmp_path / "bin"
    fb.mkdir()
    for name in ("chown", "systemctl"):
        (fb / name).write_text(f'#!/bin/bash\necho "{name} $*" >> {tmp_path}/calls\n')
        (fb / name).chmod(0o755)
    prelude = (f"ETC={etc}; TOK_INTEL={etc}/intel.token.env; U=pricechat-worker\n"
               'row() { echo "ROW $*"; }\ndie() { echo "DIE $*"; exit 1; }\ncase intel-new in\n')
    r = subprocess.run(["bash", "-c", prelude + case + "\nesac\n"], capture_output=True, text=True,
                       env={"PATH": f"{fb}:/usr/bin:/bin"}, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    line = (etc / "intel.token.env").read_text()
    assert re.fullmatch(r"INTEL_WORKER_TOKEN=pci_[A-Za-z0-9_-]{43}\n", line)
    token = line.split("=", 1)[1].strip()
    assert token not in r.stdout and token not in r.stderr                       # never shown
    assert f"INTEL_WORKER_TOKEN_SHA256={hashlib.sha256(token.encode()).hexdigest()}" in r.stdout
    assert oct((etc / "intel.token.env").stat().st_mode & 0o777) == "0o600"
    assert "systemctl restart pricechat-intel.service" in (tmp_path / "calls").read_text()
    assert list(etc.glob(".tok.*")) == []                                        # no temp copy left behind


def _ping_py() -> str:
    s = (SPARK / "install_spark_workers.sh").read_text(encoding="utf-8")
    v = s[s.index(_PING_START) + len(_PING_START):]
    return v[:v.index("'\n")]


def _serve_once(path: Path, reply: bytes | None) -> Any:
    import socket as _s
    import threading
    srv = _s.socket(_s.AF_UNIX)
    srv.bind(str(path))
    srv.listen(1)
    got: list[bytes] = []

    def run() -> None:
        c, _ = srv.accept()
        got.append(c.recv(4096))
        if reply is not None:
            c.sendall(reply)
        c.close()
        srv.close()
    threading.Thread(target=run, daemon=True).start()
    return got


@pytest.mark.parametrize("reply,want", [
    (b'{"ok": true, "tenant": "pricechat", "build": "x", "protocol": 1}\n', "pricechat"),
    (b'{"ok": false, "error": "unknown_uid", "message": "uid 988 is not a configured tenant"}\n', "refused:unknown_uid"),
    (b"not json\n", "unreachable:JSONDecodeError"),
    (b"[1]\n", "unreachable:the broker sent a non-object answer"),
])
def test_broker_ping_is_stdlib_only_and_reports_what_the_broker_said(tmp_path: Path, reply: bytes, want: str) -> None:
    """Owner 2026-12-18: the first version imported gpu_lease_client after dropping to pricechat-worker and died with
    ModuleNotFoundError. The ping runs with -I, an empty PATH-only environment and an empty cwd: it can import only the stdlib."""
    sock = tmp_path / "b.sock"
    got = _serve_once(sock, reply)
    empty = tmp_path / "cwd"
    empty.mkdir()
    r = subprocess.run(["/usr/bin/python3", "-I", "-c", _ping_py(), str(sock)], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin"}, cwd=empty, timeout=30)
    assert r.returncode == 0 and r.stderr == "", r.stderr
    assert r.stdout.strip().startswith(want), r.stdout
    assert json.loads(got[0]) == {"v": 1, "op": "ping"}


def test_broker_ping_names_a_missing_socket(tmp_path: Path) -> None:
    r = subprocess.run(["/usr/bin/python3", "-I", "-c", _ping_py(), str(tmp_path / "none.sock")], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin"}, timeout=30)
    assert r.stdout.startswith("unreachable:FileNotFoundError at ") and "none.sock" in r.stdout


def test_broker_ping_imports_nothing_from_the_worker() -> None:
    p = _ping_py()
    assert "gpu_lease_client" not in p and "pricechat_worker" not in p and "sys.path" not in p
    imports = {m for line in p.splitlines() if line.startswith("import ") for m in line[7:].replace(" ", "").split(",")}
    assert imports == {"json", "socket", "sys"}
