# Railway deploy guard and scheduler instance guard (2026-12-17)

## Never run a bare `railway up`

Deploy only with `scripts/deploy-production.sh` (docs/DEPLOY-PRODUCTION.md). Never type `railway up` yourself, in any folder.

**Why.** The Railway CLI deploys to whatever the *current folder* is linked to. In a folder that isn't linked, it offers to create a
new project. That is how two stray projects, both named `backend`, were made:

| Project | Created | What it ran | Status |
|---|---|---|---|
| `backend` b894e0b2-51ba-4eba-9062-e03d56a17228 | 2026-11-10 | full backend + the whole scheduler, empty SQLite, no tokens | **removed 2026-12-17** (owner, dashboard; API answers "Project not found") |
| `backend` 2d8d241f-56ba-4ad9-b0fa-aa04573e6d23 | 2026-11-19 | the same | **removed 2026-12-17** |

They polled the same news outlets as production every 5 minutes from Railway's IPs and cost about $21.5 a month together (≈ 47 % of
Railway usage), for weeks, unnoticed.

## Where Railway keeps the link (there is no link file in the repo)

The repo has **no** `.railway/` folder or `railway.json` link file. `backend/railpack.json` is build config only (start command). The
CLI keeps every link in the user's `~/.railway/config.json` under `projects`, keyed by the absolute folder path, with the project,
environment and service ids. A folder with no entry uses its **nearest linked parent folder**.

Read-only check of the folder you are in (ids only, never tokens):

```
python scripts/railway_api.py check-link D:/pc-wt/<worktree>/backend
```

Found on 2026-12-17: `D:\pc-wt\kiwi-hardening` (the worktree root, not `backend/`) is still linked to the deleted stray `2d8d241f`.
Every folder under it that has no link of its own (for example `frontend/`) resolves to that dead project. Every other `D:\pc-wt\*\backend`
link points at production. Fix (the owner's call, a local file only): run `railway unlink` in `D:\pc-wt\kiwi-hardening`, or delete that
one entry from `~/.railway/config.json`.

## What now refuses a wrong target

| Layer | Check |
|---|---|
| `scripts/deploy-production.sh` (api route, the default) | `railway_api.py check-target` before uploading: the live project must be named `pricechat`, the service `api`, the environment `production`, with the pinned ids |
| `scripts/railway_api.py up` | runs the same `check_target()` itself, so a direct `up` is guarded too; also refuses `RAILWAY_PROJECT_ID` / `RAILWAY_SERVICE_ID` / `RAILWAY_ENVIRONMENT_ID` in the shell that point elsewhere |
| `scripts/deploy-production.sh` (CLI route) | `railway_api.py check-link "$RAILWAY_LINKED_DIR"`: the folder's link (or its nearest parent's) must be production |
| GitHub Actions route | the `RAILWAY_TOKEN` secret is a *project* token for pricechat/production, so it cannot reach another project |
| The backend itself | `backend/app/scheduler/instance.py`: on Railway, background jobs run only on production's project/service/environment (below) |

## Scheduler instance guard (backend/app/scheduler/instance.py)

At startup the backend decides whether this process may run background jobs:

1. `SCHEDULER_NODE_ROLE` is set: it needs `SCHEDULER_NODE_TOKEN` whose sha256 is listed in `SCHEDULER_NODE_TOKEN_SHA256`. The roles are
   `platform` (the Railway API server's jobs) and `intel` (**reserved for the DGX Spark compute node, not implemented**: a process with
   this role runs no jobs).
2. On Railway (any `RAILWAY_PROJECT_ID` / `RAILWAY_SERVICE_ID` / `RAILWAY_ENVIRONMENT_ID`): runs only when the three ids are production's
   (allowlisted in code) or listed in `SCHEDULER_RAILWAY_ALLOW` (`project:service:environment`, comma list).
3. Otherwise (the owner's PC, the laptop with its own SQLite, tests): role `local`. Behaviour is unchanged, including
   `SCHEDULER_ONLY_JOBS` / `SCHEDULER_DISABLED_JOBS`.

**Production on the next deploy needs no new variable.** Railway sets the three ids itself, they match the allowlist, the role is
`platform`, and every job that runs today keeps running (minus the six retired ones, below).

A refused process logs **one** error line (`BACKGROUND JOBS REFUSED on this server: ...`), keeps the API up, and runs nothing: no
schedule, no own-lane loop (Telegram listener), no manual run from Admin, no watchdog, no job-row sync.

## One scheduler per database (backend/app/scheduler/lease.py)

Table `scheduler_leases` (migration 0154, additive): one row per role with the holder id (host:pid:deployment:random) and an expiry.
The running scheduler renews it every 15 s; the TTL is 60 s. A second scheduler on the same database (a doubled replica, a second
backend pointed at the same file) logs one warning and stays a **standby**: it runs no job and takes over by itself once the holder's
lease has lapsed. A graceful stop releases the lease, so a normal restart resumes at once; after a crash the next process waits at most
60 s. Emergency switch: `SCHEDULER_LEASE=false` (no lease).

Railway with a volume never runs two deployments of `api` at once (the volume mounts once), so in production the lease normally just
renews; it is the safety net if replicas are ever raised or the database moves to Postgres.

## Where to see it

Admin health (`GET /api/health`, owner only): check `scheduler_instance` with `state` (running | standby | refused | off), `role`,
`reason`, and `lease` (holder, held, other holder and its expiry). `job_backlog` reads `off` while on standby. The public uptime check
(`/api/health/public`) says `"scheduler": "standby"` on a standby (still 200).

## The Spark later (role `intel`)

When the Spark node is built: implement the role's job list in `instance.py` (`ROLES["intel"] = True`) and in `build_jobs`, drop those
jobs from `platform`, give the Spark `SCHEDULER_NODE_ROLE=intel` + its token, and the lease row `intel` keeps one Spark scheduler. The
Spark stays pull-only over the existing outbound worker protocol (no open port).

## Retired jobs (backend/app/scheduler/retired.py)

Six redundant jobs (infra audit class 4) are retired everywhere: still registered, rows and tables untouched, but never scheduled,
chained or run by hand, and shown as off in Admin. One line each; delete a line to bring a job back.

| Job | Why |
|---|---|
| `newsdesk.benchmark` | reads paused (licence); 288 runs a day for nothing |
| `newsdesk.pulse` | consolidated into the intelligence loop (investigations + evidence ladder) |
| `newsdesk.pulse_metrics` | skipped on every run (`PULSE_OWN_METRICS` off) |
| `newsdesk.x_conversion_report` | skipped on every run (`X_CONVERSION_REPORT=off`) |
| `newsdesk.metrics` | replaced by `newsdesk.x_history` (skipped on every run) |
| `newsdesk.trending_metrics` | replaced by `newsdesk.x_history` (skipped on every run) |

Their historical tables: docs/ops/table-drop-candidates.md (no table is dropped).
