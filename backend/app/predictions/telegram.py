"""Price Chat Predictions in Telegram (@CryptoPriceChatBot): the group post, inline voting, /predict /rank /stats /leaderboard, opt-in
private reminders and results.

Quiet by design:
- One group post per call (an image card + inline buttons). A vote is answered with a private pop-up (answerCallbackQuery) that only the
  voter sees: votes add no messages to the group.
- The post's count ("212 calls so far") is an edit of the same message, at most once a minute. The split is never shown before the lock.
- At the lock the same post is edited to show the split; at settlement it is edited again to show the result. The next day's post
  carries yesterday's result in its caption. Mondays carry last week's result and top five.
- A command used in the group gets a short reply that deletes itself after a minute. Everything else is in private chats, and only
  for members who turned it on (reminders, personal results).
- The bot never mutes or bans anyone (telegram/moderation.NO_MUTES).
- The open DAILY call is pinned silently (no notification) and unpinned, that message only, when it locks; other pins stay
  (2026-11-29). Telegram's "pinned a message" service line for it is deleted (telegram/ingestion). Pin state: q.evidence["pin"].

Beyond crypto (PREDICTIONS_MULTI_MODE): the group still gets ONE post a day. Once the expansion is live, the daily post is the
consolidated one (digest): today's Bitcoin call plus two featured markets that rotate by day across categories, each with its own
Higher / Lower buttons, and a link to every call on the site. In preview that post goes only to PREDICTIONS_PREVIEW_CHAT and the
group keeps its usual Bitcoin post. Calls on other markets never get a post of their own.
"""

from __future__ import annotations

import asyncio
import html
import logging
import time
from collections import deque
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.predictions import PredQuestion, PredTgUser, PredVote
from app.predictions import cards, markets, rules, service

log = logging.getLogger(__name__)
PREFIX = "pd:"
COMMANDS = {"/timecheck", "/predict", "/rank", "/stats", "/score", "/leaderboard", "/players", "/results", "/streak", "/remind", "/anonymous"}
RULES_TEXT = ("Free game, XP only. Tap Higher or Lower before the lock (20:00 UTC daily). Settles on the Hyperliquid BTC daily close. "
              "Exact tie: no winner. Change your call until the lock.")
_taps: dict[int, deque[float]] = {}


def mode(settings: Any) -> str:
    return str(getattr(settings, "predictions_mode", "off") or "off")


def group_chat(settings: Any) -> str | None:
    m = mode(settings)
    if m == "live":
        return settings.predictions_group or None
    if m == "preview":
        return settings.predictions_preview_chat or None
    return None


def preview_members(settings: Any) -> set[str]:
    return {u.strip().lower().lstrip("@") for u in str(getattr(settings, "predictions_preview_members", "") or "").split(",") if u.strip()}


def preview_allows(db: Session, settings: Any, chat_id: Any, user_id: int) -> bool:
    """Who the bot answers while PREDICTIONS_MODE is preview: anyone in the private test chat; elsewhere (a private chat with the bot)
    only a Passport on PREDICTIONS_PREVIEW_MEMBERS or a Telegram account that already played in the test chat. Everyone else,
    and the community group itself, sees nothing of Predictions until the owner turns it live. Always True when live."""
    m = mode(settings)
    if m == "live":
        return True
    if m != "preview":
        return False
    test_chat = str(getattr(settings, "predictions_preview_chat", "") or "").strip()
    if test_chat and str(chat_id) == test_chat:
        return True
    member = service.member_for_tg(db, user_id) if user_id else None
    if member is not None and (member.username or "").lower() in preview_members(settings):
        return True
    return bool(user_id) and db.scalar(select(PredTgUser.id).where(PredTgUser.tg_user_id == user_id)) is not None


def allowed_assets(db: Session, settings: Any, chat_id: Any, user_id: int) -> tuple[str, ...]:
    """The instruments this Telegram user may see and call: all active ones once the expansion is live; in its preview, all of them
    in the preview chat or for a preview Passport, Bitcoin only for everyone else."""
    if markets.mode(settings) == "live":
        return markets.active_keys(settings)
    if markets.mode(settings) == "preview":
        test_chat = str(getattr(settings, "predictions_preview_chat", "") or "").strip()
        if test_chat and str(chat_id) == test_chat:
            return markets.active_keys(settings)
        member = service.member_for_tg(db, user_id) if user_id else None
        if member is not None and (member.username or "").lower() in preview_members(settings):
            return markets.active_keys(settings)
    return ("BTC",)


def posts_alone(settings: Any, q: PredQuestion) -> bool:
    """Whether a call gets a group post of its own: only Bitcoin's, and its daily call only while the consolidated post isn't live.
    With native polls live, Bitcoin's calls always get their own poll (featured markets get theirs through polls.featured_due)."""
    from app.predictions import polls

    if q.asset != "BTC":
        return False
    if polls.mode(settings) == "live":
        return True
    return not (q.kind == "daily" and markets.mode(settings) == "live")


def rules_text(settings: Any) -> str:
    """The Rules pop-up (at most 200 characters): everything the compact post leaves out (owner, 2026-12-01)."""
    if markets.mode(settings) == "live":
        return ("Tap ▲ or ▼ before the 🔒 lock; change it until then. Each market settles at its own close (Hyperliquid) vs the price "
                "shown. Tie: no winner. Free XP game, not advice. /anonymous hides your name.")
    return RULES_TEXT


def px(q: PredQuestion, v: float | None) -> str:
    return markets.fmt_price(q.asset, v)


def ref_words(q: PredQuestion) -> str:
    """ "yesterday's close" / "Friday's 4 pm New York close" / "Sunday's close" """
    inst = markets.get(q.asset)
    if q.kind == "weekly":
        return "Sunday's close"
    if inst is None or not inst.timed or q.ref_day is None:
        return "yesterday's close"
    return f"{q.ref_day:%A}'s {inst.settle_words.removeprefix('at the ')}"


def e(s: Any) -> str:
    return html.escape(str(s), quote=False)


def tapped_too_fast(uid: int, now: float | None = None) -> bool:
    now = now or time.monotonic()
    q = _taps.setdefault(uid, deque())
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= rules.TAPS_PER_MINUTE:
        return True
    q.append(now)
    return False


def touch_user(db: Session, frm: dict[str, Any], private: bool = False) -> PredTgUser:
    uid = int(frm["id"])
    tu = db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == uid))
    if tu is None:
        tu = PredTgUser(tg_user_id=uid, username=(frm.get("username") or None), first_name=str(frm.get("first_name") or "")[:64],
                        is_bot=bool(frm.get("is_bot")), dm_ok=private)
        db.add(tu)
    else:
        tu.username = frm.get("username") or tu.username
        tu.first_name = str(frm.get("first_name") or tu.first_name)[:64]
        if private:
            tu.dm_ok = True
    db.flush()
    return tu


# --- texts ------------------------------------------------------------------------------------------------------------------------


def _time(t: datetime) -> str:
    return f"{t:%H:%M} UTC"


def lock_label(q: PredQuestion) -> str:
    t = service._aware(q.locks_at)
    return _time(t) if q.kind == "daily" else f"{t:%a} {_time(t)}"  # type: ignore[arg-type]


def settle_label(q: PredQuestion) -> str:
    inst = markets.get(q.asset)
    if inst is None or not inst.timed:
        return f"Hyperliquid {q.asset} perpetual · {'daily close 00:00 UTC' if q.kind == 'daily' else 'Sunday close 00:00 UTC'}"
    return inst.source.replace(" perpetual, ", " perpetual · ")


def card_png(q: PredQuestion) -> bytes:
    from app.predictions import settle

    ref = f"vs {px(q, q.ref_price or 0)}"
    iso = q.settle_day.isocalendar()
    inst = markets.get(q.asset)
    return cards.call_card({"kind": q.kind, "title": q.title, "ref_label": ref, "lock_label": lock_label(q), "asset": q.asset,
                            "name": service.name(q.asset), "options": [str(o["label"]) for o in q.options],
                            "settle_label": settle_label(q), "closes": settle.history(inst.coin if inst else q.asset),
                            "day_label": cards.day_label(q.settle_day) if q.kind == "daily" else f"Week {iso[1]}"})


def result_line(db: Session, q: PredQuestion) -> str:
    """One line for a settled call: "✅ Thu: Bitcoin closed higher ($62,315 vs $61,840). 7 of 12 players called it (58%)." """
    if q.qtype == "battle":
        return battle_result_line(db, q)
    if q.status == "void":
        return f"Cancelled: {e(q.title)} ({e(q.void_reason)}). No XP for it."
    if q.status != "settled":
        return ""
    t = service.tallies(db, q)
    total = sum(t.values())
    if q.outcome == "tie":
        return f"🤝 {cards.day_label(q.settle_day)}: {service.name(q.asset)}, an exact tie at {px(q, q.settle_price or 0)}. No winner; taking part still counts."
    right = t.get(str(q.outcome), 0)
    # with how many took part: "100% called it" from one player is misleading without it (owner, 2026-11-29)
    share = (f" {right:,} of {total:,} player{'s' if total != 1 else ''} called it ({right / total:.0%})." if total else " No calls.")
    if q.qtype == "direction":
        return (f"✅ {cards.day_label(q.settle_day)}: {service.name(q.asset)} closed <b>{e(service.label_of(q, q.outcome).lower())}</b> "
                f"({px(q, q.settle_price or 0)} vs {px(q, q.ref_price or 0)}).{share}")
    return f"✅ Week {q.settle_day.isocalendar()[1]}: {service.name(q.asset)} closed Sunday at {px(q, q.settle_price or 0)}: <b>{e(service.label_of(q, q.outcome))}</b>.{share}"


def caption(db: Session, q: PredQuestion, now: datetime) -> str:
    """The group post's caption for its current state (open / locked / settled / void)."""
    t = service.tallies(db, q)
    total = sum(t.values())
    head = f"<b>{e(q.title)}</b>"
    if q.status == "open":
        prev = _previous(db, q)
        lines = [result_line(db, prev)] if prev is not None else []
        if q.kind == "weekly":
            lines += _last_week_top(db, q)
        from app.predictions import community

        lines += [head, f"vs {px(q, q.ref_price or 0)} · 🔒 locks {lock_label(q)}" if q.asset != "BTC" else
                  f"vs {service.money(q.ref_price or 0)} ({'yesterday' if q.kind == 'daily' else 'Sunday'}'s close) · 🔒 locks {lock_label(q)}",
                  community.players_line(db, [q]),
                  f"<i>{community.PRIVACY_NOTE} Calls stay private until the lock. Free XP game, not advice.</i>"]
        return "\n".join(x for x in lines if x)
    if q.status in ("locked", "held"):
        split = " · ".join(f"{e(o['label'])} {t.get(str(o['key']), 0) / total:.0%}" for o in q.options) if total else "no calls"
        return "\n".join([head, f"🔒 Locked: {total:,} calls. {split}",
                          "Settles on the Hyperliquid close" + (" (on hold: being checked)" if q.status == "held" else "") + "."])
    return "\n".join([head, result_line(db, q), "<i>Free game for XP. Not financial advice.</i>"])


