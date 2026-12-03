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
    logo = trim(Image.open(ORIGINALS / "agentack-logo-original.jpg"), 0.02)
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


NOISE = 0.12  # opacity below this is the original's background noise, not the logo


def header_logo(height: int = 144) -> None:
    """brand/agentack-logo.png: the full logo with a transparent background, for the page
    header (shown 36 px tall, so 144 px is sharp on 4x screens). Each pixel is "un-blended"
    from the original's light background: the smallest opacity that explains its colour
    over that background, so edges and the soft glows stay smooth on any light page."""
    logo = trim(Image.open(ORIGINALS / "agentack-logo-original.jpg"), 0.01)
    logo = logo.resize((round(height * logo.width / logo.height), height), Image.LANCZOS)
    # The background drifts slightly left to right: take it from the top row of each column.
    bg_row = [logo.getpixel((x, 0)) for x in range(logo.width)]
    out = Image.new("RGBA", logo.size)
    pixels = []
    raw = logo.tobytes()
    for i in range(logo.width * logo.height):
        p = raw[i * 3 : i * 3 + 3]
        bg = bg_row[i % logo.width]
        a = 0.0
        for c in range(3):
            if p[c] < bg[c]:
                a = max(a, (bg[c] - p[c]) / bg[c])
            elif p[c] > bg[c] and bg[c] < 255:
                a = max(a, (p[c] - bg[c]) / (255 - bg[c]))
        # The original's background carries faint gradient, haze and compression noise: drop
        # it, and ramp what is left back up to full strength. The logo is navy, teal and
        # cyan, so a pale pixel with almost no colour is haze even when a little darker.
        neutral = max(p) - min(p) < 24
        if a < NOISE or (neutral and a < 3 * NOISE):
            pixels.append((0, 0, 0, 0))
            continue
        a = min(a, 1.0)
        rgb = tuple(max(0, min(255, round((p[c] - (1 - a) * bg[c]) / a))) for c in range(3))
        pixels.append((*rgb, round(min((a - NOISE) / (1 - NOISE), 1.0) * 255)))
    out.putdata(pixels)
    out.save(ROOT / "app" / "ui" / "brand" / "agentack-logo.png", optimize=True)
    print(f"agentack-logo.png: {out.width}x{out.height}")
    dark_logo(out)


def dark_logo(light: Image.Image) -> None:
    """brand/agentack-logo-dark.png: the same logo for dark backgrounds. The navy parts
    ("Agen", the A, the T's left half) turn near-white and the teal parts a brighter teal,
    so both read on navy. How far green sits above red tells them apart (navy: about 20,
    teal: about 130), and pixels in between blend. Pale, colourless pixels are the light
    original's haze, invisible on white but specks on navy, so they are dropped."""
    white = (244, 248, 248)
    teal = (44, 195, 199)
    pixels = []
    raw = light.tobytes()
    for i in range(light.width * light.height):
        r, g, b, a = raw[i * 4 : i * 4 + 4]
        if a == 0 or (min(r, g, b) > 150 and max(r, g, b) - min(r, g, b) < 40):
            pixels.append((0, 0, 0, 0))
            continue
        t = max(0.0, min(1.0, (g - r - 40) / 70))  # 0 navy .. 1 teal
        # Bright cyan details (the circuit dots and glows) keep their own colour.
        own = 1.0 if g > 200 and b > 200 else 0.0
        base = tuple(round(w * (1 - t) + c * t) for w, c in zip(white, teal))
        rgb = tuple(round(x * (1 - own) + y * own) for x, y in zip(base, (r, g, b)))
        pixels.append((*rgb, a))
    out = Image.new("RGBA", light.size)
    out.putdata(pixels)
    out.save(ROOT / "app" / "ui" / "brand" / "agentack-logo-dark.png", optimize=True)
    print(f"agentack-logo-dark.png: {out.width}x{out.height}")


if __name__ == "__main__":
    og_image()
    touch_icon()
    header_logo()
    for name in ("og-image.png", "apple-touch-icon.png", "agentack-apple-touch-icon.png"):
        print(f"{name}: {(OUT / name).stat().st_size} bytes")
