"""GUMMY on the Kiwi Passport (owner, 2026-12-02): GUMMY's official character account, and the Telegram game (app/gummy_game) connected
to the members' existing Passports. Behind GUMMY_PASSPORT_MODE: off (default: nothing anywhere, the game runs exactly as before) |
preview (only the owner / admins see any of it; game XP, badges and missions only for the owner's own linked Telegram) | live.

GUMMY's account
- A real `members` row (the same table, so his public page is the ordinary /u/<username>), created idempotently by `ensure_account`.
  It is marked official by THIS module's ex_settings record ("gummy_passport": {"member_id": ...}), the same pattern as the QA member
  (a known system account identified by the server, no schema change), plus two existing flags that already keep an account off every
  board and out of the XP ledger: leaderboard_opt_out and xp_suspended. Nobody can sign in as him: no linked account, no email, no
  session is ever made for him, and his usernames are reserved (members.service.RESERVED).
- He is excluded from every competitive leaderboard, member count, XP award, reward claim (rank rewards, GUMMY Welcome), referral and
  auto badge meant for humans: each place calls `is_official` / `human` (see tests/test_gummy_passport_20261202.py for the list).
- His profile shows what the game knows: his Kiwi companion (evolving with his game stage), game XP, his own milestones, activity
  history (deaths, revives, bosses, evolutions, group hugs per day), his diary and adventures (app/gummy_game/story.py's stored JSON),
  his wallet and PAPER liquidity summary (app/gummy_game/wallet.py's stored JSON), caretaker statistics and a cosmetic frame only he has.
  Both stored documents are read defensively: a missing key is simply empty.

Players
- `on_play` (called by the game after a tap is saved) pays a little Kiwi XP through the EXISTING ledger (rule game.gummy_care: small,
  strict daily cap, cooldown; only taps that earned game points, only linked Passports, never the official account), gives the
  Passport badges matching the game's achievements (the existing badge system: kind "auto", criteria {"gummy_achievement": key}) and
  completes the GUMMY missions (the existing missions system, verified from GgPlayer data). Never raises.
- A Passport that links Telegram (members.service.link_identity) gets its caretaker record attached at once (GgPlayer.member_id).
- No new registration, no second progression: game points stay the game's; Passport XP is the Passport's, capped like everything else.
  Nothing is tied to buying tokens or to trading, and nothing here sends a message to anyone.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, true
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.gummy_game import characters

log = logging.getLogger(__name__)

KEY = "gummy_passport"  # ex_settings: {"member_id": int, "created_at": iso, "hugs": {"<tg id>": [unix, ...]}}
USERNAMES = ("GUMMY", "GUMMY_Official")  # the first one free is his (a human who already holds "gummy" keeps it)
OFFICIAL_LABEL = "Official character · autonomous"
ACCENT = "gummy"  # his frame: not in rewards.ACCENTS, so no member can pick it
RULE = "game.gummy_care"
RULE_XP = 2
RULE_DAILY_CAP = 6  # at most 3 paid taps a day
RULE_COOLDOWN = 240  # seconds between paid taps (the game's own cooldown per action is 5 min)
BADGE_PREFIX = "gg_"
STAGE_KIWI = ("egg", "chick", "scout", "royal", "mythic")  # GUMMY's game stage -> his Kiwi companion's look (rank art)
SITE = "https://pricechat.live"

MISSIONS: list[dict[str, Any]] = [
    dict(key="gg:weekly-care", kind="gummy_care_days", cadence="weekly", title="Care for GUMMY on 3 days this week", platform="telegram",
         requires_platform="telegram", verification="verified", xp=5, goal=3, priority=58,
         description="Feed, heal, educate or exercise GUMMY in the Telegram game on 3 different days this week.",
         verification_method="Days this week your linked Telegram account earned points in GUMMY Life Support (read from the game)."),
    dict(key="gg:weekly-revive", kind="gummy_revive", cadence="weekly", title="Help revive GUMMY", platform="telegram",
         requires_platform="telegram", verification="verified", xp=5, goal=1, priority=57,
         description="When GUMMY dies, it takes 3 caretakers pressing Revive. Be one of them this week.",
         verification_method="A Revive press from your linked Telegram account this week, recorded by the game."),
    dict(key="gg:weekly-hug", kind="gummy_group_hug", cadence="weekly", title="Be part of a group hug", platform="telegram",
         requires_platform="telegram", verification="verified", xp=5, goal=1, priority=56,
         description="Several caretakers looking after GUMMY within a few minutes make a group hug. Be in one this week.",
         verification_method="Your linked Telegram account was one of the caretakers when the game announced a group hug this week."),
]
BAKED_MISSIONS: list[dict[str, Any]] = [
    {**m, "key": m["key"].replace("gg:", "bk:"), "kind": m["kind"].replace("gummy_", "baked_"),
     **{f: m[f].replace("GUMMY Life Support", "BAKED's game").replace("When GUMMY dies, it takes 3 caretakers pressing Revive",
                                                                      "When BAKED goes cold, it takes 3 caretakers pressing Reheat")
        .replace("Help revive GUMMY", "Help reheat BAKED").replace("A Revive press", "A Reheat press").replace("group hug", "group chill")
        .replace("Feed, heal, educate or exercise", "Feed, fluff, lecture or move").replace("GUMMY", "BAKED")
        for f in ("title", "description", "verification_method")}} for m in MISSIONS]
MISSIONS_OF = {"gummy": MISSIONS, "baked": BAKED_MISSIONS}
KINDS = frozenset(m["kind"] for m in MISSIONS)
KINDS_OF = {k: frozenset(m["kind"] for m in ms) for k, ms in MISSIONS_OF.items()}
ALL_KINDS = frozenset().union(*KINDS_OF.values())
USERNAMES_OF = {"gummy": USERNAMES, "baked": ("BAKED", "BAKED_Official")}
KEYS = {"gummy": KEY, "baked": "baked_passport"}

# Passport badge text for the game's achievements (rules.json "achievements"); a new achievement gets a plain description.
BADGE_TEXT = {
    "first_feed": "Fed GUMMY for the first time in GUMMY Life Support.",
    "first_slap": "Gave GUMMY some tough love in GUMMY Life Support.",
    "medic": "Healed GUMMY 10 times.",
    "professor": "Taught GUMMY 20 lessons.",
    "gym": "Took GUMMY to the gym 20 times.",
    "cpr": "Helped bring GUMMY back to life.",
    "slayer": "Helped GUMMY beat a boss.",
    "caretaker": "Earned 100 caretaker points looking after GUMMY.",
    "legend": "Earned 1,000 caretaker points looking after GUMMY.",
    "kiwi": "Looked after GUMMY with a Price Chat Passport.",
    "kiwi_guardian": "Looked after GUMMY on 3 days with a Price Chat Passport.",
    "diplomat": "Looked after both GUMMY and BAKED with one Passport.",
    "double_shift": "Looked after GUMMY and BAKED on the same day, 3 times.",
}
MOMENTS = (("deaths", "💀", "died"), ("revives", "⚡", "was revived"), ("bosses_beaten", "🏆", "beat a boss"),
           ("bosses_escaped", "😵", "a boss got away"), ("evolutions", "✨", "evolved"), ("group_hugs", "🤗", "group hug"),
           ("missions", "🎯", "daily mission done"))


# --- the flag ---------------------------------------------------------------------------------------------------------------


def mode(settings: Any = None) -> str:
    return str(characters.setting(settings, "passport_mode", "off"))


def any_live() -> bool:
    for c in characters.ALL.values():
        with characters.use(c):
            if mode() == "live":
                return True
    return False


def visible(settings: Any, admin_view: bool) -> bool:
    """Who sees GUMMY's profile and the new Passport pieces: everyone (live), the owner/admins (preview), nobody (off)."""
    m = mode(settings)
    return m == "live" or (m == "preview" and admin_view)


