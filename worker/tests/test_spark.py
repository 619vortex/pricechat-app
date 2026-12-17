"""The DGX Spark runtime, offline: GPU admission through the gpu_lease broker (classes, lease sizes, no bypass, release), OllamaGuard's shared-model
rule in both workers, the Linux entry points (python -m ..., journal-only logging, no token = exit 2), the lease-aware retry stop, and
static checks of worker/spark (bash -n, LF only, sandbox directives, never touching Ollama's configuration)."""

from __future__ import annotations

import json
import os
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
    assert "PRICECHAT_WORKER_OUT" in fw and "--dport 443 -j ACCEPT" in fw and '--dport "$OLLAMA_PORT"' in fw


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
