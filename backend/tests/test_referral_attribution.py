"""Referral attribution end to end (2026-12-07): a member shares their invite link, a new person opens it, creates a Kiwi
Passport, becomes genuinely active in the Price Chat Telegram, and the inviter is credited exactly once and shows on the
referrals leaderboard. Plus the refusals (self-referral, an invitee who never does anything, the same person twice) and
the read model for the Growth Center (referrals.funnel)."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.members import referrals, verified
from app.models.members import LinkedIdentity, Member, Referral, ReputationEvent
from app.models.telegram import TelegramMessage, TelegramSource
from tests.fakes import BOT, FakeTelegram
from tests.test_members import (  # noqa: F401  (fixtures)
    _private_start, _press, app_and_client, fake_tg, google_sign_in, mc, me, member_by_name, new_member, other_browser, providers,
)

GROUP = -100111


def _telegram_sign_up(c: TestClient, tg: FakeTelegram, user_id: int, username: str) -> dict:
    """The website's 'Continue with Telegram': the bot's start link, Start, [Yes], then the browser's status poll."""
    start = c.post("/api/members/auth/telegram/start", json={"purpose": "login"}).json()
    _private_start(tg, start["link"], user_id=user_id, username=username)
    c.post("/api/telegram/sync")
    _press(tg, "y", start["request"], user_id=user_id)
    c.post("/api/telegram/sync")
    done = c.get(f"/api/members/auth/telegram/status/{start['request']}").json()
    assert done["status"] == "done", done
    return done


def _age(db: Session, member: Member, days: float) -> None:
    """Move the friend's sign-up into the past, so their later messages can be on other days."""
    back = timedelta(days=days)
    member.created_at = member.created_at - back
    for i in db.scalars(select(LinkedIdentity).where(LinkedIdentity.member_id == member.id)):
        i.verified_at = i.verified_at - back
    for r in db.scalars(select(Referral).where(Referral.referred_id == member.id)):
        r.created_at = r.created_at - back
    for e in db.scalars(select(ReputationEvent).where(ReputationEvent.member_id == member.id)):  # the sign-up's own rewards
        e.created_at, e.occurred_at = e.created_at - back, e.occurred_at - back
    db.commit()


def _say(db: Session, user_id: int, text: str, ago: timedelta, n: int) -> None:
    src = db.scalar(select(TelegramSource).where(TelegramSource.chat_id == GROUP))
    if src is None:
        src = TelegramSource(chat_id=GROUP, display_name="Price Chat Community", enabled=True)
        db.add(src)
        db.flush()
    db.add(TelegramMessage(source_id=src.id, chat_id=GROUP, message_id=n, author_id=user_id, author_name="F", sent_at=utcnow() - ago, text=text))
    db.commit()


def _members_verify(db: Session) -> None:
    """What the members.verify job does for referrals: pay verified Telegram activity, then retry waiting referrals."""
    verified.telegram_participation(db)
    referrals.sweep(db)


def _events(db: Session, member: Member, event_type: str) -> list[ReputationEvent]:
    db.expire_all()
    return list(db.scalars(select(ReputationEvent).where(ReputationEvent.member_id == member.id, ReputationEvent.event_type == event_type)))


