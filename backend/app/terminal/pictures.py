"""The picture behind every Terminal story (owner, 2026-11-23: "in the Terminal I want the image ... wherever it sources the images from").

For a Terminal story (a trending topic) the picture is worked out by the same Visual Editor the News Desk posts with (app/newsdesk/visual,
clean, editor); for a News Desk event it is the picture the post used or will use. When no licensed picture passes, the source article's
own preview is looked up (app/newsdesk/preview); when that fails too, the post is held with every reason (owner, 2026-12-04: no image,
no publication).

Regenerate (owner, 2026-12-01: "in the Terminal itself already add photos to the posts with option to regenerate"): `regenerate` turns
down the picture shown now and asks the same Visual Editor again with every turned-down picture excluded, under exactly the same
licence, relevance and vision gates. The answer is pinned on the event (ev.facts["picture_choice"]) or the story (t.parts), and
app/newsdesk/visual.for_event honours the pin in every lane (Telegram, X, Trending's X post), so the regenerated picture is the one that
publishes. With no other eligible picture the pin says so: the article's own preview is the picture, else the post is held; a drawn
card never stands in.
Only posts not yet sent can be regenerated: a sent message is never edited.

`out` turns a picture into what the Terminal's image panel shows: the image itself, where it came from (the editor's library, a Commons
search, Price Chat's own chart, the article's preview), the photo's page, its author, its licence, the credit line, and why it was chosen
or what was refused. Nothing here sends anything; reading a picture is free (no paid AI call).
"""

from __future__ import annotations

import base64
import io
import logging
import time
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models.newsdesk import NdEvent, NdTelegramSettings
from app.models.trending import TtTopic

logger = logging.getLogger(__name__)

CACHE_SECONDS = 600
_cache: dict[tuple[str, int, str], tuple[float, bytes, dict[str, Any]]] = {}


def topic_event(t: TtTopic, now: datetime) -> NdEvent:
    """A Terminal story as the event the Visual Editor reads (never added to the database), with the owner's Regenerate choice."""
    from app.newsdesk import visual

    srcs = [{"name": str(x.get("outlet") or x.get("source") or ""), "url": str(x.get("url") or ""), "title": str(x.get("title") or "")}
            for x in (t.sources or [])[:6] if isinstance(x, dict)]
    choice = (t.parts or {}).get(visual.PIN_KEY)
    ev = NdEvent(key=f"terminal:{t.id}", kind="news", title=t.title, headline=t.title, topic=t.category or "", label="", sources=srcs,
                 facts={visual.PIN_KEY: choice} if isinstance(choice, dict) else {}, released_at=now, first_seen=t.first_seen or now, evidence="")
    ev.id = None
    return ev


def _used(db: Session) -> tuple[set[str], list[list[Any]]]:
    tg = db.get(NdTelegramSettings, 1)
    records = [list(r) for r in (((tg.state or {}) if tg is not None else {}).get("used_photos") or []) if r]
    return {r[0] for r in records if r and r[0]}, records


async def picture_of(db: Session, ev: NdEvent, now: datetime, *, transport: Any = None, platform: str = "telegram") -> tuple[bytes, dict[str, Any]]:
    """The picture a post of this event carries: a licensed picture, else the article's preview, else held (b"" and the reasons)."""
    from app.newsdesk import preview, visual

    used, records = _used(db)
    try:
        image, meta = await visual.for_event(ev, used=used, transport=transport, now=now, db=db, platform=platform, records=records)
    except visual.NumbersRefused as e:
        return b"", {"kind": "held", "layout": "held", "why": f"the story's figures did not check out: {e}"}
    if image:
        return image, meta
    links = [str(x.get("url") or "") for x in ev.sources or []]
    got, looks = await preview.first_working(links, transport)
    if got is not None:
        return b"", preview.meta_for(got, meta)
    return b"", {**meta, "kind": "held", "layout": "held", "previews": [p.out() for p in looks],
                 "why": meta.get("why") or "no licensed picture passed the Visual Editor"}


async def for_topic(db: Session, t: TtTopic, now: datetime, *, transport: Any = None, fresh: bool = False) -> tuple[bytes, dict[str, Any]]:
    key = ("topic", t.id, f"{t.title}|{_choice_at(topic_event(t, now))}")
    hit = _cache.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1], hit[2]
    image, meta = await picture_of(db, topic_event(t, now), now, transport=transport)
    _keep(key, image, meta)
    return image, meta


async def for_event(db: Session, event_id: int, now: datetime, *, transport: Any = None) -> tuple[bytes, dict[str, Any]] | None:
    """A News Desk event's picture: the stored article preview or hold as it was decided, else drawn again from what was stored."""
    ev = db.get(NdEvent, event_id)
    if ev is None:
        return None
    stored = dict((ev.facts or {}).get("visual") or {})
    if stored.get("kind") in ("link_preview", "held"):
        return b"", stored
    key = ("event", ev.id, f"{ev.headline}|{ev.updated_at}|{_choice_at(ev)}")
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1], hit[2]
    copy = NdEvent(key=ev.key, kind=ev.kind, title=ev.title, headline=ev.headline, topic=ev.topic, label=ev.label, sources=ev.sources,
                   facts=dict(ev.facts or {}), virality=ev.virality, released_at=ev.released_at, first_seen=ev.first_seen, evidence=ev.evidence)
    copy.id = ev.id
    image, meta = await picture_of(db, copy, now, transport=transport)
    _keep(key, image, meta)
    return image, meta


