"""The source article's own link preview (owner, 2026-11-23).

When no licensed photograph of the story passes the Visual Editor, the post can still carry the real picture of the event: Telegram's
link preview of the source article. Telegram fetches the article page itself and shows the picture the publisher chose for sharing
(its og:image), large and above the words, with the outlet's name. The desk never downloads that picture to re-upload it: publishers'
photos are licensed to them, not to Price Chat (owner: "Don't download and republish copyrighted publisher images without permission").

Before a post relies on a preview, `check` reads the article the way Telegram's preview robot does and confirms the page offers a real,
large picture: a paywalled page (FT) or one that blocks robots (CoinDesk) offers none, and a logo, a placeholder or a small thumbnail is
refused. Only the image's header is read, to learn its size. A post with neither a licensed picture nor a working preview is held for
the owner's review: the desk never publishes text-only on its own.
"""

from __future__ import annotations

import html as _html
import io
import logging
import re
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image

logger = logging.getLogger(__name__)

UA = {"User-Agent": "TelegramBot (like TwitterBot)", "Accept": "text/html,application/xhtml+xml"}
PAGE_MAX = 1_500_000  # bytes of the article read at most (the <head> is near the top)
IMAGE_PEEK = 262_144  # bytes of the picture read, only to learn its size
MIN_WIDTH, MIN_HEIGHT = 600, 314  # smaller previews show as a thumbnail, not the large picture the post needs
NOT_A_PHOTO = re.compile(r"(logo|favicon|placeholder|default[-_]?(?:image|og|share)|sprite|icon[-_]|apple-touch|brand[-_]?image|"
                         r"social[-_]?share[-_]?default|fallback)", re.I)
TIMEOUT = 12.0
# owner, 2026-12-04 ("A link alone does not qualify"): the image audit of t.me/s/Pricechatupdates found previews Telegram showed only as a
# small thumbnail beside the text, though their pictures were large: every CNA article (209 CBS; 223, 224, 230, 237, 242 CNA). CNA's pages
# declare a small card (twitter:card "summary"); CBS's declare a large one and still showed small. A page that declares a small card is
# refused, and these sites are refused outright until a fresh audit shows them large.
THUMBNAIL_SITES = frozenset({"channelnewsasia.com", "cna.asia", "cbsnews.com"})
# a live blog or a "latest" page leads with whatever picture the newest entry has, rarely the post's story (225: a South Korean destroyer for
# "Two Italians killed in Iranian drone attack in Kuwait", The National's "Middle East latest")
LIVE_PAGE = re.compile(r"(/live/|/live-|liveblog|live-blog|live-updates|/latest/|-latest-|as-it-happened)", re.I)
LIVE_TITLE = re.compile(r"^(?:live\b|.*\blive updates?\b|.*\blive:|.*\blatest:|.*\bas it happened\b|middle east latest\b)", re.I)


@dataclass
class Preview:
    url: str
    ok: bool
    why: str = ""
    image_url: str = ""
    width: int = 0
    height: int = 0
    site: str = ""
    title: str = ""

    def out(self) -> dict[str, Any]:
        return asdict(self)


def _meta(page: str, *names: str) -> str:
    for name in names:
        for rx in (rf'<meta[^>]+(?:property|name)=["\']{re.escape(name)}["\'][^>]*content=["\']([^"\']+)',
                   rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']{re.escape(name)}["\']'):
            m = re.search(rx, page, re.I)
            if m:
                return _html.unescape(m.group(1)).strip()
    return ""


def site_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def parse(page: str, url: str) -> tuple[str, str, str]:
    """(image URL, site name, title) the page offers for link previews."""
    head = page[: page.lower().find("</head>") + 7] if "</head>" in page.lower() else page
    image = _meta(head, "og:image:secure_url", "og:image", "og:image:url", "twitter:image", "twitter:image:src")
    site = _meta(head, "og:site_name") or site_of(url)
    title = _meta(head, "og:title", "twitter:title")
    return (urljoin(url, image) if image else ""), site, title


def small_card(page: str) -> bool:
    """The page asks for a small preview card (twitter:card "summary", not "summary_large_image")."""
    head = page[: page.lower().find("</head>") + 7] if "</head>" in page.lower() else page
    return _meta(head, "twitter:card").strip().lower() == "summary"


def text_card(data: bytes) -> bool:
    """A headline card, not a photograph: flat, colourless and low in contrast (the audit's Meduza card, 222: grey text on a dark ground).
    Read from the bytes already peeked; a picture that can't be decoded from them is given the benefit of the doubt."""
    from PIL import ImageFile, ImageFilter, ImageStat

    ImageFile.LOAD_TRUNCATED_IMAGES = True
    try:
        with Image.open(io.BytesIO(data)) as img:
            small = img.convert("RGB").resize((96, 96))
    except Exception:  # noqa: BLE001
        return False
    finally:
        ImageFile.LOAD_TRUNCATED_IMAGES = False
    grey = small.convert("L")
    contrast = ImageStat.Stat(grey).stddev[0]
    flat = sum(1 for v in grey.filter(ImageFilter.FIND_EDGES).getdata() if v < 8) / (96 * 96)
    colour = ImageStat.Stat(small.convert("HSV")).mean[1]
    return colour < 12 and flat >= 0.78 and contrast < 32


