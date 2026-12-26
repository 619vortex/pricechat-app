"""GUMMY Welcome automatic payouts (owner, 2026-12-02: "I'll deposit GUMMY to this wallet and it will auto distribute").
TEST FIXTURES: a fake Solana network (FakeChain) that records every signed transaction; nothing reaches a real RPC."""

from __future__ import annotations

import struct
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.members import gummy_welcome as gw
from app.members import solana, solana_tx
from app.members.rewards import RewardError
from app.models.gummy_welcome import GwEvent
from app.models.rewards import RewardClaim
from tests.test_gummy_welcome_20261201 import LIVE, group, history, member, verify_wallet


class FakeChain:
    def __init__(self, gummy: float = 10_000, sol: float = 1.0) -> None:
        self.gummy, self.sol = gummy, sol
        self.sent: list[bytes] = []
        self.statuses: dict[str, dict[str, Any] | None] = {}
        self.height = 1000
        self.fail_send = False

    def mint_info(self, mint: str) -> tuple[str, int]:
        return solana_tx.TOKEN, 9

    def blockhash(self) -> tuple[str, int]:
        return solana.b58encode(bytes([len(self.sent) + 1]) * 16 + self.height.to_bytes(16, "big")), self.height + 150

    def block_height(self) -> int:
        return self.height

    def token_balance(self, owner: str, mint: str) -> float:
        return self.gummy

    def sol_balance(self, address: str) -> int:
        return int(self.sol * 1e9)

    def send(self, wire: bytes) -> str:
        if self.fail_send:
            raise solana_tx.SolanaError("node is behind")
        self.sent.append(wire)
        return solana.b58encode(wire[1:65])

    def status(self, sig: str) -> dict[str, Any] | None:
        return self.statuses.get(sig)

    def confirm_all(self) -> None:
        for w in self.sent:
            self.statuses[solana.b58encode(w[1:65])] = {"confirmationStatus": "confirmed", "err": None}


def parse(wire: bytes) -> dict[str, Any]:
    """Decode our own legacy transaction (single signer) to check what it does."""
    sig, msg = wire[1:65], wire[65:]
    n_sig, _, _ = msg[0], msg[1], msg[2]
    n_keys = msg[3]
    keys = [solana.b58encode(msg[4 + 32 * i: 36 + 32 * i]) for i in range(n_keys)]
    pos = 4 + 32 * n_keys + 32
    n_ix = msg[pos]
    pos += 1
    ixs = []
    for _ in range(n_ix):
        prog = keys[msg[pos]]
        na = msg[pos + 1]
        accs = [keys[i] for i in msg[pos + 2: pos + 2 + na]]
        pos += 2 + na
        dl = msg[pos]
        data = msg[pos + 1: pos + 1 + dl]
        pos += 1 + dl
        ixs.append((prog, accs, data))
    Ed25519PublicKey.from_public_bytes(solana.b58decode(keys[0])).verify(sig, msg)  # signed by the fee payer
    return {"payer": keys[0], "n_sig": n_sig, "ixs": ixs}




@pytest.fixture
def chain() -> FakeChain:
    return FakeChain()


def setup(db: Session, chain: FakeChain, budget: int = 10) -> Any:
    src = group(db)
    wallet = gw.create_wallet(db, "test")
    gw.update_config(db, {"budget": budget})
    st = gw.state(db)
    st.update(treasury_balance=chain.gummy, treasury_sol=chain.sol, treasury_checked_at=gw.utcnow().isoformat())
    gw._save(db, st=st)
    gw.activate(db, LIVE, "test", "ACTIVATE")
    return src, wallet


def claimant(db: Session, src: Any, uid: int, days_ago: int = 60) -> tuple[Any, str]:
    history(db, src, uid, n=12, days_ago=days_ago)
    m = member(db, tg=uid, created_days_ago=10)
    addr = verify_wallet(db, m)
    gw.claim(db, LIVE, m)
    return m, addr


def test_the_campaign_wallet_is_made_on_the_server_and_is_the_treasury(db: Session) -> None:
    addr = gw.create_wallet(db, "test")
    assert solana.is_address(addr) and gw.config(db)["treasury"] == addr
    assert "wallet_enc" in gw.state(db) and solana_tx.address_of(gw._seed(db)) == addr
    with pytest.raises(RewardError, match="already exists"):
        gw.create_wallet(db, "test")
    with pytest.raises(RewardError, match="campaign wallet"):
        gw.update_config(db, {"treasury": solana.b58encode(b"\x09" * 32)})
    ov = gw.overview(db, LIVE)
    assert "wallet_enc" not in str(ov) and ov["treasury"]["campaign_wallet"] == addr  # the key never leaves the server


def test_activation_needs_sol_for_fees(db: Session) -> None:
    group(db)
    gw.create_wallet(db, "test")
    gw.update_config(db, {"budget": 100})
    st = gw.state(db)
    st.update(treasury_balance=50_000, treasury_sol=0.05, treasury_checked_at=gw.utcnow().isoformat())
    gw._save(db, st=st)
    with pytest.raises(RewardError, match="SOL for fees"):
        gw.activate(db, LIVE, "test", "ACTIVATE")
    st.update(treasury_sol=0.25)
    gw._save(db, st=st)
    gw.activate(db, LIVE, "test", "ACTIVATE")