def _choice_at(ev: Any) -> str:
    from app.newsdesk import visual

    c = visual.choice_of(ev)
    return f"{c.get('at') or ''}:{len(c.get('rejected') or [])}" if c else ""


def _keep(key: tuple[str, int, str], image: bytes, meta: dict[str, Any]) -> None:
    if len(_cache) > 60:
        _cache.clear()
    _cache[key] = (time.monotonic(), image, meta)


def source_label(meta: dict[str, Any]) -> str:
    """Where the picture came from, in the owner's words."""
    from app.newsdesk import photos

    kind = str(meta.get("kind") or "")
    if kind == "link_preview":
        return f"Article preview from {meta.get('site') or 'the source'} (shown by Telegram, not re-uploaded)"
    if kind in ("held", "text"):
        return "No picture passed the checks: the post is held, not published (owner, 2026-12-04: no image, no publication)"
    if kind == "template":
        return f"Price Chat graphic ({meta.get('layout') or 'chart'}) from verified market data"
    if kind in ("chart", "data"):
        return "Price Chat chart from verified market data"
    if kind == "ai":
        return "AI illustration from the GPU PC (labelled)"
    if kind == "photo" or meta.get("url"):
        p = meta.get("photo") or {}
        where = photos.SOURCE_NAMES.get(str(p.get("source") or p.get("provider") or "wikimedia").lower(), "Wikimedia Commons")
        if meta.get("library"):
            return f"Editor's photo library ({meta['library']}), from {where}"
        if meta.get("person"):
            return f"Photo of {meta['person']} found on {where}"
        return f"Photo found on {where}"
    return kind or "unknown"


THUMB_WIDTH = 240


def thumbnail(image: bytes, width: int = THUMB_WIDTH) -> bytes:
    """A small JPEG of the picture for the Terminal's list (a few kB instead of the full post picture)."""
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(image)).convert("RGB")
        img.thumbnail((width, width * 2))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=72, optimize=True)
        return buf.getvalue()
    except Exception as e:  # noqa: BLE001 - the full picture instead
        logger.info("terminal pictures: no thumbnail (%s)", type(e).__name__)
        return image


def out(image: bytes, meta: dict[str, Any], *, thumb: bool = False) -> dict[str, Any]:
    """The image panel: the picture and everything about it (`thumb`: a small JPEG for the feed's rows)."""
    p = meta.get("photo") or {}
    editor = meta.get("editor") or {}
    if image and thumb:
        image = thumbnail(image)
    mime = "image/jpeg" if image[:3] == b"\xff\xd8\xff" else "image/png"
    kind = str(meta.get("kind") or ("photo" if meta.get("url") else "text"))
    return {
        "kind": kind,
        "held": not image and kind != "link_preview",  # no picture: the post is held, never sent as words alone (owner, 2026-12-04)
        "pinned": bool(meta.get("pinned")),
        "image": f"data:{mime};base64,{base64.b64encode(image).decode()}" if image else "",
        "preview_image": str(meta.get("image_url") or "") if kind == "link_preview" else "",
        "source": source_label(meta),
        "page": str(meta.get("page") or p.get("page") or ""),
        "title": str(meta.get("title") or p.get("title") or ""),
        "author": str(p.get("creator") or ""),
        "licence": str(meta.get("licence") or p.get("licence") or ""),
        "licence_url": str(p.get("licence_url") or ""),
        "credit": str(meta.get("credit_line") or meta.get("credit") or p.get("credit") or ""),
        "site": str(meta.get("site") or ""),
        "size": [int(meta.get("width") or p.get("width") or 0), int(meta.get("height") or p.get("height") or 0)],
        "why": str(editor.get("why") or meta.get("why") or ""),
        "depiction": str(editor.get("depiction") or ""),
        "previews": [{"site": x.get("site") or x.get("url"), "ok": bool(x.get("ok")), "why": x.get("why", "")} for x in meta.get("previews") or []],
    }


# ------------------------------------------------------------------------------------------------------- Regenerate (owner, 2026-12-01)
SENT_TG = ("delivered", "uncertain")
SENT_X = ("published", "uncertain", "publishing")  # an X dry run sent nothing: its picture can still change


def event_sent(ev: NdEvent) -> bool:
    return ev.tg_status in SENT_TG or ev.x_status in SENT_X


