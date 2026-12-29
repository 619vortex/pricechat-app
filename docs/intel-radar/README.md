# Terminal Intelligence Radar: R0–R6 (built 2026-12-01, NOT deployed)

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


## R6: Viral Radar (owner, 2026-12-01)

The owner asked for:
- scanning X for viral and rapidly accelerating price-related posts (crypto, stocks, commodities, macro), small accounts included;
- ranking by engagement velocity, relative account performance, financial relevance, originality and discussion;
- the PC to extract the story, verify claims, connect to narratives and prepare attributed drafts;
- verified news, opinions, predictions and rumours kept apart, with virality never establishing accuracy;
- an audit and a cost estimate first;
- a Viral Radar tab;
- the X experiment and the AI Editor untouched;
- shadow only.

Code: `app/radar/viral.py`, table `rd_viral` (migration `0134_radar_viral`), job `newsdesk.viral_discovery` (hourly, off), UI `RadarViral.tsx` (the Viral Radar tab), route `GET /api/terminal/radar/viral`.

### Audit of today's X scanning (2026-12-01, summary)
- **What is read today.** Every read goes through `app/connectors/x/client.py`, checked against `PlatformBudget` (account-wide). X Intelligence (`terminal/xintel.py`) reads a fixed watchlist of about 50 handles (16 in the pilot) with `from:` searches every 5 minutes, under a $1-a-day cap and the posting reserve (`protect_posting`: $1.50 a day, at least $4 a month). Other reads cover our own posts and metrics, mentions and the X experiment's engagement reads.
- **Prices in code:** a post read is $0.005, a user read $0.010, an owned read $0.001, and trends $0.010 a request. X bills each resource once per UTC day.
- **Why the existing scanning can't be a viral radar:**
  - It only reads the watchlist, so it can't discover small accounts.
  - Each post is read once, so there is no engagement time series for other people's posts.
  - Author follower counts are skipped, so relative account performance can't be computed.
  - `tt_signals` is deleted after 3 days.
- **Owner's caps:** $5 a day and $30 a month across all X activity, never to be raised. After the posting reserve, about $3.50 a day is left for all reads.

### Plans and costs (shown live in the tab)
| Plan | Posts / day | Author lookups / day | Per day | Per month |
|---|---|---|---|---|
| Shadow (now) | what the watchlist already reads | 0 | $0 | $0 |
| Light discovery | 120 | 96 | $1.56 | $46.80 |
| Hourly discovery | 264 | 192 | $3.24 | $97.20 |
| Wide discovery | 2,600 | 1,680 | $29.80 | $894 |

Even "Light" needs more than the $30 month on its own. The default per-day cap (`VIRAL_RADAR_DAILY_USD` = $0.50, about 3 searches a day) is what fits beside the X pilot inside the owner's month. **Recommendation: stay in shadow until the owner decides on the budget.**

### How it works
- **Collect (free):** X posts Terminal already reads (`tt_signals` x_accounts, `social_posts`) become `rd_viral` rows, each with engagement snapshots taken only when the numbers move.
- **Discovery (off, `VIRAL_RADAR_READS`):**
  - one sector search per hour (10 posts, with authors and follower counts), plus a same-day re-read of the leading post for its velocity;
  - every read is checked first against its own daily cap, `protect_posting` and `PlatformBudget`, and a refused read costs nothing;
  - spend is recorded in `radar.state.viral_spend`.
- **Rank:**
  - velocity: engagement per hour between snapshots, or since posting;
  - relative performance: engagement per 100 followers, or against the author's usual engagement;
  - financial relevance: entities, cashtags and price words; posts below 0.3 are scaled down to 30 %;
  - originality: a near-copy of an earlier post by another account scores 0.3, a quote 0.6;
  - discussion: the share of replies and quotes;
  - a small account is one under 10k followers.
- **Kind:** rules first (rumour, prediction, opinion, news), then the PC's reading (`radar.think` "viral", key `rd:x:`, leading posts only, after the editor). Rumour wording in the post always wins over the reading.
- **Verify:**
  - **verified** only by an on-record item in the radar's memory (major outlet or official, within a day, same subject and words), or an official tier-A account speaking for itself;
  - **disputed** if such an item reports a denial;
  - otherwise **unverified**, "its reach is not evidence".
