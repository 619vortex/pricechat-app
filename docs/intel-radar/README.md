# Terminal Intelligence Radar: R0–R5 (built 2026-12-01, NOT deployed)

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

## R4: Claim & Outcome Tracker (owner, 2026-12-01)

The owner asked for:
- measurable public claims, predictions and promises;
- deadlines and later developments;
- outcomes classified as fulfilled, partially fulfilled, contradicted, overdue or unresolved;
- original sources, dates and evidence preserved;
- track records for entities;
- original findings when significant claims are resolved;
- never inferring dishonesty from an incorrect prediction.

It reuses the radar's memory and the PC worker.

Code: `app/radar/claims.py`, table `rd_claims` (migration `0132_radar_claims`), UI `RadarClaims.tsx` (the Claims tab, plus claims in the contact panel).

### Extraction
- **Candidates:** items from the last 3 days that carry a claim cue: a claim verb, or "… will …, X says".
- **Rules first.** The rules take a claim whole when it has a named speaker in front of the claim verb, plus either a price target on a measured instrument or a deadline.
- **The PC reads the rest** (`radar.think` "claim", key `rd:k:`). Its answer is kept only where the headline says it:
  - the speaker must be named in the headline;
  - a figure must be one of the headline's own figures;
  - a deadline must be the headline's own words;
  - a claim with nothing to measure it by is dropped.
- **Deadlines** are read against the date the claim was made: "by end of 2026", "Q2 2027", "within 3 months", "by March", "next year". A deadline before the claim, or more than 10 years out, is ignored.
- **Who is speaking.** The speaker becomes an entity key when it is one (Lagarde → `inst:ECB`, Tesla → `company:Tesla`). Otherwise it becomes `person:<Name>`.
- **Hedging** for claims means reportedly / sources say / may / could / considering / in talks. The words "plans to" and "expects" are the claim itself, not a hedge.

### Outcomes
The owner (2026-12-01, second round) asked for delayed, cancelled, incorrect and unresolved claims to be kept apart: "A delay is not necessarily a failed promise."

| Status | Meaning |
|---|---|
| **delayed** | Reported postponed. The original deadline stays on record. The new date (when the report gives one) becomes the deadline, and the claim **stays followed**: it can still come true ("delivered after the delay"), be cancelled, or prove incorrect. With no new date, it is followed for 180 days from the delay, then unresolved. |
| **cancelled** | Reported called off, scrapped or withdrawn. Final. |
| **contradicted** | Shown as "Incorrect: did not happen as stated". Final. |
| **unresolved** | No evidence either way. Final, but it settles nothing. |

Track records count delayed claims apart and never as failures. The "came true" rate is fulfilled plus half of partly fulfilled, out of fulfilled, partly fulfilled, cancelled and incorrect.

| Kind of claim | How it is settled |
|---|---|
| Price claim on a measured instrument | By Hyperliquid daily closes (`terminal.signal.closes`). **fulfilled** if a close reached the target by the deadline; **partially_fulfilled** if, at the deadline, it had moved at least 50 % of the way; otherwise **contradicted**. Before the deadline it stays open, with its progress shown. |
| Promise or guidance with a deadline, later delayed or cancelled | A later on-record report by the same speaker that it was cancelled, scrapped or withdrawn makes it **cancelled**. A report that it was delayed, postponed or pushed back makes it **delayed**, tracked against the new date. Both are rules. |
| Any other claim, after its deadline | The PC judges the later items (`radar.think` "outcome", key `rd:o:`). It must cite item numbers from the list, and at least one cited item must be on the record (tier 0 or 1). An X post alone never settles a claim. |
| No evidence | **overdue** for 30 days after the deadline, then **unresolved**. A claim without a deadline becomes unresolved after 180 days. |

The owner's call (`POST /radar/claims/{id}`, which also accepts `dismissed` = not a claim) always wins. The rules and the PC never change it again.

### Language
- `claims.neutral()` refuses wording such as liar, lied, dishonest, misled, fraud, broken promise, bad faith, and similar.
- It applies to the PC's outcome text (`validate`) and to the owner's notes.
- It also applies to every resolution "why" (a non-neutral reason is replaced by the plain label) and to finding headlines.
- Labels: Came true / Partly came true / Did not happen as stated / Overdue: no evidence yet / Unresolved.
- Track records say "counts outcomes, not intent".

### Track records
- Per speaker: claims followed, counts per outcome, and by kind.
- A "came true" rate (partly counts half) is shown only after 5 settled claims. Below that it reads "too few to judge".
- Routes: `GET /radar/claims` and `GET /radar/speakers?key=`.

### Findings
A **significant** claim is one that is:
- on the record (tier 0 or 1, not hedged);
- and either a price call on a measured market, or from an institution, company or country, or part of a developing story with 3 or more items.

When a significant claim settles (came true, partly, or not as stated), it becomes a `tm_findings` row:
- kind `outcome`, origin `rd_claim:<id>`, created once;
- a neutral headline, and a body with the original source and date, the deadline and the outcome, ending "An outcome records what happened, not intent.";
- status `internal` unless every source behind it is in `CONFIRMED_DATA_SOURCES` (news outlets and Hyperliquid are not). Publishing still needs the owner's approval through the existing Findings queue. The X experiment is untouched: findings never post to X.

### Retention (owner, 2026-12-01: 5 years, subject to source permissions)
- **What is copied:** each claim copies its source's headline, outlet, link and date, and keeps its evidence the same way, so it outlives the 180-day item archive.
- **How long:** claims, outcomes and that supporting metadata are kept **5 years** after the claim settles (or after its deadline, if it never settled). Open and delayed claims are kept while they are followed. Early signals are also kept 5 years.
- **Source permissions:** `RADAR_SOURCE_RETENTION="Name:days,…"` lists sources whose terms allow less. After that many days, the source's headline and link are removed from the claim and its evidence; the outlet's name and the date stay. The default is empty, because no source's terms are known to require it. The owner fills it in from the licence registry.

