"""Value to traders and investors (owner, 2026-12-01: "Rank every intelligence finding by its actual value to traders and investors").

The out-of-sample replay (docs/intel-radar/OOS-PROTOCOL.md) showed the radar's output was no more likely to matter than a random desk
story: it grouped by subject and never ranked. This module ranks, from capabilities that already exist, no new classifier:
- the News Desk's own newsworthy gate (app/newsdesk/newsworthy.qualify: a source-stated consequence, or an exceptional event);
- its weak-story filter (app/newsdesk/quality.weak_story: round-ups, features, filler);
- independent on-record sources (the radar's tiers and threads);
- a market channel: an asset, a listed company, a central bank or regulator, or geopolitics through oil, shipping, sanctions or tariffs;
- measured moves (Terminal's own data).

score 0..100 with the reasons, in words a trader would use. level: high >= 60, medium >= 40, else low.
Nothing here decides publication: the editorial gates still do. It decides what the owner sees first.
"""

from __future__ import annotations

import re
from typing import Any

from app.radar import entities as ent

CHANNEL = re.compile(r"\b(oil|crude|brent|gas|lng|opec|hormuz|red sea|shipping|tanker|freight|sanction\w*|tariff\w*|export ban|embargo|blockade|"
                     r"refiner\w*|pipeline|grain|wheat|chips?|semiconductor\w*|rare earths?|default|bond|yield|currency|rouble|ruble|yuan|yen)\b", re.I)
CONSEQUENCE = re.compile(r"\b(bankrupt\w*|insolven\w*|collapse\w*|halts?|suspend\w*|delist\w*|default\w*|plunge\w*|soar\w*|surge\w*|crash\w*|"
                         r"record|all-time|lowest|highest|hack\w*|exploit\w*|breach\w*|depeg\w*|sanction\w*|ban\w*|approv\w*|rejects?|fine[ds]?|"
                         r"charged|sues?|probe|investigat\w*|steps? down|resigns?|ousted|names? .{0,30}(ceo|minister|chair)|acquir\w*|merger|takeover|"
                         r"ipo|to buy|buys|deal|rate (hike|cut)|hikes?|cuts? rates?|guidance|profit warning|downgrade\w*|upgrade\w*)\b", re.I)
OPINION = re.compile(r"(\bsays? [A-Z][a-z]+ [A-Z][a-z]+\s*$|\b(analyst|strategist|investor|admiral|ceo|founder) says\b|\bopinion\b|\bcolumn\b|\binterview\b|"
                     r"\bpodcast\b|\bwhat (it|this) means\b|\bexplainer\b|\bhow to\b|\bshould you\b)", re.I)
# conflict in places whose risk reaches markets (oil, shipping, defence, risk appetite): a channel even without the words
# Not Russia/Ukraine: an ongoing war's daily strikes are already in prices (trader-relevance labels of 11-16..23: the biggest source of
# false "high" values); it counts when the words name a channel (energy, shipping, sanctions, grain) like any other story
RISK_PLACES = ("country:Iran", "country:SaudiArabia", "country:UAE", "country:Bahrain", "country:Qatar", "country:Kuwait", "country:Israel",
               "country:China", "country:Taiwan", "country:Yemen", "country:Venezuela", "country:North Korea")
CONFLICT = re.compile(r"\b(attack\w*|strikes?|struck|missiles?|drones?|war|troops|invasion|blockade|mines?|seiz\w*|alert|escalat\w*|ceasefire|"
                      r"retaliat\w*|bomb\w*|navy|naval|warship)\b", re.I)
PCT = re.compile(r"(\d+(?:\.\d+)?)\s?%")
CORPORATE = re.compile(r"\b(shares|stock|files? for bankruptcy|bankruptcy|chapter 11|administration|delist\w*|profit warning|guidance|ceo|chief executive|"
                       r"boss steps down|takeover|acquisition|cash call|cash injection|rights issue|ipo|earnings|quarterly results)\b", re.I)
NAME = re.compile(r"^((?:[A-Z][\w&'.-]*\s){0,3}[A-Z][\w&'.-]*)")
MARKET_TYPES = ("asset", "company", "inst")


