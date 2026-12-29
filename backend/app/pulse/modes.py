"""The switches (Railway variables, read only here and shown read-only on the dashboard). Each defaults to the safe value."""

from __future__ import annotations

from typing import Any


def mode(settings: Any) -> str:
    """PULSE_MODE: off | shadow | approval. Anything else reads as off (there is no automatic mode in this stage)."""
    m = str(getattr(settings, "pulse_mode", "off") or "off").lower()
    return m if m in ("shadow", "approval") else "off"


def own_metrics(settings: Any) -> bool:
    """PULSE_OWN_METRICS (default off until the Telegram terms question is clarified, owner 2026-12-03): subscriber count and reaction
    counts of our own channel through the Bot API."""
    return str(getattr(settings, "pulse_own_metrics", "off") or "off").lower() == "on"


def own_views(settings: Any) -> bool:
    """PULSE_OWN_VIEWS (default off): views / forwards of our OWN channel's posts through the Telethon account. Off until the owner
    confirms the Telegram terms check."""
    return str(getattr(settings, "pulse_own_views", "off") or "off").lower() == "on"


def tg_signals(settings: Any) -> bool:
    """PULSE_TG_SIGNALS (default off): other channels' engagement as signals. Not built in this stage: the source stays inert."""
    return str(getattr(settings, "pulse_tg_signals", "off") or "off").lower() == "on"


def summary(settings: Any) -> dict[str, Any]:
    return {"mode": mode(settings), "own_metrics": "on" if own_metrics(settings) else "off", "own_views": "on" if own_views(settings) else "off",
            "tg_signals": "on" if tg_signals(settings) else "off", "automatic": "not available in this stage"}
