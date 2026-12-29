"""The daily promo in the community group (job vpn.promo, owner 2026-12-17).

One post a day at most, whatever it promotes: the guard (ex_settings "vpn_promo", the UTC day) is global, so when more
"Kiwi Services" slots are registered (AI assistant, stock analysis, ...) they take turns and never add a second post.
Only the Kiwi VPN slot exists today. A slot is: a title, a few example lines, a numbers provider (real counts only, from
the database), a caption, and a button (its text and /start payload).

Live (the community group) as soon as KIWI_SERVICES_MODE or VPN_TELEGRAM_MODE is live; else preview (the owner's private chat) if either
is; else nothing. What is named as open really is: KiwiVPN only while VPN_TELEGRAM_MODE is live, an AI service only while it is public.
How often (owner 2026-12-19: every 24 hours; Admin › Kiwi Services): promo.every_days, 1 by default, 0 = paused.
VPN_PROMO_MIN_USERS (default 10): fewer genuine registered members than this and the card shows no numbers at all; VPN_PROMO_MIN_ACTIVE
(default 5): fewer genuine users today and "used today" is left out. Never a zero, never a made-up figure. Genuine = what the admin
counts: the owner, testers and review seats are never in it (app/vpn/launch.py internal()).

Kiwi Services (KIWI_SERVICES_MODE not off, 2026-12-17): the "services" slot ("Explore Kiwi Services", button "🥝 Explore
Services") joins the rotation. A slot is eligible only when its service is available (the services slot always is, in the
group once Kiwi Services is live, in the owner's preview while it's in preview). No post on the rest days (none by default,
Admin › Kiwi Services). Each slot has eight caption variants; the exact same caption is never posted twice within 14 days (if
every caption of every eligible slot was, nothing is posted that day; with eight variants and alternating slots that doesn't happen,
tests/test_kiwi_promo_20261217.py simulates 60 days).

Step 2 (owner 2026-12-17: "one promotional post per day, alternating between VPN and AI services"): the days alternate between the
KiwiVPN slot and an AI day. The AI day is the "ai" slot ("Kiwi AI", button "🥝 Explore Services") only while at least one AI service
is PUBLIC ("available"; a preview service is never promoted) and it names only those; until then the AI day is the Explore Kiwi
Services slot (KiwiVPN open, the rest coming). The numbers become Kiwi's: registered Kiwi accounts in the
group and members who genuinely used any Kiwi service today (app/kiwi/ledger.py). Still one post a day in total.
With KIWI_SERVICES_MODE=off everything is exactly the VPN-only promo above.
"""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app import brand
from app.config.settings import get_settings
from app.db.base import utcnow

logger = logging.getLogger(__name__)

STATE_KEY = "vpn_promo"
WINDOW_HOURS = 3  # posts from VPN_PROMO_UTC_HOUR until this many hours later; missed: tomorrow


@dataclass
class Slot:
    key: str
    title: str  # big words on the card
    subtitle: str
    lines: Callable[[Session], list[str]]  # the examples / facts under it (true for today's setup)
    numbers: Callable[[Session], list[tuple[str, str]]]  # (value, label) from real data; [] = none shown
    caption: Callable[[Session], str]
    button: str
    start: str  # /start payload of the button
    extra: dict[str, Any] = field(default_factory=dict)


def _vpn_lines(db: Session) -> list[str]:
    import re

    from app.vpn import tg

    where = re.sub(r"[\U0001F1E6-\U0001F1FF]{2} ", "", tg.countries_line(db))  # flags don't draw in the card's font
    return [x for x in (f"{tg.cap_gb(db)} GB a month" + (f" · {where}" if where else ""), "Windows · Android · iPhone",
                        "Sign in with your Telegram account") if x]


def vpn_numbers(db: Session, now: datetime | None = None) -> list[tuple[str, str]]:
    """Registered members (Kiwi VPN accounts of members in the group) and accounts that really used the VPN today (a handshake or new
    bytes seen by the sync), both genuine only; each shown only from its floor up."""
    from app.vpn import launch

    reg = launch.registered(db)["eligible"]
    if reg < min_users():
        return []
    out = [(f"{reg:,}", "members registered")]
    dau = launch.active_users(db, 1, now)
    if dau >= min_active():
        out.append((f"{dau:,}", "used Vortex VPN today"))
    return out


def min_users() -> int:
    return max(1, int(getattr(get_settings(), "vpn_promo_min_users", 10) or 1))


