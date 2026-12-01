"""Railway without the Railway CLI (owner, 2026-12-01: Windows Smart App Control blocks railway.exe on the owner's PC).

Uses the login the CLI already saved (~/.railway/config.json), refreshing it the same way the CLI does (OAuth refresh token, public
client id) and saving the new tokens back so the CLI keeps working once it runs again. Read-mostly; never prints a secret value
unless asked for one named variable.

  python scripts/railway_api.py get PROD_COMMIT          one variable's value (service api, production)
  python scripts/railway_api.py names                    variable names only
  python scripts/railway_api.py set KEY=VALUE            set one variable (triggers a redeploy unless --skip-deploys)
  python scripts/railway_api.py deployments [n]          the latest deployments: id, status, created
  python scripts/railway_api.py logs [n] [filter]        the latest deployment's log lines (optionally containing `filter`)
  python scripts/railway_api.py preflight                the service settings a deploy depends on, checked (exit 1 if wrong)
  python scripts/railway_api.py last-good                the newest SUCCESS deployment (the rollback target)
  python scripts/railway_api.py up <commit>              upload backend/ of <commit> (git archive) = `railway up backend --path-as-root`
  python scripts/railway_api.py wait <id> [--migrations] follow it until SUCCESS / FAILED, then check startup, migrations and health
  python scripts/railway_api.py rollback <deployment id> redeploy an earlier deployment (Railway's own rollback)

2026-12-01 incident: the service's Custom Start Command and Pre-Deploy Command had been set to "github-actions-deploy" in the Railway
dashboard, so every new deploy failed ("command not found") while the old one kept serving. `preflight` refuses a deploy when the start
command isn't the one in backend/railpack.json (or empty = railpack's), a pre-deploy command is set, or the root directory / health check
changed. It reads only; fixing a setting is a deliberate, separate step.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request

PROJECT = "c2a48c3b-60de-4eec-80a3-1e7cf5ff3e26"
ENVIRONMENT = "7c06bad6-768e-4625-9a69-7251e6225a89"
SERVICE = "31aa4104-6d97-471f-b6cf-d7ab27633767"  # api
CLIENT_ID = "rlwy_oaci_onEklvmksh1hRUiCo7E2zX12"  # the Railway CLI's public OAuth client (no secret)
API = "https://backboard.railway.com/graphql/v2"
CONFIG = os.path.expanduser("~/.railway/config.json")


def token() -> str:
    d = json.load(open(CONFIG, encoding="utf-8"))
    u = d["user"]
    if int(u.get("tokenExpiresAt") or 0) - 120 < time.time():
        body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": u["refreshToken"], "client_id": CLIENT_ID}).encode()
        req = urllib.request.Request("https://backboard.railway.com/oauth/token", data=body,
                                     headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "pricechat-ops"})
        out = json.load(urllib.request.urlopen(req, timeout=30))
        u["accessToken"] = out["access_token"]
        u["refreshToken"] = out.get("refresh_token") or u["refreshToken"]
        u["tokenExpiresAt"] = int(time.time()) + int(out.get("expires_in") or 3600)
        json.dump(d, open(CONFIG, "w", encoding="utf-8"), indent=2)
    return u["accessToken"]


def gql(query: str, variables: dict | None = None) -> dict:
    req = urllib.request.Request(API, data=json.dumps({"query": query, "variables": variables or {}}).encode(),
                                 headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json", "User-Agent": "pricechat-ops"})
    out = json.load(urllib.request.urlopen(req, timeout=60))
    if out.get("errors"):
        raise SystemExit("Railway: " + "; ".join(e.get("message", "?") for e in out["errors"]))
    return out["data"]


def variables() -> dict[str, str]:
    q = "query($p:String!,$e:String!,$s:String!){variables(projectId:$p,environmentId:$e,serviceId:$s)}"
    return gql(q, {"p": PROJECT, "e": ENVIRONMENT, "s": SERVICE})["variables"]


def deployments(n: int = 5) -> list[dict]:
    q = ("query($p:String!,$e:String!,$s:String!,$n:Int!){deployments(first:$n,input:{projectId:$p,environmentId:$e,serviceId:$s})"
         "{edges{node{id status createdAt meta}}}}")
    return [e["node"] for e in gql(q, {"p": PROJECT, "e": ENVIRONMENT, "s": SERVICE, "n": n})["deployments"]["edges"]]


def logs(n: int = 500, contains: str = "") -> list[str]:
    dep = deployments(1)[0]["id"]
    q = "query($d:String!,$n:Int!,$f:String){deploymentLogs(deploymentId:$d,limit:$n,filter:$f){timestamp message severity}}"
    rows = gql(q, {"d": dep, "n": n, "f": contains or None})["deploymentLogs"]
    return [f"{r['timestamp'][:19]} {r['message']}" for r in rows]


# --- deploying without railway.exe (2026-12-01) ----------------------------------------------------------------------------------------

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEALTH = "https://api.pricechat.live/api/health/live"
EXPECTED = {"preDeployCommand": (None, []), "rootDirectory": (None, ""), "healthcheckPath": ("/api/health/live",)}


def service_settings() -> dict:
    q = "query($s:String!,$e:String!){serviceInstance(serviceId:$s,environmentId:$e){startCommand preDeployCommand rootDirectory buildCommand healthcheckPath}}"
    return gql(q, {"s": SERVICE, "e": ENVIRONMENT})["serviceInstance"]


def railpack_start() -> str:
    return json.load(open(os.path.join(REPO, "backend", "railpack.json"), encoding="utf-8"))["deploy"]["startCommand"]


def preflight() -> list[str]:
    """Problems that would break a deploy, in plain words ([] = fine)."""
    cur, out = service_settings(), []
    start = cur.get("startCommand")
    if start not in (None, "", railpack_start()):
        out.append(f"Custom Start Command is {start!r}; it must be empty (or exactly backend/railpack.json's command)")
    for k, ok in EXPECTED.items():
        if cur.get(k) not in ok:
            out.append(f"{k} is {cur.get(k)!r}; expected {ok[0]!r}")
    if cur.get("buildCommand"):
        out.append(f"Custom Build Command is {cur['buildCommand']!r}; railpack builds from requirements.txt, it must be empty")
    return out


def last_good() -> dict | None:
    return next((d for d in deployments(20) if d["status"] == "SUCCESS"), None)


def up(commit: str) -> str:
    """Upload backend/ at `commit` as the build context (only tracked files: git archive), as `railway up backend --path-as-root`."""
    import subprocess

    tar = subprocess.run(["git", "-C", REPO, "archive", "--format=tar.gz", f"{commit}:backend"], capture_output=True, check=True).stdout
    url = f"https://backboard.railway.com/project/{PROJECT}/environment/{ENVIRONMENT}/up?serviceId={SERVICE}"
    req = urllib.request.Request(url, data=tar, method="POST", headers={"Authorization": "Bearer " + token(), "Content-Type": "multipart/form-data",
                                                                       "User-Agent": "pricechat-ops"})
    return json.load(urllib.request.urlopen(req, timeout=600))["deploymentId"]


def _found(dep: str, text: str) -> list[str]:
    q = "query($d:String!,$f:String){deploymentLogs(deploymentId:$d,limit:50,filter:$f){message}}"
    return [r["message"] for r in gql(q, {"d": dep, "f": text})["deploymentLogs"]]


def wait(dep: str, timeout_s: int = 1500, migrations: bool = False) -> tuple[bool, str]:
    """(ok, why): the deployment reached SUCCESS, the app logged "Application startup complete" with no traceback, the migration check
    ran when this release adds migrations (the app logs "Database schema is up to date" only after an upgrade), and health answers 200.
    Logs are searched with Railway's filter, not read from a window of the latest lines (startup is busy: 400 lines last ~30 s)."""
    start = time.time()
    status = "?"
    while time.time() - start < timeout_s:
        status = next((d["status"] for d in deployments(10) if d["id"] == dep), "?")
        if status in ("SUCCESS", "FAILED", "CRASHED", "REMOVED", "SKIPPED"):
            break
        time.sleep(15)
    if status != "SUCCESS":
        q = "query($d:String!){deploymentLogs(deploymentId:$d,limit:40){message}}"
        tail = [r["message"] for r in gql(q, {"d": dep})["deploymentLogs"]][-8:]
        return False, f"deployment {dep} ended {status}; last log lines: {tail}"
    if not _found(dep, "Application startup complete"):
        return False, "no 'Application startup complete' in the logs"
    if _found(dep, "Traceback"):
        return False, "a Traceback in the startup logs: python scripts/railway_api.py logs 400 Traceback"
    if migrations and not _found(dep, "Database schema is up to date"):
        return False, "this release adds migrations but the logs have no 'Database schema is up to date'"
    try:
        code = urllib.request.urlopen(urllib.request.Request(HEALTH, headers={"User-Agent": "pricechat-ops"}), timeout=20).status
    except Exception as e:  # noqa: BLE001
        return False, f"health check failed: {e}"
    return (code == 200), f"health {code}" + (", migrations applied" if migrations else ", no new migrations")


