"""Growth Center in Telegram, measurement only: a live, read-only check of the bot's rights in @thepricechat.

Nothing in app/growth_center sends, replies, deletes, pins or DMs. The one-time nudge, the welcome and the weekly digest of the original
Growth Center branch are not part of this build. The only Telegram writes are creating and revoking a named invite link
(service.create_link / service.revoke_link), and only from the admin dashboard's buttons.
"""

from __future__ import annotations

from typing import Any

from app.growth_center import rules
from app.telegram import destinations


async def permissions(client: Any) -> list[dict[str, Any]]:
    """What the bot can do in @thepricechat right now, against what the measurement needs (rules.PERMISSIONS). Reads only."""
    me: dict[str, Any] = {}
    member: dict[str, Any] = {}
    error = ""
    try:
        me = await client.get_me()
        member = await client.get_chat_member(destinations.COMMUNITY, int(me.get("id")))
    except Exception as exc:  # noqa: BLE001
        error = type(exc).__name__
    is_admin = member.get("status") in ("administrator", "creator")
    have = {
        "is_admin": is_admin,
        "can_invite_users": bool(member.get("can_invite_users")) or member.get("status") == "creator",
        "can_read_all_group_messages": bool(me.get("can_read_all_group_messages")) or is_admin,
    }
    return [{"key": k, "name": name, "why": why, "required": req, "granted": have.get(k, False) if not error else None, "error": error}
            for k, name, why, req in rules.PERMISSIONS]