def _owner_member(db: Session, member: Any) -> bool:
    from app.members.gummy_welcome import is_owner_tg, telegram_of

    tg = telegram_of(db, member)
    return tg is not None and str(tg.platform_user_id).lstrip("-").isdigit() and is_owner_tg(db, int(tg.platform_user_id))


def active_for(db: Session, member: Any, settings: Any = None, admin_view: bool = False) -> bool:
    """Game XP, badges and missions for this member: live = every linked Passport; preview = the owner's own (or an admin browser)."""
    m = mode(settings)
    if m == "live":
        return True
    return m == "preview" and (admin_view or _owner_member(db, member))


# --- the official account ---------------------------------------------------------------------------------------------------


def _row(db: Session, create: bool = False) -> Any:
    from app.models.exchange import ExSetting

    key = KEYS[characters.current().key]
    row = db.get(ExSetting, key)
    if row is None and create:
        row = ExSetting(key=key, value={}, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def _value(db: Session) -> dict[str, Any]:
    row = _row(db)
    return dict(row.value or {}) if row is not None else {}


def _save(db: Session, v: dict[str, Any]) -> None:
    row = _row(db, create=True)
    row.value, row.updated_at = {**v}, utcnow()  # a new dict: JSON columns save on reassignment
    db.flush()


def official_ids(db: Session) -> set[int]:
    """The official character accounts (GUMMY, BAKED). Read once per session (an account never changes once made)."""
    return set(_official(db).values())


def _official(db: Session) -> dict[str, int]:
    """{character: member id} of the accounts that exist."""
    cached = db.info.get("gg_official_ids")
    if cached is None:
        cached = {}
        for c in characters.ALL.values():
            with characters.use(c):
                mid = _value(db).get("member_id")
            if isinstance(mid, int) or (isinstance(mid, str) and mid.isdigit()):
                cached[c.key] = int(mid)
        db.info["gg_official_ids"] = cached
    return dict(cached)


def character_of(db: Session, member: Any) -> str | None:
    """Which character this official account is (None: a person)."""
    return next((k for k, mid in _official(db).items() if member is not None and mid == getattr(member, "id", None)), None)


def is_official(db: Session, member: Any) -> bool:
    return member is not None and getattr(member, "id", None) is not None and member.id in official_ids(db)


def human(db: Session) -> Any:
    """SQL: the member is a person (not an official character). Add it to any query that ranks or counts members."""
    from app.models.members import Member

    ids = official_ids(db)
    return Member.id.not_in(ids) if ids else true()


def account(db: Session) -> Any:
    from app.models.members import Member

    mid = _official(db).get(characters.current().key)
    return db.get(Member, mid) if mid else None


def ensure_account(db: Session) -> Any:
    """GUMMY's account, made the first time (idempotent). Public profile on, off every board, out of the XP ledger."""
    from app.models.members import Member

    m = account(db)
    if m is None:
        c = characters.current()
        name = next((n for n in USERNAMES_OF[c.key] if db.scalar(select(Member.id).where(Member.username_key == n.lower())) is None), None)
        if name is None:
            name = f"{c.name}_{uuid.uuid4().hex[:6]}"
        m = Member(public_id=str(uuid.uuid4()), username=name, username_key=name.lower(), username_chosen=True, display_name=c.name,
                   last_active_at=utcnow())
        db.add(m)
        db.flush()
        v = _value(db)
        v.update(member_id=m.id, created_at=utcnow().isoformat())
        _save(db, v)
        db.info.pop("gg_official_ids", None)
        from app.members.xp import audit

        audit(db, m.id, "system", "official_character_created", {"username": name, "character": c.name})
    # the flags that keep him off boards and out of the ledger, and his public page (re-applied in case anyone changed them)
    m.public_profile, m.leaderboard_opt_out, m.xp_suspended, m.passport_accent, m.status = True, True, True, characters.current().key, "active"
    m.display_name = characters.current().name
    db.flush()
    return m


# --- catalog: the XP rule, the badges, the missions (made only once the mode is on) ------------------------------------------


def _achievements() -> dict[str, dict[str, Any]]:
    from app.gummy_game import engine

    return dict(engine.RULES.get("achievements") or {})


def _prefix() -> str:
    return "gg_" if characters.current().key == "gummy" else "bk_"


def badge_key(achievement: str) -> str:
    """gg_first_feed, bk_first_feed; an achievement for playing both games is one badge, whichever game gave it: duo_diplomat."""
    shared = (_achievements().get(achievement) or {}).get("shared")
    return (("duo_" if shared else _prefix()) + achievement)[:32]


def _badge_text(achievement: str, name: str) -> str:
    c = characters.current()
    text = BADGE_TEXT.get(achievement)
    if text is None:
        return f"Earned the '{name}' achievement in {'GUMMY Life Support' if c.key == 'gummy' else c.name + chr(39) + 's game'}."
    if c.key == "baked" and not (_achievements().get(achievement) or {}).get("shared"):
        text = {"first_feed": "Brought BAKED his first snack.", "first_slap": "Poked BAKED.", "medic": "Fluffed BAKED's couch 10 times.",
                "professor": "Lectured BAKED 20 times.", "gym": "Made BAKED move 20 times.", "cpr": "Helped reheat BAKED.",
                "slayer": "Helped BAKED beat a boss."}.get(achievement, text.replace("GUMMY", "BAKED"))
    return text


def ensure_catalog(db: Session) -> None:
    """Insert what's missing: the XP rule, one badge per game achievement, the GUMMY missions. Never overwrites dashboard edits."""
    from app.members.missions import _upsert
    from app.models.members import Badge, XPRule

    if db.scalar(select(XPRule.id).where(XPRule.event_type == RULE)) is None:
        db.add(XPRule(event_type=RULE, label="Cared for GUMMY or BAKED" if characters.current().key != "gummy" else "Cared for GUMMY", xp=RULE_XP, daily_cap=RULE_DAILY_CAP, cooldown_seconds=RULE_COOLDOWN,
                      verification_source="telegram",
                      description=(f"+{RULE_XP} XP for a tap that earned points in the GUMMY or BAKED Telegram game, up to "
                                   f"{RULE_DAILY_CAP} XP a day. Taps on cooldown, while he sleeps or that earn no points pay nothing. "
                                   "Linked Telegram only. One daily cap for both games. Buying a token never earns XP.")))
    have = set(db.scalars(select(Badge.key)))
    for k, a in _achievements().items():
        if badge_key(k) not in have:
            db.add(Badge(key=badge_key(k), name=str(a.get("name") or k)[:64], kind="auto",
                         criteria={f"{characters.current().key}_achievement": k}, description=_badge_text(k, str(a.get("name") or k))))
    url = _play_url(db)
    for spec in MISSIONS_OF[characters.current().key]:
        m = _upsert(db, {**spec, "target": {"url": url}})
        if m.created_by == "system":
            m.target = {**(m.target or {}), "url": url}
    db.flush()


def ensure(db: Session, settings: Any = None) -> Any:
    """Everything this feature needs, while the mode is on. Returns GUMMY's account (None when off)."""
    if mode(settings) == "off":
        return None
    ensure_catalog(db)
    return ensure_account(db)


# --- reading the game's stored JSON (defensively) ----------------------------------------------------------------------------


def _life(db: Session) -> dict[str, Any]:
    from app.models.exchange import ExSetting

    row = db.get(ExSetting, characters.current().state_key)
    v = (row.value if row is not None else None) or {}
    return v if isinstance(v, dict) else {}


def _play_url(db: Session) -> str:
    msg = _life(db).get("msg") or {}
    link = msg.get("link") if isinstance(msg, dict) else None
    return str(link) if isinstance(link, str) and link.startswith("https://") else ("https://t.me/thepricechat" if characters.current().key == "gummy" else characters.current().links["telegram"])


def _num(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _player_of(db: Session, member: Any) -> Any:
    GgPlayer = characters.player_model()
    r = db.scalar(select(GgPlayer).where(GgPlayer.member_id == member.id))
    if r is None:
        from app.members.gummy_welcome import telegram_of

        tg = telegram_of(db, member)
        if tg is not None and str(tg.platform_user_id).lstrip("-").isdigit():
            r = db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == int(tg.platform_user_id)))
    return r


