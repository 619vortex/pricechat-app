"""GUMMY tips real active members real GUMMY (owner, 2026-12-02). TEST FIXTURES: the fake Solana network from the GUMMY Welcome payout
tests (records each signed transaction; nothing reaches a real RPC) and the same members/history helpers."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from sqlalchemy.orm import Session

from app.gummy_game import tips
from app.gummy_game import wallet as gwallet
from tests.test_gummy_welcome_20261201 import group, history, member, verify_wallet
from tests.test_gummy_welcome_payouts_20261202 import FakeChain, parse

LIVE = SimpleNamespace(gummy_tips_mode="live")
SHADOW = SimpleNamespace(gummy_tips_mode="shadow")
DAY = 20790


def player(name: str, pts: int, days: int = 3) -> dict[str, Any]:
    return {"name": name, "day": DAY, "day_points": pts, "days": list(range(DAY - days + 1, DAY + 1))}


def members(db: Session) -> tuple[dict[str, dict[str, Any]], dict[int, str]]:
    src = group(db)
    addrs = {}
    for uid in (101, 102, 103):  # real, active, with a Passport and a verified wallet
        history(db, src, uid, n=12, days_ago=60)
        addrs[uid] = verify_wallet(db, member(db, tg=uid, created_days_ago=10))
    history(db, src, 104, n=12, days_ago=60)  # active but no Passport/wallet
    history(db, src, 105, n=12, days_ago=60)
    verify_wallet(db, member(db, tg=105, created_days_ago=10))  # played only one day
    ps = {"101": player("Ann", 50), "102": player("Bo", 40), "103": player("Cy", 30), "104": player("Di", 90), "105": player("Ed", 80, days=1),
          "106": player("Fay", 70)}  # Fay: no Passport, no history
    return ps, addrs


def test_the_top_real_active_members_are_picked_in_board_order(db: Session) -> None:
    ps, _ = members(db)
    chosen, no_wallet = tips.pick(db, ps, DAY)
    assert [c["name"] for c in chosen] == ["Ann", "Bo", "Cy"]  # Di/Fay: no Passport wallet; Ed: one day only
    assert no_wallet == 2
    tips.update_config(db, {"per_day": 1})
    assert [c["name"] for c in tips.pick(db, ps, DAY)[0]] == ["Ann"]


def test_live_tips_are_sent_from_his_wallet_once_and_shown_in_chat(db: Session) -> None:
    ps, addrs = members(db)
    gwallet.ensure_wallet(db)
    chain = FakeChain(gummy=100_000, sol=1.0)
    line = asyncio.run(tips.run(db, LIVE, ps, DAY, chain))
    assert line and "GUMMY's tips tonight" in line and "Ann 1,000 GUMMY" in line and "solscan.io/tx/" in line
    assert "verified wallet get GUMMY's tips" in line  # the Passport invitation for those who missed out
    assert len(chain.sent) == 3 and all(parse(w)["payer"] == gwallet.state(db)["address"] for w in chain.sent)
    assert [h["status"] for h in tips.state(db)["history"]] == ["sent"] * 3
    assert asyncio.run(tips.run(db, LIVE, ps, DAY, chain)) is None and len(chain.sent) == 3  # once a day
    assert tips.pick(db, ps, DAY + 1)[0] == []  # one tip per member every 7 days
    view = tips.view(db, LIVE)
    assert "…" in view["history"][0]["to"] and addrs[101] not in str(view) and "wallet_enc" not in str(view)


def test_he_only_gives_what_he_has(db: Session) -> None:
    ps, _ = members(db)
    gwallet.ensure_wallet(db)
    chain = FakeChain(gummy=15_000, sol=1.0)  # 10% of 15,000 = one tip of 1,000
    asyncio.run(tips.run(db, LIVE, ps, DAY, chain))
    assert len(chain.sent) == 1
    later = lambda d: {k: {**p, "day": d} for k, p in ps.items()}  # noqa: E731
    chain2 = FakeChain(gummy=0, sol=1.0)
    assert asyncio.run(tips.run(db, LIVE, later(DAY + 1), DAY + 1, chain2)) is None and chain2.sent == []
    assert "not enough" in tips.state(db)["skipped"]["why"]
    chain3 = FakeChain(gummy=1_000_000, sol=0.001)  # no SOL for fees: nothing
    assert asyncio.run(tips.run(db, LIVE, later(DAY + 2), DAY + 2, chain3)) is None and chain3.sent == []


def test_shadow_decides_and_sends_nothing_and_off_is_off(db: Session) -> None:
    ps, _ = members(db)
    gwallet.ensure_wallet(db)
    chain = FakeChain()
    assert asyncio.run(tips.run(db, SHADOW, ps, DAY, chain)) is None and chain.sent == []
    assert [h["status"] for h in tips.state(db)["history"]] == ["shadow"] * 3
    assert asyncio.run(tips.run(db, SimpleNamespace(gummy_tips_mode="off"), ps, DAY + 1, chain)) is None
    assert tips.state(db)["day"] == DAY


def test_a_failed_send_is_recorded_and_never_retried_the_same_day(db: Session) -> None:
    ps, _ = members(db)
    gwallet.ensure_wallet(db)
    chain = FakeChain(gummy=100_000)
    chain.fail_send = True
    assert asyncio.run(tips.run(db, LIVE, ps, DAY, chain)) is None
    # 2026-12-08: a send error can't prove nothing landed: "uncertain" (signature kept) until the chain says (tests/test_bot_games_gummy_tips.py)
    assert {h["status"] for h in tips.state(db)["history"]} == {"uncertain"} and all(h["sig"] for h in tips.state(db)["history"])
    chain.fail_send = False
    assert asyncio.run(tips.run(db, LIVE, ps, DAY, chain)) is None and chain.sent == []


def test_config_limits(db: Session) -> None:
    import pytest

    for bad in ({"amount": 0}, {"per_day": 9}, {"max_share": 0.5}):
        with pytest.raises(ValueError):
            tips.update_config(db, bad)
    assert tips.update_config(db, {"amount": 2500})["amount"] == 2500
