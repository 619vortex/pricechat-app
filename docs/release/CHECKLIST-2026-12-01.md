# Release checklist 2026-12-01

One list for this release: every feature, its switch, what blocks it, and how to undo it.
**Owner's go:** "Approved… APPROVE AND DEPLOY EVERYTHING" (2026-12-01). Chosen scope: the release candidate now, the news image redesign included. The 11-28 features (Passport 2.0, Community Intelligence, Growth Center, multi-asset Predictions) are **not** in this release.

## 1. Gate before deploy

| Check | Result |
|---|---|
| Backend suite, 15 sequential batches of 20 files (memory-safe) | **4,591 passed, 0 failed** on the final code (dbc04db) |
| Frontend (vitest + tsc) | 600 passed, tsc clean. No frontend file changed since. |
| Migration chain 0131–0138 (`ops/release/migration_check.py`) | additive, data kept, clean downgrade to 0130, re-upgrade |
| World Monitor worker tests | 13 passed |
| Kiwi Reconnect: 20 drafts from production's community history | reviewed wording; naming fix 5f969aa |
| Image redesign: 12 real stories before/after | rendered; see the release page |

## 2. What ships, and its switch

| Feature | Branch | Switch after deploy | Set to |
|---|---|---|---|
| Intelligence Radar R0–R10, Top intelligence, value ranking | owner/feat/intel-radar | `RADAR_MODE` | **shadow** (approved) |
| Research Desk, "What Terminal discovered today" | owner/feat/intel-radar | follows `RADAR_MODE` | shadow |
| Catalysts: Treasury auctions, official SEC results dates | owner/feat/intel-radar | follows `RADAR_MODE` | shadow |
| Viral Radar, targeted reads | owner/feat/intel-radar | `VIRAL_RADAR_READS`, `VIRAL_RADAR_MODE`, `VIRAL_RADAR_MONTHLY_USD` | **on**, targeted, 8 (approved; ≤3 searches/day; $10 of the $30 always kept) |
| Benchmark › Head to head | owner/feat/intel-radar | none (read only) | visible |
| Kiwi Reconnect | owner/feat/kiwi-reconnect | `KIWI_RECONNECT_MODE` | **shadow** (drafts only). `live` only on the owner's word |
| Telegram: delete "brather", never mute | fix/tg-banned-word | none | on |
| News image redesign (portraits first, person + company, tall portraits whole, shorter captions, X ≤ 260 by X's count, "CEO Nasdaq" name fix) | owner/fix/news-images-v2 | none (always on) | on |
| Singleton settings created race-safely (#3) | owner/fix/settings-race | none | on |
| World Monitor bridge health (#9) | owner/fix/worldmonitor-bridge-health | backend on; **PC worker update** | see step 6 |
| Uptime probe every 30 min (#5) | owner/fix/uptime-probe | runs only from `main` | see step 8 |

Not included, on purpose: PR #12 (production already has its own round-up fix), PR #21 (already live), the 11-28 features (#22–#25).

## 3. Blockers and limits (known, not hidden)

1. **Searched news photos need the vision check.** Production has `NEWSDESK_VISION_ENABLED` unset, so a photo found by search is never published (library photos or none). The redesign's layouts and caption rules apply now; its new photo choices reach posts only when the owner turns the vision check on (a small paid model call per photo). Not turned on.
2. **Earnings dates for large companies: no free permitted automated source.** Nasdaq, Yahoo, Zacks and the free tiers of Alpha Vantage, Finnhub, FMP and Twelve Data restrict use to personal and non-commercial purposes or forbid scraping. Business Wire and GlobeNewswire are unclear and need written permission. IR feeds are behind bot checks. The free permitted route is typing dates in by hand from IR pages. Nothing was subscribed to.
3. **Known photo misses (also in production):** BlackRock story gets a plaque from Blackrock, Ireland; Amazon drone story gets a generic building. Only the vision check stops these.
4. **Terminal freeze** (to about 12-07) ends early with this deploy, on the owner's instruction.

## 4. Deploy (in order)

1. Fast-forward `production` to the final release commit and push.
2. Fresh backup: Railway volume backup (GraphQL `volumeInstanceBackupCreate`, name "Before RC 2026-12-01"); the daily bucket backup also exists.
3. `scripts/deploy-production.sh` from a worktree on `production` (checks PROD_COMMIT is contained, Railway backend, Vercel frontend, records PROD_COMMIT). Migrations 0131–0138 run on start.
4. Railway variables: `RADAR_MODE=shadow`, `VIRAL_RADAR_READS=on` (mode targeted and $8 are the defaults), `KIWI_RECONNECT_MODE=shadow`, and add `community.reconnect` to `SCHEDULER_ONLY_JOBS`. Nothing else.
5. PC worker: add `radar.think` to `CHAT_KINDS` (worker/pricechat_worker/intel.py) and restart the intel task. Until then those jobs use rules.
6. PC worker: update World Monitor (worker/pricechat_worker/worldmonitor.py from this release) and restart its task.
7. Checks: `/api/health/live` 200; site 200; `/api/terminal/radar/briefing` answers; Top intelligence under the featured story within ~10 min; Benchmark › Head to head loads; Admin › Community › Kiwi Reconnect shows "shadow"; first Viral search within the daily cap; next News Desk post has an X text ≤ 280.
8. Merge `production` into `main` (owner-approved PR #26) so the uptime workflow (scheduled jobs run only from the default branch) starts.

## 5. Rollback

- **Switch off first** (no deploy): `RADAR_MODE=off`, `VIRAL_RADAR_READS=off`, `KIWI_RECONNECT_MODE=off`.
- **Code rollback, backend:** `railway up` from D:/pc-wt/rollback-pre-radar/backend (`owner/rollback/pre-intel-radar` f26c9ff: previous production code plus migrations 0131–0138 and inert models, so it starts on the new database). Never Railway "Redeploy". The deploy script refuses on purpose (the rollback doesn't contain PROD_COMMIT), so this is the one manual step, as in earlier rollbacks.
- **Code rollback, frontend:** promote the previous Vercel production deployment (its id is recorded in the release report).
- **Database rollback** (only to remove the tables): `alembic downgrade 0130_terminal_findings` from the release, then the code rollback. Or restore the volume backup from step 2.
- **Uptime probe:** disable the workflow in GitHub Actions.

## 6. After deploy

- Kiwi Reconnect: a week of shadow drafts in Admin; `live` only when the owner says so.
- Viral Radar: spend shows in Admin; the $8 cap and the $10 reserve stop it on their own.
- Vision check and an earnings-date source: owner decisions.

## 7. Deploy record (2026-12-01)

- Backup: Railway volume backup "Before RC 2026-12-01" (4e73cfa3, 07:51 UTC). To make room, the expired 16 Oct "Online resize" backup was deleted (owner approved).
- Deployed `production` 095bb60 with `scripts/deploy-production.sh`: Railway 2fad329b (07:52 UTC), Vercel pricechat-qawaoigwn (pricechat.live). Migrations 0131–0138 ran on start. Previous: Railway f2425c8c, Vercel pricechat-fex0ysqte.
- Switches set: `RADAR_MODE=shadow`, `VIRAL_RADAR_READS=on`, `KIWI_RECONNECT_MODE=shadow`; `community.reconnect` added to `SCHEDULER_ONLY_JOBS` (production runs only listed jobs, so Reconnect would otherwise never run). Railway cc33500f.
- PC worker: `intel.py` with `radar.think` in D:/pc-wt/growth-int/worker, `worldmonitor.py` in C:/AI/price-chat/worker; both tasks restarted.
- `main`: PR #26 (production → main) waits for the owner's approval; the uptime probe starts when it merges.