def achievements_for(db: Session, member: Any) -> set[str]:
    """The game achievements of the member's linked Telegram account, for the auto badges (badges._meets). Empty when off, for the
    official account, or (preview) for anyone but the owner. Remembered per session: achievements only ever grow."""
    if mode() == "off" or member is None or getattr(member, "id", None) is None:
        return set()
    cache = db.info.setdefault("gg_achievements", {})
    ck = (characters.current().key, member.id)
    if ck not in cache:
        got: set[str] = set()
        if not is_official(db, member) and active_for(db, member):
            r = _player_of(db, member)
            got = {str(a) for a in ((r.data or {}).get("achievements") or [])} if r is not None else set()
        cache[ck] = got
    return set(cache[ck])


def _tg_of(db: Session, member: Any) -> int | None:
    from app.members.gummy_welcome import telegram_of

    tg = telegram_of(db, member)
    return int(tg.platform_user_id) if tg is not None and str(tg.platform_user_id).lstrip("-").isdigit() else None


# --- players: XP, badges, missions ---------------------------------------------------------------------------------------------


def _week(now: datetime) -> tuple[float, float, tuple[int, int]]:
    start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    iso = now.isocalendar()
    return start.timestamp(), (start + timedelta(days=7)).timestamp(), (iso[0], iso[1])


