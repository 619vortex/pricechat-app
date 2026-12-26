"""The "🥝 Kiwi Services" menu in the Price Chat bot (owner, 2026-12-17): one message per member (a photo card with the Kiwi and a
caption), edited in place. Callbacks "svc:*" (64 bytes at most):

  svc:menu          the menu                       svc:o:<key>   open a service (KiwiVPN: its dashboard; others: Coming Soon)
  svc:n:<key>       Notify me on / off             svc:acct      My Account          svc:hist   Usage history
  svc:help          Examples and limits
  svc:act           activate (group check + Passport, the same path as Kiwi VPN)          svc:plus   "Tell me about Kiwi Plus"
  svc:new:ai        AI Assistant: a new chat (forgets the conversation)      svc:m   the menu, from under a result (kept)
  svc:new:docs      Documents: a new document (forgets the last one)         svc:ex:<key>:<i>   send example i of a service
  svc:r:<key>       Try again / Another one: the last input of that service   svc:x:<job id>     cancel a queued job (its owner only)
  svc:sec:<c>:<T>   Company Research follow-up under a report (c: i insiders, h holders, f filings, o overview; T ticker)
  svc:sec:n         Company Research: another company (a new card; the report stays)

Step 2: the AI services (ai, sec, images, audio) open their input screen (app/kiwi/flows.py) for whoever may use them: "available"
for everyone, "preview" for the owner and Kiwi VPN testers only (Coming Soon for everyone else). Any other button leaves the service.

Entry points: /services, /start services, /start services_<src> (a click event with its source), the private /start welcome's
button and the bot menu. Nothing here opens a service that isn't built (registry.HANDLERS) and nothing is sold.
"""

import logging
from datetime import datetime, timedelta
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.kiwi import cards, ledger, registry
from app.models.kiwi import KiwiNotify

logger = logging.getLogger(__name__)

PREFIX = "svc:"
START = "services"
SRC_OK = set("abcdefghijklmnopqrstuvwxyz0123456789_")
MENU_BACK = [{"text": "‹ Vortex AI Services", "callback_data": "svc:menu"}]
NOTIFY_ON = "🔔 Done. You'll get one message when it opens. Nothing else."
NOTIFY_OFF = "🔕 Okay: no message when it opens."
PLUS_TOAST = "✨ Noted. You'll be among the first to hear about Vortex AI Plus."

Kb = list[list[dict[str, str]]]
Screen = tuple[str, str, str, Kb]  # card title, card subtitle, caption (HTML), buttons


def parse_start(payload: str) -> str | None:
    """'services' -> 'start', 'services_promo' -> 'promo'; anything else None."""
    p = (payload or "").strip().lower()
    if p == START:
        return "start"
    n = len(START) + 1
    if p.startswith(START + "_") and 1 <= len(p) - n <= 20 and set(p[n:]) <= SRC_OK:
        return p[n:]
    return None


def start_url(db: Session, src: str) -> str:
    from app.vpn import tg as vpn_tg

    return f"https://t.me/{vpn_tg.bot_name(db)}?start={START}_{src}"


def usable(db: Session, key: str, uid: int) -> bool:
    """Open for this person: the service is available (or in preview and they are a preview user; registry, with its handler) and,
    for KiwiVPN, the bot's VPN is open to them."""
    if not registry.usable_by(db, key, uid):
        return False
    if key == "vpn":
        from app.vpn import tg as vpn_tg

        return vpn_tg.open_for(db, uid)
    return True


def _notified(db: Session, uid: int) -> set[str]:
    return set(db.scalars(select(KiwiNotify.service).where(KiwiNotify.tg_user_id == uid, KiwiNotify.notified_at.is_(None))))


# --- screens -------------------------------------------------------------------------------------------------------------


def limit_of(db: Session, key: str) -> str:
    """"10 a day", "50 GB a month"."""
    if key == "vpn":
        from app.vpn import tg as vpn_tg

        return f"{vpn_tg.cap_gb(db)} GB a month"
    return ledger.limit_text(db, key)


