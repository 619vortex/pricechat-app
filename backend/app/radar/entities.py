"""Entities for the Intelligence Radar: what an item is about, as normalised keys (asset:BTC, company:Nvidia, country:Iran, inst:Fed,
theme:Tariffs). Deterministic: tickers in an item's facts first, then a curated dictionary over its headline, then cashtags. The PC model's
own entities (intel.analyze) can be added by the caller; nothing here calls a model."""

from __future__ import annotations

import re
from typing import Any

# key -> (type, display name, sector, aliases). Aliases are matched as whole words, case-insensitive (upper-case ones case-sensitive).
_E: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "asset:BTC": ("asset", "Bitcoin", "crypto", ("bitcoin", "BTC")),
    "asset:ETH": ("asset", "Ether", "crypto", ("ether", "ethereum", "ETH")),
    "asset:SOL": ("asset", "Solana", "crypto", ("solana", "SOL")),
    "asset:XRP": ("asset", "XRP", "crypto", ("xrp", "ripple")),
    "asset:DOGE": ("asset", "Dogecoin", "crypto", ("dogecoin", "DOGE")),
    "asset:HYPE": ("asset", "Hyperliquid", "crypto", ("hyperliquid", "HYPE")),
    "asset:USDT": ("asset", "Tether", "crypto", ("tether", "USDT")),
    "asset:USDC": ("asset", "USDC", "crypto", ("usdc", "circle")),
    "asset:GOLD": ("asset", "Gold", "commodities", ("gold", "bullion")),
    "asset:SILVER": ("asset", "Silver", "commodities", ("silver",)),
    "asset:OIL": ("asset", "Oil", "commodities", ("oil", "crude", "brent", "wti")),
    "asset:NATGAS": ("asset", "Natural gas", "commodities", ("natural gas", "lng")),
    "asset:COPPER": ("asset", "Copper", "commodities", ("copper",)),
    "asset:SPX": ("asset", "S&P 500", "stocks", ("s&p 500", "s&p", "spx", "wall street")),
    "asset:NDX": ("asset", "Nasdaq", "stocks", ("nasdaq",)),
    "asset:DXY": ("asset", "US dollar", "macro", ("dollar", "dxy", "greenback")),
    "asset:UST": ("asset", "Treasuries", "macro", ("treasuries", "treasury yields", "bond yields", "10-year")),
    "company:Nvidia": ("company", "Nvidia", "stocks", ("nvidia", "NVDA")),
    "company:Tesla": ("company", "Tesla", "stocks", ("tesla", "TSLA")),
    "company:Apple": ("company", "Apple", "stocks", ("apple", "AAPL")),
    "company:Microsoft": ("company", "Microsoft", "stocks", ("microsoft", "MSFT")),
    "company:Alphabet": ("company", "Alphabet", "stocks", ("alphabet", "google", "GOOGL")),
    "company:Amazon": ("company", "Amazon", "stocks", ("amazon", "AMZN")),
    "company:Meta": ("company", "Meta", "stocks", ("meta platforms", "META")),
    "company:OpenAI": ("company", "OpenAI", "stocks", ("openai",)),
    "company:Anthropic": ("company", "Anthropic", "stocks", ("anthropic",)),
    "company:FTX": ("company", "FTX", "crypto", ("ftx",)),
    "company:Kraken": ("company", "Kraken", "crypto", ("kraken",)),
    "company:United": ("company", "United Airlines", "stocks", ("united airlines",)),
    "company:MicroStrategy": ("company", "Strategy", "crypto", ("microstrategy", "MSTR", "saylor")),
    "company:Binance": ("company", "Binance", "crypto", ("binance",)),
    "company:Coinbase": ("company", "Coinbase", "crypto", ("coinbase", "COIN")),
    "company:BlackRock": ("company", "BlackRock", "crypto", ("blackrock",)),
    "company:Upbit": ("company", "Upbit", "crypto", ("upbit",)),
    "company:OKX": ("company", "OKX", "crypto", ("okx",)),
    "company:Bybit": ("company", "Bybit", "crypto", ("bybit",)),
    "inst:Fed": ("inst", "Federal Reserve", "macro", ("fed", "federal reserve", "fomc", "powell")),
    "inst:ECB": ("inst", "ECB", "macro", ("ecb", "lagarde")),
    "inst:BoJ": ("inst", "Bank of Japan", "macro", ("bank of japan", "boj")),
    "inst:BoE": ("inst", "Bank of England", "macro", ("bank of england", "boe")),
    "inst:PBoC": ("inst", "PBoC", "macro", ("pboc", "people's bank of china")),
    "inst:SEC": ("inst", "SEC", "stocks", ("sec", "securities and exchange commission", "gensler", "atkins")),
    "inst:CFTC": ("inst", "CFTC", "crypto", ("cftc",)),
    "inst:OPEC": ("inst", "OPEC+", "commodities", ("opec", "opec+")),
    "inst:IMF": ("inst", "IMF", "macro", ("imf",)),
    "inst:WhiteHouse": ("inst", "White House", "geo", ("white house", "trump")),
    "inst:Congress": ("inst", "US Congress", "geo", ("congress", "senate")),
    "country:US": ("country", "United States", "geo", ("united states",)),
    "country:China": ("country", "China", "geo", ("china", "chinese", "beijing")),
    "country:Russia": ("country", "Russia", "geo", ("russia", "russian", "kremlin", "putin")),
    "country:Ukraine": ("country", "Ukraine", "geo", ("ukraine", "ukrainian", "kyiv", "zelensky")),
    "country:Iran": ("country", "Iran", "geo", ("iran", "iranian", "tehran")),
    "country:Israel": ("country", "Israel", "geo", ("israel", "israeli")),
    "country:Japan": ("country", "Japan", "geo", ("japan", "japanese", "tokyo")),
    "country:SaudiArabia": ("country", "Saudi Arabia", "geo", ("saudi", "saudi arabia", "riyadh")),
    "country:India": ("country", "India", "geo", ("india", "indian")),
    "country:Taiwan": ("country", "Taiwan", "geo", ("taiwan", "taiwanese", "tsmc")),
    "country:UAE": ("country", "UAE", "geo", ("uae", "united arab emirates", "emirati", "abu dhabi", "dubai")),
    "country:Bahrain": ("country", "Bahrain", "geo", ("bahrain", "bahraini")),
    "country:Qatar": ("country", "Qatar", "geo", ("qatar", "qatari", "doha")),
    "country:Kuwait": ("country", "Kuwait", "geo", ("kuwait", "kuwaiti")),
    "country:Yemen": ("country", "Yemen", "geo", ("yemen", "yemeni", "houthi", "houthis")),
    "country:Venezuela": ("country", "Venezuela", "geo", ("venezuela",)),
    "country:UK": ("country", "United Kingdom", "geo", ("uk", "britain", "british")),
    "theme:Tariffs": ("theme", "Tariffs", "macro", ("tariff", "tariffs", "trade war")),
    "theme:Inflation": ("theme", "Inflation", "macro", ("inflation", "cpi", "pce")),
    "theme:Jobs": ("theme", "US jobs", "macro", ("payrolls", "jobs report", "unemployment")),
    "theme:Rates": ("theme", "Interest rates", "macro", ("rate cut", "rate cuts", "rate hike", "interest rates")),
    "theme:ETF": ("theme", "ETF flows", "crypto", ("etf", "etfs", "outflows", "inflows")),
    "theme:Stablecoins": ("theme", "Stablecoins", "crypto", ("stablecoin", "stablecoins", "genius act")),
    "theme:Hack": ("theme", "Hacks & exploits", "crypto", ("hack", "hacked", "exploit", "drained")),
    "theme:Liquidations": ("theme", "Liquidations", "crypto", ("liquidations", "liquidated")),
    "theme:AI": ("theme", "AI boom", "stocks", ("ai", "artificial intelligence", "data center", "data centres", "data centers")),
    "theme:Hormuz": ("theme", "Strait of Hormuz", "geo", ("hormuz",)),
    "theme:Shutdown": ("theme", "Government shutdown", "macro", ("shutdown",)),
    "theme:Earnings": ("theme", "Earnings", "stocks", ("earnings", "guidance", "quarterly results")),
    "theme:GDP": ("theme", "GDP", "macro", ("gdp", "economic growth", "recession")),
    "theme:Trade": ("theme", "Trade balance", "macro", ("trade deficit", "trade balance", "trade surplus", "exports", "imports")),
    "theme:Listings": ("theme", "Exchange listings", "crypto", ("listing", "lists", "delisting", "delist")),
    # replay 2026-11-16..23 missed bank and airline outages and an IPO: no entity named them
    "theme:Outage": ("theme", "Outages", "stocks", ("outage", "outages", "ground stop", "systems down", "service disruption")),
    "theme:IPO": ("theme", "IPOs", "stocks", ("ipo", "initial public offering", "public listing", "market debut")),
}
NAME: dict[str, str] = {k: v[1] for k, v in _E.items()}
TYPE: dict[str, str] = {k: v[0] for k, v in _E.items()}
SECTOR: dict[str, str] = {k: v[2] for k, v in _E.items()}
# a theme alone never makes a thread or a narrative: it has to come with an asset, a company, an institution or a country
STRONG = ("asset", "company", "inst", "country")

