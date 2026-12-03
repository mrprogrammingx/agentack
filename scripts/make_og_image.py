"""Draw the large brand images from the logo originals in app/ui/brand/originals/:

- icons/og-image.png (1200 x 630): the social preview card. The full logo, the line
  "Build a website by describing it" and agentack.app on the page background with a soft
  teal glow.
- icons/apple-touch-icon.png and icons/agentack-apple-touch-icon.png (180 x 180): the full
  mark (circuit traces and all) on navy, for phone home screens. The small favicons use
  the simplified SVG instead (scripts/make_favicons.py).

Needs Pillow, which the app itself does not; run it with:

    uv run --with pillow python scripts/make_og_image.py

The text font is Helvetica Neue from macOS; elsewhere set OG_FONT to a .ttf/.ttc path.
"""

from __future__ import annotations

import os
import pathlib

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent.parent
ORIGINALS = ROOT / "app" / "ui" / "brand" / "originals"
OUT = ROOT / "app" / "ui" / "icons"

NAVY = (27, 47, 78)
TEAL = (31, 162, 166)
MUTED = (74, 90, 112)
PAGE = (244, 248, 248)
DARK = (11, 26, 46)
FONT = os.environ.get("OG_FONT", "/System/Library/Fonts/HelveticaNeue.ttc")


def mask(im: Image.Image, thresh: int = 18) -> Image.Image:
    """A soft mask of everything that differs from the image's corner (background) colour."""
    rgb = im.convert("RGB")
    diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, rgb.getpixel((5, 5)))).convert("L")
    return diff.point(lambda v: 0 if v <= thresh else min(255, (v - thresh) * 8)).filter(ImageFilter.GaussianBlur(0.6))


def trim(im: Image.Image, pad: float) -> Image.Image:
    rgb = im.convert("RGB")
    x0, y0, x1, y1 = mask(rgb, 40).getbbox()
    p = int((x1 - x0) * pad)
    return rgb.crop((max(x0 - p, 0), max(y0 - p, 0), min(x1 + p, rgb.width), min(y1 + p, rgb.height)))


def og_image() -> None:
    w, h = 1200, 630
    card = Image.new("RGB", (w, h), PAGE)
    glow = Image.new("L", (w, h), 0)
    ImageDraw.Draw(glow).ellipse((w * 0.2, h * 0.05, w * 0.8, h * 0.75), fill=255)
    glow = glow.filter(ImageFilter.GaussianBlur(120)).point(lambda v: int(v * 0.16))
    card = Image.composite(Image.new("RGB", (w, h), TEAL), card, glow)
    logo = trim(Image.open(ORIGINALS / "agentack-logo-light.webp"), 0.02)
    lw = 860
    logo = logo.resize((lw, round(lw * logo.height / logo.width)), Image.LANCZOS)
    top = 120
    card.paste(logo, ((w - lw) // 2, top), mask(logo, 14))
    draw = ImageDraw.Draw(card)
    bold, regular = ImageFont.truetype(FONT, 52, index=1), ImageFont.truetype(FONT, 30, index=0)
    line, address = "Build a website by describing it", "agentack.app"
    y = top + logo.height + 40
    draw.text(((w - draw.textlength(line, font=bold)) / 2, y), line, font=bold, fill=NAVY)
    draw.text(((w - draw.textlength(address, font=regular)) / 2, y + 74), address, font=regular, fill=MUTED)
    card.save(OUT / "og-image.png", optimize=True)


def touch_icon() -> None:
    mark = Image.open(ORIGINALS / "agentack-mark-dark.jpg").convert("RGB")
    x0, y0, x1, y1 = mask(mark, 40).getbbox()
    side = int(max(x1 - x0, y1 - y0) / 0.78)
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    square = Image.new("RGB", (side, side), DARK)
    flat = Image.new("RGB", mark.size, DARK)
    flat.paste(mark, (0, 0), mask(mark))
    square.paste(flat, (side // 2 - cx, side // 2 - cy))
    icon = square.resize((180, 180), Image.LANCZOS)
    for name in ("apple-touch-icon.png", "agentack-apple-touch-icon.png"):
        icon.save(OUT / name, optimize=True)


if __name__ == "__main__":
    og_image()
    touch_icon()
    for name in ("og-image.png", "apple-touch-icon.png", "agentack-apple-touch-icon.png"):
        print(f"{name}: {(OUT / name).stat().st_size} bytes")
