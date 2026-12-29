"""What Telegram Pulse covers (owner, 2026-12-03): major global news, geopolitics, economics, crypto, technology, AI, science and business.
Excluded: celebrity gossip, irrelevant crime, clickbait and unverified rumours.

Built on the existing classifiers so the desks agree on what a story is about: Trending Topics' categories and keyword weights
(app/trending/rank.classify, with its sport / entertainment veto and its "exceptional off-beat story" rule), the News Desk's keywords, the
sensitive-subject patterns (app/trending/sensitive) and the bait / attitude patterns (app/trending/gates), the Telegram lane's spam words
(app/newsdesk/telegram.SPAM) and the desk's not-news words (app/newsdesk/checks.NOT_NEWS). The Terminal's market-relevance filters are NOT
applied (owner: significant trends go in even when a markets channel's filter would skip them). Every decision carries its reason.
"""

from __future__ import annotations

import re
from typing import Any

SCOPE = ("world", "geopolitics", "economics", "crypto", "technology", "ai", "science", "business")

AI = {"artificial intelligence": 2.0, "ai": 1.5, "openai": 2.0, "chatgpt": 2.0, "anthropic": 2.0, "claude": 1.0, "gemini": 1.0, "llm": 2.0,
      "large language model": 2.0, "deepmind": 2.0, "generative ai": 2.0, "machine learning": 1.5, "nvidia": 1.0, "agi": 2.0, "chatbot": 1.5}
SCIENCE = {"nasa": 2.0, "esa": 1.5, "spacex": 1.5, "rocket": 1.5, "launch": 0.5, "telescope": 2.0, "asteroid": 2.0, "mars": 1.5, "moon": 1.0,
           "scientists": 2.0, "researchers": 1.5, "study finds": 2.0, "physics": 2.0, "fusion": 2.0, "quantum": 1.5, "genome": 2.0, "vaccine": 1.5,
           "climate": 1.0, "nobel": 2.0, "discovery": 1.0, "species": 1.5, "satellite": 1.5, "orbit": 1.5}
BUSINESS = {"merger": 2.0, "acquisition": 2.0, "acquire": 1.5, "takeover": 2.0, "ipo": 2.0, "earnings": 2.0, "revenue": 1.5, "profit": 1.5,
            "ceo": 1.0, "layoffs": 2.0, "bankruptcy": 2.0, "antitrust": 2.0, "shares": 1.0, "valuation": 1.5, "deal": 0.5, "company": 0.5,
            "startup": 1.0, "fined": 1.5, "lawsuit": 0.5, "recall": 1.0, "strike": 0.5, "union": 0.5}
ECONOMICS = {"inflation": 2.0, "interest rate": 2.0, "rate cut": 2.0, "rate hike": 2.0, "central bank": 2.0, "federal reserve": 2.0, "fed": 1.5,
             "ecb": 2.0, "gdp": 2.0, "recession": 2.0, "unemployment": 2.0, "jobs report": 2.0, "tariff": 1.5, "tariffs": 1.5, "trade deficit": 2.0,
             "economy": 1.5, "budget": 1.0, "debt": 1.0, "bond": 1.0, "yields": 1.5, "oil prices": 1.5, "imf": 2.0, "world bank": 2.0, "opec": 2.0}
FROM_TRENDING = {"crypto": "crypto", "stocks": "business", "markets": "economics", "geopolitics": "geopolitics", "technology": "technology", "world": "world"}
WORLD_MAJOR = 1.5  # a world story is "major global news" from this keyword weight (a disaster, an outbreak), not weather in one town

GOSSIP = re.compile(r"\b(dating|divorc\w*|engaged|engagement ring|wedding|pregnan\w*|baby bump|red carpet|kardashian\w*|split from|break-?up|"
                    r"spotted (?:with|at)|outfit|instagram post|tiktok star|influencer|reality star|love island|feud with|cheating|boyfriend|girlfriend|"
                    r"celebrit\w+|paparazzi|gossip)\b", re.I)
RUMOUR = re.compile(r"\b(rumou?rs?|rumou?red|unconfirmed|unverified|speculat\w+|sources? say|insiders? (?:say|claim)|could be|might be|"
                    r"claims? on social media|viral (?:video|claim|post)s?|allegedly leaked|leak(?:ed)? (?:suggests|shows)|hoax)\b", re.I)
CLICKBAIT = re.compile(r"(you won't believe|what happened next|here's why|this is why|the reason why|shocking|jaw-dropping|watch:|must see|"
                       r"\b\d+ (?:ways|things|reasons|signs|stocks to)\b|^top \d+\b|^how to\b|^why you\b|should you\b|^(?:what|who|which|is|are|does|can|will)\b.*\?\s*$)", re.I)


def _strength(text: str, words: dict[str, float]) -> float:
    from app.trending import rank

    return rank._strength(text, words)


