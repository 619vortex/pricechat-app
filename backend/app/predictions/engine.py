"""Price Chat Predictions: the once-a-minute tick (jobs.py "predictions.tick", registered only when PREDICTIONS_MODE isn't off).

1. Open today's daily call at 13:30 UTC (and Monday's weekly call), with the reference close read from Hyperliquid, and post it.
2. Keep each open post's count current (an edit, at most once a minute), send opt-in reminders an hour before the lock; the open
   daily call's post is pinned silently.
3. Lock calls at their lock time, unpin the daily call's post (that message only), and reveal the split on the post.
4. Settle locked calls from two matching reads of the closed daily candle (settle.py); edit the post with the result.
5. Write the XP of settled votes that belong to a Passport (service.credit).

Market Battles (PREDICTIONS_BATTLES preview/live, battles.py): battle_tick opens the daily six-market battle at 13:30 UTC on NYSE days,
posts it (preview: the preview chat only), locks it 30 minutes before the NYSE close, captures the snapshot prices, settles it and
sends one results message (and the weekly champion). With battles live the old higher / lower calls are no longer posted to Telegram:
they are still scheduled and settled for the Passport and history, but every Telegram step below gets no client.

Beyond crypto (PREDICTIONS_MULTI_MODE preview/live, markets.py): every active instrument gets its daily call on its own trading days,
opening at 13:30 UTC with the rest; the oracle of a timed call is recorded at its settlement moment; Telegram carries one consolidated
daily post (telegram.digest) instead of one post per call. With the expansion off, only Bitcoin is scheduled, exactly as before.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.predictions import PredQuestion
from app.predictions import battles, markets, rules, service, settle
from app.predictions import community
from app.predictions import telegram as tg

log = logging.getLogger(__name__)


def schedule(db: Session, now: datetime, reader: settle.Reader = settle.read_daily, settings: Any = None,
             at_reader: settle.AtReader = settle.read_at) -> list[PredQuestion]:
    """Create the calls that should be open now and don't exist yet (idempotent by slot)."""
    made: list[PredQuestion] = []
    today = now.date()
    keys = markets.active_keys(settings)
    crypto = [k for k in keys if (markets.get(k) is None or not markets.get(k).timed)]  # type: ignore[union-attr]
    for asset in crypto:  # Bitcoin first (the daily post is anchored on its call), then Ether and Solana when active
        plans = []
        if service.at(today, rules.DAILY_OPEN) <= now < service.at(today, rules.DAILY_LOCK):
            plans.append(("daily", service.daily_slot(asset, today), today))
        monday = today - timedelta(days=today.weekday())
        lock = service.at(monday + timedelta(days=rules.WEEKLY_LOCK_WEEKDAY), rules.WEEKLY_LOCK)
        if asset in rules.ASSETS and service.at(monday, rules.WEEKLY_OPEN) <= now < lock:  # the weekly range call is Bitcoin's only
            plans.append(("weekly", service.weekly_slot(asset, monday), monday))
        for kind, slot, day in plans:
            if db.scalar(select(PredQuestion.id).where(PredQuestion.slot == slot)) is not None:
                continue
            ref = settle.reference_close(asset, day - timedelta(days=1), reader)
            if ref is None:
                log.info("predictions: reference close for %s not readable yet; retrying next tick", slot)
                continue
            q = service.make_daily(asset, day, ref) if kind == "daily" else service.make_weekly(asset, day, ref)
            service._audit(q, "system", "opened", now, ref=ref)
            db.add(q)
            try:
                db.commit()
            except IntegrityError:  # another process made it first
                db.rollback()
                continue
            made.append(q)
    for key in keys:
        inst = markets.get(key)
        if inst is not None and inst.timed:
            tq = _schedule_timed(db, inst, now, at_reader)
            if tq is not None:
                made.append(tq)
    return made


