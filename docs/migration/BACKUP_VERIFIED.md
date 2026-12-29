# Verified production backup for the Spark migration (2026-12-18)

The owner approved this verification. It was read-only: `scripts/verify_backup.py` read the bucket credentials from Railway's variables
without printing them, listed `backups/db/` and downloaded one object (a GET). Nothing in the bucket, on Railway or in the production
database changed. No secret appears below.

## Result: VERIFIED

| | |
|---|---|
| Object | `backups/db/price_chat-20261217-111743.db.gz` (the newest of the nightly copies; the 12-18 copy is written at ≈ 11:00 UTC) |
| Written | 2026-12-17 11:19:19 UTC (`system.backup`, nightly) |
| Compressed size (bucket) | 847,898,497 bytes (848 MB) |
| Database size | 2,654,191,616 bytes (2,654 MB) |
| **sha256 of the database** (`price_chat-20261217-111743.db`) | `1456bcfd595d18295fd1d334d3c692e0f3a9d32fb8cb18369b0b06487ef64cba` |
| **sha256 of the transfer copy** (`price_chat-20261217-111743.db.gz`, re-compressed on the PC, see below) | `bbf495fd6b90d8afdfbebc9b0b36ddb161816f3750a7abddcd00e51b057949cc` (856,881,719 bytes) |
| Integrity | `PRAGMA integrity_check` = **ok** (full check, 17.1 s) |
| Alembic revision | `0150_growth_center` |
| Tables | 319 |

Command, from the worktree `D:/pc-wt/spark-mig` (branch `owner/feat/spark-migration`, based on production `c8a289f`):

```
PYTHONIOENCODING=utf-8 PATH="/c/AI/price-chat/backend/.venv/Scripts:$PATH" python scripts/verify_backup.py --full --out D:/pc-backup-verify --json D:/pc-backup-verify/report.json
```

**The revision is older than the code.** Production's code (`c8a289f`) has migrations up to `0156_investigations`; the six after
`0150` (`0151_vpn_telegram` … `0156_investigations`) were deployed after this backup was taken. A restore therefore exercises real
migrations, which is what stage S1 must prove.

## Row counts

The historical tables `verify_backup.py` checks (the table-drop candidates):

| Table | Rows | Table | Rows |
|---|---|---|---|
| pokemon_provider_valuations | 1,218,336 | pl_candidates | 3,569 |
| pokemon_population_history | 519,178 | pl_decisions | 12,655 |
| pokemon_price_snapshots | 182,987 | tb_posts | 827 |
| pokemon_populations | 68,400 | topic_merge_suggestions | 358 |
| pokemon_cards | 51,726 | content_opportunities | 128 |
| pokemon_reference_prices | 31,513 | social_opportunities | 127 |
| pokemon_top100_snapshots | 5,300 | cross_signals | 81 |
| pokemon_holding_events | 5,823 | approval_requests | 4 |
| pokemon_listings | 4,841 | pl_state | 1 |
| pokemon_sales | 2,714 | pokemon_pulse_config, vault_sources | 1 each |
| pokemon_valuation_points | 2,251 | pokemon_sources | 6 |
| pokemon_sync_logs | 1,565 | pokemon_portfolios | 12 |
| pokemon_holdings | 1,382 | pokemon_pulse_posts | 9 |
| pokemon_portfolio_snapshots | 396 | pokemon_scans | 8 |
| pokemon_top100_events | 386 | pokemon_holding_photos | 5 |
| every other candidate (`vault_*`, `pl_posts`, `pl_subscribers`, `combot_*`, …) | 0 | | |

Live tables, to compare after a restore on the Spark (the S1 acceptance test re-counts them):

| Table | Rows |
|---|---|
| members | 110 |
| telegram_messages | 107,976 |
| telegram_message_vectors | 27,679 |
| kb_events | 21,776 |
| community_topics | 17,095 |
| ts_liquidations | 3,079,743 |
| ts_book_snapshots | 3,918 |
| mm_series | 391,616 |
| intel_jobs | 9,481 |
| nd_events | 2,724 |
| nd_posts | 296 |
| tt_topics | 3,234 |
| ex_entries | 526,513 |
| arb_lunch_trades | 75,889 |
| scheduled_jobs | 98 |
| activity_logs | 49,026 |
| admin_sessions | 69 |

## A full standby rehearsal on the PC (2026-12-18, before anything reaches the Spark)

The branch's code was booted as a standby against a copy of this database, on the PC, in a clean environment (only the standby's own
variables; none of the PC's user variables):

| Check | Result |
|---|---|
| Migrations `0150_growth_center` → `0156_investigations` | applied in ≈ 1 s; revision afterwards `0156_investigations` = the code's head |
| Boot to `/api/health/live` = `{"status":"ok","database":true}` | 5 s |
| Scheduler | `BACKGROUND JOBS REFUSED on this server: STANDBY_REPLICA=true …`, `scheduler=off` |
| Outbound | `STANDBY REPLICA: outbound requests to every non-loopback host are refused in-process` |
| Telegram | `not configured` (no token anywhere) |
| `/api/health` (full) | 401: the admin API is locked on a standby (`ENVIRONMENT=production`, a random admin password nobody knows) |
| Memory after boot, idle, no jobs | ≈ 0.96 GB private (Windows; Railway's `api` with every job: 1.6-1.9 GB average) |

The rehearsal copy, its throwaway key and its environment were deleted afterwards.

## Where the copy is

| File | Kept? |
|---|---|
| `D:/pc-backup-verify/price_chat-20261217-111743.db.gz` (sha256 `bbf495fd…49cc`) | **kept**: the copy the owner transfers to the Spark for S1 |
| `D:/pc-backup-verify/price_chat-20261217-111743.db` (2.6 GB) | deleted after the checks |
| `D:/pc-backup-verify/report.json`, `run.log` | kept (no secrets: object key, sizes, counts) |

It holds members' personal data (110 members, community messages, VPN accounts). Delete it when S1 has passed:
`Remove-Item D:\pc-backup-verify -Recurse` on the PC, and `sudo bash install_api_standby.sh --uninstall --purge` on the Spark when the
standby is no longer wanted.

To re-verify later or verify a newer copy: the command above; `--key backups/db/<name>` for a specific one; `--file PATH` for a copy
already on disk (no Railway access).
