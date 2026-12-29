"""Badges: achievements, separate from rank. Auto badges follow explicit criteria on verified data; the rest are
given by staff (audited). A badge is never removed automatically."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.members.notify import notify
from app.models.members import Badge, Member, MemberBadge, ReputationEvent


def _meets(db: Session, member: Member, criteria: dict) -> bool:
    from app.members.gummy_passport import achievements_for, human, is_official

    if is_official(db, member):
        return False  # badges are for people (GUMMY's own milestones are on his profile)
    if "joined_before" in criteria:
        return member.created_at < datetime.fromisoformat(criteria["joined_before"])
    if "member_number_max" in criteria:
        number = db.scalar(select(func.count()).select_from(Member).where(Member.id <= member.id, human(db))) or 0
        return number <= int(criteria["member_number_max"])
    if "gummy_achievement" in criteria:  # GUMMY Life Support: the game achievement of the member's linked Telegram account
        return str(criteria["gummy_achievement"]) in achievements_for(db, member)
    if "baked_achievement" in criteria:  # the same for BAKED's game
        from app.gummy_game import characters

        with characters.use("baked"):
            return str(criteria["baked_achievement"]) in achievements_for(db, member)
    if "event_type" in criteria:
        n = db.scalar(select(func.count()).select_from(ReputationEvent).where(
            ReputationEvent.member_id == member.id, ReputationEvent.event_type == criteria["event_type"],
            ReputationEvent.reversed_at.is_(None), ReputationEvent.reverses_id.is_(None))) or 0
        return n >= int(criteria.get("count", 1))
    return False


def auto_badges(db: Session) -> list[Badge]:
    return list(db.scalars(select(Badge).where(Badge.kind == "auto", Badge.enabled.is_(True))))


def owned_badge_ids(db: Session, member: Member) -> set[int]:
    return set(db.scalars(select(MemberBadge.badge_id).where(MemberBadge.member_id == member.id)))


def evaluate_auto_badges(db: Session, member: Member, badges: list[Badge] | None = None, owned: set[int] | None = None) -> list[str]:
    """Give the auto badges the member now meets. The XP ledger's batch passes the badges to check and the member's owned
    badge ids (read once, and updated here)."""
    owned = owned_badge_ids(db, member) if owned is None else owned
    new = []
    for badge in auto_badges(db) if badges is None else badges:
        if badge.id not in owned and _meets(db, member, badge.criteria or {}):
            db.add(MemberBadge(member_id=member.id, badge_id=badge.id, awarded_by="system", reason=badge.description))
            notify(db, member.id, "badge", f"Badge earned: {badge.name}", badge.description, {"badge": badge.key})
            owned.add(badge.id)
            new.append(badge.key)
    if new:
        db.flush()
    return new


def give_badge(db: Session, member: Member, key: str, *, actor: str, reason: str) -> MemberBadge:
    badge = db.scalar(select(Badge).where(Badge.key == key))
    if badge is None or not badge.enabled:
        raise ValueError("unknown or disabled badge")
    if badge.kind == "partner":
        raise ValueError("partner badges are not active yet")
    existing = db.scalar(select(MemberBadge).where(MemberBadge.member_id == member.id, MemberBadge.badge_id == badge.id))
    if existing:
        raise ValueError("the member already has this badge")
    mb = MemberBadge(member_id=member.id, badge_id=badge.id, awarded_by=actor[:64], reason=reason[:256])
    db.add(mb)
    notify(db, member.id, "badge", f"Badge earned: {badge.name}", badge.description, {"badge": badge.key})
    db.flush()
    return mb
