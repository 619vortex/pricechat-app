"""Verification for a Pulse candidate (owner, 2026-12-03): at least TWO independent reliable outlets (different owners, not one wire story
reprinted) or ONE primary source (an official site, a filing, an exchange's status page). Telegram posts and social trends (Google Trends,
Reddit, X, Telegram channels, a manual "seen in Telegram News" submission) are signals only, never sources. The result records what
verified it.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

# who owns whom: two outlets of one owner are one source (outlet keys as app/trending/sensitive.outlet_key gives them)
OWNERS = {
    "cnbc": "comcast", "nbc news": "comcast", "msnbc": "comcast", "sky news": "comcast",
    "wall street journal": "news corp", "marketwatch": "news corp", "barrons": "news corp", "new york post": "news corp", "the times": "news corp",
    "fox news": "fox corp", "fox business": "fox corp",
    "cnn": "warner bros discovery", "abc news": "disney", "cbs news": "paramount",
    "yahoo finance": "yahoo", "yahoo news": "yahoo", "business insider": "axel springer", "politico": "axel springer",
    "financial times": "nikkei", "nikkei asia": "nikkei", "the independent": "independent", "the telegraph": "telegraph",
    "coindesk": "bullish", "decrypt": "dastan", "the block": "the block", "cointelegraph": "cointelegraph",
    "bbc": "bbc", "guardian": "guardian media group", "new york times": "new york times", "washington post": "washington post",
}
# a story carried under a wire's own credit is that wire's story, whoever prints it
WIRE = re.compile(r"\((reuters|ap|afp|bloomberg|associated press|dpa)\)|^(reuters|ap|afp|bloomberg)\s*[-–—:]|\breporting by\b|"
                  r"\b(reuters|associated press|afp|bloomberg news) (?:contributed|reported)\b", re.I)
WIRE_KEYS = {"ap": "ap", "associated press": "ap", "reuters": "reuters", "afp": "afp", "bloomberg": "bloomberg", "bloomberg news": "bloomberg", "dpa": "dpa"}

SIGNAL_HOSTS = ("t.me", "telegram.me", "x.com", "twitter.com", "reddit.com", "trends.google.com", "tiktok.com", "instagram.com", "facebook.com",
                "youtube.com", "threads.net")
SIGNAL_NAMES = re.compile(r"^(r/|google trends|x trends?|x$|twitter|reddit|telegram|tiktok|youtube|hacker news|hn$)", re.I)
PRIMARY_URL = re.compile(r"(^|\.)(gov|gov\.uk|gouv\.fr|europa\.eu|un\.org|federalreserve\.gov|sec\.gov|ecb\.europa\.eu|bankofengland\.co\.uk|"
                         r"imf\.org|worldbank\.org|bis\.org|nasa\.gov|who\.int)$|^status\.|^ir\.|^investors?\.", re.I)


def _host(url: str | None) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def primary_names() -> set[str]:
    """The desk's own primary sources: tier-0 official feeds (regulators, governments, central banks) and the exchanges' status pages."""
    out: set[str] = set()
    try:
        from app.newsdesk import sources as nds

        out |= {str(f["name"]) for f in nds.COMPLIANT_FEEDS if int(f.get("tier", 2)) == 0}
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.trending import status_feeds

        out |= {f"{p} status" for p in status_feeds.STATUSPAGES}  # Trending's status-page items are credited "<provider> status"
    except Exception:  # noqa: BLE001
        pass
    return out


def kind_of(src: dict[str, Any]) -> str:
    """outlet | primary | signal. A source's own label wins only toward caution: a "signal" never becomes a source."""
    k = str(src.get("kind") or "")
    host = _host(src.get("url"))
    name = str(src.get("name") or "").strip()
    if k == "signal" or any(host == h or host.endswith("." + h) for h in SIGNAL_HOSTS) or SIGNAL_NAMES.match(name):
        return "signal"
    if k == "primary" or name in primary_names() or (host and PRIMARY_URL.search(host)) or re.search(r"\bstatus$", name, re.I):
        return "primary"
    if k == "outlet" and src.get("reliable", True):
        return "outlet"
    return "signal"


def owner_of(src: dict[str, Any]) -> str:
    """The owner behind a report: a wire when the text carries the wire's credit, else the outlet's owner, else the outlet itself."""
    from app.trending.sensitive import outlet_key

    m = WIRE.search(f"{src.get('title') or ''} {src.get('summary') or ''}")
    if m:
        word = next(g for g in m.groups() if g) if any(m.groups()) else "reuters"
        return f"wire:{WIRE_KEYS.get(word.lower(), word.lower())}"
    key = outlet_key(str(src.get("name") or ""))
    if key in WIRE_KEYS:
        return f"wire:{WIRE_KEYS[key]}"
    return OWNERS.get(key, key)


def verify(sources: list[dict[str, Any]]) -> dict[str, Any]:
    """{"verified", "by": [names], "how": "primary" | "independent_outlets" | "", "reason", "outlets": n independent, "signals": n}."""
    primaries, outlets, signals = [], [], []
    for s in sources or []:
        k = kind_of(s)
        (primaries if k == "primary" else outlets if k == "outlet" else signals).append(s)
    if primaries:
        names = list(dict.fromkeys(str(p.get("name") or _host(p.get("url"))) for p in primaries))
        return {"verified": True, "by": names[:3], "how": "primary", "reason": f"primary source: {', '.join(names[:3])}",
                "outlets": len({owner_of(o) for o in outlets}), "signals": len(signals)}
    by_owner: dict[str, str] = {}
    for o in outlets:
        own = owner_of(o)
        if own and own not in by_owner:
            by_owner[own] = str(o.get("name") or own)
    if len(by_owner) >= 2:
        names = list(by_owner.values())
        return {"verified": True, "by": names[:4], "how": "independent_outlets",
                "reason": f"{len(names)} independent reliable outlets: {', '.join(names[:4])}", "outlets": len(names), "signals": len(signals)}
    if by_owner:
        reason = (f"1 independent reliable outlet ({next(iter(by_owner.values()))}); needs 2 with different owners, or a primary source"
                  + (" (other reports are the same owner or the same wire story)" if len(outlets) > 1 else ""))
    elif signals:
        reason = "signals only (Telegram, social trends): never a source; needs 2 independent reliable outlets or a primary source"
    else:
        reason = "no source yet"
    return {"verified": False, "by": [], "how": "", "reason": reason, "outlets": len(by_owner), "signals": len(signals)}
