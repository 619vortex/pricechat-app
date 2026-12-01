# Terminal Intelligence Radar: R0–R3 (built 2026-12-01, NOT deployed)

The owner approved all four decisions on 2026-12-01:
- build R1, R2 and R3 on a separate branch;
- keep 180 days of compact, permitted metadata, never full articles;
- use the owner's PC for AI, always after the AI Editor;
- make radar contacts clickable;
- give narratives a confidence level, first discovery, latest development and evidence;
- keep confirmed contradictions apart from speculation;
- track which narratives Terminal identified before competitors.

There is no production deployment yet. The AI Editor evaluation and the X experiment are untouched.

Branch: `owner/feat/intel-radar` (worktree `D:/pc-wt/intel-radar`), off `production` f510122.

## What is where

| Part | Code | Notes |
|---|---|---|
| Radar view (R0) | `app/terminal/radar.py`, `GET /api/terminal/radar` | Uses the memory once it holds the last 24 h; until then, the on-the-fly preview |
| Memory (R1) | `app/radar/memory.py`, `app/radar/entities.py`, tables `rd_items`, `rd_entities`, `rd_mentions`, `rd_threads` | 180 days of metadata, 30 days of vectors |
| Narratives (R2) | `app/radar/narratives.py`, table `rd_narratives` | Confidence parts stored in `stats.confidence_parts`; competitor in `competitor` |
| Contradictions (R3) | `app/radar/contradictions.py`, table `rd_contradictions` | confirmed / speculative / pending / dismissed |
| PC work | `app/radar/pc.py`; `app/intel/channel.py` (job kind `radar.think`, `rd:` keys ranked last); `app/intel/router.py` (radar never goes to the cloud) | |
| One pass | `app/radar/engine.py`, job `newsdesk.radar` (5 min) | Skipped unless `RADAR_MODE=shadow` |
| Views | `app/radar/view.py` and the routes listed below | |
| UI | `frontend/src/pages/terminal/IntelRadar.tsx`, `RadarPanels.tsx`, `.rd-*` in `t2.css` | Bottom of the Terminal page |
| Migration | `0131_intel_radar` | Additive: 6 new tables |