def rollback(dep: str) -> None:
    gql("mutation($id:String!){deploymentRollback(id:$id)}", {"id": dep})


def main(argv: list[str]) -> None:
    cmd = argv[0] if argv else "names"
    if cmd == "get":
        print(variables().get(argv[1], ""))
    elif cmd == "names":
        print("\n".join(sorted(variables())))
    elif cmd == "set":
        k, _, v = argv[1].partition("=")
        q = "mutation($i:VariableUpsertInput!){variableUpsert(input:$i)}"
        gql(q, {"i": {"projectId": PROJECT, "environmentId": ENVIRONMENT, "serviceId": SERVICE, "name": k, "value": v,
                      "skipDeploys": "--skip-deploys" in argv}})
        print(f"set {k}")
    elif cmd == "deployments":
        for d in deployments(int(argv[1]) if len(argv) > 1 else 5):
            print(d["id"], d["status"], d["createdAt"])
    elif cmd == "preflight":
        problems = preflight()
        print("\n".join(problems) if problems else "preflight ok: start command, pre-deploy, root directory, build command, health check")
        raise SystemExit(1 if problems else 0)
    elif cmd == "last-good":
        d = last_good()
        print(d["id"] if d else "")
    elif cmd == "up":
        print(up(argv[1]))
    elif cmd == "wait":
        ok, why = wait(argv[1], migrations="--migrations" in argv)
        print(("ok: " if ok else "FAILED: ") + why)
        raise SystemExit(0 if ok else 1)
    elif cmd == "rollback":
        rollback(argv[1])
        print(f"rollback to {argv[1]} requested")
    elif cmd == "logs":
        print("\n".join(logs(int(argv[1]) if len(argv) > 1 else 500, argv[2] if len(argv) > 2 else "")))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
