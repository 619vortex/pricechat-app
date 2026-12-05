"""One-sentence market-move captions (owner, 2026-12-03): "Simplify all market movement captions on Telegram and X. Use one short, factual
sentence containing the asset, percentage change, timeframe and current price. Remove repetitive headlines, statistical explanations, previous
alert commentary and unnecessary disclaimers. Preserve accurate instrument identification. Let the chart speak for itself."

    Bitcoin falls 10.2% in 24 hours to $81,240.
    Hyperliquid's Gold perp rises 3.1% in 4 hours to $4,212.

Only the words change: what is detected, checked and when it is sent are untouched (app/newsdesk/marketlane, events, livedata)."""
from __future__ import annotations

import html
from typing import Any

CRYPTO_TAGS = {"BTC-USD": "BTC", "ETH-USD": "ETH", "SOL-USD": "SOL", "XRP-USD": "XRP"}  # X cashtags: crypto only ($GOLD is a token)
WINDOW_WORDS = {"15m": "in 15 minutes", "1h": "in an hour", "4h": "in 4 hours", "24h": "in 24 hours", "day": "today"}


def pct(p: float) -> str:
    return f"{abs(p):.1f}%" if abs(p) >= 0.95 else f"{abs(p):.2f}%"


STRONG = 2.0  # a move at least this many times its asset's own line is "surges"/"plunges" (marketlane.MAJOR_MULTIPLE, desk ratio)


def verb(change: float, ratio: float = 0.0) -> str:
    """Owner, 2026-12-03: "rises, falls, surges or plunges appropriately": the strong verb only for an outsized move for that asset."""
    if ratio >= STRONG:
        return "surges" if change > 0 else "plunges"
    return "rises" if change > 0 else "falls"


def sentence(name: str, change: float, when: str, price: str, ratio: float = 0.0, venue: str = "") -> str:
    """The whole caption, as a wire headline: asset, verb, size, timeframe, price, and where the price is from when it isn't the asset's
    own market ("Gold rises 3.0% in 24 hours to $3,746.70 on Hyperliquid")."""
    return f"{name} {verb(change, ratio)} {pct(change)} {when} to {price}{f' on {venue}' if venue else ''}."


def _money(symbol: str, v: float) -> str:
    from app.newsdesk import writer

    return writer.level(v) if symbol.startswith("^") else writer.usd(v)


def desk_line(ev: Any, platform: str) -> str:
    """A desk-measured price move (events kind market/update with a move's figures) as one sentence, else "" (news, levels, extremes,
    liquidations keep their own captions). X names crypto by cashtag, everything else by name."""
    f = getattr(ev, "facts", None) or {}
    if getattr(ev, "kind", "") not in ("market", "update") or f.get("kind") not in ("move", "wide"):
        return ""
    figs = [x for x in f.get("figures") or [] if x.get("price") and x.get("change") is not None]
    window = str(f.get("window") or "")
    if not figs or window not in WINDOW_WORDS:
        return ""
    lead = figs[0]
    symbol = str(lead.get("symbol") or f.get("symbol") or "")
    name = str(lead.get("name") or symbol)
    if platform == "x" and symbol in CRYPTO_TAGS:
        name = f"${CRYPTO_TAGS[symbol]}"
    when = WINDOW_WORDS[window]
    if window == "day" and str(f.get("session") or "") == "close":
        when = "on the day"
    return sentence(name, float(lead["change"]), when, _money(symbol, float(lead["price"])), float(f.get("ratio") or 0))


def telegram(line: str, sign: str = "@thepricechat") -> tuple[str, str]:
    """(html, plain): the sentence, then the channel's signature."""
    return f"{html.escape(line, quote=False)}\n\n{sign}", f"{line}\n\n{sign}"