def test_a_friend_who_signs_up_with_telegram_and_takes_part_credits_the_inviter_once(
        mc: TestClient, other_browser: TestClient, fake_tg: FakeTelegram, db: Session) -> None:  # noqa: F811
    assert mc.post("/api/telegram/verify").status_code == 200
    google_sign_in(mc)  # the inviter
    inviter = member_by_name(db, me(mc)["member"]["username"])
    link = mc.get("/api/members/me/referrals").json()["link"]
    code = link.rsplit("/", 1)[1]
    # the friend opens the shared link: the join page tells the server, which remembers the code in this browser
    assert other_browser.post("/api/members/referrals/visit", json={"code": code}).json()["valid"] is True
    _telegram_sign_up(other_browser, fake_tg, 7101, "friend_tg")
    friend = member_by_name(db, me(other_browser)["member"]["username"])
    ref = db.scalar(select(Referral).where(Referral.referred_id == friend.id))
    assert ref is not None and (ref.status, ref.referrer_id) == ("joined", inviter.id)
    # the Passport alone is not genuine activity
    _members_verify(db)
    assert _events(db, inviter, "referral.qualified") == []
    # takes part in the Price Chat Telegram after joining
    _age(db, friend, 3)
    _say(db, 7101, "what do you all think about the ETH ETF flows this week", timedelta(days=2), 1)
    _members_verify(db)
    db.expire_all()
    ref = db.get(Referral, ref.id)
    assert ref.status == "qualified" and ref.qualifying_event_type == "telegram.first_participation"
    assert [e.xp for e in _events(db, inviter, "referral.qualified")] == [25]
    assert [e.xp for e in _events(db, friend, "referral.welcome")] == [10]
    # more activity and more job runs never pay again
    _say(db, 7101, "bitcoin dominance keeps grinding higher every single day", timedelta(days=1), 2)
    _members_verify(db)
    _members_verify(db)
    assert len(_events(db, inviter, "referral.qualified")) == 1 and len(_events(db, friend, "referral.welcome")) == 1
    rows = mc.get("/api/members/leaderboard", params={"metric": "referrals"}).json()
    assert [(r["username"], r["value"]) for r in rows["rows"]] == [(inviter.username, 1)]
    assert rows["me"]["position"] == 1 and rows["me"]["value"] == 1
    week = mc.get("/api/members/leaderboard", params={"metric": "referrals", "period": "week"}).json()["rows"]
    assert [(r["username"], r["value"]) for r in week] == [(inviter.username, 1)]


def test_an_invitee_who_never_takes_part_is_never_credited(
        mc: TestClient, other_browser: TestClient, fake_tg: FakeTelegram, db: Session) -> None:  # noqa: F811
    assert mc.post("/api/telegram/verify").status_code == 200
    google_sign_in(mc)
    inviter = member_by_name(db, me(mc)["member"]["username"])
    code = mc.get("/api/members/me/referrals").json()["code"]
    other_browser.post("/api/members/referrals/visit", json={"code": code})
    _telegram_sign_up(other_browser, fake_tg, 7201, "quiet_tg")
    friend = member_by_name(db, me(other_browser)["member"]["username"])
    _age(db, friend, 3)
    _say(db, 7201, "gm", timedelta(days=2), 1)  # too short to be taking part
    _members_verify(db)
    db.expire_all()
    assert db.scalar(select(Referral.status).where(Referral.referred_id == friend.id)) == "joined"
    assert _events(db, inviter, "referral.qualified") == [] and _events(db, friend, "referral.welcome") == []
    assert mc.get("/api/members/leaderboard", params={"metric": "referrals"}).json()["rows"] == []


def test_self_referral_through_the_inviters_own_browser_is_refused(
        mc: TestClient, fake_tg: FakeTelegram, db: Session) -> None:  # noqa: F811
    assert mc.post("/api/telegram/verify").status_code == 200
    google_sign_in(mc)
    inviter = member_by_name(db, me(mc)["member"]["username"])
    code = mc.get("/api/members/me/referrals").json()["code"]
    mc.cookies.set("pc_ref", code)  # the inviter's own (signed-in) browser makes a second account with their own code
    _telegram_sign_up(mc, fake_tg, 7301, "second_me")
    second = member_by_name(db, me(mc)["member"]["username"])
    assert second.id != inviter.id
    ref = db.scalar(select(Referral).where(Referral.referred_id == second.id))
    assert (ref.status, ref.reason) == ("rejected", "self_referral")
    _age(db, second, 3)
    _say(db, 7301, "a long enough message about the market today", timedelta(days=2), 1)
    _members_verify(db)
    assert _events(db, inviter, "referral.qualified") == []


