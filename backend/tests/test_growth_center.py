"""Growth Center, measurement only: the flag (off records nothing and hides everything), no send path anywhere (a recording fake bot
sees zero sends), named links created only by the admin's button, joins attributed per source, the per-source funnel, first-party
website visits (no IP, no tracker, DNT/GPC honoured), lessons with sample sizes and their before/after verdicts.
MADE-UP people, ids and numbers."""

from __future__ import annotations

import asyncio
import inspect
import pathlib
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.growth_center import lessons, rules
from app.growth_center import service as gc
from app.members import service as members
from app.members.catalog import ensure_catalog
from app.models.growth_center import GcJoin, GcLesson, GcLink, GcSalt, GcSignup, GcVisit, GcVisitor
from app.models.telegram import TelegramMessage, TelegramSource

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
CHAT = -1009100000001
SENDS = {"send_message", "send_photo", "send_video", "send_animation", "send_document", "send_media_group", "send_poll", "edit_message_text",
         "edit_message_caption", "delete_message", "pin_chat_message", "unpin_chat_message", "forward_message", "copy_message",
         "restrict_chat_member", "ban_chat_member", "answer_callback"}


def _on(monkeypatch: pytest.MonkeyPatch) -> Any:
    s = get_settings()
    monkeypatch.setattr(s, "growth_center_mode", "on")
    return s


def _group(db: Session) -> int:
    src = TelegramSource(chat_id=CHAT, display_name="Price Chat", chat_type="supergroup", username="thepricechat", enabled=True)
    db.add(src)
    db.commit()
    return src.id


_mid = iter(range(1, 1_000_000))


def _msg(db: Session, src: int, uid: int, at: datetime, commit: bool = True) -> None:
    db.add(TelegramMessage(source_id=src, chat_id=CHAT, message_id=next(_mid), author_id=uid, author_name="Test Person", author_is_bot=False,
                           sent_at=at, text="what a move on btc today"))
    if commit:
        db.commit()


def _join(db: Session, uid: int, at: datetime, source: str, kind: str = "join") -> None:
    db.add(GcJoin(event_key=f"t:{uid}:{kind}:{at.timestamp()}", tg_user_id=uid, chat_id=CHAT, kind=kind, joined_at=at,
                  link_name=gc.link_name(source) if source in rules.SOURCES else None, source=source if kind == "join" else ""))


class Bot:
    """A fake Telegram bot that records every call by name. Sends are anything in SENDS."""

    def __init__(self, rights: dict[str, Any] | None = None) -> None:
        self.calls: list[str] = []
        self.links: list[str] = []
        self.revoked: list[str] = []
        self.rights = rights or {"status": "administrator", "can_invite_users": True}

    def sends(self) -> list[str]:
        return [c for c in self.calls if c in SENDS or c.startswith("send")]

    async def create_invite_link(self, chat: Any, name: str) -> str:
        self.calls.append("create_invite_link")
        self.links.append(name)
        return f"https://t.me/+{name}"

    async def revoke_invite_link(self, chat: Any, link: str) -> None:
        self.calls.append("revoke_invite_link")
        self.revoked.append(link)

    async def get_me(self) -> dict[str, Any]:
        self.calls.append("get_me")
        return {"id": 42, "can_read_all_group_messages": False}

    async def get_chat_member(self, chat: Any, uid: int) -> dict[str, Any]:
        self.calls.append("get_chat_member")
        return self.rights

    async def aclose(self) -> None:
        return None

    def __getattr__(self, name: str) -> Any:  # any other method (send_message, delete_message, pin ...) is recorded, and does nothing
        if name.startswith("_"):
            raise AttributeError(name)

        async def call(*args: Any, **kwargs: Any) -> dict[str, Any]:
            self.calls.append(name)
            return {"message_id": 1}

        return call


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---------------------------------------------------------------- the switch


