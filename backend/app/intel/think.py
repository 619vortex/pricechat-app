"""The "intel.think" contract (docs/intel/THINK_CONTRACT.md): the LLM is STATELESS compute. Railway holds the case and runs the tools; a
pull-only worker (the Spark first, the owner's PC as fallback) receives the case transcript and the tool specs and returns ONE next action:

    {"action": "call", "tool": "<name>", "args": {...}, "why": "..."}
    {"action": "conclude", "catalyst_evidence": <evidence id> | null, "hypotheses": [{"text", "status", "evidence": [ids]}],
     "confidence": "low|medium|high", "summary": "..."}

The model never writes a number: `summary`, `why` and hypothesis texts may not contain digits (they are dropped if they do), a catalyst can
only be one of the evidence ids Railway marked as a catalyst candidate (a primary-source release BEFORE the move), and every tool call is
checked against its JSON Schema, the offered tool list and the calls already made. Anything else is refused and the deterministic planner
takes that step instead (recorded on the case).

Two ways to answer, same output: native tool calling (OpenAI-style `tools`, scripts/intel_think_worker.py against Ollama), or structured
JSON output with `schema` (the PC worker 1.4.0's chat kinds already do this, so an older worker answers too).
"""

from __future__ import annotations

import json
import re
from typing import Any

PROMPT_VERSION = "think-1"
DIGIT = re.compile(r"\d")
NUM = re.compile(r"(?<![A-Za-z])[+\-−]?\$?\d[\d,]*(?:\.\d+)?%?")

SYSTEM = (
    "You are Price Chat's market investigator. A real market anomaly or official release was detected. Your job is to decide which data "
    "to read next to find out WHY it happened and how unusual it is, using only the tools offered. Rules: (1) Call one tool at a time. "
    "(2) A catalyst must be a primary-source release (filing, central bank, statistics agency, official calendar) that came BEFORE the move; "
    "news outlets are leads only, never the catalyst. (3) Check history (calc.* tools) and at least one related market or official series. "
    "(4) Never state numbers yourself: numbers come only from tool results. Your free text must contain no digits. (5) When the evidence is "
    "enough, or nothing more can be learned, conclude. If no primary-source release came before the move, conclude with catalyst_evidence "
    "null: the post will say 'no confirmed catalyst'. Never invent an explanation."
)


def action_schema(tool_names: list[str], candidate_ids: list[int]) -> dict[str, Any]:
    """The structured-output schema for workers without native tool calling (one object: a call or a conclusion)."""
    return {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["call", "conclude"]},
        "tool": {"type": "string", "enum": tool_names or [""]},
        "args": {"type": "object"},
        "why": {"type": "string"},
        "catalyst_evidence": {"type": ["integer", "null"], **({"enum": candidate_ids + [None]} if candidate_ids else {})},
        "hypotheses": {"type": "array", "items": {"type": "object", "properties": {"text": {"type": "string"}, "status": {
            "type": "string", "enum": ["supported", "refuted", "unknown"]}, "evidence": {"type": "array", "items": {"type": "integer"}}}}},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "summary": {"type": "string"}}, "required": ["action"]}


