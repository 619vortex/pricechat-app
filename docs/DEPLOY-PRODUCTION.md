# Deploying Price Chat

## The one way to deploy (since 2026-12-01)

From a worktree on the `production` branch, in Git Bash:

```
git checkout production && git merge --ff-only <tested release branch> && git push origin production
bash scripts/deploy-production.sh            # backend, then frontend
bash scripts/deploy-production.sh --frontend-only   # website only
```

That is all. No Railway token, no railway.exe (Windows Smart App Control blocks it on the owner's PC). The script:

1. **Refuses** unless you are on `production`, the tree is clean, HEAD is pushed, and HEAD contains `PROD_COMMIT` (the commit in
   production), so a deploy can never undo a fix.
2. **Preflight** (`python scripts/railway_api.py preflight`, read only): the Railway service settings a deploy depends on must be right:
   Custom Start Command empty (or exactly `backend/railpack.json`'s), no Pre-Deploy Command, no Custom Build Command, no Root Directory,
   health check `/api/health/live`. Anything else stops the deploy before anything is uploaded, with the setting named.
3. Notes the **last good deployment** (the rollback target) and prints it.
4. **Uploads** `backend/` of HEAD (`git archive`: tracked files only, the same as `railway up backend --path-as-root --service api`) with
   the Railway login already saved on the PC (`~/.railway/config.json`, refreshed automatically).
5. **Follows** the deployment to SUCCESS, then checks the logs for "Application startup complete" and "Database schema is up to date"
   (migrations run at startup, `app/db/migrate.py`), and that `https://api.pricechat.live/api/health/live` answers 200.
6. Only then deploys the **frontend** (Vercel project `pricechat`) and records `PROD_COMMIT`.

If step 5 fails, the website is not touched and `PROD_COMMIT` is not changed. When a new deployment never becomes healthy Railway keeps
serving the previous one; if production is broken anyway: `python scripts/railway_api.py rollback <rollback target>`.

### Never run a bare `railway up`

Not in any folder, not "just once". In a worktree that isn't linked to production, the CLI deploys to whatever that folder is linked
to, or creates a new project. Two stray `backend` projects (11-10 and 11-19, removed 2026-12-17) ran a full copy of the scheduler for
weeks that way. The script now checks the target (`railway_api.py check-target` / `check-link`), and the backend runs no background
job on any Railway service except production's. docs/ops/railway-deploy-guard.md.

### Never change these in the Railway dashboard

Service `api` › Settings › Deploy: **Custom Start Command** and **Pre-Deploy Command** stay empty (the start command lives in
`backend/railpack.json`, migrations run inside the app). On 2026-12-01 both were set to `github-actions-deploy` by mistake while
looking for the tokens page; every new deploy failed with "command not found" while the old one kept serving. Preflight now catches it.

### Useful commands

```
python scripts/railway_api.py preflight          # are the service settings right?
python scripts/railway_api.py deployments 5      # latest deployments and their status
python scripts/railway_api.py logs 300 error     # latest deployment's log lines containing "error"
python scripts/railway_api.py last-good          # the newest SUCCESS deployment
python scripts/railway_api.py rollback <id>      # Railway's own rollback to that deployment
```

`DEPLOY_BACKEND_VIA=actions` (GitHub Actions, needs the RAILWAY_TOKEN secret) and `DEPLOY_BACKEND_VIA=cli` (railway.exe) still work
but are not needed.

## Rules from 2026-11-30

Owner, 2026-11-30: "Consolidate production branches so future deployments cannot undo previous fixes."

- **Production is the `production` branch** on GitHub (619vortex/pricechat-app). It holds everything that is live: on 2026-11-30 the
  benchmark / AI editor line (646d872), the Invite Manager panel bundle, the Telegram + X financial-relevance fixes and the Vortex page.
- **Deploy only with `scripts/deploy-production.sh`**, from a worktree on `production`. It refuses a deploy that isn't pushed, isn't
  clean, or doesn't contain `PROD_COMMIT` (Railway variable: the commit it last deployed), so a deploy can never roll a fix back.
- **New work**: branch from `production`, test, merge back into `production`, push, deploy. Never `railway up` / `vercel --prod` from a
  feature branch or another worktree: that is how the 11-30 Vortex work would have undone the hippo fix.
- Rolling back on purpose: deploy an older commit by hand (owner's decision), then reset `PROD_COMMIT` to it.
- Switches (Railway variables): TERMINAL_TG_NEWS_RULES / TERMINAL_X_NEWS_RULES (financial relevance, live), TERMINAL_MARKET_FIRST (market lane,
  preview), TERMINAL_EDITOR (AI editor, shadow), ND_APPROVED_RETRACTIONS (owner-approved deletions through Corrections).