def test_off_records_nothing_and_hides_everything(client: Any, db: Session) -> None:
    s = get_settings()
    assert s.growth_center_mode == "off"
    assert client.post("/api/members/v", json={"p": "/", "r": "https://t.me/thepricechat"},
                       headers={"user-agent": "Mozilla/5.0 (iPhone) Safari/605"}).status_code == 204
    assert db.scalar(select(func.count(GcVisit.id))) == 0
    for method, path in (("get", "/api/growth-center/overview"), ("get", "/api/growth-center/lessons"), ("get", "/api/growth-center/permissions"),
                         ("post", "/api/growth-center/links"), ("post", "/api/growth-center/lessons/refresh"),
                         ("post", "/api/growth-center/lessons/1/applied"), ("post", "/api/growth-center/lessons/1/dismiss"),
                         ("delete", "/api/growth-center/links/1")):
        r = client.request(method.upper(), path, json={} if method == "post" else None)
        assert r.status_code == 404, path
    # joins from the Telegram listener are not recorded, the link hooks give nothing, the job is not registered
    from app.jobs import build_jobs
    from app.telegram.ingestion import TelegramIngestor

    _group(db)
    db.add(GcLink(source="battles", label="Market Battles", name="pc-battles", url="https://t.me/+b", chat="@thepricechat"))
    db.commit()
    ing = TelegramIngestor.__new__(TelegramIngestor)
    ing.db, ing.client, ing._wk_updates, ing._wk_starts = db, Bot(), [_cm(1, 7001, "pc-battles")], []
    _run(ing._workers())
    assert db.scalar(select(func.count(GcJoin.id))) == 0
    assert gc.link_for(db, "battles") is None and gc.website_link(db) is None
    assert "growth_center.tick" not in {j.name for j in build_jobs(client.app.state.runtime)}
    assert client.get("/api/website/home").json().get("telegram_join") is None


def _cm(update_id: int, uid: int, link: str | None, at: datetime = NOW, kind: str = "join") -> dict[str, Any]:
    old, new = ({"status": "left"}, {"status": "member", "user": {"id": uid}}) if kind == "join" else \
        ({"status": "member"}, {"status": "left", "user": {"id": uid}})
    cm: dict[str, Any] = {"chat": {"id": CHAT, "username": "thepricechat"}, "date": int(at.timestamp()), "old_chat_member": old, "new_chat_member": new}
    if link:
        cm["invite_link"] = {"name": link}
    return {"update_id": update_id, "chat_member": cm}


# ---------------------------------------------------------------- measurement only: no send path


def test_no_module_of_the_growth_center_can_send() -> None:
    """Structural: no Telegram send, reply, delete, pin or DM call exists anywhere in app/growth_center or its routes."""
    import app.api.routes.growth_center as routes
    import app.growth_center as pkg

    files = list(pathlib.Path(pkg.__file__).parent.glob("*.py")) + [pathlib.Path(inspect.getfile(routes))]
    for f in files:
        text = f.read_text(encoding="utf-8")
        for verb in SENDS | {"send_digest", "post_digest", "nudge", "welcome"}:
            assert f".{verb}(" not in text, f"{f.name} calls {verb}"
    assert rules.MEASUREMENT_ONLY is True
    for name in ("growth_nudge_mode", "growth_welcome_mode", "growth_digest_mode"):
        assert not hasattr(get_settings(), name)  # no switch exists that could turn a send on


def test_the_whole_feature_runs_with_zero_sends(monkeypatch: pytest.MonkeyPatch, fake_provider: Any, fake_embedder: Any, db: Session) -> None:
    from fastapi.testclient import TestClient

    from app.jobs import build_jobs
    from app.main import create_app
    from app.scheduler.scheduler import JobContext
    from app.telegram.ingestion import TelegramIngestor

    _on(monkeypatch)
    bot = Bot()
    monkeypatch.setattr("app.telegram.service.make_client", lambda *a, **k: bot)
    monkeypatch.setattr("app.api.routes.growth_center._client", lambda runtime: bot)
    src = _group(db)
    app = create_app(provider=fake_provider, embedder=fake_embedder, background_jobs=False)
    with TestClient(app) as client:
        assert bot.links == []  # nothing is created at startup
        spec = next(j for j in build_jobs(app.state.runtime) if j.name == "growth_center.tick")
        assert spec.interval_seconds == 3600
        out = _run(spec.func(JobContext(db=db, trigger="manual", now=NOW)))
        assert "forgotten_visitors" in out and bot.links == []  # the job never creates links, and never touches Telegram
        assert client.get("/api/growth-center/overview").status_code == 200 and bot.links == []
        # a join through the listener, a first message, a visit, a lesson pass
        ing = TelegramIngestor.__new__(TelegramIngestor)
        ing.db, ing.client, ing._wk_updates, ing._wk_starts = db, bot, [_cm(1, 7001, None)], []
        _run(ing._workers())
        assert db.scalar(select(GcJoin.source)) == rules.UNATTRIBUTED
        _msg(db, src, 7001, NOW + timedelta(minutes=5))
        client.post("/api/members/v", json={"p": "/"}, headers={"user-agent": "Mozilla/5.0 (Windows) Chrome/130"})
        assert client.post("/api/growth-center/lessons/refresh").status_code == 200
        assert client.get("/api/growth-center/permissions").status_code == 200
        r = client.post("/api/growth-center/links", json={})
        assert r.status_code == 200 and len(r.json()["links"]) == len(rules.SOURCES)
    assert bot.sends() == []
    assert set(bot.calls) <= {"create_invite_link", "get_me", "get_chat_member"}