def openai_tools(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tool specs in the OpenAI / Ollama `tools` format, plus the `conclude` pseudo-tool."""
    out = [{"type": "function", "function": {"name": s["name"], "description": s["description"] + (
        f" [licence: {s.get('licence_class')}]" if s.get("licence_class") not in (None, "", "computed") else ""), "parameters": s["parameters"]}}
           for s in specs]
    out.append({"type": "function", "function": {"name": "conclude", "description": "Finish the investigation (no digits in any text).",
                                                  "parameters": {"type": "object", "properties": {
                                                      "catalyst_evidence": {"type": ["integer", "null"], "description": "id of a catalyst-candidate evidence row, or null"},
                                                      "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                                                      "summary": {"type": "string"},
                                                      "hypotheses": {"type": "array", "items": {"type": "object"}}}, "required": ["catalyst_evidence"]}}})
    return out


def transcript(case: dict[str, Any], steps: list[dict[str, Any]], evidence: list[dict[str, Any]]) -> str:
    """The case as the model sees it: the trigger, the hypotheses, every step so far (tool, args, compact result) and the evidence ids
    (catalyst candidates marked). Compact: the model needs the shape, not every row."""
    lines = [f"CASE {case.get('id')}: {case.get('question')}", f"trigger: {json.dumps(case.get('trigger') or {}, default=str)[:600]}",
             f"asset class: {case.get('asset_class')}"]
    for h in case.get("hypotheses") or []:
        lines.append(f"hypothesis {h.get('n')}: {h.get('text')} [{h.get('status')}]")
    lines.append("STEPS SO FAR:")
    for s in steps:
        if s.get("kind") != "tool":
            continue
        lines.append(f"- {s.get('tool')}({json.dumps(s.get('args') or {})}) -> {'ok' if s.get('ok') else 'FAILED'}: {s.get('summary')}")
    lines.append("EVIDENCE:")
    for e in evidence:
        tag = "CATALYST CANDIDATE" if e.get("role") == "catalyst" else e.get("role")
        lines.append(f"- [{e.get('id')}] {tag}: {e.get('claim')} ({e.get('source_key')}, {e.get('at') or ''})")
    lines.append("Choose the next tool call, or conclude.")
    return "\n".join(lines)


def payload(case: dict[str, Any], steps: list[dict[str, Any]], evidence: list[dict[str, Any]], specs: list[dict[str, Any]]) -> dict[str, Any]:
    """The intel.think job payload (both answering styles in one)."""
    user = transcript(case, steps, evidence)
    cands = [int(e["id"]) for e in evidence if e.get("role") == "catalyst" and e.get("id") is not None]
    return {"system": SYSTEM, "user": user, "text": user, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
            "tools": openai_tools(specs), "schema": action_schema([s["name"] for s in specs], cands), "prompt_version": PROMPT_VERSION,
            "purpose": "intel.think"}


def _clean_text(v: Any, n: int = 300) -> str:
    t = str(v or "").strip()[:n]
    return "" if DIGIT.search(t) else t


def validate(output: Any, specs: list[dict[str, Any]], *, done: set[str] | None = None, candidates: set[int] | None = None) -> dict[str, Any]:
    """The cleaned action, or ValueError. Accepts the structured shape, or a raw tool call {"name", "arguments"} from native calling."""
    from app.intel.tools_adapter import check_args

    if not isinstance(output, dict):
        raise ValueError("the answer must be an object")
    if "name" in output and "action" not in output:  # a native tool call
        args = output.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError as e:
                raise ValueError("tool arguments are not JSON") from e
        output = ({"action": "conclude", **(args or {})} if output["name"] == "conclude"
                  else {"action": "call", "tool": output["name"], "args": args or {}})
    act = output.get("action")
    if act == "call":
        by = {s["name"]: s for s in specs}
        name = str(output.get("tool") or "")
        if name not in by:
            raise ValueError(f"tool {name!r} was not offered")
        args = output.get("args") or {}
        bad = check_args(by[name], args)
        if bad:
            raise ValueError(f"{name}: {bad}")
        sig = name + json.dumps(args, sort_keys=True)
        if done is not None and sig in done:
            raise ValueError(f"{name} was already called with these arguments")
        return {"action": "call", "tool": name, "args": args, "why": _clean_text(output.get("why"))}
    if act == "conclude":
        cid = output.get("catalyst_evidence")
        if cid is not None:
            try:
                cid = int(cid)
            except (TypeError, ValueError) as e:
                raise ValueError("catalyst_evidence must be an evidence id or null") from e
            if candidates is not None and cid not in candidates:
                raise ValueError(f"evidence {cid} is not a catalyst candidate (a primary release before the move)")
        hyps = []
        for h in (output.get("hypotheses") or [])[:6]:
            if isinstance(h, dict) and _clean_text(h.get("text"), 200):
                hyps.append({"text": _clean_text(h.get("text"), 200), "status": h.get("status") if h.get("status") in ("supported", "refuted", "unknown") else "unknown",
                             "evidence": [int(x) for x in (h.get("evidence") or []) if isinstance(x, int)][:10]})
        conf = output.get("confidence") if output.get("confidence") in ("low", "medium", "high") else "low"
        return {"action": "conclude", "catalyst_evidence": cid, "hypotheses": hyps, "confidence": conf, "summary": _clean_text(output.get("summary"), 400)}
    raise ValueError("action must be call or conclude")


def numbers_in(text: str) -> list[str]:
    return [m.group(0).lstrip("+-−$").rstrip("%").replace(",", "") for m in NUM.finditer(text or "")]


def new_numbers(polished: str, verified: str) -> list[str]:
    """Figures in a model's re-wording that the verified text does not contain ([] = none: the polish may be used)."""
    have = set(numbers_in(verified))
    return [n for n in numbers_in(polished) if n not in have]
