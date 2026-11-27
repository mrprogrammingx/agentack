"""Draw the 1200 x 630 social preview card (og:image) from the brand mark, standard library only.

A warm paper background with the AgentPages mark (the favicon's rounded square and chevron)
in the middle, anti-aliased the same way as scripts/make_favicons.py. Run after changing
the mark:

    uv run python scripts/make_og_image.py
"""

from __future__ import annotations

import pathlib
import struct
import sys
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from make_favicons import BG, FG, SAMPLES, _in_rounded_square, _on_chevron  # noqa: E402

OUT = pathlib.Path(__file__).resolve().parent.parent / "app" / "ui" / "icons" / "og-image.png"
WIDTH, HEIGHT = 1200, 630
PAPER = (0xFB, 0xF6, 0xEC)
MARK = 300  # the mark's side in pixels
LEFT, TOP = (WIDTH - MARK) // 2, (HEIGHT - MARK) // 2


def _mark_pixel(px: int, py: int) -> bytes:
    """One RGB pixel inside the mark's box, blended over the paper."""
    bg = fg = 0
    n = SAMPLES * SAMPLES
    for sy in range(SAMPLES):
        for sx in range(SAMPLES):
            x = (px + (sx + 0.5) / SAMPLES) * 32 / MARK
            y = (py + (sy + 0.5) / SAMPLES) * 32 / MARK
            if _in_rounded_square(x, y):
                if _on_chevron(x, y):
                    fg += 1
                else:
                    bg += 1
    paper = n - bg - fg
    return bytes(round((BG[c] * bg + FG[c] * fg + PAPER[c] * paper) / n) for c in range(3))


def render() -> bytes:
    """RGB rows, each prefixed with PNG filter byte 0."""
    blank = bytes(PAPER) * WIDTH
    rows = bytearray()
    for y in range(HEIGHT):
        rows.append(0)
        if not TOP <= y < TOP + MARK:
            rows += blank
            continue
        row = bytearray(blank)
        for x in range(MARK):
            row[(LEFT + x) * 3 : (LEFT + x) * 3 + 3] = _mark_pixel(x, y - TOP)
        rows += row
    return bytes(rows)


def png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(render(), 9)) + chunk(b"IEND", b"")


if __name__ == "__main__":
    OUT.write_bytes(png())
    print(f"wrote {OUT.name} ({WIDTH} x {HEIGHT})")