def score(title: str, summary: str = "", *, sources: int = 1, on_record: int = 0, primary: bool = False, entities: list[str] | None = None,
          sector: str = "other", measured_pct: float | None = None, hedged: bool = False) -> dict[str, Any]:
    from app.newsdesk import newsworthy, quality

    keys = entities if entities is not None else ent.entities_of(title)
    reasons: list[str] = []
    s = 0.0
    a = newsworthy.qualify(title, summary, outlets=sources)
    if a.ok:
        s += 40 if a.strength == "major" else 30
        reasons.append(a.why or "a concrete consequence, stated by the source")
    elif CONSEQUENCE.search(title):
        s += 12
        reasons.append("a consequential event (not yet confirmed as major)")
    big = re.search(r"\$\s?(\d+(?:\.\d+)?)\s?(billion|bn|trillion|tn)\b", title, re.I)
    if big:
        s += 10
        reasons.append(f"a {big.group(0)} figure")
    market = [k for k in keys if ent.type_of(k) in MARKET_TYPES]
    channel = bool(CHANNEL.search(title))
    if market:
        s += 15
        reasons.append("moves " + ", ".join(ent.name_of(k) for k in market[:2]))
    elif channel:
        s += 12
        reasons.append("a market channel: " + CHANNEL.search(title).group(0).lower())  # type: ignore[union-attr]
    elif big:
        pass  # a sum in the billions is its own route to prices (a deal, a fine, a hack)
    elif CORPORATE.search(title):
        s += 12  # a company the radar has no entity for is still a company (out-of-sample misses: Capita, Vistry, Norse Atlantic)
        reasons.append("a company event: " + CORPORATE.search(title).group(0).lower())  # type: ignore[union-attr]
    elif [k for k in keys if k in RISK_PLACES] and CONFLICT.search(title):
        s += 8
        reasons.append("geopolitical risk: " + ", ".join(ent.name_of(k) for k in keys if k in RISK_PLACES)[:40])
    else:  # a sector label alone ("macro" for any mention of Japan) is not a route to prices
        s -= 10
        reasons.append("no clear market channel")
    if measured_pct is not None and abs(measured_pct) >= 2:
        s += min(20, 4 * abs(measured_pct))
        reasons.append(f"measured move {measured_pct:+.1f}%")
    else:
        m = [float(x) for x in PCT.findall(title)]
        if m and max(m) >= 3 and (market or channel or CORPORATE.search(title)):
            s += min(12, 2 * max(m))
    if primary:
        s += 12
        reasons.append("a primary source")
    if on_record >= 3:
        s += 12
        reasons.append(f"{on_record} on-record sources")
    elif on_record == 2:
        s += 8
        reasons.append("two on-record sources")
    elif sources >= 2:
        s += 4
    if (why := quality.weak_story(title, summary)):
        s -= 30
        reasons.append(f"weak story: {why}")
    if OPINION.search(title):
        s -= 15
        reasons.append("opinion or commentary")
    if hedged:
        s -= 10
        reasons.append("hedged or unconfirmed")
    s = max(0.0, min(100.0, s + 20))  # 20 = a plain, on-beat report
    if "no clear market channel" in reasons and not (a.ok and a.strength == "major"):
        s = min(s, 39.0)  # a tragedy or a statement with no route to prices is news, but not intelligence for traders
    return {"score": round(s, 1), "level": "high" if s >= 60 else "medium" if s >= 40 else "low", "reasons": reasons[:4]}


def of_items(items: list[Any], title: str | None = None) -> dict[str, Any]:
    """A developing story's value: its headline (the one the owner sees) with the story's own corroboration (independent on-record sources,
    a primary). Without a headline: its best report. Never the best of several reports under another headline (a strong side report lifted
    weak stories into "exclusive": in-sample check 2026-12-01)."""
    if not items:
        return {"score": 0.0, "level": "low", "reasons": []}
    rec = [i for i in items if i.tier <= 1 and not (i.facts or {}).get("hedged")]
    best = max(items, key=lambda i: (i.tier <= 1, -i.tier))
    measured = [float((i.facts or {}).get("pct")) for i in items if (i.facts or {}).get("measured") and (i.facts or {}).get("pct") is not None]
    keys: list[str] = ent.entities_of(title) if title else list(dict.fromkeys(k for i in items for k in (i.entities or [])))
    news = [i for i in items if i.kind in ("news", "update")] or items
    cand = []
    for t_ in ([title] if title else [i.title for i in sorted(news, key=lambda i: i.tier)[:4]]):
        i = next((x for x in news if x.title == t_), news[0])
        cand.append(score(t_, "", sources=len({x.source for x in items}), on_record=len({x.source for x in rec}), primary=any(x.tier == 0 for x in items),
                          entities=keys, sector=best.sector, measured_pct=max(measured, key=abs) if measured else None,
                          hedged=bool((i.facts or {}).get("hedged")) and not rec))
    return max(cand, key=lambda v: v["score"])
