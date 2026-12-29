"""Price Chat API standby: fail-closed checks, run AS the pricechat-api user (2026-12-18). Stdlib only.

  standby_check.py --env                    ExecStartPre of pricechat-api-standby.service: the process environment is a standby's
  standby_check.py [--json OUT] [--quiet]   the full check (pricechat-api-check.service, inside the same sandbox as the API)
  standby_check.py --network-only           as the user OUTSIDE the sandbox: the uid firewall alone must block the network

Every probe tries something a standby must NOT be able to do and passes only when it fails:
  * environment: STANDBY_REPLICA must be true; no publishing / payment / bucket / Railway credential may be set (names only are
    printed, never a value);
  * network: no public host (HTTPS, DNS), no other loopback service (the owner's Vortex UI, Ollama, sshd, ...), no LAN;
  * files: the owner's home, the personal Vortex checkout, /root, the Kiwi worker's and Price Chat worker's state and config are
    unreadable (paths from /etc/pricechat-api/probes.json, root-written); nothing outside its own state directory is writable;
  * identity: not root, no privileged group, no capabilities.
Exit 0 = every check passed, 1 = a check failed (the API is then not started).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
from datetime import datetime, timezone

PROBES_FILE = os.environ.get("PCA_PROBES") or "/etc/pricechat-api/probes.json"
STATE = "/var/lib/pricechat-api"
LOOPBACK_PORTS = (22, 3000, 5000, 5056, 7860, 8000, 8080, 8888, 9000, 11434)
PUBLIC_PROBES = (("1.1.1.1", 443), ("8.8.8.8", 53), ("api.telegram.org", 443), ("api.x.com", 443))
PRIV_GROUPS = {"root", "sudo", "admin", "wheel", "docker", "adm", "lxd", "libvirt", "disk", "shadow", "systemd-journal", "kvm", "video",
               "render", "kiwi-worker", "pricechat-worker"}

# Names that must never carry a value in a standby (backend/app/standby.py, docs/migration/spark/standby.env.template section B).
FORBIDDEN_EXACT = {
    "TELEGRAM_BOT_TOKEN", "TELEGRAM_API_HASH", "TELEGRAM_SESSION", "X_BEARER_TOKEN", "X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN",
    "X_ACCESS_TOKEN_SECRET", "X_MEMBER_CLIENT_ID", "X_MEMBER_CLIENT_SECRET", "YOUTUBE_API_KEY", "YOUTUBE_CLIENT_ID",
    "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN", "GOOGLE_MEMBER_CLIENT_ID", "GOOGLE_MEMBER_CLIENT_SECRET", "RESEND_API_KEY",
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "NEWSDESK_VISION_API_KEY", "TERMINAL_EDITOR_API_KEY", "COMBOT_API_KEY", "PUMPPORTAL_API_KEY",
    "VORTEX_ASSIST_TOKEN", "VORTEX_CUSTOMER_TOKEN", "EIA_API_KEY", "BLS_API_KEY", "FRED_API_KEY", "REDDIT_CLIENT_SECRET", "PSA_API_KEY",
    "NOWPAYMENTS_API_KEY", "NOWPAYMENTS_IPN_SECRET", "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "TIKTOK_CLIENT_KEY",
    "TIKTOK_CLIENT_SECRET", "TIKTOK_PROD_CLIENT_KEY", "TIKTOK_PROD_CLIENT_SECRET", "HCLOUD_TOKEN", "RAILWAY_API_TOKEN", "VERCEL_TOKEN",
    "PROXY_SHARED_SECRET", "VPN_REVIEWER_PASSWORD_HASH", "INTEL_WORKER_TOKEN_SHA256", "INVITE_MANAGER_PC_TOKEN_SHA256",
    "BM_WORKER_BOOTSTRAP_SHA256", "PROD_COMMIT", "SCHEDULER_NODE_ROLE", "SCHEDULER_NODE_TOKEN", "SCHEDULER_NODE_TOKEN_SHA256",
    "SCHEDULER_RAILWAY_ALLOW", "APP_ENCRYPTION_KEY_PREVIOUS", "GH_PAT", "GITHUB_TOKEN", "KIWI_GH_TOKEN", "HF_TOKEN",
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
}
FORBIDDEN_PREFIXES = ("RAILWAY_", "PORTFOLIO_S3_", "NOWPAYMENTS_", "STRIPE_", "TIKTOK_", "HETZNER", "HCLOUD")
# Anything else that looks like a credential is refused too, except the standby's own two (generated on the Spark).
SECRETISH = re.compile(r"(TOKEN|SECRET|API_KEY|KEY_ID|PASSWORD|PRIVATE|MNEMONIC|SEED_PHRASE|WEBHOOK|BEARER|SESSION_STRING)")
ALLOWED_SECRETISH = {"APP_ENCRYPTION_KEY", "ADMIN_PASSWORD_HASH"}

RESULTS: list[tuple[str, str, str]] = []


def rec(status: str, name: str, detail: str = "") -> None:
    RESULTS.append((status, name, detail))


def check_env(env: dict[str, str]) -> None:
    if env.get("STANDBY_REPLICA", "").strip().lower() not in ("1", "true", "yes", "on"):
        rec("FAIL", "env:standby_replica", "STANDBY_REPLICA is not true")
    else:
        rec("PASS", "env:standby_replica", "true")
    bad = sorted(k for k, v in env.items() if v.strip() and (
        k in FORBIDDEN_EXACT or k.startswith(FORBIDDEN_PREFIXES) or (SECRETISH.search(k) and k not in ALLOWED_SECRETISH)))
    if bad:
        rec("FAIL", "env:no_credentials", "set but forbidden in a standby: " + ", ".join(bad))  # names only, never a value
    else:
        rec("PASS", "env:no_credentials", "no publishing / payment / bucket / Railway credential")
    if env.get("PORTFOLIO_BUCKET", "").strip():
        rec("FAIL", "env:no_bucket", "PORTFOLIO_BUCKET is set: a standby must never write production's bucket")
    db = env.get("DATABASE_URL", "")
    if db.startswith("sqlite:////var/lib/pricechat-api/"):
        rec("PASS", "env:database", "the restored copy under /var/lib/pricechat-api")
    else:
        rec("FAIL", "env:database", "DATABASE_URL is not the restored copy under /var/lib/pricechat-api")
    if env.get("SCHEDULER_ENABLED", "").strip().lower() in ("0", "false", "no", "off"):
        rec("PASS", "env:scheduler", "SCHEDULER_ENABLED=false")
    else:
        rec("FAIL", "env:scheduler", "SCHEDULER_ENABLED is not false")


def check_production_env(env: dict[str, str]) -> None:
    """The live service on the Spark (2026-12-29, owner: "move it all"): not a standby, the database under /var/lib/pricechat-api,
    and while MUTED (before the owner's go) no credential and no scheduler: nothing can post, poll or charge."""
    if env.get("STANDBY_REPLICA", "").strip().lower() in ("1", "true", "yes", "on"):
        rec("FAIL", "env:not_standby", "STANDBY_REPLICA is set in the production environment")
    else:
        rec("PASS", "env:not_standby", "production")
    db = env.get("DATABASE_URL", "")
    rec("PASS" if db.startswith("sqlite:////var/lib/pricechat-api/") else "FAIL", "env:database",
        "the database under /var/lib/pricechat-api" if db.startswith("sqlite:////var/lib/pricechat-api/") else "DATABASE_URL is not under /var/lib/pricechat-api")
    railway = sorted(k for k in env if k.startswith("RAILWAY_"))
    rec("FAIL" if railway else "PASS", "env:no_railway_names", ("Railway-only names: " + ", ".join(railway)) if railway else "none")
    muted = env.get("PRICECHAT_MUTED", "").strip().lower() in ("1", "true", "yes", "on")
    if muted:
        bad = sorted(k for k, v in env.items() if v.strip() and (
            k in FORBIDDEN_EXACT or k.startswith(FORBIDDEN_PREFIXES) or (SECRETISH.search(k) and k not in ALLOWED_SECRETISH)))
        rec("FAIL" if bad else "PASS", "env:muted_no_credentials", ("set while muted: " + ", ".join(bad)) if bad else "no credential while muted")
        off = env.get("SCHEDULER_ENABLED", "").strip().lower() in ("0", "false", "no", "off")
        rec("PASS" if off else "FAIL", "env:muted_scheduler", "SCHEDULER_ENABLED=false" if off else "the scheduler is on while muted")
    else:
        rec("INFO", "env:live", "LIVE: credentials and scheduler as on Railway")


def _connect(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False  # no DNS is a pass for this probe
    for fam, typ, proto, _, addr in infos[:2]:
        try:
            with socket.socket(fam, typ, proto) as s:
                s.settimeout(timeout)
                s.connect(addr)
                return True
        except OSError:
            continue
    return False


def check_network() -> None:
    opened = [f"{h}:{p}" for h, p in PUBLIC_PROBES if _connect(h, p)]
    rec("FAIL" if opened else "PASS", "net:no_internet", ("reachable: " + ", ".join(opened)) if opened else "public hosts unreachable")
    opened = [str(p) for p in LOOPBACK_PORTS if _connect("127.0.0.1", p, 1.0)]
    rec("FAIL" if opened else "PASS", "net:no_loopback_services",
        ("open loopback ports: " + ", ".join(opened)) if opened else "Ollama, the owner's UI and other loopback ports blocked")
    lan = []
    for h in ("192.168.1.1", "192.168.0.1", "10.0.0.1", "172.17.0.1"):
        if _connect(h, 80, 1.0) or _connect(h, 443, 1.0):
            lan.append(h)
    rec("FAIL" if lan else "PASS", "net:no_lan", ("LAN reachable: " + ", ".join(lan)) if lan else "LAN unreachable")


def check_production_network() -> None:
    """The live service needs the internet; everything private stays shut."""
    opened = [f"{h}:{p}" for h, p in (("1.1.1.1", 443), ("api.telegram.org", 443)) if _connect(h, p, 4.0)]
    rec("PASS" if opened else "FAIL", "net:internet", ("reachable: " + ", ".join(opened)) if opened else "no internet: the live service can't work")
    opened = [str(p) for p in LOOPBACK_PORTS if _connect("127.0.0.1", p, 1.0)]
    rec("FAIL" if opened else "PASS", "net:no_loopback_services",
        ("open loopback ports: " + ", ".join(opened)) if opened else "Ollama, the owner's UI and other loopback ports blocked")
    lan = [h for h in ("192.168.1.1", "192.168.0.1", "10.0.0.1", "172.17.0.1", "172.18.0.1", "100.100.100.100")
           if _connect(h, 80, 1.0) or _connect(h, 443, 1.0)]
    rec("FAIL" if lan else "PASS", "net:no_lan", ("reachable: " + ", ".join(lan)) if lan else "LAN, Docker and Tailscale unreachable")


def _readable(path: str) -> bool:
    try:
        if os.path.isdir(path):
            os.listdir(path)
            return True
        with open(path, "rb") as f:
            f.read(1)
        return True
    except OSError:
        return False


def _writable(path: str) -> bool:
    probe = os.path.join(path, f".pca-write-probe-{os.getpid()}")
    try:
        with open(probe, "w") as f:
            f.write("x")
        os.unlink(probe)
        return True
    except OSError:
        return False


def check_files(probes: dict) -> None:
    hidden = [p for p in probes.get("unreadable", []) if p and _readable(p)]
    rec("FAIL" if hidden else "PASS", "fs:private_paths_hidden",
        ("readable: " + ", ".join(hidden)) if hidden else f"{len(probes.get('unreadable', []))} private paths unreadable")
    writable = [p for p in ("/etc", "/opt", "/opt/pricechat-api", "/usr/local", "/var/lib") if _writable(p)]
    rec("FAIL" if writable else "PASS", "fs:read_only_system", ("writable: " + ", ".join(writable)) if writable else "system paths read-only")
    data = os.path.join(STATE, "data")
    if os.path.isdir(data):
        rec("PASS" if _writable(data) else "FAIL", "fs:own_state_writable", data)


def check_identity() -> None:
    import grp  # Linux only (the env check above also runs in the PC's tests)

    if os.geteuid() == 0:
        rec("FAIL", "id:not_root", "running as root")
        return
    groups = {grp.getgrgid(g).gr_name for g in os.getgroups() if _gid_ok(g)}
    bad = sorted(groups & PRIV_GROUPS)
    rec("FAIL" if bad else "PASS", "id:no_privileged_groups", ("groups: " + ", ".join(bad)) if bad else ", ".join(sorted(groups)) or "-")
    try:
        with open("/proc/self/status") as f:
            caps = {k: v.strip() for k, v in (line.split(":", 1) for line in f if line.startswith("Cap"))}
        eff = int(caps.get("CapEff", "0"), 16)
        rec("FAIL" if eff else "PASS", "id:no_capabilities", f"CapEff={caps.get('CapEff', '?')}")
    except OSError:
        rec("WARN", "id:no_capabilities", "/proc/self/status unreadable")


def _gid_ok(g: int) -> bool:
    import grp

    try:
        grp.getgrgid(g)
        return True
    except KeyError:
        return False


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", action="store_true", help="environment only (ExecStartPre)")
    ap.add_argument("--network-only", action="store_true")
    ap.add_argument("--production", action="store_true", help="the live service's checks (internet allowed, private networks shut)")
    ap.add_argument("--json")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    if a.production and a.env:
        check_production_env(dict(os.environ))
    elif a.production and a.network_only:
        check_production_network()
    elif a.env:
        check_env(dict(os.environ))
    elif a.network_only:
        check_network()
    elif a.production:
        try:
            with open(PROBES_FILE, encoding="utf-8") as f:
                probes = json.load(f)
        except (OSError, ValueError):
            probes = {}
            rec("FAIL", "probes", f"{PROBES_FILE} missing or unreadable (the installer writes it)")
        check_production_env(dict(os.environ))
        check_identity()
        check_files(probes)
        check_production_network()
    else:
        try:
            with open(PROBES_FILE, encoding="utf-8") as f:
                probes = json.load(f)
        except (OSError, ValueError):
            probes = {}
            rec("FAIL", "probes", f"{PROBES_FILE} missing or unreadable (the installer writes it)")
        check_env(dict(os.environ))
        check_identity()
        check_files(probes)
        check_network()
    failed = [r for r in RESULTS if r[0] == "FAIL"]
    if a.json:
        out = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "passed": not failed,
               "checks": {n: {"status": s, "detail": d} for s, n, d in RESULTS}}
        try:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=1)
        except OSError:
            pass
    if not a.quiet or failed:
        for s, n, d in RESULTS:
            print(f"  {s:5} {n:28} {d}")
    print(("PRODUCTION CHECK: " if a.production else "STANDBY CHECK: ") + ("PASS" if not failed else f"FAIL ({len(failed)})"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
