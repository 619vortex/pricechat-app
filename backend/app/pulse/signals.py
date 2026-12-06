"""Placeholder: other Telegram channels' engagement as Pulse signals (owner, 2026-12-03: "a terms check first").

Nothing here reads the network and nothing here is called with a client. `TelegramSignalsSource.fetch` returns an empty list while
PULSE_TG_SIGNALS is off, and in this stage also when it is on (the collector is not built). Telegram posts and channel engagement would
only ever be SIGNALS for a candidate (momentum), never sources: verification needs reliable outlets or a primary source
(app/pulse/verify). The existing Terminal benchmark (app/terminal/benchmark) is separate and unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.pulse import modes


@dataclass(frozen=True)
class TelegramSignal:
    channel: str
    headline: str
    seen_at: datetime
    engagement: float  # views / reactions as a channel reports them: a signal of interest, never evidence


class TelegramSignalsSource:
    """The interface a future, terms-checked collector would fill in."""

    name = "telegram_channels"
    built = False

    def __init__(self, settings: Any) -> None:
        self.settings = settings

    def enabled(self) -> bool:
        return modes.tg_signals(self.settings) and self.built

    def fetch(self, now: datetime) -> list[TelegramSignal]:
        return []  # off (PULSE_TG_SIGNALS) or not built: nothing is collected

    def status(self) -> str:
        if not modes.tg_signals(self.settings):
            return "off (PULSE_TG_SIGNALS): other channels' engagement is not collected"
        return "switched on, but not built in this stage: nothing is collected until the owner's terms check"
