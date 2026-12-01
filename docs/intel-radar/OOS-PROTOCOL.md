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
