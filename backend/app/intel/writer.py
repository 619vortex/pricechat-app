"""CREATE with evidence (owner, 2026-12-18: "Evidence-grounded AI writing, strong headlines and verified claims"; "actual AI-powered
original financial reporting, not ... merely deterministic templates").

The model writes the post; it never writes a figure. It is given the case (question, what each hypothesis came to, the catalyst or "no
confirmed catalyst" and what was searched) and a FACTS table built from the evidence: every number the investigation read, each with an
id, how it is written and what it measures, plus the dates it was measured on. It answers with a headline and a short body in which every
figure, date and number is a placeholder {id}. Then:

  1. validate(): the text outside the placeholders holds no digit, number word, month name, forecast / advice wording or unknown
     placeholder, and only the comparatives the EVIDENCE supports (`allowed_comparatives`). This matters: the figures gate allows the
     comparatives, number words and months a Finding's own templates contain, so a model-written template must be checked here first,
     or the model's words would authorise themselves. Causal wording ("because", "driven by", ...) is allowed only next to the verified
     catalyst's own placeholder; without one, the text may not claim a cause.
  2. finding(): the text becomes a Finding whose numbers are the evidence's own, each with its recipe, so discovery.evaluate runs the SAME
     figures gate and fresh-read fact check as every template. A draft exists only if it passes.

The template writer's draft is kept beside it (investigate.write_pass adds the AI draft as a second draft of the case), so the two can be
compared. Nothing here publishes.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from typing import Any

from app.growth import factcheck as FC
from app.growth import fmt
from app.growth import gate
from app.growth.findings import Finding, chart, n

PROMPT_VERSION = "write-1"
MAX_HEADLINE = 110
MAX_TEXT = gate.MAX_LEN
PLACE = re.compile(r"\{([a-z][a-z0-9_]{0,30})\}")  # the Finding's own pattern (growth.findings.PLACEHOLDER): what validates is what fills
CAUSAL = re.compile(r"\b(because|due to|driven by|on news|amid|thanks to|in response to|triggered by|sparked by|after the|following the|on the back of|"
                    r"as investors|as traders|fuelled by|fueled by)\b", re.I)
MORE = re.compile(r"\b(surpass\w*|exceed\w*|outpac\w*|outperform\w*|outstrip\w*|overtak\w*|above|higher than|more than|bigger than|larger than|"
                  r"greater than|ahead of|tops|topp\w*)\b", re.I)
LESS = re.compile(r"\b(below|under|lower than|less than|smaller than|trail\w*|lag\w*|behind|short of|underperform\w*)\b", re.I)
HYPE = re.compile(r"\b(insane|crazy|massive|huge|explod\w*|moon\w*|skyrocket\w*|to the moon|bloodbath|carnage|panic|euphori\w*|shock\w*|stun\w*)\b", re.I)

SYSTEM = (
    "You are Price Chat's markets reporter. You write ONE short Telegram post about an investigation that is already finished: the facts "
    "are verified, your job is to find the story in them and tell it plainly.\n"
    "Rules, all of them checked by code:\n"
    "- Every figure, date, period and number comes ONLY from the FACTS list, written as its placeholder, e.g. {pct} or {e12}, in the "
    "headline as much as the body. Never type a digit, a number word (two, half, double, billion, dozen...), a year or a month name "
    "yourself: write {day}, not the date; {ratio}, not 6.5x. If no fact holds a figure you want, leave the figure out.\n"
    "- Length: the whole post, once the placeholders are filled with what they read, at most 240 characters; the headline at most 90. "
    "Two or three short sentences. Cut, don't cram.\n"
    "- Don't explain or editorialise ('this is unusual because', 'driven by', 'this compares'): state the facts and let them speak.\n"
    "- Each figure appears ONCE in the whole post: the headline carries the most striking one, the body adds what the headline does not.\n"
    "- Write like a sharp financial journalist: company and market names, never tickers; the measure the fact names (revenue is not "
    "profit, 'earns' means profit); no labels like 'the period ended'. For a direction, prefer the {id_abs} version with rose / fell.\n"
    "- Use only facts that say something. The headline carries the single most surprising true thing; the body (one to three sentences) "
    "says why it is unusual (its own history), what moved with it or did not, and what the primary sources show.\n"
    "- The cause: if CATALYST says verified, you may name it only through its placeholder {catalyst}. If it says none confirmed, never "
    "suggest a cause; you may say that no official release or company filing explains it. If it says not applicable, do not discuss "
    "causes at all.\n"
    "- No forecasts or advice (will, could, expect, target, buy, sell, should), no hype words, no emojis, no hashtags, no questions.\n"
    "- Comparatives (biggest, highest, first since, record...) only from ALLOWED COMPARATIVES.\n"
    "- Plain English for a smart reader who is not a trader. Name the market as given.\n"
    "Example (facts {name}=Silver, {pct}=6.1%, {hrs}=4, {hsince}=Mar 2, 2026, {xname}=Gold, {xpct}=0.4%):\n"
    '  {"headline": "{name} jumps {pct} in {hrs} hours, its biggest run since {hsince}", "body": "{xname} barely moved, up {xpct} over '
    'the same hours, so this was not a broad metals bid. No official release or company filing explains it.", "angle": "..."}\n'
    'Answer with JSON only: {"headline": "...", "body": "...", "angle": "one line, no digits: why this matters"}'
)


def schema() -> dict[str, Any]:
    return {"type": "object", "required": ["headline", "body"], "additionalProperties": False,
            "properties": {"headline": {"type": "string", "maxLength": 200}, "body": {"type": "string", "maxLength": 600},
                           "angle": {"type": "string", "maxLength": 200}}}


# --- the facts table -------------------------------------------------------------------------------------------------------------------

LABEL = {"pct": "the move", "change_pct": "change over the window read", "z": "times the market's typical daily move (size against its "
         "own last 90 days)", "share": "share of past days with a bigger move", "price": "price", "last": "latest value", "level": "level"}


def _written(name: str, value: float, source: str) -> str:
    if name in ("pct", "change_pct"):
        return fmt.pct(value, signed=True)
    if name == "z":
        return f"{abs(value):.1f}"
    if name == "share":
        return fmt.pct(value, signed=False)
    if source in ("hyperliquid", "derived_hl") and name in ("price", "last", "level"):
        dp = 0 if abs(value) >= 1000 else 2 if abs(value) >= 1 else 4
        return f"${value:,.{dp}f}"
    dp = 0 if abs(value) >= 1000 else 2 if abs(value) >= 1 else 4
    return f"{value:,.{dp}f}"


def _series_name(key: str) -> str:
    from app.intel.investigate import SERIES_NAME

    sk = ":".join(key.split(":")[:2])
    got = SERIES_NAME.get(sk) or SERIES_NAME.get(key)
    return (got[0] if isinstance(got, (tuple, list)) else got) if got else key


def facts(t: dict[str, Any], ev: list[Any], base: Finding | None) -> tuple[dict[str, dict[str, Any]], dict[str, str], list[dict[str, str]]]:
    """(numbers, words, table). numbers / words are the Finding's; table is what the model sees: id, how it reads, what it means."""
    numbers: dict[str, dict[str, Any]] = dict(base.numbers) if base else {}
    words: dict[str, str] = dict(base.words) if base else {}
    words.setdefault("name", str(t.get("name") or t.get("subject") or ""))
    covered = {round(float(v["value"]), 6) for v in numbers.values() if isinstance(v.get("value"), (int, float)) and v.get("check")}
    for e in ev:
        if e.kind != "number" or e.value is None or not e.recipe:
            continue
        try:
            name = json.loads(e.why or "{}").get("name") or ""
        except json.JSONDecodeError:
            name = ""
        if round(float(e.value), 6) in covered:
            continue
        key = f"e{e.id}"
        what = _series_name(e.claim.split(": ")[0])
        numbers[key] = FC.checked(n(e.value, _written(name, float(e.value), e.source_key), f"{what}: {LABEL.get(name, name)}"), e.recipe)
        covered.add(round(float(e.value), 6))
    for k, v in list(numbers.items()):
        txt = str(v.get("text") or "")
        if txt[:1] in "+-\u2212" and re.search(r"\d", txt) and not FC.is_label(v):
            numbers[f"{k}_abs"] = {**v, "text": txt[1:], "label": f"{v.get('label', '')} (without its sign: the words must give the direction)"}
    table = []
    for k, v in numbers.items():
        table.append({"id": k, "reads": str(v["text"]), "means": str(v.get("label") or "")})
    for k, v in words.items():
        if k not in ("catalyst",) and not re.search(r"\d", str(v)):
            table.append({"id": k, "reads": str(v), "means": "a name or word you may use"})
    return numbers, words, table


