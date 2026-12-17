"""The DGX Spark runtime, offline: the shared gate (owner flag, breaking flags, heavy lock, anti-starvation), OllamaGuard's shared-model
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

from pricechat_worker import intel, ollama_guard, spark_gate
from pricechat_worker import newsdesk_images as nd

WORKER = Path(__file__).resolve().parent.parent
SPARK = WORKER / "spark"


# ---------------------------------------------------------------- the shared gate


class FakeFcntl:
    LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8

    def __init__(self) -> None:
        self.held = False

    def flock(self, fd: int, op: int) -> None:
        if op & self.LOCK_UN:
            self.held = False
            return
        if self.held:
            raise BlockingIOError()
        self.held = True


class Clock:
    def __init__(self) -> None:
        self.t = time.time()

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


@pytest.fixture()
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[spark_gate.Gate, FakeFcntl, Path, Clock]:
    fake = FakeFcntl()
    monkeypatch.setattr(spark_gate, "fcntl", fake)
    d = tmp_path / "spark-gate"
    d.mkdir()
    (d / "heavy.lock").write_text("")
    clock = Clock()
    g = spark_gate.Gate(path=str(d), owner_flag=str(tmp_path / "busy"), clock=clock, sleep=clock.sleep)
    return g, fake, d, clock


def test_gate_is_a_no_op_without_the_directory(tmp_path: Path) -> None:
    g = spark_gate.Gate(path=str(tmp_path / "missing"), owner_flag=str(tmp_path / "busy"))
    (tmp_path / "busy").write_text("")
    assert not g.enabled and g.batch_wait_reason() is None and g.state() == {"enabled": False}
    with g.heavy(0.0) as held, g.breaking("intel") as up:
        assert held is False and up is False


def test_owner_flag_pauses_batch_until_its_ttl(gate: Any, tmp_path: Path) -> None:
    g, _, _, clock = gate
    assert g.batch_wait_reason() is None
    busy = tmp_path / "busy"
    busy.write_text("")
    os.utime(busy, (clock.t, clock.t))
    assert "owner" in g.batch_wait_reason()
    clock.t += spark_gate.OWNER_TTL_S + 1  # a stale flag (the owner forgot it) expires, as Kiwi's does
    assert g.batch_wait_reason() is None


def test_breaking_flag_is_raised_refreshed_removed_and_others_ignore_their_own(gate: Any) -> None:
    g, _, d, clock = gate
    with g.breaking("intel") as up:
        assert up and (d / "breaking.intel").exists()
        os.utime(d / "breaking.intel", (clock.t, clock.t))
        assert g.batch_wait_reason(me="images") == "breaking work running (intel)"
        assert g.batch_wait_reason(me="intel") is None  # a writer never waits for itself
    assert not (d / "breaking.intel").exists()
    (d / "breaking.images").write_text("")
    os.utime(d / "breaking.images", (clock.t - spark_gate.BREAKING_TTL_S - 5,) * 2)  # a crashed writer's flag goes stale
    assert g.breaking_active() is None


def test_breaking_flag_is_capped_at_40_percent_of_an_hour(gate: Any) -> None:
    g, _, d, clock = gate
    with g.breaking("intel"):
        clock.t += 0.41 * 3600
    assert not (d / "breaking.intel").exists()
    with g.breaking("intel") as up:  # held 41 % of the last hour: batch is no longer asked to wait
        assert up is False and not (d / "breaking.intel").exists()
    clock.t += 3600
    with g.breaking("intel") as up:
        assert up is True


def test_heavy_lock_is_exclusive_batch_gives_up_breaking_goes_ahead(gate: Any) -> None:
    g, fake, _, _ = gate
    with g.heavy(1.0) as held:
        assert held and fake.held and g.state()["heavy_held"]
    assert not fake.held
    fake.held = True  # the Kiwi worker is rendering
    with pytest.raises(spark_gate.GateBusy):
        with g.heavy(2.0):
            pass
    with g.heavy(2.0, required=False) as held:  # breaking: waits its budget, then renders anyway
        assert held is False


# ---------------------------------------------------------------- OllamaGuard's shared-model rule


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


def test_breaking_intel_job_raises_the_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    raised: list[str] = []

    class G:
        def breaking(self, name: str) -> Any:
            raised.append(name)
            from contextlib import nullcontext

            return nullcontext(True)

    w = intel.Worker(intel.Config(token="pci_x"))
    w.gate = G()  # type: ignore[assignment]
    w.models = [w.cfg.model]
    monkeypatch.setattr(intel, "do_job", lambda job, o, c, timeout: {"output": {}, "model": "m", "seconds": 0.1})
    monkeypatch.setattr(w.server, "result", lambda job, res: httpx.Response(200))
    w.handle({"id": 1, "kind": "editor.decide", "priority": "breaking", "nonce": "n"})
    w.handle({"id": 2, "kind": "editor.decide", "priority": "bulk", "nonce": "n"})
    assert raised == ["intel"]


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
              "ReadWritePaths=$STATE -$GATE", "RestartPreventExitStatus=2", "read -r -s", "--check-only", "--uninstall", "--rotate-token",
              "InaccessiblePaths=", "/run/kiwi-owner", "heavy.lock"):
        assert d in s, d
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
