"""GUMMY buys and sells, announced in the GUMMY Telegram group (owner, 2026-12-02: "announce any token buys/sells in the gummy chat
too so people see activity").

Where the trades come from: Solana itself (public RPC, or GUMMY_WELCOME_RPC_URL): the newest transactions that touch the GUMMY
mint, read every minute. A transaction is a trade when the wallet that signed and paid for it (the fee payer) gained or lost GUMMY
AND paid or received SOL / wrapped SOL / USDC in the same transaction. A plain transfer between wallets is not announced.
Values: the GUMMY amount from the chain; the dollar value from GUMMY's DEX price (app/earn/gummy_market, DEX Screener); the SOL
amount as the payer's own SOL change, without the network fee and without a new (or closed) GUMMY account's rent.

Settings: GUMMY_TRADES_CHAT (e.g. @thegummyonsolana; empty = off), GUMMY_TRADES_MIN_USD (smaller trades aren't posted).
Never a backlog: the first run only remembers where the chain is. At most MAX_POSTS messages a minute; the rest is one summary.
Never a repeat, never stuck (2026-12-18): the public RPC rate-limits (each getTransaction can spend ~4.5 s in 429 back-offs), so
one run reads transactions for at most FETCH_BUDGET_S, oldest first, and the next run carries on from the last one read; the
cursor is saved BEFORE anything is fed or posted, so a run the scheduler cuts off (55 s) can miss an announcement but never
repeats one, and never re-reads the same transactions forever (job earn.gummy_trades "failing", 2026-12-17)."""

from __future__ import annotations

import html
import logging
import time
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.earn.gummy_market import MINT  # noqa: F401  (GUMMY's; the current character's is characters.current().mint)
from app.gummy_game import characters

log = logging.getLogger(__name__)
KEY = "gummy_trades"
WSOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qNoxqHUSm3ewcPS1d6eRbTZS6g"
MAX_POSTS = 6
# the owners of DEX pool vaults (their GUMMY moving in or out is a swap, whoever paid the fee): Raydium AMM v4's authority
POOL_OWNERS = {"5Q544fKrFoe6tsEbD7S8EmxGTJYAKtTVhAW5Q5pge4j1"}
RENT = 0.00203928  # a token account's rent-exempt minimum, in SOL
MIN_SOL = 0.005  # below this a "trade" is fees and rent, not a swap
FETCH = 25
FETCH_BUDGET_S = 30.0  # of the job's 55 s: the rest is for the price, the game feed and up to MAX_POSTS posts


def _mint() -> str:
    return characters.current().mint


def _bal(rows: list[dict[str, Any]], owner: str, mint: str) -> float:
    return sum(float(((r.get("uiTokenAmount") or {}).get("uiAmount")) or 0) for r in rows or [] if r.get("owner") == owner and r.get("mint") == mint)


def parse(tx: dict[str, Any]) -> dict[str, Any] | None:
    """{side, gummy, sol, usdc, wallet, sig} for a swap: by the fee payer, or through a known pool's vaults (bots and aggregators sign
    for the trader), else None."""
    if not tx or (tx.get("meta") or {}).get("err") is not None:
        return None
    via_pool = _pool_swap(tx)
    if via_pool is not None:
        return via_pool
    meta, msg = tx["meta"], tx["transaction"]["message"]
    keys = [k["pubkey"] if isinstance(k, dict) else k for k in msg["accountKeys"]]
    payer = keys[0]
    pre, post = meta.get("preTokenBalances") or [], meta.get("postTokenBalances") or []
    gummy = _bal(post, payer, _mint()) - _bal(pre, payer, _mint())
    if abs(gummy) < 1e-9:
        return None
    lamports = (meta["postBalances"][0] - meta["preBalances"][0] + int(meta.get("fee") or 0)) / 1e9
    sol = lamports + _bal(post, payer, WSOL) - _bal(pre, payer, WSOL)
    usdc = _bal(post, payer, USDC) - _bal(pre, payer, USDC)
    had = any(r.get("owner") == payer and r.get("mint") == _mint() for r in pre)
    has = any(r.get("owner") == payer and r.get("mint") == _mint() for r in post)
    if has and not had:
        sol += RENT  # a new GUMMY account's rent isn't part of the price
    elif had and not has:
        sol -= RENT  # a closed one's rent came back
    swapped = (abs(sol) >= MIN_SOL or abs(usdc) >= 1) and (gummy > 0) == (sol < 0 or usdc < 0)
    if not swapped:  # transfers, claims, staking: GUMMY moved but nothing was paid for it
        return None
    return {"side": "buy" if gummy > 0 else "sell", "gummy": abs(gummy), "sol": abs(sol) if abs(sol) >= MIN_SOL else None,
            "usdc": abs(usdc) if abs(usdc) >= 1 else None, "wallet": payer, "sig": tx["transaction"]["signatures"][0]}


