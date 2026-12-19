"""Sending SPL tokens from the GUMMY welcome campaign wallet, with no Solana SDK: legacy transactions built by hand, signed with
ed25519 (`cryptography`), sent through Solana's JSON-RPC.

What a payout is: one transaction with (1) a small compute-unit price so it lands when the network is busy, (2) the Associated Token
Account program's CreateIdempotent for the recipient's GUMMY account (a no-op when it exists; the campaign wallet pays its ~0.002 SOL
rent when it doesn't), (3) the token program's TransferChecked (amount AND decimals checked on chain). The token program (classic
SPL Token or Token-2022) and the decimals are read from the mint account itself, never assumed.

Reference: Solana's transaction format (message header, compact-u16 arrays, recent blockhash), the ATA derivation
(find_program_address over [owner, token program, mint]) and the SPL Token instruction layouts (TransferChecked = 12)."""

from __future__ import annotations

import base64
import hashlib
import struct
from dataclasses import dataclass
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.members.solana import b58decode, b58encode

SYSTEM = "11111111111111111111111111111111"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
ATA_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
COMPUTE_BUDGET = "ComputeBudget111111111111111111111111111111"
PRIORITY_MICRO_LAMPORTS = 20_000  # per compute unit: ~0.000001 SOL on a ~40k CU payout
COMPUTE_UNITS = 60_000
ATA_RENT_LAMPORTS = 2_039_280  # rent-exempt minimum of a token account (165 bytes)
LAMPORTS = 1_000_000_000


class SolanaError(RuntimeError):
    """The RPC refused or failed; the message is safe to show to an admin."""


# --- keys -----------------------------------------------------------------------------------------------------------------------


def new_seed() -> bytes:
    """A fresh 32-byte ed25519 seed (the private key). Callers store it encrypted and never show it."""
    from cryptography.hazmat.primitives.serialization import NoEncryption, PrivateFormat

    return Ed25519PrivateKey.generate().private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())


def address_of(seed: bytes) -> str:
    return b58encode(Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))


# --- program derived addresses --------------------------------------------------------------------------------------------------

_P = 2**255 - 19
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def on_curve(b: bytes) -> bool:
    """Whether 32 bytes decompress to an ed25519 point (a PDA must NOT be on the curve, so no private key can exist for it)."""
    y = int.from_bytes(b, "little") & ((1 << 255) - 1)
    y %= _P
    u, v = (y * y - 1) % _P, (_D * y * y + 1) % _P
    x2 = u * pow(v, _P - 2, _P) % _P
    if x2 == 0:
        return True
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P == 0:
        return True
    return (x * _I % _P) ** 2 % _P == x2


def find_program_address(seeds: list[bytes], program: str) -> tuple[str, int]:
    prog = b58decode(program)
    for bump in range(255, -1, -1):
        h = hashlib.sha256(b"".join(seeds) + bytes([bump]) + prog + b"ProgramDerivedAddress").digest()
        if not on_curve(h):
            return b58encode(h), bump
    raise SolanaError("no program address found")


def ata(owner: str, mint: str, token_program: str = TOKEN) -> str:
    """The owner's associated token account for the mint."""
    return find_program_address([b58decode(owner), b58decode(token_program), b58decode(mint)], ATA_PROGRAM)[0]


# --- transactions ---------------------------------------------------------------------------------------------------------------


@dataclass
class Ix:
    program: str
    accounts: list[tuple[str, bool, bool]]  # (pubkey, signer, writable)
    data: bytes