def allowed_comparatives(base: Finding | None, ev: list[Any]) -> list[str]:
    """Only what the evidence supports: the detector's own (base.comparatives and its templates) and "biggest" when a history read says no
    bigger move happened over a stated span."""
    out = set(c.lower() for c in (base.comparatives if base else []))
    if base:
        for tpl in base.templates:
            out |= {c.lower() for c in gate.COMPARATIVES.findall(base.fill(tpl))}
    for e in ev:
        try:
            st = (json.loads(e.why or "{}").get("stats") or {}) if e.kind == "number" else {}
        except json.JSONDecodeError:
            st = {}
        if st.get("since") or st.get("history_from"):
            out.add("biggest")
    return sorted(out)


def payload(case: Any, ev: list[Any], base: Finding | None, base_text: str = "", retry: dict[str, Any] | None = None,
            lessons: list[dict[str, str]] | None = None) -> dict[str, Any]:
    t = case.trigger or {}
    numbers, words, table = facts(t, ev, base)
    cat = case.catalyst or {}
    if cat.get("status") != "verified" and t.get("kind") not in ("move", "crowding", "cross", "filing"):
        catline = "not applicable (a statistic, not a move): say nothing about causes or releases"
    elif cat.get("status") == "verified":
        catline = f"verified: {cat.get('title') or cat.get('source')} ({cat.get('url', '')}); refer to it only as {{catalyst}}"
    else:
        catline = ("none confirmed; searched: " + ", ".join(cat.get("searched") or [])) if cat else "not applicable (a statistic, not a move)"
    hyps = "; ".join(f"{h['text']} -> {h.get('status', 'open')}" for h in (case.hypotheses or []))
    comps = allowed_comparatives(base, ev)
    leads = [e.claim for e in ev if e.kind in ("filing", "release") and e.role in ("catalyst", "context")][:6]
    user = "\n".join([
        f"QUESTION: {case.question}",
        f"MARKET / SUBJECT: {words.get('name')} ({t.get('kind')}, {t.get('detector')})",
        f"HYPOTHESES: {hyps}",
        f"CATALYST: {catline}",
        "PRIMARY-SOURCE ITEMS READ: " + (" | ".join(leads) if leads else "none"),
        "ALLOWED COMPARATIVES: " + (", ".join(comps) if comps else "none"),
        "FACTS (use as {id}):",
        *[f"  {{{r['id']}}} reads \"{r['reads']}\": {r['means']}" for r in table],
        f"THE PLAIN TEMPLATE VERSION (beat it, keep it true): {base_text}" if base_text else "",
    ])
    if lessons:  # LEARN: the editor's own recent decisions on posts like this one (investigate.lessons)
        user += "\n\nTHE EDITOR'S RECENT DECISIONS (learn the taste; never reuse their figures):\n" + "\n".join(
            f"- {'APPROVED' if x['verdict'] == 'good' else 'REJECTED'}: \"{x['text'][:300]}\"" + (f" (editor: {x['reason'][:200]})" if x.get("reason") else "")
            for x in lessons)
    if retry:
        user += ("\n\nYOUR PREVIOUS ANSWER WAS REFUSED by the checks:\n" + "\n".join(f"- {p}" for p in retry.get("problems") or [])
                 + f"\nIt was: {retry.get('text', '')}\nWrite it again with every figure, date and period as a placeholder from FACTS.")
    return {"system": SYSTEM, "user": user, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
            "tools": [], "schema": schema(), "prompt_version": PROMPT_VERSION, "mode": "write", "text": f"write case {case.id}: {case.question}"[:300]}