# A human-interest incident with an animal (owner, 2026-11-30, Telegram 245: "Russian tourist killed in South Africa hippo attack"): a curiosity,
# whatever nationality is named. Never "bear" or "bull" (markets) and never a story about an outbreak (bird flu is a world story).
ANIMAL_INCIDENT = re.compile(r"\b(hippos?|sharks?|crocodiles?|alligators?|lions?|tigers?|leopards?|elephants?|snakes?|pythons?|cobras?|"
                             r"gorillas?|monkeys?|baboons?|dogs?|pit bulls?|cows?|horses?|zoo)\b.{0,40}\b(attack\w*|maul\w*|bit(?:e|ten)|kill\w*|"
                             r"gored|trampl\w*|escap\w*)\b|\b(attack\w*|maul\w*|kill\w*|gored|trampl\w*)\b.{0,20}\bby an? (hippo|shark|crocodile|"
                             r"alligator|lion|tiger|leopard|elephant|snake|dog|bull)\b", re.I)


def classify(title: str, summary: str = "") -> dict[str, Any]:
    """{"ok", "category", "reason", "strength"}. ok False: the reason says which exclusion (clickbait, rumour, gossip, crime, sport or
    entertainment, not in scope)."""
    from app.newsdesk import checks
    from app.newsdesk import telegram as tgl
    from app.trending import gates, rank, sensitive

    t = (title or "").strip()
    text = f"{t} {summary or ''}"
    if not t:
        return {"ok": False, "category": None, "reason": "excluded: no headline", "strength": 0.0}
    if m := RUMOUR.search(t):
        return {"ok": False, "category": None, "reason": f"excluded: unverified rumour ({m.group(0)!r})", "strength": 0.0}
    for rx, why in ((CLICKBAIT, "clickbait"), (gates.BAIT, "clickbait"), (tgl.SPAM, "promotion or spam"), (gates.ATTITUDE, "clickbait (attitude words)")):
        if m := rx.search(t):
            return {"ok": False, "category": None, "reason": f"excluded: {why} ({m.group(0)!r})", "strength": 0.0}
    if (m := checks.NOT_NEWS.search(t)) and not re.fullmatch(r"(?i)reportedly|allegedly", m.group(0)):
        return {"ok": False, "category": None, "reason": f"excluded: not reported news ({m.group(0)!r}: opinion, listicle or explainer)", "strength": 0.0}
    if rank.quote_led(t):
        return {"ok": False, "category": None, "reason": "excluded: a quotation, not a reported event", "strength": 0.0}
    if m := ANIMAL_INCIDENT.search(t):
        return {"ok": False, "category": None, "reason": f"excluded: a human-interest incident ({m.group(0)!r})", "strength": 0.0}

    cat, strength = rank.classify(t, summary or "")
    best = FROM_TRENDING.get(cat or "", None)
    scores: dict[str, float] = {}
    if best:
        scores[best] = strength
    for name, words in (("ai", AI), ("science", SCIENCE), ("business", BUSINESS), ("economics", ECONOMICS)):
        s = min(_strength(text, words), 4.0)
        if s > scores.get(name, 0.0):
            scores[name] = s
    if scores.get("ai", 0) >= 1.5 and best == "technology":
        scores["ai"] = max(scores["ai"], scores["technology"] + 0.01)  # an AI story is AI, not just technology
    top = max(scores, key=lambda k: scores[k]) if scores else None
    top_s = scores.get(top, 0.0) if top else 0.0

    money = rank.money(text)
    if GOSSIP.search(t) and money < rank.EXC_MONEY:
        return {"ok": False, "category": None, "reason": f"excluded: celebrity gossip ({GOSSIP.search(t).group(0)!r})", "strength": 0.0}  # type: ignore[union-attr]
    if cat is None and rank.off_topic(t, summary or "") and money < rank.EXC_MONEY:
        return {"ok": False, "category": None, "reason": "excluded: sport or entertainment (not in Pulse's scope)", "strength": 0.0}
    crime = sensitive.RX["crime"].search(text)
    on_beat = max((v for k, v in scores.items() if k != "world"), default=0.0)
    if crime and on_beat < 1.5 and not sensitive.RX["terrorism"].search(text) and money < rank.EXC_MONEY_WITH_MARKET:
        return {"ok": False, "category": None, "reason": f"excluded: crime with no wider consequence ({crime.group(0)!r})", "strength": 0.0}
    if top is None or top_s <= 0:
        return {"ok": False, "category": None, "reason": "excluded: not in scope (no world, geopolitics, economics, crypto, technology, AI, science "
                                                          "or business subject)", "strength": 0.0}
    if top == "world" and top_s < WORLD_MAJOR:
        return {"ok": False, "category": "world", "reason": f"excluded: a minor world story (weight {top_s:.1f}, major from {WORLD_MAJOR})",
                "strength": top_s}
    return {"ok": True, "category": top, "reason": f"in scope: {top} (weight {top_s:.1f})", "strength": round(top_s, 2)}