_ci: dict[str, str] = {}
_cs: dict[str, str] = {}
for _k, (_t, _n, _s, _al) in _E.items():
    for a in _al:
        (_cs if a.isupper() else _ci)[a if a.isupper() else a.lower()] = _k
_CI = re.compile(r"(?<![\w$])(" + "|".join(sorted(map(re.escape, _ci), key=len, reverse=True)) + r")(?!\w)", re.I)
_CS = re.compile(r"(?<![\w$])(" + "|".join(sorted(map(re.escape, _cs), key=len, reverse=True)) + r")(?!\w)")
CASHTAG = re.compile(r"\$([A-Z]{2,6})\b")
TICKER_ASSET = {"BTC", "ETH", "SOL", "XRP", "DOGE", "HYPE", "USDT", "USDC", "GOLD", "SILVER", "OIL", "NATGAS", "COPPER", "SPX", "NDX"}
TICKER_ALIAS = {"CL": "OIL", "BRENT": "OIL", "WTI": "OIL", "XAU": "GOLD", "XAG": "SILVER", "SP500": "SPX", "US500": "SPX", "NAS100": "NDX"}


def ticker_key(t: str) -> str | None:
    t = str(t).strip().removeprefix("xyz:").removeprefix("$").upper()
    if not t or t.startswith("LIQ:") or not re.fullmatch(r"[A-Z0-9]{2,10}", t):
        return None
    t = TICKER_ALIAS.get(t, t)
    if t in TICKER_ASSET:
        return f"asset:{t}"
    for k, (_ty, _n, _s, al) in _E.items():
        if t in al:
            return k
    return f"asset:{t}"


