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

import re
from datetime import date, datetime, timezone
from typing import Any

from app.growth import factcheck as FC
from app.growth import fmt
from app.growth import gate
from app.growth import sources as src
from app.growth.findings import Finding, chart, n
from app.intel.tools_adapter import ev_meta

PROMPT_VERSION = "write-2"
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
    "profit: a company 'earns' or 'made' a profit; only revenue is 'taken in'; research is 'spent'); always say WHICH measure a company figure is; no labels like 'the period "
    "ended'. For a direction, prefer the {id_abs} version with rose / fell.\n"
    "- Each date or period appears ONCE too. Never comment on the figures ('this result', 'the single period', 'the gap has'): say what "
    "happened. A ratio reads '{ratio} as much as', never '{ratio} more than' or '{ratio} of'.\n"
    "- CONNECTIONS lists how related markets moved over the same window. They are measured co-movement or divergence, never a cause: "
    "'{cname} fell {cpct} the same day' is right; 'dragged down by', 'lifted', 'spilled over' are refused. Say two markets diverged or "
    "moved together only where CONNECTIONS says so, with that market's figure in the same sentence.\n"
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
         "own last 90 days)", "share": "share of past days with a bigger move", "price": "price", "last": "latest value", "level": "level",
         "bp": "change in the yield over the same window", "same": "share of recent windows in which it moved the same way as the market in question"}


def _written(name: str, value: float, source: str) -> str:
    if name in ("pct", "change_pct"):
        return fmt.pct(value, signed=True)
    if name == "bp":
        return f"{'+' if value > 0 else fmt.MINUS if value < 0 else ''}{abs(value):.0f} basis point" + ("" if round(abs(value)) == 1 else "s")
    if name == "same":
        return f"{value:.0f}%"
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
    from app.intel.investigate import related_name

    return related_name(key)


def known_names() -> dict[str, str]:
    """Ticker -> the name a reader knows, from the tables the detectors and the market lane already use (a ticker that IS the name, like
    AMD or XRP, is left out; META and UBER are tickers, Meta and Uber names)."""
    from app.growth.detectors.common import NAMES
    from app.growth.detectors.primary import SHORT
    from app.newsdesk import marketlane as ml

    out = {**NAMES, **SHORT}
    out.update({k: i.name for k, i in ml.INSTRUMENTS.items() if i.cls in ("stocks", "crypto") and k not in out and k != "SPX"})
    return {k: v for k, v in out.items() if v != k and "(" not in v}


def subject_name(t: dict[str, Any]) -> str:
    """What {name} may say: the trigger's own name, with a ticker turned into the company's or market's name. "" for a subject that is an
    internal key (AVGO-INTC, ecb:EXR..., us-prices): the model is not offered one."""
    from app.growth.detectors import market as M

    raw = str(t.get("name") or t.get("subject") or "")
    if raw in M.MARKETS:
        return str(M.MARKETS[raw][0])
    got = known_names().get(raw)
    if got:
        return got
    return raw if t.get("name") else ("" if re.search(r"[-:/]", raw) else raw)


TICKER_IN_LABEL = re.compile(r"\b[A-Z]{2,5}\b")


def _means(label: str, names: dict[str, str]) -> str:
    """A fact's label as the model reads it: names for tickers, plain words for the detectors' own shorthand."""
    return TICKER_IN_LABEL.sub(lambda m: names.get(m.group(0), m.group(0)), label).replace(" rnd,", " research and development spending,")