- **Connect:** to the leading active narrative on its subject, and to a developing thread.
- **Draft:** an internal post, always attributed (handle, link, time) and worded by kind and verification:
  - verified news: "… Reported by Reuters. First flagged on X by @…";
  - prediction: "… A forecast, not a fact.";
  - opinion: "… Opinion, not reporting.";
  - anything else: "Unverified: @… on X says …. No major outlet or official source has confirmed it."
  - Nothing posts.
- **Retention:** 30 days.

Tests: `tests/test_radar_viral_20261201.py` (19); frontend `RadarViral.test.tsx`.

## Historical replay (2026-12-01 overnight)

**Data.** `backend/tests/fixtures/nd_replay_7d.json`: the News Desk's real stories of 2026-11-16 .. 11-23.
- 666 desk events and 1,157 timed reports: each outlet's report at its own time, plus market events.
- The editor's labels on 77 events: 46 news stories labelled important (publish, went out or covered), 12 labelled stay out.
- The desk's own decisions: 26 news stories released, with their release times.

**Method** (`app/radar/replay.py`, `ops/radar/replay.py`):
- The clock advances in 30-minute steps. At each step only the reports timed at or before it enter, and the whole radar runs with `now` = that step: memory, threads, contradictions, narratives, claims, early signals, graph, catalysts, briefing.
- The PC and the cloud are off, so this is rules only.
- A story is never credited before its own first report, even when it joins a developing story the radar was already following. That case is counted separately as "story known before".
- **Look-ahead check:** every early signal's evidence and every narrative's first evidence is compared with the moment it was found. **Violations: 0.**

**Results, full week** (`docs/intel-radar/replay-2026-11-16.json`):