def entities_of(text: str, facts: dict[str, Any] | None = None, extra: list[str] | None = None) -> list[str]:
    """Entity keys for one item, the most specific first, at most 8."""
    f = facts or {}
    out: list[str] = []
    for k in ("asset", "ticker", "coin"):
        v = f.get(k)
        if isinstance(v, str) and (key := ticker_key(v)):
            out.append(key)
    for k in ("tickers", "assets"):
        for v in f.get(k) or []:
            v = v.get("asset") if isinstance(v, dict) else v
            if isinstance(v, str) and (key := ticker_key(v)):
                out.append(key)
    out += [_ci[m.group(1).lower()] for m in _CI.finditer(text or "")]
    out += [_cs[m.group(1)] for m in _CS.finditer(text or "")]
    out += [k for t in CASHTAG.findall(text or "") if (k := ticker_key(t))]
    out += [e for e in (extra or []) if isinstance(e, str) and ":" in e]
    seen: list[str] = []
    for k in out:
        if k not in seen:
            seen.append(k)
    seen.sort(key=lambda k: (k.split(":")[0] not in STRONG,))  # stable: strong first, otherwise in order found
    return seen[:8]


def name_of(key: str) -> str:
    return NAME.get(key) or key.split(":", 1)[-1]


def type_of(key: str) -> str:
    return TYPE.get(key) or key.split(":", 1)[0]


def strong(keys: list[str]) -> list[str]:
    return [k for k in keys if type_of(k) in STRONG]


CATEGORY_SECTOR = {"crypto": "crypto", "stocks": "stocks", "commodities": "commodities", "economics": "macro", "politics": "geo",
                   "metals": "commodities", "energy": "commodities", "fx": "macro", "rates": "macro", "macro": "macro", "geopolitics": "geo",
                   "etf": "crypto", "flows": "crypto", "hack": "crypto", "liquidations": "crypto", "structure": "crypto", "corporate": "stocks"}


def sector_of(keys: list[str], category: str | None = None, cls: str | None = None) -> str:
    for c in (cls, category):
        if c and c.lower() in CATEGORY_SECTOR:
            return CATEGORY_SECTOR[c.lower()]
    for k in keys:
        if k in SECTOR:
            return SECTOR[k]
    return "crypto" if any(k.startswith("asset:") for k in keys) else "other"


def without_names(text: str) -> str:
    """The headline without its asset, company, institution and country names (themes stay): two stories share a subject by their
    entities; their words must agree on what happened, not just on whom."""
    def keep(m: re.Match[str]) -> str:
        k = _ci.get(m.group(1).lower()) or _cs.get(m.group(1))
        return " " if k and type_of(k) in STRONG else m.group(0)
    return re.sub(r"\s+", " ", _CS.sub(keep, _CI.sub(keep, text or ""))).strip()
