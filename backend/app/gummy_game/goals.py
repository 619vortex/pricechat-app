"""Daily care goals and their reward: 1 GUMMY (or 1 BAKED) a day (owner, 2026-12-02). GUMMY_GOALS_MODE / BAKED_GOALS_MODE:
off | prepare (goals and progress; claims shown as not open) | live (claims open WHILE the reward treasury is funded and verified).

- 3 or 4 care goals per player per day (07:00 to 07:00 Dubai), rotating through feeding, healing, education, exercise, hygiene and affection.
  Fixed by player and day: nothing random is won, nothing is bought, nothing depends on trading, a missed day costs nothing.
- Progress is private: t.me/<bot>?start=gggoals opens the player's own panel (they press Start themselves) with the care buttons and CLAIM.
- Playing needs nothing. Claiming needs a Kiwi Passport linked to that Telegram account. A claim is a ledger row (gg_rewards), credited to
  the Passport's reward balance; unique per Passport and per Telegram account and day (database indexes).
- Withdrawals: the whole balance from `min_withdraw`, to the wallet verified on the Passport, sent once a day in batches (one transaction
  for up to five people). Needs a few days of play and no permanent strike. The network rent for a first token account is paid once per member.
- Treasury: GUMMY's own wallet for GUMMY; a separate wallet for BAKED (made here, funded separately). Claims open only while its real on-chain
  balance (read within the last 30 minutes) covers every token already promised plus the next claim, and there is SOL for fees."""

from __future__ import annotations

import asyncio
import base64
import logging
import math
import random
import struct
import time
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters, engine

log = logging.getLogger(__name__)
AREAS = ("feed", "heal", "educate", "exercise", "wash", "cuddle")
RESET_UTC_HOUR = 3  # 07:00 Dubai
AMOUNT = 1
DEFAULTS: dict[str, Any] = {"per_day": 200, "min_withdraw": 10, "min_play_days": 3, "min_sol": 0.02, "new_accounts_per_day": 5, "batches_per_day": 5}
BATCH = 5
CHECK_TTL, FRESH = 600, 1800
PAY_HOUR_UTC = 8  # 12:00 Dubai


def mode(settings: Any = None) -> str:
    m = str(characters.setting(settings, "goals_mode", "off"))
    return m if m in ("off", "prepare", "live") else "off"


def day_of(now: float) -> int:
    return math.floor((now - RESET_UTC_HOUR * 3600) / 86400)


# --- the goals -----------------------------------------------------------------------------------------------------------------------------


def make(uid: str, day: int, areas: tuple[str, ...]) -> dict[str, int]:
    """{action: how many times}. Deterministic; every area comes round within two or three days."""
    order = list(areas)
    random.Random(f"{characters.current().key}:{uid}").shuffle(order)
    n = min(3 + (day + int(uid)) % 2, len(order))
    picked = [order[(day * 3 + i) % len(order)] for i in range(n)]
    rnd = random.Random(f"{characters.current().key}:{uid}:{day}")
    return {a: 2 if a in ("feed", "cuddle", "educate") and rnd.random() < 0.5 else 1 for a in picked}


SIMPLE_AREAS = ("feed", "slap", "wash", "cuddle")  # simple mode: Feed, Play, Wash and Hug only
PLAY_KINDS = ("slap", "educate", "exercise")  # every choice in simple mode's Play menu counts as Play
ICONS = {"feed": "🍽", "slap": "🎾", "wash": "🧼", "cuddle": "🫂", "heal": "💊", "educate": "🧩", "exercise": "🕺"}


def make_simple(uid: str, day: int) -> dict[str, int]:
    """Simple mode (decision 2, owner 2026-12-17): 3 or 4 taps a day, one each of Feed, Play, Wash and Hug, fixed by player and day."""
    order = list(SIMPLE_AREAS)
    random.Random(f"{characters.current().key}:{uid}").shuffle(order)
    n = 3 + (day + int(uid)) % 2
    return {a: 1 for a in [order[(day * 3 + i) % len(order)] for i in range(n)]}


def areas_of(game: dict[str, Any]) -> tuple[str, ...]:
    from app.gummy_game import pet

    return AREAS if pet.on(game) else tuple(a for a in AREAS if a not in ("wash", "cuddle"))


