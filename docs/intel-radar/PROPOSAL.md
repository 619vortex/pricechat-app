# Terminal Intelligence Radar: proposal (2026-12-01)

The owner asked for Terminal to connect events across hours, days and weeks. It should find emerging narratives, track developing stories, detect contradictions and spot early financial signals. Today Terminal mostly treats each headline on its own.

Constraints:
- Use the owner's PC for AI.
- Keep the AI Editor evaluation and the X experiment exactly as they are.
- Deploy nothing yet. The Terminal freeze runs until about 2026-12-07.

## What exists today (audit of `production` f510122)

| Building block | What it gives us | Limit for cross-time work |
|---|---|---|
| `nd_stories` (feed items) | Every headline, with tier, source and time | **Deleted after 7 days.** No entities and no vectors. |
| `nd_events` and `parent_id` updates | One editorial decision per story; follow-ups as children (2 at most) | Linked for 5 days at most. Never pruned. |
| `nd_storylines` (`app/newsdesk/memory.py`) | 30-day story memory with sightings across lanes, what was already told, and X lead → confirmation | **Shadow (`ENFORCE=False`).** Matching is by words only, over 300 rows. |
| `newsworthy.same_event` / `development` | Event identity (anchors, regions, deaths, money, %) and "what really changed" rules | Used only to block repeats and to allow updates |
| `ed_signals` | Primary signals: SEC 8-K, exchange notices, listings, market, anomaly, record, cross | Kept, but only feeds the editor and findings |
| `ed_decisions.vec` | nomic embeddings made on the PC (`intel.embed`) | Editor titles only, 14 days, editor-owned |
| `tm_findings` "narrative" | Multi-exchange listings, delisting waves, 8-K clusters | Three counting rules over 48 h |
| `intel.analyze` output | Model-extracted **entities** and **claims** (attributed, hedged) | Stored only in `intel_jobs.result` and never used |
| Community Radar | Topic clusters with 24 h vs previous-day trend, on PC embeddings | Internal only; not linked to news |
| Trending (`tt_topics`) | Momentum, burst and velocity | Pruned after 3 days; no links between topics |
| Contradictions | Price vs claim (`chaos.py`), denial regex (`editor.contradiction`) | **No claim-vs-claim check across sources** |
| Market linkage | `findings.catalyst` (60 min), `editor.related_news` (2 h) | No links across hours or days; Hyperliquid not cleared |

The pieces are there, but none of them remembers what it saw. Each one looks back 2 h, 12 h, 24 h, 48 h or 5 days. `nd_storylines` is the only multi-week thread, and it is in shadow and matches by words only.

## The proposal: one persistent memory under Terminal

```
 items (news, follow-ups, signals, findings, community, trending, X leads, market moves)
   │  entity + vector (PC: nomic, qwen)
   ▼
 THREADS  — one developing story, months long: timeline, state, what changed, sources
   │  shared entities / themes across threads and days
   ▼
 NARRATIVES — "stablecoin regulation tightening", "oil risk premium": momentum, thesis
   │
   ├─ CONTRADICTIONS — claim vs claim, claim vs price, official vs outlet, inside one thread
   └─ EARLY SIGNALS  — which lane saw it first (primary / market / community / X) before mainstream news
```

### R0: Radar preview (BUILT on this branch, not deployed)
- **Radar at the bottom of the Terminal:** a scanning radar of the last 7 days.
  - Angle = sector, distance from the centre = age (1 h, 6 h, 24 h, 7 d).
  - Each contact (news, follow-up, primary signal, finding, community topic) flashes as the sweep passes it.
- **Threads:** a side list of subjects that keep coming back across time.
  - A subject qualifies with 3 or more items, or 2 kinds of item, over at least 2 hours.
  - Each thread shows developing / emerging / ongoing, and accelerating / fading.
  - Clicking a thread highlights its contacts on the radar.
- **Read only:** `GET /api/terminal/radar`; worked out on the fly; no migration, no model, no publishing.

