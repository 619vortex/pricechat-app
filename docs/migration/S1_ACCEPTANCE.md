# S1 standby replica: acceptance record (2026-12-18, Spark)

Names and counts only; no row content, no credential. Railway was not involved and is unchanged.

## Installation

`install_api_standby.sh` at `spark/fix/standby-secrets-path` (bd36fdc8): every row of the acceptance table PASS (0 FAIL, 0 WARN):
owner security check, restore (sha256 + `integrity_check`), migrations `0150_growth_center` → `0156_investigations`, isolation in the
sandbox and by the uid firewall alone, tenant isolation (kiwi-worker, pricechat-worker and the owner's login cannot read the data),
environment (no credential), health, loopback only, the guard in its own log. The first attempt stopped at `iso:env:no_credentials`
because the installer itself wrote `SECRETS_FILE`; fixed in bd36fdc8 (the check was not changed). The resume kept the verified,
already-migrated restore (no second restore).

## Database

| Check | Result |
|---|---|
| Transfer copy | 856,881,719 bytes, sha256 `bbf495fd…` = `BACKUP_VERIFIED.md`, gzip intact; kept (0600) |
| Database before restore | sha256 `1456bcfd…` = `BACKUP_VERIFIED.md`, `integrity_check` ok, 0 foreign-key violations, 319 tables |
| Recorded counts | all 46 counts in `BACKUP_VERIFIED.md` equal the backup's |
| Restored standby vs backup, every table (root, read-only) | 318 of 319 equal, none missing, 14 new empty tables from 0151-0156 |
| The one difference | `activity_logs` 49,026 → 49,027: the standby's own `system_started` entry at its first and only start (2026-12-18 10:44:58 UTC, journal `[system] system_started: Price Chat backend started …`). Failed logins and refused worker tokens during testing wrote no activity row |
| Revision | `0156_investigations` = the code's head |

**S1 database acceptance: PASS.** Every further standby start adds one `system_started` row (expected; the soak counts restarts).

## Functional checks (read-only, 127.0.0.1:8710)

Public reads serve restored data (website home/latest/content/chat, the GUMMY chart, the sitemap); features switched on only by
production settings answer "Not available" on purpose. Every protected route refuses without a login (admin 401, member 401, forged
cookies 401, fake Kiwi / intel / News Desk tokens 401, cross-site POST 403, bogus VPN link 410); OAuth providers unavailable (no
client secrets). An in-request outbound read was refused in-process (`PublishingRefused`). Security headers present.

Sensitive columns in the copy (members' X tokens, the Kalshi key, the trading agent key, VPN node tokens) are sealed with production's
encryption key, which is not on the Spark; sessions and worker tokens are stored as hashes only.

## Still open for S1

The 24-hour soak (started 10:54 UTC, `~/pricechat-migration/standby-soak.sh`), then `install_api_standby.sh --check-only` = PASS.