# --- validation ------------------------------------------------------------------------------------------------------------------------


STAT_CAUSE = re.compile(r"\b(catalyst|official release|company filing|filing explains|release explains|no release)\b", re.I)
META = re.compile(r"\b(this compares|the (single )?period (ended|to)|this (shows|means|marks|is notable)|it is worth)\b", re.I)


def validate(out: Any, numbers: dict[str, Any], words: dict[str, str], comps: list[str], catalyst_verified: bool,
             event: bool = True) -> tuple[str, str, list[str]]:
    """(headline, template text, problems). The template is headline + body with {id} placeholders; [] problems = usable."""
    probs: list[str] = []
    if not isinstance(out, dict):
        return "", "", ["not a JSON object"]
    head = re.sub(r"\s+", " ", str(out.get("headline") or "")).strip().rstrip(".")
    body = re.sub(r"\s+", " ", str(out.get("body") or "")).strip()
    if not head or not body:
        return "", "", ["headline and body are both required"]
    tpl = f"{head}. {body}"
    bare = PLACE.sub(" ", tpl)
    if "{" in bare or "}" in bare:
        probs.append("a placeholder that is not a fact id (ids are lowercase, as listed)")
    if re.search(r"\d", bare):
        probs.append("a digit typed outside the facts")
    for rx, what in ((gate.NUMBER_WORDS, "number word"), (gate.MONTH_WORDS, "month name")):
        for w in {w.lower() for w in rx.findall(bare)}:
            probs.append(f"{what} '{w}' typed outside the facts")
    pred = {p.lower() for p in gate.PREDICTION.findall(bare)}
    if pred:
        probs.append("forecast or advice wording: " + ", ".join(sorted(pred)))
    hype = {h.lower() for h in HYPE.findall(bare)}
    if hype:
        probs.append("hype wording: " + ", ".join(sorted(hype)))
    for c in {c.lower() for c in gate.COMPARATIVES.findall(bare)}:
        if c not in comps and c.replace("-", " ") not in comps:
            probs.append(f"comparative '{c}' is not supported by the evidence")
    names = PLACE.findall(tpl)
    twice = sorted({x for x in names if x in numbers and not FC.is_label(numbers[x])
                    and sum(1 for y in names if y == x or y == x.removesuffix("_abs") or y == x + "_abs") > 1})
    if twice:
        probs.append("a figure repeated: " + ", ".join("{" + x + "}" for x in twice) + " (each figure once)")
    if not event and STAT_CAUSE.search(bare):
        probs.append("a statistic, not a move: no catalyst or release talk")
    if META.search(bare):
        probs.append("commentary about the post itself: " + META.search(bare).group(0))
    unknown = sorted({x for x in names if x not in numbers and x not in words})
    if unknown:
        probs.append("unknown facts: " + ", ".join(unknown))
    if not any(x in numbers and not FC.is_label(numbers[x]) for x in names):
        probs.append("no figure from the facts (a date alone is not one)")
    if CAUSAL.search(bare) and not (catalyst_verified and "{catalyst}" in tpl):
        probs.append("a cause is claimed without the verified catalyst")
    if "?" in tpl or "#" in tpl or re.search(r"[\U0001F300-\U0001FAFF]", tpl):
        probs.append("questions, hashtags and emojis are not used")
    probs += comparison_problems(tpl, numbers)
    filled = PLACE.sub(lambda m: str((numbers.get(m.group(1)) or {}).get("text") or words.get(m.group(1), "")), tpl)
    if len(filled) > MAX_TEXT:
        probs.append(f"the post is {len(filled)} characters once filled (limit {MAX_TEXT}): cut a sentence")
    filled_head = PLACE.sub(lambda m: str((numbers.get(m.group(1)) or {}).get("text") or words.get(m.group(1), "")), head)
    if len(filled_head) > MAX_HEADLINE:
        probs.append(f"headline {len(filled_head)} characters (limit {MAX_HEADLINE})")
    return head, tpl, probs