def facts(t: dict[str, Any], ev: list[Any], base: Finding | None) -> tuple[dict[str, dict[str, Any]], dict[str, str], list[dict[str, str]]]:
    """(numbers, words, table). numbers / words are the Finding's; table is what the model sees: id, how it reads, what it means."""
    numbers: dict[str, dict[str, Any]] = dict(base.numbers) if base else {}
    words: dict[str, str] = dict(base.words) if base else {}
    if "name" not in words and subject_name(t):
        words["name"] = subject_name(t)
    if base and "span" not in words and any(re.search(r"\bone quarter\b", x) for x in base.templates):
        words["span"] = "one quarter"  # the model may not type "quarter" (a number word), and the figure misleads without it
    covered = {round(float(v["value"]), 6) for v in numbers.values() if isinstance(v.get("value"), (int, float)) and v.get("check")}
    for e in ev:
        if e.kind != "number" or e.value is None or not e.recipe:
            continue
        m = ev_meta(e)
        name = str(m.get("name") or "")
        skey = e.claim.split(": ")[0]
        if skey.startswith("fred:DGS") and name in ("pct", "change_pct") or skey.startswith("cot:") and name == "change_pct":
            continue  # the percent change OF a yield, or of a net position that can change sign, reads as something it is not
        if round(float(e.value), 6) in covered:
            continue
        key = f"e{e.id}"
        what = _series_name(skey)
        lab = LABEL.get(name, name)
        if name == "change_pct" and skey.startswith(("fred:", "ecb:", "bls:", "eia:")):
            lab = "change from the reading just before it only (not over any longer period)"
        numbers[key] = {**FC.checked(n(e.value, _written(name, float(e.value), e.source_key), f"{what}: {lab}"), e.recipe), "source": e.source_key}
        rel = (m.get("stats") or {}).get("rel")
        if rel:
            numbers[key]["relation"] = rel
        covered.add(round(float(e.value), 6))
    for k, v in list(numbers.items()):
        txt = str(v.get("text") or "")
        if txt[:1] in "+-\u2212" and re.search(r"\d", txt) and not FC.is_label(v):
            numbers[f"{k}_abs"] = {**v, "text": txt[1:], "label": f"{v.get('label', '')} (without its sign: the words must give the direction)"}
    table = []
    names = known_names()
    for k, v in numbers.items():
        table.append({"id": k, "reads": str(v["text"]), "means": _means(str(v.get("label") or ""), names)})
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
        st = (ev_meta(e).get("stats") or {}) if e.kind == "number" else {}
        if st.get("since") or st.get("history_from"):
            out.add("biggest")
    return sorted(out)


def is_event(t: dict[str, Any], cat: dict[str, Any]) -> bool:
    """A move, a release or a filing: causes may be discussed. False for a statistic from its primary source."""
    return t.get("kind") in ("move", "release", "crowding", "cross", "filing") or t.get("family") == "market" or cat.get("status") == "verified"


def must_say_unconfirmed(base: Finding | None, cat: dict[str, Any]) -> bool:
    """discovery.catalyst_problems refuses an unexplained market move that does not say so: tell the model first."""
    return base is not None and "family:market" in base.notes and cat.get("status") == "none confirmed"