def _previous(db: Session, q: PredQuestion) -> PredQuestion | None:
    return db.scalar(select(PredQuestion).where(PredQuestion.kind == q.kind, PredQuestion.asset == q.asset, PredQuestion.id != q.id,
                                                PredQuestion.settle_day < q.settle_day, PredQuestion.status.in_(("settled", "void")))
                     .order_by(PredQuestion.settle_day.desc()).limit(1))


def _last_week_top(db: Session, q: PredQuestion) -> list[str]:
    start = q.settle_day - timedelta(days=13)  # last Monday..Sunday
    board = service.leaderboard(db, "week", limit=5, start=start, end=start + timedelta(days=6))
    if not board["rows"]:
        return []
    return ["🏆 Last week: " + " · ".join(f"{r['position']}. {e(r['name'])} {r['points']}" for r in board["rows"])]


def vote_buttons(q: PredQuestion) -> list[list[dict[str, str]]]:
    opts = [{"text": ("▲ " if o["key"] == "up" else "▼ " if o["key"] == "down" else "") + str(o["label"]),
             "callback_data": f"{PREFIX}v:{q.id}:{o['key']}"} for o in q.options]
    rows = [opts] if len(opts) <= 2 else [opts[:2], opts[2:]]
    return rows + info_buttons()


def info_buttons(poll: bool = False) -> list[list[dict[str, str]]]:
    if poll:  # under a native poll: no anonymous option (owner, 2026-11-29)
        return [[{"text": "📊 My stats", "callback_data": f"{PREFIX}s"}, {"text": "ℹ️ Rules", "callback_data": f"{PREFIX}r"}]]
    return [[{"text": "🕶 Stay anonymous", "callback_data": f"{PREFIX}anon"}, {"text": "📊 My stats", "callback_data": f"{PREFIX}s"},
             {"text": "ℹ️ Rules", "callback_data": f"{PREFIX}r"}]]


# --- posting ----------------------------------------------------------------------------------------------------------------------


LAUNCH_TEXT = ("🎯 <b>Price Chat Predictions is live</b>\n\n"
               "One free Bitcoin call a day: will BTC close higher or lower than yesterday?\n\n"
               "• Today's first call is the post right below\n"
               "• Tap <b>Higher</b> or <b>Lower</b> under it. You can change your call until 20:00 UTC\n"
               "• It settles on the Hyperliquid BTC daily close (00:00 UTC)\n"
               "• No sign-up needed. Link a Price Chat Passport to keep your Predictor XP, or play on pricechat.live/predictions\n\n"
               "<i>Free game for XP only. No money involved. Not financial advice.</i>")
_launched: set[str] = set()


def _first_group_post(db: Session, chat: str) -> bool:
    return chat not in _launched and db.scalar(select(PredQuestion.id).where(
        PredQuestion.tg_chat == chat, PredQuestion.tg_message_id.is_not(None)).limit(1)) is None


async def announce(db: Session, client: Any, settings: Any, q: PredQuestion, now: datetime) -> bool:
    from app.predictions import polls

    if polls.mode(settings) == "live":  # the group gets a native poll instead of the button post
        return await polls.post(db, client, settings, q, now)
    chat = group_chat(settings)
    if not chat or q.tg_message_id:
        return False
    from app.tradingos import autodelete  # the main-chat tidy-up must never delete these two posts

    with autodelete.keep():
        if mode(settings) == "live" and _first_group_post(db, str(chat)):  # the launch: one announcement, just before the very first group call
            _launched.add(str(chat))
            try:
                await client.send_message(chat, LAUNCH_TEXT, html=True)
            except Exception as exc:  # noqa: BLE001 - the call itself still goes out
                log.warning("predictions: launch announcement not sent (%s)", type(exc).__name__)
        sent = await client.send_photo(chat, card_png(q), caption(db, q, now), buttons=vote_buttons(q), html=True)
    q.tg_chat, q.tg_message_id, q.tg_shown, q.tg_edited_at = str(chat), int(sent.get("message_id") or 0) or None, 0, now
    db.commit()
    log.info("predictions: posted %s to %s as message %s", q.slot, chat, q.tg_message_id)
    return True


def _gone(exc: Exception) -> bool:
    """Telegram's answer when the post to edit no longer exists (deleted by someone, or never there)."""
    s = str(exc).lower()
    return "message to edit not found" in s or "message_id_invalid" in s


def _unchanged(exc: Exception) -> bool:
    """Telegram's answer to an edit that changes nothing: the post exists and already shows this (the 10-minute check)."""
    return "message is not modified" in str(exc).lower()


# --- the pin (2026-11-29): the open daily call is pinned silently and unpinned (only it) at the lock ---------------------------------


def _pin(q: PredQuestion) -> dict[str, Any]:
    return dict((q.evidence or {}).get("pin") or {})


def _set_pin(db: Session, q: PredQuestion, pin: dict[str, Any]) -> None:
    ev = dict(q.evidence or {})
    ev["pin"] = pin
    q.evidence = ev  # a new dict, so the JSON column is saved
    db.commit()


def pinned_message_ids(db: Session) -> set[tuple[str, int]]:
    """(chat, message id) of every call the bot pinned and hasn't unpinned: telegram/ingestion deletes their "pinned" service lines."""
    out: set[tuple[str, int]] = set()
    for q in db.scalars(select(PredQuestion).where(PredQuestion.kind.in_(["daily", "battle"]), PredQuestion.tg_message_id.is_not(None))):
        p = _pin(q)
        if p.get("message_id") and not p.get("unpinned_at"):
            out.add((str(p.get("chat")), int(p["message_id"])))
    for q in db.scalars(select(PredQuestion).where(PredQuestion.kind == "daily", PredQuestion.asset == "BTC")
                        .order_by(PredQuestion.settle_day.desc()).limit(3)):  # consolidated posts are kept on the Bitcoin call
        for st in dict((q.evidence or {}).get("digest") or {}).values():
            p = dict((st or {}).get("pin") or {})
            if p.get("pinned_at") and not p.get("unpinned_at"):
                out.add((str(p.get("chat")), int(p["message_id"])))
    return out


async def pin(db: Session, client: Any, q: PredQuestion, now: datetime) -> bool:
    """Pin the open daily call's post, silently, once per post (a reposted post is pinned again). Failure is logged, never raised."""
    if q.kind != "daily" or q.status != "open" or not q.tg_message_id or not q.tg_chat:
        return False
    p = _pin(q)
    if p.get("pinned_at") and p.get("message_id") == int(q.tg_message_id) and not p.get("unpinned_at"):
        return False  # already pinned
    if p.get("failed_at") and p.get("message_id") == int(q.tg_message_id):
        last = service._aware(datetime.fromisoformat(p["failed_at"]))
        if last is not None and (now - last).total_seconds() < rules.POST_CHECK_SECONDS:
            return False  # no pin right (or another refusal): try again in 10 minutes, not every tick
    try:
        await client.pin_message(q.tg_chat, int(q.tg_message_id), silent=True)
    except Exception as exc:  # noqa: BLE001 - the call works without the pin
        log.warning("predictions: could not pin %s (message %s): %s", q.slot, q.tg_message_id, str(exc)[:200])
        _set_pin(db, q, {"chat": q.tg_chat, "message_id": int(q.tg_message_id), "failed_at": now.isoformat(), "error": str(exc)[:200]})
        return False
    _set_pin(db, q, {"chat": q.tg_chat, "message_id": int(q.tg_message_id), "pinned_at": now.isoformat()})
    log.info("predictions: pinned %s (message %s) in %s, silently", q.slot, q.tg_message_id, q.tg_chat)
    return True


async def unpin(db: Session, client: Any, q: PredQuestion, now: datetime) -> bool:
    """Unpin exactly this call's post (other pinned messages stay). Once; a failure is retried on the next tick."""
    p = _pin(q)
    if not p.get("pinned_at") or p.get("unpinned_at"):
        return False
    try:
        await client.unpin_message(p["chat"], int(p["message_id"]))
    except Exception as exc:  # noqa: BLE001
        s = str(exc).lower()
        if "message to unpin not found" not in s and "message not found" not in s and "not pinned" not in s:
            log.warning("predictions: could not unpin %s (message %s): %s", q.slot, p.get("message_id"), str(exc)[:200])
            return False
    p["unpinned_at"] = now.isoformat()
    _set_pin(db, q, p)
    log.info("predictions: unpinned %s (message %s)", q.slot, p.get("message_id"))
    return True


async def battle_pin(db: Session, client: Any, settings: Any, q: PredQuestion, now: datetime) -> bool:
    """Battles live (owner, 2026-12-06: "replace the old pinned prediction message when the first Market Battle opens"): the open main
    battle's group post is pinned silently, as the daily call was, and any old-call post still pinned is unpinned first (those
    messages only). Unpinned at the lock by unpin(). Preview posts are never pinned."""
    from app.predictions import battles

    if (q.kind != "battle" or q.status != "open" or not q.tg_message_id or not q.tg_chat or battles.mode(settings) != "live"
            or str(q.tg_chat) != str(group_chat(settings) or "")):
        return False
    p = _pin(q)
    if p.get("pinned_at") and p.get("message_id") == int(q.tg_message_id) and not p.get("unpinned_at"):
        return False
    if p.get("failed_at") and p.get("message_id") == int(q.tg_message_id):
        last = service._aware(datetime.fromisoformat(p["failed_at"]))
        if last is not None and (now - last).total_seconds() < rules.POST_CHECK_SECONDS:
            return False
    await unpin_old(db, client, settings, now)
    try:
        await client.pin_message(q.tg_chat, int(q.tg_message_id), silent=True)
    except Exception as exc:  # noqa: BLE001 - the battle works without the pin
        log.warning("battles: could not pin %s (message %s): %s", q.slot, q.tg_message_id, str(exc)[:200])
        _set_pin(db, q, {"chat": q.tg_chat, "message_id": int(q.tg_message_id), "failed_at": now.isoformat(), "error": str(exc)[:200]})
        return False
    _set_pin(db, q, {"chat": q.tg_chat, "message_id": int(q.tg_message_id), "pinned_at": now.isoformat()})
    log.info("battles: pinned %s (message %s) in %s, silently", q.slot, q.tg_message_id, q.tg_chat)
    return True