def mission_progress(db: Session, member: Any, now: datetime | None = None) -> dict[str, int]:
    """This week's progress on each GUMMY mission, from the game's records of the member's linked Telegram account."""
    now = now or utcnow()
    me = characters.current().key
    out = {k: 0 for k in KINDS_OF[me]}
    r = _player_of(db, member)
    tg = r.tg_user_id if r is not None else _tg_of(db, member)
    lo, hi, week = _week(now)
    if r is not None:
        data = r.data or {}
        days = set()
        for d in data.get("days") or []:
            try:
                local = date(1970, 1, 1) + timedelta(days=int(d))  # the game's day key: a Dubai calendar day
            except (TypeError, ValueError, OverflowError):
                continue
            if tuple(local.isocalendar()[:2]) == week:
                days.add(local)
        out[f"{me}_care_days"] = len(days)
        last_revive = _num((data.get("last") or {}).get("revive"), -1)
        out[f"{me}_revive"] = 1 if lo <= last_revive < hi else 0
    if tg is not None:
        hugs = ((_value(db).get("hugs") or {}).get(str(tg))) or []
        out[f"{me}_group_hug"] = 1 if any(lo <= _num(t, -1) < hi for t in hugs) else 0
    return out


def sync_missions(db: Session, member: Any, now: datetime | None = None) -> None:
    """Record progress on (and pay) the GUMMY missions. A no-op while the member can't see them."""
    from app.members import missions
    from app.models.members import MemberMission, Mission

    if mode() == "off" or is_official(db, member) or not active_for(db, member):
        return
    now = now or utcnow()
    progress = None
    for mission in db.scalars(select(Mission).where(Mission.status == "active", Mission.kind.in_(list(KINDS_OF[characters.current().key])))):
        progress = progress if progress is not None else mission_progress(db, member, now)
        got = progress.get(mission.kind, 0)
        period = missions.period_for(mission.cadence, now)
        if got <= 0 and not db.scalar(select(MemberMission.id).where(MemberMission.member_id == member.id, MemberMission.mission_id == mission.id,
                                                                     MemberMission.period == period)):
            continue
        mm = missions._row(db, member, mission, period)
        if mm.status == "completed":
            continue
        mm.progress = min(int(got), mission.goal)
        if got >= mission.goal:
            missions._reward(db, member, mission, period, mm)
    db.flush()


def sync_badges(db: Session, member: Any) -> list[str]:
    """Give the GUMMY badges for the game achievements the member has (the existing auto-badge path)."""
    from app.members.badges import evaluate_auto_badges
    from app.models.members import Badge

    db.info.get("gg_achievements", {}).pop((characters.current().key, getattr(member, "id", None)), None)  # read the game's record fresh
    if not achievements_for(db, member):
        return []
    mine = list(db.scalars(select(Badge).where(Badge.kind == "auto", Badge.enabled.is_(True), Badge.key.in_([badge_key(k) for k in _achievements()]))))
    return evaluate_auto_badges(db, member, mine) if mine else []


def sync_member(db: Session, member: Any) -> None:
    """Badges and missions for a member, from the game's records (on play, on linking Telegram, when their Passport panel loads)."""
    if member is None or is_official(db, member) or member.status != "active":
        return
    sync_badges(db, member)
    sync_missions(db, member)


def _record_hug(db: Session, tg_user_id: int, now: float) -> None:
    """The tap that made a group hug: every caretaker in it gets the hug (for the mission), linked or not."""
    g = _life(db).get("game") or {}
    hug_at = _num(g.get("hug_at"), 0)
    if not hug_at or abs(now - hug_at) > 5:
        return
    who = [str(r[0]) for r in (g.get("recent") or []) if isinstance(r, (list, tuple)) and r]
    if str(tg_user_id) not in who:
        return
    v = _value(db)
    hugs = dict(v.get("hugs") or {})
    for uid in who:
        seen = [t for t in (hugs.get(uid) or []) if now - _num(t, 0) < 21 * 86400]
        if not any(abs(_num(t, 0) - hug_at) < 1 for t in seen):
            seen.append(hug_at)
        hugs[uid] = seen[-5:]
    v["hugs"] = hugs
    _save(db, v)


def on_play(db: Session, tg_user_id: int, action: str, points: int, achievements: list[str], now: Any = None) -> None:
    """Called by the game (app/gummy_game/service.handle_callback) after a tap is saved and committed. Never raises; a no-op while
    GUMMY_PASSPORT_MODE is off. `points` = the game points this tap earned (0 for cooldown/sleep/dead/useless taps: no XP),
    `achievements` = the game achievements it just unlocked (badges are synced from the stored record anyway)."""
    try:
        m = mode()
        if m == "off" or not tg_user_id:
            return
        from app.gummy_game import engine
        from app.members.gummy_welcome import is_owner_tg, member_of_tg

        if m == "preview" and not is_owner_tg(db, int(tg_user_id)):
            return
        t = now.timestamp() if isinstance(now, datetime) else _num(now, time.time()) if now is not None else time.time()
        ensure_catalog(db)
        _record_hug(db, int(tg_user_id), t)
        member = member_of_tg(db, int(tg_user_id))
        if member is None or is_official(db, member) or member.status != "active":
            db.commit()
            return
        GgPlayer = characters.player_model()
        r = db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == int(tg_user_id)))
        if r is not None and r.member_id is None:
            r.member_id = member.id
        a = (engine.RULES.get("actions") or {}).get(action)
        if a is not None and int(points or 0) > 0:  # only taps that earned game points (never cooldown / sleep / spam taps)
            from app.members import xp as ledger

            when = datetime.fromtimestamp(t, timezone.utc)
            label = str((a or {}).get("label") or action).lower()
            ledger.award(db, member, RULE, f"{characters.current().prefix}{int(tg_user_id)}:{action}:{int(t)}", reason=f"Cared for {characters.current().name} ({label})", occurred_at=when,
                         commit=False)
        sync_member(db, member)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - the game never waits on the Passport
        db.rollback()
        log.warning("GUMMY Passport on_play skipped (%s: %s)", type(exc).__name__, str(exc)[:160])


