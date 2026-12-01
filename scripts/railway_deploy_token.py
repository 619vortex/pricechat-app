"""One-time setup, run by the OWNER (2026-12-02): give GitHub Actions a Railway project token so backend deploys work while Windows
Smart App Control blocks railway.exe here (.github/workflows/deploy-backend.yml reads the secret RAILWAY_TOKEN).

  python scripts/railway_deploy_token.py

Creates a Railway PROJECT token for the pricechat project's production environment (named github-actions-deploy) with the Railway
login the CLI saved on this PC (scripts/railway_api.py), and stores it straight into the repository secret with `gh secret set`.
The token is never printed or written to disk. Revoke it any time in Railway › Project Settings › Tokens."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import railway_api  # noqa: E402

REPO = "619vortex/pricechat-app"


def main() -> int:
    out = railway_api.gql("mutation($i:ProjectTokenCreateInput!){projectTokenCreate(input:$i)}",
                          {"i": {"projectId": railway_api.PROJECT, "environmentId": railway_api.ENVIRONMENT, "name": "github-actions-deploy"}})
    token = (out.get("data") or {}).get("projectTokenCreate")
    if not token:
        print("Railway didn't create a token:", str(out.get("errors"))[:300])
        return 1
    p = subprocess.run(["gh", "secret", "set", "RAILWAY_TOKEN", "--repo", REPO], input=token, text=True, capture_output=True)
    if p.returncode:
        print("gh couldn't save the secret:", p.stderr.strip()[:300])
        return 1
    print(f"Done: RAILWAY_TOKEN is set on {REPO}. Backend deploys can run from GitHub Actions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
