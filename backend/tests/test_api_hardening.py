"""Cross-cutting HTTP hardening: request-body limits on public routes, DB connections held by
streaming responses, sign-in rate limits, and inputs that used to turn into 500s (huge ids, NaN bodies); retired Pokémon paths answer 410."""

import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.security import body_limit, rate_limit
from tests.test_production import prod  # noqa: F401 - the production app (owner login required)


@pytest.fixture(autouse=True)
def _limits() -> Iterator[None]:
    rate_limit.reset_for_tests()
    yield
    rate_limit.reset_for_tests()


# --- request-body limits ------------------------------------------------------------------------------------------------


def test_body_limit_rules() -> None:
    mb = body_limit.MB
    assert body_limit.limit_for("POST", "/api/members/auth/email/start", 120) == body_limit.DEFAULT
    assert body_limit.limit_for("POST", "/api/brand-manager/worker/jobs/3/result", 120) == 120 * mb + body_limit.UPLOAD
    assert body_limit.limit_for("POST", "/api/short-market/worker/jobs/3/result", 50) == 50 * mb + body_limit.UPLOAD
    assert body_limit.limit_for("POST", "/api/brand-manager/worker/claim", 120) == body_limit.WORKER
    assert body_limit.limit_for("POST", "/api/kiwi/worker/jobs/0b1c-9/result", 120) == body_limit.KIWI_RESULT
    assert body_limit.limit_for("POST", "/api/kiwi/worker/claim", 120) == body_limit.DEFAULT
    assert body_limit.limit_for("POST", "/api/admin/login", 120) == body_limit.DEFAULT
    assert body_limit.limit_for("GET", "/api/members/me", 120) is None  # no body
    assert body_limit.limit_for("POST", "/api/knowledge/import", 120) is None  # the owner's routes: behind the login


def test_a_finished_picture_or_clip_gets_past_the_limit(prod: TestClient) -> None:  # noqa: F811
    """2026-12-19: the 1 MB default refused every real picture and video; the small files of other tests went through."""
    from app.kiwi import jobs

    assert body_limit.KIWI_RESULT > jobs.MAX_FILE
    url = "/api/kiwi/worker/jobs/no-such-job/result"
    r = prod.post(url, data={"meta": "{}"}, files={"file": ("f", b"x" * (jobs.MAX_FILE - 10), "video/mp4")})
    assert r.status_code == 401  # read, then refused for the missing token
    assert prod.post(url, data={"meta": "{}"}, files={"file": ("f", b"x" * (body_limit.KIWI_RESULT + 10), "video/mp4")}).status_code == 413


