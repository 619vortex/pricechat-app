"""Owner, 2026-12-01: "IN THE TERMINAL ITSELF ALREADY ADD PHOTOS TO THE POSTS WITH OPTION TO "REGENERATE"".

Regenerate turns down the picture a post shows and asks the same Visual Editor again with every turned-down picture excluded (the
editor's library rotation, the searched photos), under the same licence, relevance and vision gates as publishing. The choice is pinned
on the event, and the Telegram lane and X publish exactly that picture; with no other eligible picture the post goes as text only, never
with a drawn card. A sent post is never changed. No real service is called."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from PIL import Image

from app.models.newsdesk import NdEvent
from app.newsdesk import clean, editor, photography, photos, visual
from app.terminal import pictures

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
HEAD = "Gold hits a record high as investors seek safety"
GOLD = photography.BY_KEY["gold"]


def _rec(i: int) -> photos.LicensedPhoto:
    return photos.LicensedPhoto(title=GOLD.files[i], url=f"https://upload.wikimedia.org/gold{i}.jpg",
                                page=f"https://commons.wikimedia.org/wiki/File:Gold{i}.jpg", creator=f"Author {i}", provider="wikimedia",
                                source="wikimedia", licence="CC BY 2.0", licence_url="https://creativecommons.org/licenses/by/2.0",
                                width=3000, height=2000)


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The gold library with the records the test sets; downloads and pixel checks stubbed (the pictures themselves aren't under test)."""
    state: dict[str, Any] = {"records": [_rec(0), _rec(1)], "downloads": []}
    pictures._cache.clear()
    from app.newsdesk import network

    monkeypatch.setattr(network, "DEFAULT_STYLE", "clean")  # production's style (conftest defaults the older tests to classic)

    async def records(client: Any, subject: Any) -> list[Any]:
        return list(state["records"]) if subject.key == "gold" else []

    async def fetch(client: Any, p: Any, min_width: int = 0, colour: bool = True) -> Image.Image:
        return Image.new("RGB", (1800, 1200), (150, 120, 40))

    async def download(url: str, transport: Any = None) -> Image.Image:
        state["downloads"].append(url)
        return Image.new("RGB", (1800, 1200), (150, 120, 40))

    monkeypatch.setattr(photography, "_records", records)
    monkeypatch.setattr(photos, "fetch", fetch)
    monkeypatch.setattr(clean, "download", download)
    monkeypatch.setattr(editor, "pixel_problem", lambda *a, **k: "")
    return state


def _event(db: Any, **kw: Any) -> NdEvent:
    ev = NdEvent(key=f"story:gold:{kw.get('tg_status', 'pending')}:{kw.get('x_status', 'pending')}", kind="news", title=HEAD, headline=HEAD,
                 status="released", released_at=NOW, first_seen=NOW, sources=[], facts={}, **kw)
    db.add(ev)
    db.commit()
    return ev


async def test_regenerate_returns_a_different_library_photo_when_two_qualify(db: Any, library: dict[str, Any]) -> None:
    ev = _event(db)
    first = await pictures.for_event(db, ev.id, NOW)
    assert first is not None and first[0] and first[1]["url"] == _rec(0).url
    image, meta = await pictures.regenerate(db, "event", ev.id, NOW)  # type: ignore[misc]
    assert image and meta["kind"] == "photo" and meta["url"] == _rec(1).url and meta["library"] == "gold"
    db.refresh(ev)
    choice = ev.facts[visual.PIN_KEY]
    assert choice["pinned"]["url"] == _rec(1).url and _rec(0).url in choice["rejected"]
    out = pictures.out(image, meta)
    assert out["pinned"] and not out["held"] and out["image"].startswith("data:image/")
    again = await pictures.for_event(db, ev.id, NOW)  # the Terminal shows the pinned one from now on
    assert again is not None and again[1]["url"] == _rec(1).url


