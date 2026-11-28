"""Growth Center: the flag (off records nothing), joins and named links, first-party website visits (no IP, no tracker, DNT/GPC
honoured), the one-time Telegram -> Passport nudge (only real pending XP, quiet group replies that delete themselves, limits, never
a DM), retention kept apart from lifetime activity, per-channel conversion, the weekly digest and the bot's permission check.
MADE-UP people, ids and numbers."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.growth_center import rules
from app.growth_center import service as gc
from app.growth_center import telegram as gctg
from app.members import service as members
from app.members.catalog import ensure_catalog
from app.models.growth_center import GcDaily, GcJoin, GcLink, GcNudge, GcSalt, GcSignup, GcVisit, GcVisitor
from app.models.telegram import TelegramMessage, TelegramSource, TgStrike

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
CHAT = -1009100000001
ADMIN = 999


def _on(monkeypatch: pytest.MonkeyPatch, nudge: str = "off", welcome: str = "off", digest: str = "off") -> Any:
    s = get_settings()
    monkeypatch.setattr(s, "growth_center_mode", "on")
    monkeypatch.setattr(s, "growth_nudge_mode", nudge)
    monkeypatch.setattr(s, "growth_welcome_mode", welcome)
    monkeypatch.setattr(s, "growth_digest_mode", digest)
    return s


def _group(db: Session) -> int:
    src = TelegramSource(chat_id=CHAT, display_name="Price Chat", chat_type="supergroup", username="thepricechat", enabled=True)
    db.add(src)
    db.commit()
    return src.id


_mid = iter(range(1, 10_000))


def _msg(db: Session, src: int, uid: int, at: datetime, text: str = "what a move on btc today", name: str = "Ana Test") -> int:
    m = next(_mid)
    db.add(TelegramMessage(source_id=src, chat_id=CHAT, message_id=m, author_id=uid, author_name=name, author_is_bot=False, sent_at=at, text=text))
    db.commit()
    return m


class Bot:
    def __init__(self, admins: tuple[int, ...] = (ADMIN,), rights: dict[str, Any] | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.deleted: list[tuple[Any, int]] = []
        self.links: list[str] = []
        self.revoked: list[str] = []
        self._admins = admins
        self.rights = rights or {"status": "administrator", "can_invite_users": True, "can_delete_messages": True, "can_pin_messages": False}

    async def get_chat_administrators(self, chat: Any) -> list[dict[str, Any]]:
        return [{"user": {"id": a}} for a in self._admins]

    async def send_message(self, chat: Any, text: str, buttons: Any = None, html: bool = False, reply_to: int | None = None, silent: bool = False) -> dict[str, Any]:
        self.sent.append({"chat": chat, "text": text, "buttons": buttons, "reply_to": reply_to, "silent": silent})
        return {"message_id": 500 + len(self.sent)}

    async def delete_message(self, chat: Any, message_id: int) -> None:
        self.deleted.append((chat, message_id))

    async def create_invite_link(self, chat: Any, name: str) -> str:
        self.links.append(name)
        return f"https://t.me/+{name}"

    async def revoke_invite_link(self, chat: Any, link: str) -> None:
        self.revoked.append(link)

    async def get_me(self) -> dict[str, Any]:
        return {"id": 42, "can_read_all_group_messages": False}

    async def get_chat_member(self, chat: Any, uid: int) -> dict[str, Any]:
        return self.rights


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---------------------------------------------------------------- the switch


def test_off_records_nothing_and_hides_everything(client: Any, db: Session) -> None:
    s = get_settings()
    assert s.growth_center_mode == "off" and gc.sub(s, "nudge") == "off"
    assert client.post("/api/members/v", json={"p": "/", "r": "https://t.me/thepricechat"}).status_code == 204
    assert db.scalar(select(func.count(GcVisit.id))) == 0
    assert client.get("/api/growth-center/overview").status_code == 404
    assert client.get("/api/members/g/whatever", follow_redirects=False).headers["location"].startswith("/passport")


# ---------------------------------------------------------------- joins and named links


def test_joins_are_attributed_to_named_links_and_counted_once(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    _group(db)
    bot = Bot()
    yt = _run(gc.create_link(db, bot, "youtube", "", "owner"))
    assert yt.name == "pc-youtube" and bot.links == ["pc-youtube"]
    assert _run(gc.create_link(db, bot, "youtube", "", "owner")).id == yt.id and bot.links == ["pc-youtube"]  # one live link per source
    at = int(NOW.timestamp())
    cm = {"update_id": 1, "chat_member": {"chat": {"id": CHAT, "username": "thepricechat"}, "date": at, "old_chat_member": {"status": "left"},
                                          "new_chat_member": {"status": "member", "user": {"id": 7001, "first_name": "A"}},
                                          "invite_link": {"name": "pc-youtube"}}}
    svc = {"update_id": 2, "message": {"chat": {"id": CHAT, "username": "thepricechat"}, "date": at, "message_id": 9,
                                       "new_chat_members": [{"id": 7001, "first_name": "A"}]}}
    assert gc.record_update(db, svc) == 1 and gc.record_update(db, cm) == 0  # the same join seen twice: one row, with its link
    db.commit()
    row = db.scalar(select(GcJoin).where(GcJoin.tg_user_id == 7001))
    assert row.source == "youtube" and row.link_name == "pc-youtube"
    plain = {"update_id": 3, "chat_member": {"chat": {"id": CHAT}, "date": at, "old_chat_member": {"status": "left"},
                                             "new_chat_member": {"status": "member", "user": {"id": 7002}}}}
    left = {"update_id": 4, "chat_member": {"chat": {"id": CHAT}, "date": at + 60, "old_chat_member": {"status": "member"},
                                            "new_chat_member": {"status": "left", "user": {"id": 7002}}}}
    other = {"update_id": 5, "chat_member": {"chat": {"id": -555, "username": "elsewhere"}, "date": at, "old_chat_member": {"status": "left"},
                                             "new_chat_member": {"status": "member", "user": {"id": 7003}}}}
    assert gc.record_update(db, plain) == 1 and gc.record_update(db, left) == 1 and gc.record_update(db, other) == 0
    assert gc.record_update(db, plain) == 0  # idempotent
    db.commit()
    assert db.scalar(select(GcJoin.source).where(GcJoin.tg_user_id == 7002, GcJoin.kind == "join")) == "unattributed"
    _run(gc.revoke_link(db, bot, yt.id))
    assert bot.revoked == [yt.url] and db.get(GcLink, yt.id).revoked_at is not None


# ---------------------------------------------------------------- website analytics


def test_visits_are_counted_without_storing_anyone(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    _on(monkeypatch)
    ua = {"user-agent": "Mozilla/5.0 (iPhone) Safari/605"}
    assert client.post("/api/members/v", json={"p": "/predictions?x=1", "r": "https://t.me/thepricechat"}, headers=ua).status_code == 204
    client.post("/api/members/v", json={"p": "/passport", "r": "https://pricechat.live/predictions"}, headers=ua)  # internal: keeps "telegram"
    client.post("/api/members/v", json={"p": "/", "us": "YouTube", "uc": "shorts-nov"}, headers={"user-agent": "Mozilla/5.0 (Windows) Chrome/130"})
    client.post("/api/members/v", json={"p": "/"}, headers={"user-agent": "Googlebot/2.1"})  # a crawler
    client.post("/api/members/v", json={"p": "/"}, headers={**ua, "sec-gpc": "1"})  # Global Privacy Control: not counted
    client.post("/api/members/v", json={"p": "/"}, headers={**ua, "dnt": "1"})  # Do Not Track: not counted
    rows = {(v.path, v.source): (v.views, v.visitors) for v in db.scalars(select(GcVisit))}
    assert rows[("/predictions", "telegram")] == (1, 1) and rows[("/passport", "telegram")] == (1, 0)
    assert rows[("/", "youtube")] == (1, 1) and sum(v for v, _ in rows.values()) == 3
    keys = db.scalars(select(GcVisitor.vkey)).all()
    assert len(keys) == 2 and all(len(k) == 24 and "." not in k for k in keys)  # a short salted hash, never an address
    assert gc.classify("https://www.google.com/search", "", "", "pricechat.live") == "search"
    assert gc.classify("", "", "", "pricechat.live") == "direct" and gc.clean_path("/u/somebody/x") == "/u/:member/x"
    # a day later the keys and the salt are gone, so nothing can be matched across days
    gc.forget_old_visitors(db, utcnow_plus(days=3))
    assert db.scalar(select(func.count(GcVisitor.id))) == 0 and db.scalar(select(func.count(GcSalt.id))) == 0


def utcnow_plus(days: int) -> datetime:
    from app.db.base import utcnow

    return utcnow() + timedelta(days=days)


def test_a_new_passport_is_attributed_to_the_visit_source(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    ensure_catalog(db)
    m = members.create_member(db)
    db.commit()
    ua = "Mozilla/5.0 (Android) Chrome/130"
    gc.record_visit(db, path="/", referrer="https://youtube.com/shorts/abc", ua=ua, ip="203.0.113.9")
    gc.record_visit(db, path="/passport", referrer="", ua=ua, ip="203.0.113.9", member=m)
    assert db.scalar(select(GcSignup.source).where(GcSignup.member_id == m.id)) == "youtube"
    old = members.create_member(db)
    old.created_at = old.created_at - timedelta(days=3)  # an existing Passport visiting is not a sign-up
    db.commit()
    gc.record_visit(db, path="/passport", referrer="", ua=ua, ip="203.0.113.9", member=old)
    assert db.scalar(select(GcSignup.id).where(GcSignup.member_id == old.id)) is None


# ---------------------------------------------------------------- the Telegram -> Passport nudge


def _regular(db: Session, src: int, uid: int, days: int, name: str = "Ana Test", last_minutes_ago: int = 2) -> int:
    for d in range(days, 0, -1):
        _msg(db, src, uid, NOW - timedelta(days=d, hours=2), name=name)
    return _msg(db, src, uid, NOW - timedelta(minutes=last_minutes_ago), name=name)


def test_who_is_eligible(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    src = _group(db)
    _regular(db, src, 101, 3)  # eligible
    _regular(db, src, 102, 1)  # not enough days
    _regular(db, src, 103, 4, last_minutes_ago=60)  # eligible, but nothing fresh to reply to
    _regular(db, src, ADMIN, 5)  # an admin
    _regular(db, src, 104, 5)  # struck this week
    db.add(TgStrike(chat_id=CHAT, user_id=104, user_name="x", rule=1, by="bot", created_at=NOW - timedelta(days=1), updated_at=NOW))
    _regular(db, src, 105, 5)  # already has a Passport
    ensure_catalog(db)
    m = members.create_member(db)
    members.link_identity(db, m, "telegram", "105", None, "Lin")
    db.commit()
    monkeypatch.setattr(gc, "utcnow", lambda: NOW)
    ready = gc.candidates(db, NOW, {ADMIN})
    assert [c["tg_user_id"] for c in ready] == [101] and ready[0]["active_days"] == 4 and ready[0]["pending_predictor_xp"] == 0
    assert {c["tg_user_id"] for c in gc.candidates(db, NOW, {ADMIN}, recent_only=False)} == {101, 103}


def test_the_nudge_is_a_quiet_one_time_group_reply_that_deletes_itself(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    s = _on(monkeypatch, nudge="live")
    src = _group(db)
    last = _regular(db, src, 101, 3, name="Ana Test")
    bot = Bot()
    monkeypatch.setattr(gctg, "utcnow", lambda: NOW)
    monkeypatch.setattr(gc, "utcnow", lambda: NOW)
    out = _run(gctg.run(db, bot, s))
    assert out["nudged"] == 1 and len(bot.sent) == 1
    sent = bot.sent[0]
    assert sent["chat"] == CHAT and sent["reply_to"] == last and sent["silent"]  # in the group, replying to their own message, no sound
    assert "Ana" in sent["text"] and "4 days" in sent["text"] and "Predictor XP" not in sent["text"]  # no pending XP claimed when there is none
    row = db.scalar(select(GcNudge))
    assert sent["buttons"][0][0]["url"].endswith(f"/api/members/g/{row.token}")
    _msg(db, src, 101, NOW - timedelta(minutes=1))
    assert _run(gctg.run(db, bot, s))["nudged"] == 0 and len(bot.sent) == 1  # once, ever
    monkeypatch.setattr(gctg, "utcnow", lambda: NOW + rules.NUDGE_DELETE_AFTER + timedelta(seconds=1))
    assert _run(gctg.delete_due(db, bot)) == 1 and bot.deleted == [(CHAT, 501)]
    assert all(m["chat"] == CHAT for m in bot.sent)  # never a private message


def test_dry_mode_sends_nothing_and_the_group_limit_holds(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    s = _on(monkeypatch, nudge="dry")
    src = _group(db)
    _regular(db, src, 101, 3)
    bot = Bot()
    monkeypatch.setattr(gctg, "utcnow", lambda: NOW)
    assert _run(gctg.run(db, bot, s))["dry"] == 1 and bot.sent == []
    assert db.scalar(select(GcNudge.status)) == "dry"
    # live, but the hour's allowance is used up
    monkeypatch.setattr(s, "growth_nudge_mode", "live")
    for i in range(rules.NUDGE_PER_HOUR):
        db.add(GcNudge(kind="passport", tg_user_id=9000 + i, chat_id=CHAT, status="sent", sent_at=NOW - timedelta(minutes=5), token=f"t{i}", details={}))
    db.commit()
    _regular(db, src, 106, 3)
    assert gc.room(db, NOW) == 0
    assert _run(gctg.run(db, bot, s))["nudged"] == 0 and bot.sent == []


def test_no_admin_list_means_no_nudge(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    s = _on(monkeypatch, nudge="live")
    src = _group(db)
    _regular(db, src, 101, 3)
    monkeypatch.setattr(gctg, "utcnow", lambda: NOW)
    assert _run(gctg.run(db, Bot(admins=()), s))["nudged"] == 0


def test_a_click_and_a_linked_passport_are_counted_as_conversion(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    _on(monkeypatch)
    row = GcNudge(kind="passport", tg_user_id=101, chat_id=CHAT, status="sent", sent_at=NOW, token="tok123", details={})
    db.add(row)
    db.commit()
    r = client.get("/api/members/g/tok123", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/passport?src=tg-nudge"
    ensure_catalog(db)
    m = members.create_member(db)
    members.link_identity(db, m, "telegram", "101", None, "Ana")
    db.commit()
    db.refresh(row)
    assert row.clicked_at is not None and row.converted_member_id == m.id


def test_welcome_only_for_a_first_ever_message(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    s = _on(monkeypatch, welcome="live")
    src = _group(db)
    _msg(db, src, 201, NOW - timedelta(days=20))  # an old member's message today is not a first message
    _msg(db, src, 201, NOW - timedelta(minutes=1))
    first = _msg(db, src, 202, NOW - timedelta(minutes=1), name="Bo New")
    bot = Bot()
    monkeypatch.setattr(gctg, "utcnow", lambda: NOW)
    out = _run(gctg.run(db, bot, s))
    assert out["welcomed"] == 1 and bot.sent[0]["reply_to"] == first and "Bo" in bot.sent[0]["text"]
    assert _run(gctg.run(db, bot, s))["welcomed"] == 0


# ---------------------------------------------------------------- numbers


def test_retention_is_kept_apart_from_lifetime_activity(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    src = _group(db)
    base = NOW - timedelta(days=20)
    _msg(db, src, 301, base)
    _msg(db, src, 301, base + timedelta(days=3))  # came back within 7 days
    _msg(db, src, 302, base)  # never came back
    _msg(db, src, 303, base + timedelta(hours=1))
    _msg(db, src, 303, base + timedelta(days=12))  # came back, but after 7 days
    _msg(db, src, 304, NOW - timedelta(days=2))  # too new: not in the 7-day number yet
    r = gc.retention(db, NOW)
    assert r["d7_people"] == 3 and r["d7"] == pytest.approx(33.3)
    life = gc.lifetime(db)
    assert life["posters"] == 4 and life["one_day"] == 2 and life["one_day_share"] == 50.0
    assert next(c for c in r["cohorts"] if c["people"] == 1 and c["week"] >= (NOW - timedelta(days=8)).date().isoformat())["d7"] is None


def test_channels_are_converted_within_themselves(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    from app.models.content_items import ContentItem, ContentItemMetric
    from app.models.social import SocialPost
    from app.models.social_intel import SocialPostMetric

    s = _on(monkeypatch)
    _group(db)
    p = SocialPost(platform="x", external_id="1", author_handle="pricechat", text="t", is_own=True, status="published", posted_at=NOW - timedelta(days=2))
    db.add(p)
    db.flush()
    db.add(SocialPostMetric(post_id=p.id, captured_at=NOW, source="api", impressions=2000, profile_visits=10, url_clicks=4))
    item = ContentItem(platform="youtube", external_id="v1", content_type="short", title="s", url="u")
    db.add(item)
    db.flush()
    db.add(ContentItemMetric(item_id=item.id, captured_at=NOW - timedelta(days=3), views=100))
    db.add(ContentItemMetric(item_id=item.id, captured_at=NOW - timedelta(days=1), views=5100))
    db.commit()
    gc.rollup(db, NOW)
    o = gc.overview(db, s, NOW, 30)
    x, yt = o["channels"]["x"], o["channels"]["youtube"]
    assert x["impressions"] == 2000 and x["visit_rate"] == 0.5 and x["click_rate"] == 0.2
    assert yt["views"] == 5000 and "click_rate" not in yt  # YouTube doesn't report clicks: no rate is invented
    assert "x_plus_youtube" not in str(o)


def test_dashboard_and_digest_routes(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    s = _on(monkeypatch, digest="draft")
    src = _group(db)
    from app.db.base import utcnow

    now = utcnow()
    _msg(db, src, 401, now - timedelta(days=3))
    r = client.get("/api/growth-center/overview?period=7")
    assert r.status_code == 200
    body = r.json()
    assert {"tiles", "tg_to_passport", "retention", "lifetime", "channels", "acquisition", "definitions"} <= set(body)
    d = client.get("/api/growth-center/digest").json()
    assert d["digest"]["status"] == "draft" and "Price Chat this week" in d["digest"]["text"] and "/passport" in d["digest"]["text"]
    bot = Bot()
    monkeypatch.setattr("app.api.routes.growth_center._client", lambda runtime: _Closing(bot))
    assert client.post("/api/growth-center/digest/send").status_code == 200 and len(bot.sent) == 1 and bot.sent[0]["silent"]
    assert client.post("/api/growth-center/digest/send").status_code == 409  # once a week
    perms = client.get("/api/growth-center/permissions").json()["permissions"]
    got = {p["key"]: p["granted"] for p in perms}
    assert got["is_admin"] and got["can_invite_users"] and got["can_read_all_group_messages"] and not got["can_pin_messages"]
    monkeypatch.setattr(s, "growth_digest_mode", "off")
    assert client.post("/api/growth-center/digest/send").status_code == 400


def test_links_route_explains_a_missing_permission(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    _on(monkeypatch)
    _group(db)

    class NoRight(Bot):
        async def create_invite_link(self, chat: Any, name: str) -> str:
            raise RuntimeError("Bad Request: not enough rights to manage chat invite link")

    monkeypatch.setattr("app.api.routes.growth_center._client", lambda runtime: _Closing(NoRight()))
    r = client.post("/api/growth-center/links", json={"source": "youtube"})
    assert r.status_code == 409 and "permissions" in r.json()["detail"]
    monkeypatch.setattr("app.api.routes.growth_center._client", lambda runtime: _Closing(Bot()))
    assert client.post("/api/growth-center/links", json={"source": "nope"}).status_code == 400
    ok = client.post("/api/growth-center/links", json={"source": "website"}).json()["link"]
    assert ok["name"] == "pc-website"
    assert client.get("/api/website/home").json().get("telegram_join") == ok["url"]


class _Closing:
    def __init__(self, bot: Any) -> None:
        self._bot = bot

    def __getattr__(self, name: str) -> Any:
        return getattr(self._bot, name)

    async def aclose(self) -> None:
        return None


def test_dry_mode_never_uses_up_the_one_time_nudge(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    s = _on(monkeypatch, nudge="dry")
    src = _group(db)
    _regular(db, src, 101, 6)
    _regular(db, src, 102, 4)
    bot = Bot()
    monkeypatch.setattr(gctg, "utcnow", lambda: NOW)
    assert _run(gctg.run(db, bot, s))["dry"] == 1
    assert _run(gctg.run(db, bot, s))["dry"] == 1  # the next person, not the same one again
    assert _run(gctg.run(db, bot, s))["dry"] == 0 and db.scalar(select(func.count(GcNudge.id))) == 2
    monkeypatch.setattr(s, "growth_nudge_mode", "live")
    assert _run(gctg.run(db, bot, s))["nudged"] == 1 and len(bot.sent) == 1  # going live: the dry-logged person gets the real one
    row = db.scalar(select(GcNudge).where(GcNudge.status == "sent"))
    assert row.tg_user_id == 101 and db.scalar(select(func.count(GcNudge.id))) == 2


def test_active_days_never_exceed_the_window(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    src = _group(db)
    _regular(db, src, 101, 20)
    c = gc.candidates(db, NOW, {ADMIN})[0]
    assert c["active_days"] <= rules.NUDGE_WINDOW.days and gctg.nudge_text(c).count("14 days") == 1
