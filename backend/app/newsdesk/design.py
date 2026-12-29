"""Price Chat News picture pieces shared by the data templates (app/newsdesk/templates, app/newsdesk/datacards): the kiwi and PRICE CHAT
NEWS tag, the kicker row with its dateline, and headline fitting. The photo layouts that used to live here (band, side, overlay, the
headline card) drew the retired classic pictures and are gone (2026-12-08).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PIL import Image, ImageDraw

from app.newsdesk import editorial_layouts as el

W, H = el.W, el.H
M = 64
PAPER, PAPER_TEXT, PAPER_MUTED, PAPER_RULE = (246, 244, 239), (17, 19, 23), (96, 99, 104), (214, 209, 199)
INK, INK_TEXT, INK_MUTED = (12, 15, 20), (244, 245, 242), (150, 158, 166)
ACCENT = {"breaking": (214, 40, 40), "markets": (20, 140, 90), "crypto": (226, 140, 20), "macro": (40, 100, 210), "geopolitics": (200, 50, 40),
          "policy": (60, 90, 200), "business": (30, 110, 190), "developing": (214, 130, 20), "news": (40, 100, 210), "energy": (200, 120, 20)}


# --- pieces ---------------------------------------------------------------------------------------------------------------


def brand_tag(img: Image.Image, xy: tuple[int, int], *, dark_bg: bool) -> None:
    """The kiwi and PRICE CHAT NEWS, small."""
    d = ImageDraw.Draw(img)
    x, y = xy
    disc = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    ImageDraw.Draw(disc).ellipse((0, 0, 39, 39), fill=(236, 244, 226, 255) if dark_bg else (20, 22, 26, 255))
    k = el.kiwi().resize((32, 32), Image.Resampling.LANCZOS)
    if not dark_bg:
        k = Image.merge("RGBA", (*[Image.eval(k.getchannel(c), lambda v: 255 - v) for c in "RGB"], k.getchannel("A")))
    disc.alpha_composite(k, (4, 4))
    img.paste(disc, (x, y), disc)
    el.tracked(d, (x + 50, y + 9), "PRICE CHAT NEWS", el.sans(20, "ExtraBold"), (246, 246, 244) if dark_bg else PAPER_TEXT, 2.4)


def kicker_row(d: ImageDraw.ImageDraw, xy: tuple[int, int], kicker: str, accent: tuple[int, int, int], when: datetime | None, muted: tuple[int, int, int],
               right: int) -> None:
    x, y = xy
    d.rectangle((x, y + 2, x + 6, y + 24), fill=accent)
    end = el.tracked(d, (x + 18, y), kicker.upper(), el.sans(21, "Bold"), accent, 2.0)
    if when is not None:
        t = el.dateline(when)
        f = el.sans(19, "Medium")
        tx = right - el.tracked_len(t, f, 1.1)
        if tx > end + 30:
            el.tracked(d, (tx, y + 2), t, f, muted, 1.1)


def headline_lines(text: str, width: int, sizes: tuple[int, ...], max_lines: int) -> tuple[Any, list[str]]:
    font, lines = el.fit(text, width, sizes, max_lines)
    for narrower in (0.94, 0.88, 0.82):  # no lone last word
        if len(lines) < 2 or len(lines[-1].split()) > 1:
            break
        again = el.wrap(text, font, int(width * narrower))
        if len(again) == len(lines):
            lines = again
    return font, lines


__all__ = ["brand_tag", "headline_lines", "kicker_row"]