def test_public_json_body_over_the_limit_is_refused_before_it_is_read(prod: TestClient) -> None:  # noqa: F811
    big = b'{"email": "a@b.co", "pad": "' + b"x" * (body_limit.DEFAULT + 10) + b'"}'
    r = prod.post("/api/members/auth/email/start", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413 and r.json()["code"] == "too_large"
    r = prod.post("/api/admin/login", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413
    # a normal body still works (the login answers 401 for wrong credentials, not 413)
    assert prod.post("/api/admin/login", json={"username": "owner", "password": "nope"}).status_code == 401


def test_chunked_body_is_counted_as_it_arrives(prod: TestClient) -> None:  # noqa: F811
    def chunks() -> Iterator[bytes]:
        yield b'{"email": "a@b.co", "pad": "'
        for _ in range(20):
            yield b"x" * (128 * 1024)
        yield b'"}'

    r = prod.post("/api/members/auth/email/start", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_owner_routes_are_not_limited_here(prod: TestClient) -> None:  # noqa: F811
    big = b'{"pad": "' + b"x" * (body_limit.DEFAULT + 10) + b'"}'
    # refused for the missing login (401), not for the size: the body is never read without the login
    assert prod.post("/api/knowledge/import", content=big, headers={"content-type": "application/json"}).status_code == 401


# --- streaming responses don't hold the request's DB connection ---------------------------------------------------------


def test_kitchen_stream_releases_the_request_connection(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.db.session import engine
    from app.tradingos import kitchen
    from tests.test_burner import signed_in

    signed_in(client, db)
    db.close()
    seen: list[int] = []

    def events_after(s: Session, after_id: int) -> list[dict[str, object]]:
        s.execute(text("SELECT 1"))
        seen.append(engine.pool.checkedout())  # this read's own session + anything else still checked out
        return []

    monkeypatch.setattr(kitchen, "events_after", events_after)
    r = client.get("/api/members/trading-bot/kitchen/stream?after=0&once=true", headers={"last-event-id": "\u00b2".encode("latin-1")})  # "²": not a 500
    assert r.status_code == 200 and seen and seen[0] == 1  # only the read's own session: the request's one was released


# --- inputs that used to be 500s ----------------------------------------------------------------------------------------


def test_retired_pokemon_api_paths_answer_410(client: TestClient) -> None:
    """The retired Pokémon features (cards, portfolios, card marketplace, paper exchange, vault, packs, play market)."""
    for url in ("/api/pokemon/cards/99999999999999999999999", "/api/pokemon/compare?series=x", "/api/members/portfolio",
                "/api/members/market/listings?min_price=inf", "/api/members/exchange/markets", "/api/members/vault",
                "/api/members/packs", "/api/members/play/shop", "/api/vault/admin/listings", "/api/market/admin/orders"):
        r = client.get(url)
        assert r.status_code == 410 and r.json()["code"] == "retired", url
    assert client.get("/api/website/seo/og/pokemon/cards/99999999999999999999999").status_code < 500


def test_nan_and_infinity_in_json_bodies_are_refused(client: TestClient, db: Session) -> None:
    from tests.test_burner import signed_in

    signed_in(client, db)
    for v in ("NaN", "Infinity", "-Infinity"):
        r = client.put("/api/members/trading/settings", content='{"max_loss_per_trade_usd": %s}' % v,  # an unbounded float field
                       headers={"content-type": "application/json"})
        assert r.status_code == 422, (v, r.text)


# --- sign-in rate limits ------------------------------------------------------------------------------------------------


def test_sign_in_starts_are_rate_limited_per_visitor(client: TestClient) -> None:
    ip = {"x-forwarded-for": "203.0.113.9"}
    codes = [client.get("/api/members/auth/google/start", headers=ip, follow_redirects=False) for _ in range(12)]
    assert all(r.status_code == 303 for r in codes)
    assert "code=rate_limited" not in codes[0].headers["location"] and "code=rate_limited" in codes[-1].headers["location"]
    assert client.post("/api/members/auth/telegram/start", json={}, headers=ip).status_code == 429
    assert client.post("/api/members/auth/telegram/start", json={}, headers={"x-forwarded-for": "203.0.113.10"}).status_code != 429


def test_referral_visits_are_counted_within_the_limit(client: TestClient, db: Session) -> None:
    from app.members import referrals
    from app.models.members import Member, ReferralCode
    from tests.test_burner import signed_in

    mid = signed_in(client, db)
    code = referrals.code_for(db, db.get(Member, mid))
    db.commit()
    client.cookies.clear()  # an anonymous visitor (a signed-in member opening an invite changes nothing)
    for _ in range(15):
        assert client.post("/api/members/referrals/visit", json={"code": code}).json()["valid"] is True
    db.expire_all()
    assert db.query(ReferralCode).filter(ReferralCode.code == code).one().clicks == 10  # the "referral" burst; the rest not counted


# --- owner login: a known device can't be locked out by a flood -----------------------------------------------------------


def test_known_device_is_exempt_from_the_global_lockout(prod: TestClient) -> None:  # noqa: F811
    from app.security import admin_auth
    from tests.test_production import PASSWORD

    ok = prod.post("/api/admin/login", json={"username": "owner", "password": PASSWORD})
    assert ok.status_code == 200
    cookie = next(h for h in ok.headers.get_list("set-cookie") if h.startswith(admin_auth.DEVICE_COOKIE + "="))
    assert "httponly" in cookie.lower() and "secure" in cookie.lower() and "samesite=lax" in cookie.lower()
    device = prod.cookies.get(admin_auth.DEVICE_COOKIE)
    prod.post("/api/admin/logout")
    assert prod.cookies.get(admin_auth.DEVICE_COOKIE) == device  # logging out keeps the device known

    # a flood of failures from many (spoofed) addresses fills the global bucket
    prod.cookies.delete(admin_auth.DEVICE_COOKIE)
    for i in range(admin_auth.GLOBAL):
        prod.post("/api/admin/login", json={"username": "owner", "password": "wrong!"}, headers={"x-forwarded-for": f"198.51.100.{i}"})
    assert prod.post("/api/admin/login", json={"username": "owner", "password": PASSWORD},
                     headers={"x-forwarded-for": "192.0.2.1"}).status_code == 429  # an unknown browser waits
    prod.cookies.set(admin_auth.DEVICE_COOKIE, device)
    assert prod.post("/api/admin/login", json={"username": "owner", "password": PASSWORD},
                     headers={"x-forwarded-for": "192.0.2.1"}).status_code == 200  # the owner's browser gets in


def test_known_device_keeps_a_strict_limit_of_its_own(prod: TestClient) -> None:  # noqa: F811
    from app.security import admin_auth
    from tests.test_production import PASSWORD

    prod.post("/api/admin/login", json={"username": "owner", "password": PASSWORD})
    for i in range(admin_auth.PER_CLIENT):  # new addresses each time: the device itself is what's counted
        assert prod.post("/api/admin/login", json={"username": "owner", "password": "nope"},
                         headers={"x-forwarded-for": f"203.0.113.{i}"}).status_code == 401
    assert prod.post("/api/admin/login", json={"username": "owner", "password": PASSWORD},
                     headers={"x-forwarded-for": "203.0.113.99"}).status_code == 429


def test_device_cookie_is_bound_to_username_and_password() -> None:
    from app.security import admin_auth
    from tests.test_production import prod_settings

    s = prod_settings()
    tok = admin_auth.device_token(s)
    assert admin_auth.known_device(s, tok)
    same_key = s.app_encryption_key.get_secret_value()
    assert admin_auth.known_device(prod_settings(admin_password_hash=admin_auth.hash_password("a new password!!"), app_encryption_key=same_key), tok) is None
    assert admin_auth.known_device(prod_settings(admin_username="someone", app_encryption_key=same_key,
                                                 admin_password_hash=s.admin_password_hash.get_secret_value()), tok) is None
    nonce, issued, sig = tok.split(".")
    assert admin_auth.known_device(s, f"{nonce}.{int(issued) + 1}.{sig}") is None  # tampered
    assert admin_auth.known_device(s, "garbage") is None and admin_auth.known_device(s, None) is None


# --- live Kitchen streams per member, public signal charts ---------------------------------------------------------------


def test_kitchen_streams_are_capped_per_member(client: TestClient, db: Session) -> None:
    from app.api.routes import tradingbot
    from tests.test_burner import signed_in

    mid = signed_in(client, db)
    url = "/api/members/trading-bot/kitchen/stream?after=0&once=true"
    assert client.get(url).status_code == 200
    assert mid not in tradingbot._streams  # a finished stream gives its slot back
    held = [tradingbot._stream_slot(mid) for _ in range(tradingbot.KITCHEN_STREAMS_PER_MEMBER)]  # three tabs open
    assert all(held)
    assert client.get(url).status_code == 429
    tradingbot._stream_release(mid, held[0])  # one tab closed
    assert client.get(url).status_code == 200
    for s in held[1:]:
        tradingbot._stream_release(mid, s)
    # slots that were never released expire after the stream's lifetime (monotonic time: 0.0 isn't "long ago" on a fresh machine)
    tradingbot._streams[mid] = [time.monotonic() - tradingbot._STREAM_TTL - 1] * 3
    try:
        assert client.get(url).status_code == 200
    finally:
        tradingbot._streams.clear()


def test_public_signal_chart_is_rate_limited(client: TestClient) -> None:
    ip = {"x-forwarded-for": "203.0.113.50"}
    codes = [client.get("/api/members/trading-os/signals/999999/chart.png", headers=ip).status_code for _ in range(25)]
    assert codes[0] == 404 and codes[-1] == 429
    assert client.get("/api/members/trading-os/signals/999999/chart.png", headers={"x-forwarded-for": "203.0.113.51"}).status_code == 404