def payload(case: Any, ev: list[Any], base: Finding | None, base_text: str = "", retry: dict[str, Any] | None = None,
            lessons: list[dict[str, str]] | None = None) -> dict[str, Any]:
    t = case.trigger or {}
    numbers, words, table = facts(t, ev, base)
    cat = case.catalyst or {}
    if not is_event(t, cat):
        catline = "not applicable (a statistic, not a move): say nothing about causes or releases"
    elif cat.get("status") == "verified":
        catline = f"verified: {cat.get('title') or cat.get('source')} ({cat.get('url', '')}); refer to it only as {{catalyst}}"
    else:
        catline = ("none confirmed; searched: " + ", ".join(cat.get("searched") or [])
                   + ("; the body must contain the words 'no confirmed catalyst'" if must_say_unconfirmed(base, cat) else "")) if cat else "not applicable (a statistic, not a move)"
    hyps = "; ".join(f"{h['text']} -> {h.get('status', 'open')}" for h in (case.hypotheses or []))
    comps = allowed_comparatives(base, ev)
    leads = [e.claim for e in ev if e.kind in ("filing", "release") and e.role in ("catalyst", "context")][:6]
    user = "\n".join([
        f"QUESTION: {case.question}",
        f"MARKET / SUBJECT: {words.get('name') or (base.headline if base else t.get('subject'))} ({t.get('kind')}, {t.get('detector')})",
        f"HYPOTHESES: {hyps}",
        f"CATALYST: {catline}",
        "PRIMARY-SOURCE ITEMS READ: " + (" | ".join(leads) if leads else "none"),
        "CONNECTIONS (same window, measured; never a cause): " + (connections_line(ev) or "none measured"),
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


def connections_line(ev: list[Any]) -> str:
    from app.intel.investigate import connections, related_name

    said = {"together": "moved the same way, as it usually does", "opposite": "moved the opposite way, as it usually does",
            "diverged": "DIVERGED from its usual pattern", "unlinked": "no stable link: context only", "quiet": "barely moved for it",
            "main_quiet": "moved while the market in question barely did"}
    return "; ".join(f"{related_name(c['key'])} {said[c['rel']]}" for c in connections(ev) if c["rel"] in said)


STAT_CAUSE = re.compile(r"\b(catalyst|official release|company filing|filing explains|release explains|no release)\b", re.I)
# commentary about the figures instead of the story. Placeholders are blanked before this runs: "The {qend} figure is" reads "The   figure is"
META = re.compile(r"\b(this compares|the (single )?period (ended|to)|this (shows|means|marks|is notable)|it is worth|"
                  r"this (single |one )?(period|result|statistic|figure|comparison|number|total)|"
                  r"the (single )?\s*(period|figure|result|statistic)(?='s\b|\s+(is|was|stands|exceeds|generated|earned|covers|beats|tops|hit)\b))", re.I)
EARN = re.compile(r"\bearn(s|ed|ing)?\b", re.I)
TAKE_IN = re.compile(r"\b(took|takes?|taken|taking) in\b", re.I)
VERB_MEASURE = ((EARN, "profit", "say what the company made, or name the measure"), (TAKE_IN, "revenue", "only revenue is taken in"))
CHANGE = re.compile(r"\b(change|move)\b", re.I)
MEASURES = (("profit", re.compile(r"\b(profits?|net income|earnings)\b", re.I)), ("revenue", re.compile(r"\b(revenues?|sales)\b", re.I)),
            ("spending", re.compile(r"\b(spent|spending|research|rnd|buybacks?|buying back|repurchas\w*|outlays)\b", re.I)))
SAYS = {"profit": re.compile(r"\b(profits?|net income|earn\w*)\b", re.I), "revenue": re.compile(r"\b(revenues?|sales)\b", re.I)}
RATIO_MORE = re.compile(r"\{([a-z][a-z0-9_]*)\}\s+(?:(?:\w+\s+)?(?:more|larger|bigger|higher|greater)(?:\s+than)?\b|of\b)", re.I)
# one market acting on another: co-movement is measured, a cause never is, whatever else the text names
MARKET_CAUSE = re.compile(r"\b(dragg\w*|lift(s|ed|ing)|weigh(s|ed|ing)? on|spill\w*|contagion|in sympathy|pull(s|ed|ing) (it|them|down|up)|"
                          r"push(es|ed|ing) (it|them|down|up)|boost(s|ed|ing)|fuel(s|led|ed|ling)|led (it|them) (higher|lower|down|up))\b", re.I)
DIVERGED = re.compile(r"\b(diverg\w*|decoupl\w*|split from|broke (from|with)|parted|against (its|their|the) usual|unusually)\b", re.I)
TOGETHER = re.compile(r"\b(in step|in tandem|in lockstep|moved together|alongside|as (it|they) usually (does|do)|as usual)\b", re.I)
RATE_ACTS = {"raise": re.compile(r"\b(rais(?:e|es|ed|ing)|hik(?:e|es|ed|ing)|increas(?:e|es|ed))\b[^.]{0,24}\brates?\b|\brate (?:hike|rise|increase)\b", re.I),
             "cut": re.compile(r"\b(cut|cuts|cutting|lower(?:s|ed)|trimm?(?:s|ed))\b[^.]{0,24}\brates?\b|\brate (?:cut|reduction)\b", re.I),
             "hold": re.compile(r"\b(hold|holds|held|keeps?|kept|paus(?:e|es|ed)|left)\b[^.]{0,24}\brates?\b|\brates? (?:on hold|unchanged)\b", re.I)}
BODIES = re.compile(r"\b(federal budget|federal government|the government|washington|the entire economy|the pentagon|wall street)\b", re.I)


def measure_of(text: str) -> str:
    """Which measure a label or sentence is about: the first one it names ("net profit per $100 of revenue" is profit), or ""."""
    hits = [(m.start(), k) for k, rx in MEASURES if (m := rx.search(text or ""))]
    return min(hits)[1] if hits else ""


def direction_problems(sent: str, numbers: dict[str, Any]) -> list[str]:
    """A change written with the opposite verb. The figures gate checks this for a signed percentage; the 2026-12-19 run wrote a ten-year
    yield that FELL 9 basis points as "rose 9 basis points", and every figure still recomputed."""
    out = []
    for m in PLACE.finditer(sent):
        v = numbers.get(m.group(1))
        if v is None or FC.is_label(v) or not float(v.get("value") or 0):
            continue
        val = float(v["value"])
        if val > 0 and not CHANGE.search(str(v.get("label") or "")):
            continue  # a level ("fell to $83.93") or an unsigned size
        before = PLACE.sub(" ", sent[:m.start()])
        last = max(((w.start(), up) for up, rx in ((True, gate.UP_WORDS), (False, gate.DOWN_WORDS)) for w in rx.finditer(before)), default=None)
        if last is not None and last[1] != (val > 0):
            out.append(f"{{{m.group(1)}}} is a {'rise' if val > 0 else 'fall'}, the sentence says the opposite")
    return out


def meaning_problems(tpl: str, numbers: dict[str, Any], words: dict[str, str], base_text: str = "") -> list[str]:
    """What the words claim ABOUT the figures, against what the evidence says they are (each of these passed the figures checks in the
    2026-12-18 runs): the measure, the name, a repeated date, the size of a ratio, a policy decision, a relation between two markets."""
    out: list[str] = []
    bare = PLACE.sub(" ", tpl)

    def text_of(m: re.Match[str]) -> str:
        return str((numbers.get(m.group(1)) or {}).get("text") or words.get(m.group(1), ""))
    filled = PLACE.sub(text_of, tpl)
    figs = [k for k in PLACE.findall(tpl) if k in numbers and not FC.is_label(numbers[k])]
    post = measure_of(base_text) or next((m for m in (measure_of(str(numbers[k].get("label") or "")) for k in figs) if m), "")
    sents = re.split(r"(?<=[.;])(?<!\b[A-Z]\.)\s+", tpl)  # "U.S. debt": an initial ends no sentence
    for sent in sents:
        for rx, means, instead in VERB_MEASURE:
            for m in rx.finditer(sent):
                near = [k for k in PLACE.findall(sent[m.end():]) if k in figs][:1] or [k for k in PLACE.findall(sent[:m.start()]) if k in figs][-1:]
                for k in near:
                    got = measure_of(str(numbers[k].get("label") or "")) or post
                    if got and got != means:
                        out.append(f"'{m.group(0)}' means {means}, but {{{k}}} is {got}: {instead}")
        out += direction_problems(sent, numbers)
        ids = [numbers[k] for k in PLACE.findall(sent) if k in numbers]
        rels = {str(v.get("relation") or "") for v in ids}
        if (d := DIVERGED.search(PLACE.sub(" ", sent))) and "diverged" not in rels:
            out.append(f"'{d.group(0)}' claims a divergence that was not measured for a figure in that sentence")
        if (d := TOGETHER.search(PLACE.sub(" ", sent))) and not rels & {"together"}:
            out.append(f"'{d.group(0)}' claims two markets move together, which was not measured for a figure in that sentence")
    if post in SAYS and base_text and not SAYS[post].search(filled):
        out.append(f"the text never says what the figures are: {post}")
    for tick, name in known_names().items():
        if len(tick) > 1 and re.search(rf"(?<![\w$]){re.escape(tick)}(?!\w)", filled):
            out.append(f"ticker '{tick}': write {name}")
    seen: dict[str, int] = {}
    for k in PLACE.findall(tpl):
        if k in numbers and FC.is_label(numbers[k]):
            seen[str(numbers[k]["text"])] = seen.get(str(numbers[k]["text"]), 0) + 1
    for txt, c in seen.items():
        if c > 1:
            out.append(f"the date '{txt}' is repeated: say it once")
    for m in RATIO_MORE.finditer(tpl):
        if m.group(1) in numbers and _unit(numbers[m.group(1)]) == "ratio":
            out.append(f"'{m.group(0)}' misstates a ratio: write '{{{m.group(1)}}} as much as'")
    for m in re.finditer(r"\bsince \{([a-z][a-z0-9_]*)\}", tpl):
        if re.search(r"\b(latest|now)\b", str((numbers.get(m.group(1)) or {}).get("label") or ""), re.I):
            out.append(f"'since {{{m.group(1)}}}': that is the latest period, not when it began")
    if m2 := MARKET_CAUSE.search(bare):
        out.append(f"'{m2.group(0)}' says one thing moved another: only co-movement is measured")
    known = base_text + " " + " ".join(words.values())
    for act, rx in RATE_ACTS.items():
        if (m3 := rx.search(filled)) and not rx.search(known):
            out.append(f"'{m3.group(0)}' is a policy decision ({act}) the facts do not state")
    for b in {x.lower() for x in BODIES.findall(filled)}:
        if b not in known.lower():
            out.append(f"'{b}' is not what the facts measure")
    if "span" in words and "{span}" not in tpl and "quarter" not in bare.lower():
        out.append("the larger figure is a single quarter's: say 'in {span}'")
    if re.search(r"(?<!\bin )\{span\}", tpl, re.I):
        out.append("{span} is used only as 'in {span}', after the figure")
    for sent in sents:
        words_left = {w for w in re.findall(r"\b[a-z]+\b", PLACE.sub(" ", sent))} - {"vs", "versus", "and", "to", "of", "in", "the", "a"}
        if not words_left and re.search(r"\w", sent):
            out.append(f"'{sent.strip()}' is not a sentence")
    return out


def validate(out: Any, numbers: dict[str, Any], words: dict[str, str], comps: list[str], catalyst_verified: bool,
             event: bool = True, *, base_text: str = "", say_unconfirmed: bool = False) -> tuple[str, str, list[str]]:
    """(headline, template text, problems). The template is headline + body with {id} placeholders; [] problems = usable."""
    probs: list[str] = []
    if not isinstance(out, dict):
        return "", "", ["not a JSON object"]
    head = re.sub(r"\s+", " ", str(out.get("headline") or "")).strip().rstrip(".")
    body = re.sub(r"\s+", " ", str(out.get("body") or "")).strip()
    if not head or not body:
        return "", "", ["headline and body are both required"]
    if not event:  # a whole sentence of catalyst talk on a statistic, with no figure in it: cut, not refused (removing it adds no claim)
        body = " ".join(x for x in re.split(r"(?<=[.!])\s+", body) if PLACE.search(x) or not STAT_CAUSE.search(x)) or body
    tpl = f"{head}. {body}".strip()
    if say_unconfirmed and "no confirmed catalyst" not in tpl.lower():
        probs.append("the move has no confirmed catalyst: the text must contain the words 'no confirmed catalyst'")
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
    probs += comparison_problems(tpl, numbers) + meaning_problems(tpl, numbers, words, base_text)
    filled = PLACE.sub(lambda m: str((numbers.get(m.group(1)) or {}).get("text") or words.get(m.group(1), "")), tpl)
    if len(filled) > MAX_TEXT:
        probs.append(f"the post is {len(filled)} characters once filled (limit {MAX_TEXT}): cut a sentence")
    filled_head = PLACE.sub(lambda m: str((numbers.get(m.group(1)) or {}).get("text") or words.get(m.group(1), "")), head)
    if len(filled_head) > MAX_HEADLINE:
        probs.append(f"headline {len(filled_head)} characters (limit {MAX_HEADLINE})")
    return head, tpl, probs


def filled(tpl: str, numbers: dict[str, Any], words: dict[str, str]) -> str:
    """A template as a person reads it; an id the facts don't hold stays visible as "[id?]"."""
    return PLACE.sub(lambda m: str((numbers.get(m.group(1)) or {}).get("text") or words.get(m.group(1)) or f"[{m.group(1)}?]"), tpl)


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

        srcs = list(base.sources)  # a figure from another source brings that source into the licence gate
        srcs += sorted({src.canonical(v["source"]) for k, v in nums.items() if k in used and v.get("source")} - {src.canonical(x) for x in srcs})
        return dataclasses.replace(base, sources=srcs, key=f"{base.key}:ai", templates=[tpl], numbers=nums, words=wds, comparatives=comps,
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


# --- which draft is the case's post ----------------------------------------------------------------------------------------------------


MAX_FIGURES = 6  # more than this in one AI post reads as a table without the table
TIGHTER = 0.85  # an AI draft with no new figure must be at least this much shorter than the template
# what a template says about its figures that a rewrite may not lose (the figure would still be right, the sentence would not)
QUALIFIERS = (("that the figure is revenue", re.compile(r"\brevenues?\b|\bsales\b", re.I)), ("that the figure is profit", re.compile(r"\bprofits?\b|\bnet income\b|\bearn", re.I)),
              ("that the figure is one quarter's", re.compile(r"\bquarter", re.I)), ("the inflation adjustment", re.compile(r"\binflation|today's dollars|\breal\b|\badjusted", re.I)),
              ("that no catalyst was confirmed", re.compile(r"no confirmed catalyst|no official release|no company filing", re.I)),
              ("which rate it is", re.compile(r"reference rate|noon rate", re.I)), ("that it is a perpetual", re.compile(r"\bperp", re.I)))


def _figures(rows: list[dict[str, Any]] | None) -> set[float]:
    return {round(abs(float(r.get("value") or 0)), 4) for r in rows or [] if r.get("method") != "label"}


def choose(template: Any, ai: Any) -> tuple[str, str]:
    """("template" | "ai" | "", why): which of a case's two drafts is its post. Fixed rules in order, on drafts ALREADY verified by the same
    gate: this only picks between two true texts, it can never pass one the gate refused. Arguments are InvDraft-like (body, verified,
    blocked_by, numbers) or None."""
    t_ok, a_ok = bool(template is not None and template.verified), bool(ai is not None and ai.verified)
    if not t_ok and not a_ok:
        return "", "no verified draft"
    if not a_ok:
        return "template", "the AI draft was refused" if ai is not None else "no AI draft"
    if not t_ok:
        return "ai", "the only verified draft"
    extra = sorted(set(ai.blocked_by or []) - set(template.blocked_by or []))
    if extra:
        return "template", "the AI draft also needs rights to " + ", ".join(extra)
    for what, rx in QUALIFIERS:
        if rx.search(template.body) and not rx.search(ai.body):
            return "template", "the AI draft dropped " + what
    fa, ft = _figures(ai.numbers), _figures(template.numbers)
    if len(fa) > MAX_FIGURES:
        return "template", f"the AI draft carries {len(fa)} figures (limit {MAX_FIGURES})"
    first = re.split(r"(?<=[.!])\s", ai.body, maxsplit=1)[0]
    if not re.search(r"\d", first):
        return "template", "the AI headline has no figure"
    new = len(fa - ft)
    if new:
        return "ai", f"adds {new} verified figure{'' if new == 1 else 's'} the template lacks"
    if len(ai.body) <= TIGHTER * len(template.body):
        return "ai", f"says the same in {round(100 - 100 * len(ai.body) / len(template.body))}% fewer characters"
    return "template", "the AI draft adds no figure and is not shorter"
