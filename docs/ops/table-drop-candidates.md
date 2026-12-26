# Historical tables that could be dropped later (2026-12-17)

**Nothing here has been dropped.** Each drop **requires a verified backup + the owner's approval**, then a migration (and, where the
models still exist, removing them from `backend/app/models/`). The data and the code that wrote it are untouched.

Measured on the production copy of 2026-12-17 ~11:17 UTC (2,654 MB file, opened read-only). Size = the table plus its indexes (B-tree page
walk, 4 KB pages; "< 0.1" = one or a few pages). Last write = the newest value in the table's timestamp columns.

## Pokémon (removed from the product 2026-11-29, tables kept): 973 MB, 42 % of live data

| Table | Size MB | Rows | Last write | Note |
|---|---|---|---|---|
| `pokemon_provider_valuations` | 772.3 | 1,218,336 | 2026-11-29 05:36 | requires verified backup + owner approval |
| `pokemon_population_history` | 86.1 | 519,178 | 2026-11-29 05:36 | requires verified backup + owner approval |
| `pokemon_cards` | 38.5 | 51,726 | 2026-11-29 05:36 | requires verified backup + owner approval |
| `pokemon_price_snapshots` | 38.4 | 182,987 | 2026-11-28 14:44 | requires verified backup + owner approval |
| `pokemon_populations` | 13.6 | 68,400 | 2026-11-29 05:36 | requires verified backup + owner approval |
| `pokemon_sync_logs` | 9.4 | 1,565 | 2026-11-29 07:13 | requires verified backup + owner approval |
| `pokemon_reference_prices` | 6.7 | 31,513 | 2026-11-08 05:18 | requires verified backup + owner approval |
| `pokemon_listings` | 2.9 | 4,841 | 2026-11-27 14:52 | requires verified backup + owner approval |
| `pokemon_sales` | 1.8 | 2,714 | 2026-11-27 14:52 | requires verified backup + owner approval |
| `pokemon_top100_snapshots` | 0.9 | 5,300 | 2026-11-29 05:35 | requires verified backup + owner approval |
| `pokemon_valuation_points` | 0.8 | 2,251 | n/a (no timestamp column) | requires verified backup + owner approval |
| `pokemon_holdings` | 0.7 | 1,382 | 2026-11-29 05:36 | members' holdings: confirm none must be kept; requires verified backup + owner approval |
| `pokemon_holding_events` | 0.5 | 5,823 | 2026-11-28 12:15 | requires verified backup + owner approval |
| `pokemon_top100_events` | 0.1 | 386 | 2026-11-29 05:35 | requires verified backup + owner approval |
| `pokemon_portfolio_snapshots` | < 0.1 | 396 | 2026-11-29 05:36 | requires verified backup + owner approval |
| `pokemon_portfolios` | < 0.1 | 12 | 2026-11-29 05:36 | requires verified backup + owner approval |
| `pokemon_pulse_posts` | < 0.1 | 9 | 2026-10-08 09:15 | requires verified backup + owner approval |
| `pokemon_scans` | < 0.1 | 8 | 2026-10-10 09:30 | requires verified backup + owner approval |
| `pokemon_sources` | < 0.1 | 6 | 2026-11-29 07:13 | requires verified backup + owner approval |
| `pokemon_holding_photos` | < 0.1 | 5 | 2026-10-09 07:42 | photo files may also sit in the bucket; requires verified backup + owner approval |
| `pokemon_pulse_config` | < 0.1 | 1 | 2026-10-08 11:45 | requires verified backup + owner approval |
| `pokemon_portfolio_comments`, `pokemon_portfolio_reports`, `pokemon_condition_votes`, `pokemon_watchlist` | < 0.1 each | 0 | never | empty; requires verified backup + owner approval |

## Card vault (removed with Pokémon): all empty

`vault_cards`, `vault_card_photos`, `vault_condition_records`, `vault_events`, `vault_listings`, `vault_redemptions`, `vault_requests`
(0 rows each) and `vault_sources` (1 row): < 0.1 MB each. Requires verified backup + owner approval.

## Jobs retired on 2026-12-17 (backend/app/scheduler/retired.py)

| Table | Size MB | Rows | Last write | Note |
|---|---|---|---|---|
| `pl_candidates` (Pulse) | 28.4 | 3,569 | 2026-12-17 11:16 | written until the retirement deploys; keep until the intelligence loop has replaced Pulse; requires verified backup + owner approval |
| `pl_decisions` (Pulse) | 2.6 | 12,655 | 2026-12-17 10:44 | as above |
| `pl_posts`, `pl_subscribers`, `pl_state` | < 0.1 | 0 / 0 / 1 | n/a | as above |
| `tb_posts` (Terminal benchmark) | 1.0 | 827 | 2026-12-04 06:53 | requires verified backup + owner approval |

## Jobs off since 2026-10-08

| Table | Size MB | Rows | Last write | Note |
|---|---|---|---|---|
| `social_opportunities` | 0.3 | 127 | 2026-10-08 11:25 | requires verified backup + owner approval |
| `content_opportunities` | 0.2 | 128 | 2026-10-08 12:51 | requires verified backup + owner approval |
| `topic_merge_suggestions` | 0.2 | 358 | 2026-10-08 08:15 | requires verified backup + owner approval |
| `cross_signals` | 0.1 | 81 | 2026-10-08 12:55 | requires verified backup + owner approval |
| `approval_requests` | < 0.1 | 4 | 2026-10-05 07:58 | requires verified backup + owner approval |
| `combot_reputation`, `combot_imports` | < 0.1 | 0 | never | empty; requires verified backup + owner approval |

**Not candidates (yet):** the Radar (`rd_*`, 11 MB) and AI-editor (`ed_*`, 13 MB) tables. Their jobs are off, but the consolidation into
the intelligence loop may reuse their data. `ts_liquidations` (457 MB) and `arb_lunch_trades` (53 MB) are live collectors that move to
the Spark.

**What dropping would save:** about 1.0 GB of the 2.65 GB file (≈ 37 % of every nightly backup upload, about 0.35 GB a day of egress). The
file only shrinks after a `VACUUM`, which needs free space on the volume about the size of the database and holds a write lock for its
duration: schedule it with the owner.

## Backup verification procedure (before any drop)

1. Check that the newest nightly backup is recent. Admin health shows `monitor_backup`; the backup runs once a day (`system.backup`,
   about 11:00 UTC).
2. Download it and verify it, read-only against production:
   ```
   python scripts/verify_backup.py --out D:/pc-backups/2026-12-xx --json D:/pc-backups/2026-12-xx/report.json
   ```
   This reads the bucket credentials from the Railway variables (never printed), lists `backups/db/`, downloads the newest copy, gunzips
   it, opens it read-only, runs `PRAGMA quick_check` (`--full` for `integrity_check`), reads the schema revision, and counts the rows of
   every candidate table above. Exit 0 and `VERIFIED` only when all of these pass.
3. Compare the row counts with the tables above (they may only have grown for `pl_*` until the retirement deploys; Pokémon and vault
   must match exactly).
4. Keep the downloaded copy, with its report, outside the bucket (for example `D:/pc-backups/`) until well after the drop.
5. Only then ask the owner. On approval: one migration that drops the approved tables (the downgrade re-creates them empty; the data
   comes back only from the kept copy), removal of the matching models, deploy, then `VACUUM` in a quiet window.

To check a copy already on disk without touching Railway: `python scripts/verify_backup.py --file D:/pc-backups/.../price_chat-....db`.
