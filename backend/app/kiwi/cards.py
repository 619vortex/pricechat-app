"""Kiwi Services photo cards: the canonical Kiwi mascot (frontend/public/brand/kiwi.webp, copied byte for byte into
app/newsdesk/assets/kiwi.webp because the backend deploys alone; never redrawn), Price Chat green #00e58f on the dark ground.

screen_card(title, subtitle): the picture on top of each Kiwi Services screen (cached: a handful of distinct cards).
promo_card(...): the daily promo's "Explore Kiwi Services" picture, with real numbers only (none when there are none).
Emoji don't draw in the card's font, so cards hold words only; the caption under them carries the emoji.
"""

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app import brand

ASSETS = Path(__file__).resolve().parents[1] / "newsdesk" / "assets"
FONT = ASSETS / "Inter-Variable.ttf"
MASCOT = ASSETS / "kiwi.webp"
GREEN = "#00e58f"
GROUND, PANEL, EDGE, TEXT, SOFT, MUTED = "#070b09", "#0f1a14", "#1d3327", "#f6f8f4", "#bcc7bf", "#84918a"
W, H = 1200, 600


def _font(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT), size)
    try:
        f.set_variation_by_name(weight)
    except Exception:  # noqa: BLE001
        pass
    return f


@lru_cache(maxsize=1)
def _mascot() -> Image.Image:
    return Image.open(MASCOT).convert("RGBA")


def _ground(w: int, h: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (w, h), GROUND)
    d = ImageDraw.Draw(img)
    d.rectangle([0, h - 8, w, h], fill=GREEN)
    return img, d


def _disc(img: Image.Image, cx: int, cy: int, r: int) -> None:
    """The Price Chat green disc the Kiwi sits on (like the favicon), with a soft mint glow and an anti-aliased edge."""
    glow = Image.new("L", img.size, 0)
    ImageDraw.Draw(glow).ellipse([cx - r - 26, cy - r - 26, cx + r + 26, cy + r + 26], fill=90)
    glow = glow.filter(ImageFilter.GaussianBlur(28))
    img.paste(Image.new("RGB", img.size, GREEN), (0, 0), glow)
    k = 4  # drawn at 4x and downscaled: a smooth edge
    mask = Image.new("L", (2 * r * k, 2 * r * k), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, 2 * r * k - 1, 2 * r * k - 1], fill=255)
    mask = mask.resize((2 * r, 2 * r), Image.LANCZOS)
    img.paste(Image.new("RGB", (2 * r, 2 * r), GREEN), (cx - r, cy - r), mask)


def _fit(d: ImageDraw.ImageDraw, text: str, size: int, weight: str, width: int) -> ImageFont.FreeTypeFont:
    while size > 20 and d.textlength(text, font=_font(size, weight)) > width:
        size -= 2
    return _font(size, weight)


def _png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def _paste_mascot(img: Image.Image, r: int, cx: int, cy: int) -> None:
    """The canonical Kiwi (unchanged pixels, only scaled DOWN with LANCZOS from the 1000 px source) centred on the green disc."""
    _disc(img, cx, cy, r)
    m = _mascot()
    width = min(m.width, int(r * 1.5))  # never upscaled
    k = width / m.width
    m = m.resize((width, max(1, int(m.height * k))), Image.LANCZOS)
    img.paste(m, (cx - m.width // 2, cy - m.height // 2 + int(r * 0.04)), m)


@lru_cache(maxsize=64)
def screen_card(title: str, subtitle: str) -> bytes:
    """The Kiwi on the left, the screen's title and a green subtitle on the right."""
    img, d = _ground(W, H)
    _paste_mascot(img, 200, 260, H // 2)
    x, width = 520, W - 520 - 64
    tf = _fit(d, title, 76, "ExtraBold", width)
    d.text((x, 200), title, font=tf, fill=TEXT)
    d.text((x, 300), subtitle, font=_fit(d, subtitle, 38, "SemiBold", width), fill=GREEN)
    d.text((x, H - 70), f"{brand.AI_SERVICES} · {brand.COMMUNITY}", font=_font(24, "Medium"), fill=MUTED)
    return _png(img)


def promo_card(title: str, subtitle: str, numbers: list[tuple[str, str]], lines: list[tuple[str, str]], cta: str) -> bytes:
    """1280x720: the Kiwi, the title, real numbers (if any), what's open and what's coming (each line: words, state), the button."""
    w, h = 1280, 720
    img, d = _ground(w, h)
    _paste_mascot(img, 165, 215, 270)
    x = 430
    d.text((x, 70), title, font=_fit(d, title, 72, "ExtraBold", w - x - 60), fill=TEXT)
    d.text((x, 160), subtitle, font=_font(36, "SemiBold"), fill=GREEN)
    y = 240
    if numbers:
        bx = x
        for value, label in numbers[:2]:
            vw = max(d.textlength(value, font=_font(64, "ExtraBold")), d.textlength(label, font=_font(24, "Medium")))
            box = (bx, y, bx + int(vw) + 56, y + 132)
            d.rounded_rectangle(box, radius=22, fill=PANEL, outline=EDGE, width=2)
            d.text((bx + 28, y + 12), value, font=_font(64, "ExtraBold"), fill=GREEN)
            d.text((bx + 28, y + 90), label, font=_font(24, "Medium"), fill=SOFT)
            bx = box[2] + 24
        y += 160
    else:
        y += 10
    for words, state in lines[:4]:
        d.text((x, y), "•", font=_font(30, "Bold"), fill=GREEN)
        d.text((x + 30, y), words, font=_font(30, "SemiBold"), fill=TEXT)
        if state:
            d.text((x + 40 + d.textlength(words, font=_font(30, "SemiBold")), y + 2), state, font=_font(26, "Medium"),
                   fill=GREEN if state == "open now" else MUTED)
        y += 48
    tw = d.textlength(cta, font=_font(30, "Bold"))
    d.rounded_rectangle((w - 64 - tw - 56, h - 110, w - 64, h - 46), radius=32, fill=GREEN)
    d.text((w - 64 - tw - 28, h - 98), cta, font=_font(30, "Bold"), fill="#03140c")
    d.text((64, h - 76), "Price Chat members · one account", font=_font(26, "Medium"), fill=MUTED)
    return _png(img)


@lru_cache(maxsize=4)
def badge_png(size: int = 72) -> bytes:
    """A small round badge: the canonical Kiwi (scaled down only) on the #00e58f disc, transparent outside. For pages that embed it
    as a data: image (the setup page, whose CSP allows img-src data: only)."""
    k = 4
    big = size * k
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, big - 1, big - 1], fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(Image.new("RGBA", (size, size), GREEN), (0, 0), mask)
    m = _mascot()
    w = min(m.width, int(size * 0.76))
    m = m.resize((w, max(1, int(m.height * w / m.width))), Image.LANCZOS)
    out.alpha_composite(m, ((size - m.width) // 2, (size - m.height) // 2 + size // 40))
    return _png(out)


def badge_data_uri(size: int = 72) -> str:
    import base64

    return "data:image/png;base64," + base64.b64encode(badge_png(size)).decode()
