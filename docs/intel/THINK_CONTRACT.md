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
(`growth.factcheck`). The text is the template writer's (locked numbers). An optional headline polish by the model is used only if it adds
no number and passes the figures gate. The licence gate records "would be publishable" or "blocked by <source>" (Hyperliquid stays
blocked until confirmed). Drafts are a private preview in Admin › System › Investigations; review buttons only record feedback.

## Reference worker

`scripts/intel_think_worker.py` (standard library only): `think_once(job)` calls Ollama `/api/chat` with `tools`, falls back to the
job's schema as `format`, and the loop signs results like the PC worker. The local shadow runner
(`backend/scripts/intel_investigate.py`) calls the same `think_once`.

## Switching on (owner's decision)

`INTEL_INVESTIGATE=off` (default): the `intel.investigate` job is not registered and the market lane's hook does nothing.
`INTEL_INVESTIGATE=shadow` registers the job (every 5 minutes) and lets the lane open cases. Production needs the owner's OK.
The LLM planner additionally needs `INTEL_ENABLED=true` and a worker answering `intel.think`.