def on_telegram_linked(db: Session, member: Any, uid: str) -> None:
    """A Passport just linked this Telegram account (members.service.link_identity): their caretaker record attaches now, and their
    badges and missions follow. Never raises; nothing while the mode is off. Every character."""
    for c in characters.ALL.values():
        with characters.use(c):
            _on_telegram_linked(db, member, uid)


def _on_telegram_linked(db: Session, member: Any, uid: str) -> None:
    try:
        if mode() == "off" or not str(uid).lstrip("-").isdigit() or is_official(db, member):
            return
        GgPlayer = characters.player_model()
        r = db.scalar(select(GgPlayer).where(GgPlayer.tg_user_id == int(uid)))
        if r is None:
            return
        r.member_id = member.id
        db.flush()
        if active_for(db, member):
            ensure_catalog(db)
            with db.begin_nested():
                sync_member(db, member)
    except Exception as exc:  # noqa: BLE001
        log.warning("GUMMY Passport link skipped (%s)", type(exc).__name__)


def on_telegram_unlinked(db: Session, member: Any) -> None:
    """Telegram disconnected: the game record no longer belongs to this Passport (whatever the mode: it's their privacy)."""
    try:
        from app.models.gummy_life import BkPlayer, GgPlayer

        for model in (GgPlayer, BkPlayer):
            for r in db.scalars(select(model).where(model.member_id == member.id)):
                r.member_id = None
        db.info.pop("gg_achievements", None)
    except Exception as exc:  # noqa: BLE001
        log.warning("GUMMY Passport unlink skipped (%s)", type(exc).__name__)


def kiwi_button(db: Session, settings: Any, tg_user_id: int) -> dict[str, str] | None:
    """For the game (optional call site): a URL button that lets a caretaker WITHOUT a Passport claim their Kiwi, through the existing
    join flow (/join?via=telegram, Telegram first, so their game progress attaches the moment the Passport exists). With the GUMMY
    Welcome campaign visible and activated it's the tracked +100 GUMMY link (offer=gummy). None for members and while the mode is off."""
    try:
        from app.members import gummy_welcome as gw

        owner = gw.is_owner_tg(db, int(tg_user_id))
        if not visible(settings, owner) or gw.member_of_tg(db, int(tg_user_id)) is not None:
            return None
        if gw.visible(settings, owner) and gw.activated(db):
            return {"text": f"🎁 Claim your +{int(gw.config(db)['amount'])} GUMMY", "url": gw.join_url("game")}
        return {"text": "🪪 Get your free Passport", "url": f"{SITE}/join?via=telegram&src=game"}
    except Exception:  # noqa: BLE001
        return None


# --- GUMMY's profile ---------------------------------------------------------------------------------------------------------------


def _stage_info(g: dict[str, Any]) -> dict[str, Any]:
    from app.gummy_game import engine

    evos = list(engine.RULES.get("evolutions") or [])
    stage = max(0, min(int(_num(g.get("stage"), 0)), len(evos) - 1)) if evos else 0
    xp = int(_num(g.get("evo_xp"), 0))
    cur = evos[stage] if evos else {"name": characters.current().name, "xp": 0}
    nxt = evos[stage + 1] if stage + 1 < len(evos) else None
    span = (nxt["xp"] - cur["xp"]) if nxt else 0
    return {"stage": stage, "stage_name": cur["name"], "evo_xp": xp, "next_stage_name": nxt["name"] if nxt else None,
            "next_at": nxt["xp"] if nxt else None, "progress": round(min(1.0, max(0.0, (xp - cur["xp"]) / span)), 4) if span else 1.0,
            "stages": [e["name"] for e in evos]}


def _companion(db: Session, stage: int) -> dict[str, Any]:
    from app.members.service import rank_out
    from app.models.members import Rank

    key = STAGE_KIWI[max(0, min(stage, len(STAGE_KIWI) - 1))]
    r = db.scalar(select(Rank).where(Rank.key == key))
    return rank_out(r) if r is not None else {"level": stage + 1, "key": key, "name": key.title(), "min_xp": 0, "description": "", "art": {}}


def _trophies(db: Session) -> list[dict[str, Any]]:
    """The League championships he has won (app/gummy_game/league.py), one trophy each, for good."""
    from app.gummy_game import league

    return [{"key": f"league_{t['n']}", "name": f"🏆 League Champion, season {t['n']}", "description": f"{t['wins']} days won, {t['points']:g} points.", "done": True}
            for t in reversed(league.trophies(db, characters.current().key))]