def _schedule_timed(db: Session, inst: markets.Instrument, now: datetime, at_reader: settle.AtReader) -> PredQuestion | None:
    plan = markets.schedule_for(inst, now.date())
    if plan is None or not (plan["opens_at"] <= now < plan["locks_at"]):
        return None
    slot = service.daily_slot(inst.key, plan["day"])
    if db.scalar(select(PredQuestion.id).where(PredQuestion.slot == slot)) is not None:
        return None
    ref = settle.reference_at(inst.coin, plan["ref_at"], at_reader)
    if ref is None:
        log.info("predictions: reference price for %s not readable yet; retrying next tick", slot)
        return None
    q = service.make_timed(inst, plan, ref)
    service._audit(q, "system", "opened", now, ref=ref, ref_at=plan["ref_at"].isoformat())
    db.add(q)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return None
    return q


async def battle_tick(db: Session, settings: Any, client: Any | None, now: datetime, minutes: battles.MinuteReader = battles.read_minutes,
                      oracle: battles.OracleReader = battles.read_oracles) -> dict[str, Any]:
    """Market Battles, once a minute (PREDICTIONS_BATTLES preview / live): open, post, lock (the split card), capture, settle, results."""
    out: dict[str, Any] = {"mode": battles.mode(settings)}
    q = await asyncio.to_thread(battles.schedule, db, now)
    out["opened"] = q.slot if q is not None else None
    posted = locked = 0
    for q in list(db.scalars(select(PredQuestion).where(PredQuestion.qtype == "battle", PredQuestion.status == "open"))):
        if now >= service._aware(q.locks_at):  # type: ignore[operator]
            q.status = "locked"
            service._audit(q, "system", "locked", now, votes=sum(service.tallies(db, q).values()))
            db.commit()
            locked += 1
            if client is not None:
                await tg.battle_refresh(db, client, settings, q, now, force=True)  # the post becomes the split card
                await tg.unpin(db, client, q, now)  # pinned while voting is open, like the daily call was (that message only)
        elif client is not None:
            if not q.tg_message_id and await tg.battle_announce(db, client, settings, q, now):
                posted += 1
            else:
                await tg.battle_refresh(db, client, settings, q, now)
            await tg.battle_pin(db, client, settings, q, now)  # live, the group's main battle: replaces the old pinned post
            if q.kind == "battle" and battles.mode(settings) == "live":  # /remind: one private reminder a day, the main battle's
                await tg.remind(db, client, q, now)
    states = []
    for q in battles.due(db):
        try:
            state = await asyncio.to_thread(battles.try_settle, db, q, now, minutes, oracle)
        except Exception as exc:  # noqa: BLE001 - one battle's failure never stops the tick
            db.rollback()
            log.warning("battles: settlement step for %s failed (%s)", q.slot, str(exc)[:200])
            continue
        if state in ("settled", "void", "held"):
            states.append((q.slot, state))
            if client is not None:
                await tg.battle_refresh(db, client, settings, q, now, force=True)
                if state == "settled" and battles.mode(settings) == "live":  # the 📬 Results toggle: a private result to who asked
                    await tg.personal_results(db, client, q)
    out.update(posted=posted, locked=locked, settled=states)
    if client is not None:
        try:
            out["results"] = await community.battle_results(db, client, settings, now)
            out["champion"] = await community.battle_champion(db, client, settings, now)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.warning("battles: results / champion failed (%s)", type(exc).__name__)
    return out


