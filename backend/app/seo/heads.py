"""Every public page's head: title, description, picture, robots and JSON-LD.

The website builds the SAME strings in the browser (frontend/src/website/seo.ts) for visitors and Google; this module builds
them for link-preview bots (Telegram, X, WhatsApp, Discord...), which never run the app (frontend/vercel.json sends them to
/api/website/seo/og/...). Both test suites compare their builders with frontend/src/website/seoHeads.golden.json, so the
two cannot drift apart silently: change seo.ts, this file and the golden file together.

Builders take the same public dicts the pages receive from the API (the public Kiwi Passport), so a preview never shows
more than the page does. JSON-LD is built with site paths and made absolute with the site's address.
"""

import json
import re
from typing import Any
from urllib.parse import quote

SITE = "Price Chat"

# path (no leading "/") -> (title, description). Titles are complete. Mirrors PAGE_HEADS in seo.ts.
PAGES: dict[str, tuple[str, str]] = {
    "": ("Price Chat · Everything has a price.", "Markets. Money. Culture. Everything has a price. Short stories and conversations from Price Chat."),
    "content": ("All content · Price Chat", "Every Price Chat video and Short, newest first."),
    "join": ("Join Price Chat", "Sign in with Telegram, X or Google. Earn XP. Level up."),
    "leaderboard": ("Price Chat Leaderboard · Price Chat", "Price Chat members ranked by XP and invites."),
    "earn": ("Earn: Price Chat Trading Bot · Price Chat", "Free for every Price Chat Passport member: connect Hyperliquid and start in paper trading."),
    "earn/brain": ("Trading Lab · Price Chat", "How the Price Chat trading bot reads the market, signal by signal, live."),
    "earn/lunch": ("Earn: Lunch Bot · Price Chat", "Lunch Bot paper-trades pump.fun launches at real on-chain prices."),
    "earn/funding": ("Earn: Funding Arb · Price Chat", "Live perp funding rates across Hyperliquid, Lighter, Orderly and Backpack, and the biggest gaps between them."),
    "earn/kalshi": ("Earn: Kalshi · Price Chat", "Watch the Kalshi bot scan every market against Kalshi's fees, and follow your own Kalshi positions marked at the current bid after Kalshi's fees."),
    "learn": ("Beginner content · Price Chat", "Exclusive beginner lessons for Newcomers and above."),
    "vpn": ("Vortex VPN · Price Chat", "A WireGuard VPN from Price Chat. We don't keep a history of the sites you visit, and we name who resolves your DNS. Start with a 30-day free trial."),
    "vpn/privacy": ("Vortex VPN Privacy · Price Chat", "What Vortex VPN, its Android, iPhone and Windows apps and its browser extension store, what they don't, and why they need their permissions."),
    "vpn/terms": ("Vortex VPN Terms · Price Chat", "What you get with Vortex VPN, what it costs, how renewal works and when access ends."),
    "vpn/refunds": ("Vortex VPN Refund Policy · Price Chat", "When a Vortex VPN payment can be corrected or refunded, and what to do if a payment goes wrong."),
    "vpn/delete-account": ("Delete your Vortex VPN account · Price Chat", "How to delete your Vortex VPN and Price Chat account in the Android and iPhone apps or on the web, and what's deleted and kept."),
    "vpn/acceptable-use": ("Vortex VPN Acceptable Use · Price Chat", "What you can't use Vortex VPN for, what happens after an abuse report, and what we can and can't see."),
    "services": ("Vortex AI Services · Price Chat", "Useful tools for Price Chat members in Telegram: what each one does, its free limit and an example."),
    "privacy": ("Privacy · Price Chat", "How Price Chat handles member data, connected accounts and Price Chat XP."),
    "terms": ("Terms · Price Chat", "The rules of the Price Chat community and Price Chat XP."),
    "disclaimer": ("Disclaimer · Price Chat", "Price Chat content is for information and entertainment."),
    "contact": ("Contact · Price Chat", "How to reach Price Chat."),
}

# owner-only or personal addresses (mirrors NOINDEX_PATHS in seo.ts), matched against the path without its leading "/"
NOINDEX = [re.compile(p) for p in (r"^passport$", r"^website/profile$", r"^website/preview$")]


def is_noindex(path: str) -> bool:
    return any(r.match(path.strip("/")) for r in NOINDEX)


def encode_component(s: str) -> str:
    """encodeURIComponent()."""
    return quote(s, safe="-_.!~*'()")


def absolutize(v: Any, origin: str) -> Any:
    if isinstance(v, str):
        return origin.rstrip("/") + v if v.startswith("/") else v
    if isinstance(v, list):
        return [absolutize(x, origin) for x in v]
    if isinstance(v, dict):
        return {k: absolutize(x, origin) for k, x in v.items()}
    return v


def json_ld_script(blocks: list[dict[str, Any]], origin: str) -> str:
    return "".join('<script type="application/ld+json">' + json.dumps(absolutize(b, origin), ensure_ascii=False).replace("<", "\\u003c")
                   + "</script>" for b in blocks)


# --- members ------------------------------------------------------------------------------------------------


def profile_head(p: dict[str, Any]) -> dict[str, str]:
    badges = len(p.get("badges") or [])
    return {"title": f"{p['username']} · Price Chat Passport · {SITE}",
            "description": f"{p['rank']['name']} · Price Chat Rank {p['rank']['level']}{f' · {badges} badges' if badges else ''} · in Price Chat since {p['joined_at'][:7]}."}
