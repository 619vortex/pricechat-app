"""GUMMY tips real active members with real GUMMY (owner, 2026-12-02: "allow the gummy to even tip real active members with real gummy
tokens in the chat, i send him some gummies, allow it").

The rules, so it stays recognition and never a lottery or a reason to trade:
- Earned, never chance: once a day, with the 21:00/22:00 caretaker leaderboard, GUMMY tips the day's TOP caretakers in board order.
- Real, active members only: a Kiwi Passport linked to that Telegram account, a Solana wallet verified in the Passport (signed message),
  the GUMMY Welcome community-history bar (messages, days, account age; app/members/gummy_welcome.qualifies), no permanent strike, played
  GUMMY on at least `min_days` days, never GUMMY's own account, at most one tip per member every `cooldown_days`.
- Small and capped: `amount` each, at most `per_day` tips, never more than `max_share` of what he holds in a day. He only gives what the
  owner sent him; no balance, no tips. Nobody has to buy anything, and nothing depends on trading.
- Sent from GUMMY's own wallet (app/gummy_game/wallet.py holds the key; the send code is here, wallet.py stays send-free). Each tip is
  recorded before it is sent (no double tips after a crash) and shown in the chat with its Solscan link, inside the leaderboard message.

GUMMY_TIPS_MODE: off | shadow (decided and logged in GUMMY Brain, nothing sent) | live.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow

log = logging.getLogger(__name__)

KEY = "gummy_tips"
DEFAULTS: dict[str, Any] = {"amount": 1000, "per_day": 3, "cooldown_days": 7, "min_days": 2, "max_share": 0.10}
SOL_PER_TIP = 0.0025  # the fee plus the recipient's token account rent, when they've never held GUMMY
HISTORY = 200


def mode(settings: Any = None) -> str:
    from app.gummy_game import characters

    m = str(characters.setting(settings, "tips_mode", "off")).strip().lower()
    if characters.current().key != "gummy":  # no other character has a wallet: rewards are prepared (shadow), never sent
        return "shadow" if m == "shadow" else "off"
    return m if m in ("off", "shadow", "live") else "off"


def _key() -> str:
    from app.gummy_game import characters

    c = characters.current()
    return KEY if c.key == "gummy" else f"{c.key}_tips"


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, _key())
    if row is None:
        row = ExSetting(key=_key(), value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def state(db: Session) -> dict[str, Any]:
    import copy

    return copy.deepcopy(_row(db).value or {})


def config(db: Session) -> dict[str, Any]:
    return {**DEFAULTS, **(state(db).get("config") or {})}


def _save(db: Session, st: dict[str, Any]) -> None:
    row = _row(db)
    row.value, row.updated_at = st, utcnow()
    db.flush()


def update_config(db: Session, values: dict[str, Any]) -> dict[str, Any]:
    """Admin (GUMMY Brain): amount 1-100,000, per_day 0-5, cooldown_days 1-30, min_days 1-14, max_share 0.01-0.25."""
    limits = {"amount": (1, 100_000), "per_day": (0, 5), "cooldown_days": (1, 30), "min_days": (1, 14), "max_share": (0.01, 0.25)}
    st = state(db)
    cfg = dict(st.get("config") or {})
    for k, (lo, hi) in limits.items():
        if k in values and values[k] is not None:
            v = float(values[k])
            if not lo <= v <= hi:
                raise ValueError(f"{k} must be between {lo} and {hi}")
            cfg[k] = v if k == "max_share" else int(v)
    st["config"] = cfg
    _save(db, st)
    db.commit()
    return config(db)


def _recent(st: dict[str, Any], member_id: int, now: datetime, days: int) -> bool:
    for t in st.get("history") or []:
        if t.get("member_id") == member_id and t.get("status") != "failed":
            try:
                if datetime.fromisoformat(t["at"]) >= now - timedelta(days=days):
                    return True
            except (KeyError, ValueError):
                continue
    return False


def pick(db: Session, ps: dict[str, dict[str, Any]], day: int, now: datetime | None = None) -> tuple[list[dict[str, Any]], int]:
    """(who gets a tip today in board order, how many top caretakers missed out only for want of a Passport + verified wallet)."""
    from app.members import gummy_passport, gummy_welcome

    now = now or datetime.now(timezone.utc)
    cfg, st = config(db), state(db)
    wcfg = gummy_welcome.config(db)
    official = gummy_passport.official_ids(db)
    from app.gummy_game import engine

    # fair order (owner, 2026-12-04): engine.standing (points, kinds of care, who got there first), never names or Telegram ids
    ranked = engine.ranked([(engine.standing(p, day), p["name"], uid) for uid, p in ps.items() if p.get("day") == day and p.get("day_points", 0) > 0])
    out: list[dict[str, Any]] = []
    no_wallet = 0
    groups: list[list[tuple[int, Any, str, str]]] = []
    for x in ranked[:10]:
        if groups and groups[-1][0][0] == x[0]:
            groups[-1].append(x)
        else:
            groups.append([x])
    for group in groups:
        if len(out) >= int(cfg["per_day"]):
            break
        ok_here = []
        for _, key, _, uid in group:
            p = ps[uid]
            if len(p.get("days") or []) < int(cfg["min_days"]):
                continue
            member = gummy_welcome.member_of_tg(db, int(uid))
            wallet = gummy_welcome.wallet_of(db, member) if member is not None else None
            if member is None or wallet is None:
                no_wallet += 1
                continue
            if member.id in official or _recent(st, member.id, now, int(cfg["cooldown_days"])):
                continue
            ok, _ = gummy_welcome.qualifies(db, wcfg, int(uid), now)
            if not ok:
                continue
            ok_here.append({"tg": int(uid), "name": p["name"], "member_id": member.id, "to": wallet.address, "points": int(key[0])})
        if len(out) + len(ok_here) > int(cfg["per_day"]):
            break  # a complete tie across the last places: nobody in it is tipped, so no tie is ever broken by chance, name or id
        out += ok_here
    return out, no_wallet


def _send(db: Session, client: Any, to: str, units: int) -> str:
    """Sign and send one GUMMY transfer from GUMMY's own wallet. Returns the signature."""
    from app.gummy_game import wallet as gw
    from app.members.gummy_welcome import MINT
    from app.members.solana_tx import compile_message, payout_ixs, sign
    from app.security.secrets import unprotect

    ws = gw.state(db)
    seed = unprotect(base64.b64decode(ws["wallet_enc"]))
    me = ws["address"]
    program, decimals = client.mint_info(MINT)
    bh, _ = client.blockhash()
    wire, sig = sign(compile_message(me, payout_ixs(me, to, MINT, program, decimals, units), bh), seed)
    client.send(wire)
    return sig


