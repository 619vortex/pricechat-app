"""Affiliate partners (owner, 2026-12-27): Surfshark as the first official partner, Hyperliquid alongside, reusable for more.

No network: the TUNE API is a fake `get`, Telegram is a recording client.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.members import service as members
from app.members.catalog import ensure_catalog
from app.models.partners import PtAnnouncement, PtClick, PtConversion, PtPartner, PtPromoPost
from app.partners import announce, promo, registry, stats, sync, welcome
from app.partners.providers import ConversionIn
from app.partners.providers import tune
from app.security import admin_auth
from app.terminal import dailyops

UA = {"user-agent": "Mozilla/5.0 (iPhone) Safari"}
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
GROUP, OWNER = "@thepricechat", "555"


class TG:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.n = 100

    async def send_message(self, chat_id: Any, text: str, buttons: Any = None, **kw: Any) -> dict:
        self.n += 1
        self.calls.append(("send", str(chat_id), text, kw))
        return {"message_id": self.n}

    async def pin_message(self, chat_id: Any, message_id: int, silent: bool = True) -> None:
        self.calls.append(("pin", str(chat_id), message_id, silent))

    async def unpin_message(self, chat_id: Any, message_id: int) -> None:
        self.calls.append(("unpin", str(chat_id), message_id))

    async def delete_message(self, chat_id: Any, message_id: int) -> None:
        self.calls.append(("delete", str(chat_id), message_id))

    def kinds(self, k: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == k]


@pytest.fixture
def mode(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    from app import alerts

    monkeypatch.setattr(alerts, "owner_chat", lambda db: OWNER)

    def set_mode(telegram: str = "off", welcome_mode: str = "off") -> None:
        monkeypatch.setattr(get_settings(), "partners_telegram_mode", telegram)
        monkeypatch.setattr(get_settings(), "partners_welcome_mode", welcome_mode)
    set_mode()
    return set_mode


def _member(db: Session, opted: bool, token: str | None) -> Any:
    ensure_catalog(db)
    m = members.create_member(db)
    m.display_name, m.partner_thanks, m.partner_token = "Ann", opted, token
    db.commit()
    return m


def _surfshark(db: Session) -> PtPartner:
    return db.scalar(select(PtPartner).where(PtPartner.slug == "surfshark"))


# --- the public redirect -------------------------------------------------------------------------------------------------------------
def test_go_counts_a_click_and_redirects_with_tracking(client: TestClient, db: Session) -> None:
    r = client.get("/api/go/surfshark-antiscam?p=promo_7&s=tg", headers=UA, follow_redirects=False)
    assert r.status_code == 302 and r.headers["cache-control"] == "no-store"
    u = urlparse(r.headers["location"])
    q = parse_qs(u.query)
    assert u.netloc == "get.surfshark.net" and q["offer_id"] == ["2069"] and q["aff_id"] == ["50293"]
    db.expire_all()
    click = db.scalar(select(PtClick))
    assert q["aff_sub"] == ["promo_7"] and q["aff_click_id"] == [click.click_id] and "aff_sub2" not in q
    assert (click.placement, click.source, click.token) == ("promo_7", "telegram", None)
    assert set(PtClick.__table__.columns.keys()) == {"id", "at", "offer_id", "placement", "source", "click_id", "token"}  # no IP / UA

    r = client.get("/api/go/surfshark-vpn?p=site_vpn", headers=UA, follow_redirects=False)
    assert r.headers["location"] == "https://get.surfshark.net/SH5wL"  # the short link: nothing appended
    r = client.get("/api/go/hyperliquid?p=card", headers=UA, follow_redirects=False)
    assert r.headers["location"] == "https://app.hyperliquid.xyz/join/BANTER"  # the existing referral link, reused


def test_go_rejects_unknown_offers_foreign_hosts_and_odd_placements(client: TestClient, db: Session) -> None:
    assert client.get("/api/go/nope", headers=UA, follow_redirects=False).status_code == 404
    o = registry.offer(db, "surfshark-vpn")
    o.url = "https://evil.example.com/x"
    db.commit()
    assert client.get("/api/go/surfshark-vpn", headers=UA, follow_redirects=False).status_code == 404  # never an open redirect
    o.url, o.enabled = "https://get.surfshark.net/SH5wL", False
    db.commit()
    assert client.get("/api/go/surfshark-vpn", headers=UA, follow_redirects=False).status_code == 404
    r = client.get("/api/go/surfshark-antiscam?p=../../ETC%20x", headers=UA, follow_redirects=False)
    assert parse_qs(urlparse(r.headers["location"]).query)["aff_sub"] == ["other"]
    client.get("/api/go/surfshark-antiscam?p=x", headers={"user-agent": "TelegramBot (like TwitterBot)"}, follow_redirects=False)
    db.expire_all()
    assert [c.placement for c in db.scalars(select(PtClick))] == ["other"]  # the link preview bot wasn't counted


def test_only_an_opted_in_members_token_travels(client: TestClient, db: Session) -> None:
    _member(db, True, "tok_opted_in_1")
    _member(db, False, "tok_not_opted_2")
    r = client.get("/api/go/surfshark-antiscam?p=site_passport&t=tok_opted_in_1", headers=UA, follow_redirects=False)
    assert parse_qs(urlparse(r.headers["location"]).query)["aff_sub2"] == ["tok_opted_in_1"]
    r = client.get("/api/go/surfshark-antiscam?p=site_passport&t=tok_not_opted_2", headers=UA, follow_redirects=False)
    assert "aff_sub2" not in parse_qs(urlparse(r.headers["location"]).query)
    db.expire_all()
    assert [c.token for c in db.scalars(select(PtClick).order_by(PtClick.id))] == ["tok_opted_in_1", None]


def test_public_and_owner_routes(client: TestClient, db: Session) -> None:
    assert admin_auth.is_public("GET", "/api/go/surfshark-vpn") and admin_auth.is_public("GET", "/api/partners/public")
    for path in ("/api/partners/admin/overview", "/api/partners/admin/settings", "/api/partners/admin/preview", "/api/partners/admin/sync"):
        assert not admin_auth.is_public("GET", path) and not admin_auth.is_public("POST", path)
    assert admin_auth.is_public("GET", "/api/r/card")  # the Hyperliquid redirect is unchanged
    pub = client.get("/api/partners/public").json()
    assert [o["slug"] for o in pub["offers"]] == ["surfshark-vpn", "surfshark-antiscam", "hyperliquid"]
    assert all(o["link"].startswith("/api/go/") and "clicks" not in o for o in pub["offers"]) and "commission" in pub["disclosure"]


def test_member_opt_in_creates_a_token_used_only_while_on(client: TestClient, db: Session) -> None:
    ensure_catalog(db)
    m = members.create_member(db)
    client.cookies.set("pc_session", members.new_session(db, m, 7))
    got = client.get("/api/members/partners").json()
    assert got["thanks_by_name"] is False and all("&t=" not in o["link"] for o in got["offers"])
    got = client.put("/api/members/partners/thanks", json={"on": True}).json()
    db.refresh(m)
    assert got["thanks_by_name"] and m.partner_token and all(f"&t={m.partner_token}" in o["link"] for o in got["offers"])
    got = client.put("/api/members/partners/thanks", json={"on": False}).json()
    assert all("&t=" not in o["link"] for o in got["offers"])


# --- TUNE ------------------------------------------------------------------------------------------------------------------------------
def _row(i: int, status: str | None = "approved", payout: Any = "12.40", **kw: Any) -> dict:
    st: dict[str, Any] = {"id": str(i), "datetime": "2026-12-28 10:00:00", "offer_id": "2069", "affiliate_info1": "promo_3", **kw}
    if status is not None:
        st["conversion_status"] = status
    if payout is not None:
        st["approved_payout"] = payout
    return {"Stat": st, "Offer": {"name": "Surfshark Anti-Scam"}}


def test_tune_missing_fields_are_none_not_zero_and_pages_are_followed() -> None:
    pages = {"1": [_row(1), _row(2, status=None, payout=None)], "2": [_row(3, "pending", "")]}
    seen: list[dict] = []

    def get(url: str, params: list[tuple[str, str]]) -> dict:
        p = dict(params)
        seen.append(p)
        assert url == "https://surfshark.api.hasoffers.com/Apiv3/json" and p["Method"] == "getConversions"
        return {"response": {"status": 1, "errors": [], "data": {"data": pages[p["page"]], "page": int(p["page"]), "pageCount": 2}}}

    res = tune.fetch("surfshark", "k", NOW, get=get, sleep=lambda s: None)
    assert res.error is None and res.calls == 2 and [s["page"] for s in seen] == ["1", "2"]
    a, b, c = res.conversions
    assert (a.status, a.payout, a.placement, a.provider_offer_id) == ("approved", 12.4, "promo_3", "2069")
    assert (b.status, b.payout, b.sale_amount, b.currency) == ("unknown", None, None, None)  # not reported: None, never 0
    assert (c.status, c.payout) == ("pending", None)


def test_tune_backs_off_on_the_shared_rate_limit() -> None:
    answers = [{"response": {"status": -1, "errors": [{"publicMessage": "API usage exceeded rate limit"}]}},
               {"response": {"status": 1, "errors": [], "data": {"data": [_row(1)], "pageCount": 1}}}]
    waits: list[float] = []
    res = tune.fetch("n", "k", NOW, get=lambda u, p: answers.pop(0), sleep=waits.append)
    assert res.error is None and len(res.conversions) == 1 and waits == [10.0]
    always = {"response": {"status": -1, "errors": [{"publicMessage": "API usage exceeded rate limit"}]}}
    res = tune.fetch("n", "k", NOW, get=lambda u, p: always, sleep=lambda s: None)
    assert res.connected and res.conversions == [] and "RateLimited" in (res.error or "")


def test_status_history_and_reversal(db: Session) -> None:
    p = _surfshark(db)
    sync.store(db, p, [ConversionIn("c1", "pending", payout=10.0, provider_offer_id="2069")], NOW)
    sync.store(db, p, [ConversionIn("c1", "approved", payout=None)], NOW + timedelta(days=30))
    sync.store(db, p, [ConversionIn("c1", "rejected")], NOW + timedelta(days=31))
    c = db.scalar(select(PtConversion))
    assert [h["status"] for h in c.history] == ["pending", "approved", "reversed"] and c.status == "reversed"
    assert c.payout == 10.0 and c.offer_id == registry.offer(db, "surfshark-antiscam").id  # a missing payout never overwrites one
    assert sync.next_status(None, "rejected") == "rejected" and sync.next_status("pending", "unknown") == "pending"


# --- thank-you announcements -------------------------------------------------------------------------------------------------------
def _connected(db: Session, first_ok: datetime) -> None:
    row = registry.state(db, sync.STATE)
    row.value = {"surfshark": {"connected": True, "first_ok": first_ok.isoformat()}}
    db.commit()


def test_announce_once_anonymous_unless_opted_in(db: Session, mode) -> None:  # type: ignore[no-untyped-def]
    p = _surfshark(db)
    sync.store(db, p, [ConversionIn("old", "approved", provider_offer_id="2069")], NOW - timedelta(hours=1))  # the baseline
    _connected(db, NOW - timedelta(hours=1))
    _member(db, True, "tok_opted_in_1")
    _member(db, False, "tok_not_opted_2")
    sync.store(db, p, [ConversionIn("a", "approved", provider_offer_id="2069", token="tok_not_opted_2")], NOW)
    tg = TG()
    assert asyncio.run(announce.run(db, tg, NOW)) == "off" and tg.calls == []  # mode off: nothing
    mode("live")
    asyncio.run(announce.run(db, tg, NOW))
    asyncio.run(announce.run(db, tg, NOW + timedelta(minutes=10)))  # the next run: nothing twice
    sends = tg.kinds("send")
    assert len(sends) == 1 and sends[0][1] == GROUP and "Someone just joined Surfshark Anti-Scam" in sends[0][2] and "Ann" not in sends[0][2]
    sync.store(db, p, [ConversionIn("b", "approved", provider_offer_id="2069", token="tok_opted_in_1")], NOW + timedelta(hours=1))
    asyncio.run(announce.run(db, tg, NOW + timedelta(hours=1)))
    assert "Ann just joined Surfshark Anti-Scam" in tg.kinds("send")[1][2]
    assert db.scalar(select(PtAnnouncement).where(PtAnnouncement.conversion_id == db.scalar(
        select(PtConversion.id).where(PtConversion.provider_id == "old")))) is None  # the baseline was never announced


def test_announce_waits_for_approval_batches_and_previews_to_the_owner(db: Session, mode) -> None:  # type: ignore[no-untyped-def]
    p = _surfshark(db)
    _connected(db, NOW - timedelta(days=1))
    mode("preview")
    sync.store(db, p, [ConversionIn("x", "pending"), ConversionIn("y", "pending")], NOW)
    tg = TG()
    assert asyncio.run(announce.run(db, tg, NOW)) == "nothing new"  # pending isn't confirmed (default trigger)
    sync.store(db, p, [ConversionIn("x", "approved"), ConversionIn("y", "approved")], NOW + timedelta(hours=1))
    asyncio.run(announce.run(db, tg, NOW + timedelta(hours=1)))
    (s,) = tg.kinds("send")
    assert s[1] == OWNER and "2 new Surfshark sign-ups" in s[2]
    mode("live")  # the preview didn't use up the group's thank-you
    asyncio.run(announce.run(db, tg, NOW + timedelta(hours=1)))
    assert tg.kinds("send")[1][1] == GROUP


def test_never_the_news_channel(db: Session, mode, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    mode("live")
    monkeypatch.setattr(get_settings(), "vpn_community_group", "@Pricechatupdates")
    assert announce.target_chat(db, "live") is None
    assert asyncio.run(promo.run(db, TG(), NOW)).startswith("no chat")


# --- the promo -----------------------------------------------------------------------------------------------------------------------
def test_promo_every_12_hours_rotates_pins_silently_and_unpins_only_the_last(db: Session, mode) -> None:  # type: ignore[no-untyped-def]
    tg = TG()
    assert asyncio.run(promo.run(db, tg, NOW)) == "off" and tg.calls == []
    mode("live")
    t = NOW
    variants: list[str] = []
    for _ in range(14):  # a week, checked every 10 minutes
        end = t + timedelta(hours=12)
        while t < end:
            r = asyncio.run(promo.run(db, tg, t))
            if r.startswith("posted"):
                variants.append(r.split()[1])
            t += timedelta(minutes=10)
    posts = list(db.scalars(select(PtPromoPost).order_by(PtPromoPost.id)))
    assert len(posts) == 14 and all(b.sent_at - a.sent_at >= timedelta(hours=12) for a, b in zip(posts, posts[1:]))
    assert all(a != b for a, b in zip(variants, variants[1:])) and set(variants) == set(promo.VARIANTS)
    for p in posts:
        mins = p.sent_at.hour * 60 + p.sent_at.minute
        assert all(abs(mins - x) > 30 for x in (7 * 60, 19 * 60))  # never near the news peaks
    sends = tg.kinds("send")
    assert all(s[1] == GROUP and s[3].get("silent") for s in sends)
    assert all("Affiliate links" in s[2] and "/api/go/surfshark-vpn?p=promo_" in s[2] and "/api/go/hyperliquid" in s[2] for s in sends)
    assert all(c[3] is True for c in tg.kinds("pin"))  # pinned silently
    unpins = [c[2] for c in tg.kinds("unpin")]
    assert unpins == [p.message_id for p in posts[:-1]]  # each new pin removes exactly the previous promo pin, nothing else
    assert [p.unpinned_at is None for p in posts] == [False] * 13 + [True]


def test_promo_preview_goes_to_the_owner_and_is_not_pinned(db: Session, mode) -> None:  # type: ignore[no-untyped-def]
    mode("preview")
    tg = TG()
    assert asyncio.run(promo.run(db, tg, NOW)).startswith("posted")
    assert tg.kinds("send")[0][1] == OWNER and tg.kinds("pin") == []


def test_promo_failure_frees_the_slot_and_blocked_hours_skip(db: Session, mode) -> None:  # type: ignore[no-untyped-def]
    mode("live")

    class Broken(TG):
        async def send_message(self, *a: Any, **k: Any) -> dict:
            raise RuntimeError("telegram down")

    with pytest.raises(RuntimeError):
        asyncio.run(promo.run(db, Broken(), NOW))
    assert db.scalar(select(PtPromoPost)) is None
    assert asyncio.run(promo.run(db, TG(), NOW.replace(hour=18, minute=45))).startswith("skipped")


def test_promo_variants_are_honest() -> None:
    for k, v in promo.VARIANTS.items():
        low = v.lower()
        assert "affiliate links" in low and "{vpn}" in v and "{antiscam}" in v, k
        assert not any(w in low for w in ("100%", "free vpn", "guarantee", "unhackable", "completely safe")), k


# --- welcome -------------------------------------------------------------------------------------------------------------------------
def test_welcome_after_captcha_batched_and_deleted_later(db: Session, mode) -> None:  # type: ignore[no-untyped-def]
    from app.community import captcha
    from app.models.captcha import GroupCaptcha

    tg = TG()
    assert welcome.queue(db, -100, "Ann", NOW) is False  # mode off: nothing kept
    mode("off", "live")

    class Cap(TG):
        async def restrict_member(self, *a: Any) -> None:
            pass

        async def answer_callback(self, *a: Any, **k: Any) -> None:
            pass

    cap = Cap()
    db.add(GroupCaptcha(chat_id=-100, user_id=7, name="Ann", deadline=NOW + timedelta(minutes=3)))
    db.commit()
    asyncio.run(captcha.handle_callback(db, cap, {"id": "q", "from": {"id": 7}, "data": "cap:7", "message": {"chat": {"id": -100}}}))
    assert asyncio.run(welcome.flush(db, tg, NOW)).startswith("welcomed 1")
    (s,) = tg.kinds("send")
    assert s[1] == "-100" and "Welcome to Price Chat, Ann!" in s[2] and "/api/go/surfshark-vpn?p=welcome" in s[2] and "Affiliate" in s[2]
    welcome.queue(db, -100, "Bob", NOW)
    welcome.queue(db, -100, "Cy", NOW)
    assert asyncio.run(welcome.flush(db, tg, NOW + timedelta(seconds=20))).startswith("waiting")  # one welcome per minute
    asyncio.run(welcome.flush(db, tg, NOW + timedelta(seconds=61)))
    second = tg.kinds("send")[1][2]
    assert "Welcome to our new members!" in second and "Bob" not in second and "Cy" not in second
    asyncio.run(welcome.flush(db, tg, NOW + timedelta(minutes=29)))
    assert tg.kinds("delete") == []
    asyncio.run(welcome.flush(db, tg, NOW + timedelta(minutes=31)))
    assert [c[2] for c in tg.kinds("delete")] == [101]  # the first welcome, 30 minutes on


def test_welcome_preview_goes_to_the_owner(db: Session, mode) -> None:  # type: ignore[no-untyped-def]
    mode("off", "preview")
    tg = TG()
    welcome.queue(db, -100, "Ann", NOW)
    asyncio.run(welcome.flush(db, tg, NOW))
    assert tg.kinds("send")[0][1] == OWNER
    asyncio.run(welcome.flush(db, tg, NOW + timedelta(hours=1)))
    assert tg.kinds("delete") == []


# --- dashboard and report ------------------------------------------------------------------------------------------------------------
def test_not_connected_is_not_zero(client: TestClient, db: Session) -> None:
    assert stats.executive(db, NOW) is None and stats.revenue_series(db, NOW) is None
    assert dailyops.partners_line(None) == "🤝 Partners: not connected"
    ov = client.get("/api/partners/admin/overview").json()
    ss = next(p for p in ov["partners"] if p["slug"] == "surfshark")
    assert ss["connected"] is False and ss["commission"] is None and all(o["conversions"] is None for o in ss["offers"])
    assert ov["revenue"] is None
    text = dailyops.render({"failed": [], "partners": None}, NOW)
    assert "🤝 Partners: not connected" in text and len(text) <= dailyops.EXEC_MAX


def test_connected_numbers_and_report_line(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tune, "credentials", lambda prefix: ("surfshark", "k") if prefix == "surfshark_tune" else None)
    p = _surfshark(db)
    sync.store(db, p, [ConversionIn("1", "approved", payout=20.0, converted_at=NOW - timedelta(hours=2)),
                       ConversionIn("2", "pending", payout=5.5, converted_at=NOW - timedelta(days=3)),
                       ConversionIn("3", "pending", payout=None, converted_at=NOW - timedelta(hours=1))], NOW)
    e = stats.executive(db, NOW)
    assert e is not None and (e["approved"], e["pending"], e["sales_24h"], e["sales_7d"]) == (20.0, 5.5, 2, 3)
    line = dailyops.partners_line(e)
    assert line.startswith("🤝 Partners: $20.00 confirmed · $5.50 pending · 2 sales 24h (7d 3)")
    rev = stats.revenue_series(db, NOW)
    assert rev["totals"]["week"] == {"approved": 20.0, "pending": 5.5} and rev["payout_not_reported"] == 1


def test_preview_endpoint_renders_without_sending(client: TestClient) -> None:
    r = client.post("/api/partners/admin/preview", json={"kind": "promo", "variant": "keep_free"})
    assert r.status_code == 200 and "Keep Price Chat free" in r.json()["html"]
    r = client.put("/api/partners/admin/settings", json={"promo": {"custom_variants": {"mine": "Hi {vpn} {antiscam}"}}})
    assert r.status_code == 400  # no affiliate disclosure
    r = client.put("/api/partners/admin/settings", json={"promo": {"custom_variants": {"mine": "Hi {vpn} {antiscam} {oops}\nAffiliate links."}}})
    assert r.status_code == 400
    r = client.put("/api/partners/admin/offers/surfshark-vpn", json={"url": "https://evil.example.com/a"})
    assert r.status_code == 400