def _milestones(g: dict[str, Any], st: dict[str, Any], totals: dict[str, int], age: int) -> list[dict[str, Any]]:
    from app.gummy_game import engine

    stage = int(_num(g.get("stage"), 0))
    revives = int(_num(g.get("revives"), 0))
    baked = characters.current().key == "baked"
    out = [{"key": "born", "name": "Found on the couch", "description": "Nobody knows how long he'd been there.", "done": True} if baked else
           {"key": "born", "name": "Born on the ward", "description": "Admitted to GUMMY Life Support.", "done": True}]
    for e in (engine.RULES.get("evolutions") or [])[1:]:
        out.append({"key": f"stage_{e['stage']}", "name": e["name"], "description": f"Evolved into {e['name']} ({e['xp']:,} game XP).",
                    "done": stage >= int(e["stage"])})
    out += [
        {"key": "back", "name": "Reheated" if baked else "Back from the dead", "description": "Revived by his caretakers.", "done": revives >= 1},
        {"key": "nine_lives", "name": "Nine lives", "description": "Revived 9 times.", "done": revives >= 9},
        {"key": "week_old", "name": f"One week on the {'couch' if baked else 'ward'}", "description": "Kept alive (mostly) for 7 days.", "done": age >= 7},
        {"key": "month_old", "name": f"One month on the {'couch' if baked else 'ward'}", "description": "30 days of lying down." if baked else "30 days of life support.", "done": age >= 30},
        {"key": "boss", "name": "Boss fighter", "description": "Beat a boss with the community.", "done": totals.get("bosses_beaten", 0) >= 1},
        {"key": "hugged", "name": "Group chilled" if baked else "Group hugged", "description": "A group chill with his caretakers." if baked else "Got a group hug from his caretakers.", "done": totals.get("group_hugs", 0) >= 1},
        {"key": "diarist", "name": "Dear diary", "description": "Wrote 7 diary entries.", "done": len(st.get("diary") or []) >= 7},
    ]
    return out


def _history(v: dict[str, Any], days: int = 14) -> tuple[list[dict[str, Any]], dict[str, int]]:
    daily = v.get("daily") or {}
    totals: dict[str, int] = {}
    out = []
    for k in sorted((x for x in daily if str(x).lstrip("-").isdigit()), key=int, reverse=True):
        d = daily.get(k) or {}
        moments = d.get("moments") or {}
        items = []
        for key, emoji, label in MOMENTS:
            n = int(_num(moments.get(key), 0))
            totals[key] = totals.get(key, 0) + n
            if n:
                items.append({"kind": key, "emoji": emoji, "label": label, "count": n})
        if len(out) < days and (items or d.get("players")):
            day = (date(1970, 1, 1) + timedelta(days=int(k))).isoformat()
            out.append({"day": day, "items": items, "caretakers": len(d.get("players") or []),
                        "actions": int(sum(int(_num(x, 0)) for x in (d.get("actions") or {}).values()))})
    return out, totals


PERSONALITY = ("A dramatic, sarcastic, hypochondriac gummy bear on life support who is completely sure he's a financial genius. He isn't. "
               "He never gives advice and never tells anyone to buy or sell.")


BAKED_PERSONALITY = ("A lazy, sarcastic, permanently chilled gummy bear who lives on a couch. Nothing impresses him, and standing up is an extreme "
                     "sport. GUMMY panics, BAKED shrugs. He never gives advice and never tells anyone to buy or sell.")


def _story(v: dict[str, Any]) -> dict[str, Any]:
    """His story from app/gummy_game/story.py's stored JSON (value["story"]): job, adventure, ambition, diary, memory. Missing = empty."""
    st = v.get("story") or {}
    if not isinstance(st, dict):
        st = {}
    diary = [str(x)[:400] for x in (st.get("diary") or []) if isinstance(x, str)]
    memory = [str(x)[:160] for x in (st.get("memory") or []) if isinstance(x, str)]
    adv = st.get("adventure") if isinstance(st.get("adventure"), dict) else None
    amb = st.get("ambition") if isinstance(st.get("ambition"), dict) else None
    job = st.get("job") if isinstance(st.get("job"), dict) else None
    card = st.get("card")
    if card is None and st.get("day") is not None:  # his story is running: today's shareable adventure card
        card = f"/api{characters.current().site_path}/card.png"
    return {"personality": PERSONALITY if characters.current().key == "gummy" else BAKED_PERSONALITY, "diary": list(reversed(diary))[:7],
            "job": {"title": job.get("title"), "quip": job.get("quip")} if job and job.get("title") else None,
            "job_today": (job or {}).get("title"), "adventure_today": (adv or {}).get("title"), "ambition": (amb or {}).get("text"),
            "ambitions_achieved": len([x for x in (st.get("ambitions_done") or []) if isinstance(x, str)]),
            "adventures": list(reversed([m[5:] for m in memory if m.startswith("went ")]))[:10],
            "memories": list(reversed([m for m in memory if not m.startswith("went ")]))[:10],
            "goals": _goal_texts(st.get("goals")),
            "card_url": card if isinstance(card, str) and (card.startswith("https://") or card.startswith("/")) else None,
            "_raw": st}


def _goal_texts(goals: Any) -> list[str]:
    """story.py keeps {"keys": [...], "result": n|None, ...} (abilities.GOALS); a plain list of strings is accepted too."""
    if isinstance(goals, dict):
        GOALS = characters.abilities_words().GOALS

        texts = [next((g["text"] for g in GOALS if g["key"] == k), None) for k in goals.get("keys") or []]
        out = [t for t in texts if t]
        if goals.get("result") is not None and out:
            out.append(f"Result: {goals['result']} of {len(out)}")
        return out[:5]
    return [str(x)[:200] for x in (goals or []) if isinstance(x, str)][:5]


