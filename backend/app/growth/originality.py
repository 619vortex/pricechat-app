"""The originality rubric (owner, 2026-12-17: original content should be "surprising, understandable, entertaining and financially relevant,
not just technically accurate").

Why: on X, the owner's 16 handwritten posts drew a median 64.5 impressions and 130 engagements per 1,000, against 14 impressions and 14 per
1,000 for 189 automated news posts; the 282 automated Originals drafts were technically right and mostly dull. What the winners share, as
deterministic features (docs: scratchpad xorig/discovery/rubric.md):

  surprise    0.25  bigger / smaller than people expect: rarity vs base rate, a record measured over a LONG history (since 2008 beats
                    "since June 2026"), "more than the whole year", a multiple; small samples ("worst of 3 years") count against it
  clarity     0.20  understood in five seconds: few figures, short, no jargon (beta, perps, breadth, annualised...), no dataset caveats
  hook        0.20  the owner's hooks: an everyday object or a person's pay, then-vs-now prices, a rivalry ("X vs Y", "settle this"),
                    a famous name, a contrarian line ("on no news"), talking to "you"
  relevance   0.15  matters to a broad financial audience (prices, pay, debt, megacaps, famous investors, Bitcoin, gold), not an obscure perp
  comparison  0.10  two different things side by side (a stock vs a year, a bitcoin vs gold, interest vs defense)
  freshness   0.10  half-life by kind: market moves 2 days, monthly statistics and filings about 6 weeks

score = 100 x weighted sum - repetition penalty (same detector + subject told recently). Bands: >= INTERESTING "genuinely interesting",
otherwise "generic statistic". An optional LLM judge (PC worker today, the DGX Spark later) may add a 0-100 opinion; it is blended at
JUDGE_WEIGHT and never overrides the fact or licence gates. The G3 performance loop (performance.format_lift) re-weights detectors later.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

WEIGHTS = {"surprise": 0.25, "clarity": 0.20, "hook": 0.20, "relevance": 0.15, "comparison": 0.10, "freshness": 0.10}
INTERESTING = 62.0
JUDGE_WEIGHT = 0.3
HALF_LIFE_DAYS = {"extremes": 2, "history": 3, "breadth": 2, "crowded": 2, "relative": 3, "everyday": 40, "macro": 30, "filings": 45}

JARGON = re.compile(r"\b(beta|annuali[sz]ed|perps?|perpetuals?|paxg|breadth|200-day|50-day|moving average|drawdowns?|windows?|episodes?|"
                    r"basis points|funding|open interest|oi|z-score|percentile|volatility|ytd|regime|median|landscape|cohort|stretches)\b", re.I)
CAVEAT = re.compile(r"(in hyperliquid data|hyperliquid data since|in the dataset|data since|which goes back to|of (?:all )?\d[\d,]* \d+-day|"
                    r"daily readings|of the \d+ years)", re.I)
EVERYDAY = re.compile(r"\b(eggs?|coffee|beef|milk|bread|bananas?|chicken|tomatoes|flour|gasoline|gallon|electricity|rent|houses?|homes?|cars?|"
                      r"porsche|pok[eé]mon|cards?|burgers?|big mac|iphones?|minutes of|hours of|pay|paycheck|salary|wages?|per second|a second|"
                      r"grocery|groceries|ounces?|oz)\b", re.I)
FAMOUS = re.compile(r"\b(apple|nvidia|tesla|microsoft|amazon|alphabet|google|meta|netflix|walmart|costco|mcdonald'?s|coca-cola|disney|nike|"
                    r"starbucks|boeing|intel|palantir|jpmorgan|visa|mastercard|oracle|broadcom|uber|eli lilly|berkshire|buffett|ackman|burry|"
                    r"druckenmiller|tepper|dalio|bitcoin|gold|s&p|nasdaq|washington|national debt|the fed|treasury|americans?|u\.s\.)\b", re.I)
RIVALRY = re.compile(r"\b(vs\.?|versus|more than|more on|more in|bigger than|less than|than (?:its|the) (?:whole|entire)|beat|beats|outperform\w*|settle this|"
                     r"instead of)\b", re.I)
CONTRARIAN = re.compile(r"\b(no news|nobody|despite|even though|without|while|yet)\b", re.I)
YOU = re.compile(r"\b(you|your)\b", re.I)
YEAR = re.compile(r"\b(19[5-9]\d|20[0-4]\d)\b")
SINCE_YEAR = re.compile(r"\b(?:since|back to|first time since)\s+(?:(?:january|february|march|april|may|june|july|august|september|october|"
                        r"november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)\s+)?(?:\d{1,2},?\s+)?(19\d\d|20\d\d)", re.I)
SMALL_SAMPLE = re.compile(r"\bof (?:the )?(?:[2-5]|two|three|four|five) (?:years|novembers|decembers|episodes|stored years)\b|\b[2-6]/[2-6]\b", re.I)
WHOLE = re.compile(r"\b(entire|whole|all of|more than the)\b", re.I)
MULT = re.compile(r"\b(\d+(?:\.\d+)?)x\b")
NUMBER = re.compile(r"[$€£]?\d[\d,]*(?:\.\d+)?%?")

AUDIENCE = {  # subject -> relevance 0..1 (unknown subjects: from the text's names)
    "us-prices": 1.0, "us-debt": 1.0, "us-interest-defense": 1.0, "BTC": 0.95, "BTC-gold": 0.95, "cross-asset": 0.95, "FNG": 0.7, "FNG-BTC": 0.8,
    "ETH": 0.7, "drawdown-majors": 0.7, "SOL": 0.55, "XRP": 0.6, "DOGE": 0.55, "HL-universe": 0.35, "HL-volume": 0.3, "HL-above200": 0.3,
    "leaders-30": 0.4, "BTC/PAXG": 0.6,
}


@dataclass
class Score:
    total: float
    band: str
    parts: dict[str, float]
    reasons: list[str] = field(default_factory=list)
    judge: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"total": round(self.total, 1), "band": self.band, "parts": {k: round(v, 3) for k, v in self.parts.items()}, "reasons": self.reasons,
                "judge": self.judge}


def _clip(x: float) -> float:
    return max(0.0, min(1.0, x))


def features(text: str, *, rarity: float | None = None, subject: str = "", fmt: str = "", as_of: date | None = None,
             now: datetime | date | None = None) -> tuple[dict[str, float], list[str]]:
    t = text or ""
    why: list[str] = []
    today = now.date() if isinstance(now, datetime) else (now or date.today())
    # surprise
    s = 0.4 if rarity is None else 0.15 + 0.45 * _clip(rarity)  # a detector's own rarity is generous: it measures its window, not the reader
    for m in SINCE_YEAR.finditer(t):
        back = today.year - int(m.group(1))
        if back >= 20:
            s += 0.3
            why.append(f"long-history record (since {m.group(1)})")
        elif back >= 10:
            s += 0.2
            why.append(f"decade-scale comparison (since {m.group(1)})")
        elif back >= 5:
            s += 0.1
        elif back <= 2:
            s -= 0.2
            why.append(f"weak record: only since {m.group(1)}")
        break
    if SMALL_SAMPLE.search(t):
        s -= 0.2
        why.append("small sample (a handful of years / episodes)")
    if WHOLE.search(t):
        s += 0.15
        why.append("scale surprise (more than the whole...)")
    mm = [float(x) for x in MULT.findall(t)]
    if mm and max(mm) >= 2:
        s += 0.1
    # clarity
    c = 1.0
    nums = len(NUMBER.findall(t))
    if nums > 6:
        c -= min(0.45, 0.06 * (nums - 6))
        why.append(f"{nums} figures: hard to read in five seconds")
    if len(t) > 240:
        c -= 0.15
    jar = sorted({j.lower() for j in JARGON.findall(t)})
    if jar:
        c -= min(0.45, 0.15 * len(jar))
        why.append("jargon: " + ", ".join(jar))
    if CAVEAT.search(t):
        c -= 0.25
        why.append("dataset caveat in the text (reads as a data dump)")
    if t.count("·") >= 4:
        c -= 0.15
        why.append("a long list of tickers")
    # hook
    h = 0.0
    if EVERYDAY.search(t):
        h += 0.4
        why.append("everyday object / pay")
    years = {int(y) for y in YEAR.findall(t)}
    if len(years) >= 2 and (max(years) - min(years)) >= 3:
        h += 0.25
        why.append("then vs now")
    if RIVALRY.search(t):
        h += 0.2
        why.append("comparison / rivalry")
    if FAMOUS.search(t):
        h += 0.1
    if CONTRARIAN.search(t):
        h += 0.2
        why.append("contrarian line")
    if YOU.search(t):
        h += 0.1
    # relevance
    r = AUDIENCE.get(subject)
    if r is None:
        names = {x.lower() for x in FAMOUS.findall(t)}
        r = 0.9 if names - {"u.s.", "americans", "american", "treasury"} else (0.75 if names else 0.4)
    # comparison
    ents = {x.lower() for x in FAMOUS.findall(t) + EVERYDAY.findall(t)} - {"u.s.", "americans", "american", "pay", "oz", "ounces", "ounce"}
    if len(ents) >= 2 or (ents and RIVALRY.search(t)):
        cmp_ = 1.0 if RIVALRY.search(t) else 0.8
    elif len(years) >= 2 and (max(years) - min(years)) >= 3:
        cmp_ = 0.6
    else:
        cmp_ = 0.2
    # freshness
    f = 1.0
    if as_of is not None:
        age = max(0, (today - as_of).days)
        f = 0.5 ** (age / HALF_LIFE_DAYS.get(fmt, 7))
        if f < 0.3:
            why.append(f"stale: {age} days old")
    return {"surprise": _clip(s), "clarity": _clip(c), "hook": _clip(h), "relevance": _clip(r), "comparison": cmp_, "freshness": _clip(f)}, why


def score(text: str, *, finding: Any = None, now: datetime | date | None = None, repeats: int = 0, judge: float | None = None,
          weights: dict[str, float] | None = None) -> Score:
    """Score a post text (with its Finding when there is one). repeats: drafts/posts on the same detector + subject in the last 7 days."""
    fd = finding.to_dict() if hasattr(finding, "to_dict") else (finding or {})
    as_of = fd.get("as_of")
    if isinstance(as_of, str):
        as_of = date.fromisoformat(as_of[:10])
    parts, why = features(text, rarity=fd.get("rarity"), subject=str(fd.get("subject") or ""), fmt=str(fd.get("format") or ""), as_of=as_of, now=now)
    w = weights or WEIGHTS
    total = 100.0 * sum(w[k] * parts[k] for k in w)
    if repeats:
        total -= min(30.0, 10.0 * repeats)
        why.append(f"told {repeats} time(s) in the last week")
    if judge is not None:
        total = (1 - JUDGE_WEIGHT) * total + JUDGE_WEIGHT * float(judge)
    total = max(0.0, min(100.0, total))
    return Score(total, "interesting" if total >= INTERESTING else "generic", parts, why, judge)


# --- the optional LLM judge (runs where the models run: the owner's PC worker today, the DGX Spark compute plane later) ------------

JUDGE_PROMPT = """You are the editor of a financial X account that wants ORIGINAL posts people share: surprising, understood in five
seconds, entertaining, and relevant to ordinary investors. Rate the draft below. The figures are verified; do not judge accuracy.

