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
  python scripts/railway_api.py check-target             read only: PROJECT/SERVICE/ENVIRONMENT are pricechat/api/production (exit 1 if not)
  python scripts/railway_api.py check-link [dir]         read only: the Railway CLI link that applies to dir (default: cwd) is production

2026-12-17 incident: two stray Railway projects, both named "backend" (b894e0b2 from 11-10, 2d8d241f from 11-19), each ran a full copy
of the backend and its whole scheduler for weeks (~$21.5 a month), because a bare CLI upload ran in a worktree that wasn't linked to
production (the CLI then deploys to whatever that folder is linked to, or offers to create a project). Both were deleted on 2026-12-17.
Now `up` refuses unless the target answers as project "pricechat" / service "api" / environment "production" with the ids below, and
deploy-production.sh's CLI route runs `check-link` first. The backend itself also refuses to run jobs on any other Railway service
(backend/app/scheduler/instance.py). docs/ops/railway-deploy-guard.md.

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


# --- deploy target guard (2026-12-17) ------------------------------------------------------------------------------------------------

PRODUCTION_NAMES = {"project": "pricechat", "service": "api", "environment": "production"}
PRODUCTION_IDS = {"project": "c2a48c3b-60de-4eec-80a3-1e7cf5ff3e26", "service": "31aa4104-6d97-471f-b6cf-d7ab27633767",
                  "environment": "7c06bad6-768e-4625-9a69-7251e6225a89"}  # pinned separately from PROJECT/SERVICE/ENVIRONMENT on purpose
KNOWN_STRAYS = {"b894e0b2-51ba-4eba-9062-e03d56a17228": "stray 'backend' (11-10, deleted 12-17)",
                "2d8d241f-56ba-4ad9-b0fa-aa04573e6d23": "stray 'backend' (11-19, deleted 12-17)"}


def ids_problems(project: str = PROJECT, service: str = SERVICE, environment: str = ENVIRONMENT) -> list[str]:
    """The ids this script would deploy to must be production's (catches an edited constant or a copied script)."""
    got = {"project": project, "service": service, "environment": environment}
    out = [f"{k} id is {v!r}, production's is {PRODUCTION_IDS[k]!r}" for k, v in got.items() if v != PRODUCTION_IDS[k]]
    out += [f"{v} is a known stray project: {KNOWN_STRAYS[v]}" for v in got.values() if v in KNOWN_STRAYS]
    return out


def env_problems(env: dict | None = None) -> list[str]:
    """Railway variables in THIS shell that point somewhere else (the CLI honours RAILWAY_PROJECT_ID / RAILWAY_SERVICE_ID ...)."""
    env = os.environ if env is None else env
    keys = {"RAILWAY_PROJECT_ID": "project", "RAILWAY_SERVICE_ID": "service", "RAILWAY_ENVIRONMENT_ID": "environment"}
    return [f"{k}={env[k]} in this shell is not production's {PRODUCTION_IDS[w]}" for k, w in keys.items()
            if env.get(k, "").strip() and env[k].strip() != PRODUCTION_IDS[w]]


def target_info() -> dict:
    """Read only: what PROJECT is, and its services and environments (names and ids)."""
    q = ("query($p:String!){project(id:$p){id name services{edges{node{id name}}} environments{edges{node{id name}}}}}")
    pr = gql(q, {"p": PROJECT})["project"]
    return {"project": {"id": pr["id"], "name": pr["name"]},
            "services": [e["node"] for e in pr["services"]["edges"]], "environments": [e["node"] for e in pr["environments"]["edges"]]}


def target_problems(info: dict, project: str = PROJECT, service: str = SERVICE, environment: str = ENVIRONMENT) -> list[str]:
    """[] when the live target is pricechat / api / production with the pinned ids."""
    out = ids_problems(project, service, environment)
    pr = info.get("project") or {}
    if pr.get("id") != project or pr.get("name") != PRODUCTION_NAMES["project"]:
        out.append(f"project {pr.get('id')!r} is named {pr.get('name')!r}; expected {PRODUCTION_NAMES['project']!r}")
    svc = next((x for x in info.get("services") or [] if x.get("id") == service), None)
    if svc is None or svc.get("name") != PRODUCTION_NAMES["service"]:
        out.append(f"service {service} is {svc.get('name') if svc else 'not in this project'!r}; expected {PRODUCTION_NAMES['service']!r}")
    env = next((x for x in info.get("environments") or [] if x.get("id") == environment), None)
    if env is None or env.get("name") != PRODUCTION_NAMES["environment"]:
        out.append(f"environment {environment} is {env.get('name') if env else 'not in this project'!r}; expected 'production'")
    return out


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path.replace("\\", "/"))).rstrip("\\/")


def link_for(path: str, projects: dict) -> tuple[str, dict] | None:
    """The Railway CLI link that applies to `path`: the folder's own, else its nearest linked parent (as the CLI resolves it)."""
    links = {_norm(k): (k, v) for k, v in (projects or {}).items()}
    cur = _norm(os.path.abspath(path))
    while True:
        if cur in links:
            return links[cur]
        parent = _norm(os.path.dirname(cur))
        if parent == cur or not parent:
            return None
        cur = parent


def link_problems(path: str, config: dict | None = None) -> list[str]:
    """[] when a CLI upload from `path` would go to production (reads ~/.railway/config.json's "projects": ids only, no tokens)."""
    if config is None:
        config = json.load(open(CONFIG, encoding="utf-8"))
    hit = link_for(path, config.get("projects") or {})
    if hit is None:
        return [f"{path} is not linked to any Railway project: a bare CLI upload here would offer to create a NEW project (that is "
                "how the 11-10 and 11-19 strays were made). Use scripts/deploy-production.sh"]
    where, link = hit
    out = ids_problems(link.get("project", ""), link.get("service") or "", link.get("environment", ""))
    return [f"the link at {where} ({link.get('name')!r}): {p}" for p in out]


def check_target() -> None:
    problems = env_problems() + target_problems(target_info())
    if problems:
        raise SystemExit("Refused (deploy target is not production):\n" + "\n".join(problems))


def up(commit: str) -> str:
    """Upload backend/ at `commit` as the build context (only tracked files: git archive), the API equivalent of the CLI upload with
    --path-as-root. Refuses unless the target is production (check_target, read only) - 2026-12-17."""
    import subprocess

    check_target()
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
    elif cmd == "check-target":
        check_target()
        print("target ok: pricechat / api / production")
    elif cmd == "check-link":
        problems = env_problems() + link_problems(argv[1] if len(argv) > 1 else os.getcwd())
        print("\n".join(problems) if problems else "link ok: production (pricechat / api / production)")
        raise SystemExit(1 if problems else 0)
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
