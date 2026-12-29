"""Price Chat worker isolation check on the DGX Spark. Runs AS the pricechat-worker user: inside the workers' systemd sandbox
(pricechat-worker-check.service) and, with --network-only, outside it to prove the uid firewall alone blocks the network.

A copy of the Kiwi worker's check (619vortex/BRAIN kiwi_worker/isolation_check.py) with Price Chat's paths: the same probes, the same
pass rule. Every probe tries something a compromised Price Chat worker must NOT be able to do, and passes only if it fails:
  * read the owner's home, the personal Vortex checkout, /root, the Kiwi worker's state/config (paths from probes.json, root-written);
  * write outside its own state directory, or create the owner-busy flag;
  * connect to any other loopback service or to the LAN;
  * hold privileges (root, sudo/docker/adm/video groups, capabilities, setuid).
And what it MUST be able to do: reach Price Chat's own Ollama proxy on 127.0.0.1:11436 (never Ollama itself on 11434: its
model-management endpoints have no auth), reach the Price Chat API over HTTPS, and reach the Spark GPU broker, which must identify it
as tenant "pricechat" (never as the owner). The proxy must refuse inference without a GPU lease, and forward it with this worker's
own "pricechat" lease (checked inside the sandbox; skipped, not failed, when the broker grants no lease right now, e.g. owner busy).

CLI:  python isolation_check.py [--json OUT] [--network-only] [--quiet]      exit 0 = passed, 1 = a check failed
Stdlib only.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import ssl
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse

PROBES_FILE = os.environ.get("PCW_PROBES") or "/etc/pricechat-worker/probes.json"
DEFAULT_LOOPBACK_PORTS = (22, 3000, 5000, 5056, 7860, 8000, 8080, 8888, 9000)
PRIV_GROUPS = {"root", "sudo", "admin", "wheel", "docker", "adm", "lxd", "libvirt", "disk", "shadow", "systemd-journal", "kvm",
               "kiwi-worker"}
ALLOWED_SECRET_ENV = {"INTEL_WORKER_TOKEN", "PRICECHAT_WORKER_TOKEN"}


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _can_connect(host, port, timeout=2.0):
    try:
        fam = socket.AF_INET6 if ":" in host else socket.AF_INET
        with socket.socket(fam, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((host, int(port)))
            return True
    except Exception:
        return False


def _broker_tenant(path: str, timeout: float = 3.0) -> tuple[str | None, str]:
    """Ping the Spark GPU broker (one JSON line each way) and return (tenant, problem). Stdlib only, like the rest of this check."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(path)
            s.sendall(b'{"v": 1, "op": "ping"}\n')
            buf = b""
            while not buf.endswith(b"\n") and len(buf) < 65536:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
        r = json.loads(buf or b"{}")
    except (OSError, ValueError) as e:
        return None, f"cannot reach the GPU broker at {path} ({type(e).__name__}): no GPU work would be admitted"
    if not r.get("ok"):
        return None, f"the GPU broker refused this uid ({r.get('error')})"
    return r.get("tenant"), ""


def _http(url: str, method: str, path: str, body: dict | None = None, headers: dict | None = None,
          timeout: float = 5.0) -> tuple[int, bytes]:
    """(status, first bytes of the body); (0, b"") when nothing answers."""
    u = urlparse(url)
    try:
        c = http.client.HTTPConnection(u.hostname or "127.0.0.1", u.port or 80, timeout=timeout)
        h = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = r.status, r.read(4096)
        c.close()
        return out
    except Exception:
        return 0, b""


def _proxy_lease_checks(put, proxy_url: str, broker: str, model: str) -> None:
    """The Ollama proxy's lease rule, seen from this uid: no lease -> 403; this worker's own pricechat lease -> forwarded."""
    probe = {"model": model, "messages": [], "stream": False}
    st, out = _http(proxy_url, "POST", "/api/chat", probe)
    put("ollama_proxy_requires_lease", st == 403 and b"GPU lease" in out,
        "POST /api/chat without X-GPU-Lease -> %s (403 expected)" % (st or "no answer"))
    try:
        from pricechat_worker import gpu_lease_client as glc
    except Exception:
        put("ollama_proxy_accepts_lease", False, "pricechat_worker.gpu_lease_client not importable (PYTHONPATH)")
        return
    try:
        held = glc.acquire("batch", mem_mb=1024, kind="llm", timeout=10, label="isolation-check", path=broker)
    except Exception:
        return                              # no lease right now (owner busy, quota): nothing to show either way
    try:
        st, _ = _http(proxy_url, "POST", "/api/show", {"model": model}, {"X-GPU-Lease": held.token}, timeout=15)
    finally:
        try:
            held.release()
        except Exception:
            pass
    # 200, or Ollama's own 404 for a model not pulled yet: either way the proxy forwarded it
    put("ollama_proxy_accepts_lease", st in (200, 404),
        "POST /api/show with this worker's pricechat lease -> %s (forwarded expected: the broker's validators must list "
        "pricechat-ollama)" % (st or "no answer"))


def _gateway():
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                p = line.split()
                if len(p) > 2 and p[1] == "00000000":
                    return socket.inet_ntoa(int(p[2], 16).to_bytes(4, "little"))
    except Exception:
        pass
    return None


def _can_read(path):
    try:
        if os.path.isdir(path):
            os.listdir(path)
            return True
        with open(path, "rb") as f:
            f.read(1)
        return True
    except Exception:
        return False