def test_a_crew_friend_who_creates_a_passport_with_telegram_is_attributed_and_counted_once(
        mc: TestClient, other_browser: TestClient, fake_tg: FakeTelegram, db: Session) -> None:  # noqa: F811
    import asyncio

    from app.members import crew
    from app.models.members import CrewReferral

    assert mc.post("/api/telegram/verify").status_code == 200
    google_sign_in(mc)
    inviter = member_by_name(db, me(mc)["member"]["username"])
    code = referrals.code_for(db, inviter)

    class Bot:
        inside: set[int] = set()

        async def get_chat_member(self, chat: object, uid: int) -> dict:
            return {"status": "member" if uid in self.inside else "left"}

    bot = Bot()
    text = asyncio.run(crew.on_start(db, bot, code, 7401, False))  # the friend presses Start on the bot invite
    assert f"/website/join/{code}" in text  # the Passport link carries the inviter's code
    bot.inside.add(7401)
    asyncio.run(crew.verify(db, bot))
    row = db.scalar(select(CrewReferral).where(CrewReferral.tg_user_id == 7401))
    row.joined_at = row.joined_at - timedelta(hours=25)
    db.commit()
    asyncio.run(crew.verify(db, bot))
    db.expire_all()
    assert db.scalar(select(CrewReferral.status).where(CrewReferral.tg_user_id == 7401)) == "verified"
    # the friend creates a Passport with that Telegram account, in a browser that never opened the website link
    _telegram_sign_up(other_browser, fake_tg, 7401, "crew_friend")
    friend = member_by_name(db, me(other_browser)["member"]["username"])
    ref = db.scalar(select(Referral).where(Referral.referred_id == friend.id))
    assert ref is not None and (ref.status, ref.referrer_id, ref.code) == ("joined", inviter.id, code)
    _age(db, friend, 3)
    _say(db, 7401, "glad to be here, been following the BTC levels for weeks", timedelta(days=2), 1)
    _members_verify(db)
    db.expire_all()
    assert db.get(Referral, ref.id).status == "qualified"
    # one friend, two invites: one place on the board, not two
    rows = mc.get("/api/members/leaderboard", params={"metric": "referrals"}).json()["rows"]
    assert [(r["username"], r["value"]) for r in rows] == [(inviter.username, 1)]
    out = referrals.funnel(db, utcnow() - timedelta(days=7))
    assert out["qualified"] == {"passport": 1, "telegram": 1, "credited": 1}


def test_a_refused_crew_invite_never_attributes_a_passport(
        mc: TestClient, other_browser: TestClient, fake_tg: FakeTelegram, db: Session) -> None:  # noqa: F811
    import asyncio

    from app.members import crew

    assert mc.post("/api/telegram/verify").status_code == 200
    google_sign_in(mc)
    inviter = member_by_name(db, me(mc)["member"]["username"])

    class Bot:
        async def get_chat_member(self, chat: object, uid: int) -> dict:
            return {"status": "member"}  # already in the community

    text = asyncio.run(crew.on_start(db, Bot(), referrals.code_for(db, inviter), 7501, False))
    assert "already part of Price Chat" in text
    _telegram_sign_up(other_browser, fake_tg, 7501, "old_hand")
    friend = member_by_name(db, me(other_browser)["member"]["username"])
    assert db.scalar(select(Referral).where(Referral.referred_id == friend.id)) is None


def test_funnel_counts_opens_signups_and_qualified_for_a_period(
        mc: TestClient, other_browser: TestClient, fake_tg: FakeTelegram, db: Session) -> None:  # noqa: F811
    assert mc.post("/api/telegram/verify").status_code == 200
    google_sign_in(mc)
    code = mc.get("/api/members/me/referrals").json()["code"]
    start = utcnow() - timedelta(minutes=1)
    assert referrals.funnel(db, start)["link_opens"]["website"] == 0
    for _ in range(3):
        other_browser.post("/api/members/referrals/visit", json={"code": code})
    mc.post("/api/members/referrals/visit", json={"code": code})  # the inviter, signed in: not an open
    _telegram_sign_up(other_browser, fake_tg, 7601, "funnel_friend")
    friend = member_by_name(db, me(other_browser)["member"]["username"])
    out = referrals.funnel(db, start)
    assert out["link_opens"] == {"website": 3, "telegram": 0, "total": 3}
    assert (out["signups"], out["signups_refused"]) == (1, 0)
    assert out["qualified"] == {"passport": 0, "telegram": 0, "credited": 0}
    _age(db, friend, 3)
    _say(db, 7601, "the funding rates look stretched on the majors right now", timedelta(days=2), 1)
    _members_verify(db)
    out = referrals.funnel(db, start)
    assert out["qualified"]["passport"] == 1 and out["qualified"]["credited"] == 1
    # a window before any of it: nothing
    before = referrals.funnel(db, utcnow() - timedelta(days=30), utcnow() - timedelta(days=20))
    assert (before["signups"], before["qualified"]["credited"]) == (0, 0)