async def _read(client: httpx.AsyncClient, url: str, limit: int, headers: dict[str, str]) -> tuple[int, bytes, str]:
    async with client.stream("GET", url, headers=headers, timeout=TIMEOUT, follow_redirects=True) as r:
        buf = bytearray()
        async for chunk in r.aiter_bytes():
            buf += chunk
            if len(buf) >= limit:
                break
        return r.status_code, bytes(buf[:limit]), str(r.url)


def _size(data: bytes) -> tuple[int, int] | None:
    try:
        with Image.open(io.BytesIO(data)) as img:
            return img.size
    except Exception:  # noqa: BLE001 - a header PIL can't read from the first bytes
        return None


async def check(url: str, transport: Any = None) -> Preview:
    """Whether Telegram's preview of this article will show a real, large picture."""
    if not url.startswith("https://"):
        return Preview(url, False, "not an https link")
    if site_of(url) in THUMBNAIL_SITES or any(site_of(url).endswith("." + s) for s in THUMBNAIL_SITES):
        return Preview(url, False, f"{site_of(url)} previews show only as a small thumbnail on Telegram (image audit 2026-12-04)", site=site_of(url))
    if LIVE_PAGE.search(urlparse(url).path):
        return Preview(url, False, "a live blog: its lead picture is whatever the newest entry shows, not this story", site=site_of(url))
    try:
        async with httpx.AsyncClient(transport=transport) as client:
            status, body, final = await _read(client, url, PAGE_MAX, UA)
            if status >= 400:
                return Preview(url, False, f"the article page answered {status} to a preview robot")
            page = body.decode("utf-8", "ignore")
            image, site, title = parse(page, final)
            if not image:
                return Preview(url, False, "the article offers no preview picture (paywall, robot block or none set)", site=site, title=title)
            if LIVE_TITLE.search(title or ""):
                return Preview(url, False, "a live blog: its lead picture is whatever the newest entry shows, not this story", image, site=site, title=title)
            if small_card(page):
                return Preview(url, False, "the page asks for a small preview card: Telegram would show a thumbnail", image, site=site, title=title)
            if NOT_A_PHOTO.search(urlparse(image).path):
                return Preview(url, False, "the preview picture is a logo or a placeholder, not a photo", image, site=site, title=title)
            status, head, _ = await _read(client, image, IMAGE_PEEK, {"User-Agent": UA["User-Agent"]})
            if status >= 400:
                return Preview(url, False, f"the preview picture answered {status}", image, site=site, title=title)
            size = _size(head)
            if size is None:
                return Preview(url, False, "the preview picture could not be read", image, site=site, title=title)
            w, h = size
            if w < MIN_WIDTH or h < MIN_HEIGHT:
                return Preview(url, False, f"the preview picture is small ({w}x{h}): Telegram would show a thumbnail", image, w, h, site, title)
            if text_card(head):
                return Preview(url, False, "the preview picture is a headline card, not a photograph", image, w, h, site, title)
            return Preview(url, True, "", image, w, h, site, title)
    except httpx.HTTPError as e:
        return Preview(url, False, f"the article could not be read ({type(e).__name__})")


def same_story(page_title: str, story: str) -> bool:
    """Whether the article page's own title tells the post's story: at least a third of the story's content words (or two of them, for a
    short headline) are in the page's title. An empty page title passes (nothing says it's another story)."""
    import re as _re

    if not page_title or not story:
        return True
    words = lambda t: {w for w in _re.findall(r"[a-z0-9$]{3,}", t.lower()) if w not in _STOP}  # noqa: E731
    a, b = words(story), words(page_title)
    shared = len(a & b)
    return shared >= 2 or (bool(a) and shared / len(a) >= 1 / 3)


_STOP = {"the", "and", "for", "with", "from", "that", "this", "after", "amid", "over", "into", "says", "said", "will", "new", "its", "his", "her",
         "has", "have", "are", "was", "were", "not", "but", "about", "more", "than", "just", "now"}


async def first_working(urls: list[str], transport: Any = None, limit: int = 3, story: str = "") -> tuple[Preview | None, list[Preview]]:
    """The first source article (in the post's own order) whose preview shows a real picture and whose page tells the same story, and every
    look taken. story: the post's headline (audit 2026-12-01, TG85: a Tether-fees post showed Bitcoin Magazine's "Bithumb Hack Exposed
    Passports" preview, another story's page)."""
    looks: list[Preview] = []
    for u in list(dict.fromkeys(u for u in urls if u))[:limit]:
        p = await check(u, transport)
        if p.ok and story and not same_story(p.title, story):
            p = Preview(p.url, False, f"the page's title is another story: {p.title[:90]}", p.image_url, p.width, p.height, p.site, p.title)
        looks.append(p)
        if p.ok:
            return p, looks
        logger.info("article preview: %s: %s", site_of(u), p.why)
    return None, looks


def meta_for(p: Preview, base: dict[str, Any]) -> dict[str, Any]:
    """What the post's picture record says when the picture is the article's own preview (shown by Telegram, never re-uploaded)."""
    return {**base, "kind": "link_preview", "layout": "link_preview", "preview_url": p.url, "image_url": p.image_url, "width": p.width,
            "height": p.height, "site": p.site, "page": p.url, "title": p.title, "credit_line": f"Picture: {p.site} (article preview)",
            "licence": "Publisher's own link preview, shown by Telegram from the article page; not downloaded or re-uploaded by Price Chat",
            "source": "article preview"}