def comparison_problems(tpl: str, numbers: dict[str, Any]) -> list[str]:
    """A comparison word between two figures must agree with their values: '{v} surpassing {then}' needs v > then. The fact check proves
    each figure; this proves the sentence's claim about them (seen 2026-12-18: 3.625% "surpassing" 3.665%)."""
    out = []
    for sent in re.split(r"(?<=[.;:])\s+", tpl):
        for rx, more in ((MORE, True), (LESS, False)):
            for m in rx.finditer(sent):
                before = [x for x in PLACE.findall(sent[: m.start()]) if x in numbers and not FC.is_label(numbers[x])]
                after = [x for x in PLACE.findall(sent[m.end():]) if x in numbers and not FC.is_label(numbers[x])]
                if not before or not after:
                    continue
                a, b = before[-1], after[0]
                if _unit(numbers[a]) != _unit(numbers[b]):
                    continue
                va, vb = abs(float(numbers[a]["value"])), abs(float(numbers[b]["value"]))
                if (more and va <= vb) or (not more and va >= vb):
                    out.append(f"'{m.group(0)}' compares {numbers[a]['text']} with {numbers[b]['text']}, which says the opposite")
    return out


def _unit(v: dict[str, Any]) -> str:
    t = str(v.get("text") or "")
    return "pct" if "%" in t else "money" if "$" in t else "ratio" if re.search(r"\dx\b", t) else "pts" if "point" in t else "plain"


