"""Spam guard for the GUMMY and BAKED groups (owner 2026-12-29: "start moderating gummy and baked (only) just delete chinese language
spam or people advertise some fishy shit, never touch real community members").

Only in SPAM_GUARD_CHATS. Only deletes: no warnings, no mutes, no bans, nothing posted. Nothing else from these groups is read or stored.

A message is spam when it is
  - Chinese-language: at least 6 CJK characters making up at least 40% of its letters, or
  - a fishy ad: a Telegram invite / foreign link / @handle together with promotion or scam wording ("airdrop", "presale",
    "DM me", "100x", "recover your wallet" ...), or an invite link (t.me/+..., t.me/joinchat) on its own.

Never touched, whatever they write:
  - the group's admins (checked with Telegram before anything is deleted; no answer from Telegram = the message stays),
  - known members: anyone with KNOWN_AFTER earlier messages in that group that were not spam,
  - bots, the group itself, channel posts and their automatic copies.
"""

from __future__ import annotations

import re
import time
from typing import Any

KNOWN_AFTER = 3  # earlier clean messages in the group that make someone a known member
LOG_KEEP = 60
KEY = "spamguard"

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
_INVITE = re.compile(r"(?:t\.me|telegram\.me)/(?:\+|joinchat/)[\w-]+", re.I)
_LINK = re.compile(r"(?:https?://|www\.)\S+|\b(?:t\.me|telegram\.me|wa\.me|bit\.ly|tinyurl\.com)/\S+", re.I)
_HANDLE = re.compile(r"(?<![\w@])@[A-Za-z][A-Za-z0-9_]{4,}")
_PROMO = re.compile(
    r"\b(airdrops?|presale|pre-sale|giveaway|claim(?:ing)? (?:your|now|free)|free (?:tokens?|crypto|usdt|sol)|pump (?:group|signals?)|"
    r"signals? (?:group|channel)|vip (?:group|channel|signals?)|\d{2,5}x\b|guaranteed|daily profits?|passive income|"
    r"invest(?:ment)? (?:plan|opportunity|platform)|dm me|inbox me|pm me|message me|contact me|write to me|whats?app|"
    r"promot(?:e|ion|ing)|marketing (?:service|team)|volume bot|trending (?:service|spot)|cmc listing|cg listing|"
    r"listing (?:service|offer)|recover(?:y)? (?:your )?(?:wallet|funds|crypto)|hacked (?:wallet|account)|wallet (?:connect|validation|sync)|"
    r"earn \$?\d+|make \$?\d+|\$\d+ (?:daily|per day|a day)|join (?:my|our) (?:group|channel))\b",
    re.I)


def chats(settings: Any) -> set[str]:
    return {c.strip().lstrip("@").lower() for c in str(getattr(settings, "spam_guard_chats", "") or "").split(",") if c.strip()}


def mode(settings: Any) -> str:
    return str(getattr(settings, "spam_guard_mode", "off") or "off")


def guarded(settings: Any, chat: Any) -> bool:
    name = str(getattr(chat, "username", "") or "").lower()
    return mode(settings) != "off" and getattr(chat, "chat_type", "") in ("group", "supergroup") and bool(name) and name in chats(settings)


def chinese(text: str) -> bool:
    cjk = len(_CJK.findall(text or ""))
    letters = len(_LETTER.findall(text or ""))
    return cjk >= 6 and cjk >= 0.4 * max(letters, 1)


def fishy(text: str, links: tuple[str, ...] = ()) -> bool:
    seen = "\n".join((text or "", *links))
    if _INVITE.search(seen):
        return True
    reach = bool(_LINK.search(seen) or links or _HANDLE.search(text or ""))
    return reach and bool(_PROMO.search(seen))


def verdict(text: str, links: tuple[str, ...] = ()) -> str | None:
    """'chinese', 'ad' or None. Pure: the text alone (who wrote it is checked separately)."""
    if chinese(text):
        return "chinese"
    if fishy(text, links):
        return "ad"
    return None


# --------------------------------------------------------------------------------------------------------------- memory
def load(db: Any) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, KEY)
    v = dict(row.value or {}) if row is not None else {}
    v.setdefault("known", {})
    v.setdefault("log", [])
    return v


def save(db: Any, v: dict[str, Any]) -> None:
    from app.models.exchange import ExSetting
    from app.db.base import utcnow

    row = db.get(ExSetting, KEY)
    if row is None:
        db.add(ExSetting(key=KEY, value=v, updated_at=utcnow()))
    else:
        row.value = dict(v)  # a new dict, so the JSON column is seen as changed
        row.updated_at = utcnow()
    db.commit()


def known(v: dict[str, Any], chat_id: int, user_id: int) -> bool:
    return int((v["known"].get(str(chat_id)) or {}).get(str(user_id), 0)) >= KNOWN_AFTER


def count_clean(v: dict[str, Any], chat_id: int, user_id: int) -> None:
    c = v["known"].setdefault(str(chat_id), {})
    c[str(user_id)] = min(int(c.get(str(user_id), 0)) + 1, 1000)


def note(v: dict[str, Any], chat_id: int, user_id: int, reason: str, text: str, acted: str) -> None:
    v["log"] = ([{"at": int(time.time()), "chat": chat_id, "user": user_id, "reason": reason, "acted": acted,
                  "text": re.sub(r"\s+", " ", text or "")[:120]}] + list(v["log"]))[:LOG_KEEP]


async def run(db: Any, client: Any, settings: Any, items: list[tuple]) -> dict[str, int]:
    """items: (chat_id, user_id, message_id, text, links) from guarded groups this batch, in order. Clean messages count towards
    'known member'; spam from someone who is neither known nor an admin is deleted (shadow: only logged)."""
    from app.telegram import moderation

    if not items:
        return {}
    v = load(db)
    out = {"deleted": 0, "spared": 0, "clean": 0, "shadow": 0}
    for chat, uid, mid, text, links in items:
        why = verdict(text, links)
        if why is None:
            count_clean(v, chat, uid)
            out["clean"] += 1
            continue
        if known(v, chat, uid):
            out["spared"] += 1
            note(v, chat, uid, why, text, "spared: known member")
            continue
        try:
            admin = await moderation.is_admin(client, chat, uid)
        except Exception:  # noqa: BLE001 - Telegram didn't answer: never act on a guess
            admin = True
        if admin:
            out["spared"] += 1
            note(v, chat, uid, why, text, "spared: admin")
            continue
        if mode(settings) != "live":
            out["shadow"] += 1
            note(v, chat, uid, why, text, "shadow: would delete")
            continue
        await moderation.delete_quietly(client, chat, mid)
        out["deleted"] += 1
        note(v, chat, uid, why, text, "deleted")
    save(db, v)
    return out