def _balances(client: Any, address: str) -> tuple[float, float]:
    from app.members.gummy_welcome import MINT

    return client.token_balance(address, MINT), client.sol_balance(address) / 1e9


async def run(db: Session, settings: Any, ps: dict[str, dict[str, Any]], day: int, client: Any = None) -> str | None:
    """Once a day with the leaderboard: decide, record, send. Returns the chat line (or None). Never raises."""
    m = mode(settings)
    if m == "off":
        return None
    try:
        st = state(db)
        if st.get("day") == day:
            return None
        chosen, no_wallet = pick(db, ps, day)
        cfg = config(db)
        st["day"] = day
        st.setdefault("history", [])
        if not chosen:
            _save(db, st)
            db.commit()
            return _invite(no_wallet)
        from app.gummy_game import wallet as gw

        address = gw.state(db).get("address")
        if m == "live":
            if not address:
                _save(db, st)
                db.commit()
                return None
            if client is None:
                from app.members.gummy_welcome import rpc

                client = rpc()
            gummy, sol = await asyncio.to_thread(_balances, client, address)
            from app.gummy_game import goals

            budget = max(0.0, gummy - goals.liability(db)) * float(cfg["max_share"])  # what daily goals already promised isn't his to tip
            n = min(len(chosen), int(budget // int(cfg["amount"])), int(sol // SOL_PER_TIP))
            if n <= 0:
                st["skipped"] = {"day": day, "why": f"not enough in his wallet ({gummy:,.0f} GUMMY, {sol:.4f} SOL)"}
                _save(db, st)
                db.commit()
                return None
            chosen = chosen[:n]
            from app.members.gummy_welcome import MINT

            _, decimals = await asyncio.to_thread(client.mint_info, MINT)
        now = datetime.now(timezone.utc).isoformat()
        entries = [{**c, "amount": int(cfg["amount"]), "at": now, "day": day, "status": "pending" if m == "live" else "shadow", "sig": None}
                   for c in chosen]
        st["history"] = (st["history"] + entries)[-HISTORY:]
        _save(db, st)
        db.commit()  # recorded BEFORE anything is sent: a crash never tips twice
        if m == "shadow":
            log.info("GUMMY tips (shadow): %s", ", ".join(f"{e['name']} {e['amount']}" for e in entries))
            return None
        sent = []
        for e in entries:
            try:
                e["sig"] = await asyncio.to_thread(_send, db, client, e["to"], int(round(e["amount"] * 10**decimals)))
                e["status"] = "sent"
                sent.append(e)
            except Exception as exc:  # noqa: BLE001
                e["status"], e["error"] = "failed", type(exc).__name__
                log.warning("GUMMY tip to member %s failed (%s)", e["member_id"], type(exc).__name__)
        st2 = state(db)
        by = {(h["member_id"], h["at"]): h for h in entries}
        st2["history"] = [by.get((h.get("member_id"), h.get("at")), h) for h in st2.get("history") or []]
        _save(db, st2)
        db.commit()
        if not sent:
            return None
        from html import escape

        parts = [f'{escape(e["name"])} {e["amount"]:,} GUMMY (<a href="https://solscan.io/tx/{e["sig"]}">tx</a>)' for e in sent]
        return "\n".join(x for x in ("🍬 <b>GUMMY's tips tonight:</b> " + ", ".join(parts), _invite(no_wallet)) if x)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.warning("GUMMY tips skipped (%s)", type(exc).__name__)
        return None


def _invite(no_wallet: int) -> str | None:
    if not no_wallet:
        return None
    return "💡 Top caretakers with a Kiwi Passport and a verified wallet get GUMMY's tips."


def view(db: Session, settings: Any = None) -> dict[str, Any]:
    """GUMMY Brain: mode, rules, the last tips (wallet addresses shortened)."""
    st = state(db)
    hist = []
    for h in reversed(st.get("history") or []):
        hist.append({k: h.get(k) for k in ("name", "amount", "at", "status", "sig", "points", "error")}
                    | {"to": (h.get("to") or "")[:4] + "…" + (h.get("to") or "")[-4:]})
    return {"mode": mode(settings), "config": config(db), "history": hist[:30], "skipped": st.get("skipped")}