def ensure(game: dict[str, Any], p: dict[str, Any], uid: str, now: float) -> dict[str, Any]:
    d = day_of(now)
    g = p.get("goals")
    if not g or g.get("day") != d:  # today's goals, once made, are honoured whatever the mode
        need = make_simple(uid, d) if game.get("simple") else make(uid, d, areas_of(game))
        g = p["goals"] = {"day": d, "need": need, "done": {}, "complete": False}
    return g


def tally(g: dict[str, Any]) -> tuple[int, int]:
    return sum(1 for a, n in g["need"].items() if g["done"].get(a, 0) >= n), len(g["need"])


def after_act(db: Session, game: dict[str, Any], p: dict[str, Any], uid: str, name: str, action: str, now: float) -> list[str]:
    """After a tap that counted. Returns toast lines."""
    g = ensure(game, p, uid, now)
    if game.get("simple") and action in PLAY_KINDS and "slap" in g["need"] and (action not in g["need"] or g["done"].get(action, 0) >= g["need"][action]):
        action = "slap"  # a puzzle or a dance-off is Play too
    if action not in g["need"] or g["done"].get(action, 0) >= g["need"][action]:
        return []
    g["done"][action] = g["done"].get(action, 0) + 1
    done, total = tally(g)
    if done < total:
        return [f"🎯 {done}/{total} of your goals."]
    if g["complete"]:
        return []
    g["complete"] = True
    from app.members.gummy_welcome import member_of_tg

    m = member_of_tg(db, int(uid))
    _record(db, "complete", m.id if m else None, int(uid), str(g["day"]), 0, status="done", details={"member": m is not None})
    return ["🎯 All your goals are done!" + (" Tap 🎯 to claim." if mode() == "live" else "")]


def _record(db: Session, kind: str, member_id: int | None, tg: int, ref: str, amount: int, status: str, details: dict[str, Any] | None = None) -> bool:
    from app.models.gummy_life import GgReward

    try:
        with db.begin_nested():
            db.add(GgReward(character=characters.current().key, kind=kind, member_id=member_id, tg_user_id=tg, ref=ref, amount=amount, status=status,
                            details=details or {}))
    except IntegrityError:
        return False
    return True


# --- the treasury --------------------------------------------------------------------------------------------------------------------------------