API routes:
- `GET /api/terminal/radar`
- `GET /api/terminal/radar/contact?key=`
- `GET /api/terminal/radar/narratives`
- `GET /api/terminal/radar/contradictions`
- `POST /api/terminal/radar/contradictions/{id}` (the owner's call)
- `POST /api/terminal/radar/run`

## What it stores (and what it never stores)

- `rd_items` keeps headline, source, link, time, tier, sector, entity keys and a few readings: direction, a dollar figure, hedged, denial, and the ids of the rows it came from.
- It **never** keeps article text, summaries or bodies. A test checks this: `test_ingest_keeps_compact_market_metadata_only`.
- Feed items are kept only when they are about markets: a financial category, a named asset, company, institution or country, or an official source.
- Vectors are nomic embeddings made on the PC, truncated to 256 dimensions, stored as int8 (~350 bytes each). They are dropped after 30 days.
- Rough size at about 800 kept items a day: about 40 MB of metadata over 180 days, plus about 8 MB of vectors.

## The PC, after the AI Editor

- Radar jobs are queued only while the PC is online **and** no `editor.decide` job is queued or leased.
- The channel ranks `rd:` keys after everything else (rank 4). It hands out no `rd:` job at all while an editor decision is waiting.
- At most 60 embeddings and 2 `radar.think` jobs are in flight. Each job lives 48 h.
- A radar job the PC does not answer ends as `rules`. **It never goes to the cloud.** The radar keeps its rule result: the rule-made name, or a contradiction that stays pending.
- The radar reads `ed_signals` and never writes any `ed_*` table (`test_the_radar_never_writes_the_editors_tables`).
- **PC worker update needed before narratives can be named on the PC.** `worker/pricechat_worker/intel.py` now lists `radar.think` in `CHAT_KINDS`. Until the PC runs this version, it fails `radar.think` jobs. They then end as `rules`, and nothing is lost. Embeddings already work with today's worker.

## How things are decided

### Threads
An item joins the best thread from the last 21 days that shares one of its entities, when:
- **score** = 0.6 × text + 0.3 × entity overlap + 0.1 × recency (+0.12 for the same event) is at least 0.55;
- **and** text is at least 0.32.

Text is the vector similarity when both sides have vectors. Otherwise it is the word similarity **with the names taken out**. Without that, the load test merged a day of unrelated Bitcoin headlines into one thread.

Two links count without shared words:
- a measured move and a story about the same asset within 3 h of each other;
- a primary filing or exchange notice from a company whose story is developing.

Thread states:
- **emerging**;
- **developing**: at least 3 items and 6 h, with activity in the last 24 h;
- **established**: at least 6 items and 3 days;
- **dormant**: idle for more than 72 h.

### Narratives
A narrative is either:
- an entity plus a second subject, carried by at least 2 items, across 2 or more threads; or one long thread with at least 4 items from at least 4 sources;
- or one entity across 3 or more threads.

Every narrative also needs evidence on at least 2 days from at least 3 independent sources.

Confidence parts:
| Part | Weight |
|---|---|
| sources | 0.35 |
| primary or official | 0.20 |
| measured data | 0.15 |
| persistence | 0.15 |
| breadth | 0.10 |
| two major outlets | 0.10 |
| each confirmed contradiction | −0.15 (up to −0.30) |
| each speculative contradiction | −0.05 |
| mostly unverified evidence | −0.10 |

Levels: high ≥ 0.70, medium ≥ 0.45, otherwise low.

Naming: the PC's name is refused when it contains a number that is not in the evidence.

### Contradictions
Rules find candidates: headline vs measured price, assertion vs denial, opposite headlines within 3 h, and figures more than 30 % apart.
- **speculative**: a side is hedged or unverified (tier 3).
- **confirmed**: both sides are on the record, and the conflict is shown by measured data, the PC's check, or the owner.
- **pending**: both sides are on the record and waiting for the PC.
- **dismissed**: the PC or the owner found them compatible.

The owner's call always wins (`POST /radar/contradictions/{id}`).

### Before competitors
A narrative matches the first benchmark-desk post (`tb_posts`) that names all of its entities.

| Outcome | Meaning |
|---|---|
| **ahead** | We identified the narrative before their first post |
| **saw_first** | We had evidence first, but they posted before we flagged it |
| **behind** | They posted before our first evidence |
| **not_covered** | No post within 72 h |

The scoreboard is in the Narratives tab.

## Tests
- Backend:
  - `tests/test_radar_memory_20261201.py` (25 tests, including the real PC worker end to end)
  - `tests/test_radar_load_20261201.py` (700-headline backlog: a few seconds per pass, no giant threads)
  - `tests/test_terminal_radar_20261201.py` (preview)
  - the migration chain (`tests/test_vpn_hardening.py`)
- Frontend: `IntelRadar.test.tsx`, `RadarPanels.test.tsx`.

## Deploy (when the owner approves; after the Terminal freeze)

1. **Rollback first.** Migration 0131 runs at startup. Add `0131_intel_radar.py` and the inert `app/models/radar.py` to the rollback lineage, the same way earlier migrations were handled, so a rollback build starts on a 0131 database.
2. **Merge onto `production`.** It must include everything already live there. Deploy with `scripts/deploy-production.sh` (`PROD_COMMIT` guard), then Vercel.
3. **Turn it on.** Set Railway `RADAR_MODE=shadow`. The job is `newsdesk.radar`, which is already covered by the `newsdesk.` entry in `SCHEDULER_ONLY_JOBS`.
4. **First pass.** The first pass ingests from the beginning of `nd_stories`, which holds the last 7 days. That takes a few passes at 500 items per source per pass.
5. **Update the PC worker** (`worker/pricechat_worker/intel.py`) so narratives can be named on the PC.
6. **Switch it off.** `RADAR_MODE=off` stops the job. The tables stay, and the Terminal falls back to the preview after 24 h.