Score each 1-5: surprise (would a smart reader say "wait, really?"), clarity (understood in 5 seconds, no jargon), hook (everyday object,
then-vs-now, rivalry, famous name, humour), relevance (matters to a broad financial audience).
Answer ONLY JSON: {{"surprise": n, "clarity": n, "hook": n, "relevance": n, "share": "yes|no", "why": "<= 20 words"}}

Draft:
{text}"""


def judge_prompt(text: str) -> str:
    return JUDGE_PROMPT.format(text=text.strip())


def parse_judge(output: Any) -> float | None:
    """The judge's answer as 0-100, or None when it isn't the JSON asked for."""
    raw = output if isinstance(output, str) else json.dumps(output) if output is not None else ""
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
        vals = [float(d[k]) for k in ("surprise", "clarity", "hook", "relevance")]
    except (ValueError, KeyError, TypeError):
        return None
    if not all(1 <= v <= 5 for v in vals):
        return None
    base = (sum(vals) / 4 - 1) / 4 * 100
    return max(0.0, min(100.0, base + (5 if str(d.get("share", "")).lower() == "yes" else 0)))


# --- draft hygiene: what makes a draft broken or stale, whatever its score -----------------------------------------------------------

BROKEN_PATTERNS = (
    (re.compile(r"(^|\n|, )[+−-]?\d[\d.,]*% (is|sits) (the best|at)", re.I), "a figure where the asset's name should be (template filled wrongly)"),
    (re.compile(r"^(Hyperliquid(?: 2026 so far)?:|Hyperliquid 20\d\d so far)", re.I), "no subject: the coin's name is missing"),
    (re.compile(r"\bbuys (fewer|more) gold\b", re.I), "ungrammatical ('fewer gold')"),
    (re.compile(r"lowest in the \d+ daily closes|highest in the \d+ daily closes", re.I), "a 'record' over a short stored window, reads as all-time"),
)


def broken(text: str) -> list[str]:
    return [why for rx, why in BROKEN_PATTERNS if rx.search(text or "")]