def min_active() -> int:
    return max(1, int(getattr(get_settings(), "vpn_promo_min_active", 5) or 1))


def _vpn_caption(db: Session) -> str:
    from app.vpn import tg

    where = tg.countries_line(db)
    return ("🛡️ <b>Vortex VPN</b> for Price Chat members\n"
            + " · ".join(x for x in (f"{tg.cap_gb(db)} GB every month", where) if x) + " · Windows, Android and iPhone\n"
            "Tap Get VPN: your Telegram account is your sign-in.")


def kiwi_numbers(db: Session, now: datetime | None = None) -> list[tuple[str, str]]:
    """Kiwi Services numbers: registered Kiwi accounts of members in the group, and members who genuinely used any Kiwi service
    today (Kiwi days ∪ VPN days). Same min-users rule; nothing shown when there's nothing real to show."""
    from app.kiwi import ledger

    reg = ledger.registered(db)["eligible"]
    if reg < min_users():
        return []
    out = [(f"{reg:,}", "members registered")]
    dau = ledger.active_members(db, 1, now)
    if dau >= min_active():
        out.append((f"{dau:,}", "used Vortex AI today"))
    return out


def _services_lines(db: Session) -> list[str]:
    return [f"{w} · {st}" for w, st in services_rows(db)]


def services_rows(db: Session) -> list[tuple[str, str]]:
    """(words, state) for the card: what is open now, what opens next, the rest as coming soon. Never an unavailable one as open."""
    from app.kiwi import registry

    st = registry.statuses(db)
    tools = [registry.BY_KEY[k] for k in registry.TOOLS]
    rows = [(s.name, "open now") for s in tools if st[s.key] == "available"]
    rows += [(s.name, "coming next") for s in tools if st[s.key] != "available" and s.next]
    rest = [s.name for s in tools if st[s.key] != "available" and not s.next]
    if rest:
        rows.append((", ".join(rest[:2]) + (" and more" if len(rest) > 2 else ""), "upcoming"))
    return rows


def _open_names(db: Session) -> str:
    from app.kiwi import registry

    names = [registry.BY_KEY[k].name for k in registry.TOOLS if registry.available(db, k)]
    if not names:
        return "Nothing is open yet"
    return (" and ".join(names)) + (" are" if len(names) > 1 else " is") + " open now"


def _services_caption(db: Session) -> str:
    return CAPTIONS["services"][0](db)


def ai_public(db: Session) -> list[str]:
    """The AI services open to everyone, in the menu's order (never a preview one)."""
    from app.kiwi import registry

    return [k for k in registry.TOOLS if k in registry.KINDS and registry.available(db, k)]


def _ai_names(db: Session) -> str:
    from app.kiwi import registry

    names = [registry.BY_KEY[k].name for k in ai_public(db)]
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else (names[0] if names else "")


def _ai_open(db: Session) -> str:
    return _ai_names(db) + (" are" if len(ai_public(db)) > 1 else " is") + " open now"


def _ai_first(db: Session) -> str:
    from app.kiwi import registry

    keys = ai_public(db)
    return registry.BY_KEY[keys[0]].name if keys else ""


def _ai_lines(db: Session) -> list[str]:
    from app.kiwi import registry

    return [f"{registry.BY_KEY[k].name} · open now" for k in ai_public(db)]


def _ai_rows(db: Session) -> list[tuple[str, str]]:
    from app.kiwi import registry

    return [(registry.BY_KEY[k].name, "open now") for k in ai_public(db)]


def _ai_caption(db: Session) -> str:
    return CAPTIONS["ai"][0](db)


def _next_line(db: Session) -> str:
    """"; Company Research opens next" while the service marked next isn't public; else nothing."""
    from app.kiwi import registry

    nxt = [registry.BY_KEY[k].name for k in registry.TOOLS if registry.BY_KEY[k].next and not registry.available(db, k)]
    return f"; {nxt[0]} opens next" if nxt else ""


SLOTS: dict[str, Slot] = {
    "vpn": Slot("vpn", brand.VPN, "for Price Chat members", _vpn_lines, vpn_numbers, _vpn_caption, "🛡️ Get VPN", "vpn_promo"),
    "services": Slot("services", f"Explore {brand.AI_SERVICES}", "Your Price Chat toolkit", _services_lines, kiwi_numbers, _services_caption,
                     "🌀 Explore Services", "services_promo"),
    "ai": Slot("ai", brand.AI, "Now in the bot for members", _ai_lines, kiwi_numbers, _ai_caption, "🌀 Explore Services", "services_ai"),
}
GROUPS = (("vpn",), ("ai", "services"))  # the days alternate: KiwiVPN, then the AI day (Kiwi AI once public, else Explore Services)


