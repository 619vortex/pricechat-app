"""Search heads, link previews and sitemaps (app.seo). TEST FIXTURES only: made-up members."""

import json
import re
from html import unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.members import service as members
from app.seo import heads, sitemaps

GOLDEN = Path(__file__).resolve().parents[2] / "frontend" / "src" / "website" / "seoHeads.golden.json"


# --- the same strings as the website (frontend/src/website/seo.ts checks the same file) -----------------------------------


@pytest.fixture(scope="module")
def golden() -> dict:
    if not GOLDEN.exists():
        pytest.skip("the frontend folder isn't next to the backend")
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_heads_match_the_website(golden: dict) -> None:
    base = golden["base"]
    assert {p: {"title": t, "description": d} for p, (t, d) in heads.PAGES.items()} == golden["pages"]
    assert {p: heads.is_noindex(p) for p in golden["noindex"]} == golden["noindex"]
    assert heads.absolutize({"item": "/u/a", "x": ["/earn", "https://x.test/"]}, base) == {"item": f"{base}/u/a", "x": [f"{base}/earn", "https://x.test/"]}
    for c in golden["profiles"]:
        assert heads.profile_head(c["profile"]) == c["head"]


def test_browser_number_formats() -> None:
    assert heads.encode_component("Team Rocket (Rocket Gang) & Co/2") == "Team%20Rocket%20(Rocket%20Gang)%20%26%20Co%2F2"


# --- fixtures ------------------------------------------------------------------------------------------------------------


def _member(db: Session, name: str, public_profile: bool = False):  # type: ignore[no-untyped-def]
    m = members.create_member(db)
    m.username, m.username_key, m.public_profile = name, name.lower(), public_profile
    db.commit()
    return m


def _og(client: TestClient, path: str):  # type: ignore[no-untyped-def]
    r = client.get(f"/api/website/seo/og/{path}")
    assert r.status_code == 200
    return r


def _title(html: str) -> str:
    m = re.search(r"<title>(.*?)</title>", html)
    assert m
    return unescape(m.group(1))


# --- link previews -------------------------------------------------------------------------------------------------------


def test_profiles_and_owner_pages_preview(client: TestClient, db: Session) -> None:
    _member(db, "kiwi_fan", public_profile=True)
    _member(db, "quiet_one", public_profile=False)
    r = _og(client, "u/kiwi_fan")
    assert _title(r.text).startswith("kiwi_fan · Price Chat Passport") and "x-robots-tag" not in r.headers
    q = _og(client, "u/quiet_one")
    assert "quiet_one" not in q.text and q.headers["x-robots-tag"] == "noindex" and '<meta name="robots" content="noindex">' in q.text
    for path in ("passport", "u/nobody_here", "nowhere/at/all", "pokemon", "pokemon/cards/7", "pokemon/vault/5", "pokemon/portfolio/u/ash", "giveaway"):
        assert _og(client, path).headers.get("x-robots-tag") == "noindex", path  # retired Pokémon pages: the general card, never indexed
    assert "x-robots-tag" not in _og(client, "vpn").headers and _title(_og(client, "vpn").text) == "Vortex VPN · Price Chat"


# --- sitemaps ------------------------------------------------------------------------------------------------------------


def _locs(client: TestClient, name: str) -> list[str]:
    r = client.get(f"/api/website/seo/sitemaps/{name}.xml")
    assert r.status_code == 200, name
    return re.findall(r"<loc>(.*?)</loc>", r.text)


def test_sitemaps_cover_every_public_page_and_nothing_private(client: TestClient, db: Session) -> None:
    _member(db, "kiwi_fan", public_profile=True)
    _member(db, "quiet_one", public_profile=False)

    index = client.get("/api/website/seo/sitemap.xml")
    assert index.status_code == 200 and "s-maxage=3600" in index.headers["cache-control"]
    files = re.findall(r"/sitemaps/([\w-]+)\.xml", index.text)
    assert files == ["pages-1", "profiles-1"]
    assert index.text.count("<lastmod>") <= len(files)

    pages = _locs(client, "pages-1")
    for p in ("/", "/vpn", "/earn", "/earn/brain", "/learn"):
        assert any(x.endswith(p) and x.count("/") == 2 + p.count("/") for x in pages), p
    assert not any("passport" in x or "admin" in x or "pokemon" in x or "giveaway" in x for x in pages)
    assert _locs(client, "pages") == pages  # the older name still answers

    profiles = _locs(client, "profiles-1")
    assert "http://127.0.0.1:5173/u/kiwi_fan" in profiles and not any("quiet_one" in x for x in profiles)
    for bad in ("cards-1", "market-1", "vault-1", "portfolios-1", "secrets-1", "pages-0", "pages-x", "profiles-²"):
        assert client.get(f"/api/website/seo/sitemaps/{bad}.xml").status_code == 404, bad


def test_sitemaps_split_and_are_built_once_an_hour(client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    for i in range(10):
        _member(db, f"fan_{i}", public_profile=True)
    monkeypatch.setattr(sitemaps, "PART", 3)
    calls = {"n": 0}
    real = sitemaps.KINDS["profiles"]

    def counting(s: Session) -> list:
        calls["n"] += 1
        return real(s)

    monkeypatch.setitem(sitemaps.KINDS, "profiles", counting)
    files = re.findall(r"/sitemaps/(profiles-\d+)\.xml", client.get("/api/website/seo/sitemap.xml").text)
    assert len(files) == 4
    got = [x for f in files for x in _locs(client, f)]
    assert len(got) == 10 and len(set(got)) == 10
    assert calls["n"] == 1  # the index and every file came from one build