def _pool_swap(tx: dict[str, Any]) -> dict[str, Any] | None:
    """A swap seen from the pool's side: the pool's vault lost GUMMY (a buy) or gained it (a sell); the trader is the other side of the
    GUMMY movement; the SOL is the pool's own wrapped-SOL change."""
    meta = tx["meta"]
    pre, post = meta.get("preTokenBalances") or [], meta.get("postTokenBalances") or []
    for pool in POOL_OWNERS:
        d = _bal(post, pool, _mint()) - _bal(pre, pool, _mint())
        if abs(d) < 1e-6:
            continue
        sol = _bal(post, pool, WSOL) - _bal(pre, pool, WSOL)
        moves = {o: x for o, x in _owners(pre, post).items() if o != pool}
        if not moves or abs(sol) < MIN_SOL:
            return None  # GUMMY in or out of the pool without SOL the other way: liquidity, not a swap (activity() names it)
        trader = max(moves.items(), key=lambda kv: abs(kv[1]))[0]
        return {"side": "buy" if d < 0 else "sell", "gummy": abs(d), "sol": abs(sol), "usdc": None, "wallet": trader,
                "sig": tx["transaction"]["signatures"][0]}
    return None


def _owners(pre: list[dict[str, Any]], post: list[dict[str, Any]]) -> dict[str, float]:
    """GUMMY change per owner in one transaction."""
    out: dict[str, float] = {}
    for o in {r.get("owner") for r in pre + post if r.get("mint") == _mint() and r.get("owner")}:
        d = _bal(post, o, _mint()) - _bal(pre, o, _mint())
        if abs(d) >= 1e-6:
            out[o] = d
    return out


def activity(tx: dict[str, Any]) -> dict[str, Any] | None:
    """Every other sign of life of the GUMMY token (owner, 2026-12-02: "everything happening on chain ... shown in chat live"): liquidity
    added or removed by the fee payer, a transfer between wallets, or any other GUMMY movement (claims, staking, programs). None when
    nothing moved. Swaps are parse()'s job."""
    if not tx or (tx.get("meta") or {}).get("err") is not None or parse(tx) is not None:
        return None
    meta, msg = tx["meta"], tx["transaction"]["message"]
    keys = [k["pubkey"] if isinstance(k, dict) else k for k in msg["accountKeys"]]
    payer = keys[0]
    pre, post = meta.get("preTokenBalances") or [], meta.get("postTokenBalances") or []
    moves = _owners(pre, post)
    if not moves:
        return None
    sig = tx["transaction"]["signatures"][0]
    mine = moves.get(payer, 0.0)
    sol = (meta["postBalances"][0] - meta["preBalances"][0] + int(meta.get("fee") or 0)) / 1e9 + _bal(post, payer, WSOL) - _bal(pre, payer, WSOL)
    if mine < 0 and sol <= -MIN_SOL - RENT:
        return {"kind": "add_liquidity", "gummy": -mine, "sol": -sol, "wallet": payer, "sig": sig}
    if mine > 0 and sol >= MIN_SOL:
        return {"kind": "remove_liquidity", "gummy": mine, "sol": sol, "wallet": payer, "sig": sig}
    senders = sorted(((o, d) for o, d in moves.items() if d < 0), key=lambda x: x[1])
    takers = sorted(((o, d) for o, d in moves.items() if d > 0), key=lambda x: -x[1])
    if senders and takers:
        return {"kind": "transfer", "gummy": min(-senders[0][1], takers[0][1]), "from": senders[0][0], "to": takers[0][0], "sig": sig}
    o, d = max(moves.items(), key=lambda x: abs(x[1]))
    return {"kind": "received" if d > 0 else "sent", "gummy": abs(d), "wallet": o, "sig": sig}