def queue_word(q: dict[str, Any] | None) -> str:
    """"" when a request would start at once, else "2 waiting" / "busy" / "short pause"."""
    if not q:
        return ""
    if q["paused"]:
        return "short pause"
    return f"{q['waiting']} waiting" if q["waiting"] else ("busy" if q["working"] else "")


def _line(db: Session, key: str, limits: bool, queues: dict[str, dict[str, Any]] | None = None) -> str:
    s = registry.BY_KEY[key]
    n = limit_of(db, key) if limits else ""
    q = queue_word((queues or {}).get(registry.KINDS.get(key, "")))
    return f"{s.emoji} <b>{escape(s.name)}</b>: {escape(s.short)}" + (f" · {n}" if n else "") + (f" · ⏳ {q}" if q else "")


def help_screen(db: Session, uid: int) -> Screen:
    """Examples and limits: for each service that works for this person, what to send and how much a day."""
    lines = ["📖 <b>Examples and limits</b>", "Free for Price Chat members. Limits reset at 00:00 UTC. A request that fails uses nothing."]
    for k in registry.TOOLS:
        if usable(db, k, uid):
            s = registry.BY_KEY[k]
            lines += ["", f"{s.emoji} <b>{escape(s.name)}</b> · {limit_of(db, k)}", f"<i>{escape(s.example)}</i>"]
    if len(lines) == 2:
        lines += ["", "Nothing is open yet."]
    return "Examples and limits", "What to send, and how much", "\n".join(lines), [MENU_BACK]


def menu_screen(db: Session, uid: int) -> Screen:
    from app.kiwi import jobs

    queues = jobs.queue_state(db)
    ready = [k for k in registry.TOOLS if usable(db, k, uid)]
    later = [k for k in registry.TOOLS if k not in ready]
    btn = [{"text": registry.label(k, "available" if k in ready else "soon"), "callback_data": f"svc:o:{k}"} for k in ready + later]
    kb = [btn[i:i + 2] for i in range(0, len(btn), 2)] + [[
        {"text": "📖 Examples and limits", "callback_data": "svc:help"}, {"text": "👤 My Account", "callback_data": "svc:acct"}]]
    return ("Vortex AI Services", "One account · Price Chat members",
            "🌀 <b>Vortex AI Services</b>\nFree for Price Chat members. Your Telegram is your account.\n"
            + ("\n🟢 <b>Available</b>\n" + "\n".join(_line(db, k, True, queues) for k in ready) + "\n" if ready else "")
            + ("\n🟡 <b>Upcoming</b>\n" + "\n".join(_line(db, k, False) for k in later) + "\n" if later else "")
            + ("\n⏱ No queue right now.\n" if any(k in registry.KINDS for k in ready) and not any(
                queue_word(queues.get(registry.KINDS.get(k, ""))) for k in ready) else "")
            + "\n" + ("Tap a green one to start. " if ready else "") + ("Tap a yellow one to hear when it opens." if later else ""), kb)


def soon_screen(db: Session, key: str, uid: int) -> Screen:
    s = registry.BY_KEY[key]
    when = "🟡 Upcoming"
    limit = limit_of(db, key)
    on = key in _notified(db, uid)
    lines = [f"{s.emoji} <b>{escape(s.name)}</b> · {when}", escape(s.line)]
    if s.next:
        lines.append("It's the next Vortex AI service to open, for Price Chat members first.")
    else:
        lines.append("It opens to Price Chat members first.")
    if limit and key != "vpn":
        lines.append(f"Starting limit: {limit}.")
    lines.append("🔔 You'll get one message when it opens." if on else "Want a message when it's ready?")
    btn = {"text": "🔕 Stop the alert", "callback_data": f"svc:n:{key}"} if on else {"text": "🔔 Notify me", "callback_data": f"svc:n:{key}"}
    return s.name, "Upcoming", "\n".join(lines), [[btn], MENU_BACK]


def join_screen() -> Screen:
    from app.vpn import community

    url = community.join_url() or "https://t.me/thepricechat"
    return ("Vortex AI Services", "For Price Chat members",
            "🌀 <b>Vortex AI Services</b> are for Price Chat members.\nJoin the group, then tap Check.",
            [[{"text": "Join Price Chat", "url": url}], [{"text": "✅ I've joined", "callback_data": "svc:act"}], MENU_BACK])