async def unpin_old(db: Session, client: Any, settings: Any, now: datetime) -> int:
    """Unpin every old higher / lower post the bot pinned and never unpinned (a daily call's own post, the consolidated post)."""
    n = 0
    for q in list(db.scalars(select(PredQuestion).where(PredQuestion.kind == "daily", PredQuestion.settle_day >= now.date() - timedelta(days=7)))):
        if await unpin(db, client, q, now):
            n += 1
        ev = dict(q.evidence or {})
        states = dict(ev.get("digest") or {})
        changed = False
        for chat, st in states.items():
            p = dict((st or {}).get("pin") or {})
            if not p.get("pinned_at") or p.get("unpinned_at"):
                continue
            try:
                await client.unpin_message(p.get("chat") or chat, int(p["message_id"]))
            except Exception as exc:  # noqa: BLE001
                s = str(exc).lower()
                if "not found" not in s and "not pinned" not in s:
                    log.warning("battles: could not unpin the old consolidated post %s: %s", p.get("message_id"), str(exc)[:200])
                    continue
            p["unpinned_at"] = now.isoformat()
            states[chat] = {**st, "pin": p}
            changed = True
            n += 1
            log.info("battles: unpinned the old consolidated post (message %s)", p.get("message_id"))
        if changed:
            q.evidence = {**ev, "digest": states}
            db.commit()
    return n


async def refresh(db: Session, client: Any, q: PredQuestion, now: datetime, force: bool = False) -> bool:
    """Edit the group post to its current state. While open: only when the count changed, at most once a minute."""
    if not q.tg_message_id or not q.tg_chat:
        return False
    if (q.evidence or {}).get("poll", {}).get("message_id") == q.tg_message_id:
        return False  # a native poll can't be edited: Telegram shows its own count, and the results after it closes
    total = sum(service.tallies(db, q).values())
    if q.status == "open" and not force:
        last = service._aware(q.tg_edited_at)
        age = (now - last).total_seconds() if last is not None else None
        # an unchanged count is still re-checked every POST_CHECK_SECONDS: that edit is how a deleted post is noticed
        if age is not None and (age < rules.TALLY_EDIT_SECONDS or (total == q.tg_shown and age < rules.POST_CHECK_SECONDS)):
            return False
    buttons = vote_buttons(q) if q.status == "open" else info_buttons()
    try:
        await client.edit_caption(q.tg_chat, int(q.tg_message_id), caption(db, q, now), buttons=buttons, html=True)
    except Exception as exc:  # noqa: BLE001
        if _gone(exc):
            # the post is gone from the group: forget it, so an open call is posted again on the next tick
            log.warning("predictions: group post %s of %s no longer exists; it will be posted again while open", q.tg_message_id, q.slot)
            q.tg_message_id, q.tg_edited_at = None, now
            db.commit()
            return False
        if not _unchanged(exc):
            # a real refusal (rate limit, network, a bad caption): keep the old count so the next tick tries again
            log.warning("predictions: post edit of %s failed: %s", q.slot, str(exc)[:200])
            q.tg_edited_at = now  # no retry before TALLY_EDIT_SECONDS
            db.commit()
            return False
        # "message is not modified": the post exists and already shows this count; nothing to do (was logged as a failure)
    q.tg_shown, q.tg_edited_at = total, now
    db.commit()
    return True


async def remind(db: Session, client: Any, q: PredQuestion, now: datetime) -> int:
    """Opt-in private reminders 30 minutes before the lock, to those who haven't called it yet. Once per call."""
    if q.reminded_at is not None or q.status != "open" or now < service._aware(q.locks_at) - timedelta(minutes=rules.REMIND_BEFORE_LOCK_MIN):  # type: ignore[operator]
        return 0
    q.reminded_at = now
    db.commit()
    voted = {v.tg_user_id for v in db.scalars(select(PredVote).where(PredVote.question_id == q.id, PredVote.tg_user_id.is_not(None)))}
    voted_members = {v.member_id for v in db.scalars(select(PredVote).where(PredVote.question_id == q.id, PredVote.member_id.is_not(None)))}
    n = 0
    for tu in db.scalars(select(PredTgUser).where(PredTgUser.reminders.is_(True), PredTgUser.dm_ok.is_(True), PredTgUser.is_bot.is_(False))):
        if tu.tg_user_id in voted:
            continue
        m = service.member_for_tg(db, tu.tg_user_id)
        if m is not None and m.id in voted_members:
            continue
        if q.qtype == "battle":
            text, picks = (f"🔔 ⚔️ {e(q.title)}: voting closes at {lock_label(q)}. 30 minutes left, and you haven't picked yet.",
                           battle_buttons(q)[:-1])
        else:
            text, picks = f"🔔 {e(q.title)} locks at {lock_label(q)}: 30 minutes left, and you haven't called it yet.", vote_buttons(q)[:-1]
        try:
            await client.send_message(tu.tg_user_id, text, buttons=picks + [[{"text": "🔕 Stop reminders", "callback_data": f"{PREFIX}rem:off"}]],
                                      html=True)
            n += 1
        except Exception as exc:  # noqa: BLE001 - a blocked bot etc.: stop writing to them
            log.info("predictions: reminder not sent (%s)", type(exc).__name__)
            tu.dm_ok = False
        await asyncio.sleep(0.05)
    db.commit()
    return n


async def personal_results(db: Session, client: Any, q: PredQuestion) -> int:
    """Opt-in private result messages after a call settles."""
    n = 0
    for v in db.scalars(select(PredVote).where(PredVote.question_id == q.id, PredVote.status == "counted", PredVote.tg_user_id.is_not(None))):
        tu = db.scalar(select(PredTgUser).where(PredTgUser.tg_user_id == v.tg_user_id, PredTgUser.results_dm.is_(True), PredTgUser.dm_ok.is_(True)))
        if tu is None:
            continue
        if q.qtype == "battle":
            from app.predictions import battles

            ok = service.verdict(v, q)
            mark = "➖ Void pick" if ok is None else ("✅ Right" if ok else "❌ Not this time")
            text = f"{mark}: you picked <b>{e(battles.emoji_of(q, v.option))} {e(battles.label_of(q, v.option))}</b>. {battle_result_line(db, q)}"
        else:
            mark = "🤝" if q.outcome == "tie" else ("✅ Right" if v.option == q.outcome else "❌ Not this time")
            text = f"{mark}: you called <b>{e(service.label_of(q, v.option))}</b>. {result_line(db, q)}"
        try:
            await client.send_message(tu.tg_user_id, text, html=True)
            n += 1
        except Exception:  # noqa: BLE001
            tu.dm_ok = False
        await asyncio.sleep(0.05)
    db.commit()
    return n


# --- the consolidated daily post (beyond crypto) -------------------------------------------------------------------------------------

DIGEST_WAIT = timedelta(minutes=10)  # the post waits this long after 13:30 UTC for every market's call to exist
FEATURED = 2


def digest_chat(settings: Any) -> str | None:
    """Where the consolidated post goes: the group once the expansion is live, the preview chat while it is in preview."""
    if mode(settings) == "off" or markets.mode(settings) == "off":
        return None
    if markets.mode(settings) == "live":
        return group_chat(settings)
    return str(getattr(settings, "predictions_preview_chat", "") or "").strip() or None


def _anchor(db: Session, day: Any) -> PredQuestion | None:
    return db.scalar(select(PredQuestion).where(PredQuestion.slot == service.daily_slot("BTC", day)))


