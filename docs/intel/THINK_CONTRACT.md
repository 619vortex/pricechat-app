# intel.think: the investigator's worker contract

Milestone 1 (2026-12-17). Railway owns the investigation state (tables `inv_cases`, `inv_steps`, `inv_evidence`, `inv_drafts`,
migration `0156_investigations`) and runs every tool. The language model is stateless compute: each `intel.think` job carries the whole
case so far, and the answer is one next action. Nothing a worker returns is published, and nothing it writes becomes a number in a post.

## Who answers

- Primary: the DGX Spark. Fallback: the owner's PC (its existing intel worker answers `intel.think` as a structured-output chat kind).
- Both pull: `POST /api/intel-worker/heartbeat`, `/claim`, `/jobs/{id}/result` (HMAC signed), as for every intel kind. No port is opened.
- Tokens: the PC's `pci_` token (`INTEL_WORKER_TOKEN_SHA256`) claims every intel kind. A second token for the Spark
  (`INTEL_THINK_TOKEN_SHA256`, made with `python -m app.intel.tokens`) can claim `intel.think` jobs ONLY. The Kiwi customer token and
  channel are never used.
- No worker, or `INTEL_ENABLED` false: the deterministic planner takes every step (`app/intel/investigate.py: plan`). Each case records
  the planner used (`deterministic`, `llm:<model>`, or both).
- Never the cloud: the router's fallback for `intel.think` is rules (the deterministic planner), not a paid call.

## The job (what `claim` returns for kind `intel.think`)

| field | |
|---|---|
| `system` | the investigator's rules (`app/intel/think.py: SYSTEM`, prompt version `think-1`) |
| `user` | the case transcript: question, trigger, hypotheses, every step so far, every evidence row with its id |
| `messages` | `[system, user]` for chat APIs |
| `tools` | OpenAI-style function specs: the tools offered for this case (from `app.datasources.tools.list_tools(use="investigate")` when present, else `app/intel/tools_adapter.py`) plus a `conclude` pseudo-tool |
| `schema` | the same choice as one JSON schema, for workers without native tool calling |
| `prompt_version` | `think-1` |

## The answer (`result.output`)

One of:

```json
{"name": "fred.series", "arguments": {"series_id": "DGS2"}}
{"action": "call", "tool": "fred.series", "args": {"series_id": "DGS2"}, "why": "..."}
{"name": "conclude", "arguments": {"catalyst_evidence": 12, "confidence": "high", "summary": "...", "hypotheses": [{"text": "...", "status": "supported", "evidence": [12]}]}}
{"action": "conclude", "catalyst_evidence": null, "confidence": "low", "summary": "..."}
```

Railway validates every answer (`app/intel/think.py: validate`) and refuses:
- a tool that was not offered, arguments outside the tool's JSON schema, or a call already made with the same arguments;
- a `catalyst_evidence` id that is not a catalyst candidate (a primary-source release or filing timed BEFORE the move);
- any free text containing a digit (`why`, `summary`, hypothesis text are dropped, not used): the model never writes numbers.

Two refused answers in one case and the deterministic planner finishes it. A model that concludes before the planned history check
and catalyst search gets those steps run first.

## After the model

Every figure in a draft comes from a tool result carrying a recipe, and is recomputed from a fresh read before the draft exists
(`growth.factcheck`). The text is the template writer's (locked numbers), plus the evidence writer's draft (above) when a worker answers. An optional headline polish by the model is used only if it adds
no number and passes the figures gate. The licence gate records "would be publishable" or "blocked by <source>" (Hyperliquid stays
blocked until confirmed). Drafts are a private preview in Admin › System › Investigations; review buttons only record feedback.

## The evidence writer (a second kind of intel.think job, 2026-12-18)

After a case concludes, `investigate.write_pass` asks the model to WRITE the post (`app/intel/writer.py`, prompt `write-2`). The job is an
ordinary `intel.think` job with `tools: []`, the writer's `messages` and a JSON `schema`; the payload's `mode` is `"write"`. The answer:

```json
{"headline": "{name} gained {chg} on {rday}", "body": "It closed at {lvl} after {catalyst}.", "angle": "..."}
```

Every figure, date and period is a placeholder for a fact the investigation read (the job's FACTS list: id, how it reads, what it
measures); the model never types one. Railway refuses, before any draft exists (`writer.validate`): a digit, number word or month typed
outside a placeholder; an unknown fact id; a figure used twice; forecast, advice or hype wording; a comparative the evidence does not
support (the figures gate would otherwise accept a comparative the model's own text contains); a cause other than the verified
catalyst, and any catalyst talk on a statistic; a comparison word that contradicts the two figures it joins (`3.625%` "surpassing"
`3.665%`); commentary about the post; a post over 280 characters once filled. A refused answer gets ONE repair round with the reasons;
then the template draft stands. An accepted text becomes a Finding over the evidence's own numbers (recipes attached) and goes through the
SAME figures gate, fresh-read fact check, release-timing check, chart and licence gate as the template's; it is kept as a second draft
beside it, writer `llm:<model>`. Unanswered after 30 minutes, or no worker online: nothing waits, the template draft stands.

Since `write-2` (2026-12-19) `writer.meaning_problems` also refuses words that misstate correct figures: "earned" for revenue or
spending; a ticker where the name is known; the same date twice; commentary about the figures ("this single period's result"); "5x more
than" for a ratio of 5; "since" the latest period; a policy decision or a body ("the federal budget") the facts do not state; a company
figure without its measure; a single quarter's figure that does not say so; and any divergence, "as usual" or market-moved-market claim
that was not measured. After that day's calibration run it also refuses a change written with the opposite verb (a yield that fell 9 basis
points, "rose 9 basis points"), "took in" for anything but revenue, and a fragment that is not a sentence. A figureless sentence of catalyst
talk on a statistic is cut instead of refused; an unexplained market move must contain the words "no confirmed catalyst".

**Which draft is the post.** `writer.choose` picks between the verified template and the verified AI draft by fixed rules, in order: the AI
draft must need no further source rights, keep the template's qualifiers (measure, quarter, inflation, "no confirmed catalyst"), carry at
most 6 figures, put a figure in its headline, and either add a verified figure or be at least 15% shorter. Otherwise the template stands.
The choice and its reason are stored on the drafts (`chart_meta.chosen`, `chosen_why`) and the case's create stage.

## Related markets (CONNECT, 2026-12-19)

For a move, a release or a market finding the plan calls `calc.related_moves` (daily series) or `calc.related_windows` (Hyperliquid, hourly).
Each reads up to 4 related markets over the SAME two observations as the main move and compares them with the pair's own past: the share
of the last 250 shared moves that went the same way. Result per market: `together` / `opposite` (the usual relation held), `diverged`,
`unlinked`, `quiet`, `main_quiet`. Both figures carry recipes (`move_same`, `win_same`) and are recomputed from a fresh read. A source whose
terms are not cleared is never read; a series not observed on both sides of a release is left out. It is co-movement, never a cause.

## Reference worker

`scripts/intel_think_worker.py` (standard library only): `think_once(job)` calls Ollama `/api/chat` with `tools`, falls back to the
job's schema as `format`, and the loop signs results like the PC worker. The local shadow runner
(`backend/scripts/intel_investigate.py`) calls the same `think_once`.

## Switching on (owner's decision)

`INTEL_INVESTIGATE=off` (default): the `intel.investigate` job is not registered and the market lane's hook does nothing.
`INTEL_INVESTIGATE=shadow` registers the job (every 5 minutes) and lets the lane open cases. Production needs the owner's OK.
The LLM planner additionally needs `INTEL_ENABLED=true` and a worker answering `intel.think`.