# ---------------------------------------------------------------- named links: only on the admin's click


def test_links_are_created_only_by_the_admin_button(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    _on(monkeypatch)
    _group(db)
    bot = Bot()
    monkeypatch.setattr("app.api.routes.growth_center._client", lambda runtime: bot)
    assert client.get("/api/growth-center/overview").status_code == 200 and bot.links == []
    assert client.post("/api/growth-center/links", json={"source": "nope"}).status_code == 400
    one = client.post("/api/growth-center/links", json={"source": "website"}).json()["links"]
    assert [x["name"] for x in one] == ["pc-website"] and bot.links == ["pc-website"]
    assert client.get("/api/website/home").json().get("telegram_join") == one[0]["url"]  # the website buttons switch automatically
    every = client.post("/api/growth-center/links", json={}).json()["links"]  # Create links: the rest, once each
    assert sorted(bot.links) == sorted(gc.link_name(s) for s in rules.SOURCES)
    assert {x["source"] for x in every} == set(rules.SOURCES) - {"website"}
    assert client.post("/api/growth-center/links", json={}).json()["links"] == [] and len(bot.links) == len(rules.SOURCES)
    assert all(len(n) <= 32 for n in bot.links)
    assert gc.link_for(db, "battles") == "https://t.me/+pc-battles" and gc.link_for(db, "gummy") == "https://t.me/+pc-gummy"
    battles = db.scalar(select(GcLink).where(GcLink.source == "battles"))
    assert client.delete(f"/api/growth-center/links/{battles.id}").status_code == 200
    assert gc.link_for(db, "battles") is None and bot.revoked == ["https://t.me/+pc-battles"]
    assert bot.sends() == []


def test_links_route_explains_a_missing_permission(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    _on(monkeypatch)

    class NoRight(Bot):
        async def create_invite_link(self, chat: Any, name: str) -> str:
            raise RuntimeError("Bad Request: not enough rights to manage chat invite link")

    monkeypatch.setattr("app.api.routes.growth_center._client", lambda runtime: NoRight())
    r = client.post("/api/growth-center/links", json={"source": "x"})
    assert r.status_code == 409 and "permissions" in r.json()["detail"]
    monkeypatch.setattr("app.api.routes.growth_center._client", lambda runtime: Bot(rights={"status": "member"}))
    got = {p["key"]: p["granted"] for p in client.get("/api/growth-center/permissions").json()["permissions"]}
    assert got == {"is_admin": False, "can_invite_users": False, "can_read_all_group_messages": False}


# ---------------------------------------------------------------- joins


def test_joins_are_attributed_to_named_links_and_counted_once(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    _group(db)
    bot = Bot()
    x = _run(gc.create_link(db, bot, "x", "admin"))
    assert x.name == "pc-x" and _run(gc.create_link(db, bot, "x", "admin")).id == x.id and bot.links == ["pc-x"]
    at = int(NOW.timestamp())
    svc = {"update_id": 2, "message": {"chat": {"id": CHAT, "username": "thepricechat"}, "date": at, "message_id": 9,
                                       "new_chat_members": [{"id": 7001, "first_name": "A"}]}}
    assert gc.record_update(db, svc) == 1 and gc.record_update(db, _cm(1, 7001, "pc-x")) == 0  # the same join seen twice: one row, with its link
    db.commit()
    row = db.scalar(select(GcJoin).where(GcJoin.tg_user_id == 7001))
    assert row.source == "x" and row.link_name == "pc-x"
    other = {"update_id": 5, "chat_member": {"chat": {"id": -555, "username": "elsewhere"}, "date": at, "old_chat_member": {"status": "left"},
                                             "new_chat_member": {"status": "member", "user": {"id": 7003}}}}
    assert gc.record_update(db, _cm(3, 7002, None)) == 1 and gc.record_update(db, _cm(4, 7002, None, NOW + timedelta(minutes=5), "leave")) == 1
    assert gc.record_update(db, other) == 0 and gc.record_update(db, _cm(3, 7002, None)) == 0  # another chat; idempotent
    db.commit()
    assert db.scalar(select(GcJoin.source).where(GcJoin.tg_user_id == 7002, GcJoin.kind == "join")) == rules.UNATTRIBUTED


# ---------------------------------------------------------------- the per-source funnel


def test_per_source_funnel_counts(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    _on(monkeypatch)
    src = _group(db)
    old = NOW - timedelta(days=40)  # old enough for every column
    # X: three people
    _join(db, 101, old, "x")  # posted on 3 days in the first 14, and on day 25; links a Passport
    for d in (0, 2, 5):
        _msg(db, src, 101, old + timedelta(days=d, hours=1), commit=False)
    _msg(db, src, 101, old + timedelta(days=25), commit=False)
    _join(db, 102, old, "x")  # posted once, then left
    _msg(db, src, 102, old + timedelta(hours=2), commit=False)
    _join(db, 102, old + timedelta(days=3), "", kind="leave")
    _join(db, 103, old, "x")  # never posted
    _msg(db, src, 103, old - timedelta(days=1), commit=False)  # a message before joining does not count
    # Telegram Ads: one person, joined 5 days ago: too young for "active" and "day 30"
    _join(db, 201, NOW - timedelta(days=5), "tg_ads")
    _msg(db, src, 201, NOW - timedelta(days=4), commit=False)
    # no named link
    _join(db, 301, NOW - timedelta(days=20), rules.UNATTRIBUTED)
    db.commit()
    ensure_catalog(db)
    m = members.create_member(db)
    members.link_identity(db, m, "telegram", "101", None, "Ana")
    db.commit()
    assert db.scalar(select(GcJoin.linked_member_id).where(GcJoin.tg_user_id == 101, GcJoin.kind == "join")) == m.id  # the linking hook
    rows = {r["source"]: r for r in gc.source_funnel(db, NOW)}
    x = rows["x"]
    assert (x["joins"], x["still_members"], x["posted"], x["passport"]) == (3, 2, 2, 1)
    assert (x["active3"], x["active3_n"], x["day30"], x["day30_n"]) == (1, 3, 1, 3)
    ads = rows["tg_ads"]
    assert (ads["joins"], ads["posted"], ads["active3_n"], ads["day30_n"]) == (1, 1, 0, 0)  # 0 = "not yet" in the dashboard
    assert rows[rules.UNATTRIBUTED]["joins"] == 1 and rows["battles"]["joins"] == 0
    assert set(rows) >= set(rules.SOURCES) | {rules.UNATTRIBUTED}
    assert rows["website"]["placed"] == "automatic" and rows["battles"]["placed"] == "hook" and rows["terminal"]["placed"] == "owner"
    # the period filter
    recent = {r["source"]: r["joins"] for r in gc.source_funnel(db, NOW, since=NOW - timedelta(days=30))}
    assert recent["x"] == 0 and recent["tg_ads"] == 1
    # the dashboard
    body = client.get("/api/growth-center/overview?period=0").json()
    assert body["measurement_only"] is True
    h = body["headline"]
    assert h["acquired"] == 5 and h["acquired_unattributed"] == 1 and h["acquired_named"] == 4
    assert {"active7", "tg_to_passport", "return7"} <= set(h)
    assert set(body["definitions"]) >= {"joins", "still_members", "posted", "active3", "passport", "day30"}
    assert client.get("/api/growth-center/overview?period=7").status_code == 400


def test_return_and_conversion_headlines(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    src = _group(db)
    base = NOW - timedelta(days=20)
    _msg(db, src, 301, base)
    _msg(db, src, 301, base + timedelta(days=3))  # came back within 7 days
    _msg(db, src, 302, base)  # never came back
    _msg(db, src, 303, base + timedelta(hours=1))
    _msg(db, src, 303, base + timedelta(days=12))  # came back, but after 7 days
    _msg(db, src, 304, NOW - timedelta(days=2))  # too new for the 7-day number
    r = gc.return7(db, NOW)
    assert r["people"] == 3 and r["returned"] == 1 and r["rate"] == pytest.approx(33.3)
    ensure_catalog(db)
    m = members.create_member(db)
    members.link_identity(db, m, "telegram", "304", None, "Bo")
    db.commit()
    t = gc.tg_to_passport(db, NOW)
    assert t["posters"] == 4 and t["linked"] == 1 and t["rate"] == 25.0  # all four posted in the last 30 days; only 304 is linked
    assert len(gc.active_people(db, NOW - timedelta(days=7), NOW)) == 1  # 304 only (the linked account and Passport are one person)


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
    from app.db.base import utcnow

    gc.forget_old_visitors(db, utcnow() + timedelta(days=3))
    assert db.scalar(select(func.count(GcVisitor.id))) == 0 and db.scalar(select(func.count(GcSalt.id))) == 0


def test_a_new_passport_is_attributed_to_the_visit_source(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    ensure_catalog(db)
    m = members.create_member(db)
    db.commit()
    ua = "Mozilla/5.0 (Android) Chrome/130"
    gc.record_visit(db, path="/", referrer="https://youtube.com/shorts/abc", ua=ua, ip="203.0.113.9")
    gc.record_visit(db, path="/passport", referrer="", ua=ua, ip="203.0.113.9", member=m)
    assert db.scalar(select(GcSignup.source).where(GcSignup.member_id == m.id)) == "youtube"


# ---------------------------------------------------------------- lessons


def test_verdict_rule() -> None:
    n = rules.MIN_SAMPLE
    assert lessons.verdict(2, 40, 20, 40) == "improved"
    assert lessons.verdict(20, 40, 2, 40) == "worse"
    assert lessons.verdict(10, 40, 11, 40) == "no_change"
    assert lessons.verdict(0, n - 1, 15, 40) == "insufficient_data" and lessons.verdict(0, 40, 10, n - 1) == "insufficient_data"
    assert lessons.verdict(0, n, 0, n) == "no_change"


def _cohort(db: Session, src: int, source: str, first_uid: int, start: datetime, people: int, active: int) -> None:
    """`people` joiners from `source`, a day apart from `start`; the first `active` post on 3 days in their first two weeks, the rest once."""
    for i in range(people):
        uid, at = first_uid + i, start + timedelta(days=i % 5, hours=i)
        _join(db, uid, at, source)
        for d in ((0, 2, 4) if i < active else (3,)):
            _msg(db, src, uid, at + timedelta(days=d, hours=1), commit=False)
    db.commit()


def test_lessons_need_the_minimum_sample_and_show_it(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    src = _group(db)
    _cohort(db, src, "x", 1000, NOW - timedelta(days=30), people=rules.MIN_SAMPLE, active=16)
    _cohort(db, src, "tg_ads", 2000, NOW - timedelta(days=30), people=rules.MIN_SAMPLE - 1, active=1)  # one short of the minimum
    lessons.generate(db, NOW)
    assert not db.scalars(select(GcLesson).where(GcLesson.generator.in_(("best_source", "worst_source")))).all()  # only one source qualifies
    _cohort(db, src, "tg_ads", 3000, NOW - timedelta(days=30), people=1, active=0)  # now 20
    out = lessons.generate(db, NOW)
    rows = {r.key: r for r in db.scalars(select(GcLesson))}
    best, worst = rows["best_source:x"], rows["worst_source:tg_ads"]
    assert "16 of 20" in best.statement and "1 of 20" in best.statement and best.status == "proposed" and best.metric == "join_to_active3"
    assert worst.segment == "tg_ads" and worst.evidence["min_sample"] == rules.MIN_SAMPLE
    assert {g["n"] for g in worst.evidence["groups"]} == {20} and worst.evidence["period"]["to"] == "2026-12-07"
    assert "no_passport:x" in rows and "20 people joined through X" in rows["no_passport:x"].statement
    assert out["added"] == 3 and len(rows) == 4  # no_passport:x came in the first pass (X alone had 20 people)
    again = lessons.generate(db, NOW)  # the same findings are updated, not repeated
    assert again["added"] == 0 and db.scalar(select(func.count(GcLesson.id))) == len(rows)


def test_lesson_applied_then_verdicts(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    _on(monkeypatch)
    monkeypatch.setattr(rules, "MIN_SAMPLE", 4)
    src = _group(db)
    applied = NOW
    # before: Telegram Ads joiners rarely active; X joiners usually
    _cohort(db, src, "tg_ads", 1000, applied - timedelta(days=20), people=6, active=0)
    _cohort(db, src, "x", 2000, applied - timedelta(days=20), people=6, active=5)
    lessons.generate(db, applied)
    worst = db.scalar(select(GcLesson).where(GcLesson.key == "worst_source:tg_ads"))
    assert worst is not None
    lessons.mark_applied(db, worst.id, "admin", applied)
    assert worst.status == "applied" and worst.baseline_n == 6 and worst.baseline_value == 0.0
    with pytest.raises(ValueError):
        lessons.mark_applied(db, worst.id, "admin", applied)
    # after: most Telegram Ads joiners now become active
    _cohort(db, src, "tg_ads", 3000, applied + timedelta(days=1), people=6, active=5)
    lessons.evaluate(db, applied + timedelta(days=20))  # the after period is not complete: no verdict yet
    db.refresh(worst)
    assert worst.status == "applied" and worst.verdict_at is None
    due = lessons.verdict_due(worst)
    assert due == applied + rules.VERDICT_WINDOW + rules.ACTIVE_WINDOW
    lessons.evaluate(db, due + timedelta(hours=1))
    db.refresh(worst)
    assert worst.status == "improved" and worst.after_n == 6 and worst.after_value == pytest.approx(83.3)
    lessons.generate(db, due + timedelta(hours=2))  # a verdict is never overwritten by a new pass
    db.refresh(worst)
    assert worst.status == "improved"


def test_lesson_worse_and_insufficient(monkeypatch: pytest.MonkeyPatch, db: Session) -> None:
    _on(monkeypatch)
    monkeypatch.setattr(rules, "MIN_SAMPLE", 4)
    src = _group(db)
    a = NOW
    row = GcLesson(key="worst_source:x", generator="worst_source", statement="s", action="", metric="join_to_active3", segment="x",
                   evidence={}, status="proposed")
    small = GcLesson(key="best_source:terminal", generator="best_source", statement="s", action="", metric="join_to_active3",
                     segment="terminal", evidence={}, status="proposed")
    db.add_all([row, small])
    db.commit()
    _cohort(db, src, "x", 1000, a - timedelta(days=20), people=6, active=6)
    _cohort(db, src, "x", 2000, a + timedelta(days=1), people=6, active=0)
    _cohort(db, src, "terminal", 3000, a - timedelta(days=20), people=3, active=3)  # too few people on each side
    _cohort(db, src, "terminal", 4000, a + timedelta(days=1), people=3, active=0)
    lessons.mark_applied(db, row.id, "admin", a)
    lessons.mark_applied(db, small.id, "admin", a)
    lessons.evaluate(db, lessons.verdict_due(row) + timedelta(hours=1))
    db.refresh(row)
    db.refresh(small)
    assert row.status == "worse" and small.status == "insufficient_data" and small.baseline_n == 3


def test_lesson_routes(monkeypatch: pytest.MonkeyPatch, client: Any, db: Session) -> None:
    _on(monkeypatch)
    row = GcLesson(key="no_passport:x", generator="no_passport", statement="25 people joined through X and none linked.", action="a",
                   metric="join_to_passport", segment="x", evidence={"groups": [{"n": 25}]}, status="proposed")
    gone = GcLesson(key="no_passport:gummy", generator="no_passport", statement="s", action="a", metric="join_to_passport", segment="gummy",
                    evidence={}, status="proposed")
    db.add_all([row, gone])
    db.commit()
    got = client.get("/api/growth-center/lessons").json()["lessons"]
    assert {x["id"] for x in got} == {row.id, gone.id} and got[0]["metric_label"]
    r = client.post(f"/api/growth-center/lessons/{row.id}/applied")
    assert r.status_code == 200 and r.json()["status"] == "applied"
    assert client.post(f"/api/growth-center/lessons/{row.id}/applied").status_code == 409
    assert client.post(f"/api/growth-center/lessons/{gone.id}/dismiss").status_code == 200
    got = client.get("/api/growth-center/lessons").json()["lessons"]
    assert [x["id"] for x in got] == [row.id] and got[0]["verdict_due"] and got[0]["applied_at"]
    assert client.post("/api/growth-center/lessons/99999/applied").status_code == 404