def topic_sent(db: Session, t: TtTopic) -> bool:
    from sqlalchemy import select

    from app.models.trending import TtPost

    if (t.parts or {}).get("telegram"):
        return True
    return db.scalar(select(TtPost.id).where(TtPost.topic_id == t.id, TtPost.status.in_(SENT_X)).limit(1)) is not None


def state(db: Session, kind: str, item: Any) -> dict[str, Any]:
    """What the panel needs about Regenerate: whether the post was sent (then nothing changes) and how many pictures were turned down."""
    from app.newsdesk import visual

    c = visual.choice_of(topic_event(item, datetime.now()) if kind == "topic" else item)
    sent = topic_sent(db, item) if kind == "topic" else event_sent(item)
    return {"sent": sent, "rejected": int(c.get("count") or 0), "regenerated": bool(c.get("pinned"))}


class AlreadySent(ValueError):
    pass


async def regenerate(db: Session, kind: str, item_id: int, now: datetime, *, transport: Any = None,
                     reset: bool = False) -> tuple[bytes, dict[str, Any]] | None:
    """Turn down the picture shown now and pin a different eligible one (none passes: the preview, else held). None: no such post.
    `reset` forgets the owner's choices for the post (the Visual Editor chooses as before). Raises AlreadySent for a sent post."""
    from app.newsdesk import visual

    item: Any
    if kind == "topic":
        item = db.get(TtTopic, item_id)
        if item is None:
            return None
        if topic_sent(db, item):
            raise AlreadySent("Already sent: Regenerate never edits a sent message.")
    else:
        item = db.get(NdEvent, item_id)
        if item is None:
            return None
        if event_sent(item):
            raise AlreadySent("Already sent: Regenerate never edits a sent message.")
    if reset:
        _store(kind, item, None)
        db.commit()
        _forget(kind, item_id)
        if kind == "topic":
            return await for_topic(db, item, now, transport=transport, fresh=True)
        return await for_event(db, item_id, now, transport=transport)
    current = await for_topic(db, item, now, transport=transport) if kind == "topic" else await for_event(db, item_id, now, transport=transport)
    before = visual.choice_of(topic_event(item, now) if kind == "topic" else item)
    shown_keys = visual.picture_keys(current[1]) if current and current[0] else set()
    rejected = list(dict.fromkeys([*(before.get("rejected") or []), *sorted(shown_keys)]))
    count = int(before.get("count") or 0) + (1 if shown_keys else 0)  # pictures turned down (a photo has two keys: its file and its page)
    choice: dict[str, Any] = {"pinned": None, "rejected": rejected, "count": count, "at": now.isoformat()}
    trial = topic_event(item, now) if kind == "topic" else _copy(item)
    trial.facts = {**{k: v for k, v in (trial.facts or {}).items() if k != "visual"}, visual.PIN_KEY: choice}
    used, records = _used(db)
    try:
        image, meta = await visual.for_event(trial, used=used, transport=transport, now=now, db=db, records=records)
    except visual.NumbersRefused as e:
        image, meta = b"", {"why": f"the story's figures did not check out: {e}"}
    if image:
        pin = {k: v for k, v in meta.items() if k != "pinned"}
        why = str((meta.get("editor") or {}).get("why") or meta.get("why") or "")
    else:
        why = "no other relevant, licensed, verified photograph passed the checks: the article's own preview is the picture, else the post is held (no image, no publication)"
        pin = {"style": str(meta.get("style") or ""), "kind": "text", "layout": "text", "why": why}
        image = b""
    choice["pinned"] = pin
    _store(kind, item, choice)
    db.commit()
    _forget(kind, item_id)
    logger.info("terminal pictures: %s %s regenerated -> %s (%d turned down)", kind, item_id, pin.get("url") or pin.get("kind"), len(rejected))
    return image, {**pin, "pinned": True, "regenerated": True, "why": why}


def _copy(ev: NdEvent) -> NdEvent:
    copy = NdEvent(key=ev.key, kind=ev.kind, title=ev.title, headline=ev.headline, topic=ev.topic, label=ev.label, sources=ev.sources,
                   facts=dict(ev.facts or {}), virality=ev.virality, released_at=ev.released_at, first_seen=ev.first_seen, evidence=ev.evidence)
    copy.id = ev.id
    return copy


def _store(kind: str, item: Any, choice: dict[str, Any] | None) -> None:
    from app.newsdesk import visual

    if kind == "topic":
        parts = {k: v for k, v in (item.parts or {}).items() if k != visual.PIN_KEY}
        item.parts = {**parts, visual.PIN_KEY: choice} if choice is not None else parts
        return
    # the stored picture of a post not yet sent is dropped: the next compose draws the pinned one (X redraws what Telegram then sent)
    facts = {k: v for k, v in (item.facts or {}).items() if k not in (visual.PIN_KEY, "visual")}
    item.facts = {**facts, visual.PIN_KEY: choice} if choice is not None else facts


def _forget(kind: str, item_id: int) -> None:
    for key in [k for k in _cache if k[0] == kind and k[1] == item_id]:
        _cache.pop(key, None)