def _gb(b: float) -> str:
    return f"{b / ledger.GB:.1f}"


def account_screen(db: Session, uid: int, now: datetime | None = None) -> Screen:
    from app.vpn import service as vpn
    from app.vpn import tg as vpn_tg

    now = now or utcnow()
    member = vpn_tg.member_of(db, uid)
    if member is None:
        return ("My Account", "Activate in one tap",
                "👤 <b>My Account</b>\nNot activated yet. One tap makes your Price Chat Passport from this Telegram account "
                "(for Price Chat members).\nPlan: Member",
                [[{"text": "✅ Activate", "callback_data": "svc:act"}], MENU_BACK])
    plan = ledger.plan_name(db, member)
    lines = ["👤 <b>My Account</b>", "Price Chat Passport · linked to this Telegram", f"Plan: {escape(plan)}", ""]
    acct = vpn_tg._account(db, member)
    if acct is not None:
        lines.append(f"🛡️ Vortex VPN: {_gb(vpn.account_usage(db, acct.id, now))} of {vpn_tg.cap_gb(db)} GB this month")
    elif usable(db, "vpn", uid):
        lines.append("🛡️ Vortex VPN: not set up yet")
    soon = False
    for k in registry.TOOLS:
        if k == "vpn":
            continue
        s = registry.BY_KEY[k]
        if usable(db, k, uid):
            chk = ledger.check(db, member, k, 0, now)
            when = {"day": "today", "week": "this week", "month": "this month"}.get(chk.get("period") or "day", "today")
            lines.append(f"{s.emoji} {s.name}: {int(chk['remaining']):d} of {chk['limit']} left {when}" if chk["limit"] is not None
                         else f"{s.emoji} {s.name}: not included in your plan")
        else:
            soon = True
    if soon:
        lines.append("🟡 More services: upcoming")
    days = ledger.member_days(db, member.id, 7, now)
    used = " · ".join(f"{n} {registry.BY_KEY[k].name if k != 'vpn' else 'VPN'} day{'s' if n != 1 else ''}"
                      for k, n in sorted(days.items(), key=lambda kv: -kv[1]))
    lines += ["", f"🕘 Last 7 days: {used or 'no use yet'}"]
    alerts = [registry.BY_KEY[k].name for k in registry.TOOLS if k in _notified(db, uid)]
    if alerts:
        lines.append(f"🔔 Alerts on: {', '.join(alerts)}")
    return ("My Account", f"Price Chat Passport · {plan}", "\n".join(lines),
            [[{"text": "🕘 Usage history", "callback_data": "svc:hist"}], MENU_BACK])


def history_screen(db: Session, uid: int, now: datetime | None = None) -> Screen:
    from app.vpn import tg as vpn_tg

    member = vpn_tg.member_of(db, uid)
    back = [{"text": "‹ My Account", "callback_data": "svc:acct"}]
    if member is None:
        return account_screen(db, uid, now)
    lines = ["🕘 <b>Usage history</b> · last 7 days"]
    for day, services, jobs in ledger.member_history(db, member.id, 7, now):
        what = " · ".join(f"{registry.BY_KEY[s].emoji} {registry.BY_KEY[s].name}" for s in services) or "—"
        lines.append(f"{day:%a} {day.day} {day:%b} · {what}" + (f" · {jobs} finished" if jobs else ""))
    lines.append("Only days you really used a service count: opening a menu doesn't.")
    return "Usage history", "Last 7 days", "\n".join(lines), [back]


def _in(delta: timedelta) -> str:
    h = delta.total_seconds() / 3600
    if h < 1:
        return f"{max(1, int(delta.total_seconds() // 60))} min"
    if h < 48:
        return f"{int(round(h))} h"
    return f"{int(round(h / 24))} days"