def shortvec(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def compile_message(payer: str, ixs: list[Ix], blockhash: str) -> bytes:
    """A legacy message: the fee payer first, then signers, writable before read-only, programs as read-only non-signers."""
    meta: dict[str, list[bool]] = {payer: [True, True]}
    order = [payer]
    for ix in ixs:
        for key, signer, writable in ix.accounts:
            if key not in meta:
                meta[key] = [signer, writable]
                order.append(key)
            else:
                meta[key][0] |= signer
                meta[key][1] |= writable
        if ix.program not in meta:
            meta[ix.program] = [False, False]
            order.append(ix.program)

    def rank(k: str) -> int:
        s, w = meta[k]
        return 0 if (s and w) else 1 if s else 2 if w else 3

    keys = sorted(order, key=lambda k: (k != payer, rank(k)))  # stable: first-seen order inside each class
    n_sig = sum(1 for k in keys if meta[k][0])
    n_ro_sig = sum(1 for k in keys if meta[k][0] and not meta[k][1])
    n_ro_unsig = sum(1 for k in keys if not meta[k][0] and not meta[k][1])
    idx = {k: i for i, k in enumerate(keys)}
    out = bytearray([n_sig, n_ro_sig, n_ro_unsig]) + shortvec(len(keys))
    for k in keys:
        out += b58decode(k).rjust(32, b"\x00")
    out += b58decode(blockhash).rjust(32, b"\x00")
    out += shortvec(len(ixs))
    for ix in ixs:
        out += bytes([idx[ix.program]]) + shortvec(len(ix.accounts)) + bytes(idx[a[0]] for a in ix.accounts)
        out += shortvec(len(ix.data)) + ix.data
    return bytes(out)


def sign(message: bytes, seed: bytes) -> tuple[bytes, str]:
    """(wire transaction, its signature = the transaction id). One signer: the campaign wallet pays and authorises."""
    sig = Ed25519PrivateKey.from_private_bytes(seed).sign(message)
    return shortvec(1) + sig + message, b58encode(sig)


def payout_ixs(source_wallet: str, recipient: str, mint: str, token_program: str, decimals: int, amount_units: int) -> list[Ix]:
    src = ata(source_wallet, mint, token_program)
    dst = ata(recipient, mint, token_program)
    return [
        Ix(COMPUTE_BUDGET, [], bytes([2]) + struct.pack("<I", COMPUTE_UNITS)),  # SetComputeUnitLimit
        Ix(COMPUTE_BUDGET, [], bytes([3]) + struct.pack("<Q", PRIORITY_MICRO_LAMPORTS)),  # SetComputeUnitPrice
        Ix(ATA_PROGRAM, [(source_wallet, True, True), (dst, False, True), (recipient, False, False), (mint, False, False),
                         (SYSTEM, False, False), (token_program, False, False)], bytes([1])),  # CreateIdempotent
        Ix(token_program, [(src, False, True), (mint, False, False), (dst, False, True), (source_wallet, True, False)],
           bytes([12]) + struct.pack("<QB", amount_units, decimals)),  # TransferChecked
    ]


def sol_transfer_ix(source: str, to: str, lamports: int) -> Ix:
    return Ix(SYSTEM, [(source, True, True), (to, False, True)], struct.pack("<IQ", 2, lamports))


# --- RPC ------------------------------------------------------------------------------------------------------------------------


class Rpc:
    def __init__(self, url: str, transport: httpx.BaseTransport | None = None, timeout: float = 20.0) -> None:
        self.url = url
        self._http = httpx.Client(timeout=timeout, transport=transport)

    def call(self, method: str, params: list[Any], tries: int = 3) -> Any:
        import time

        for attempt in range(tries):
            try:
                r = self._http.post(self.url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                if r.status_code == 429 and attempt + 1 < tries:  # the public RPC's rate limit: back off and retry
                    time.sleep(1.5 * (attempt + 1))
                    continue
                r.raise_for_status()
                data = r.json()
                break
            except (httpx.HTTPError, ValueError) as e:
                if attempt + 1 < tries and not isinstance(e, ValueError):
                    time.sleep(1.0)
                    continue
                raise SolanaError(f"Solana RPC unreachable ({type(e).__name__})") from e
        if data.get("error"):
            raise SolanaError(str((data["error"] or {}).get("message") or "RPC error")[:200])
        return data.get("result")

    def mint_info(self, mint: str) -> tuple[str, int]:
        """(token program, decimals) from the mint account."""
        v = (self.call("getAccountInfo", [mint, {"encoding": "jsonParsed"}]) or {}).get("value")
        if not v:
            raise SolanaError("mint not found")
        program = v.get("owner")
        decimals = (((v.get("data") or {}).get("parsed") or {}).get("info") or {}).get("decimals")
        if program not in (TOKEN, TOKEN_2022) or not isinstance(decimals, int):
            raise SolanaError("not an SPL token mint")
        return program, decimals

    def sol_balance(self, address: str) -> int:
        return int((self.call("getBalance", [address, {"commitment": "confirmed"}]) or {}).get("value") or 0)

    def token_balance(self, owner: str, mint: str) -> float:
        res = self.call("getTokenAccountsByOwner", [owner, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}]) or {}
        total = 0.0
        for acc in res.get("value") or []:
            amt = ((((acc.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {}).get("tokenAmount") or {}
            total += float(amt.get("uiAmount") or 0.0)
        return total

    def blockhash(self) -> tuple[str, int]:
        v = (self.call("getLatestBlockhash", [{"commitment": "confirmed"}]) or {}).get("value") or {}
        return v["blockhash"], int(v["lastValidBlockHeight"])

    def block_height(self) -> int:
        return int(self.call("getBlockHeight", [{"commitment": "confirmed"}]))

    def send(self, wire: bytes) -> str:
        return str(self.call("sendTransaction", [base64.b64encode(wire).decode(), {"encoding": "base64", "preflightCommitment": "confirmed",
                                                                                  "maxRetries": 5}]))

    def status(self, signature: str) -> dict[str, Any] | None:
        """None = unknown to the network (not landed, or too old for the status cache); else {confirmationStatus, err}."""
        v = (self.call("getSignatureStatuses", [[signature], {"searchTransactionHistory": True}]) or {}).get("value") or [None]
        return v[0]


__all__ = ["Ix", "Rpc", "SolanaError", "ata", "compile_message", "find_program_address", "on_curve", "payout_ixs", "sign"]