def _wallet(db: Session, settings: Any) -> dict[str, Any] | None:
    """GUMMY's public wallet and PAPER portfolio from app/gummy_game/wallet.view (None while GUMMY_WALLET_MODE is off). Never the key.
    The hourly history is cut to one point a day for the page."""
    try:
        from app.gummy_game import wallet

        w = wallet.view(db, settings)
    except Exception as exc:  # noqa: BLE001 - the page works without it
        log.info("GUMMY wallet not shown (%s)", type(exc).__name__)
        return None
    if not w:
        return None
    paper = dict(w.get("paper") or {}) or None
    if paper:
        daily: dict[str, list[Any]] = {}
        for h in paper.get("history") or []:
            if isinstance(h, (list, tuple)) and len(h) >= 3:
                daily[datetime.fromtimestamp(_num(h[0]), timezone.utc).date().isoformat()] = [int(_num(h[0])), round(_num(h[1]), 2), round(_num(h[2]), 2)]
        paper["history"] = [daily[k] for k in sorted(daily)][-30:]
    return {"address": w.get("address"), "explorer": w.get("explorer"), "mode": w.get("mode") or "paper", "balances": w.get("balances") or {},
            "pool": w.get("pool"), "paper": paper, "report": w.get("report"), "note": w.get("note") or ""}


def _first_name(name: str) -> str:
    from app.gummy_game import engine

    badge = str(engine.RULES.get("member_badge") or "")
    n = (name or "").replace(badge, "").strip() if badge else (name or "").strip()
    return (n.split() or ["A friend"])[0][:24]


def friends_out(db: Session, top: int = 10) -> list[dict[str, Any]]:
    """His friends and favourite caretakers: ONLY caretakers who said yes to being his friend (story.friends / GgPlayer.data["friend"]).
    A friend with a linked Passport and a public profile is a link to it; anyone else is shown by first name only."""
    from app.models.members import Member

    GgPlayer = characters.player_model()
    try:
        from app.gummy_game import story

        consenting = story.friends(db)
    except Exception:  # noqa: BLE001
        consenting = {}
    if not consenting:
        return []
    rows = [r for r in db.scalars(select(GgPlayer).where(GgPlayer.tg_user_id.in_([int(u) for u in consenting if str(u).lstrip("-").isdigit()])))
            if (r.data or {}).get("friend")]
    rows.sort(key=lambda r: (-int(r.points or 0), r.id))
    out = []
    for r in rows[:top]:
        m = db.get(Member, r.member_id) if r.member_id else None
        public = m is not None and m.public_profile and m.status == "active" and not is_official(db, m)
        out.append({"name": m.username if public else _first_name(r.name), "username": m.username if public else None,
                    "points": int(r.points or 0)})
    return out


def caretaker_stats(db: Session, top: int = 5) -> dict[str, Any]:
    """Community caretaker numbers. Top caretakers: only Passport members with a PUBLIC profile who haven't hidden from boards."""
    from app.models.members import Member

    GgPlayer = characters.player_model()
    rows = list(db.scalars(select(GgPlayer)))
    total_actions = 0
    for r in rows:
        total_actions += int(sum(int(_num(x, 0)) for x in (((r.data or {}).get("counts")) or {}).values()))
    people = db.execute(select(GgPlayer, Member).join(Member, Member.id == GgPlayer.member_id).where(
        Member.public_profile.is_(True), Member.status == "active", Member.leaderboard_opt_out.is_(False), human(db),
        GgPlayer.points > 0).order_by(GgPlayer.points.desc(), GgPlayer.id).limit(top)).all()
    from app.gummy_game import engine

    def title(r: Any) -> str | None:
        ach = (r.data or {}).get("achievements") or []
        a = (engine.RULES.get("achievements") or {}).get(ach[-1]) if ach else None
        return a.get("title") if a else None

    return {"players": len(rows), "returning": sum(1 for r in rows if len((r.data or {}).get("days") or []) >= 2),
            "passport_players": sum(1 for r in rows if r.member_id), "actions": total_actions,
            "points": int(sum(r.points for r in rows)),
            "top": [{"username": m.username, "points": int(r.points), "title": title(r)} for r, m in people]}


def community_milestones(db: Session, g: dict[str, Any], totals: dict[str, int]) -> dict[str, Any]:
    """What the community has been through with him: deaths, revives, bosses beaten, evolutions, group hugs (the game's daily record, kept
    30 days, so these are recent counts except deaths/revives, which are all time), and how many caretakers he has (as service.stats counts them)."""
    from sqlalchemy import func

    GgPlayer = characters.player_model()
    players = int(db.scalar(select(func.count()).select_from(GgPlayer)) or 0)  # = service.stats()["players"], without its write
    return {"deaths": int(_num(g.get("deaths"), 0)), "revives": int(_num(g.get("revives"), 0)),
            "bosses_beaten": totals.get("bosses_beaten", 0), "evolutions": max(int(_num(g.get("stage"), 0)), totals.get("evolutions", 0)),
            "group_hugs": totals.get("group_hugs", 0), "caretakers": players}