def _where(db: Session) -> str:
    from app.vpn import tg

    return tg.countries_line(db) or "our servers"


# Eight caption variants per slot (Kiwi Services on). Plain facts from the database only; the numbers line is added under them. The AI
# slot names only services that are public right now (ai_public), so it can never call an unavailable one working.
CAPTIONS: dict[str, list[Callable[[Session], str]]] = {
    "vpn": [
        lambda db: ("🛡️ <b>Vortex VPN</b> · Private browsing in 2 taps\n"
                    f"Set up on your phone in under a minute: {_where(db)}, {_cap(db)} GB every month for Price Chat members."),
        lambda db: ("🛡️ <b>Vortex VPN</b> · Hotel Wi-Fi? Covered.\n"
                    "Switch it on before you log in anywhere public. Windows, Android and iPhone."),
        lambda db: ("🛡️ <b>Vortex VPN</b> · Your Telegram is your sign-in\n"
                    f"No new password, no app account. {_cap(db)} GB a month · {_where(db)}."),
        lambda db: ("🛡️ <b>Vortex VPN</b> · Public Wi-Fi, private you\n"
                    f"Cafés, airports, hotels: switch it on and browse in private. {_cap(db)} GB every month for Price Chat members."),
        lambda db: ("🛡️ <b>Vortex VPN</b> · Set up in a minute\n"
                    f"Tap Get VPN, pick your device and you're done. Servers in {_where(db)}."),
        lambda db: ("🛡️ <b>Vortex VPN</b> · One account for phone and PC\n"
                    f"Windows, Android and iPhone with the same Telegram sign-in. {_cap(db)} GB a month included."),
        lambda db: ("🛡️ <b>Vortex VPN</b> · Made for Price Chat members\n"
                    f"No new password to remember: your Telegram account signs you in. Servers in {_where(db)}."),
        lambda db: ("🛡️ <b>Vortex VPN</b> · Browse privately wherever you are\n"
                    f"Servers in {_where(db)} and {_cap(db)} GB every month. Tap Get VPN to start."),
    ],
    "services": [
        lambda db: ("🌀 <b>Explore Vortex AI Services</b> · Your Price Chat toolkit\n"
                    f"{_open_names(db)}{_next_line(db)}. One account: your Telegram."),
        lambda db: ("🌀 <b>Vortex AI Services</b> · One account, every tool\n"
                    f"{_open_names(db)}. More tools are on the way: tap Notify me on the ones you want."),
        lambda db: ("🌀 <b>Vortex AI Services</b> · Built for Price Chat members\n"
                    f"{_open_names(db)}. Open the menu to try it, see your account and choose which new tools you hear about first."),
        lambda db: ("🌀 <b>Vortex AI Services</b> · Your toolkit in Telegram\n"
                    f"{_open_names(db)}. Tap Explore Services to see what's ready and what's coming."),
        lambda db: ("🌀 <b>Vortex AI Services</b> · No new app to install\n"
                    f"Everything runs right here in the bot. {_open_names(db)}."),
        lambda db: ("🌀 <b>Vortex AI Services</b> · Pick what you hear about\n"
                    "Tap Notify me on a tool that's coming and get one message when it opens. Nothing else."),
        lambda db: ("🌀 <b>Vortex AI Services</b> · One sign-in for everything\n"
                    f"Your Telegram account is your Vortex AI account. {_open_names(db)}."),
        lambda db: ("🌀 <b>Vortex AI Services</b> · Built step by step\n"
                    f"Each tool opens only when it really works. {_open_names(db)}; more are on the way."),
    ],
    "ai": [
        lambda db: f"🌀 <b>Vortex AI</b> · Now in the bot\n{_ai_open(db)} for Price Chat members. Tap Explore Services to try it.",
        lambda db: f"🌀 <b>Vortex AI</b> · Right inside Telegram\nNo new app, no new account: {_ai_names(db)} work in a private chat with the bot.",
        lambda db: f"🌀 <b>Vortex AI</b> · Running on our own hardware\n{_ai_names(db)}, processed on Price Chat's own GPU.",
        lambda db: f"🌀 <b>Vortex AI</b> · A daily allowance for every member\n{_ai_names(db)}: see what's left any time under My Account.",
        lambda db: f"🌀 <b>Vortex AI</b> · Try it in a minute\nOpen Explore Services, pick {_ai_first(db)} and send your first request.",
        lambda db: f"🌀 <b>Vortex AI</b> · Your Telegram is your sign-in\n{_ai_names(db)} with the same account you use across the bot.",
        lambda db: (f"🌀 <b>Vortex AI</b> · Private by design\nWhat you ask is deleted minutes after the answer arrives. {_ai_open(db)}."),
        lambda db: f"🌀 <b>Vortex AI</b> · New in Vortex AI Services\n{_ai_open(db)}. More tools open only when they really work.",
    ],
}
REPEAT_DAYS = 14
DEFAULT_REST_DAYS: list[int] = []  # every day (Monday = 0); owner 2026-12-19: once every 24 hours