def limit_screen(db: Session, key: str, chk: dict[str, Any], now: datetime | None = None) -> Screen:
    """The allowance is used up (V.limit): when it comes back, and an opt-in to hear about Kiwi Plus (an interest event only)."""
    now = now or utcnow()
    s = registry.BY_KEY[key]
    period = chk.get("period") or "day"
    which = {"day": "today", "week": "this week", "month": "this month"}[period]
    reset = datetime.fromisoformat(chk["reset_at"]) if chk.get("reset_at") else now
    when = "at 00:00 UTC" if period == "day" else f"on {reset:%A} {reset.day} {reset:%b} at 00:00 UTC"
    title = {"day": "See you tomorrow", "week": "See you next week", "month": "See you next month"}[period]
    caption = (f"{s.emoji} That's all your {escape(s.unit)} for {which} ({chk.get('limit')} of {chk.get('limit')} used).\n"
               f"They're back {when} (in {_in(reset - now)}).\n"
               "Vortex AI Plus with higher limits is coming. Want to hear first?")
    return (title, {"day": "Daily", "week": "Weekly", "month": "Monthly"}[period] + " allowance used", caption,
            [[{"text": "✨ Tell me about Vortex AI Plus", "callback_data": "svc:plus"}], MENU_BACK])


# --- sending -----------------------------------------------------------------------------------------------------------


async def _show(client: Any, chat_id: int, mid: int | None, screen: Screen, photo: bool) -> None:
    """Edit the menu message in place (new card + caption + buttons). A text message (KiwiVPN's) can't become a photo: it is
    replaced by a new photo message."""
    title, sub, caption, kb = screen
    png = cards.screen_card(title, sub)
    if mid is not None and photo:
        try:
            await client.edit_photo(chat_id, mid, png, caption, kb, html=True)
            return
        except Exception as e:  # noqa: BLE001 - "not modified": already right
            if "not modified" in str(e).lower():
                return
            raise
    if mid is not None:
        try:
            await client.delete_message(chat_id, mid)
        except Exception:  # noqa: BLE001 - too old to delete: the new message still comes
            pass
    await client.send_photo(chat_id, png, caption, kb, html=True)


async def open_menu(db: Session, client: Any, chat_id: int, uid: int, src: str = "command") -> None:
    """Sends the Kiwi Services menu (private chats only) and records the click with its source and the view."""
    if int(chat_id) != int(uid):
        return
    ledger.event(db, "click", uid, service="services", src=src)
    ledger.event(db, "view", uid, service="services", src=src)
    db.commit()
    await _show(client, chat_id, None, menu_screen(db, uid), False)


async def group_reply(db: Session, client: Any, chat_id: int, reply_to: int | None = None) -> None:
    """/services in a group: one line and a button that opens the bot privately."""
    await client.send_message(chat_id, "🌀 <b>Vortex AI Services</b> for Price Chat members: open them in a private chat with me.",
                              [[{"text": "🌀 Explore Services", "url": start_url(db, "group")}]], html=True, reply_to=reply_to)


