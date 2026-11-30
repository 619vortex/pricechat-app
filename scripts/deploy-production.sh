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

branch="$(git rev-parse --abbrev-ref HEAD)"
[ "$branch" = "production" ] || { echo "Refused: on '$branch'. Deploy only from the production branch." >&2; exit 1; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "Refused: uncommitted changes." >&2; exit 1; }
git fetch -q origin production
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/production)" ] || { echo "Refused: HEAD isn't origin/production. Push (or pull) first." >&2; exit 1; }

prev="$(rw variables --kv 2>/dev/null | sed -n 's/^PROD_COMMIT=//p' | tr -d '\r')"
if [ -n "$prev" ]; then
  git cat-file -e "$prev^{commit}" 2>/dev/null || { echo "Refused: PROD_COMMIT $prev isn't in this repository. Fetch it first." >&2; exit 1; }
  git merge-base --is-ancestor "$prev" HEAD || { echo "Refused: HEAD doesn't contain $prev, the commit in production. This deploy would undo it." >&2; exit 1; }
fi
head="$(git rev-parse HEAD)"
echo "Deploying $(git log --oneline -1) (production had ${prev:-nothing recorded})"

if [ "$part" != "--frontend-only" ]; then
  rw up "$root/backend" --path-as-root --service api --ci
fi
if [ "$part" != "--backend-only" ]; then
  [ -f frontend/.vercel/project.json ] || { echo "frontend/.vercel/project.json missing: copy it from a linked worktree." >&2; exit 1; }
  (cd frontend && MSYS_NO_PATHCONV=1 npx vercel --prod --yes)
fi
rw variables --set "PROD_COMMIT=$head" --skip-deploys >/dev/null
echo "Done. PROD_COMMIT=$head"