def _row(db: Session) -> Any:
    from app.models.exchange import ExSetting

    key = f"{characters.current().key}_rewards"
    row = db.get(ExSetting, key)
    if row is None:
        row = ExSetting(key=key, value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def state(db: Session) -> dict[str, Any]:
    import copy

    return copy.deepcopy(_row(db).value or {})


def _save(db: Session, st: dict[str, Any]) -> None:
    row = _row(db)
    row.value, row.updated_at = st, utcnow()
    db.flush()


def config(db: Session) -> dict[str, Any]:
    return {**DEFAULTS, **(state(db).get("config") or {})}


def address(db: Session) -> str | None:
    if characters.current().key == "gummy":
        from app.gummy_game import wallet

        return wallet.state(db).get("address")
    return (state(db).get("wallet") or {}).get("address")


def ensure_treasury(db: Session) -> str | None:
    """GUMMY pays from his own wallet. Anyone else gets a separate reward wallet (key made here, stored encrypted, never shown)."""
    a = address(db)
    if a or characters.current().key == "gummy":
        return a
    from app.members.solana_tx import address_of, new_seed
    from app.security.secrets import protect

    st = state(db)
    seed = new_seed()
    st["wallet"] = {"address": address_of(seed), "wallet_enc": base64.b64encode(protect(seed)).decode(), "created_at": utcnow().isoformat()}
    _save(db, st)
    db.commit()
    log.warning("%s's reward wallet created: %s", characters.current().name, st["wallet"]["address"])
    return st["wallet"]["address"]


def _seed(db: Session) -> bytes:
    from app.security.secrets import unprotect

    if characters.current().key == "gummy":
        from app.gummy_game import wallet

        enc = wallet.state(db)["wallet_enc"]
    else:
        enc = state(db)["wallet"]["wallet_enc"]
    return unprotect(base64.b64decode(enc))


def _sum(db: Session, *where: Any) -> int:
    from app.models.gummy_life import GgReward

    return int(db.scalar(select(func.coalesce(func.sum(GgReward.amount), 0)).where(GgReward.character == characters.current().key, *where)) or 0)


def balance(db: Session, member_id: int) -> int:
    """The member's reward balance (claims minus withdrawals asked for or paid)."""
    from app.models.gummy_life import GgReward

    return _sum(db, GgReward.member_id == member_id, GgReward.status != "cancelled")


def liability(db: Session) -> int:
    """Tokens promised and not yet confirmed paid."""
    from app.models.gummy_life import GgReward

    return _sum(db, GgReward.kind == "claim") + _sum(db, GgReward.kind == "withdraw", GgReward.status == "paid")


def treasury(db: Session, now: float, settings: Any = None) -> dict[str, Any]:
    """Whether a claim can be honoured right now, and why not."""
    from app.models.gummy_life import GgReward

    st, cfg = state(db), config(db)
    t = st.get("treasury") or {}
    owed = liability(db)
    today = int(db.scalar(select(func.count()).select_from(GgReward).where(GgReward.character == characters.current().key, GgReward.kind == "claim",
                                                                         GgReward.ref == str(day_of(now)))) or 0)
    why = None
    if mode(settings) != "live":
        why = "Claims aren't open yet."
    elif not address(db):
        why = "The reward treasury isn't set up yet."
    elif not t.get("at") or now - float(t["at"]) > FRESH:
        why = "The reward treasury is being checked. Try again in a few minutes."
    elif float(t.get("tokens") or 0) < owed + AMOUNT:
        why = "The reward treasury isn't funded yet."
    elif float(t.get("sol") or 0) < float(cfg["min_sol"]):
        why = "The reward treasury needs a little SOL for network fees."
    elif today >= int(cfg["per_day"]):
        why = "Today's rewards are all claimed. New goals at 07:00 Dubai."
    return {"open": why is None, "why": why, "address": address(db), "tokens": t.get("tokens"), "sol": t.get("sol"), "checked_at": t.get("at"), "owed": owed,
            "claimed_today": today, "per_day": int(cfg["per_day"]), "error": t.get("error")}


# --- claiming and withdrawing ---------------------------------------------------------------------------------------------------------------------


def _member_problem(db: Session, m: Any) -> str | None:
    from app.members.gummy_passport import is_official

    if m.status != "active" or m.xp_suspended or is_official(db, m):
        return "This Passport can't claim rewards."
    return None


def claim(db: Session, settings: Any, p: dict[str, Any], uid: str, now: float) -> tuple[bool, str]:
    from app.members.gummy_welcome import member_of_tg

    g = p.get("goals") or {}
    if g.get("day") != day_of(now) or not g.get("complete"):
        return False, "Finish today's goals first."
    m = member_of_tg(db, int(uid))
    if m is None:
        return False, "You need a free Price Chat Passport linked to this Telegram account to claim."
    why = _member_problem(db, m)
    if why:
        return False, why
    t = treasury(db, now, settings)
    if not t["open"]:
        return False, t["why"]
    if not _record(db, "claim", m.id, int(uid), str(g["day"]), AMOUNT, status="credited"):
        return False, "You've claimed today's reward already. New goals at 07:00 Dubai."
    db.commit()
    return True, congrats(p)


def congrats(p: dict[str, Any]) -> str:
    """From the bear, to this person, about what they do most."""
    from app.gummy_game import pet_words as W

    who = characters.current()
    counts = {a: n for a, n in (p.get("counts") or {}).items() if a in W.THINKS[who.key]}
    top = max(counts, key=lambda a: counts[a]) if counts else "feed"
    lines = W.CONGRATS[who.key][top]
    name = str(p.get("name") or "friend").replace("🥝", "").strip()[:20] or "friend"
    return lines[int(p.get("points") or 0) % len(lines)].format(name=name) + f" +{AMOUNT} {who.name}."


def request_withdraw(db: Session, settings: Any, m: Any, now: float | None = None) -> tuple[bool, str]:
    """The whole balance, to the wallet verified on the Passport, in the next daily batch."""
    from app.members.gummy_welcome import _strikes, telegram_of, wallet_of
    from app.models.gummy_life import GgReward

    who, cfg = characters.current(), config(db)
    if mode(settings) != "live":
        return False, "Withdrawals aren't open yet."
    why = _member_problem(db, m)
    if why:
        return False, why
    tg = telegram_of(db, m)
    if tg is None:
        return False, "Link your Telegram on your Passport first."
    if _strikes(db, int(tg.platform_user_id))[1]:
        return False, "This Telegram account broke the group rules."
    w = wallet_of(db, m)
    if w is None:
        return False, "Verify your Solana wallet on pricechat.live/earn first (you sign a message, nothing moves)."
    P = characters.player_model()
    r = db.scalar(select(P).where(P.tg_user_id == int(tg.platform_user_id)))
    if len(((r.data or {}).get("days") or []) if r else []) < int(cfg["min_play_days"]):
        return False, f"Look after {who.name} on {cfg['min_play_days']} different days first."
    if db.scalar(select(GgReward.id).where(GgReward.character == who.key, GgReward.kind == "withdraw", GgReward.member_id == m.id,
                                           GgReward.status.in_(("requested", "sent")))):
        return False, "Your withdrawal is already in the next batch."
    b = balance(db, m.id)
    if b < int(cfg["min_withdraw"]):
        return False, f"Withdrawals start at {cfg['min_withdraw']} {who.name}; you have {b}. It keeps the network fees small."
    # one open withdrawal per member, whatever two taps at once do: the ref is fixed until this one is paid
    n = int(db.scalar(select(func.count()).select_from(GgReward).where(GgReward.character == who.key, GgReward.kind == "withdraw",
                                                                     GgReward.member_id == m.id)) or 0)
    if not _record(db, "withdraw", m.id, int(tg.platform_user_id), f"w{n}", -b, status="requested", details={"to": w.address, "id": uuid.uuid4().hex[:12]}):
        return False, "Your withdrawal is already in the next batch."
    db.commit()
    return True, f"{b} {who.name} go to your verified wallet in the next daily batch (12:00 Dubai)."


def batch_ixs(me: str, recipients: list[tuple[str, int]], mint: str, program: str, decimals: int) -> list[Any]:
    """One transaction for several people: a token account for whoever has none yet, and the transfer, each."""
    from app.members.solana_tx import ATA_PROGRAM, COMPUTE_BUDGET, PRIORITY_MICRO_LAMPORTS, SYSTEM, Ix, ata

    src = ata(me, mint, program)
    out = [Ix(COMPUTE_BUDGET, [], bytes([2]) + struct.pack("<I", 20_000 + 50_000 * len(recipients))),
           Ix(COMPUTE_BUDGET, [], bytes([3]) + struct.pack("<Q", PRIORITY_MICRO_LAMPORTS))]
    for to, units in recipients:
        dst = ata(to, mint, program)
        out.append(Ix(ATA_PROGRAM, [(me, True, True), (dst, False, True), (to, False, False), (mint, False, False), (SYSTEM, False, False),
                                    (program, False, False)], bytes([1])))
        out.append(Ix(program, [(src, False, True), (mint, False, False), (dst, False, True), (me, True, False)],
                      bytes([12]) + struct.pack("<QB", units, decimals)))
    return out


def _has_account(client: Any, owner: str, mint: str, program: str) -> bool:
    from app.members.solana_tx import ata

    v = (client.call("getAccountInfo", [ata(owner, mint, program), {"encoding": "base64"}]) or {}).get("value")
    return v is not None


def pay(db: Session, settings: Any, client: Any, now: float) -> dict[str, Any]:
    """Confirm what was sent; once a day send what was asked for. Blocking (Solana RPC): run in a thread."""
    from app.members.solana_tx import ATA_RENT_LAMPORTS, compile_message, sign
    from app.models.gummy_life import GgReward

    who, cfg = characters.current(), config(db)
    out = {"paid": 0, "sent": 0, "retry": 0}
    if mode(settings) != "live":
        return out
    W = (GgReward.character == who.key, GgReward.kind == "withdraw")
    height = None
    for r in db.scalars(select(GgReward).where(*W, GgReward.status == "sent")).all():
        st = client.status(r.sig)
        if st and st.get("err") is None:
            if st.get("confirmationStatus") in ("confirmed", "finalized"):
                r.status = "paid"
                out["paid"] += 1
        elif st:  # failed on chain: nothing moved; alone next time, in case somebody else's wallet broke the batch
            r.status, r.details = "requested", {**(r.details or {}), "alone": True, "err": str(st["err"])[:120]}
            out["retry"] += 1
        else:
            height = height if height is not None else client.block_height()
            if height > int((r.details or {}).get("lvbh") or 0):  # expired and never landed: safe to send again
                r.status = "requested"
                out["retry"] += 1
    db.commit()
    today = day_of(now)
    st0 = state(db)
    if time.gmtime(now).tm_hour != PAY_HOUR_UTC or st0.get("paid_day") == today:
        return out
    todo = db.scalars(select(GgReward).where(*W, GgReward.status == "requested").order_by(GgReward.id)).all()
    st0["paid_day"] = today
    _save(db, st0)
    db.commit()
    if not todo:
        return out
    me, seed = address(db), _seed(db)
    program, decimals = client.mint_info(who.mint)
    have, sol = client.token_balance(me, who.mint), client.sol_balance(me) / 1e9
    batch: list[Any] = []
    batches: list[list[Any]] = []
    new = 0
    for r in todo:
        to = str((r.details or {}).get("to"))
        if not _has_account(client, to, who.mint, program):
            rented = db.scalar(select(GgReward.id).where(*W, GgReward.member_id == r.member_id, GgReward.id != r.id, GgReward.status == "paid"))
            if rented:  # we paid for this account once and it was closed: the member reopens it themselves
                r.details = {**(r.details or {}), "waiting": f"Open a {who.name} token account in your wallet."}
                continue
            if new >= int(cfg["new_accounts_per_day"]) or sol - ATA_RENT_LAMPORTS / 1e9 < float(cfg["min_sol"]) / 2:
                continue  # tomorrow
            new += 1
            sol -= ATA_RENT_LAMPORTS / 1e9
        if have < -r.amount:
            break
        have += r.amount
        if (r.details or {}).get("alone"):
            batches.append([r])
        else:
            batch.append(r)
            if len(batch) == BATCH:
                batches.append(batch)
                batch = []
    if batch:
        batches.append(batch)
    for b in batches[: int(cfg["batches_per_day"])]:
        bh, lvbh = client.blockhash()
        wire, sig = sign(compile_message(me, batch_ixs(me, [(str(r.details["to"]), -r.amount * 10**decimals) for r in b], who.mint, program, decimals), bh), seed)
        for r in b:  # recorded BEFORE sending: a crash is confirmed or retried, never paid twice
            r.status, r.sig, r.details = "sent", sig, {**(r.details or {}), "lvbh": lvbh, "waiting": None}
        db.commit()
        try:
            client.send(wire)
            out["sent"] += len(b)
        except Exception as exc:  # noqa: BLE001 - the next pass finds out whether it landed
            log.warning("%s reward batch send error (%s)", who.name, type(exc).__name__)
    db.commit()
    return out


async def tick(db: Session, settings: Any, now: float, client: Any = None) -> dict[str, Any]:
    """From the game's minute job: the treasury's real balance every 10 minutes, then payouts."""
    if mode(settings) == "off":
        return {}
    me = ensure_treasury(db)
    st = state(db)
    if not me or now - float((st.get("treasury") or {}).get("tried") or 0) < CHECK_TTL:
        return {}
    if client is None:
        from app.members.gummy_welcome import rpc

        client = rpc()
    mint = characters.current().mint

    def read() -> tuple[float, float]:
        return float(client.token_balance(me, mint)), client.sol_balance(me) / 1e9

    try:
        tokens, sol = await asyncio.to_thread(read)
        st["treasury"] = {"tokens": tokens, "sol": sol, "at": now, "tried": now, "error": None}
    except Exception as exc:  # noqa: BLE001 - an old reading goes stale by itself and closes claims
        st["treasury"] = {**(st.get("treasury") or {}), "tried": now, "error": type(exc).__name__}
    _save(db, st)
    db.commit()
    if mode(settings) != "live":
        return {}
    out = await asyncio.to_thread(pay, db, settings, client, now)
    if out["sent"] or out["paid"]:
        log.warning("%s reward payouts: %s", characters.current().name, out)
    return out


# --- what people see -----------------------------------------------------------------------------------------------------------------------------


def start_word() -> str:
    return "gggoals" if characters.current().key == "gummy" else "bkgoals"


def open_url(db: Session) -> str:
    from app.telegram.ingestion import get_bot_state

    return f"https://t.me/{get_bot_state(db).bot_username or 'cryptopricechatbot'}?start={start_word()}"


def panel(db: Session, settings: Any, game: dict[str, Any], p: dict[str, Any], uid: str, now: float) -> tuple[str, list[list[dict[str, str]]]]:
    """The player's private panel: today's goals, their progress, CLAIM, their balance."""
    from app.members import gummy_passport, gummy_welcome
    from app.models.gummy_life import GgReward

    who = characters.current()
    g = ensure(game, p, uid, now)
    done, total = tally(g)
    acts = engine.RULES["actions"]
    lines = [f"🎯 <b>Your {who.name} goals today</b> · {done}/{total}", ""]
    for a, n in g["need"].items():
        have = min(n, g["done"].get(a, 0))
        lines.append(f"{'✅' if have >= n else '⬜'} {'▰' * have}{'▱' * (n - have)} {acts[a]['emoji']} {acts[a]['label']} {who.name} {have}/{n}")
    left = math.ceil(((g["day"] + 1) * 86400 + RESET_UTC_HOUR * 3600 - now) / 3600)
    lines += ["", f"New goals at 07:00 Dubai (in {left} h). Missing a day costs nothing.", "", *reward_lines(db, settings, p, uid, now)]
    m = gummy_welcome.member_of_tg(db, int(uid))
    rows: list[list[dict[str, str]]] = []
    todo = [a for a, n in g["need"].items() if g["done"].get(a, 0) < n]
    row = [{"text": f"⏳ {math.ceil(w / 60)}m {acts[a]['label']}" if (w := engine.waiting(p, a, now)) else f"{acts[a]['emoji']} {acts[a]['label']}", "callback_data": who.prefix + a} for a in todo]
    rows += [row[:2], row[2:]]
    claimed = bool(db.scalar(select(GgReward.id).where(GgReward.character == who.key, GgReward.kind == "claim", GgReward.tg_user_id == int(uid),
                                                     GgReward.ref == str(g["day"]))))
    if mode(settings) != "live":  # rewards off: the panel says nothing about claiming
        if g["complete"]:
            lines.append("🎉 All done! See you tomorrow.")
    elif claimed:
        lines.append(f"🎁 Claimed today: +{AMOUNT} {who.name}. See you tomorrow.")
    elif g["complete"] and m is None:
        lines.append(f"🎉 All done! A free Price Chat Passport is all you need to claim {AMOUNT} {who.name}.")
    elif g["complete"]:
        t = treasury(db, now, settings)
        lines.append(f"🎉 All done! Your {AMOUNT} {who.name} is ready." if t["open"] else f"🎉 All done! {t['why']}")
        if t["open"]:
            rows.append([{"text": f"🎁 CLAIM {AMOUNT} {who.name}", "callback_data": who.prefix + "claim", "style": "success"}])
    if m is None:
        b = gummy_passport.kiwi_button(db, settings, int(uid)) or {"text": "🪪 Get a free Price Chat Passport", "url": f"{gummy_passport.SITE}/join?via=telegram&src=goals"}
        rows.append([b])
    else:
        bal = balance(db, m.id)
        if bal or mode(settings) == "live":
            lines.append(f"Passport balance: <b>{bal} {who.name}</b> (withdraw from {config(db)['min_withdraw']})")
        if mode(settings) == "live" and bal >= int(config(db)["min_withdraw"]):
            rows.append([{"text": f"💸 Withdraw {bal} {who.name}", "callback_data": who.prefix + "withdraw"}])
    rows.append([{"text": "☰ Menu", "callback_data": who.prefix + "menu"}])
    return "\n".join(lines), [r for r in rows if r]


def reward_lines(db: Session, settings: Any, p: dict[str, Any], uid: str, now: float) -> list[str]:
    """Who can get today's reward, as a list to tick off. Only what claim() and request_withdraw() check."""
    from app.members import gummy_welcome

    who, cfg = characters.current(), config(db)
    if mode(settings) != "live":
        return []
    m, t = gummy_welcome.member_of_tg(db, int(uid)), treasury(db, now, settings)
    g = p.get("goals") or {}
    done = g.get("day") == day_of(now) and bool(g.get("complete"))

    def tick(ok: bool, text: str) -> str:
        return f"{'✅' if ok else '⬜'} {text}"

    return [f"🎁 <b>Reward: {AMOUNT} {who.name} a day</b>", tick(done, "All of today's goals done"),
            tick(m is not None and _member_problem(db, m) is None, "A free Price Chat Passport linked to this Telegram account"),
            tick(bool(t["open"]), "Claims open now" + ("" if t["open"] else f": {t['why']}")),
            f"Withdraw from {cfg['min_withdraw']}, after playing on {cfg['min_play_days']} days, to the Solana wallet on your Passport.",
            "Nothing to buy. Being away costs nothing."]


def simple_panel(db: Session, settings: Any, game: dict[str, Any], p: dict[str, Any], uid: str, now: float) -> tuple[str, list[list[dict[str, str]]]]:
    """Simple mode's 🎁 Today's gift (in the ☰ menu): one line of progress, the taps as icons, one line about the reward, and the same CLAIM,
    Withdraw and Passport buttons as the full panel. Every check (claim, treasury, Passport, withdrawals) is the same."""
    from app.members import gummy_passport, gummy_welcome
    from app.models.gummy_life import GgReward

    who = characters.current()
    g = ensure(game, p, uid, now)
    total = sum(int(n) for n in g["need"].values())
    have = sum(min(int(n), int(g["done"].get(a, 0))) for a, n in g["need"].items())
    left = total - have
    lines = [f"🎁 <b>Today's gift</b>: look after {who.name} {total} times" + (f" ({left} to go)" if left else " ✓"), ""]
    icons = []
    for a, n in g["need"].items():
        for i in range(int(n)):
            icons.append(ICONS.get(a, "•") + ("✓" if int(g["done"].get(a, 0)) > i else ""))
    lines += ["  ".join(icons), ""]
    m = gummy_welcome.member_of_tg(db, int(uid))
    rows: list[list[dict[str, str]]] = []
    claimed = bool(db.scalar(select(GgReward.id).where(GgReward.character == who.key, GgReward.kind == "claim", GgReward.tg_user_id == int(uid),
                                                     GgReward.ref == str(g["day"]))))
    if mode(settings) != "live":
        lines.append("🎉 All done! See you tomorrow." if g["complete"] else "Look after him with the buttons under his picture.")
    elif claimed:
        lines.append(f"✅ Claimed today: +{AMOUNT} {who.name}. See you tomorrow!")
    elif g["complete"] and m is None:
        lines.append(f"🎉 All done! A free Price Chat Passport is all you need to claim {AMOUNT} {who.name}.")
    elif g["complete"]:
        t = treasury(db, now, settings)
        lines.append(f"🎉 All done! Your {AMOUNT} {who.name} is ready." if t["open"] else f"🎉 All done! {t['why']}")
        if t["open"]:
            rows.append([{"text": f"🎁 CLAIM {AMOUNT} {who.name}", "callback_data": who.prefix + "claim", "style": "success"}])
    else:
        lines.append(f"Finish to unlock {AMOUNT} {who.name}." + (" Claiming needs a free Price Chat Passport." if m is None else ""))
    if m is None:
        b = gummy_passport.kiwi_button(db, settings, int(uid)) or {"text": "🪪 Get a free Price Chat Passport", "url": f"{gummy_passport.SITE}/join?via=telegram&src=goals"}
        rows.append([b])
    elif mode(settings) == "live":
        bal = balance(db, m.id)
        if bal >= int(config(db)["min_withdraw"]):
            rows.append([{"text": f"💸 Withdraw {bal} {who.name}", "callback_data": who.prefix + "withdraw"}])
    return "\n".join(lines), rows


async def open_panel(db: Session, client: Any, settings: Any, chat_id: int, uid: int) -> None:
    """/start gggoals: the player asked for it."""
    from app.gummy_game import service

    if mode(settings) == "off" or service.mode(settings) == "off":
        return
    from app.gummy_game import simple

    if simple.mode(settings) == "live":  # simple mode: the ☰ menu's home (its 🎁 Today's gift page has the goals)
        from app.gummy_game import menu

        await menu.open_menu(db, client, settings, chat_id, uid)
        return
    _, v, _ = service.load(db)
    ps, rows = service.players(db)
    p = ps.setdefault(str(uid), engine.new_player(""))
    text, btns = panel(db, settings, v["game"], p, str(uid), time.time())
    if str(uid) in rows:
        service._store_players(db, ps, rows, {str(uid)})
        db.commit()
    await client.send_message(chat_id, text, btns or None, html=True)


def member_view(db: Session, settings: Any, member: Any) -> dict[str, Any] | None:
    """For the Passport page."""
    from app.models.gummy_life import GgReward

    if mode(settings) == "off":
        return None
    who = characters.current().key
    open_w = db.scalar(select(GgReward).where(GgReward.character == who, GgReward.kind == "withdraw", GgReward.member_id == member.id,
                                              GgReward.status.in_(("requested", "sent"))))
    last = db.scalars(select(GgReward).where(GgReward.character == who, GgReward.kind == "withdraw", GgReward.member_id == member.id,
                                             GgReward.status == "paid").order_by(GgReward.id.desc()).limit(5)).all()
    claims = int(db.scalar(select(func.count()).select_from(GgReward).where(GgReward.character == who, GgReward.kind == "claim",
                                                                          GgReward.member_id == member.id)) or 0)
    return {"balance": balance(db, member.id), "claims": claims, "min_withdraw": int(config(db)["min_withdraw"]), "live": mode(settings) == "live",
            "pending": -open_w.amount if open_w else 0, "waiting": (open_w.details or {}).get("waiting") if open_w else None,
            "paid": [{"amount": -r.amount, "sig": r.sig, "at": r.at.isoformat()} for r in last]}


def view(db: Session, settings: Any, now: float | None = None) -> dict[str, Any]:
    """Admin (GUMMY Brain / BAKED Brain): the treasury, completions, claims, returning players, Passport conversions."""
    from app.models.gummy_life import GgReward

    now = now or time.time()
    who = characters.current().key
    rows = db.execute(select(GgReward.kind, GgReward.tg_user_id, GgReward.member_id, GgReward.ref, GgReward.status, GgReward.amount, GgReward.details).where(
        GgReward.character == who)).all()
    comp: dict[int, set[int]] = {}
    started_without: set[int] = set()
    first: dict[int, int] = {}
    for kind, tg, _, ref, _, _, det in rows:
        if kind == "complete":
            comp.setdefault(tg, set()).add(int(ref))
            if int(ref) < first.get(tg, 10**9):
                first[tg] = int(ref)
                (started_without.discard if (det or {}).get("member") else started_without.add)(tg)
    from app.members.gummy_welcome import member_of_tg

    d = day_of(now)
    claims = [r for r in rows if r[0] == "claim"]
    days = [{"day": x, "completions": sum(1 for s in comp.values() if x in s), "claims": sum(1 for r in claims if int(r[3]) == x)} for x in range(d - 6, d + 1)]
    return {"mode": mode(settings), "treasury": treasury(db, now, settings), "config": config(db), "days": days,
            "completions": sum(len(s) for s in comp.values()), "players": len(comp), "returning": sum(1 for s in comp.values() if len(s) > 1),
            "next_day_return": sum(1 for s in comp.values() if any(x + 1 in s for x in s)),
            "claims": len(claims), "claimers": len({r[2] for r in claims}),
            "conversions": sum(1 for tg in started_without if member_of_tg(db, tg) is not None), "without_passport": len(started_without),
            "withdrawals": {"requested": sum(1 for r in rows if r[0] == "withdraw" and r[4] in ("requested", "sent")),
                            "paid": sum(1 for r in rows if r[0] == "withdraw" and r[4] == "paid"),
                            "tokens_paid": -sum(r[5] for r in rows if r[0] == "withdraw" and r[4] == "paid")}}