| Measure | First run | After the fixes below |
|---|---|---|
| Important stories flagged (thread with 2+ sources, a narrative or an early signal) | 40 / 46 | **43 / 46** |
| … of which in a narrative | 39 | 40 |
| … with an early signal | 12 | 14 |
| Desk releases the radar flagged before the desk released them | 20 / 26 | **22 / 26**, median lead **413 min (6.9 h)** |
| Contradictions found | 8,170 (8,029 pending) | **4** (pending the PC's check) |
| Full-week replay time | 303 s | **59 s** |
| Narratives / early signals / threads | 19 / 18 / 194 | 20 / 18 / 205 |

**What the replay found, and what was fixed:**
1. **False contradictions.** Hourly market-data readings (for example "BTC longs liquidated: $7M in an hour", then "$16M in an hour") were flagged as conflicting figures. Fix: only two news reports can contradict each other, and they must tell the same story in similar words. Market data contradicts a headline only through the measured-price check. This took the count from 8,170 to 24. A second round (a denial must answer the claim in similar words; "another $142M" then "another $248M" are two events; the desk's market data is never threaded as a story) took it to 4.
5. **Hidden connections between big subjects.** China and Russia, named together in 38 reports, linked an Nvidia spy story to every Ukraine story. Fix: connections run between the two stories' main subjects, the relationship must be specific to them (co-mentions at least 20% of the smaller subject's mentions), and each story appears once.
2. **Narratives too broad.** A "Russia" narrative covered 23 sources over 8 days, because every story naming Russia counted. Fix: a one-entity narrative needs stories that are about that entity (their main subject) and at least 6 supporting reports.
3. **Bad narrative titles.** Titles were taken from round-ups ("The week's winners and losers"). Fix: the title is the latest on-record headline naming all of the narrative's subjects, never a round-up, and round-ups are not evidence.
4. **Missed stories with unknown subjects.** Bank and airline outages, Anthropic's IPO and an FTX story were missed because no entity named them. Fix: entities added for outages, IPOs, Anthropic, FTX, Kraken and United Airlines.

**Still missed (3 of 46):**
- "FAA signed off on repairs before nationwide ground stop": a single report with no follow-up.
- "Nasdaq sinks more than -4.5%": a market-data post that matched no story.
- "Chainflip confirms $12M hack": an entity that is still unknown.

**Known limitation.** 11 of the 12 stories the editor labelled stay out are attached to narratives, for example "Anthropic IPO is creating luxury home buyers" sits in the Anthropic IPO narrative. The radar groups by subject, not newsworthiness. That is intended: the editorial gates still decide what is news, and nothing on the radar publishes. It does mean narrative evidence can include soft stories; the evidence list ranks primary sources and major outlets first.

## Infrastructure audit (2026-12-01 overnight)

`ops/radar/audit.py` replays the first 72 hours on a throwaway database. Results are in `docs/intel-radar/audit-2026-12-01.json`.

- **Job scheduling:** the radar pass (`newsdesk.radar`, every 300 s, 240 s timeout) takes a median of **0.29 s**, p95 0.74 s, max 0.92 s.
  - Slowest steps: contradictions 0.61 s max, ingest 0.46 s, thread 0.43 s.
  - Each pass now reports its per-step seconds (`_seconds`) and logs a warning above 120 s.
  - New jobs: `newsdesk.radar_catalysts` (6 h; two small public pages) and `newsdesk.viral_discovery` (hourly, off).
- **Memory:** peak Python memory **37.5 MB** during the replay.
- **Database growth at the replay's volume** (about 165 reports a day): **about 110 KB of row data a day** across the radar tables.
  - Largest: items 42 KB/day, edges 24 KB/day, narratives 16 KB/day.
  - Production keeps only market-relevant feed items. At 10× the replay's volume that would be about 1 MB/day.
  - Retention caps it: items 180 days, vectors 30 days, viral posts 30 days, claims, early signals and catalysts 5 years, weak edges 1 year.
- **API costs:**
  - No new paid reads. Viral discovery is off, and its plans and costs are shown in the tab.
  - The official calendars are free public pages, read every 6 hours.
  - PC work is bounded: at most 60 embeddings and 2 `radar.think` jobs in flight, only while no AI editor job waits, never the cloud.
- **Fixed in the audit:**
  - `rd_edges` had no retention. Weak edges unseen for a year are now pruned.
  - The momentum map in `radar.state` grew without bound. It now keeps only narratives that exist.
  - Thread matching re-read each candidate's recent items for every new item. Now cached per pass, which halved the full-week replay time with the other fixes.
  - The contradiction scan was unbounded in a story's size. Now the latest 60 items per story.
- **Reuse:**
  - The radar reuses the News Desk's `nd_stories` and `nd_events`, the editor's `ed_signals` (read only), Findings (`tm_findings`) for publication, the X Intelligence data (`tt_signals`), the intel channel for the PC, the benchmark (`tb_posts`), and Hyperliquid daily closes (`terminal.signal.closes`).
  - It adds no new client, worker or scheduler.

## Rewards: the midnight loophole (owner, 2026-12-01: "Fix the rewards midnight loophole using a rolling time window")
- **The change:** `verified.spam_days` now judges repeated messages over a rolling 24 hours (`REPEAT_WINDOW`) instead of the UTC calendar day.
- **Effect:** 5 copies of the same text inside any 24 hours flag the member, and every day those copies touch earns nothing, in both `telegram_participation` and `telegram_message_xp`. Splitting repeats across midnight no longer helps.
- **No false flags:** the same words spread over more than 24 hours are not spam.
- **Tests:** `test_repeats_split_across_midnight_no_longer_escape` and `test_the_same_words_spread_over_more_than_a_day_are_not_spam` in `tests/test_members.py`.

## Time-independent tests (owner, 2026-12-01)
- **How the date-dependent tests were found:** the whole backend suite was run under four fixed, ticking clocks: 00:31 UTC, 23:58 UTC on the last day of a month, 00:20 on 1 January, and a midday baseline. This used `freezegun` from a scratch folder and a small pytest plugin (`FAKE_CLOCK`); neither is added to the project.
- **The rule for reading the results:** a test failing at every clock, including midday, is a freezegun artifact. Examples are the brand-manager and VPN rate-limit tests, the candle tests, and the API lockout tests; under freezegun, threads and some C code keep the real clock. A test failing only at clocks *before* the real time is the same kind of artifact: rows the database stamps itself look like they come from the future.
- **Real date or time dependence found, and fixed:**
  - `test_members`: participation (00:00–01:00 UTC), the daily XP cap (late evening), the repeated-messages tests, and **"Early Kiwi" badge** (fails from 1 Jan 2027: its cutoff).
  - `test_missions`: two Telegram mission tests (around midnight).
  - `test_jobs_and_community_api`: the community pipeline (around midnight).
  - `test_x_intelligence`: the pilot starts once (fails on the 1st and near month ends: pinned like its sibling).
  - `test_ai_editor_20261129`: **fixed date 30 Nov** fell out of the editor record's 7-day window, so it would fail from about 7 Dec. Now relative (yesterday 14:00). Test only; the editor is untouched.
  - `test_committee_paper`: local time zone instead of UTC.
  - The radar's own claim tests: years like "by end of 2026" are now relative.
- **The tool:** `tests/clock.py`'s `at_clock()` fixes the time of day on today's real date, so database timestamps stay on the same day.
- **Flaky under load, not date-dependent (each passes alone at every clock):** `test_kiwi_riskteam`, the `test_trending` latency test.

## Test note: `test_repeated_telegram_messages_are_flagged_not_rewarded`
- **What happened:** it failed once in the full run (00:31 UTC, 12-01) and passed when run alone.
- **Cause:** `verified.telegram_participation` counts repeats per UTC day. The test's 6 identical messages were 30–35 minutes old, so just after midnight they split 3 + 3 across two days, and neither day reached the flag.
- **Fix:** first a test-only fix; then the product fix (rolling 24 hours, above), which makes the original test hold at any time. `test_repeated_messages_flag_holds_at_any_time_of_day` replays it at 00:31 and at 12:00 UTC.
- **The real-world gap:** a spammer whose repeats straddled UTC midnight could avoid the flag the same way. Now fixed by the rolling window (owner approved).

## Deploy (when the owner approves; after the Terminal freeze)

1. **Rollback first.** Migrations 0131–0134 run at startup. The rollback build `owner/rollback/pre-intel-radar` has all four migration files and the inert `app/models/radar.py`; keep it in step if more migrations are added, the same way earlier migrations were handled, so a rollback build starts on a 0134 database.
2. **Merge onto `production`.** It must include everything already live there. Deploy with `scripts/deploy-production.sh` (`PROD_COMMIT` guard), then Vercel.
3. **Turn it on.** Set Railway `RADAR_MODE=shadow`. The job is `newsdesk.radar`, which is already covered by the `newsdesk.` entry in `SCHEDULER_ONLY_JOBS`.
4. **First pass.** The first pass ingests from the beginning of `nd_stories`, which holds the last 7 days. That takes a few passes at 500 items per source per pass.
5. **Update the PC worker** (`worker/pricechat_worker/intel.py`) so narratives can be named on the PC.
6. **Switch it off.** `RADAR_MODE=off` stops the job. The tables stay, and the Terminal falls back to the preview after 24 h.

## Viral Radar inside the existing $30/month (2026-12-01)

**Actual X spend, from the production backup of 2026-11-30 (`ops/radar/x_usage.py`):**
- November: **$5.96** in total ($4.63 reads, $1.33 posting).
- The last week ran at about $0.45 a day, which comes to about $14 a month.
- Caps: $5/day and $30/month. They are not changed.

**Strategy: targeted, not broad.** `VIRAL_RADAR_MODE=targeted` is the default; the old sector rotation is still available as `sectors`.
- It searches X only for the radar's most valuable live subjects: Top intelligence items with value 55+ (an exclusive, a real development, an early signal or a rising narrative).
- At most 3 searches a day, and the same subject only once in 12 hours. When nothing qualifies there is no search and no cost.
- Per search: 10 posts ($0.05), follower counts for only the 3 most-engaged authors ($0.03), and a same-day re-read of the leading post for its velocity ($0.005).
- Worst case: **$0.255 a day, about $7.65 a month.** The Viral Radar's own cap is $8/month (`VIRAL_RADAR_MONTHLY_USD`), and $0.50/day as before.
- **$10 of the month is always left** for the X experiment and posting. Any read that would cut into that is refused before it happens.
- The posting reserve and the account's caps still apply.
- Projected December total: about $14 at the current run rate plus at most $8, so about **$22 of $30**.

**Why this is worth more than broad scanning.** A sector search finds whatever is loud. A targeted search asks X about a story the radar already ranks as valuable, which brings back early, original accounts and evidence for the verification step. Virality still never counts as evidence.

**Still off:** `VIRAL_RADAR_READS=off` until you turn it on. No spending starts without that switch.

## Catalyst Radar: more official sources (2026-12-01)

| Source | Status | What it adds |
|---|---|---|
| Federal Reserve FOMC calendar | live in shadow (unchanged) | rate decisions |
| BEA release dates | live in shadow (unchanged) | GDP, PCE inflation, trade |
| **US Treasury auctions** (TreasuryDirect official JSON) | **added** | 2/3/5/7/10/20/30-year note and bond auctions with their official close time; bills left out |
| **SEC EDGAR company filings** (full-text search, then the filing) | **added** | official results dates a followed company states in its own 8-K |
| Company investor-relations calendars | **blocked** | Nvidia, Apple, Amazon, Coinbase and Alphabet answer automated reads with a bot challenge (403); Tesla and Microsoft have no feed. We do not get around a challenge. |
| BLS (CPI, jobs) | blocked (unchanged) | 403 to automated reads |
| ECB | blocked (unchanged) | calendar built in the browser by JavaScript |
| EIA weekly petroleum report | not added | the page lists only holiday exceptions, not a calendar |

**What we found about EDGAR:** the large companies the radar follows (Apple, Nvidia, Tesla, Microsoft, Coinbase) announce their results dates in press releases they do not file. On 2026-12-01 EDGAR returned none for them in the last 45 days. Smaller filers do announce dates in 8-Ks. So official earnings dates for the big names still need a licensed calendar or their IR pages, and both are owner decisions. Until then their dates come from news reports, marked "reported, not official". An official date always wins over a reported one and is never overwritten.

## Research Desk (2026-12-01)

It is built on the radar, not beside it. Questions come only from things the radar already holds, and every question has a value to traders. Opening rules: value 50+, at most 4 new a day, at most 8 open at once.

| Question | Opened from | Answered when |
|---|---|---|
| Is it confirmed? | a valuable report with one source so far | an independent on-record outlet agrees (the original outlet never confirms itself); a primary source or 3 outlets gives high confidence |
| Which is right? | a pending contradiction | the PC or the owner checks it |
| Is it true? | an unverified viral news claim | on-record sources agree or deny it |
| Will it happen? | a significant claim due within 14 days | the claim tracker settles it |
| Real or noise? | an early signal | the early-signal tracker settles it |
| Is there primary evidence? | a rising narrative with no primary source | a primary source appears; the narrative's own reports never count |

- **Evidence** comes from Terminal's own memory: 180 days of compact metadata from the permitted feeds. Each report is read as supports, contradicts or context. A denial must deny the claim; a reaction ("denounces as baseless") is not a denial.
- **History:** earlier events on the same subjects, 14–180 days back, and earlier research.
- **Gaps:** whether any benchmark desk has covered it. This applies to questions of fact only.
- **No decisive evidence in 7 days:** the question becomes unanswered, says what was found, and stays watched for 30 days. New evidence reopens it.
- **Reports** are written by rules from the evidence. The PC may reword them after the AI editor's jobs, but any figure it writes must appear in the evidence, or the rules' wording stays.
- **Publication:** a high-confidence answer worth 60+ becomes a Finding of kind research. It is pending if every source is cleared, internal otherwise. Nothing publishes by itself.
- **What Terminal discovered today:** answers and decisive new evidence, in sentences. It never shows system statistics.
- Research Findings are never fed back into the radar's memory, so an answer can never become its own evidence.

**On the real out-of-sample week:**
- 12 questions were opened in a week (quality over quantity).
- 4 answered "real development" for early signals (BlackRock and ETF flows, BlackRock and stablecoins, Binance and hacks, Bitcoin and BlackRock).
- 5 "is there primary evidence?" questions stayed open, honestly: those narratives had major-outlet coverage but no primary source.
- 1 confirmation question (JPMorgan/HSBC digital gold settlement) was still investigating at the end.