def _short(w: str) -> str:
    return f'<a href="https://solscan.io/account/{w}">{w[:4]}…{w[-4:]}</a>'


def activity_line(a: dict[str, Any], price: float | None) -> str:
    usd = f" (${a['gummy'] * price:,.2f})" if price else ""
    tx = f' · <a href="https://solscan.io/tx/{html.escape(a["sig"])}">tx</a>'
    if a["kind"] == "add_liquidity":
        return f"💧 Liquidity added: {_num(a['gummy'])} {characters.current().name}{usd} + {a['sol']:.3f} SOL by {_short(a['wallet'])}{tx}"
    if a["kind"] == "remove_liquidity":
        return f"🚰 Liquidity removed: {_num(a['gummy'])} {characters.current().name}{usd} + {a['sol']:.3f} SOL by {_short(a['wallet'])}{tx}"
    if a["kind"] == "transfer":
        return f"🔁 {_num(a['gummy'])} {characters.current().name}{usd} moved {_short(a['from'])} → {_short(a['to'])}{tx}"
    verb = "received" if a["kind"] == "received" else "sent"
    return f"🔄 {_short(a['wallet'])} {verb} {_num(a['gummy'])} {characters.current().name}{usd}{tx}"


def _num(v: float) -> str:
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= div:
            return f"{v / div:.2f}{unit}"
    return f"{v:,.0f}"


