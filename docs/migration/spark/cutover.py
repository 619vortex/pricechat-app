"""Price Chat: switch production from Railway to the Spark, and back (2026-12-29, owner: "transfer all the shit to the spark").

Run as the owner's login (the Railway CLI session, the Railway SSH key, the Cloudflare key in ~/.config/pricechat-migration):

    python3 docs/migration/spark/cutover.py check       preflight only, changes nothing
    python3 docs/migration/spark/cutover.py go          the switch (each step prints; stops at the first failure)
    python3 docs/migration/spark/cutover.py rollback    Railway back on, api.pricechat.live back to Railway, the Spark muted

go, in order (one Telegram poller at every moment: Railway is stopped before the Spark goes live):
  1. preflight: Cloudflare zone active; tunnel connected; the Spark (muted) healthy; Railway's latest deployment SUCCESS.
  2. copy Railway's database with SQLite's online backup API inside the container, gzip it over SSH to the Spark (sha256 noted).
  3. stop Railway's deployment (deploymentStop): from here the bot, jobs and API are off on Railway. Writes in the minutes between
     2 and 3 are not copied; Telegram updates are not lost (the copied offset makes the Spark fetch them again, Telegram keeps 24 h).
  4. install the Spark LIVE: that copy, Railway's environment, the secrets store (install_api_standby.sh --production --live).
  5. point api.pricechat.live at the tunnel (Cloudflare, proxied).
  6. verify through the public address.

Nothing secret is printed. Railway's service, volume and variables are kept, untouched, for rollback.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

CFG = Path.home() / ".config" / "pricechat-migration"
ZONE = "pricechat.live"
HOST = "api.pricechat.live"
TUNNEL = "819be631-66d0-4f2d-8d87-aead9fa6eb2e"
RAILWAY_TARGET = "vu62fmzs.up.railway.app"
SSH_CONF = CFG / "railway-ssh.conf"
INSTALLER = HERE / "install_api_standby.sh"
UA = "research-client/1.0"


def say(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def fail(msg: str) -> None:
    say("STOP: " + msg)
    sys.exit(1)


# ---------------------------------------------------------------- Cloudflare
def cf_token() -> str:
    for line in (CFG / "dns-keys.txt").read_text().splitlines():
        if line.startswith("CLOUDFLARE="):
            return line.split("=", 1)[1].strip()
    fail("no Cloudflare key in ~/.config/pricechat-migration/dns-keys.txt")
    return ""


def cf(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request("https://api.cloudflare.com/client/v4" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + cf_token(), "Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return json.load(e)


def zone() -> dict:
    return cf("GET", f"/zones?name={ZONE}")["result"][0]


def api_records(zid: str) -> list[dict]:
    return [r for r in cf("GET", f"/zones/{zid}/dns_records?name={HOST}")["result"] if r["type"] in ("CNAME", "A", "AAAA")]


def point_api(zid: str, target: str, proxied: bool) -> None:
    for r in api_records(zid):
        cf("DELETE", f"/zones/{zid}/dns_records/{r['id']}")
    d = cf("POST", f"/zones/{zid}/dns_records", {"type": "CNAME", "name": "api", "content": target, "proxied": proxied, "ttl": 1 if proxied else 300})
    if not d.get("success"):
        fail("Cloudflare refused the api record: %s" % [e.get("message") for e in d.get("errors", [])])
    say(f"api.pricechat.live -> {target} ({'proxied' if proxied else 'DNS only'})")


# ---------------------------------------------------------------- checks
def http(url: str, timeout: int = 15) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
            return r.status, r.read(400).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # noqa: BLE001
        return 0, type(e).__name__


def tunnel_connected() -> bool:
    out = subprocess.run(["cloudflared", "tunnel", "info", TUNNEL], capture_output=True, text=True, timeout=60).stdout
    return "CONNECTOR ID" in out and "linux_" in out


def preflight(require_railway: bool = True) -> dict:
    import railway_api as R

    z = zone()
    say(f"Cloudflare zone {ZONE}: {z['status']}")
    if z["status"] != "active":
        fail("the zone is not active yet (the nameservers at GoDaddy have not reached the .live registry)")
    if not tunnel_connected():
        fail("the tunnel pricechat-api has no connector (systemctl status pricechat-api-tunnel)")
    say("tunnel connected")
    code, body = http("http://127.0.0.1:8711/api/health/live")
    if code != 200 or '"ok"' not in body:
        fail(f"the Spark API is not healthy on 127.0.0.1:8711 ({code})")
    say("the Spark API is healthy")
    dep = R.deployments(1)[0]
    say(f"Railway latest deployment {dep['id'][:8]}: {dep['status']}")
    if require_railway and dep["status"] != "SUCCESS":
        fail("Railway's latest deployment is not SUCCESS")
    return {"zone": z["id"], "railway_deployment": dep["id"]}


# ---------------------------------------------------------------- steps
def copy_database() -> tuple[Path, str]:
    out = CFG / time.strftime("railway-%Y%m%d-%H%M%S.db.gz")
    remote = ("set -e; python3 -c \"import sqlite3; s=sqlite3.connect('/data/price_chat.db'); d=sqlite3.connect('/tmp/cutover.db'); "
              "s.backup(d); d.execute('PRAGMA quick_check'); d.close(); s.close()\" && gzip -1 -c /tmp/cutover.db; rm -f /tmp/cutover.db")
    say("copying Railway's database (online backup in the container, gzip over SSH)...")
    t0 = time.time()
    with open(out, "wb") as f:
        os.chmod(out, 0o600)
        r = subprocess.run(["ssh", "-F", str(SSH_CONF), "-o", "BatchMode=yes", "-o", f"UserKnownHostsFile={Path.home() / '.ssh/known_hosts_railway'}",
                            "pc-api", remote], stdout=f, stderr=subprocess.PIPE, timeout=3600)
    if r.returncode != 0 or out.stat().st_size < 100_000_000:
        fail(f"the copy failed ({r.returncode}, {out.stat().st_size} bytes): {r.stderr.decode()[-300:]}")
    h = hashlib.sha256(out.read_bytes()).hexdigest()
    say(f"copied {out.stat().st_size / 1e6:,.0f} MB in {time.time() - t0:,.0f} s, sha256 {h[:16]}...")
    return out, h


def stop_railway(dep: str) -> None:
    import railway_api as R

    R.gql("mutation($id:String!){deploymentStop(id:$id)}", {"id": dep})
    for _ in range(30):
        time.sleep(4)
        st = next((d["status"] for d in R.deployments(5) if d["id"] == dep), "?")
        if st in ("REMOVED", "SLEEPING", "CRASHED") or st != "SUCCESS":
            say(f"Railway deployment {dep[:8]}: {st} (stopped)")
            return
    fail("Railway did not stop within 2 minutes: run rollback to be safe")


def install_spark(live: bool, db: Path | None = None, sha: str | None = None) -> None:
    cmd = ["sudo", "-n", "bash", str(INSTALLER), "--production"]
    if live:
        cmd += ["--live", "--secrets", str(CFG / "secrets.json")]
    if db:
        cmd += ["--db", str(db), "--sha256", sha]
    say("installing the Spark " + ("LIVE" if live else "muted") + " (this takes a few minutes)...")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    tail = [l for l in r.stdout.splitlines() if l.startswith(("FAIL", "RESULT", "INFO  rows", "PASS  live", "PASS  secrets"))]
    for l in tail:
        say("  " + l)
    if r.returncode != 0:
        fail("the Spark install failed: see the lines above")


def verify_public() -> None:
    for i in range(40):
        code, body = http(f"https://{HOST}/api/health/live")
        if code == 200 and '"ok"' in body:
            say(f"https://{HOST}/api/health/live answers through Cloudflare: {body.strip()[:80]}")
            return
        time.sleep(15)
    fail(f"https://{HOST} does not answer yet (DNS caches can take minutes): check again, or roll back")


def go() -> None:
    p = preflight()
    db, sha = copy_database()
    stop_railway(p["railway_deployment"])
    install_spark(True, db, sha)
    point_api(p["zone"], f"{TUNNEL}.cfargotunnel.com", True)
    verify_public()
    say("DONE: Price Chat runs on the Spark. Railway is stopped, kept as it was for rollback.")


def rollback() -> None:
    import railway_api as R

    z = zone()
    point_api(z["id"], RAILWAY_TARGET, False)
    install_spark(False)  # the Spark muted again first: never two pollers
    dep = R.last_good() or R.deployments(1)[0]
    R.gql("mutation($id:String!){deploymentRedeploy(id:$id){id}}", {"id": dep["id"]})
    say(f"Railway redeploy of {dep['id'][:8]} requested: it is the live service again in a few minutes")


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "check"
    if cmd == "check":
        preflight()
        say("preflight PASS")
    elif cmd == "go":
        go()
    elif cmd == "rollback":
        rollback()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