def test_a_clean_claim_is_paid_and_confirmed(db: Session, chain: FakeChain) -> None:
    src, wallet = setup(db, chain)
    m, addr = claimant(db, src, 201)
    out = gw.payouts(db, LIVE, chain)
    assert (out["approved"], out["sent"]) == (1, 1) and len(chain.sent) == 1
    tx = parse(chain.sent[0])
    assert tx["payer"] == wallet and tx["n_sig"] == 1
    prog, accs, data = tx["ixs"][3]
    assert prog == solana_tx.TOKEN and data == bytes([12]) + struct.pack("<QB", 100 * 10**9, 9)  # TransferChecked 100 GUMMY, 9 decimals
    assert accs == [solana_tx.ata(wallet, gw.MINT), gw.MINT, solana_tx.ata(addr, gw.MINT), wallet]
    assert tx["ixs"][2][0] == solana_tx.ATA_PROGRAM and tx["ixs"][2][2] == bytes([1])  # the recipient's account, created if missing
    c = db.scalar(select(RewardClaim))
    assert c.status == "APPROVED" and c.fulfillment_ref
    assert gw.payouts(db, LIVE, chain)["sent"] == 0  # in flight: never sent twice
    chain.confirm_all()
    assert gw.payouts(db, LIVE, chain)["confirmed"] == 1
    db.refresh(c)
    assert c.status == "FULFILLED" and gw.status(db, LIVE, m)["state"] == "sent"


def test_flagged_claims_wait_for_a_person(db: Session, chain: FakeChain) -> None:
    src, _ = setup(db, chain)
    claimant(db, src, 211, days_ago=20)  # first group message 20 days ago: telegram_new
    out = gw.payouts(db, LIVE, chain)
    assert out["approved"] == 0 and chain.sent == []
    assert gw.payout_summary(db)["held"] == 1
    gw.update_config(db, {"hold_flags": ""})
    assert gw.payouts(db, LIVE, chain)["sent"] == 1


def test_a_send_error_is_retried_only_after_the_blockhash_expired(db: Session, chain: FakeChain) -> None:
    src, _ = setup(db, chain)
    claimant(db, src, 221)
    chain.fail_send = True
    gw.payouts(db, LIVE, chain)
    c = db.scalar(select(RewardClaim))
    first = c.fulfillment_ref
    assert first and c.status == "APPROVED"  # recorded before sending
    chain.fail_send = False
    assert gw.payouts(db, LIVE, chain)["sent"] == 0 and chain.sent == []  # blockhash still valid: it might yet land
    chain.height += 200  # expired, and the network never saw it
    out = gw.payouts(db, LIVE, chain)  # clears it and sends a new one (new blockhash, so a new signature)
    db.refresh(c)
    assert (out["retry"], out["sent"]) == (1, 1) and c.fulfillment_ref and c.fulfillment_ref != first


def test_a_failed_transaction_alerts_and_retries(db: Session, chain: FakeChain) -> None:
    src, _ = setup(db, chain)
    claimant(db, src, 231)
    gw.payouts(db, LIVE, chain)
    sig = db.scalar(select(RewardClaim)).fulfillment_ref
    chain.statuses[sig] = {"confirmationStatus": "confirmed", "err": {"InstructionError": [3, "Custom"]}}
    out = gw.payouts(db, LIVE, chain)
    assert out["alerts"] and db.scalar(select(GwEvent).where(GwEvent.kind == "payout_failed")) is not None
    assert out["sent"] == 1  # sent again in the same pass


def test_low_balance_pauses_and_alerts(db: Session, chain: FakeChain) -> None:
    src, _ = setup(db, chain)
    claimant(db, src, 241)
    chain.gummy = 50
    out = gw.payouts(db, LIVE, chain)
    assert out["sent"] == 0 and "paused" in out["alerts"][0]


def test_daily_cap_and_nothing_happens_before_activation(db: Session, chain: FakeChain) -> None:
    src, _ = setup(db, chain)
    gw.update_config(db, {"hold_flags": ""})
    for uid in (251, 252, 253):
        claimant(db, src, uid)
    gw.deactivate(db, "test")
    assert gw.payouts(db, LIVE, chain).get("skipped") and chain.sent == []
    gw.activate(db, LIVE, "test", "ACTIVATE")
    gw.update_config(db, {"auto_pay_daily_cap": 2})
    assert gw.payouts(db, LIVE, chain)["sent"] == 2
    assert gw.payouts(db, LIVE, chain)["sent"] == 0


def test_test_payout_and_sweep(db: Session, chain: FakeChain) -> None:
    gw.create_wallet(db, "test")
    to = solana.b58encode(b"\x05" * 32)
    with pytest.raises(RewardError, match="SEND"):
        gw.test_payout(db, to, 1, "yes", chain)
    chain.statuses = _AutoConfirm()
    out = gw.test_payout(db, to, 1, "SEND", chain)
    assert out["status"] == "confirmed" and parse(chain.sent[-1])["ixs"][3][2] == bytes([12]) + struct.pack("<QB", 10**9, 9)
    swept = gw.sweep(db, to, "SWEEP", chain)
    assert swept["amount"] == chain.gummy


class _AutoConfirm(dict):
    def get(self, key: Any, default: Any = None) -> Any:
        return {"confirmationStatus": "confirmed", "err": None}
