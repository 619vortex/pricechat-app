# Out-of-sample replay: protocol (written before the run)

Owner, 2026-12-01: "Replay a different historical period without tuning against its results. Measure precision, recall, false positives
and genuine financial relevance."

**Period.** News Desk events first seen 2026-11-23 15:30 → 2026-11-30 10:51 UTC: 305 events (212 news), plus 395 posts by the benchmark
desks (tb_posts). Exported read-only from the production backup of 2026-11-30 10:51 by `ops/radar/export_period.py`. The data stays
outside git because it holds third-party headlines and links.

**No tuning.**
- The code is frozen at the commit that adds this file. It runs once on this period, and those numbers are reported as they come out.
- Fixes prompted by the run are measured only on the original week (2026-11-16..23).
- Any re-run on this period is labelled "after fixes" and reported next to the first run, never in its place.

**Labels (blind).**
- A separate agent labels every news item from its headline, summary and outlets alone, without seeing what the radar did.
- It uses the AI editor's tier rubric (`ops/intel/eval_v2.json` rubric): M major, S significant, N normal, X not news.
- It also answers "does this matter to traders or investors?" (`fin`).
- The AI editor's evaluation set is only read for its rubric text and is not changed.

**What counts as surfaced.** A news event is surfaced if any of its reports:
1. is evidence of a narrative, or
2. is evidence of an early signal, or
3. was listed in the briefing's "stories competitors are missing" at any 30-minute step.

**What counts as flagged** (as in the first replay): its developing story has 2+ sources, a narrative, or an early signal.

**Measures.**
- Recall: flagged ÷ important (M or S). Also surfaced ÷ important.
- Precision: surfaced events that are important ÷ all surfaced events. Also financially relevant ÷ all surfaced.
- False positives: surfaced events labelled X, or not financially relevant.
- Exclusives versus deliberately ignored, for every event in "competitors are missing":
  - **genuine exclusive**: important (M/S) and financially relevant, with no benchmark post within 24 h;
  - **ignored by desks**: N/X or not financially relevant;
  - **later covered**: a benchmark desk carried it after 24 h.
- Early signals: useful / noise / still watching at the end.
- Contradictions: count, plus each one read and judged.
- Look-ahead violations, which must be 0.

## First run: results, as they came out (code ee85358, harness only extended to insert benchmark posts at their own time)

**Labels:** 212 news items. Tiers: M 6, S 56, N 111, X 39. 156 of 212 are financially relevant.

| Measure | Out of sample (11-23..11-30) | In sample (11-16..23, tuned on) |
|---|---|---|
| Recall of important (M/S) stories, flagged | **47 / 62 = 75.8 %** | 43 / 46 = 93.5 % |
| Recall, surfaced (narrative, early signal or "missing" list) | 37 / 62 = 59.7 % | n/a |
| Precision: surfaced events that are important | **29.4 %** (base rate 29.2 %) | n/a |
| Precision: surfaced events that are financially relevant | **74.6 %** (base rate 73.6 %) | n/a |
| … by route: narrative evidence / early-signal evidence / "missing" list | 80.5 % / 89.7 % / 65.8 % relevant | n/a |
| Desk releases flagged before release | 24 / 28, median lead 6.4 h | 22 / 26, 6.9 h |
| Early signals | 16 useful, 0 noise, 5 watching | 9 useful, 0 noise |
| Contradictions | 6, **all false** (two denials of the same report, flagged as a conflict) | 4 |
| Look-ahead violations | 0 | 0 |
| Desk baseline: released stories that are relevant / important | 67.9 % / 32.1 % | n/a |

**What this means:**
1. **Recall holds up, but less well than in sample.** 75.8 % against 93.5 %: the in-sample figure was flattered by tuning. Misses are mostly single-source company news (Capita, Vistry, Norse Atlantic), market moves reported once (Nasdaq −3 %, gold, copper) and disasters.
2. **Precision equals the base rate.** What the radar surfaces is no more likely to be important than a random desk story. The radar groups stories by subject and never ranks them by value. That is the main finding, and it is what priority 6 (rank by value) has to fix.
3. **Early signals are the strongest part:** 89.7 % of their evidence is financially relevant, and 0 signals were noise.
4. **"Competitors are missing" mixes two things.** Of 73 events listed, 21 are genuine exclusives (important and relevant) and 51 are stories the desks ignored because they are not market news (e.g. "Italy expresses concern to Ukraine over Libya ship attacks"). One was covered later.
5. **Contradictions:** all 6 were two denials of the same Washington Post report ("SpaceX denies…" and "SpaceX says … patently false"), which agree with each other.

Fixes are measured on the original week only. Any "after fixes" run on this period is reported below, next to this one.

## After fixes (third look at this period: no longer a clean out-of-sample test)

**What changed** (commits d809320 and the value re-tune):
- the value score;
- the exclusive/ignored split;
- two denials of the same report no longer count as a contradiction.

**How it was tuned.** The value score was first tuned on the editor's labels of the original week. On this period its "high" level then came out *worse* than "medium" (41.7 % relevant against 77.4 %), because those labels measure news-wire importance, not value to traders. So the original week was blind-labelled again for trader relevance by the same labeller (398 items), and the score was re-tuned **only on those labels**. The one principled change was to stop counting the ongoing Russia–Ukraine war as a market channel by itself. It was the largest source of false "high" scores in the original week. This period was then run once more.

| Measure | First run | After fixes |
|---|---|---|
| Recall of important stories, flagged | 75.8 % | 75.8 % (unchanged: no recall work yet) |
| Surfaced events that are financially relevant | 74.6 % | **84.0 %** |
| "Competitors are missing": relevant | 65.8 % | **97.7 %** |
| "Competitors are missing": important | 30.1 % | **45.5 %** |
| "Competitors are missing": genuine exclusives / ignored by desks | 21 / 51 | **20 / 24** |
| Value level of listed stories, relevant (high / medium / low) | n/a | 100 % / 97.6 % / 17.2 % |
| Every news item scored, relevant (high / medium / low) | n/a | 88.9 % / 93.1 % / 61.4 % |
| Contradictions | 6, all false | 0 |

**Reading:**
- Ranking works. Medium and high values are about 90 % relevant to traders, against 61 % for low.
- The "missing" list is now almost entirely relevant.
- "High" is not yet better than "medium" on importance. The ranking separates relevant from irrelevant better than it separates important from ordinary.
- Recall is unchanged at 75.8 %. The misses are single-report company news and market moves, which a first report should already flag. That is next.

## Top intelligence (later looks: disclosed)

**What Top intelligence is.** The briefing now opens on one ranked list of up to 10 items of medium value or higher (value ≥ 40, the level's own definition). It covers every kind:
- exclusives;
- real developments;
- a single on-record report that is already valuable, marked "one source so far, unconfirmed";
- narratives, early signals, settled claims, confirmed contradictions, verified viral posts and findings.

**Story values.** A story is valued by its own headline plus its corroboration. It is no longer valued by the best of several reports under another headline: a strong side report had been lifting weak stories.

| Top intelligence | Original week (no benchmark data, so every on-record story counts as uncovered) | Out-of-sample week |
|---|---|---|
| Events shown over the week | 67 | 36 (about 5 a day) |
| Financially relevant | 83.6 % | **94.4 %** |
| Important (M/S) | 41.8 % | **44.4 %** (base rate 29.2 %) |
| Share of all important stories that reached it | 23.5 % | 25.8 % |

It is deliberately selective. All stories stay in Radar and Stories. Top intelligence is what to read first.