### R1: Persistent threads and the entity index
- **`rd_items`:** a compact archive of every item for 180 days (title, source, tier, time, entities, vector). This stops the 7-day deletion from erasing history.
- **`rd_entities` / `rd_mentions`:** normalised assets, companies, countries, institutions and people.
  - Taken from facts first (tickers, assets).
  - Then from `intel.analyze` entities, which the PC already produces.
- **`rd_threads`:** a thread is matched by vector similarity, entity overlap and time decay.
  - States: emerging → developing → established → dormant / resolved.
  - Each thread keeps a timeline and a "what changed" log (reusing `newsworthy.development`).
  - It takes over `nd_storylines` matching and leaves that table's shadow switch alone.

### R2: Narratives and developing stories
- **Narratives:** threads that share entities or themes across 2 or more days and 3 or more independent sources.
- **Measures:** momentum (items per day across lanes), breadth (number of sources) and lead source.
- **Overnight PC batch:** qwen names each narrative and writes a two-line thesis, with the evidence linked.
- **Story card for each developing story:** latest change, open questions, and the next scheduled catalyst (FOMC, CPI and EIA dates from cleared sources).

### R3: Contradictions
- **Candidate pairs from rules, inside one thread:**
  - figures that differ by more than a threshold;
  - an assertion vs a denial;
  - an official source vs an outlet;
  - a story's direction vs the measured price move (extends `chaos.py`).
- **Judging:** the PC model judges only the candidate pairs (like NLI), never every pair.
- **Output:** internal "Contradiction" cards. They feed the evidence score and are never published by themselves.

### R4: Early signals
- **Lead–lag ledger:** for every thread, record when each lane first saw it: primary signal, market move, community, X lead, Trending, mainstream news.
- **What this measures:**
  - which lanes really lead, and by how much (scored against the Watcher.Guru benchmark `tb_posts`);
  - **early signal** = a thread where primary, market or community activity comes before mainstream coverage;
  - **unexplained moves explained later**: a move linked to a thread that appears within 24–72 h. That teaches the unexplained-move finder.
- **Findings:** early signals go into the existing Findings approval queue, cleared data only, owner approves.

## Compute: the PC first, $0 cloud
- **Embeddings:** nomic on the PC through the existing `intel.embed` jobs, with a new key prefix `rd:`.
- **Model work:** qwen3.8:27b on the PC for extraction, naming, the overnight narrative batch and contradiction judging.
- **Job priority:** radar jobs are bulk and claimed **after** `editor.decide`, Community (`cm:`) and X replies (`xr:`), and only when no editor job is waiting. The editor's speed and evaluation clock are never slowed.
- **When the PC is off:** radar jobs wait up to 48 h (bulk jobs expire after 6 h today, so the radar needs its own expiry). The rules still run without a model, and nothing goes to the cloud.

## What stays untouched
- `TERMINAL_EDITOR` (shadow), `PROMPT_VERSION=ed2`, `TERMINAL_EDITOR_PUBLISH`, the edhealth evaluation clock, and the editor's claim priority.
- The radar **reads** `ed_signals` and `ed_decisions` and **never writes** `ed_*`.
- The X experiment: `X_ENGAGEMENT_*`, `X_CONVERSION_REPORT`, the pilot, Growth. The radar has no X path and no publish path.
- Switch `RADAR_MODE=off|shadow|on`. The job prefix `radar.` is added to `SCHEDULER_ONLY_JOBS` only when deployed.

## How we know it works
- **Thread precision:** the owner labels 30 random links a week ("same story?"). Target ≥ 90 %.
- **Narrative lead time:** median hours before the benchmark desks first post on it.
- **Contradiction precision:** ≥ 80 % of cards confirmed by the owner.
- **Early-signal hit rate:** the share of early signals followed by mainstream coverage or a move of 2 or more standard deviations within 72 h.

## Decisions for the owner
1. **Start R1** (threads, entities, archive) now on a branch, in shadow, deployed after the freeze? Recommended: yes.
2. **Archive retention:** 180 days of compact item records. Recommended: yes; no full article text is stored.
3. **PC sharing:** radar AI runs only while the editor queue is empty. Recommended: yes.
4. **Radar preview (R0):** ship with the next approved deploy after 12-07? Recommended: yes.