async def handle_callback(db: Session, client: Any, cq: dict[str, Any]) -> None:
    from app.security.rate_limit import LIMITS
    from app.vpn import tg as vpn_tg

    user = cq.get("from") or {}
    uid = int(user.get("id") or 0)
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    parts = str(cq.get("data") or "")[len(PREFIX):].split(":")
    if not uid or chat.get("type") != "private" or int(chat.get("id") or 0) != uid or not registry.open_for(db, uid):
        await client.answer_callback(cq.get("id"), "")
        return
    if LIMITS["kiwi_tg"].hit(str(uid)) is not None:
        await client.answer_callback(cq.get("id"), "One moment, please.")
        return
    chat_id, mid, photo = chat["id"], msg.get("message_id"), bool(msg.get("photo"))
    key = parts[1] if len(parts) > 1 else ""
    if parts[0] in ("new", "m", "r"):  # a button under a result (a picture too): the result stays, a new card comes below it
        mid = None
    if parts[0] == "m":
        parts = ["menu"]
    toast = ""
    if parts[0] in ("x", "r", "ex"):  # Cancel a queued job, Try again, an example: messages of their own, never the card
        from app.kiwi import flows

        if parts[0] == "x":
            await client.answer_callback(cq.get("id"), await flows.cancel(db, client, chat_id, uid, key, msg.get("message_id")))
            return
        if key in registry.KINDS and usable(db, key, uid):
            await client.answer_callback(cq.get("id"), "")
            if parts[0] == "r":
                done = await flows.retry(db, client, chat_id, uid, key)
            else:
                i = parts[2] if len(parts) > 2 else ""
                done = i.isdigit() and await flows.example(db, client, chat_id, uid, key, int(i))
            if not done:  # nothing in memory to repeat (the session ended): the service's card, as a new message
                await _show(client, chat_id, None, flows.open_screen(db, uid, key), False)
            return
        parts = ["menu"]
    if parts[0] == "o" and key == "vpn" and usable(db, "vpn", uid):
        await client.answer_callback(cq.get("id"), "")
        if mid is not None:
            try:
                await client.delete_message(chat_id, mid)  # the VPN dashboard takes the menu's place
            except Exception:  # noqa: BLE001
                pass
        await vpn_tg.open_dashboard(db, client, chat_id, uid, "services")
        return
    if parts[0] == "sec":  # under a research report or its chart: both stay, the next part comes below
        mid = None
    if not (parts[0] == "o" and key in registry.KINDS) and parts[0] not in ("new", "sec"):
        from app.kiwi import flows

        flows.leave(uid)  # any other button leaves an AI service (and forgets its chat)
    if parts[0] == "o" and key in registry.KINDS and usable(db, key, uid):
        from app.kiwi import flows

        ledger.event(db, "view", uid, service=key, src="menu")
        screen = flows.open_screen(db, uid, key)
    elif parts[0] == "sec" and usable(db, "sec", uid):
        from app.kiwi import flows

        screen = await flows.sec_button(db, client, chat_id, uid, parts[1:])
    elif parts[0] == "new" and key in ("ai", "docs", "stocks", "research") and usable(db, key, uid):
        from app.kiwi import flows

        screen = flows.new_screen(db, uid, key)
        toast = "🆕 New chat" if key == "ai" else ""
    elif parts[0] == "o" and key in registry.TOOLS:
        ledger.event(db, "view", uid, service=key, src="menu")
        screen = soon_screen(db, key, uid)
    elif parts[0] == "n" and key in registry.TOOLS:
        toast, screen = _toggle(db, uid, key)
    elif parts[0] == "help":
        screen = help_screen(db, uid)
    elif parts[0] == "acct":
        screen = account_screen(db, uid)
    elif parts[0] == "hist":
        screen = history_screen(db, uid)
    elif parts[0] == "act":
        if LIMITS["vpn_tg_activate"].hit(str(uid)) is not None:
            await client.answer_callback(cq.get("id"), "One moment, please.")
            return
        got = await vpn_tg.passport_for(db, client, uid, user)
        if got is None:
            screen = join_screen()
            toast = "Not in the group yet." if photo else ""
        elif isinstance(got, str):
            await client.answer_callback(cq.get("id"), got[:200], alert=True)
            return
        else:
            new = ledger.event_once(db, "registered", uid, got.id, src="services")
            db.commit()
            toast = "✅ Your account is ready" if new else ""
            screen = account_screen(db, uid)
    elif parts[0] == "plus":
        member = vpn_tg.member_of(db, uid)
        ledger.event_once(db, "plus_interest", uid, member.id if member else None)
        toast, screen = PLUS_TOAST, None
    else:
        screen = menu_screen(db, uid)
    db.commit()
    await client.answer_callback(cq.get("id"), toast)
    if screen is not None:
        await _show(client, chat_id, mid, screen, photo)


def _toggle(db: Session, uid: int, key: str) -> tuple[str, Screen]:
    if registry.available(db, key):
        return "It's open now.", soon_screen(db, key, uid) if key != "vpn" else menu_screen(db, uid)
    row = db.scalar(select(KiwiNotify).where(KiwiNotify.tg_user_id == uid, KiwiNotify.service == key))
    if row is None:
        db.add(KiwiNotify(tg_user_id=uid, service=key, created_at=utcnow()))
        ledger.event(db, "notify_on", uid, service=key)
        toast = NOTIFY_ON
    elif row.notified_at is None:
        db.delete(row)
        ledger.event(db, "notify_off", uid, service=key)
        toast = NOTIFY_OFF
    else:
        toast = "You were already told it opened."
    db.flush()
    return toast, soon_screen(db, key, uid)
