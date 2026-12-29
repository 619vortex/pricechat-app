"""Every Telegram destination Price Chat uses, in one place.

Code defaults, model defaults and the website all take their handles from here, so a rename is a one-line change. The values
saved in the admin settings (ts_settings, wk_settings, member_program_settings, tb_settings, invite_settings) start from
these and are checked with `problem()` when an admin saves them.

History, so nobody points a feature at an old name again:
  - The community group was @cryptopricechat until October 2026 and was renamed @thepricechat (migration 0071). The name
    @cryptopricechat now belongs to an unrelated channel, so nothing may post to or link to it.
  - The community group's numeric id changed on 2026-10-09 when Telegram upgraded it: -1004310183499 (old) became
    -1004420406122. Older message history still carries the old id; numeric ids are always looked up from the
    telegram_sources row with the group's @username (`community_ids`), never stored by hand.
"""

from __future__ import annotations

import re

COMMUNITY = "@thepricechat"  # the community supergroup: chat, Predictions, crew/referral checks, worker invites
SIGNALS = "@botpricechat"  # Trading OS signals and the trading bot's group
NEWS = "@Pricechatupdates"  # the "Price Updates" channel: News Desk posts
BOT = "@CryptoPriceChatBot"

# Old names that must never be used again, and why.
RETIRED: dict[str, str] = {
    "cryptopricechat": "the community's old name: it is @thepricechat now, and @cryptopricechat belongs to an unrelated channel",
}
RETIRED_IDS: dict[int, str] = {
    -1004310183499: "the community group's id before Telegram upgraded it on 2026-10-09 (now -1004420406122)",
}

_HANDLE = re.compile(r"(?:https?://)?(?:t\.me/|@)([A-Za-z0-9_]{4,64})\b", re.I)


def link(handle: str) -> str:
    """'@thepricechat' -> 'https://t.me/thepricechat'."""
    return f"https://t.me/{handle.lstrip('@')}"


def problem(value: str | None) -> str | None:
    """Why a Telegram destination or link someone wants to save is wrong, or None when it's fine."""
    v = (value or "").strip()
    if not v:
        return None
    if re.fullmatch(r"-?\d+", v) and int(v) in RETIRED_IDS:
        return f"{v} is {RETIRED_IDS[int(v)]}."
    m = _HANDLE.search(v)
    if m and m.group(1).lower() in RETIRED:
        return f"@{m.group(1)} is {RETIRED[m.group(1).lower()]}."
    return None


def first_problem(values: dict, keys: tuple[str, ...]) -> str | None:
    """The admin settings routes call this before saving: the first retired destination among `keys`, explained."""
    for k in keys:
        if isinstance(values.get(k), str | int) and (why := problem(str(values[k]))):
            return f"{k}: {why}"
    return None