async def tick(db: Session, settings: Any, client: Any | None, now: datetime, reader: settle.Reader = settle.read_daily,
               at_reader: settle.AtReader = settle.read_at, oracle: settle.OracleReader = settle.read_oracle,
               minutes: battles.MinuteReader = battles.read_minutes, battle_oracle: battles.OracleReader = battles.read_oracles) -> dict[str, Any]:
    out: dict[str, Any] = {"mode": tg.mode(settings)}
    if out["mode"] == "off":
        return out
    service.ensure_catalog(db)
    made = await asyncio.to_thread(schedule, db, now, reader, settings, at_reader)
    out["opened"] = [q.slot for q in made]
    out["oracle"] = await asyncio.to_thread(settle.record_oracle, db, now, oracle)
    if battles.on(settings):
        try:
            out["battles"] = await battle_tick(db, settings, client, now, minutes, battle_oracle)
        except Exception as exc:  # noqa: BLE001 - the old calls go on
            db.rollback()
            log.warning("battles: tick failed (%s)", str(exc)[:200])
    # owner, 2026-12-05/06: battles live = the old calls leave Telegram. Nothing new is posted, pinned or reminded for them; posts
    # already in the group still lock, unpin and show their results (a post left half-way is worse than one more edit).
    retired = battles.retires_old(settings)
    posting = None if retired else client
    posted = 0
    for q in db.scalars(select(PredQuestion).where(PredQuestion.status == "open", PredQuestion.tg_message_id.is_(None))):
        if posting is not None and tg.posts_alone(settings, q) and await tg.announce(db, posting, settings, q, now):
            posted += 1
    if posting is not None:
        from app.predictions import polls

        try:
            for q in polls.featured_due(db, settings, now):  # live polls + multi-asset: each featured market gets its own poll
                if await polls.post(db, client, settings, q, now):
                    posted += 1
            if polls.mode(settings) == "preview":  # preview: today's polls go to the preview chat only
                for q in db.scalars(select(PredQuestion).where(PredQuestion.status == "open", PredQuestion.asset.in_(["BTC"]))):
                    if await polls.post(db, client, settings, q, now):
                        posted += 1
        except Exception as exc:  # noqa: BLE001 - the buttons and the rest of the tick go on
            db.rollback()
            log.warning("predictions: poll posting failed (%s)", str(exc)[:200])
    out["posted"] = posted
    if client is not None:
        out["digest"] = await tg.digest(db, client, settings, now, new=not retired)
    locked = 0
    for q in list(db.scalars(select(PredQuestion).where(PredQuestion.status == "open", PredQuestion.qtype != "battle"))):
        if now >= service._aware(q.locks_at):  # type: ignore[operator]
            q.status = "locked"
            service._audit(q, "system", "locked", now, votes=sum(service.tallies(db, q).values()))
            db.commit()
            locked += 1
            if client is not None:
                from app.predictions import polls

                await polls.close(db, client, q, now)  # a native poll: closed at the lock (close_date normally already did)
                await tg.unpin(db, client, q, now)
                await tg.refresh(db, client, q, now, force=True)
                # owner, 2026-12-01: no separate lock notice; the pinned post itself shows the split at the lock
        elif client is not None:
            await tg.refresh(db, client, q, now)
            if retired:
                continue
            await tg.pin(db, client, q, now)  # the open daily call with its own post (2026-11-29)
            if q.asset == "BTC":  # reminders stay one a call a day: the Bitcoin call (its post carries the featured markets too)
                await tg.remind(db, client, q, now)
    out["locked"] = locked
    if client is not None:  # a pin left over (an unpin that failed, or a lock while the bot was down): unpin it now
        for q in list(db.scalars(select(PredQuestion).where(PredQuestion.kind.in_(["daily", "battle"]), PredQuestion.status != "open",
                                                           PredQuestion.settle_day >= now.date() - timedelta(days=7)))):
            await tg.unpin(db, client, q, now)
    settled = []
    for q in settle.due_to_settle(db):
        state = await asyncio.to_thread(settle.try_settle, db, q, now, reader, at_reader)
        if state in ("settled", "held"):
            settled.append((q.id, state))
            if client is not None:
                await tg.refresh(db, client, q, now, force=True)
                if state == "settled":
                    await tg.personal_results(db, client, q)
    if posting is not None:  # owner, 2026-12-01: ONE results message a day, once every call on the post has settled
        try:
            out["results"] = await community.announce_results(db, client, settings, now)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.warning("predictions: results announcement failed (%s)", type(exc).__name__)
    out["settled"] = settled
    if client is not None:  # entries / reminder only find old posts in the group; the Sunday board becomes the battle table when live
        out["community"] = await community.tick(db, client, settings, now)  # entries, milestones, the 30-minute reminder, the weekly board
    out["credit"] = await asyncio.to_thread(service.credit, db, now)
    return out
