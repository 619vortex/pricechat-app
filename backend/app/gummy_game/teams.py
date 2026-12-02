"""One team per person (owner, 2026-12-02: "user can only choose 1 team, GUMMY or BAKED ... need to be competitive"). While the League is on.

The first care somebody gives is their side: TEAM GUMMY or TEAM BAKED. From then on they can't look after the other bear until the season is
over (Sunday night). On a new season they may change sides, before their first care of it. Somebody who already played both chooses first.
Looking is always allowed: the pictures, the scoreboard, the other bear's page. Nothing already earned is taken away.
Kept in gg_teams, one row per Telegram account (the database refuses a second)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.gummy_game import characters, engine

ICON = {"gummy": "🍬", "baked": "💚"}


def _league(settings: Any) -> bool:
    from app.gummy_game import league

    return league.mode(settings) == "live"


def week(now: float) -> int:
    return (engine.day_key(now) + 3) // 7


def row(db: Session, uid: int) -> Any:
    from app.models.gummy_life import GgTeam

    return db.scalar(select(GgTeam).where(GgTeam.tg_user_id == int(uid)).execution_options(populate_existing=True))


def team(db: Session, uid: int) -> str | None:
    r = row(db, uid)
    return r.team if r is not None else None


def played_both(db: Session, uid: int) -> bool:
    from app.models.gummy_life import BkPlayer, GgPlayer

    return all(int(db.scalar(select(M.points).where(M.tg_user_id == int(uid))) or 0) > 0 for M in (GgPlayer, BkPlayer))


def can_choose(db: Session, uid: int, now: float) -> bool:
    r = row(db, uid)
    return r is None or r.week < week(now)


def refusal(db: Session, settings: Any, uid: int, now: float) -> tuple[str, bool] | None:
    """Why this person can't look after this bear, and whether they can choose a side now."""
    if not _league(settings):
        return None
    r, me = row(db, uid), characters.current().key
    if r is None:
        return ("You've looked after both bears. From now on it's one team: choose GUMMY or BAKED.", True) if played_both(db, uid) else None
    if r.team == me:
        return None
    if r.week < week(now):
        return f"You were TEAM {r.team.upper()} last season. Choose your team for this one.", True
    return f"{ICON[r.team]} You're TEAM {r.team.upper()} this season. You can look, but {me.upper()} isn't yours to feed. You can change sides on Monday.", False


def cared(db: Session, settings: Any, uid: int, now: float) -> str | None:
    """A care that counted: it settles the side. What to tell them, the first time."""
    from sqlalchemy.exc import IntegrityError

    from app.models.gummy_life import GgTeam

    if not _league(settings):
        return None
    r, me, w = row(db, uid), characters.current().key, week(now)
    if r is None:
        try:
            with db.begin_nested():
                db.add(GgTeam(tg_user_id=int(uid), team=me, week=w))
        except IntegrityError:  # the other bear was first, at the same moment
            return None
        return f"{ICON[me]} You're TEAM {me.upper()} now, until Sunday!"
    if r.team == me and r.week < w:
        r.week = w
        db.flush()
    return None


def choose(db: Session, settings: Any, uid: int, which: str, now: float) -> str:
    from sqlalchemy.exc import IntegrityError

    from app.models.gummy_life import GgTeam

    if not _league(settings) or which not in characters.ALL:
        return "Not yet."
    r, w = row(db, uid), week(now)
    if r is not None and r.week >= w:
        return (f"You're already TEAM {r.team.upper()}." if r.team == which else
                f"{ICON[r.team]} You're TEAM {r.team.upper()} until Sunday night. You can change sides on Monday.")
    if r is None:
        try:
            with db.begin_nested():
                db.add(GgTeam(tg_user_id=int(uid), team=which, week=w))
        except IntegrityError:
            return "You're already on a team."
    else:
        r.team, r.week = which, w
    db.commit()
    return f"{ICON[which]} You're TEAM {which.upper()} until Sunday! Now go and look after him."


def sizes(db: Session, now: float) -> dict[str, int]:
    """Who has played for each side this season."""
    from app.models.gummy_life import GgTeam

    got = dict(db.execute(select(GgTeam.team, func.count()).where(GgTeam.week == week(now)).group_by(GgTeam.team)).all())
    return {k: int(got.get(k) or 0) for k in ("gummy", "baked")}
