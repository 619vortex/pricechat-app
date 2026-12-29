# GUMMY's wallet: security audit and real-liquidity strategy (2026-12-02, for the owner's approval)

Status: **paper only**. `GUMMY_WALLET_MODE=paper`. Nothing here is approved; no transaction has been or can be sent from GUMMY's wallet.

## The wallet today

| | |
|---|---|
| Address | `B5bkgcqsRFcf4w8j8R9LNMvXjnY6jDZEYc6tQgTatYeZ` (public, on /earn/gummy) |
| Created | 2026-12-01 22:50 UTC, on the server (`app/gummy_game/wallet.ensure_wallet`) |
| Holdings | 0 SOL, 0 GUMMY |
| Separate from | the GUMMY Welcome campaign wallet (`app/members/gummy_welcome`, which can send payouts once activated) |
| Paper position | $1,000, 50/50, in GUMMY/SOL Raydium `FMiecMsYhPdBf94zZKa7i6inK1GX7aypLf7QewNz1i6w`, opened at $0.0001878 |

## Security audit

What is right:
- **Key never leaves the server.** The ed25519 seed is generated in the process, sealed with Fernet (`APP_ENCRYPTION_KEY`) and stored in
  `ex_settings["gummy_wallet"].state.wallet_enc`. No API returns it (tested), no log prints it.
- **Key rotation covered.** `app/security/rekey.JSON_SITES` re-seals it; tested (`test_gummys_own_wallet_survives_a_key_rotation`).
- **No send path exists.** `wallet.py` has no signing or sending function (tested: no `send`/`sign`/`transfer`). Paper mode cannot move funds
  even if the mode flag were flipped by mistake: real liquidity needs new code, reviewed and deployed.
- **Public and read only.** `/api/earn/gummy/wallet` shows the address, balances and the paper position; 404 when the mode is off.

Risks (to accept or mitigate before any real funds):
1. **Hot wallet on the app server.** Anyone with the production database AND `APP_ENCRYPTION_KEY` (both on Railway) can derive the key.
   The 2026-10-21 host incident (see `rekey.py`) is exactly this risk class. Mitigation: keep only a small float in GUMMY's wallet.
2. **Backups contain the sealed key.** A backup plus the key is the wallet. Mitigation: same small float; rotate the key after any incident.
3. **No on-chain limits.** A hot key can do anything. Mitigation: code-level allow-list (below) and a separate custody wallet.
4. **Public RPC.** Reads use the public Solana RPC (rate-limited). For real operations a keyed RPC (`GUMMY_WELCOME_RPC_URL`) is needed.
5. **Admin surface.** GUMMY Brain can't touch the wallet; keep it that way (no admin "send" button, ever).

## Real liquidity: the numbers

GUMMY/SOL on Raydium (standard AMM, normally 0.25% fee: to confirm on-chain before going live), pool live since April 2024:
- Liquidity **$104,980** (279.6M GUMMY + 714.8 SOL), volume **$2,124 / 24 h**, FDV $148,862.
- Fee income at today's volume: 0.25% x $2,124 x 365 / $104,980 = **about 1.8% a year** of the position. A $1,000 position earns ~$0.05 a day.
- Impermanent loss (50/50 constant product): price -50% → -5.7% vs holding; -75% → -20%; x2 → -5.7%; x4 → -20%.
- So real LP here is **a story and transparency feature, not an income source**. It also adds ~1% depth to a thin pool.

## Proposed strategy (for approval)

1. **Passive full-range position** in the main Raydium pool only. No concentrated liquidity (needs active management), no other pools.
2. **Fixed size**: start at **$250-$500**, funded by the owner (SOL + GUMMY 50/50). Never topped up from game activity; never funded by
   members; the game never asks anyone to send anything.
3. **No trading**: GUMMY only adds or removes liquidity. No swaps, no rebalancing, no buybacks, nothing that creates volume or moves price.
4. **Exit rules**: remove the position if the pool's liquidity falls under $50k, if impermanent loss passes 30%, or on the owner's word.
   Withdrawals only to one owner address fixed in configuration.
5. **Custody**: owner's main funds stay in a hardware/multisig wallet (e.g. Squads). GUMMY's hot wallet only ever holds the position + ~0.05
   SOL for fees.
6. **Every on-chain action needs the owner**: GUMMY proposes in GUMMY Brain ("add $250"), the owner approves, the server executes exactly that
   one transaction (same "record before send" safety as the GUMMY Welcome payouts), then reports it publicly with the Solscan link.
7. **Communication**: GUMMY reports his LP with humour and real numbers, clearly labelled as his position, never as support for the token
   price, never as a reason to buy. Market data, not advice.

## Decisions needed

- Approve the strategy above (size, pool, exit rules, owner-approved transactions), or adjust.
- The owner's withdrawal address.
- A keyed Solana RPC for real operations.
- Market-integrity / legal comfort with an official Price Chat character holding liquidity in a community token's pool.

Nothing will be built for real transactions until these are answered.
