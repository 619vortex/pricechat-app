# Price Chat on the DGX Spark: the migration plan (2026-12-18)

**Railway stays the live, authoritative service throughout.** Nothing here switches it off, changes its variables or deploys to it.
Each stage below has hard gates, acceptance tests, a rollback and the owner's decisions. A stage starts only when the one before it
has passed and the owner has said so.

**Sources:** the measured audit and the plan of 2026-12-17 (`newsaudit/infra/current.md`, `target.md`, `plan.md`), the Spark design
(`newsaudit/design/spark.md`), the publisher review (`newsaudit/plan2/lease_review.md`) and the shared-resource design
(`newsaudit/plan2/resources.md`). The stages here are the same plan, with names for the Spark session to follow:

| Here | `infra/plan.md` | What moves |
|---|---|---|
| S0 | hardware gates of Phase 0 | nothing: the box is made safe and reliable |
| **S1** | new | nothing: a **standby replica** proves the code and the data run on the Spark |
| S2 | Phases 0-1 | AI compute (the intel and picture workers; investigations route through them) |
| S3 | Phase 2, first step | data collection, in shadow, under the "intel" node role |
| S4 | rehearsal for Phase 2 | the sync, the exposure and the rollback, rehearsed |
| S5 | Phase 2 cut-over (+ the engine of Phase 3) | collectors and the intelligence engine become authoritative on the Spark |
| S6 | Phase 4 | Railway downsized (never switched off in the recommended design) |

## The two decisions that shape everything

### 1. Railway stays the public front and the only publisher (recommended; `lease_review.md`)

- **The Spark holds no posting credential at any stage:** no Telegram bot token, no X keys, no payment key, no bucket write key.
- It produces drafts, investigations, charts and collected data and **pushes** them to Railway over HTTPS, as the workers already do.
- One outbox on Railway sends. Two publishers can never both post, by construction, not by a lease. The stray Railway projects of
  11-10 and 11-19 are the real-world proof of why credentials live in one place.
- Railway already must be up for the community bot, Kiwi VPN, the admin and payments, so publishing from it adds no new dependency.

**Not recommended: a full move of the platform to the Spark ("option T").** It would need every production credential on the box
that also holds the owner's personal Vortex, a public web surface at home, and home power and internet as the single point of failure
for members, VPN customers and payments. If the owner still wants it, it is a separate decision after S5 has run for 30 days, with
the method in "Exposure" and "Database sync" below.

### 2. No inbound port at home, ever

The Spark only connects **out** (HTTPS to `api.pricechat.live`, the data sources, Hugging Face, GitHub). The standby of S1 binds
`127.0.0.1` only. The owner reaches the box over the LAN or Tailscale SSH for maintenance; nothing else.

## Database sync: a nightly restore of the existing backup (chosen), not Litestream

| Option | What it needs | Verdict |
|---|---|---|
| **Nightly restore** of the backup Railway already writes every day at ≈ 11:00 UTC (`system.backup`, `backups/db/*.db.gz`) | a **read-only** bucket key on the Spark (owner-created, used only by a root restore timer, never by the API), the verifier logic of `scripts/verify_backup.py`, and `install_api_standby.sh --db` | **chosen.** No change on Railway. Every restore is also a restore test of production's real backups, which nobody runs today. RPO 24 h is fine: the standby never serves and never decides |
| Litestream streaming the SQLite WAL to the bucket | the Litestream binary in Railway's image, the start command wrapped by `litestream replicate` (a production deploy change), continuous S3 egress from Railway (≈ every write of `ts_liquidations`, every 2 min) | rejected for now: changes production, adds a second always-on process and egress on Railway, for a freshness that only option T needs |
| Copy over the network on demand | the same as a nightly restore, by hand | it is the nightly restore, without the automation |

**For a cut-over of the platform database (option T only):** a maintenance window. Railway's scheduler is paused, a manual
`system.backup` runs, the Spark restores that exact object (sha256-checked), and only then does traffic move. About 15-20 minutes of
read-only time. This is simpler and more robust for a 2.6 GB SQLite file than live replication, and the rollback is "point traffic back
at Railway, whose data never stopped being authoritative".

The Spark's **own** intelligence data (S3 onwards) is not a copy of anything: it is new data in the Spark's own database (Postgres 16
from S5, `spark.md` §2), backed up nightly with `pg_dump` to the bucket under `intel/` with a **write-only** key.

## Exposure: Railway's API stays the front (chosen)

