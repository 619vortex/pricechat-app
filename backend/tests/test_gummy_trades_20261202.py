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


ACT: dict[str, Any] = json.loads((Path(__file__).with_name("data_gummy_activity_mainnet.json")).read_text(encoding="utf-8"))


def test_swaps_signed_by_bots_are_seen_through_the_pool_and_everything_else_is_named() -> None:
    """Owner, 2026-12-02: everything on-chain shown live. Real mainnet: a bot-signed sell (seen from Raydium's vault side), a buy, a no-op."""
    sell = g.parse(ACT["transfer"])
    assert sell and sell["side"] == "sell" and round(sell["gummy"]) == 133578 and 1.5e-6 < sell["sol"] / sell["gummy"] < 4e-6
    assert g.activity(ACT["transfer"]) is None  # a swap is never also "activity"
    assert g.parse(ACT["buy"])["side"] == "buy"
    assert g.parse(ACT["nothing"]) is None and g.activity(ACT["nothing"]) is None


def test_activity_lines_read_well() -> None:
    w1, w2 = "3DwALL5H9QS4Yv2suVWHTS733YEK2LipSCvfomUBgKxh", "Bu8YA4gcRznFsrG32FAH9V57xyJzodvCLXfY7pp47aEY"
    assert "🔁 133.58K GUMMY ($25.11) moved" in g.activity_line({"kind": "transfer", "gummy": 133578, "from": w1, "to": w2, "sig": "s"}, 0.000188)
    assert "💧 Liquidity added" in g.activity_line({"kind": "add_liquidity", "gummy": 1e6, "sol": 2.5, "wallet": w1, "sig": "s"}, None)
    assert "🚰 Liquidity removed" in g.activity_line({"kind": "remove_liquidity", "gummy": 1e6, "sol": 2.5, "wallet": w1, "sig": "s"}, None)
    assert "received" in g.activity_line({"kind": "received", "gummy": 5e5, "wallet": w1, "sig": "s"}, None)


def test_other_on_chain_activity_goes_out_as_one_message_and_dust_alone_stays_quiet(db: Session, monkeypatch: Any) -> None:
    big = {"kind": "transfer", "gummy": 1_000_000.0, "from": "A" * 44, "to": "B" * 44, "sig": "s1"}
    dust = {"kind": "transfer", "gummy": 100.0, "from": "C" * 44, "to": "D" * 44, "sig": "s2"}
    plan = {"x1": big, "x2": dust, "x3": dust}
    monkeypatch.setattr(g, "parse", lambda tx: None)
    monkeypatch.setattr(g, "activity", lambda tx: plan.get(tx))
    rpc, bot = Rpc(["none"]), Bot()
    rpc.call = lambda m, p: ([{"signature": s, "err": None} for s in rpc.sigs[:rpc.sigs.index(p[1]["until"])]]
                             if m == "getSignaturesForAddress" and p[1].get("until") else
                             [{"signature": s, "err": None} for s in rpc.sigs] if m == "getSignaturesForAddress" else p[0])
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    rpc.sigs = ["x3", "x2", "x1", "none"]
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    assert len(bot.sent) == 1 and "GUMMY on-chain" in bot.sent[0][1] and "…and 2 small moves under $1" in bot.sent[0][1]
    rpc.sigs = ["x5", "x3", "x2", "x1", "none"]
    plan["x5"] = dust
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    assert len(bot.sent) == 1  # dust alone: no message


class SlowRpc(Rpc):
    """The public RPC under rate limits: every getTransaction costs `cost` seconds on the run's clock."""

    def __init__(self, sigs: list[str], cost: float) -> None:
        super().__init__(sigs)
        self.now, self.cost, self.reads = 0.0, cost, []

    def clock(self) -> float:
        return self.now

    def call(self, method: str, params: list[Any]) -> Any:
        if method == "getTransaction":
            self.now += self.cost
            self.reads.append(params[0])
        return super().call(method, params)


def test_a_slow_rpc_never_sticks_the_feed_the_next_run_carries_on(db: Session) -> None:
    """2026-12-17: earn.gummy_trades failed 3 runs in a row (55 s timeout): 25 rate-limited reads per run, the cursor saved only
    at the end, so every run re-read the same transactions. Now a run reads for FETCH_BUDGET_S, oldest first, and moves the cursor."""
    rpc, bot = SlowRpc(["start"], cost=20.0), Bot()
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}, clock=rpc.clock))  # remembers where the chain is
    rpc.sigs = ["trade1", "trade2", "none", "start"]  # newest first
    out = asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}, clock=rpc.clock))
    assert rpc.reads == ["none", "trade2"] and out["new"] == 2 and out["deferred"] == 1  # 20 s + 20 s > 30 s: stop, oldest first
    assert len(bot.sent) == 1
    out = asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}, clock=rpc.clock))
    assert rpc.reads == ["none", "trade2", "trade1"] and out["deferred"] == 0 and len(bot.sent) == 2  # the rest, from the cursor
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}, clock=rpc.clock))
    assert rpc.reads == ["none", "trade2", "trade1"] and len(bot.sent) == 2  # nothing read or posted twice


def test_a_run_cut_off_while_posting_never_repeats_a_post(db: Session) -> None:
    """The scheduler cancels a run at 55 s. The cursor is saved before posting, so the next run doesn't post the same trades again."""

    class CutOff(Bot):
        async def send_photo(self, chat: Any, png: bytes, caption: str, **kw: Any) -> dict[str, Any]:
            await super().send_photo(chat, png, caption, **kw)
            raise asyncio.CancelledError  # what the scheduler's timeout raises inside the run

    rpc, bot = Rpc(["start"]), CutOff()
    asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    rpc.sigs = ["trade1", "trade2", "none", "start"]
    try:
        asyncio.run(g.run(db, bot, SETTINGS, rpc, {"price_usd": 0.000375}))
    except asyncio.CancelledError:
        pass
    assert len(bot.sent) == 1  # one post went out before the cut
    again = Bot()
    out = asyncio.run(g.run(db, again, SETTINGS, rpc, {"price_usd": 0.000375}))
    assert again.sent == [] and out == {"new": 0}  # nothing repeated (the other trade's post is lost, never doubled)