def character(db: Session, settings: Any, admin_view: bool = False) -> dict[str, Any]:
    """The official-character part of GUMMY's public profile (insights.public_profile adds it when the member is him)."""
    from app.gummy_game import engine
    from app.members import gummy_welcome as gw

    c = characters.current()
    baked = c.key == "baked"
    v = _life(db)
    g = v.get("game") if isinstance(v.get("game"), dict) else {}
    now = time.time()
    info = _stage_info(g)
    age = int((now - _num(g.get("born_at"), now)) // 86400) if g.get("born_at") else 0
    try:
        cond = engine.condition(g, now) if g.get("stats") else None
    except Exception:  # noqa: BLE001
        cond = None
    history, totals = _history(v)
    story = _story(v)
    raw = story.pop("_raw")
    welcome = None
    if not baked and gw.visible(settings, admin_view) and gw.activated(db):
        welcome = {"amount": int(gw.config(db)["amount"]), "url": gw.join_url("profile")}
    stats = g.get("stats") if isinstance(g.get("stats"), dict) else {}
    return {
        "official": True, "label": OFFICIAL_LABEL, "name": c.name, "key": c.key,
        "tagline": "GUMMY's best friend and exact opposite." if baked else "The first official autonomous character inside Price Chat.",
        "about": ("BAKED is Price Chat's second official autonomous character: a gummy bear on a couch, looked after by the community in the "
                  "Telegram game. He isn't a person, so he's never on a leaderboard, never counted as a member and never takes a reward.")
        if baked else ("GUMMY is Price Chat's official autonomous character: a gummy bear on life support, kept alive by the community in the "
                  "Telegram game. He isn't a person, so he's never on a leaderboard, never counted as a member and never takes a reward."),
        "companion": {"rank": _companion(db, info["stage"]), **info},
        "state": {"alive": not bool(g.get("dead")), "condition": cond, "cause": g.get("cause"), "age_days": age + 1 if g else 0,
                  "deaths": int(_num(g.get("deaths"), 0)), "revives": int(_num(g.get("revives"), 0)),
                  "stats": {k: round(_num(stats.get(k), 0)) for k in ("health", "food", "happy", "iq") if k in stats},
                  "feed": [str(x)[:200] for x in (g.get("feed") or []) if isinstance(x, str)][:3],
                  "picture": f"/api{c.site_path}/life.gif?{info['stage']}%3A{cond or 'ok'}", "play_url": _play_url(db)},
        "milestones": _trophies(db) + _milestones(g, raw, totals, age),
        "history": history,
        "story": story,
        "goals": story["goals"], "card_url": story["card_url"],  # filled by app/gummy_game/story.py when it has them
        "wallet": _wallet(db, settings),
        "caretakers": caretaker_stats(db),
        "community": community_milestones(db, g, totals),
        "friends": friends_out(db),
        "cosmetics": {"frame": c.key, "name": "Sofa green frame" if baked else "Gummy glass frame", "note": f"Only {c.name} has this frame."},
        "welcome": welcome,
        "excluded": ["Leaderboards", "Member counts", "XP and rank rewards", "GUMMY Welcome claims", "Referrals"],
        "friend": _other_profile(db, settings, admin_view),
    }


def _other_profile(db: Session, settings: Any, admin_view: bool) -> dict[str, Any] | None:
    """The other character, when his own profile may be seen by this viewer, and where the two of them stand."""
    from app.gummy_game import duo

    with characters.use(characters.other()) as o:
        if not visible(settings, admin_view):
            return None
        a = account(db)
        st = duo.state(db)
        return {"name": o.name, "profile": f"/u/{a.username}" if a is not None else None, "page": o.site_path,
                "label": duo.friendship_label(int(st.get("friendship", 20)))}


def member_panel(db: Session, settings: Any, member: Any, admin_view: bool = False) -> dict[str, Any]:
    """The signed-in member's GUMMY section on their Passport: their caretaker record, GUMMY badges, today's game XP, a link to his
    profile and the welcome card (only when the campaign is visible and activated)."""
    from app.members import gummy_welcome as gw
    from app.members import xp as ledger
    from app.models.members import Badge, MemberBadge, ReputationEvent
    from sqlalchemy import func

    if member is None or not visible(settings, admin_view or _owner_member(db, member)):
        return {"visible": False}
    gummy = ensure(db, settings)
    if is_official(db, member):
        return {"visible": False}
    sync_member(db, member)
    from app.gummy_game import service as game

    from app.gummy_game import goals

    rec = game.member_view(db, member.id)
    owned = {k for (k,) in db.execute(select(Badge.key).join(MemberBadge, MemberBadge.badge_id == Badge.id).where(
        MemberBadge.member_id == member.id, Badge.key.in_([badge_key(k) for k in _achievements()])))}
    today = ledger.day_of(utcnow())
    paid = int(db.scalar(select(func.coalesce(func.sum(ReputationEvent.xp), 0)).where(
        ReputationEvent.member_id == member.id, ReputationEvent.event_type == RULE, ReputationEvent.day == today, ReputationEvent.xp > 0)) or 0)
    badges = [{"key": badge_key(k), "achievement": k, "name": a.get("name"), "title": a.get("title"), "earned": badge_key(k) in owned,
               "description": _badge_text(k, str(a.get("name") or k))} for k, a in _achievements().items()]
    welcome = None
    if characters.current().key == "gummy" and gw.visible(settings, admin_view) and gw.activated(db):
        st = gw.status(db, settings, member, admin_view)
        if st["state"] not in ("sent", "rejected"):
            welcome = {"amount": st["amount"], "state": st["state"], "url": "/earn#gummy-welcome"}
    db.commit()
    return {"visible": True, "character": characters.current().key, "name": characters.current().name, "mode": mode(settings), "linked_telegram": _tg_of(db, member) is not None, "caretaker": rec, "badges": badges,
            "xp_today": paid, "xp_cap": RULE_DAILY_CAP, "xp_per_tap": RULE_XP, "play_url": _play_url(db),
            "profile": f"/u/{gummy.username}" if gummy is not None else None, "welcome": welcome,
            "rewards": goals.member_view(db, settings, member)}


def admin_status(db: Session, settings: Any) -> dict[str, Any]:
    from app.members.service import badges_of
    from app.models.members import ReputationEvent
    from sqlalchemy import func

    gummy = account(db)
    paid = db.execute(select(func.count(func.distinct(ReputationEvent.member_id)), func.coalesce(func.sum(ReputationEvent.xp), 0)).where(
        ReputationEvent.event_type == RULE)).one()
    return {"mode": mode(settings), "account": {"username": gummy.username, "public_id": gummy.public_id, "profile": f"/u/{gummy.username}",
                                                "badges": len(badges_of(db, gummy))} if gummy is not None else None,
            "xp_rule": RULE, "xp_paid": {"members": int(paid[0] or 0), "xp": int(paid[1] or 0)}, "caretakers": caretaker_stats(db)}