async def test_turned_down_photos_are_never_offered_again_and_then_the_post_is_held(db: Any, library: dict[str, Any]) -> None:
    ev = _event(db)
    await pictures.regenerate(db, "event", ev.id, NOW)
    image, meta = await pictures.regenerate(db, "event", ev.id, NOW)  # type: ignore[misc]
    assert image == b"" and meta["kind"] == "text" and "no image, no publication" in meta["why"]  # owner, 2026-12-04
    db.refresh(ev)
    assert set(ev.facts[visual.PIN_KEY]["rejected"]) >= {_rec(0).url, _rec(1).url}
    out = pictures.out(image, meta)
    assert out["held"] and out["image"] == "" and out["source"].startswith("No picture passed the checks: the post is held, not published")  # 2026-12-04
    # a third photo added to the library later is offered; the two turned down still are not
    library["records"].append(_rec(2))
    image, meta = await pictures.regenerate(db, "event", ev.id, NOW)  # type: ignore[misc]
    assert image and meta["url"] == _rec(2).url


async def test_regenerate_with_no_eligible_picture_is_text_only_never_a_drawn_card(db: Any, library: dict[str, Any]) -> None:
    library["records"] = []
    ev = _event(db)
    image, meta = await pictures.regenerate(db, "event", ev.id, NOW)  # type: ignore[misc]
    assert image == b"" and meta["kind"] == "text" and meta["layout"] == "text"
    assert not any(k in meta for k in ("template", "card", "design")) and meta.get("kind") not in ("card", "graphic", "artwork", "template")


async def test_the_pinned_photo_is_what_telegram_and_x_publish(db: Any, library: dict[str, Any]) -> None:
    ev = _event(db)
    await pictures.regenerate(db, "event", ev.id, NOW)
    db.refresh(ev)
    assert "visual" not in ev.facts  # nothing stale from before the choice
    # Telegram's lane: compose_visual calls visual.for_event with the photos already used, in rotation order (gold 0 is least used)
    records = [[_rec(1).url, "2026-11-30T00:00:00+00:00", "an older gold story", "k"]]
    image, meta = await visual.for_event(ev, used={_rec(1).url}, records=records, now=NOW, db=db)
    assert image and meta["url"] == _rec(1).url and meta.get("pinned")
    assert library["downloads"] == [_rec(1).url]  # drawn from the pinned file, nothing searched
    # X (engine's visual block: no used set, its own 16:9 frame)
    image, meta = await visual.for_event(ev, db=db, platform="x")
    assert image and meta["url"] == _rec(1).url
    with Image.open(__import__("io").BytesIO(image)) as im:
        assert im.size == photography.FRAMES["x"]


async def test_a_pin_that_no_longer_passes_the_licence_check_is_not_published(db: Any, library: dict[str, Any]) -> None:
    ev = _event(db)
    await pictures.regenerate(db, "event", ev.id, NOW)
    library["records"] = [_rec(0)]  # gold 1 left the library (licence changed or the file was deleted)
    db.refresh(ev)
    image, meta = await visual.for_event(ev, now=NOW, db=db)
    assert meta.get("url") != _rec(1).url and image == b"" and meta["kind"] == "text"  # gold 0 was turned down: text only


