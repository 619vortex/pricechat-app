"""An asset's own price is not the return of something built on it (owner, 2026-12-02: "Distinguish actual asset price movements from ETF
performance, fund returns and company stock movements"). X post 3217, "Bitcoin fund loses 16.5% in November", went out through the fast
lane as "major move: BTC 16.5%": the fund lost it, not bitcoin.

mask(text) blanks every asset name that only names a vehicle ("Bitcoin fund", "spot Ether ETF", "Bitcoin miner", "fund tied to gold"), so
whoever asks "which asset moved" no longer finds it there. Same length, so positions in the masked text are positions in the text."""

from __future__ import annotations

import re

ASSET = (r"(?:bitcoin|btc|ethereum|ether|eth|solana|sol|xrp|crypto(?:currency)?|digital[- ]asset|hyperliquid|gold|silver|copper|oil|crude|brent|wti|"
         r"natural gas)")
INDEX = r"(?:s&p(?:\s?500)?|nasdaq(?:[- ]100)?|dow(?: jones)?)"  # "Nasdaq stocks fall" is the index; "Nasdaq 100 ETF falls" is a fund
TAG = r"(?:\s?\(\$[A-Za-z]{1,6}\))?"  # "Bitcoin ($BTC) fund"
MID = (r"(?:(?:hedge|treasury|spot|exchange[- ]traded|futures|mining|basis\+?|income|index|yield|covered[- ]call|leveraged|inverse|investment|"
       r"holding|reserve|proxy|venture|quant|trading|lending|infrastructure|services|royalty|major|giant|producers?'?)\s+){0,3}")
VEHICLE = (r"(?:funds?|etfs?|etps?|etns?|trusts?|notes?|portfolio|stocks?|shares|equit(?:y|ies)|compan(?:y|ies)|firms?|miners?|majors?|giants?|"
           r"explorers?|drillers?|producers?|treasur(?:y|ies)|holders?|investors?|lenders?|exchanges?|bank|start-?ups?|developers?|platforms?)")
_BEFORE = re.compile(rf"\b{ASSET}{TAG}(?=(?:['’]s)?\s+{MID}{VEHICLE}\b)", re.I)
_INDEX = re.compile(rf"\b{INDEX}(?=\s+{MID}(?:funds?|etfs?|etps?|trusts?|compan(?:y|ies)|firms?)\b)", re.I)
# "Bitcoin-heavy Strategy", "gold-backed fund", "oil-linked notes"
_HYPHEN = re.compile(rf"\b{ASSET}(?=[-‑](?:heavy|linked|backed|holding|focused|tracking|rich|buying|mining|treasury)\b)", re.I)
# "fund tied to Bitcoin", "ETF tracking the S&P 500", "shares of Bitcoin..."
_AFTER = re.compile(rf"\b{VEHICLE}\s+(?:(?:that|which)\s+)?(?:tied to|linked to|tracking|tracks|backed by|holding|holds|exposed to|betting on)\s+(?:the\s+)?"
                    rf"(?P<a>{ASSET}|{INDEX})\b", re.I)


def mask(text: str) -> str:
    t = text or ""
    spans = [m.span() for rx in (_BEFORE, _INDEX, _HYPHEN) for m in rx.finditer(t)] + [m.span("a") for m in _AFTER.finditer(t)]
    for a, b in spans:
        t = t[:a] + " " * (b - a) + t[b:]
    return t


__all__ = ["mask"]