def _cap(db: Session) -> int:
    from app.vpn import tg

    return tg.cap_gb(db)


def services_on() -> bool:
    from app.kiwi import registry

    return registry.mode() != "off"


def eligible(db: Session, key: str, promo_mode: str) -> bool:
    """vpn: only while KiwiVPN is available. services: Kiwi Services live (the group), or in preview while the promo previews too."""
    from app.kiwi import registry

    if key == "vpn":
        return not services_on() or registry.available(db, "vpn") or (promo_mode == "preview" and registry.status(db, "vpn") == "preview")
    if key in ("services", "ai"):
        m = registry.mode()
        if key == "ai" and not ai_public(db):  # only PUBLIC AI services are ever promoted
            return False
        if m == "live":
            return any(registry.available(db, k) for k in registry.TOOLS)  # never a post that says nothing is open
        return m == "preview" and promo_mode == "preview"
    return False


def rest_days(db: Session) -> list[int]:
    from app.kiwi import registry

    days = (registry.stored(db).get("promo") or {}).get("rest_days")
    return [int(d) for d in days if 0 <= int(d) <= 6] if isinstance(days, list) else list(DEFAULT_REST_DAYS)


def every_days(db: Session) -> int:
    """Days between two posts (Admin): 1 = daily, 0 = paused."""
    from app.kiwi import registry

    n = (registry.stored(db).get("promo") or {}).get("every_days", 1)
    return n if isinstance(n, int) and 0 <= n <= 30 else 1


def _numbers_line(numbers: list[tuple[str, str]]) -> str:
    if not numbers:
        return ""
    return "\n👥 " + " · ".join(f"{v} {label}" for v, label in numbers)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def choose(db: Session, promo_mode: str, now: datetime | None = None) -> tuple[Slot, str, list[tuple[str, str]], int] | None:
    """Kiwi Services on: the next eligible slot after the last one posted, with its least recently used caption variant whose full
    text (numbers included) wasn't posted in the last 14 days. None when every eligible caption was."""
    now = now or utcnow()
    st = _state(db).value or {}
    recent = {h["hash"] for h in st.get("captions") or [] if h.get("day", "") >= (now.date() - timedelta(days=REPEAT_DAYS - 1)).isoformat()}
    used_at: dict[str, str] = {f"{h['slot']}:{h['variant']}": h.get("day", "") for h in st.get("captions") or []}
    last = st.get("slot")
    groups = GROUPS[::-1] if last in GROUPS[0] else GROUPS  # after a KiwiVPN day the AI day, and the other way round
    keys = [k for g in groups for k in g]
    if last == "ai" and not eligible(db, "vpn", promo_mode):  # without a KiwiVPN day the other two take turns
        keys = ["services", "ai"]
    for key in keys:
        if not eligible(db, key, promo_mode):
            continue
        slot = SLOTS[key]
        numbers = kiwi_numbers(db, now)
        order = sorted(range(len(CAPTIONS[key])), key=lambda i: (used_at.get(f"{key}:{i}", ""), i))
        for i in order:
            text = CAPTIONS[key][i](db) + ("" if key == "vpn" else "\n👉 /services") + _numbers_line(numbers)
            if _hash(text) not in recent:
                return slot, text, numbers, i
    return None


def mode() -> str:
    from app.kiwi import registry
    from app.vpn import tg

    on = {registry.mode(), tg.mode()}
    return "live" if "live" in on else "preview" if "preview" in on else "off"