| Option | Inbound ports | Verdict |
|---|---|---|
| **Railway API as the public front; the Spark as a backend that connects out** (worker protocol and `nodelink` push/pull, `spark.md` §8.4) | none | **chosen.** Already how the PC and Kiwi workers work |
| Cloudflare Tunnel (`cloudflared`, free, outbound-only) serving `api.pricechat.live` from the Spark | none, but a public web surface terminates on the box | only for option T. It puts the whole member platform on home power, and an internet-facing API on the machine with personal Vortex data. `spark.md` §8.4 rejected it for the admin for the same reason |
| Tailscale Funnel | none | the same trade-off as Cloudflare Tunnel |
| Tailscale (not Funnel) for the owner's SSH | none | **yes, for maintenance only** |

## The guard in code (this branch)

`backend/app/standby.py`, `backend/app/scheduler/instance.py`, `backend/app/main.py`, `backend/app/config/settings.py`; tests
`backend/tests/test_spark_standby_20261218.py`. **Everything is default off, so Railway behaves exactly as today with no new variable.**

| Setting | Effect |
|---|---|
| `STANDBY_REPLICA=true` | the scheduler decision is "refused, role standby", whatever else is set (even production's Railway ids or a valid node token): no job, no own-lane loop, no manual run, no watchdog, no owner alerts. And every outbound request from the process to a **non-loopback** host is refused in-process before a byte leaves: `httpx.Client.send`, `httpx.AsyncClient.send` (the 80-odd clients in the codebase, Telegram's and X's included) and `requests.Session.send` (the Hyperliquid SDK) raise `PublishingRefused`, an `httpx.TransportError`, which every caller already handles as "network down". No URL or token appears in the message |
| `SCHEDULER_NODE_ROLE=intel` (with its token, as before) | **implemented** (it was a reserved hook). The node runs ONLY `ROLE_JOBS["intel"]` = `tradingos.oi`, `tradingos.structure`, `growth.collect`: store-only collectors whose bodies are a single `record`/`collect` call into their own tables. Every other job is off on that node. Publishing hosts (Telegram, X, TikTok, Discord, Resend, NOWPayments, Meta) and Hyperliquid's `/exchange` (orders) are refused in-process; public reads go through |

The other layers of a standby, outside Python (S1 package): the environment holds no credential (an allow-list written by the
installer, re-checked at every start by `ExecStartPre=standby_check.py --env`); its `APP_ENCRYPTION_KEY` is generated on the Spark, so
the secrets sealed inside the restored database (members' X tokens, Telegram sessions) cannot be opened; Railway's `/data/secrets.json`
is never copied; systemd `IPAddressDeny=any` + `IPAddressAllow=localhost`; a uid firewall that rejects every new outbound connection,
Ollama and the owner's ports included; `127.0.0.1` only.

---

## S0. Prerequisites (the box is safe and reliable)

**Gate to start:** the owner's OK. Nothing of Price Chat runs on the Spark yet except what is already there (the Kiwi worker).

| # | Prerequisite | Acceptance test |
|---|---|---|
| S0.1 | **UPS** for the Spark and the router, NUT installed, clean shutdown only below 20 % | `upsc <ups>` shows `ups.status: OL`; pulling the wall plug for 60 s keeps the Spark and the internet up |
| S0.2 | **Auto power-on** after AC loss (BIOS / firmware setting) | a controlled power cut beyond the UPS: the Spark boots by itself and the services come back (`systemctl --failed` empty) |
| S0.3 | **Backup internet** (LTE router or phone failover on the router) | unplug the fibre/cable: `curl -sI https://api.pricechat.live` from the Spark still answers within 2 min |
| S0.4 | **Disk**: ≥ 150 GB free on the data disk (models ≈ 100 GB, the standby's database copy and migrations ≈ 6 GB, logs); SMART healthy | `df -h /var/lib`; `sudo smartctl -H /dev/nvme0n1` = PASSED |
| S0.5 | **Security check passes** (the Kiwi worker's read-only `spark_security_check.sh`) | **no FAIL line**. Any FAIL stops the migration until the owner fixes it; it is never bypassed |
| S0.6 | No listening port beyond loopback except SSH | `ss -Htln` lists only `127.0.0.1:*`, `[::1]:*` and `:22` |
| S0.7 | Time sync and security updates | `timedatectl` shows `System clock synchronized: yes`; `unattended-upgrades` enabled |
| S0.8 | **The Kiwi worker and the Price Chat workers healthy** (already installed) | `sudo bash ~/kiwi-worker-src/tools/install_kiwi_worker.sh --check-only` and `sudo bash ~/pricechat-worker-src/worker/spark/install_spark_workers.sh --check-only` both end `RESULT: PASS` |
| S0.9 | **The uptime clock starts** (S5 needs 30 days ≥ 99.5 %) | the workers' heartbeats on Railway (Admin) show the Spark online; the date is written down |

**Rollback:** none needed; nothing changes on Railway. **Owner decisions:** buy the UPS and the LTE line (one-off ≈ $300-600, LTE ≈
$10-20/month, `spark.md` §11).

## S1. Standby replica (this package)

**Purpose:** prove the production code boots on the Spark (aarch64, Python 3.14), that the migrations apply to production's real data,
that health is green, and measure memory and CPU, with **zero** ability to act.

**Gate to start:** S0.5 (security) and S0.6 pass. The rest of S0 can complete in parallel; S1 is harmless.

**What it is:**
- `pricechat-api-standby.service` in `pricechat.slice`, user `pricechat-api` (no shell, no privileged group), code in
  `/opt/pricechat-api/releases/<commit>` (root-owned, read-only), a Python 3.14 venv in `/opt/pricechat-api/venv`, data in
  `/var/lib/pricechat-api` (0700), the environment in `/etc/pricechat-api/standby.env` (0600 root), `127.0.0.1:8710` only.
- `MemoryMax=4G`, `CPUQuota=200%`, `Nice=10`, `OOMScoreAdjust=500` (it dies before Kiwi, the workers or the owner's services).
- Installed by `docs/migration/spark/install_api_standby.sh --db <the verified backup> --sha256 <its hash>`, from a clean checkout of
  `owner/feat/spark-migration`. Restored from `BACKUP_VERIFIED.md`'s copy, transferred from the PC.

**Acceptance tests** (the installer runs all of them and prints a PASS/FAIL table; `--check-only` repeats them any time):

| Test | Pass |
|---|---|
| Owner security check | no FAIL (else nothing is installed) |
| The backup | sha256 equals `BACKUP_VERIFIED.md`; `PRAGMA integrity_check` = ok |
| Migrations | `0150_growth_center` → `0156_investigations` apply; the database revision equals the code's head |
| Isolation, in the service sandbox | no internet (1.1.1.1:443, 8.8.8.8:53, api.telegram.org, api.x.com), no LAN, no loopback service (Ollama 11434, the owner's 8080, sshd, …); the owner's home, Vortex checkout, `/root`, `/etc/shadow`, the env file and the Kiwi/worker state unreadable; system paths read-only; not root; no capability |
| Isolation, uid firewall alone | the same network probes fail outside the sandbox |
| Tenant isolation | `kiwi-worker`, `pricechat-worker` and the owner's login cannot read `/var/lib/pricechat-api` |
| The environment | `STANDBY_REPLICA=true`, `SCHEDULER_ENABLED=false`, the restored DB, and no credential (checked again at every start) |
| Health | `GET http://127.0.0.1:8710/api/health/live` = `{"status":"ok","database":true}` within 180 s |
| Loopback only | `ss` shows `127.0.0.1:8710` and nothing else for the port |
| The guard, in the log of this run | `STANDBY REPLICA: outbound … refused`, `BACKGROUND JOBS REFUSED`, `scheduler=off`, `telegram=not configured` |
| 24 h soak | `--check-only` still PASS after 24 h; `NRestarts` 0; memory peak recorded (expect ≈ 1 GB; the PC rehearsal measured 0.96 GB) |
| Row counts | equal to `BACKUP_VERIFIED.md`'s table (the S1 prompt counts them read-only as root) |

**Rollback:** `sudo bash install_api_standby.sh --uninstall` (stop), or `--uninstall --purge` (also deletes the database copy, which
holds members' personal data). Railway is not involved.

**Owner decisions:** none to start (the backup verification was approved). Decide when to purge the copy (recommended: after S4,
or within 30 days if S2-S4 are postponed).

## S2. Shadow compute (AI jobs on the Spark)

**Workloads:** the intel worker (LLM writer, embeddings, analyze, `intel.think` for the investigator) and, as step 2, the News Desk
picture worker. Both pull from Railway's queues; investigations already route their AI calls through these workers.

**Gate to start:** S0 complete except the 30-day clock; the Spark worker installer on `owner/feat/spark-workers` (`worker/spark/`).

**How:** `worker/spark/README.md` steps A-D (its own `pricechat-worker` user, uid firewall, `spark-gate`). The PC worker stays
installed as failover; the Spark claims first.

| Test | Pass |
|---|---|
| Isolation | `install_spark_workers.sh --check-only` = PASS (its `iso:*` rows) |
| Owner protection (resources.md T1; owner 2026-12-18) | the owner's chat p95 first-token latency at most **+150 ms** over idle under representative concurrent workloads (the intel worker's model generating, Kiwi chats on the shared gemma3:12b, and both together); **0 evictions** of the owner's models; owner priority kept (the owner-busy file: no new customer lease while the owner chats, window `capacity.owner_busy_ttl_s` in `/etc/vortex-gpu/tenants.json`, 60-7200 s, default 900). Replaces "≤ 110 % of idle": measured 166 → 278 ms (168 %) on 2026-12-18 with no eviction |
| 7-day shadow | Spark job failure rate ≤ the PC's; render median ≤ 318 s (the PC baseline); the 290 stuck `growth.write` jobs drained (if the owner turns `intel.tick` on) |
| Rule-based vs AI findings | the investigation reruns with real tool calling, compared side by side (the owner's request of 12-18) |

**Rollback:** stop the worker (`install_spark_workers.sh --uninstall`); the PC claims everything again. **Owner decisions:**
`intel.tick` on or off; whether the PC worker goes failover-only after 7 days.

## S3. Data collection on the Spark, in shadow (node role "intel")

**Workloads:** the three store-only collectors in `ROLE_JOBS["intel"]`: `tradingos.oi` (open interest + funding), `tradingos.structure`
(order-book bins + liquidations) and `growth.collect` (Market Memory). Later families need their own review before they join the list
(`newsdesk.tick` and `newsdesk.trending` publish or feed publishing and are deliberately **not** in it).

**Gate to start:** S1 PASS and 7 days of S2.

**How (to build when S3 starts; specified here):** a second unit, `pricechat-intel-node.service`, from the same release and venv as
the standby, with:
- its own database copy (a restored copy first; Postgres 16 at S5);
- `SCHEDULER_NODE_ROLE=intel` and a **new** node token (its sha256 in `SCHEDULER_NODE_TOKEN_SHA256`, both in the Spark's env file only;
  Railway never sees this token);
- no `STANDBY_REPLICA`; still no posting credential (the guard refuses publishing hosts anyway);
- a uid firewall like the workers': DNS + TCP 443 to public addresses, no loopback service, no LAN;
- every source endpoint tested from the home IP first; licence: the same `CONFIRMED_DATA_SOURCES` / cleared-source gates as Railway
  (OKX data stays internal-only, as on Railway).

Railway keeps collecting: both run for 7 days.

| Test | Pass |
|---|---|
| Role | the node's health shows `role intel`; its runnable jobs are exactly the three (`tests/test_spark_standby_20261218.py` proves the filter) |
| No publishing | the node's log has `INTEL NODE: outbound publishing requests are refused`; Railway's X ledger and the Telegram channels show nothing from the Spark (it has no credential) |
| Shadow parity, daily for 7 days | per table, the Spark's rows for the day vs Railway's (from the nightly backup): `mm_series` values identical; `ts_*` counts within 2 % (home-link reconnects allowed); 0 days missing |
| Uptime | the collector's last-run age < 2 × its interval for ≥ 99 % of the week |

**Rollback:** stop the unit. Railway never stopped collecting. **Owner decisions:** the node token; adding families later.

## S4. Cut-over rehearsal

**Gate to start:** S3 parity for 7 days; 30-day uptime clock running.

| Item | Rehearsal | Pass |
|---|---|---|
| Database sync | a root timer on the Spark (`pricechat-api-restore.timer`, ≈ 12:00 UTC): newest `backups/db/*.db.gz` with a **read-only** key placed by the owner in `/etc/pricechat-api/restore.s3.env` (0600 root, never in the standby's env) → sha256 → `integrity_check` → `install_api_standby.sh --db` | 7 nights in a row restored and green; each night's row counts match that backup's |
| Exposure | nothing to open: confirm `ss -Htln` shows no new listener and the Spark's traffic is outbound only | no inbound port |
| Single publisher | grep the Spark's env files and secret stores for posting credentials; the outbox design (`lease_review.md` §3) is on Railway | 0 posting credentials on the Spark; Railway's outbox tests (`lease_review.md` §6) pass before S5 |
| Push path | the Spark pushes collected rows to Railway (`nodelink` mirror) for the features that read them (charts, `/markets weekly`, heatmaps), idempotent by key | Railway's pages show the Spark's data; a re-push changes nothing |
| Rollback drill | stop the Spark node for 1 h, then re-enable the Railway copies of the three jobs (removing them from `SCHEDULER_DISABLED_JOBS` is one variable) | Railway collects again within one config change; no gap beyond the hour; nothing posted twice |
| Outage drill | unplug the Spark's network for 30 min | members notice nothing (Railway serves everything); collectors backfill or show a bounded gap |

**Rollback:** nothing to roll back; this is a rehearsal. **Owner decisions:** create the read-only bucket key; approve the push path.

## S5. Cut-over (owner approval)

**Gate:** S4 passed; **30 days of measured uptime ≥ 99.5 %**; the owner's explicit OK, per family.

**What changes:** per family, the Spark becomes authoritative: the Railway job is added to `SCHEDULER_DISABLED_JOBS` (one variable;
the owner sets it), the Spark pushes its data, the Railway tables stay read-only for 30 days. The intelligence engine (detect →
investigate → verify → rank → write → chart) runs next to the data on the Spark and pushes **drafts** to Railway's outbox; Railway
publishes. Postgres 16 on the Spark becomes the intelligence database, with nightly `pg_dump` to the bucket (`intel/`, write-only key)
and a weekly restore test.

| Test | Pass |
|---|---|
| 7 days after each family's switch (minimum, owner's rule; **30 recommended**) | no missing day; the member features that read the data are unchanged; the Spark's backups restore |
| Drafts → outbox | a draft pushed 3 times becomes 1 candidate and at most 1 post (`lease_review.md` §6) |

**Rollback:** remove the family from `SCHEDULER_DISABLED_JOBS` on Railway (its tables are still there), stop it on the Spark.

**Owner decisions:** each family's switch; Postgres; the `media_jobs` queue (`plan.md` Phase 1).

## S6. Railway downsizing (owner approval)

**Gate:** each moved family 30 days after its S5 switch.

- Drop the moved tables on Railway after a fresh verified backup, then `VACUUM` (2.65 GB → ≈ 0.5-1 GB; `plan.md` Phase 4).
- Set a memory limit from the post-migration p95/peak (for example 2 vCPU / 4 GB).
- Choose the plan: stay on Pro (≈ $21.8/month invoiced) or Hobby (≈ $12-20; 5 GB volume limit; check its other limits first).

**Railway is never switched off in the recommended design:** it is the public front, the publisher, the community bot, Kiwi VPN and
the admin. Under option T only, switching it off would need S5-T to have run ≥ 7 days (the owner's minimum; 30 recommended) with a
Cloudflare Tunnel front, the maintenance-window database cut-over above, every credential re-issued for the Spark, and a tested way
back.

**Rollback:** restore dropped tables from the bucket; change the plan back.

**Owner decisions:** the table drops, the limit, the plan.

---

## Who does what

| Step | Who |
|---|---|
| Hardware (UPS, BIOS, LTE), the read-only token, placing any secret file, every Railway variable, every deploy, every approval | **the owner** |
| Running the installers and checks on the Spark, reporting results | **Claude on the Spark** (`CLAUDE_ON_SPARK_PROMPT.md`), never handling a secret |
| Code, tests, backups verification, Railway read-only checks | **Claude on the PC** |

Both Claude sessions can talk through the owner (paste the Spark's summary into the PC session). If the owner turns on Claude Code
Remote Control on both machines, the sessions can also be reached from one place; nothing here depends on it.

## Files

| File | What |
|---|---|
| `docs/migration/SPARK_MIGRATION.md` | this plan |
| `docs/migration/BACKUP_VERIFIED.md` | the verified backup: object, sizes, sha256, revision, integrity, row counts, the PC rehearsal |
| `docs/migration/CLAUDE_ON_SPARK_PROMPT.md` | the prompt the owner pastes into Claude Code on the Spark |
| `docs/migration/spark/install_api_standby.sh` | the S1 installer (`--check-only`, `--uninstall [--purge]`) |
| `docs/migration/spark/pricechat-api-standby.service` | the unit (rendered by the installer) |
| `docs/migration/spark/pricechat-api-firewall.sh` | the standby's uid firewall |
| `docs/migration/spark/standby_check.py` | the fail-closed checks (start, sandbox, firewall alone) |
| `docs/migration/spark/standby.env.template` | the environment: names only, by category |
| `backend/app/standby.py` | the in-process outbound guard |
| `backend/app/scheduler/instance.py` | the standby refusal and the intel role's allow-list |
| `backend/tests/test_spark_standby_20261218.py` | the tests |
