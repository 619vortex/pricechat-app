#!/usr/bin/env bash
# Deploy Price Chat to production (owner, 2026-11-30: "consolidate production branches so future deployments cannot undo previous fixes").
#
# The one rule: production is the `production` branch on GitHub, and a deploy must CONTAIN everything deployed before it.
#   1. you are on `production`, the tree is clean, and HEAD is exactly origin/production (pushed, so it's on record);
#   2. Railway's PROD_COMMIT (the commit last deployed by this script) is an ancestor of HEAD - otherwise the deploy would undo a fix;
#   3. backend to Railway (service api), frontend to Vercel (project pricechat), then PROD_COMMIT is set to HEAD.
# New work: branch from production, merge back into production (never deploy a feature branch or another worktree directly).
#
# Usage (Git Bash, from the repo root of a worktree on `production`):
#   RAILWAY_LINKED_DIR=D:/pc-wt/market-first/backend scripts/deploy-production.sh [--backend-only|--frontend-only]
# RAILWAY_LINKED_DIR: any folder `railway link`ed to the pricechat project (railway up uploads the backend from this worktree).
set -euo pipefail

part="${1:-all}"
root="$(git rev-parse --show-toplevel)"
cd "$root"
linked="${RAILWAY_LINKED_DIR:-$root/backend}"
rw() { (cd "$linked" && npx @railway/cli "$@"); }
# DEPLOY_BACKEND_VIA=actions (2026-12-01: Windows Smart App Control blocks railway.exe on the owner's PC): the backend deploys from
# GitHub Actions (.github/workflows/deploy-backend.yml, triggered by a deploy-prod-* tag on this commit, with the same guards) and
# Railway is read through scripts/railway_api.py (the CLI's saved login). The frontend still deploys from here (npx vercel).
# DEPLOY_BACKEND_VIA=api (the default since 2026-12-01): no railway.exe, no token: scripts/railway_api.py checks the service settings
# (preflight), notes the last good deployment (the rollback target), uploads backend/ of HEAD, follows the deployment to SUCCESS, checks
# startup + migrations + health, and only then deploys the frontend and records PROD_COMMIT. docs/DEPLOY-PRODUCTION.md.
via="${DEPLOY_BACKEND_VIA:-api}"
getvar() { if [ "$via" = actions ] || [ "$via" = api ]; then python "$root/scripts/railway_api.py" get "$1"; else rw variables --kv 2>/dev/null | sed -n "s/^$1=//p"; fi; }

branch="$(git rev-parse --abbrev-ref HEAD)"
[ "$branch" = "production" ] || { echo "Refused: on '$branch'. Deploy only from the production branch." >&2; exit 1; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "Refused: uncommitted changes." >&2; exit 1; }
git fetch -q origin production
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/production)" ] || { echo "Refused: HEAD isn't origin/production. Push (or pull) first." >&2; exit 1; }

prev="$(getvar PROD_COMMIT | tr -d '\r')"
if [ -n "$prev" ]; then
  git cat-file -e "$prev^{commit}" 2>/dev/null || { echo "Refused: PROD_COMMIT $prev isn't in this repository. Fetch it first." >&2; exit 1; }
  git merge-base --is-ancestor "$prev" HEAD || { echo "Refused: HEAD doesn't contain $prev, the commit in production. This deploy would undo it." >&2; exit 1; }
fi
head="$(git rev-parse HEAD)"
echo "Deploying $(git log --oneline -1) (production had ${prev:-nothing recorded})"

if [ "$via" = api ]; then
  python "$root/scripts/railway_api.py" preflight || { echo "Refused: fix the Railway service settings above first (nothing was deployed)." >&2; exit 1; }
fi
# 2026-12-17: the target must be production (pricechat / api / production). Two stray "backend" projects ran the whole scheduler for weeks
# after CLI uploads from unlinked worktrees. api: the live target is checked (railway_api.py up checks it again); cli: the folder's link.
if [ "$part" != "--frontend-only" ]; then
  if [ "$via" = api ]; then
    python "$root/scripts/railway_api.py" check-target || { echo "Refused: the deploy target is not production (nothing was deployed)." >&2; exit 1; }
  elif [ "$via" != actions ]; then  # the CLI route
    python "$root/scripts/railway_api.py" check-link "$linked" || { echo "Refused: $linked is not linked to production (nothing was deployed)." >&2; exit 1; }
  fi
fi
if [ "$part" != "--frontend-only" ]; then
  if [ "$via" = api ]; then
    good="$(python "$root/scripts/railway_api.py" last-good | tr -d '\r')"
    echo "Rollback target (last good deployment): ${good:-none}"
    dep="$(python "$root/scripts/railway_api.py" up "$head" | tr -d '\r')"
    echo "Backend: Railway deployment $dep (uploaded backend/ of $head)"
    migr=""  # the release adds migrations: the migration check must show in the logs
    if [ -n "$prev" ] && [ -n "$(git diff --name-only --diff-filter=A "$prev" HEAD -- backend/migrations/versions)" ]; then migr="--migrations"; fi
    python "$root/scripts/railway_api.py" wait "$dep" $migr || {
      echo "Backend deploy NOT healthy. The previous deployment keeps serving if this one never became active." >&2
      echo "If production is broken: python scripts/railway_api.py rollback $good" >&2
      exit 1; }
    python "$root/scripts/railway_api.py" set "PROD_COMMIT=$head" --skip-deploys >/dev/null
    echo "Backend healthy. PROD_COMMIT=$head (rollback target was $good)"
  elif [ "$via" = actions ]; then
    tag="deploy-prod-$(git rev-parse --short HEAD)-$(date -u +%Y%m%d%H%M%S)"
    git tag "$tag" && git push -q origin "$tag"
    echo "Backend: GitHub Actions run for $tag"
    run=""
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      sleep 6
      run="$(gh run list --workflow deploy-backend.yml --limit 10 --json databaseId,headBranch --jq ".[] | select(.headBranch==\"$tag\") | .databaseId" | head -1)"
      [ -n "$run" ] && break
    done
    [ -n "$run" ] || { echo "No Actions run found for $tag" >&2; exit 1; }
    gh run watch "$run" --exit-status >/dev/null || { echo "Backend deploy failed: gh run view $run --log-failed" >&2; exit 1; }
    echo "Backend deployed (Actions run $run)"
  else
    rw up "$root/backend" --path-as-root --service api --ci
  fi
fi
if [ "$part" != "--backend-only" ]; then
  [ -f frontend/.vercel/project.json ] || { echo "frontend/.vercel/project.json missing: copy it from a linked worktree." >&2; exit 1; }
  (cd frontend && MSYS_NO_PATHCONV=1 npx vercel --prod --yes)
fi
if [ "$via" = actions ] || [ "$via" = api ]; then  # after a backend deploy it is set already
  [ "$part" = "--frontend-only" ] && python "$root/scripts/railway_api.py" set "PROD_COMMIT=$head" --skip-deploys >/dev/null
else
  rw variables --set "PROD_COMMIT=$head" --skip-deploys >/dev/null
fi
echo "Done. PROD_COMMIT=$head"
