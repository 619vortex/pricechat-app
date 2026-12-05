"""What the sitemaps list: every public page a search engine should know, with the date its content last changed.

Kinds (each split into files of PART addresses; the index at /sitemap.xml lists them all):
  pages       the fixed public pages (heads.PAGES), lastmod from the data they show where there is one
  profiles    Kiwi Passports their member made public

Never listed: private profiles, owner-only pages (heads.NOINDEX), admin, anything unlisted or hidden.
Built at most once an hour per process (`cache`), and kept at the edge for an hour too (edge_cache.SEO_PREFIX).
"""

import math
import time
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.seo import heads

PART = 25_000  # addresses per file (the protocol's limit is 50,000)
TTL = 3600.0
Entry = tuple[str, date | None]  # (site path without the leading "/", last change)


def _day(v: date | datetime | None) -> date | None:
    return v.date() if isinstance(v, datetime) else v


def _latest(*vals: date | datetime | None) -> date | None:
    days = [d for d in (_day(v) for v in vals) if d is not None]
    return max(days) if days else None


def pages(db: Session) -> list[Entry]:
    from app.models.content_items import ContentItem

    content = db.scalar(select(func.max(ContentItem.published_at)).where(ContentItem.website_visible.is_(True)))
    return [(p, _day(content) if p in ("", "content") else None) for p in heads.PAGES]


def profiles(db: Session) -> list[Entry]:
    from app.models.members import Member

    from app.members import gummy_passport

    q = (select(Member.username, Member.updated_at).where(Member.public_profile.is_(True), Member.status == "active", Member.username.is_not(None))
         .order_by(Member.id))
    from app.gummy_game import characters

    for key, mid in gummy_passport._official(db).items():  # an official character's profile is listed only once it's public
        with characters.use(key):
            if gummy_passport.mode() != "live":
                q = q.where(Member.id != mid)
    return [(f"u/{heads.encode_component(u)}", _day(up)) for u, up in db.execute(q) if u]


KINDS: dict[str, Callable[[Session], list[Entry]]] = {"pages": pages, "profiles": profiles}


def entries(db: Session, kind: str, cache: dict[str, Any]) -> list[Entry]:
    hit = cache.get(kind)
    if hit is None or hit[0] < time.monotonic():
        hit = (time.monotonic() + TTL, KINDS[kind](db))
        cache[kind] = hit
    return hit[1]


def index(db: Session, cache: dict[str, Any]) -> list[tuple[str, date | None]]:
    """Every sitemap file, "<kind>-<n>", with the newest change in it. A kind with nothing public has no file."""
    out: list[tuple[str, date | None]] = []
    for kind in KINDS:
        rows = entries(db, kind, cache)
        for k in range(math.ceil(len(rows) / PART)):
            out.append((f"{kind}-{k + 1}", _latest(*(d for _, d in rows[k * PART:(k + 1) * PART]))))
    return out


def part(db: Session, name: str, cache: dict[str, Any]) -> list[Entry] | None:
    """One file's addresses, or None. "pages" / "profiles" (no number) are the first file, as older indexes named them."""
    kind, _, n = name.partition("-")
    if kind not in KINDS or not (n == "" or (n.isascii() and n.isdigit() and len(n) <= 6)):
        return None
    k = int(n or "1") - 1
    rows = entries(db, kind, cache)[k * PART:(k + 1) * PART] if k >= 0 else []
    return rows or None