async def test_a_no_photo_pin_is_held_and_the_articles_preview_is_never_looked_up(db: Any, library: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Owner, 2026-12-04 (mandatory): no image, no publication. "No photo" never means words alone, and (URGENT, same day) "Article
    previews are NOT acceptable as images": the post is held without even looking for the article's preview."""
    from app.newsdesk import preview

    library["records"] = []
    ev = _event(db)
    await pictures.regenerate(db, "event", ev.id, NOW)
    db.refresh(ev)
    image, meta = await visual.for_event(ev, now=NOW, db=db)
    assert image == b"" and meta["kind"] == "text" and meta.get("pinned")

    looked: list[Any] = []

    async def no_preview(*a: Any, **k: Any) -> Any:
        looked.append(a)
        return None, []

    monkeypatch.setattr(preview, "first_working", no_preview)
    ev.sources = [{"name": "Reuters", "url": "https://www.reuters.com/markets/gold-x"}]
    db.commit()
    got = await pictures.for_event(db, ev.id, NOW)
    assert got is not None and got[0] == b"" and pictures.out(got[0], got[1])["held"], got
    assert not looked  # the article's preview is not a picture: never looked for


async def test_a_sent_post_is_never_regenerated(db: Any, library: dict[str, Any]) -> None:
    ev = _event(db, tg_status="delivered")
    with pytest.raises(pictures.AlreadySent):
        await pictures.regenerate(db, "event", ev.id, NOW)
    assert pictures.state(db, "event", ev)["sent"]
    dry = _event(db, x_status="dry_run")  # an X dry run sent nothing: its picture can still change
    assert not pictures.state(db, "event", dry)["sent"]


async def test_reset_forgets_the_owners_choices(db: Any, library: dict[str, Any]) -> None:
    ev = _event(db)
    await pictures.regenerate(db, "event", ev.id, NOW)
    image, meta = await pictures.regenerate(db, "event", ev.id, NOW, reset=True)  # type: ignore[misc]
    db.refresh(ev)
    assert visual.PIN_KEY not in ev.facts and meta["url"] == _rec(0).url


async def test_a_terminal_story_pins_its_choice_on_the_story(db: Any, library: dict[str, Any]) -> None:
    from app.models.trending import TtTopic

    t = TtTopic(key="gold-record", title=HEAD, category="markets", status="active", sources=[], parts={}, first_seen=NOW, last_seen=NOW)
    db.add(t)
    db.commit()
    image, meta = await pictures.regenerate(db, "topic", t.id, NOW)  # type: ignore[misc]
    db.refresh(t)
    assert image and meta["url"] == _rec(1).url and t.parts[visual.PIN_KEY]["pinned"]["url"] == _rec(1).url
    got = await pictures.for_topic(db, t, NOW)  # what the Terminal's Telegram button sends
    assert got[1]["url"] == _rec(1).url


def test_thumbnails_are_small_jpegs() -> None:
    import base64
    import io

    buf = io.BytesIO()
    Image.new("RGB", (1280, 1024), (10, 20, 30)).save(buf, "PNG")
    out = pictures.out(buf.getvalue(), {"kind": "photo", "url": "u"}, thumb=True)
    assert out["image"].startswith("data:image/jpeg;base64,")
    with Image.open(io.BytesIO(base64.b64decode(out["image"].split(",", 1)[1]))) as im:
        assert im.size[0] == pictures.THUMB_WIDTH


def test_the_regenerate_routes_are_on_the_admin_terminal_router() -> None:
    from app.api.routes import terminal

    paths = {(r.path, tuple(sorted(r.methods))) for r in terminal.router.routes}  # type: ignore[attr-defined]
    assert ("/terminal/events/{event_id}/picture/regenerate", ("POST",)) in paths
    assert ("/terminal/stories/{topic_id}/picture/regenerate", ("POST",)) in paths


def test_the_http_endpoints_regenerate_report_sent_posts_and_give_thumbnails(client: Any, db: Any, library: dict[str, Any]) -> None:
    ev = _event(db)
    sent = _event(db, tg_status="delivered")
    r = client.get(f"/api/terminal/events/{ev.id}/picture?thumb=true")
    assert r.status_code == 200 and r.json()["image"].startswith("data:image/jpeg") and r.json()["sent"] is False
    r = client.post(f"/api/terminal/events/{ev.id}/picture/regenerate", json={})
    assert r.status_code == 200 and r.json()["pinned"] and r.json()["rejected"] == 1 and r.json()["kind"] == "photo"
    assert client.post(f"/api/terminal/events/{sent.id}/picture/regenerate", json={}).status_code == 409
    assert client.get(f"/api/terminal/events/{sent.id}/picture").json()["sent"] is True
    assert client.post("/api/terminal/events/999999/picture/regenerate", json={}).status_code == 404
    r = client.post(f"/api/terminal/events/{ev.id}/picture/regenerate", json={"reset": True})
    assert r.status_code == 200 and r.json()["rejected"] == 0