def message(t: dict[str, Any], price: float | None, mcap: float | None) -> str:
    usd = t["gummy"] * price if price else None
    buy = t["side"] == "buy"
    c = characters.current()
    candies = c.emoji * max(1, min(20, int((usd or 0) // 25) + 1))
    paid = []
    if t["sol"]:
        paid.append(f"{t['sol']:.3f} SOL")
    if t["usdc"]:
        paid.append(f"{t['usdc']:,.2f} USDC")
    w = t["wallet"]
    from app.earn.gummy_card import WHALE_USD

    whale = buy and usd is not None and usd >= WHALE_USD
    lines = [(f"🐳🐳🐳 <b>{c.name} WHALE BUY</b>" if whale else f"{'🟢' if buy else '🔴'} <b>{c.name} {'BUY' if buy else 'SELL'}</b>"),
             candies if buy else "",
             (f"💵 <b>${usd:,.2f}</b>" if usd is not None else "💵 value n/a") + (f" ({' + '.join(paid)})" if paid else ""),
             f"{c.emoji} {_num(t['gummy'])} {c.name}",
             f"👛 <a href=\"https://solscan.io/account/{w}\">{w[:4]}…{w[-4:]}</a>" + (f" · MC ${_num(mcap)}" if mcap else ""),
             f"<a href=\"https://solscan.io/tx/{html.escape(t['sig'])}\">Transaction</a> · <a href=\"https://dexscreener.com/solana/{c.mint}\">Chart</a>",
             f"<i>{reaction(t)}</i>" if c.swaps_only else ""]
    return "\n".join(x for x in lines if x)


# BAKED's reactions (owner, 2026-12-02: "Funny reactions to every genuine BAKED buy and sell, aggregated when necessary"): about him, never
# about the price, and never about the person who traded
BAKED_BUY = ["BAKED nodded. That's a standing ovation.", "BAKED noticed. He'll clap when his arms wake up.", "BAKED opened one eye. High praise.",
             "BAKED said 'nice' without moving his mouth.", "BAKED put down his biscuit for this. Briefly.", "BAKED's couch squeaked. It's excited. He's fine.",
             "BAKED rated it a solid 'mm'.", "BAKED would dance, but the blanket is warm."]
BAKED_SELL = ["BAKED shrugged. It was a good shrug.", "BAKED said 'ok'. He meant 'ok'.", "BAKED didn't flinch. He can't flinch lying down.",
              "BAKED wished them well and rolled over.", "BAKED says nothing changes on this couch.", "BAKED waved. Mostly with a toe.",
              "BAKED has seen worse. He's seen mornings.", "BAKED offered them a biscuit for the road."]
AGGREGATE_OVER = 3


def genuine(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Without round trips: a wallet that bought AND sold within the same minute is a bot going in circles, not a trade to announce."""
    sides: dict[str, set[str]] = {}
    for t in trades:
        sides.setdefault(t["wallet"], set()).add(t["side"])
    return [t for t in trades if len(sides[t["wallet"]]) == 1]


def reaction(t: dict[str, Any]) -> str:
    lines = BAKED_BUY if t["side"] == "buy" else BAKED_SELL
    return lines[sum(t["sig"].encode()) % len(lines)]


def aggregate(trades: list[dict[str, Any]], price: float | None) -> str:
    """One message for a busy minute."""
    parts = []
    for side, dot, word in (("buy", "🟢", "buy"), ("sell", "🔴", "sell")):
        ts = [t for t in trades if t["side"] == side]
        if ts:
            n = sum(t["gummy"] for t in ts)
            usd = f" (${n * price:,.2f})" if price else ""
            txs = " ".join(f'<a href="https://solscan.io/tx/{html.escape(t["sig"])}">{i}</a>' for i, t in enumerate(ts[:10], 1))
            parts.append(f"{dot} <b>{len(ts)} {word}{'s' if len(ts) != 1 else ''}</b>: {_num(n)} {characters.current().name}{usd} · tx {txs}")
    return f"🛋️ <b>Busy minute on the couch</b>\n" + "\n".join(parts) + "\n<i>BAKED saw all of it. He's pretending he didn't.</i>"


def _game_stage(db: Session) -> int:
    """GUMMY's evolution in the game, so the card shows the same GUMMY (0 before the game has started)."""
    try:
        from app.models.exchange import ExSetting

        row = db.get(ExSetting, characters.current().state_key)
        return int(((row.value or {}).get("game") or {}).get("stage") or 0) if row is not None else 0
    except Exception:  # noqa: BLE001
        return 0


def _state(db: Session) -> tuple[Any, dict[str, Any]]:
    from app.models.exchange import ExSetting

    key = characters.current().trades_key
    row = db.get(ExSetting, key)
    if row is None:
        row = ExSetting(key=key, value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row, dict(row.value or {})


async def run(db: Session, client: Any, settings: Any, rpc: Any = None, market: dict[str, Any] | None = None,
              clock: Any = time.monotonic) -> dict[str, Any]:
    """One pass: new GUMMY transactions since the last one seen -> announcements. Blocking RPC calls run in a thread."""
    import asyncio

    c = characters.current()
    chat = str(characters.setting(settings, "trades_chat", "")).strip()
    if not chat or client is None:
        return {"skipped": "off"}
    from app.gummy_game import service as game

    if not game.controls(db)["trades"]:
        return {"skipped": "switched off in Admin"}
    if c.key != "gummy":
        from app.gummy_game import preflight

        if not preflight.last(db).get("ok"):
            return {"skipped": "launch check not passed"}
    if rpc is None:
        from app.members.gummy_welcome import rpc as make_rpc

        rpc = make_rpc()
    row, st = _state(db)
    sigs = await asyncio.to_thread(rpc.call, "getSignaturesForAddress",
                                   [c.mint, {"limit": FETCH, **({"until": st["last"]} if st.get("last") else {})}])
    sigs = [s for s in sigs or [] if s.get("err") is None]
    if not st.get("last"):  # first run: no backlog, start from now
        if sigs:
            row.value = {"last": sigs[0]["signature"], "posted": 0}
            row.updated_at = utcnow()
            db.commit()
        return {"started": True}
    if not sigs:
        return {"new": 0}
    trades, other, read = [], [], []
    started = clock()
    for s in reversed(sigs):  # oldest first
        if read and clock() - started > FETCH_BUDGET_S:
            break  # the rest (newer) is read by the next run, from the cursor saved below
        read.append(s["signature"])
        tx = await asyncio.to_thread(rpc.call, "getTransaction", [s["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1}])
        t = parse(tx) if tx else None
        if t:
            trades.append(t)
        elif tx and not c.swaps_only:
            a = activity(tx)
            if a:
                other.append(a)
        await asyncio.sleep(0.2)
    # the cursor moves BEFORE anything is fed or posted: a run cut off from here on can't repeat a post or a game feed
    posted_before = int(st.get("posted") or 0)
    row.value = {"last": read[-1], "posted": posted_before, "at": time.time()}
    row.updated_at = utcnow()
    db.commit()
    if c.swaps_only:
        trades = genuine(trades)
    if market is None:
        from app.earn import gummy_market

        market = await gummy_market.market() or {}
    price, mcap = market.get("price_usd"), market.get("market_cap_usd")
    buys = [t["gummy"] * price for t in trades if t["side"] == "buy" and price]
    if buys:  # every purchase feeds the game's GUMMY (owner, 2026-12-02), whatever its size
        try:
            from app.gummy_game import service as gummy_life

            await gummy_life.on_buys(db, client, settings, buys)
        except Exception as exc:  # noqa: BLE001 - the feed never stops for the game
            db.rollback()
            log.warning("GUMMY Life chain feed skipped (%s)", type(exc).__name__)
    floor = float(characters.setting(settings, "trades_min_usd", 0) or 0)
    worth = [t for t in trades if price is None or t["gummy"] * price >= floor]
    posted = 0
    stage = _game_stage(db)
    if c.swaps_only and len(worth) > AGGREGATE_OVER:
        try:
            await client.send_message(chat, aggregate(worth, price), html=True)
            posted += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("%s trades not announced (%s: %s)", c.name, type(exc).__name__, str(exc)[:120])
        worth = []
    for t in worth[:MAX_POSTS]:
        text = message(t, price, mcap)
        try:
            try:  # the card makes it impossible to miss (owner, 2026-12-02); text alone if the picture can't go
                from app.earn.gummy_card import card

                await client.send_photo(chat, card(t["side"], t["gummy"] * price if price else None, t["gummy"], stage, c.key), text, html=True)
            except Exception as exc:  # noqa: BLE001
                log.info("%s trade card not sent (%s): text instead", c.name, type(exc).__name__)
                await client.send_message(chat, text, html=True)
            posted += 1
        except Exception as exc:  # noqa: BLE001 - a refused post never stops the cursor (no repeats)
            log.warning("%s trade not announced (%s: %s)", c.name, type(exc).__name__, str(exc)[:120])
            break
    rest = worth[MAX_POSTS:]
    if rest:
        buys = sum(1 for t in rest if t["side"] == "buy")
        try:
            await client.send_message(chat, f"{c.emoji} …and {len(rest)} more {c.name} trades this minute ({buys} buys, {len(rest) - buys} sells).", html=True)
        except Exception:  # noqa: BLE001
            pass
    if other:  # everything else that moved GUMMY on-chain this minute: ONE compact message (bot dust counted, not listed)
        big = [a for a in other if not price or a["gummy"] * price >= 1]
        lines = [activity_line(a, price) for a in big[:8]]
        rest = len(other) - len(lines)
        more = f"\n…and {rest} small move{'s' if rest != 1 else ''} under $1" if rest else ""
        try:
            if lines:  # only bot dust this minute: not worth a message on its own
                await client.send_message(chat, "⛓️ <b>GUMMY on-chain</b>\n" + "\n".join(lines) + more, html=True)
                posted += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("GUMMY activity not announced (%s)", type(exc).__name__)
    row.value = {"last": read[-1], "posted": posted_before + posted, "at": time.time()}
    row.updated_at = utcnow()
    db.commit()
    return {"new": len(read), "deferred": len(sigs) - len(read), "trades": len(trades), "other": len(other), "posted": posted}
