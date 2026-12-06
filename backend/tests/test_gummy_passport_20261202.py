"""GUMMY on the Kiwi Passport (owner, 2026-12-02). TEST FIXTURES: made-up members, caretakers, game state, diary and wallet records;
a fake Telegram client. Nothing is sent anywhere.

Exclusion points covered (GUMMY's official account): competitive leaderboards (service.leaderboard / leaderboard_v2, leaderboard.board
incl. referrals, leaderboard.position), the XP ledger (xp.award, staff awards included), auto badges (badges._meets, member numbers),
rank reward claims (rewards._new_claim), GUMMY Welcome (eligibility, claim), referrals (referrals.owner_of), member counts (Admin
overview, Brand Manager community facts), the sitemap, Predictions' leaderboard."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import engine as e
from app.gummy_game import service as svc
from app.members import gummy_passport as gp
from app.members import gummy_welcome as gw
from app.members import service
from app.members import xp as ledger
from app.models.exchange import ExSetting
from app.models.gummy_life import GgPlayer
from app.models.members import Badge, Member, MemberBadge, MemberMission, Mission, ReputationEvent, XPRule

NOON = 1_796_220_000.0  # a Dubai daytime moment
while e.is_night(NOON) or e.hour_of(NOON) > 9:
    NOON += 3600
OWNER = 99
GAME = SimpleNamespace(gummy_life_mode="live", gummy_welcome_mode="off")


@pytest.fixture
def mode(monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.community import reconnect
    from app.config.settings import get_settings

    monkeypatch.setattr(reconnect, "community_ids", lambda _db: (-100555, {-100555}))
    monkeypatch.setattr(gw, "is_owner_tg", lambda _db, uid: int(uid) == OWNER)

    def set_mode(m: str) -> Any:
        monkeypatch.setattr(get_settings(), "gummy_passport_mode", m)
        return get_settings()

    return set_mode


class Bot:
    async def answer_callback(self, *_: Any, **__: Any) -> None: ...
    async def send_message(self, *_: Any, **__: Any) -> dict[str, Any]: return {"message_id": 5}
    async def edit_message_text(self, *_: Any, **__: Any) -> dict[str, Any]: return {}
    async def edit_caption(self, *_: Any, **__: Any) -> None: ...
    async def edit_animation(self, *_: Any, **__: Any) -> None: ...
    async def send_animation(self, *_: Any, **__: Any) -> dict[str, Any]: return {"message_id": 77}
    async def delete_message(self, *_: Any, **__: Any) -> None: ...


def tap(db: Session, uid: int, action: str, at: float, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """One real game tap (app/gummy_game/service.handle_callback), then the call the game will make: gummy_passport.on_play."""
    monkeypatch.setattr(svc.time, "time", lambda: at)
    before = db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == uid))
    pts0, ach0 = (before.points, list((before.data or {}).get("achievements") or [])) if before else (0, [])
    asyncio.run(svc.handle_callback(db, Bot(), GAME, {"id": "c", "data": "gg:" + action, "from": {"id": uid, "first_name": f"P{uid}"}}))
    db.expire_all()
    row = db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == uid))
    pts, new = row.points - pts0, [a for a in (row.data or {}).get("achievements") or [] if a not in ach0]
    gp.on_play(db, uid, action, pts, new, at)
    return {"points": pts, "achievements": new}


def human(db: Session, tg: int | None = None, name: str | None = None) -> Member:
    m = service.create_member(db)
    if name:
        m.username, m.username_key, m.username_chosen = name, name.lower(), True
    if tg is not None:
        service.link_identity(db, m, "telegram", str(tg), f"u{tg}", f"U{tg}")
    db.commit()
    return m


def care_xp(db: Session, m: Member) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(ReputationEvent.xp), 0)).where(
        ReputationEvent.member_id == m.id, ReputationEvent.event_type == gp.RULE)) or 0)


# --- the flag -----------------------------------------------------------------------------------------------------------------------


def test_off_changes_nothing(db: Session, mode: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    mode("off")
    m = human(db, tg=31)
    tap(db, 31, "feed", NOON, monkeypatch)
    assert db.scalar(select(XPRule).where(XPRule.event_type == gp.RULE)) is None and care_xp(db, m) == 0
    assert gp.ensure(db) is None and gp.account(db) is None and db.get(ExSetting, gp.KEY) is None
    assert not any(b.key.startswith(gp.BADGE_PREFIX) for b in db.scalars(select(Badge)))
    assert db.scalar(select(Mission).where(Mission.kind.in_(list(gp.KINDS)))) is None
    assert gp.member_panel(db, None, m) == {"visible": False}
    assert db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == 31)).points == 1  # the game itself ran exactly as before


# --- the official account ---------------------------------------------------------------------------------------------------------


def test_official_account_is_idempotent_marked_and_reserved(db: Session, mode: Any) -> None:
    mode("live")
    a = gp.ensure(db)
    b = gp.ensure(db)
    db.commit()
    assert a.id == b.id and db.scalar(select(func.count()).select_from(Member).where(Member.username_key == "gummy")) == 1
    assert a.username == "GUMMY" and a.public_profile and a.leaderboard_opt_out and a.xp_suspended and a.passport_accent == gp.ACCENT
    assert gp.is_official(db, a) and gp.official_ids(db) == {a.id}
    assert service.username_problem(db, "gummy") and service.username_problem(db, "Gummy_Official")  # nobody can pose as him
    assert db.scalar(select(func.count()).select_from(ReputationEvent).where(ReputationEvent.member_id == a.id)) == 0


def test_a_human_already_called_gummy_keeps_the_name(db: Session, mode: Any) -> None:
    mode("live")
    person = service.create_member(db)
    person.username, person.username_key = "gummy", "gummy"
    db.commit()
    g = gp.ensure(db)
    assert g.username == "GUMMY_Official" and not gp.is_official(db, person)


def test_official_account_is_excluded_from_every_human_place(db: Session, mode: Any) -> None:
    from app.api.routes.members_admin import overview
    from app.brand_manager.sources import community_week
    from app.members import badges, leaderboard as boards, referrals, rewards
    from app.members.rewards import RewardError
    from app.seo import sitemaps

    mode("live")
    people = [human(db, name=f"Ann{i}") for i in range(5)]
    g = gp.ensure(db)
    # even with the flags that normally keep him off boards switched OFF, the explicit exclusions hold
    g.leaderboard_opt_out, g.xp_suspended, g.rank_score, g.legacy_points = False, False, 99_999, 99_999
    db.add(ReputationEvent(member_id=g.id, event_type="manual.award", xp=500, category="reputation", source="admin", source_ref="x",
                           reason="test", occurred_at=utcnow(), day=ledger.day_of(utcnow())))
    db.commit()
    names = lambda rows: {r["username"] for r in rows}  # noqa: E731
    for metric in ("score", "xp", "legacy"):
        for period in ("all", "week"):
            assert "GUMMY" not in names(service.leaderboard_v2(db, period, metric)["rows"])
            assert "GUMMY" not in names(boards.board(db, period, metric, 50, None)["rows"])
    assert "GUMMY" not in names(service.leaderboard(db, "all"))
    assert boards.position(db, g, "all", "score") is None and boards.board(db, "all", "score", 50, g)["me"]["position"] is None
    # XP ledger: nothing, staff awards included
    assert ledger.award(db, g, "website.login", "t").refused == "official"
    assert ledger.award(db, g, "manual.award", "m", xp=5, actor="admin").refused == "official"
    # badges and member numbers
    assert not badges._meets(db, g, {"joined_before": "2999-01-01"})
    assert badges._meets(db, people[0], {"member_number_max": 5}) and not badges._meets(db, g, {"member_number_max": 10})
    # rewards
    with pytest.raises(RewardError):
        rewards._new_claim(db, g, "royal")
    assert gw.eligibility(db, g)["ok"] is False
    with pytest.raises(RewardError):
        gw.claim(db, SimpleNamespace(gummy_welcome_mode="live"), g)
    # referrals: his invite code (if one were ever made) attributes nobody
    code = referrals.code_for(db, g)
    assert referrals.owner_of(db, code) is None
    # member counts
    db.commit()
    assert overview(db)["totals"]["members"] == 5
    topics = community_week(db, utcnow())
    assert topics and topics[0].brief["numbers"]["new_members_7d"] == 5 and topics[0].brief["numbers"]["members_total"] == 5
    # sitemap: listed only once his profile is public (live)
    g.public_profile = True
    db.commit()
    assert any("GUMMY" in u for u, _ in sitemaps.profiles(db))
    mode("preview")
    assert not any("GUMMY" in u for u, _ in sitemaps.profiles(db))


def test_predictions_board_skips_official(db: Session, mode: Any) -> None:
    import inspect

    from app.predictions import service as pred

    src = inspect.getsource(pred.leaderboard)
    assert "official_ids" in src and "m.id in official" in src  # the board's member filter (no predictions data needed to see it)


# --- players: XP, badges, missions -------------------------------------------------------------------------------------------------


def test_play_pays_small_capped_xp_only_for_scoring_taps(db: Session, mode: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    mode("live")
    ann = human(db, tg=31)
    t = NOON
    assert tap(db, 31, "feed", t, monkeypatch)["points"] == 1
    assert care_xp(db, ann) == gp.RULE_XP
    assert tap(db, 31, "feed", t + 30, monkeypatch)["points"] == 0  # the game's cooldown: a spam tap, no points, no XP
    assert care_xp(db, ann) == gp.RULE_XP
    tap(db, 31, "slap", t + 60, monkeypatch)  # scored, but inside the XP cooldown
    assert care_xp(db, ann) == gp.RULE_XP
    for i, action in enumerate(("educate", "exercise", "slap", "feed", "educate", "exercise")):
        tap(db, 31, action, t + 600 * (i + 1), monkeypatch)
    assert care_xp(db, ann) == gp.RULE_DAILY_CAP  # the strict daily cap
    keys = {b for (b,) in db.execute(select(Badge.key).join(MemberBadge, MemberBadge.badge_id == Badge.id).where(MemberBadge.member_id == ann.id))}
    assert {"gg_first_feed", "gg_first_slap", "gg_kiwi"} <= keys  # the game's achievements, as Passport badges
    # a caretaker without a Passport: the game counts, the Passport has nothing to pay
    tap(db, 32, "feed", t, monkeypatch)
    assert db.scalar(select(func.count()).select_from(ReputationEvent).where(ReputationEvent.event_type == gp.RULE)) == 3


def test_on_play_never_raises(db: Session, mode: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    mode("live")
    human(db, tg=31)
    monkeypatch.setattr(gp, "sync_member", lambda *_: (_ for _ in ()).throw(RuntimeError("boom")))
    gp.on_play(db, 31, "feed", 1, [], NOON)  # logged, rolled back, never raised
    gp.on_play(db, 0, "feed", 1, [], NOON)
    gp.on_play(db, 31, "nonsense", 5, [], "not a time")


def test_preview_is_the_owner_only(db: Session, mode: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.members import missions

    mode("preview")
    owner, ann = human(db, tg=OWNER), human(db, tg=31)
    tap(db, OWNER, "feed", NOON, monkeypatch)
    tap(db, 31, "feed", NOON, monkeypatch)
    assert care_xp(db, owner) == gp.RULE_XP and care_xp(db, ann) == 0
    assert not db.scalar(select(MemberBadge.id).join(Badge, Badge.id == MemberBadge.badge_id).where(
        MemberBadge.member_id == ann.id, Badge.key.like("gg_%")))
    kinds = lambda m: {x["kind"] for x in missions.for_member(db, m)}  # noqa: E731
    assert gp.KINDS <= kinds(owner) and not (gp.KINDS & kinds(ann))
    assert gp.member_panel(db, None, ann)["visible"] is False and gp.member_panel(db, None, owner)["visible"] is True
    assert gp.member_panel(db, None, ann, admin_view=True)["visible"] is True
    assert "game.gummy_care" not in {r["event_type"] for r in service.rules_out(db)}  # listed once live
    mode("live")
    assert "game.gummy_care" in {r["event_type"] for r in service.rules_out(db)}
    mode("off")
    assert not (gp.KINDS & kinds(owner))


def test_missions_are_verified_from_the_game(db: Session, mode: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    mode("live")
    ann = human(db, tg=31)
    gp.ensure(db)
    now = utcnow()
    today = e.day_key(now.timestamp())
    monday = today - now.weekday()
    db.add(GgPlayer(tg_user_id=31, name="Ann", member_id=ann.id, points=9,
                    data={**e.new_player("Ann"), "points": 9, "days": [monday - 3, monday, monday + 1], "last": {"revive": now.timestamp() - 60}}))
    db.commit()
    gp.sync_member(db, ann)
    db.commit()
    done = {m.kind: mm for mm, m in db.execute(select(MemberMission, Mission).join(Mission, Mission.id == MemberMission.mission_id).where(
        MemberMission.member_id == ann.id, Mission.kind.in_(list(gp.KINDS))))}
    assert done["gummy_care_days"].progress == 2 and done["gummy_care_days"].status != "completed"
    assert done["gummy_revive"].status == "completed" and done["gummy_revive"].xp_awarded == 5
    assert "gummy_group_hug" not in done
    # a group hug: the tap that made it records everyone in it
    row = db.get(ExSetting, "gummy_life") or ExSetting(key="gummy_life", value={}, updated_at=now)
    t = now.timestamp()
    row.value = {"game": {"hug_at": t, "recent": [[31, t - 100], [44, t - 50], [55, t]]}}
    db.merge(row)
    db.commit()
    gp.on_play(db, 55, "feed", 1, [], t)  # 55 has no Passport; 31 was in the hug too
    gp.sync_member(db, ann)
    db.commit()
    mm = db.scalar(select(MemberMission).join(Mission, Mission.id == MemberMission.mission_id).where(
        MemberMission.member_id == ann.id, Mission.kind == "gummy_group_hug"))
    assert mm is not None and mm.status == "completed"


def test_a_new_passport_from_the_game_attaches_progress_at_once(db: Session, mode: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    mode("live")
    tap(db, 41, "feed", NOON, monkeypatch)  # plays first, no Passport
    assert db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == 41)).member_id is None
    # then "Claim your Kiwi": the join flow signs in with Telegram (members.service.sign_in_with -> link_identity)
    m = service.sign_in_with(db, {"platform": "telegram", "id": "41", "username": "p41"}, "login", None)
    db.expire_all()
    assert db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == 41)).member_id == m.id
    assert "gg_first_feed" in {b["key"] for b in service.badges_of(db, m)}
    panel = gp.member_panel(db, None, m)
    assert panel["caretaker"]["points"] == 1 and any(b["earned"] and b["achievement"] == "first_feed" for b in panel["badges"])
    btn = gp.kiwi_button(db, SimpleNamespace(gummy_passport_mode="live", gummy_welcome_mode="off"), 77)
    assert btn and "join?via=telegram" in btn["url"]
    assert gp.kiwi_button(db, SimpleNamespace(gummy_passport_mode="live", gummy_welcome_mode="off"), 41) is None  # has a Passport
    # unlinking Telegram detaches the game record
    service.link_identity(db, m, "x", "x41", "p41", "P41")
    db.commit()
    service.disconnect(db, m, "telegram")
    assert db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == 41)).member_id is None


# --- GUMMY's profile ----------------------------------------------------------------------------------------------------------------


def test_character_profile_reads_the_stored_json_defensively(db: Session, mode: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = mode("live")
    monkeypatch.setattr(settings, "gummy_wallet_mode", "off")
    from app.members import insights

    # nothing stored yet: still a page
    gp.ensure(db)
    db.commit()
    p = insights.public_profile(db, "gummy")
    assert p["official"] and p["character"]["label"] == gp.OFFICIAL_LABEL and p["character"]["wallet"] is None
    assert p["character"]["story"]["diary"] == [] and p["character"]["caretakers"]["players"] == 0
    # the game, his story and his wallet (the shapes of app/gummy_game/story.py and wallet.py)
    now = utcnow().timestamp()
    day = e.day_key(now)
    db.add(ExSetting(key="gummy_life", updated_at=utcnow(), value={
        "game": {**e.new_state(now - 9 * 86400, e.Rnd(3)), "stage": 2, "evo_xp": 1500, "revives": 2, "deaths": 3},
        "daily": {str(day): {"actions": {"feed": 4}, "players": ["1", "2"], "new": 1, "members": [], "moments": {"deaths": 1, "revives": 1}},
                  str(day - 1): {"actions": {}, "players": ["1"], "new": 0, "members": [], "moments": {"bosses_beaten": 1, "group_hugs": 2}}},
        "story": {"diary": ["Dear diary: one.", "Dear diary: two."], "memory": ["went to the casino", "met a pigeon"],
                  "adventure": {"title": "to the moon"}, "ambition": {"key": "a", "text": "reach Gigabrain"}, "ambitions_done": ["x"],
                  "job": {"key": "dj", "title": "a DJ", "outfit": "headphones", "quip": "His only track is the heart monitor."},
                  "goals": ["Reach 300 game XP"], "card": "https://example.test/card.png"}}))
    db.add(ExSetting(key="gummy_wallet", updated_at=utcnow(), value={"state": {
        "address": "GuMMyWa11et1111111111111111111111111111111", "wallet_enc": "SECRET", "balances": {"sol": 0.5, "gummy": 10.0, "at": now},
        "paper": {"opened_at": now - 86400, "notional_usd": 1000.0, "fee_rate": 0.0025, "entry_price": 0.01, "fees_usd": 1.5,
                  "history": [[int(now - 3600), 1010.0, 1012.0, 1.4], [int(now), 1020.0, 1021.0, 1.5]], "pool": {"price_usd": 0.0104}},
        "report": "Money report: paper feelings."}}))
    ann = human(db, tg=1, name="AnnCare")
    ann.public_profile = True
    shy = human(db, tg=2, name="Shy")  # private profile: never listed
    db.add_all([GgPlayer(tg_user_id=1, name="🥝 Ann", member_id=ann.id, points=50, data={"days": [day - 1, day], "counts": {"feed": 4},
                                                                                     "achievements": ["first_feed"], "friend": True}),
                GgPlayer(tg_user_id=2, name="Shy Person", member_id=shy.id, points=90, data={"days": [day], "counts": {"slap": 1}, "friend": True}),
                GgPlayer(tg_user_id=3, name="Nope", points=500, data={"days": [day]})])  # not a friend: never named
    db.commit()
    ch = insights.public_profile(db, "GUMMY")["character"]
    assert ch["companion"]["stage_name"] == "Degen GUMMY" and ch["companion"]["rank"]["key"] == gp.STAGE_KIWI[2]
    assert ch["state"]["revives"] == 2 and ch["state"]["age_days"] == 10
    assert ch["history"][0]["items"][0]["kind"] == "deaths" and {m["key"] for m in ch["milestones"] if m["done"]} >= {"back", "boss", "hugged", "week_old"}
    assert ch["story"]["diary"][0] == "Dear diary: two." and ch["story"]["adventures"] == ["to the casino"] and ch["story"]["ambition"] == "reach Gigabrain"
    assert ch["wallet"] is None  # GUMMY_WALLET_MODE off: no wallet on the page
    assert ch["story"]["job"]["title"] == "a DJ" and ch["story"]["ambitions_achieved"] == 1 and ch["goals"] == ["Reach 300 game XP"]
    assert ch["card_url"] == "https://example.test/card.png" and ch["state"]["condition"]
    assert ch["friends"] == [{"name": "Shy", "username": None, "points": 90}, {"name": "AnnCare", "username": "AnnCare", "points": 50}]
    assert ch["community"]["deaths"] == 3 and ch["community"]["bosses_beaten"] == 1 and ch["community"]["group_hugs"] == 2
    assert ch["community"]["caretakers"] == 3
    monkeypatch.setattr(settings, "gummy_wallet_mode", "paper")
    w = insights.public_profile(db, "GUMMY")["character"]["wallet"]
    assert w["address"].startswith("GuMMy") and "SECRET" not in str(w) and w["paper"]["fees_usd"] == 1.5 and w["report"]
    assert len(w["paper"]["history"]) == 1 or len(w["paper"]["history"]) == 2
    assert ch["caretakers"]["players"] == 3 and ch["caretakers"]["returning"] == 1 and [t["username"] for t in ch["caretakers"]["top"]] == ["AnnCare"]
    assert ch["welcome"] is None  # the GUMMY Welcome card shows only while the campaign is visible AND activated
    settings.gummy_welcome_mode = "live"
    st = gw.state(db)
    st["activated"] = True
    gw._save(db, st=st)
    db.commit()
    assert insights.public_profile(db, "GUMMY")["character"]["welcome"]["amount"] == int(gw.config(db)["amount"])
    settings.gummy_welcome_mode = "off"


def test_api_profile_follows_the_mode(client: TestClient, db: Session, mode: Any) -> None:
    from app.security import admin_auth

    mode("live")
    gp.ensure(db)
    db.commit()
    r = client.get("/api/members/public/GUMMY")
    assert r.status_code == 200 and r.json()["official"] is True and r.json()["character"]["label"] == gp.OFFICIAL_LABEL
    mode("preview")
    assert client.get("/api/members/public/GUMMY").status_code == 404
    db.add(admin_auth.AdminSession(token_hash=admin_auth._digest("tok"), username="owner", expires_at=utcnow() + timedelta(hours=1),
                                   last_seen_at=utcnow()))
    db.commit()
    client.cookies.set(admin_auth.COOKIE, "tok")
    assert client.get("/api/members/public/GUMMY").status_code == 200
    mode("off")
    assert client.get("/api/members/public/GUMMY").status_code == 404
    m = human(db, tg=31)
    client.cookies.set("pc_session", service.new_session(db, m, 7))
    assert client.get("/api/members/gummy-passport").json() == {"visible": False}
    mode("live")
    body = client.get("/api/members/gummy-passport").json()
    assert body["visible"] and body["profile"] == "/u/GUMMY" and body["xp_cap"] == gp.RULE_DAILY_CAP


def test_story_goals_show_as_text_and_the_card_link_appears() -> None:
    from app.members import gummy_passport as gp

    st = {"day": 20790, "goals": {"keys": ["mood60", "alive"], "result": 1, "deaths_at_start": 0, "iq_at_start": 69}}
    out = gp._goal_texts(st["goals"])
    assert out == ["keep my mood above 60", "not die today", "Result: 1 of 2"]
    assert gp._goal_texts(["a", "b"]) == ["a", "b"] and gp._goal_texts(None) == []
