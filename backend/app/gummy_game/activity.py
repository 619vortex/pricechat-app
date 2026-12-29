"""The game's activity log (owner, 2026-12-04: measure whether people come back, privately). One row per tap that counted, in gg_activity:
the game (gummy | baked), a salted hash of the Telegram id (HMAC-SHA256 keyed with APP_ENCRYPTION_KEY: never the id, never a name), the
kind of action, the time, and whether it was tapped in the group or the private chat. Rows older than RETENTION_DAYS are deleted by the
minute job, at most once a day.

summary() is a pure function over (who, time) pairs: daily active, new and returning people, sessions and repeat sessions, and D1/D3/D7
retention. No dashboard; the numbers go into the owner's reports. If APP_ENCRYPTION_KEY is ever rotated, the hashes change with it, so
retention restarts from that day (nobody can be traced across the rotation either)."""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.gummy_game import characters

log = logging.getLogger(__name__)
RETENTION_DAYS = 90
SESSION_GAP = 30 * 60  # a quiet half hour ends a session
TZ_HOURS = 4  # the game's days are Dubai days, like everything else in it


def _salt() -> bytes:
    from app.config.settings import get_settings

    key = get_settings().app_encryption_key
    value = key.get_secret_value().strip() if key is not None else ""
    return ("gg-activity:" + (value or "local-only")).encode()


def who(uid: int | str) -> str:
    """The salted hash that stands for a person in the log (32 hex characters)."""
    return hmac.new(_salt(), f"tg:{int(uid)}".encode(), hashlib.sha256).hexdigest()[:32]


def record(db: Session, uid: int | str, kind: str, private: bool, now: float) -> None:
    """One tap that counted, for the current character. Added to the caller's transaction (saved with the game)."""
    from app.models.gummy_life import GgActivity

    db.add(GgActivity(at=datetime.fromtimestamp(now, timezone.utc), game=characters.current().key, who=who(uid), kind=str(kind)[:16],
                      private=bool(private)))


GAME = "game"  # the "who" of a game-level moment (G2: critical, recovered, trophy): no person in it, and never counted as one
EVENTS = ("critical", "recovered", "trophy")


def event(db: Session, kind: str, now: float) -> None:
    """A moment of the game itself (he became seriously ill, people nursed him back, he won the week's trophy), for the current character."""
    from app.models.gummy_life import GgActivity

    db.add(GgActivity(at=datetime.fromtimestamp(now, timezone.utc), game=characters.current().key, who=GAME, kind=str(kind)[:16], private=False))


def purge(db: Session, now: float) -> int:
    """Delete this character's rows older than RETENTION_DAYS. Returns how many."""
    from app.models.gummy_life import GgActivity

    cut = datetime.fromtimestamp(now, timezone.utc) - timedelta(days=RETENTION_DAYS)
    res = db.execute(delete(GgActivity).where(GgActivity.game == characters.current().key, GgActivity.at < cut))
    return int(res.rowcount or 0)


def day_of(ts: float) -> int:
    return math.floor((ts + TZ_HOURS * 3600) / 86400)


def summary(rows: Iterable[tuple[str, float]], day: int) -> dict[str, Any]:
    """rows: (who, unix time) for one game, as far back as kept. For `day` (a Dubai day number): active people, new (first ever that day)
    and returning ones, sessions (a gap of SESSION_GAP starts a new one) and repeat sessions (beyond each person's first that day), and
    D1/D3/D7 retention: of the people first seen 1, 3 or 7 days earlier, how many came back on `day`."""
    days: dict[str, set[int]] = {}
    times: dict[str, list[float]] = {}
    for w, ts in rows:
        d = day_of(float(ts))
        days.setdefault(w, set()).add(d)
        if d == day:
            times.setdefault(w, []).append(float(ts))
    active = set(times)
    first = {w: min(ds) for w, ds in days.items()}
    new = sum(1 for w in active if first[w] == day)
    sessions = 0
    for ts in times.values():
        ts.sort()
        sessions += 1 + sum(1 for a, b in zip(ts, ts[1:]) if b - a > SESSION_GAP)
    out: dict[str, Any] = {"day": day, "active": len(active), "new": new, "returning": len(active) - new, "sessions": sessions,
                           "repeat_sessions": sessions - len(active)}
    for n in (1, 3, 7):
        cohort = [w for w, d in first.items() if d == day - n]
        back = sum(1 for w in cohort if day in days[w])
        out[f"d{n}"] = {"cohort": len(cohort), "back": back, "rate": round(back / len(cohort), 3) if cohort else None}
    return out


def report(db: Session, game: str, day: int) -> dict[str, Any]:
    """summary() for one game, read from gg_activity."""
    from app.models.gummy_life import GgActivity

    rows = db.execute(select(GgActivity.who, GgActivity.at, GgActivity.kind).where(GgActivity.game == game)).all()
    out = summary(((w, _ts(at)) for w, at, _ in rows if w != GAME), day)
    out["events"] = {k: sum(1 for w, at, kind in rows if w == GAME and kind == k and day_of(_ts(at)) == day) for k in EVENTS}
    return out


def _ts(at: datetime) -> float:
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp()
