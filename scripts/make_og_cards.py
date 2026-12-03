"""Draw each shared page's own share card (1200 x 630 PNG) into app/ui/media/og/, from the
fixed text in app/ui/og.py (OG_CARDS): the AgenTack logo, the page's title and one short
line, in the brand colours on the page background with a soft teal glow, like the shared
card (scripts/make_og_image.py, whose logo helpers this reuses).

No network and no fonts fetched: the text font is the same as make_og_image.py's
(Helvetica Neue from macOS, or OG_FONT=<.ttf/.ttc path> elsewhere). Each file is reduced to
a 64-colour palette so it stays well under 150 KB. Needs Pillow, which the app does not:

    uv run --with pillow python scripts/make_og_cards.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from make_og_image import FONT, MUTED, NAVY, ORIGINALS, PAGE, TEAL, mask, trim  # noqa: E402

from app.ui.og import OG_CARDS, OG_DIR  # noqa: E402

W, H = 1200, 630
MAX_BYTES = 150 * 1024


def _fit(draw: ImageDraw.ImageDraw, text: str, size: int, index: int, width: int) -> ImageFont.FreeTypeFont:
    """The font at size, shrunk until text fits width (a long title never runs off)."""
    while True:
        font = ImageFont.truetype(FONT, size, index=index)
        if draw.textlength(text, font=font) <= width or size <= 24:
            return font
        size -= 2


def card(title: str, line: str, logo: Image.Image) -> Image.Image:
    im = Image.new("RGB", (W, H), PAGE)
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((W * 0.15, H * 0.0, W * 0.85, H * 0.8), fill=255)
    glow = glow.filter(ImageFilter.GaussianBlur(120)).point(lambda v: int(v * 0.16))
    im = Image.composite(Image.new("RGB", (W, H), TEAL), im, glow)
    lw = 520
    small = logo.resize((lw, round(lw * logo.height / logo.width)), Image.LANCZOS)
    top = 90
    im.paste(small, ((W - lw) // 2, top), mask(small, 14))
    draw = ImageDraw.Draw(im)
    bold = _fit(draw, title, 64, 1, W - 160)
    regular = _fit(draw, line, 36, 0, W - 200)
    y = top + small.height + 70
    draw.text(((W - draw.textlength(title, font=bold)) / 2, y), title, font=bold, fill=NAVY)
    draw.text(((W - draw.textlength(line, font=regular)) / 2, y + 92), line, font=regular, fill=MUTED)
    # A teal rule along the foot, the brand's accent.
    draw.rectangle((0, H - 12, W, H), fill=TEAL)
    return im


def main() -> None:
    OG_DIR.mkdir(parents=True, exist_ok=True)
    logo = trim(Image.open(ORIGINALS / "agentack-logo-original.jpg"), 0.02)
    for _key, name, title, line in OG_CARDS:
        out = OG_DIR / f"{name}.png"
        card(title, line, logo).quantize(colors=64, method=Image.Quantize.MEDIANCUT).save(out, optimize=True)
        size = out.stat().st_size
        print(f"{out.relative_to(ROOT)}  {size // 1024} KB")
        if size > MAX_BYTES:
            raise SystemExit(f"{out.name} is {size} bytes, over {MAX_BYTES}")


if __name__ == "__main__":
    main()