def featured_for(db: Session, day: Any, keys: tuple[str, ...]) -> list[PredQuestion]:
    """Today's two featured calls (besides Bitcoin): one each from two different categories, rotating by day. Markets other than
    crypto come first, so on a weekday the post shows two of metals / stocks / energy; at weekends it falls back to Ether and Solana."""
    qs = [q for q in db.scalars(select(PredQuestion).where(PredQuestion.kind == "daily", PredQuestion.settle_day == day,
                                                          PredQuestion.asset != "BTC", PredQuestion.asset.in_(list(keys))))]
    groups: dict[str, list[PredQuestion]] = {}
    for q in sorted(qs, key=lambda q: list(markets.INSTRUMENTS).index(q.asset) if q.asset in markets.INSTRUMENTS else 99):
        groups.setdefault(markets.category_of(q.asset), []).append(q)
    cats = [c for c in markets.CATEGORIES if c in groups and c != "crypto"] + (["crypto"] if "crypto" in groups else [])
    if not cats:
        return []
    i = day.toordinal()
    non_crypto = [c for c in cats if c != "crypto"]
    order = (non_crypto[i % len(non_crypto):] + non_crypto[:i % len(non_crypto)] if non_crypto else []) + (["crypto"] if "crypto" in groups else [])
    picks: list[PredQuestion] = []
    rnd = 0
    while len(picks) < FEATURED and rnd < 6:
        for c in order:
            g = groups[c]
            cand = g[(i // max(1, len(order)) + rnd) % len(g)]
            if cand not in picks:
                picks.append(cand)
            if len(picks) >= FEATURED:
                break
        rnd += 1
    return picks


def _digest_items(db: Session, anchor: PredQuestion, state: dict[str, Any]) -> list[PredQuestion]:
    ids = [int(x) for x in state.get("featured") or []]
    feat = [q for q in (db.get(PredQuestion, x) for x in ids) if q is not None]
    return [anchor, *feat]


def _digest_line(db: Session, q: PredQuestion) -> str:
    t = service.tallies(db, q)
    total = sum(t.values())
    nm = f"<b>{e(service.name(q.asset))}</b>"
    if q.status == "open":
        return f"{nm} vs {px(q, q.ref_price)} ({e(ref_words(q))}) · locks {lock_label(q)}"
    if q.status in ("locked", "held"):
        split = " · ".join(f"{e(o['label'])} {t.get(str(o['key']), 0) / total:.0%}" for o in q.options) if total else "no calls"
        return f"{nm} 🔒 {split}" + (" · being checked" if q.status == "held" else "")
    if q.status == "void":
        return f"{nm}: cancelled ({e(q.void_reason)})"
    if q.outcome == "tie":
        return f"{nm} 🤝 tie at {px(q, q.settle_price)}"
    share = f" · {t.get(str(q.outcome), 0) / total:.0%} called it" if total else ""
    return f"{nm} ✅ {e(service.label_of(q, q.outcome).lower())}: {px(q, q.settle_price)} vs {px(q, q.ref_price)}{share}"


_LOCAL = [False]  # PREDICTIONS_LOCAL_TIMES, set at the start of each tick and command (use_local)


def use_local(settings: Any) -> None:
    _LOCAL[0] = str(getattr(settings, "predictions_local_times", "off") or "off") == "on"


def when(t: datetime | None, fmt: str = "t", local: bool | None = None) -> str:
    """A time Telegram shows in each reader's own time zone (a date-time entity; older apps show the UTC text inside it), or the
    UTC text alone while PREDICTIONS_LOCAL_TIMES is off or Telegram has refused the entity."""
    t = service._aware(t)  # type: ignore[assignment]
    if t is None:
        return ""
    if not ((_LOCAL[0] if local is None else local) and _TIME_ENTITIES[0]):
        return f"{t:%H:%M} UTC" if fmt == "t" else f"{t:%a %H:%M} UTC"
    return f'<tg-time unix="{int(t.timestamp())}" format="{fmt}">{t:%H:%M} UTC</tg-time>'


def plain_times(text: str) -> str:
    """The same text without date-time entities (for a Telegram that refuses them): "20:00 UTC"."""
    import re

    return re.sub(r"<tg-time[^>]*>(.*?)</tg-time>", r"\1", text)


def mark(q: PredQuestion) -> str:
    """The market's everyday name ("Silver", "Nvidia"): members don't all read tickers like XAG or NG."""
    return service.name(q.asset)


def _arrow(q: PredQuestion, key: str | None) -> str:
    return "▲" if key == "up" else "▼" if key == "down" else "＝" if key == "tie" else e(service.label_of(q, key)) if key else ""


def _yesterday(db: Session, done: list[PredQuestion]) -> str:
    """One line: "Yesterday: BTC ▲ · XAG ▼ · NVDA ▲ · 60% called it" (the share is of every call on those markets)."""
    parts, right, total = [], 0, 0
    for q in done:
        if q.status == "void":
            parts.append(f"{e(mark(q))} cancelled")
            continue
        parts.append(f"{e(mark(q))} {_arrow(q, q.outcome)}")
        t = service.tallies(db, q)
        total += sum(t.values())
        right += t.get(str(q.outcome), 0) if q.outcome != "tie" else 0
    return "Yesterday: " + " · ".join(parts) + (f" · {right / total:.0%} called it" if total else "")


def _split(db: Session, q: PredQuestion) -> str:
    t = service.tallies(db, q)
    total = sum(t.values())
    if not total:
        return f"{e(mark(q))} no calls"
    up = t.get("up", 0) / total
    return f"{e(mark(q))} ▲{up:.0%}"


def digest_caption(db: Session, settings: Any, anchor: PredQuestion, state: dict[str, Any], now: datetime) -> str:
    """The group's one daily post, compact (owner, 2026-12-01: at least 60% shorter; yesterday in one line; today's markets with
    their reference prices; the rules and settlement behind the Rules button; lock times in each reader's own time zone):

        🎯 Higher or lower at the close? · Mon 30 Nov
        Yesterday: BTC ▲ · XAG ▼ · NVDA ▲ · 60% called it
        BTC $60,001 🔒20:00 · XAG $40.408 🔒16:25 · NVDA $150.79 🔒19:00
        👥 6 playing · free XP game
    """
    items = _digest_items(db, anchor, state)
    lines = [f"🎯 <b>Higher or lower at the close?</b> · {cards.day_label(anchor.settle_day)}"]
    is_open = [q for q in items if q.status == "open"]
    prev = _anchor(db, anchor.settle_day - timedelta(days=1))
    if prev is not None and is_open:
        pstate = ((prev.evidence or {}).get("digest") or {}).get(str(digest_chat(settings))) or {}
        done = [q for q in _digest_items(db, prev, pstate) if q.status in ("settled", "void")]
        if done:
            lines.append(_yesterday(db, done))
    if is_open:
        locks = {service._aware(q.locks_at) for q in is_open}
        same = len(locks) == 1
        lines.append(" · ".join(f"{e(mark(q))} {px(q, q.ref_price)}" + ("" if same else f" 🔒{when(q.locks_at)}") for q in is_open))
        from app.predictions import community

        n = community.players(db, items)["total"]
        lock = f"🔒 Locks {when(next(iter(locks)))} · " if same else ""
        lines.append(f"{lock}👥 {n} playing · free XP game" if n else f"{lock}👥 be the first · free XP game")
        rest = [q for q in items if q.status != "open"]
        if rest:  # a market that already locked today, while the others are still open
            lines.append("🔒 " + " · ".join(_split(db, q) for q in rest))
    elif all(q.status in ("settled", "void") for q in items):
        lines.append("Result: " + _yesterday(db, items).removeprefix("Yesterday: "))
    else:
        lines.append("🔒 Locked · " + " · ".join(_split(db, q) for q in items) + " · results at each close")
    return "\n".join(lines)


def allowed_for_chat(settings: Any) -> tuple[str, ...]:
    return markets.active_keys(settings) if markets.mode(settings) != "off" else ("BTC",)


def bot_link(db: Session | None) -> str:
    """The bot's private chat, opened by the member's own tap (never a message the bot starts)."""
    name = ""
    if db is not None:
        try:
            from app.telegram.service import get_bot_state

            name = str(get_bot_state(db).bot_username or "")
        except Exception:  # noqa: BLE001 - the default bot
            name = ""
    return f"https://t.me/{(name or 'cryptopricechatbot').lstrip('@')}?start=pd"


def digest_buttons(db: Session | None, settings: Any, items: list[PredQuestion]) -> list[list[dict[str, str]]]:
    """Higher / Lower for each open market, then More markets (the member opens the bot: every open call with its buttons, no
    website), Rules and My stats. Nothing to visit."""
    rows: list[list[dict[str, str]]] = []
    for q in items:
        if q.status != "open":
            continue
        rows.append([{"text": f"▲ {mark(q)} higher", "callback_data": f"{PREFIX}v:{q.id}:up"},
                     {"text": f"▼ {mark(q)} lower", "callback_data": f"{PREFIX}v:{q.id}:down"}])
    if not rows:
        return [[{"text": "📊 My stats", "callback_data": f"{PREFIX}s"}, {"text": "ℹ️ Rules", "callback_data": f"{PREFIX}r"}]]
    return rows + [[{"text": "➕ More markets", "url": bot_link(db)}, {"text": "ℹ️ Rules", "callback_data": f"{PREFIX}r"},
                    {"text": "📊 My stats", "callback_data": f"{PREFIX}s"}]]


def digest_card(db: Session, anchor: PredQuestion, items: list[PredQuestion]) -> bytes:
    from app.predictions import settle

    rows = [{"name": service.name(q.asset), "mark": (markets.get(q.asset).mark if markets.get(q.asset) else q.asset),  # type: ignore[union-attr]
             "asset": q.asset, "price": px(q, q.ref_price), "ref_label": f"vs {px(q, q.ref_price)}", "sub": ref_words(q), "lock_label": f"Locks {lock_label(q)}",
             "closes": settle.history(markets.get(q.asset).coin if markets.get(q.asset) else q.asset),  # type: ignore[union-attr]
             "category": markets.CATEGORIES.get(markets.category_of(q.asset), "")} for q in items]
    return cards.digest_card({"day_label": cards.day_label(anchor.settle_day), "rows": rows,
                              "settle_label": "Hyperliquid perpetuals · each settles at its own market's close"})


def _sig(items: list[PredQuestion]) -> str:
    return ",".join(f"{q.id}:{q.status}" for q in items)


async def digest(db: Session, client: Any, settings: Any, now: datetime, new: bool = True) -> str:
    """Post or update today's consolidated post: "off" | "waiting" | "posted" | "edited" | "idle". new=False (battles live, the old
    calls retired): no new post; a post already in the group is still updated, stays pinned while open and is unpinned at its lock
    (the first battle's post replaces any pin left, telegram.battle_pin)."""
    from app.predictions import polls

    chat = digest_chat(settings)
    if not chat:
        return "off"
    use_local(settings)
    if polls.mode(settings) == "live" and str(chat) == str(group_chat(settings) or ""):
        return "polls"  # one native poll per market instead (polls.featured_due)
    out = "idle"
    for day in (now.date() - timedelta(days=1), now.date()):  # yesterday's post is still updated with its results
        anchor = _anchor(db, day)
        if anchor is None:
            continue
        ev = dict(anchor.evidence or {})
        states = dict(ev.get("digest") or {})
        state = dict(states.get(str(chat)) or {})
        if not state.get("message_id"):
            if not new or anchor.status != "open" or day != now.date() or state.get("final"):
                continue
            if anchor.tg_chat == str(chat) and anchor.tg_message_id:
                continue  # the Bitcoin call already has its own post in this chat today (the expansion went live mid-day)
            keys = allowed_for_chat(settings)
            due = [k for k in keys if k != "BTC" and markets.get(k) is not None and markets.schedule_for(markets.get(k), day) is not None]  # type: ignore[arg-type]
            have = {q.asset for q in db.scalars(select(PredQuestion).where(PredQuestion.kind == "daily", PredQuestion.settle_day == day))}
            if any(k not in have for k in due) and now < markets.opens_at(day) + DIGEST_WAIT:
                out = "waiting"
                continue
            if not state.get("featured"):
                state["featured"] = [q.id for q in featured_for(db, day, keys)]
            items = _digest_items(db, anchor, state)
            from app.tradingos import autodelete  # the main-chat tidy-up must never delete this post

            with autodelete.keep():  # owner, 2026-12-01: option B, the clean card with the short caption
                sent = await _send_card(client, chat, digest_card(db, anchor, items), digest_caption(db, settings, anchor, state, now),
                                        digest_buttons(db, settings, items))
            state.update(message_id=int(sent.get("message_id") or 0) or None, edited_at=now.isoformat(), sig=_sig(items), text=False,
                         shown=sum(sum(service.tallies(db, q).values()) for q in items))
            log.info("predictions: consolidated post for %s sent to %s as message %s", day, chat, state["message_id"])
            out = "posted"
        else:
            if state.get("final"):
                continue
            items = _digest_items(db, anchor, state)
            total = sum(sum(service.tallies(db, q).values()) for q in items)
            last = datetime.fromisoformat(state["edited_at"]) if state.get("edited_at") else None
            age = (now - last).total_seconds() if last is not None else 1e9
            changed = _sig(items) != state.get("sig")
            if not changed and (age < rules.TALLY_EDIT_SECONDS or (total == state.get("shown") and age < rules.POST_CHECK_SECONDS)):
                continue
            try:
                await _edit(client, chat, int(state["message_id"]), digest_caption(db, settings, anchor, state, now),
                            digest_buttons(db, settings, items), text=bool(state.get("text")))
            except Exception as exc:  # noqa: BLE001
                if _gone(exc):
                    log.warning("predictions: consolidated post %s is gone; it is posted again while today's calls are open", state["message_id"])
                    state["message_id"] = None
                elif not _unchanged(exc):  # a real refusal: keep the old count and signature so the next tick tries again
                    log.warning("predictions: consolidated post edit failed: %s", str(exc)[:200])
                    states[str(chat)] = {**state, "edited_at": now.isoformat()}
                    anchor.evidence = {**ev, "digest": states}
                    db.commit()
                    continue
            state.update(edited_at=now.isoformat(), sig=_sig(items), shown=total)
            if all(q.status in ("settled", "void") for q in items):
                state["final"] = True
            out = "edited"
        if state.get("message_id") and str(chat) == str(group_chat(settings) or ""):  # the group's consolidated post: pinned while open
            await _digest_pin(client, chat, state, anchor, now, still_open=any(q.status == "open" for q in _digest_items(db, anchor, state)))
        states[str(chat)] = state
        anchor.evidence = {**ev, "digest": states}
        db.commit()
    return out


_TIME_ENTITIES = [True]  # False once Telegram refused a date-time entity: then the UTC text alone


def _refused_entities(exc: Exception) -> bool:
    s = str(exc).lower()
    return "entit" in s or "tg-time" in s or "unsupported start tag" in s


async def _send_text(client: Any, chat: Any, text: str, buttons: list[list[dict[str, str]]]) -> dict[str, Any]:
    if _TIME_ENTITIES[0]:
        try:
            return await client.send_message(chat, text, buttons=buttons, html=True, silent=True)
        except Exception as exc:  # noqa: BLE001
            if not _refused_entities(exc):
                raise
            _TIME_ENTITIES[0] = False
            log.warning("predictions: Telegram refused the local-time entity; times go as UTC text (%s)", str(exc)[:160])
    return await client.send_message(chat, plain_times(text), buttons=buttons, html=True, silent=True)


async def _send_card(client: Any, chat: Any, png: bytes, caption: str, buttons: list[list[dict[str, str]]]) -> dict[str, Any]:
    if _TIME_ENTITIES[0]:
        try:
            return await client.send_photo(chat, png, caption, buttons=buttons, html=True)
        except Exception as exc:  # noqa: BLE001
            if not _refused_entities(exc):
                raise
            _TIME_ENTITIES[0] = False
            log.warning("predictions: Telegram refused the local-time entity; times go as UTC text (%s)", str(exc)[:160])
    return await client.send_photo(chat, png, plain_times(caption), buttons=buttons, html=True)


async def _edit(client: Any, chat: Any, message_id: int, body: str, buttons: list[list[dict[str, str]]], *, text: bool) -> None:
    """text: the post is a text message (from 2026-12-01); else an older photo post, whose caption is edited."""
    async def go(b: str) -> None:
        if text:
            await client.edit_message_text(chat, message_id, b, html=True, buttons=buttons)
        else:
            await client.edit_caption(chat, message_id, b, buttons=buttons, html=True)

    if _TIME_ENTITIES[0]:
        try:
            await go(body)
            return
        except Exception as exc:  # noqa: BLE001
            if not _refused_entities(exc):
                raise
            _TIME_ENTITIES[0] = False
            log.warning("predictions: Telegram refused the local-time entity; times go as UTC text (%s)", str(exc)[:160])
    await go(plain_times(body))


async def _digest_pin(client: Any, chat: Any, state: dict[str, Any], anchor: PredQuestion, now: datetime, still_open: bool | None = None) -> None:
    """The consolidated post is pinned silently while any of its markets is still open for calls, and unpinned (that message only)
    once the last one locks (owner, 2026-12-01: "Keep the group post pinned until voting closes"; before: at Bitcoin's lock)."""
    p = dict(state.get("pin") or {})
    mid = int(state["message_id"])
    if anchor.status == "open" if still_open is None else still_open:
        if p.get("pinned_at") and p.get("message_id") == mid and not p.get("unpinned_at"):
            return
        if p.get("failed_at") and p.get("message_id") == mid and (now - datetime.fromisoformat(p["failed_at"])).total_seconds() < rules.POST_CHECK_SECONDS:
            return
        try:
            await client.pin_message(chat, mid, silent=True)
            state["pin"] = {"chat": str(chat), "message_id": mid, "pinned_at": now.isoformat()}
            log.info("predictions: pinned the consolidated post (message %s) in %s, silently", mid, chat)
        except Exception as exc:  # noqa: BLE001
            log.warning("predictions: could not pin the consolidated post %s: %s", mid, str(exc)[:200])
            state["pin"] = {"chat": str(chat), "message_id": mid, "failed_at": now.isoformat(), "error": str(exc)[:200]}
    elif p.get("pinned_at") and not p.get("unpinned_at"):
        try:
            await client.unpin_message(chat, int(p["message_id"]))
        except Exception as exc:  # noqa: BLE001
            s = str(exc).lower()
            if "not found" not in s and "not pinned" not in s:
                log.warning("predictions: could not unpin the consolidated post %s: %s", p.get("message_id"), str(exc)[:200])
                return
        p["unpinned_at"] = now.isoformat()
        state["pin"] = p
        log.info("predictions: unpinned the consolidated post (message %s)", p.get("message_id"))


# --- buttons -------------------------------------------------------------------------------------------------------------------------


def _week_words(wk: dict[str, Any]) -> str:
    if not wk["decided"]:
        return "this week: no settled calls yet"
    rank = (f"#{wk['position']} of {wk['players']}" if wk["position"] else f"unranked ({wk['min_calls']} calls needed)")
    return f"this week {wk['right']}/{wk['decided']} right ({wk['accuracy']:.0%}) · {rank}"


def badges_shown(settings: Any, have: set[str]) -> list[dict[str, Any]]:
    """The achievements to show: with battles live (the old calls retired from Telegram) only those a battle can still earn
    (rules.BATTLE_BADGES), plus any already earned."""
    from app.predictions import battles

    if not battles.retires_old(settings):
        return list(rules.BADGES)
    return [b for b in rules.BADGES if b["key"] in rules.BATTLE_BADGES or b["key"] in have]


def my_stats_popup(db: Session, settings: Any, voter: service.Voter, now: datetime) -> str:
    """The My stats pop-up (owner, 2026-12-01: weekly accuracy and community ranking; at most 200 characters):
    "Sharp Caller · this week 5/7 right (71%) · #3 of 18 · streak 4, best 6 · 🏅 3 of 7 · /stats in my chat for more" """
    from app.predictions import progress

    assets = markets.public_keys(settings)
    st = service.stats(db, voter, now, assets=assets)
    wk = progress.week_of(db, voter.key, now, assets=assets)
    got = progress.achievements(db, voter.key)
    shown = badges_shown(settings, {a["key"] for a in got})
    text = (f"{st['level']['name']} · {_week_words(wk)} · streak {st['streak']}, best {st['best_streak']} · "
            f"🏅 {len(got)} of {len(shown)} · /stats in my chat for more")
    return text[:200]


def full_stats(db: Session, settings: Any, voter: service.Voter, now: datetime, who: str) -> str:
    """/stats in a private chat: the week, all time, personal bests and achievements (earned, and what is left)."""
    from app.predictions import progress

    assets = markets.public_keys(settings)
    st = service.stats(db, voter, now, assets=assets)
    wk = progress.week_of(db, voter.key, now, assets=assets)
    pb = progress.personal_bests(db, voter.key, now, assets=assets)
    got = progress.achievements(db, voter.key)
    lvl = st["level"]
    nxt = f" · {lvl['next_at'] - lvl['xp']} XP to {lvl['next_name']}" if lvl["next_at"] else ""
    acc = f"{st['accuracy']:.0%}" if st["accuracy"] is not None else f"shown after {st['accuracy_after']} calls"
    lines = [f"📊 <b>{e(who)} stats</b>", "This week: " + _week_words(wk).removeprefix("this week: ").removeprefix("this week "),  # never "This week: this week:"
             f"All time: {st['calls']} calls · {st['right']} right ({acc}) · streak {st['streak']}",
             f"Predictor: {lvl['name']}{nxt} · {st['xp']} XP" + (f" · {st['pending_xp']} pending (link a Passport to keep it)" if st["pending_xp"] else "")]
    bests = [f"streak {pb['best_streak']}"]
    if pb["best_week"] and pb["best_week"]["points"]:
        w = pb["best_week"]
        bests.append(f"best week {w['points']} pts ({w['right']} of {w['decided']}, w/c {date.fromisoformat(w['week']):%d %b})")
    if pb["best_rank"]:
        r = pb["best_rank"]
        bests.append(f"best finish #{r['position']} of {r['players']} (w/c {date.fromisoformat(r['week']):%d %b})")
    lines.append("🏆 Personal bests: " + " · ".join(bests))
    have = {a["key"] for a in got}
    shown = badges_shown(settings, have)
    lines.append(f"🏅 Achievements ({len(got)} of {len(shown)}): " + (" · ".join(f"{e(a['name'])} ✓" for a in got) if got else "none yet"))
    left = [b for b in shown if b["key"] not in have]
    if left:
        lines.append("Next: " + " · ".join(f"{e(b['name'])} ({e(b['description'].rstrip('.').lower())})" for b in left[:3]))
    return "\n".join(lines)


def stats_text(st: dict[str, Any]) -> str:
    acc = f"{st['accuracy']:.0%}" if st["accuracy"] is not None else f"after {st['accuracy_after']} calls"
    pos = f"#{st['week_position']} this week" if st["week_position"] else "not on this week's board yet"
    xp = f"{st['xp']} XP" + (f" · {st['pending_xp']} pending" if st["pending_xp"] else "")
    return f"{st['level']['name']} · {st['calls']} calls, {st['right']} right ({acc}) · streak {st['streak']} · {pos} · {xp}"


async def handle_callback(db: Session, client: Any, settings: Any, cq: dict[str, Any], now: datetime | None = None) -> bool:
    """A "pd:" button. True when it was ours (handled, or refused with a pop-up)."""
    data = str(cq.get("data") or "")
    if not data.startswith(PREFIX):
        return False
    now = now or utcnow()
    frm = cq.get("from") or {}
    uid = int(frm.get("id") or 0)
    if mode(settings) == "off":
        await client.answer_callback(cq["id"], "Predictions are paused right now.")
        return True
    if not uid or frm.get("is_bot"):
        await client.answer_callback(cq["id"], "Bots can't take part.")
        return True
    chat_id = ((cq.get("message") or {}).get("chat") or {}).get("id")
    if data.startswith(PREFIX + "b"):  # Market Battles: pd:b:<id>:<key>, pd:bs (my battle stats), pd:br (rules)
        return await _battle_callback(db, client, settings, cq, now, uid, frm, chat_id)
    if not preview_allows(db, settings, chat_id, uid):
        await client.answer_callback(cq["id"], "Predictions aren't open yet.")
        return True
    if tapped_too_fast(uid):
        await client.answer_callback(cq["id"], "One moment: too many taps in a row.")
        return True
    private = ((cq.get("message") or {}).get("chat") or {}).get("type") == "private"
    tu = touch_user(db, frm, private=private)
    db.commit()
    member = service.member_for_tg(db, uid)
    voter = service.Voter(member=member, tg_user_id=None if member else uid)
    parts = data[len(PREFIX):].split(":")
    if parts[0] == "v" and len(parts) == 3:
        q = db.get(PredQuestion, int(parts[1])) if parts[1].isdigit() else None
        if q is None or q.asset not in allowed_assets(db, settings, chat_id, uid):
            await client.answer_callback(cq["id"], "That call no longer exists.")
            return True
        if mode(settings) == "live" and not await _in_group(db, client, settings, tu, now):
            await client.answer_callback(cq["id"], f"Join {settings.predictions_group} to make calls.", alert=True)
            return True
        if member is not None and member.status != "active":
            await client.answer_callback(cq["id"], "This account can't take part.")
            return True
        if member is not None:
            voter.tg_user_id = uid
        try:
            res = service.vote(db, q, voter, parts[2], "telegram", now)
        except service.PredictionError as err:
            await client.answer_callback(cq["id"], str(err))
            return True
        verb = "changed to" if res["changed"] else "is"
        if res["first"]:
            seen = ("You're anonymous: counted, never named." if tu.anonymous else
                    "You're in! Your name shows in the group (never your call). 🕶 to hide it.")
        else:
            seen = "Private until the lock."
        pending = "" if member is not None else " XP waits for a Passport link (My stats)."
        await client.answer_callback(cq["id"], f"Your call {verb} {res['label']}. {seen} Change it until {lock_label(q)}.{pending}"[:200])
        return True
    if parts[0] == "anon":
        tu.anonymous = not tu.anonymous
        db.commit()
        await client.answer_callback(cq["id"], "🕶 You're anonymous now: counted, never named in the group." if tu.anonymous else
                                     "👋 Your name shows again in the group's player list (never your call).", alert=True)
        return True
    if parts[0] == "s":
        await client.answer_callback(cq["id"], my_stats_popup(db, settings, voter, now), alert=True)
        return True
    if parts[0] == "r":
        await client.answer_callback(cq["id"], rules_text(settings)[:200], alert=True)
        return True
    if parts[0] in ("rem", "res") and len(parts) == 2:
        on = parts[1] == "on"
        if parts[0] == "rem":
            tu.reminders = on
        else:
            tu.results_dm = on
        db.commit()
        what = "Reminders" if parts[0] == "rem" else "Private results"
        await client.answer_callback(cq["id"], f"{what} {'on' if on else 'off'}.")
        return True
    await client.answer_callback(cq["id"], "That button has expired.")
    return True


async def _in_group(db: Session, client: Any, settings: Any, tu: PredTgUser, now: datetime) -> bool:
    checked = service._aware(tu.group_checked_at)
    if tu.in_group is not None and checked is not None and now - checked < timedelta(hours=rules.GROUP_CHECK_HOURS):
        return bool(tu.in_group)
    try:
        m = await client.get_chat_member(settings.predictions_group, tu.tg_user_id)
        tu.in_group = str(m.get("status")) in ("member", "administrator", "creator", "restricted")
    except Exception:  # noqa: BLE001 - Telegram unreachable: let the vote through rather than block everyone
        return True
    tu.group_checked_at = now
    db.commit()
    return bool(tu.in_group)


# --- commands ---------------------------------------------------------------------------------------------------------------------


def is_ours(text: str) -> bool:
    word = text.strip().split()[0].split("@")[0].lower() if text.strip() else ""
    return word in COMMANDS or (word == "/start" and len(text.split()) > 1 and text.split()[1].startswith("pd"))


async def handle_command(db: Session, client: Any, settings: Any, chat_id: int, user_id: int, text: str, group: bool,
                         reply_to: int | None = None, author: str | None = None, now: datetime | None = None) -> bool:
    """/predict /rank /stats /leaderboard /remind (and /start pd...). True when it was ours."""
    if not is_ours(text):
        return False
    now = now or utcnow()
    if mode(settings) == "off" or not preview_allows(db, settings, chat_id, user_id):
        return False  # not ours yet: the message goes on to the usual bot as if Predictions didn't exist
    word = text.strip().split()[0].split("@")[0].lower()
    tu = touch_user(db, {"id": user_id, "first_name": author or ""}, private=not group)
    db.commit()
    use_local(settings)
    if word == "/timecheck":
        return await _timecheck(db, client, settings, chat_id, user_id, group, now)
    member = service.member_for_tg(db, user_id)
    voter = service.Voter(member=member, tg_user_id=None if member else user_id)
    site = settings.predictions_site_url.rstrip("/")
    buttons: list[list[dict[str, str]]] | None = None
    from app.predictions import battles

    if word in ("/predict", "/start") and battles.retires_old(settings):  # battles live: the old calls are retired from Telegram
        open_b = [q for q in battles.current(db, now) if q.status == "open"]  # the main battle first, then any special battle
        if not open_b:
            body = "No Market Battle is open right now. The next one opens at 13:30 UTC on the next NYSE trading day."
        elif group:
            body = "Today's Market Battle is the latest battle post in this group: tap a market on it. /stats for your record."
        else:
            parts, buttons = [], []
            for bq in open_b[:3]:
                mine = service.my_vote(db, bq, voter)
                parts.append(f"⚔️ <b>{e(bq.title)}</b>\nPick one, change it until 🔒 {when(bq.locks_at)}."
                             + (f" Yours: {e(battles.emoji_of(bq, mine.option))} {e(battles.label_of(bq, mine.option))}." if mine else ""))
                buttons += battle_buttons(bq)[:-1]
            buttons += battle_info_buttons()
            body = "\n\n".join(parts)
    elif word in ("/predict", "/start"):
        open_qs = service.current(db, now, assets=allowed_assets(db, settings, chat_id, user_id))
        if not open_qs:
            body = "No call is open right now. The daily call opens at 13:30 UTC."
        elif group:
            body = ("Today's polls are pinned in this group: vote there. /score for your record." if _polls_live(settings) else
                    "Today's call is the latest Predictions post in this group: tap Higher or Lower on it. /stats for your record.")
        else:  # the member opened the bot themselves (More markets, /predict): every open call, each with its own buttons, no website
            lines = ["🎯 <b>Open calls</b> · tap ▲ or ▼, change until the 🔒"]
            buttons = []
            daily = [q for q in open_qs if q.kind == "daily" and q.qtype == "direction"]
            for q in daily[:12]:
                mine = service.my_vote(db, q, voter)
                lines.append(f"{e(mark(q))} {px(q, q.ref_price)} 🔒{when(q.locks_at)}" + (f" · yours {_arrow(q, mine.option)}" if mine else ""))
                buttons.append([{"text": f"▲ {mark(q)} higher", "callback_data": f"{PREFIX}v:{q.id}:up"},
                                {"text": f"▼ {mark(q)} lower", "callback_data": f"{PREFIX}v:{q.id}:down"}])
            for q in [q for q in open_qs if q not in daily][:2]:  # the weekly call: its own options (price ranges), not higher/lower
                mine = service.my_vote(db, q, voter)
                lines.append(f"{e(mark(q))} Sunday close (from {px(q, q.ref_price)}) 🔒{when(q.locks_at, 'wt')}"
                             + (f" · yours {e(service.label_of(q, mine.option))}" if mine else ""))
                buttons += vote_buttons(q)[:-1]
            buttons.append([{"text": "ℹ️ Rules", "callback_data": f"{PREFIX}r"}, {"text": "📊 My stats", "callback_data": f"{PREFIX}s"}])
            body = "\n".join(lines)
    elif word == "/players" and battles.retires_old(settings):  # the players of the battle(s) open or waiting for their result now
        from app.predictions import community

        live_b = [q for q in battles.current(db, now) if q.status in ("open", "locked", "held")]
        body = (f"⚔️ <b>{e(live_b[0].title)}: players</b>\n{community.players_line(db, live_b, limit=30)}" if live_b else
                "No Market Battle is open right now. The next one opens at 13:30 UTC on the next NYSE trading day.")
    elif word == "/results" and battles.retires_old(settings):
        done = list(db.scalars(select(PredQuestion).where(PredQuestion.qtype == "battle", PredQuestion.status.in_(("settled", "void")))
                               .order_by(PredQuestion.settles_at.desc(), PredQuestion.id.desc()).limit(3)))
        body = ("🏁 <b>Latest battle results</b>\n" + "\n".join(
            f"{cards.day_label(q.ref_day)} → {cards.day_label(q.settle_day)}: {battle_result_line(db, q)}" for q in done)
                if done else "No Market Battle has a result yet.")
    elif word == "/streak" and battles.retires_old(settings):
        p = battles.player(db, voter.key)
        fire = "🔥" * min(5, p["streak"]) if p["streak"] else "🌱"
        body = f"{fire} <b>{e(author or 'Your')} battle streak</b>: {p['streak']} right in a row · best {p['best_streak']}"
    elif word == "/players":
        from app.predictions import community

        qs = service.current(db, now, assets=allowed_assets(db, settings, chat_id, user_id))
        body = (f"🎯 <b>Today's players</b>\n{community.players_line(db, qs, limit=30)}" if qs else
                "No call is open right now. The daily call opens at 13:30 UTC.")
    elif word == "/results":
        done = list(db.scalars(select(PredQuestion).where(PredQuestion.status == "settled", PredQuestion.asset.in_(list(markets.public_keys(settings))))
                               .order_by(PredQuestion.settled_at.desc()).limit(3)))
        body = ("📈 <b>Latest results</b>\n" + "\n".join(result_line(db, q) for q in done)) if done else "No call has settled yet."
    elif word == "/streak":
        st = service.stats(db, voter, now, assets=markets.public_keys(settings))
        fire = "🔥" * min(5, st["streak"]) if st["streak"] else "🌱"
        body = f"{fire} <b>{e(author or 'Your')} streak</b>: {st['streak']} right in a row · best {st['best_streak']}"
    elif word == "/anonymous" and _polls_live(settings):
        body = "Predictions now run as native Telegram polls: after a poll locks, everyone's call is visible in it. There's no anonymous mode."
    elif word == "/anonymous":
        tu.anonymous = not tu.anonymous
        db.commit()
        body = ("🕶 You're anonymous: counted in Predictions, never named in the group." if tu.anonymous else
                "👋 Your name shows in the group's player list again (never your call).")
    elif word in ("/stats", "/rank", "/score"):
        st = service.stats(db, voter, now, assets=markets.public_keys(settings))
        lvl = st["level"]
        nxt = f" · {lvl['next_at'] - lvl['xp']} XP to {lvl['next_name']}" if lvl["next_at"] else ""
        if word == "/score":
            body = (f"🎯 <b>{e(author or 'Your')} score</b>: {st['right']} right of {st['calls']} · {st['xp']} XP · "
                    + (f"#{st['week_position']} this week" if st["week_position"] else "not on this week's board yet"))
        elif word == "/rank":
            body = f"🏅 {e(author or 'You')}: <b>{lvl['name']}</b> (Predictor level {lvl['level']}){nxt}\n" + (
                f"#{st['week_position']} of {st['week_players']} this week" if st["week_position"] else
                f"Not on this week's board yet ({rules.MIN_CALLS['week']} calls needed)")
        elif not group:  # owner, 2026-12-01: the week, personal bests and achievements, in the bot
            body = full_stats(db, settings, voter, now, f"{author}'s" if author else "Your")
        else:  # in the group (the reply deletes itself): short
            body = f"📊 <b>{e(author or 'Your')} stats</b>: " + e(my_stats_popup(db, settings, voter, now).replace(" · /stats in my chat for more", ""))
        if not group:
            buttons = [[{"text": "🔗 Link my Passport" if member is None else "🪪 My Passport", "url": f"{site}/passport"}],
                       [{"text": f"🔔 Reminders: {'on' if tu.reminders else 'off'}", "callback_data": f"{PREFIX}rem:{'off' if tu.reminders else 'on'}"},
                        {"text": f"📬 Results: {'on' if tu.results_dm else 'off'}", "callback_data": f"{PREFIX}res:{'off' if tu.results_dm else 'on'}"}]]
    elif word == "/leaderboard":
        board = service.leaderboard(db, "week", now, limit=10, assets=markets.public_keys(settings))
        from app.predictions import community

        # a player's own choice decides, exactly as on the Sunday board and the champion card (/anonymous stays anonymous)
        rows = "\n".join(f"{r['position']}. {e(community.board_name(db, r))} · {r['points']} pts · {r['right']}/{r['decided']}"
                         for r in board["rows"]) or \
            f"Nobody has {board['min_calls']} settled calls this week yet."
        body = f"🏆 <b>This week</b> (Mon–Sun UTC, {board['min_calls']}+ calls)\n{rows}\nMonth and all time: {site}/passport"
    else:  # /remind on|off
        arg = (text.split()[1].lower() if len(text.split()) > 1 else "")
        if group:
            body = "Reminders are private: message me directly and send /remind on."
        else:
            tu.reminders = arg != "off"
            db.commit()
            what = ("the Market Battle's voting closes, if you haven't picked" if battles.retires_old(settings) else
                    "a call locks, if you haven't called it")
            body = f"🔔 Reminders {'on' if tu.reminders else 'off'}: 30 minutes before {what}."
    try:
        sent = await client.send_message(chat_id, body, buttons=buttons, html=True, reply_to=reply_to if group else None, silent=group)
    except Exception as exc:  # noqa: BLE001
        if "<tg-time" not in body or not _refused_entities(exc):
            raise
        _TIME_ENTITIES[0] = False
        sent = await client.send_message(chat_id, plain_times(body), buttons=buttons, html=True, reply_to=reply_to if group else None, silent=group)
    if group and sent.get("message_id"):
        asyncio.get_running_loop().call_later(rules.GROUP_REPLY_TTL, lambda: asyncio.ensure_future(_delete(client, chat_id, int(sent["message_id"]))))
    return True


def _is_owner(db: Session, settings: Any, chat_id: Any, user_id: int) -> bool:
    """The owner's own private chat with the bot (PREDICTIONS_PREVIEW_CHAT) or a Passport on PREDICTIONS_PREVIEW_MEMBERS."""
    if str(chat_id) == str(getattr(settings, "predictions_preview_chat", "") or "").strip():
        return True
    member = service.member_for_tg(db, user_id) if user_id else None
    return member is not None and (member.username or "").lower() in preview_members(settings)


async def _timecheck(db: Session, client: Any, settings: Any, chat_id: int, user_id: int, group: bool, now: datetime) -> bool:
    """Owner only, on request, in their private chat: today's daily post as the group would get it WITH local times, to check on real
    Telegram apps before PREDICTIONS_LOCAL_TIMES goes on (owner, 2026-12-01). Logs which entities Telegram parsed."""
    if group or not _is_owner(db, settings, chat_id, user_id):
        await client.send_message(chat_id, "This check is for the owner's preview only.", html=True, silent=group)
        return True
    anchor = _anchor(db, now.date())
    st = dict(((anchor.evidence or {}).get("digest") or {}).get(str(digest_chat(settings))) or {}) if anchor is not None else {}
    if anchor is None:
        await client.send_message(chat_id, "No daily post today yet: try after 13:40 UTC.", html=True)
        return True
    items = _digest_items(db, anchor, st)
    saved = _LOCAL[0]
    _LOCAL[0] = True
    try:
        cap = digest_caption(db, settings, anchor, st, now)
    finally:
        _LOCAL[0] = saved
    utc = " · ".join(f"{mark(q)} {service._aware(q.locks_at):%H:%M} UTC" for q in items)  # type: ignore[union-attr]
    head = f"🔎 <b>Time check (only you see this)</b>: the 🔒 times below should be your local time.\nIn UTC they are: {e(utc)}\n\n"
    try:
        sent = await client.send_photo(chat_id, digest_card(db, anchor, items), head + cap, buttons=digest_buttons(db, settings, items), html=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("predictions: /timecheck refused by Telegram: %s", str(exc)[:200])
        await client.send_message(chat_id, f"Telegram refused the local times: {e(str(exc)[:200])}", html=True)
        return True
    kinds = [str(x.get("type")) for x in (sent or {}).get("caption_entities") or [] if isinstance(x, dict)]
    log.info("predictions: /timecheck sent to the owner; Telegram parsed caption entities: %s", ", ".join(kinds) or "(none reported)")
    return True


def _polls_live(settings: Any) -> bool:
    from app.predictions import polls

    return polls.mode(settings) == "live"


async def _delete(client: Any, chat_id: int, message_id: int) -> None:
    try:
        await client.delete_message(chat_id, message_id)
    except Exception:  # noqa: BLE001 - already gone
        pass


# --- Market Battles (battles.py, owner-approved 2026-12-05) ------------------------------------------------------------------------
# One post per battle: the vote card with six buttons (rows of 3) and My stats / Rules. A tap is answered privately. At the lock the
# same post becomes the split card (editMessageMedia); at settlement its caption says so, and ONE results message carries the results
# card (community.battle_results). The split is never shown before voting closes.

SHORT = {"metals": "Metals"}


def battle_allows(db: Session, settings: Any, chat_id: Any, user_id: int) -> bool:
    """Who may play a battle from Telegram. Live: whoever may play Predictions. Preview: only the preview chat and the Passports on
    PREDICTIONS_PREVIEW_MEMBERS (the group never sees a battle in preview)."""
    from app.predictions import battles

    m = battles.mode(settings)
    if m == "live":
        return preview_allows(db, settings, chat_id, user_id)
    if m != "preview":
        return False
    test_chat = str(getattr(settings, "predictions_preview_chat", "") or "").strip()
    if test_chat and str(chat_id) == test_chat:
        return True
    member = service.member_for_tg(db, user_id) if user_id else None
    return member is not None and (member.username or "").lower() in preview_members(settings)


def battle_badge(settings: Any) -> str | None:
    from app.predictions import battles

    return "PREVIEW" if battles.mode(settings) == "preview" else None


def _ny_time(iso: str | None) -> str:
    if not iso:
        return ""
    from app.predictions import battles

    x = datetime.fromisoformat(iso).astimezone(battles.NY)
    h = x.hour - 12 if x.hour > 12 else x.hour
    return f"{h}{'' if x.minute == 0 else f':{x.minute:02d}'} {'pm' if x.hour >= 12 else 'am'}"


def battle_head(q: PredQuestion) -> str:
    w = (q.evidence or {}).get("window") or {}
    if q.kind == "special":
        return f"⚔️ <b>Special Battle · {cards.day_label(q.ref_day)}</b>"
    if w.get("weekend"):
        return f"⚔️ <b>Weekend Battle · {cards.day_label(q.ref_day)} → {cards.day_label(q.settle_day)}</b>"
    return f"⚔️ <b>Market Battle · {cards.day_label(q.ref_day)}</b>"


def battle_window_words(q: PredQuestion) -> str:
    w = (q.evidence or {}).get("window") or {}
    return (f"{_ny_time(w.get('start'))} New York close today → {q.settle_day:%A}'s {_ny_time(w.get('end'))} close")


def battle_caption(db: Session, q: PredQuestion, now: datetime) -> str:
    from app.predictions import battles

    t = service.tallies(db, q)
    total = sum(t.values())
    head = battle_head(q)
    has_usd = any(o["key"] == "usd" for o in q.options)
    if q.status == "open":
        lines = [head, e(q.title), f"🗳 Pick one · change it until 🔒 {when(q.locks_at)} · the split shows then",
                 f"⏱ {e(battle_window_words(q))}", f"👥 {total:,} player{'s' if total != 1 else ''} so far" if total else "👥 Be the first to pick.",
                 "<i>" + ("💵 US Dollar = euro + yen basket, not the DXY index. " if has_usd else "")
                 + "Hyperliquid prices, raw % return. Free XP game, not advice.</i>"]
        return "\n".join(lines)
    if q.status in ("locked", "held"):
        top = max(t, key=lambda k: t[k]) if total else None
        lead = f" · most picked: {battles.emoji_of(q, top)} {e(battles.label_of(q, top))} {t[top] / total:.0%}" if top else ""
        tail = ("Results are being checked by hand (a price failed a check)." if q.status == "held" else
                f"Measuring now · results after {q.settle_day:%A}'s close ({when(q.settles_at)}).")
        return "\n".join([head + " · voting closed", f"👥 {total:,} player{'s' if total != 1 else ''}{lead}", tail])
    return "\n".join([head, battle_result_line(db, q), "<i>Free game for XP. Not financial advice.</i>"])


def void_words(q: PredQuestion) -> str:
    """Why a battle is void, once: the stored reason already starts "Battle void: " (battles.try_settle), so it isn't said twice."""
    why = str(q.void_reason or "").strip().removeprefix("Battle void:").strip()
    return why if not why or why.endswith(".") else why + "."


def battle_result_line(db: Session, q: PredQuestion) -> str:
    from app.predictions import battles

    if q.status == "void":
        return f"Battle void: {e(void_words(q))} No XP for it."
    if q.status != "settled":
        return ""
    res = (q.evidence or {}).get("battle") or {}
    win = res.get("winners") or []
    r = res.get("returns") or {}
    names = " + ".join(f"{battles.emoji_of(q, k)} {e(battles.label_of(q, k))}" for k in win)
    verb = "tie for first" if len(win) > 1 else "wins"
    return f"🏁 {names} {verb} at {r.get(win[0], 0):+.2f}%." if win else ""


def battle_buttons(q: PredQuestion) -> list[list[dict[str, str]]]:
    opts = [{"text": f"{o.get('emoji', '')} {SHORT.get(o['key'], o['label'])}".strip(), "callback_data": f"{PREFIX}b:{q.id}:{o['key']}"}
            for o in q.options]
    rows = [opts[i:i + 3] for i in range(0, len(opts), 3)]
    return rows + battle_info_buttons()


def battle_info_buttons() -> list[list[dict[str, str]]]:
    return [[{"text": "📊 My stats", "callback_data": f"{PREFIX}bs"}, {"text": "ℹ️ Rules", "callback_data": f"{PREFIX}br"}]]


def battle_card(db: Session, settings: Any, q: PredQuestion) -> bytes:
    """The post's image for the battle's state: the vote (or special) card while open, the split card from the lock."""
    from app.predictions import battle_cards as bc

    badge = battle_badge(settings)
    w = (q.evidence or {}).get("window") or {}
    day = cards.day_label(q.ref_day)
    keys = [str(o["key"]) for o in q.options]
    if q.status == "open":
        if q.kind == "special":
            return bc.special_card(keys[0], keys[1], day, _time(service._aware(q.locks_at)), badge=badge, weekend=bool(w.get("weekend")))  # type: ignore[arg-type]
        return bc.vote_card(day, _time(service._aware(q.locks_at)), badge=badge, weekend=bool(w.get("weekend")))  # type: ignore[arg-type]
    t = service.tallies(db, q)
    total = sum(t.values())
    split = {k: (t.get(k, 0) / total if total else 0.0) for k in keys}
    return bc.split_card(day, split, total, badge=badge, results_label=f"results after {q.settle_day:%A}'s close",
                         kind="SPECIAL" if q.kind == "special" else ("WEEKEND" if w.get("weekend") else "DAILY"))


async def battle_announce(db: Session, client: Any, settings: Any, q: PredQuestion, now: datetime) -> bool:
    from app.predictions import battles

    target = battles.chat(settings)
    if not target or q.tg_message_id or q.status != "open":
        return False
    from app.tradingos import autodelete  # the main-chat tidy-up must never delete the battle post

    with autodelete.keep():
        sent = await client.send_photo(target, battle_card(db, settings, q), battle_caption(db, q, now), buttons=battle_buttons(q), html=True)
    q.tg_chat, q.tg_message_id, q.tg_shown, q.tg_edited_at = str(target), int(sent.get("message_id") or 0) or None, 0, now
    db.commit()
    log.info("battles: posted %s to %s as message %s", q.slot, target, q.tg_message_id)
    return True


async def battle_refresh(db: Session, client: Any, settings: Any, q: PredQuestion, now: datetime, force: bool = False) -> bool:
    """Keep the post current: the player count while open (at most once a minute), the split card once at the lock, the result in
    the caption at settlement."""
    if not q.tg_message_id or not q.tg_chat:
        return False
    total = sum(service.tallies(db, q).values())
    post = dict((q.evidence or {}).get("post") or {})
    try:
        if q.status == "open":
            last = service._aware(q.tg_edited_at)
            age = (now - last).total_seconds() if last is not None else None
            if not force and age is not None and (age < rules.TALLY_EDIT_SECONDS or (total == q.tg_shown and age < rules.POST_CHECK_SECONDS)):
                return False
            await client.edit_caption(q.tg_chat, int(q.tg_message_id), battle_caption(db, q, now), buttons=battle_buttons(q), html=True)
        elif not post.get("split_at"):
            await client.edit_photo(q.tg_chat, int(q.tg_message_id), battle_card(db, settings, q), battle_caption(db, q, now),
                                    buttons=battle_info_buttons(), html=True)
            post["split_at"] = now.isoformat()
            post["state"] = q.status
        elif force or post.get("state") != q.status:
            await client.edit_caption(q.tg_chat, int(q.tg_message_id), battle_caption(db, q, now), buttons=battle_info_buttons(), html=True)
            post["state"] = q.status
        else:
            return False
    except Exception as exc:  # noqa: BLE001
        if _gone(exc) and q.status == "open":
            log.warning("battles: post %s of %s no longer exists; it will be posted again while open", q.tg_message_id, q.slot)
            q.tg_message_id, q.tg_edited_at = None, now
            db.commit()
            return False
        if not _unchanged(exc):
            log.warning("battles: post edit of %s failed: %s", q.slot, str(exc)[:200])
            q.tg_edited_at = now
            db.commit()
            return False
    q.tg_shown, q.tg_edited_at = total, now
    q.evidence = {**(q.evidence or {}), "post": post}
    db.commit()
    return True


def battle_stats_popup(db: Session, voter: service.Voter, now: datetime) -> str:
    """The battle My stats pop-up (at most 200 characters): record, accuracy, streak, this week's championship place."""
    from app.predictions import battles, progress

    p = battles.player(db, voter.key)
    if not p["played"]:
        waiting = [q for q in battles.current(db, now) if q.status in ("open", "locked", "held") and service.my_vote(db, q, voter)]
        if waiting:
            mine = service.my_vote(db, waiting[0], voter)
            return (f"⚔️ Your pick is in: {battles.emoji_of(waiting[0], mine.option)} {battles.label_of(waiting[0], mine.option)}. "
                    "Accuracy and your streak show here after the first result.")[:200]
        return "No battles yet: pick a market on today's battle. Accuracy and your streak show here after the first result."
    acc = f"{p['accuracy']:.0%}" if p["accuracy"] is not None else "—"
    ch = battles.championship(db, progress.monday(now.date()))
    me = next((r for r in ch["rows"] if r["voter_key"] == voter.key), None)
    week = f" · this week {me['right']}/{me['played']}, #{me['position']} of {len(ch['rows'])}" if me else ""
    return (f"⚔️ Battles: {p['right']} right of {p['settled']} ({acc}) · streak {p['streak']}, best {p['best_streak']}{week}")[:200]


async def _battle_callback(db: Session, client: Any, settings: Any, cq: dict[str, Any], now: datetime, uid: int, frm: dict[str, Any],
                           chat_id: Any) -> bool:
    from app.predictions import battles

    data = str(cq.get("data") or "")
    if not battles.on(settings) or not battle_allows(db, settings, chat_id, uid):
        await client.answer_callback(cq["id"], "Market Battles aren't open yet.")
        return True
    if tapped_too_fast(uid):
        await client.answer_callback(cq["id"], "One moment: too many taps in a row.")
        return True
    private = ((cq.get("message") or {}).get("chat") or {}).get("type") == "private"
    tu = touch_user(db, frm, private=private)
    db.commit()
    member = service.member_for_tg(db, uid)
    voter = service.Voter(member=member, tg_user_id=None if member else uid)
    parts = data[len(PREFIX):].split(":")
    if parts[0] == "b" and len(parts) == 3:
        q = db.get(PredQuestion, int(parts[1])) if parts[1].isdigit() else None
        if q is None or q.qtype != "battle":
            await client.answer_callback(cq["id"], "That battle no longer exists.")
            return True
        if battles.mode(settings) == "live" and mode(settings) == "live" and not await _in_group(db, client, settings, tu, now):
            await client.answer_callback(cq["id"], f"Join {settings.predictions_group} to play.", alert=True)
            return True
        if member is not None and member.status != "active":
            await client.answer_callback(cq["id"], "This account can't take part.")
            return True
        if member is not None:
            voter.tg_user_id = uid
        try:
            res = service.vote(db, q, voter, parts[2], "telegram", now)
        except service.PredictionError as err:
            msg = "Voting on this battle has closed: your pick stays as it was." if err.status == 409 else str(err)
            await client.answer_callback(cq["id"], msg)
            return True
        verb = "changed to" if res["changed"] else "is"
        pending = "" if member is not None else " XP waits for a Passport link."
        await client.answer_callback(cq["id"], (f"Your pick {verb} {battles.emoji_of(q, res['option'])} {res['label']}. Change it until "
                                                f"{lock_label(q)}. The split shows when voting closes.{pending}")[:200])
        return True
    if parts[0] == "bs":
        await client.answer_callback(cq["id"], battle_stats_popup(db, voter, now), alert=True)
        return True
    if parts[0] == "br":
        await client.answer_callback(cq["id"], battles.TG_RULES[:200], alert=True)
        return True
    await client.answer_callback(cq["id"], "That button has expired.")
    return True
