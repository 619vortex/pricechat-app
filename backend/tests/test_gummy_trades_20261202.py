"""GUMMY buys and sells announced in the GUMMY group (owner, 2026-12-02). TEST FIXTURES: tests/data_gummy_trades_mainnet.json holds
real public Solana mainnet transactions of the GUMMY mint (read 2026-12-02): swaps and one non-swap. Nothing is sent anywhere."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy.orm import Session

from app.earn import gummy_trades as g

TXS: dict[str, Any] = json.loads((Path(__file__).with_name("data_gummy_trades_mainnet.json")).read_text(encoding="utf-8"))
SETTINGS = SimpleNamespace(gummy_trades_chat="@thegummyonsolana", gummy_trades_min_usd=10)


def test_real_swaps_are_trades_and_other_transactions_are_not() -> None:
    trades = [g.parse(TXS[k]) for k in TXS if k.startswith("trade")]
    assert trades and all(t and t["side"] in ("buy", "sell") and t["gummy"] > 0 for t in trades)
    for t in trades:
        assert t["sol"] and 1.5e-6 < t["sol"] / t["gummy"] < 4e-6  # the price each paid matches GUMMY's market price at the time
    assert g.parse(TXS["none"]) is None


def test_the_message_reads_well() -> None:
    t = {"side": "buy", "gummy": 2_566_370.0, "sol": 6.549, "usdc": None, "wallet": "H46Uxka3KFiWC5niCkKhEWbNg3TQR7YWARN9Ege2hvmV", "sig": "abc"}
    m = g.message(t, 0.000375, 1_200_000)
    assert "🐳🐳🐳 <b>GUMMY WHALE BUY</b>" in m and "$962.39" in m and "6.549 SOL" in m  # $500 and up is a whale
    assert "🟢 <b>GUMMY BUY</b>" in g.message({**t, "gummy": 100_000.0}, 0.000375, None)
    assert "2.57M GUMMY" in m and "2.57M GUMMY" in m and "MC $1.20M" in m
    assert "🔴 <b>GUMMY SELL</b>" in g.message({**t, "side": "sell"}, 0.000375, None)


class Rpc:
    def __init__(self, sigs: list[str]) -> None:
        self.sigs = sigs

    def call(self, method: str, params: list[Any]) -> Any:
        if method == "getSignaturesForAddress":
            until = params[1].get("until")
            out = []
            for s in self.sigs:
                if s == until:
                    break
                out.append({"signature": s, "err": None})
            return out
        return TXS[params[0]]


class Bot:
    def __init__(self) -> None:
        self.sent: list[tuple[Any, str]] = []

    async def send_message(self, chat: Any, text: str, buttons: Any = None, html: bool = False, **_: Any) -> dict[str, Any]:
        self.sent.append((chat, text))
        return {"message_id": len(self.sent)}

    async def send_photo(self, chat: Any, png: bytes, caption: str, buttons: Any = None, html: bool = False, **_: Any) -> dict[str, Any]:
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        self.sent.append((chat, caption))
        self.photos = getattr(self, "photos", 0) + 1
        return {"message_id": len(self.sent)}


def test_no_backlog_then_new_trades_are_posted_once(db: Session) -> None:
    rpc, bot = Rpc(["none"]), Bot()
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    assert bot.sent == []  # the first run only remembers where the chain is
    rpc.sigs = ["trade1", "trade2", "none"]  # newest first
    out = asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    assert out["trades"] == 2 and len(bot.sent) == 2 and bot.sent[0][0] == "@thegummyonsolana"
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    assert len(bot.sent) == 2  # nothing twice


def test_small_trades_are_skipped_and_off_means_off(db: Session) -> None:
    rpc, bot = Rpc(["none"]), Bot()
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {}))
    rpc.sigs = ["trade2", "none"]
    asyncio.run(g.run(db, bot, SimpleNamespace(gummy_trades_chat="@x", gummy_trades_min_usd=10**9), rpc, {"price_usd": 0.000375}))
    assert bot.sent == []
    assert asyncio.run(g.run(db, bot, SimpleNamespace(gummy_trades_chat="", gummy_trades_min_usd=10), rpc, {})) == {"skipped": "off"}


def test_trades_go_out_as_picture_cards_and_whales_are_called_out(db: Session) -> None:
    from app.earn.gummy_card import card

    for side, usd in (("buy", 962.0), ("buy", 12.5), ("sell", 63.7), ("buy", None)):
        assert card(side, usd, 1_000_000.0, 2)[:8] == b"\x89PNG\r\n\x1a\n"
    t = {"side": "buy", "gummy": 2_566_370.0, "sol": 6.5, "usdc": None, "wallet": "H46Uxka3KFiWC5niCkKhEWbNg3TQR7YWARN9Ege2hvmV", "sig": "x"}
    assert g.message(t, 0.000375, None).startswith("🐳🐳🐳 <b>GUMMY WHALE BUY</b>")
    rpc, bot = Rpc(["none"]), Bot()
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    rpc.sigs = ["trade1", "none"]
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    assert getattr(bot, "photos", 0) == 1 and "GUMMY" in bot.sent[0][1]
