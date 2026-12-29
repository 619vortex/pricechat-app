"""Pin the app's clock for one test (owner, 2026-12-01: "Make all date-dependent tests time-independent").

Tests that build data "N minutes ago" and then reason about "today" used to pass or fail depending on when the suite ran (just after
midnight UTC, on a month's last or first day). at_clock() fixes `app.db.base.utcnow` and every module's imported copy of it for the rest
of the test.

The pin keeps today's real date and fixes only the time of day (noon by default, or "HH:MM"). Rows the database stamps itself
(created_at) still use the real clock, and a fixed calendar date would drift away from them as time passes; the same date keeps the two
consistent. A full ISO timestamp is accepted too, for code that never meets database timestamps.

The whole suite was swept for such tests by running it under four fixed clocks (00:31 UTC, 23:58 on a month's last day, 00:20 on 1
January, midday) with freezegun from a scratch folder; see docs/intel-radar/README.md.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

import pytest


def at_clock(monkeypatch: pytest.MonkeyPatch, clock: str = "12:00") -> datetime:
    import app.db.base as base

    real = base.utcnow
    if len(clock) <= 5 and ":" in clock:
        hh, mm = (int(x) for x in clock.split(":"))
        fixed = real().replace(hour=hh, minute=mm, second=0, microsecond=0)
    else:
        fixed = datetime.fromisoformat(clock).replace(tzinfo=timezone.utc)
    for mod in list(sys.modules.values()):
        try:
            if getattr(mod, "utcnow", None) is real:
                monkeypatch.setattr(mod, "utcnow", lambda: fixed)
        except Exception:  # noqa: BLE001 - an odd module that refuses getattr: not ours
            continue
    return fixed
