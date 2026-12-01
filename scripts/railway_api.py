"""Railway without the Railway CLI (owner, 2026-12-01: Windows Smart App Control blocks railway.exe on the owner's PC).

Uses the login the CLI already saved (~/.railway/config.json), refreshing it the same way the CLI does (OAuth refresh token, public
client id) and saving the new tokens back so the CLI keeps working once it runs again. Read-mostly; never prints a secret value
unless asked for one named variable.

  python scripts/railway_api.py get PROD_COMMIT          one variable's value (service api, production)
  python scripts/railway_api.py names                    variable names only
  python scripts/railway_api.py set KEY=VALUE            set one variable (triggers a redeploy unless --skip-deploys)
  python scripts/railway_api.py deployments [n]          the latest deployments: id, status, created
  python scripts/railway_api.py logs [n] [filter]        the latest deployment's log lines (optionally containing `filter`)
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
    elif cmd == "logs":
        print("\n".join(logs(int(argv[1]) if len(argv) > 1 else 500, argv[2] if len(argv) > 2 else "")))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