def capitalised(tpl: str, words: dict[str, str]) -> tuple[str, dict[str, str]]:
    """A sentence that starts with a lowercase name ('coffee ...') gets a capitalised copy of the word."""
    words = dict(words)

    def cap(m: re.Match[str]) -> str:
        k = m.group(2)
        w = words.get(k)
        if not w or not w[:1].islower():
            return m.group(0)
        words[k + "_cap"] = w[:1].upper() + w[1:]
        return m.group(1) + "{" + k + "_cap}"
    return re.sub(r"(^|[.!]\s+)\{([A-Za-z]\w*)\}", cap, tpl), words


def finding(case: Any, base: Finding | None, numbers: dict[str, Any], words: dict[str, str], tpl: str, comps: list[str], *,
            chart_spec: dict[str, Any] | None = None, as_of: date | None = None, sources: list[str] | None = None) -> Finding:
    """The model's text as a Finding over the evidence's own numbers (recipes attached), for discovery.evaluate."""
    t = case.trigger or {}
    tpl, words = capitalised(tpl, words)
    used = set(PLACE.findall(tpl))
    keep = set(base.numbers) | set(base.words) if base is not None else set()  # the chart's own text may use them
    nums = {k: v for k, v in numbers.items() if k in used or k in keep}
    wds = {k: v for k, v in words.items() if k in used or k in keep}
    if base is not None:
        import dataclasses

        return dataclasses.replace(base, key=f"{base.key}:ai", templates=[tpl], numbers=nums, words=wds, comparatives=comps,
                                   notes=[*base.notes, f"writer:{PROMPT_VERSION}"])
    day = as_of or datetime.now(timezone.utc).date()
    srcs = sources or list(t.get("sources") or [])
    ch = chart_spec or chart("move_card", str(t.get("name") or t.get("subject") or "Market"), "Price Chat investigation", [],
                             sources=srcs, as_of=day)
    return Finding(key=f"inv:{case.key}:ai", format="extremes", detector=str(t.get("detector") or t.get("kind") or "investigation"),
                   subject=str(t.get("subject") or ""), headline=str(case.question or "")[:200], numbers=nums, words=wds, templates=[tpl],
                   window=str(t.get("at") or t.get("t_move") or ""), series=[], sources=srcs, as_of=day,
                   calculation="; ".join(f"{k} = {v.get('value')} ({v.get('label')})" for k, v in nums.items())[:500],
                   rarity=min(1.0, float(t.get("score") or 50) / 100), chart=ch, comparatives=comps, catalyst=dict(case.catalyst or {}),
                   notes=[f"writer:{PROMPT_VERSION}", f"family:{t.get('kind')}"])