### Tests
`tests/test_radar_claims_20261201.py` (25 tests); frontend `RadarClaims.test.tsx` and the delay test in `RadarEarly.test.tsx`.

## R5: Early Signals (owner, 2026-12-01)

The owner asked for R5 to detect emerging themes, unusual clusters of announcements, accelerating community discussions and changes in narrative momentum before widespread media coverage. Every early signal is tracked against what happened next, to measure whether it was useful or noise.

Code: `app/radar/early.py`, table `rd_early` (migration `0133_radar_early`), UI `RadarEarly.tsx` (the Early signals tab). Rules only, so no model and no cost. Internal: it is never published.

### Detectors (every pass, against a 14-day baseline)
| Kind | Fires when |
|---|---|
| **Emerging theme** | A subject pair (asset, company, institution or country, plus a second subject) has at least 3 items in 24 hours from at least 2 sources, and that is at least 3× its daily baseline (smoothed: (n+1)/(baseline+1)). |
| **Cluster of announcements** | At least 3 primary signals (filings, exchange notices) about one subject in 48 hours, from at least 2 venues, and at least 3× its usual 48-hour rate. |
| **Accelerating community discussion** | A Community Radar topic has at least 5 messages in 24 hours and at least doubled day over day, about a named asset, company, institution or country. |
| **Change in narrative momentum** | A narrative turns "rising" after at least 24 hours steady or falling. |

"Before widespread coverage": major outlets (tier 0–1 news) carried the subject at most once in the last 24 hours (at most twice for momentum). The coverage at detection is stored with each signal. A signal is never repeated for the same kind and subject within 72 hours.

### Was it useful?
Each signal is followed for 7 days.
- **Useful** if any of these happened:
  - 3 or more major outlets covered the subject;
  - a benchmark desk (`tb_posts`) covered it;
  - a narrative formed on it;
  - its instrument made an unusual move (more than 2× its typical daily move, scaled by √days, from Hyperliquid daily closes).
- **Lead time:** from detection to the first of those reports (the third major outlet, or the desk).
- **Noise** if nothing followed within 7 days.
- The owner's call (`POST /radar/early/{id}`: useful, noise or dismissed) always wins.
- **The scoreboard** (`GET /radar/early`) shows precision for each detector (useful ÷ settled) and the median lead time.

Tests: `tests/test_radar_early_20261201.py` (14); frontend `RadarEarly.test.tsx`.

## Rewards: the midnight loophole (owner, 2026-12-01: "Fix the rewards midnight loophole using a rolling time window")
- **The change:** `verified.spam_days` now judges repeated messages over a rolling 24 hours (`REPEAT_WINDOW`) instead of the UTC calendar day.
- **Effect:** 5 copies of the same text inside any 24 hours flag the member, and every day those copies touch earns nothing, in both `telegram_participation` and `telegram_message_xp`. Splitting repeats across midnight no longer helps.
- **No false flags:** the same words spread over more than 24 hours are not spam.
- **Tests:** `test_repeats_split_across_midnight_no_longer_escape` and `test_the_same_words_spread_over_more_than_a_day_are_not_spam` in `tests/test_members.py`.

## Time-independent tests (owner, 2026-12-01)
- **How the date-dependent tests were found:** the whole backend suite was run under four fixed, ticking clocks: 00:31 UTC, 23:58 UTC on the last day of a month, 00:20 on 1 January, and a midday baseline. This used `freezegun` from a scratch folder and a small pytest plugin (`FAKE_CLOCK`); neither is added to the project.
- **The fix:** every test that failed at one clock and passed at another was changed so its data no longer depends on the time of day or the calendar. The list is in the commit.

## Test note: `test_repeated_telegram_messages_are_flagged_not_rewarded`
- **What happened:** it failed once in the full run (00:31 UTC, 12-01) and passed when run alone.
- **Cause:** `verified.telegram_participation` counts repeats per UTC day. The test's 6 identical messages were 30–35 minutes old, so just after midnight they split 3 + 3 across two days, and neither day reached the flag.
- **Fix:** first a test-only fix; then the product fix (rolling 24 hours, above), which makes the original test hold at any time. `test_repeated_messages_flag_holds_at_any_time_of_day` replays it at 00:31 and at 12:00 UTC.
- **The real-world gap:** a spammer whose repeats straddled UTC midnight could avoid the flag the same way. Now fixed by the rolling window (owner approved).

## Deploy (when the owner approves; after the Terminal freeze)

1. **Rollback first.** Migrations 0131, 0132 and 0133 run at startup. The rollback build `owner/rollback/pre-intel-radar` has all three migration files and the inert `app/models/radar.py`; keep it in step if more migrations are added, the same way earlier migrations were handled, so a rollback build starts on a 0133 database.
2. **Merge onto `production`.** It must include everything already live there. Deploy with `scripts/deploy-production.sh` (`PROD_COMMIT` guard), then Vercel.
3. **Turn it on.** Set Railway `RADAR_MODE=shadow`. The job is `newsdesk.radar`, which is already covered by the `newsdesk.` entry in `SCHEDULER_ONLY_JOBS`.
4. **First pass.** The first pass ingests from the beginning of `nd_stories`, which holds the last 7 days. That takes a few passes at 500 items per source per pass.
5. **Update the PC worker** (`worker/pricechat_worker/intel.py`) so narratives can be named on the PC.
6. **Switch it off.** `RADAR_MODE=off` stops the job. The tables stay, and the Terminal falls back to the preview after 24 h.