def _state(db: Session) -> Any:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, STATE_KEY)
    if row is None:
        row = ExSetting(key=STATE_KEY, value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def pick(db: Session) -> Slot:
    """The next eligible slot after yesterday's (they take turns); with one, always it."""
    keys = [k for k in SLOTS if eligible(db, k, mode())] or ["vpn"]
    last = (_state(db).value or {}).get("slot")
    return SLOTS[keys[(keys.index(last) + 1) % len(keys)] if last in keys else keys[0]]


def build(db: Session, slot: Slot | None = None, caption: str | None = None,
          numbers: list[tuple[str, str]] | None = None) -> tuple[bytes, str, list[list[dict[str, str]]], Slot, list[tuple[str, str]]]:
    from app.vpn import tg

    slot = slot or pick(db)
    numbers = slot.numbers(db) if numbers is None else numbers
    buttons = [[{"text": slot.button, "url": f"https://t.me/{tg.bot_name(db)}?start={slot.start}"}]]
    from app.kiwi import cards  # one template for every Kiwi promo card: #00e58f, the canonical Kiwi on its disc

    if slot.key == "services":
        png = cards.promo_card(slot.title, slot.subtitle, numbers, services_rows(db), "Tap “Explore Services” below")
    elif slot.key == "ai":
        png = cards.promo_card(slot.title, slot.subtitle, numbers, _ai_rows(db), "Tap “Explore Services” below")
    else:
        png = cards.promo_card("Vortex VPN", slot.subtitle, numbers, [(x, "") for x in slot.lines(db)],
                               f"Tap “{slot.button.split(' ', 1)[-1]}” below")
    return png, caption if caption is not None else slot.caption(db), buttons, slot, numbers


async def run(db: Session, client: Any, now: datetime | None = None) -> str:
    """vpn.promo: at most one post per UTC day (saved before sending; a failed send clears it so the next run tries again)."""
    from app import alerts
    from app.vpn import launch

    now = now or utcnow()
    m = mode()
    if m == "off":
        return "off"
    hour = int(getattr(get_settings(), "vpn_promo_utc_hour", 14))
    state = _state(db)
    today = now.date().isoformat()
    last = str((state.value or {}).get("day") or "")
    if last == today and (state.value or {}).get("mode") == m:  # a preview to the owner doesn't use up the group's day
        db.commit()
        return "already posted today"
    every = every_days(db)
    if not every:
        db.commit()
        return "paused in Admin"
    if last and (state.value or {}).get("mode") == m and (now.date() - date.fromisoformat(last)).days < every:
        db.commit()
        return f"every {every} days: not yet"
    if not hour <= now.hour < hour + WINDOW_HOURS:
        db.commit()
        return f"waiting for {hour:02d}:00 UTC"
    from app.vpn import community

    chat = community.group() if m == "live" else alerts.owner_chat(db)
    if not chat:
        db.commit()
        return "no owner chat to preview in (Admin › Settings › Owner alerts)"
    variant = None
    if services_on():
        if now.weekday() in rest_days(db):
            db.commit()
            return "rest day: no post"
        got = choose(db, m, now)
        if got is None:
            db.commit()
            return "every caption was posted in the last 14 days: no post today"
        slot, text, nums, variant = got
        png, caption, buttons, slot, numbers = build(db, slot, text, nums)
    else:
        png, caption, buttons, slot, numbers = build(db)
    before = dict(state.value or {})
    new = {**before, "day": today, "slot": slot.key, "mode": m}
    if variant is not None:
        keep = (now.date() - timedelta(days=30)).isoformat()
        new["captions"] = [h for h in before.get("captions") or [] if h.get("day", "") >= keep] + [
            {"day": today, "slot": slot.key, "variant": variant, "hash": _hash(caption)}]
    state.value, state.updated_at = new, now
    db.commit()
    try:
        await client.send_photo(chat, png, caption, buttons, html=True)
    except Exception:
        state = _state(db)
        state.value = before
        db.commit()
        raise
    launch.record(db, "promo_post", src=f"{slot.key}:{m}", now=now)
    from app.kiwi import ledger

    ledger.event(db, "promo_post", service=slot.key, src=m, now=now)
    db.commit()
    logger.info("Kiwi promotion posted: %s (%s)", slot.key, m)
    return f"posted {slot.key} ({m}){' with numbers' if numbers else ''}"
