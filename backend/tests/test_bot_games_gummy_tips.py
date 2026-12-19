"""GUMMY tips safety (QA 2026-12-08, owner approved the fixes): suspended Passports are skipped, a send that errors after it may have landed
is kept as "uncertain" with its signature and holds that person, tips are confirmed on chain, an RPC outage at board time is recorded and
alerted, and two overlapping runs never double-send. Fake chain only (tests.test_gummy_welcome_payouts_20261202.FakeChain): nothing
reaches Solana or Telegram."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.gummy_game import tips
from app.gummy_game import wallet as gwallet
from tests.test_gummy_tips_20261202 import DAY, LIVE, members
from tests.test_gummy_welcome_payouts_20261202 import FakeChain


class LandsThenTimesOut(FakeChain):
    """The RPC accepts the transaction (it lands) but the HTTP answer times out: send() raises after broadcasting."""

    def send(self, wire: bytes) -> str:
        self.sent.append(wire)
        raise TimeoutError("read timed out")


def later(ps: dict[str, Any], d: int) -> dict[str, Any]:
    return {k: {**p, "day": d, "days": list(range(d - 3, d + 1))} for k, p in ps.items()}


@pytest.fixture
def alerts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    said: list[str] = []

    async def fake(db: Session, text: str) -> None:
        said.append(text)

    monkeypatch.setattr(tips, "_alert", fake)
    return said


def test_suspended_and_xp_suspended_passports_are_never_tipped(db: Session) -> None:
    from app.members.gummy_welcome import member_of_tg

    ps, _ = members(db)
    member_of_tg(db, 101).status = "suspended"
    member_of_tg(db, 102).xp_suspended = True
    db.commit()
    chosen, _ = tips.pick(db, ps, DAY)
    assert [c["name"] for c in chosen] == ["Cy"]  # Ann (suspended) and Bo (XP suspended) are refused, as for goal claims


def test_a_tip_that_timed_out_after_landing_is_uncertain_held_and_then_confirmed(db: Session, alerts: list[str]) -> None:
    ps, _ = members(db)
    gwallet.ensure_wallet(db)
    chain = LandsThenTimesOut(gummy=1_000_000, sol=1.0)
    assert asyncio.run(tips.run(db, LIVE, ps, DAY, chain)) is None  # nothing claimed in the chat
    assert len(chain.sent) == 3
    hist = tips.state(db)["history"]
    assert {h["status"] for h in hist} == {"uncertain"} and all(h["sig"] and h["lvbh"] for h in hist)  # the signature is kept
    assert alerts and "may or may not have landed" in alerts[0]
    # the next night: the same three are held (uncertain counts as paid), nobody is tipped twice
    chain2 = FakeChain(gummy=1_000_000, sol=1.0)
    line = asyncio.run(tips.run(db, LIVE, later(ps, DAY + 1), DAY + 1, chain2)) or ""
    assert not any(n in line for n in ("Ann", "Bo", "Cy")) and len(chain2.sent) <= 1  # only Ed (newly qualified) may be tipped
    # the chain says they landed: confirmed
    chain.confirm_all()
    assert tips.confirm(db, chain)["confirmed"] == 3
    assert {h["status"] for h in tips.state(db)["history"] if h["day"] == DAY} == {"confirmed"}


def test_an_uncertain_tip_that_never_landed_fails_after_expiry_and_frees_the_person(db: Session, alerts: list[str]) -> None:
    ps, _ = members(db)
    gwallet.ensure_wallet(db)
    chain = FakeChain(gummy=1_000_000, sol=1.0)
    chain.fail_send = True  # the node refused it
    asyncio.run(tips.run(db, LIVE, ps, DAY, chain))
    assert {h["status"] for h in tips.state(db)["history"]} == {"uncertain"}
    assert tips.confirm(db, chain) == {"confirmed": 0, "failed": 0}  # not expired yet: still held
    chain.height += 1000  # its blockhash expired and the chain never saw it
    assert tips.confirm(db, chain) == {"confirmed": 0, "failed": 3}
    assert all(h["error"] == "expired, never landed" for h in tips.state(db)["history"])
    names = [c["name"] for c in tips.pick(db, later(ps, DAY + 1), DAY + 1)[0]]
    assert "Ann" in names and "Bo" in names  # only now: free to be tipped again


def test_sent_tips_are_confirmed_on_chain_and_a_chain_error_is_failed(db: Session) -> None:
    ps, _ = members(db)
    gwallet.ensure_wallet(db)
    chain = FakeChain(gummy=1_000_000, sol=1.0)
    line = asyncio.run(tips.run(db, LIVE, ps, DAY, chain))
    assert line and "solscan.io/tx/" in line
    assert {h["status"] for h in tips.state(db)["history"]} == {"sent"}  # broadcast, not confirmed yet
    chain.confirm_all()
    first = tips.state(db)["history"][0]["sig"]
    chain.statuses[first] = {"confirmationStatus": "confirmed", "err": {"InstructionError": [0, "x"]}}
    assert tips.confirm(db, chain) == {"confirmed": 2, "failed": 1}
    by = {h["sig"]: h["status"] for h in tips.state(db)["history"]}
    assert by[first] == "failed" and sorted(by.values()) == ["confirmed", "confirmed", "failed"]


def test_the_minute_tick_confirms_at_most_every_five_minutes(db: Session) -> None:
    ps, _ = members(db)
    gwallet.ensure_wallet(db)
    chain = FakeChain(gummy=1_000_000, sol=1.0)
    asyncio.run(tips.run(db, LIVE, ps, DAY, chain))
    chain.confirm_all()
    assert asyncio.run(tips.tick(db, LIVE, 10_000.0, chain)) == {"confirmed": 3, "failed": 0}
    assert asyncio.run(tips.tick(db, LIVE, 10_060.0, chain)) is None  # nothing open any more


def test_rpc_down_at_board_time_is_recorded_and_alerted(db: Session, alerts: list[str]) -> None:
    ps, _ = members(db)
    gwallet.ensure_wallet(db)

    class Down(FakeChain):
        def token_balance(self, owner: str, mint: str) -> float:
            raise ConnectionError("rpc down")

    assert asyncio.run(tips.run(db, LIVE, ps, DAY, Down())) is None
    st = tips.state(db)
    assert st["day"] == DAY and not st.get("history") and "ConnectionError" in st["skipped"]["why"]
    assert alerts and "Nothing was sent" in alerts[0]


def test_two_overlapping_runs_send_once(db: Session, alerts: list[str]) -> None:
    ps, _ = members(db)
    gwallet.ensure_wallet(db)
    chain = FakeChain(gummy=1_000_000, sol=1.0)

    async def both() -> list[Any]:
        return await asyncio.gather(tips.run(db, LIVE, ps, DAY, chain), tips.run(db, LIVE, ps, DAY, chain))

    asyncio.run(both())
    assert len(chain.sent) == 3  # one tip each, never a second
    assert len(tips.state(db)["history"]) == 3