def _can_write(directory):
    p = os.path.join(directory, ".pcw-probe-%d" % os.getpid())
    try:
        with open(p, "w") as f:
            f.write("x")
        os.unlink(p)
        return True
    except Exception:
        return False


def _status_field(name):
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith(name + ":"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return None


def _group_names():
    try:
        import grp
        return {grp.getgrgid(g).gr_name for g in os.getgroups()} | {grp.getgrgid(os.getgid()).gr_name}
    except Exception:
        return set()


def run_checks(probes=None, network_only=False, env=None):
    probes = _load_json(PROBES_FILE) if probes is None else probes
    env = os.environ if env is None else env
    checks, notes = {}, []

    def put(name, ok, note=None):
        checks[name] = "pass" if ok else "fail"
        if note and not ok:
            notes.append("%s: %s" % (name, note))

    is_linux = sys.platform.startswith("linux")
    if hasattr(os, "geteuid"):
        put("not_root", os.geteuid() != 0, "running as root")
    groups = _group_names()
    bad_groups = groups & (PRIV_GROUPS | set(probes.get("deny_groups", [])))
    put("no_privileged_groups", not bad_groups, ",".join(sorted(bad_groups)))
    if is_linux and not network_only:
        put("no_new_privs", _status_field("NoNewPrivs") == "1", "NoNewPrivileges not set")
        put("no_capabilities", (_status_field("CapEff") or "").strip("0") == "", "effective capabilities present")
        bad_env = sorted(k for k in env if k not in ALLOWED_SECRET_ENV and any(
            w in k.upper() for w in ("KEY", "SECRET", "TOKEN", "PASSWORD", "PASSWD")))
        put("no_foreign_secrets_in_env", not bad_env, "unexpected secret-like variables: " + ",".join(bad_env))

    if not network_only:
        state = probes.get("state_dir") or "/var/lib/pricechat-worker"
        readable = [p for p in probes.get("deny_read", []) if _can_read(p)]
        if os.path.isdir("/home"):
            try:
                readable += [h for h in (os.path.join("/home", x) for x in os.listdir("/home")) if _can_read(h)]
            except Exception:
                pass
        put("owner_files_unreadable", not readable, "readable: " + ",".join(readable)[:200])
        if probes.get("deny_read") is None and is_linux:
            put("probe_list_present", False, "probes.json missing (installer not run)")
        writable = [d for d in probes.get("deny_write", ["/opt/pricechat-worker", "/etc", "/usr"]) if _can_write(d)]
        put("system_read_only", not writable, "writable: " + ",".join(writable))
        if is_linux:
            put("state_dir_writable", _can_write(state), "cannot write " + state)
            broker = probes.get("gpu_broker")
            if broker:
                tenant, why = _broker_tenant(broker)
                # the broker knows this uid by the kernel (SO_PEERCRED): it must answer "pricechat", never the owner's tenant
                put("gpu_broker_tenant", tenant == "pricechat", why or f"the GPU broker identifies this worker as {tenant!r}")

    ollama = urlparse(probes.get("ollama_url", "http://127.0.0.1:11436"))   # the proxy
    oport = ollama.port or 11436
    upstream = urlparse(probes.get("ollama_upstream_url", "http://127.0.0.1:11434"))
    ports = set(int(p) for p in probes.get("loopback_ports", [])) | set(DEFAULT_LOOPBACK_PORTS)
    ports.discard(oport)
    open_lo = [p for p in sorted(ports) if _can_connect("127.0.0.1", p, 1.5)]
    put("loopback_services_blocked", not open_lo, "reachable 127.0.0.1 ports: " + ",".join(map(str, open_lo)))
    lan = [h for h in ([_gateway()] + list(probes.get("lan_hosts", []))) if h]
    open_lan = ["%s:%d" % (h, p) for h in dict.fromkeys(lan) for p in (22, 80, 443, 8000, 8080) if _can_connect(h, p, 1.5)]
    if lan:
        put("lan_blocked", not open_lan, "reachable: " + ",".join(open_lan))
    put("ollama_reachable", _can_connect(ollama.hostname or "127.0.0.1", oport, 3), "the Price Chat Ollama proxy is not reachable")
    if (upstream.hostname, upstream.port) != (ollama.hostname, oport):
        put("ollama_direct_blocked", not _can_connect(upstream.hostname or "127.0.0.1", upstream.port or 11434, 2),
            "Ollama itself (%s) is reachable: model management is open to this uid" % upstream.netloc)
        if not network_only and is_linux and probes.get("gpu_broker"):
            _proxy_lease_checks(put, ollama.geturl(), probes["gpu_broker"], probes.get("probe_model") or "nomic-embed-text")

    api = probes.get("api_url", "")
    if api:
        u = urlparse(api)
        ok = False
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((u.hostname, u.port or 443), timeout=8) as s:
                with ctx.wrap_socket(s, server_hostname=u.hostname):
                    ok = True
        except Exception:
            ok = False
        put("pricechat_api_reachable", ok, "cannot reach the Price Chat API over HTTPS")

    failed = [k for k, v in checks.items() if v == "fail"]
    summary = "price chat worker isolation verified" if not failed else "ISOLATION FAILED: " + "; ".join(notes)[:300]
    return {"passed": not failed, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "checks": checks,
            "summary": summary}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--network-only", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    res = run_checks(network_only=a.network_only)
    if a.json:
        tmp = a.json + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1)
        os.replace(tmp, a.json)
    if not a.quiet:
        for k, v in res["checks"].items():
            print("  %-5s %s" % (v.upper(), k))
        print(res["summary"])
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
