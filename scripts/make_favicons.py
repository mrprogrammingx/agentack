"""Rasterize the favicon (app.ui._FAVICON_SVG) into PNG and ICO files, standard library only.

The mark is simple enough to draw directly: a rounded square and a round-capped chevron
stroke, anti-aliased by supersampling. Run after changing the mark:

    uv run python scripts/make_favicons.py
"""

from __future__ import annotations

import math
import pathlib
import struct
import zlib

OUT = pathlib.Path(__file__).resolve().parent.parent / "app" / "ui" / "icons"
BG = (0xC2, 0x41, 0x0C)
FG = (0xFB, 0xF6, 0xEC)
# In the SVG's 32 x 32 viewBox.
RADIUS = 8.0
CHEVRON = ((12.5, 9.0), (19.5, 16.0), (12.5, 23.0))
HALF_STROKE = 1.6
SAMPLES = 4


def _in_rounded_square(x: float, y: float) -> bool:
    cx = min(max(x, RADIUS), 32 - RADIUS)
    cy = min(max(y, RADIUS), 32 - RADIUS)
    return 0 <= x <= 32 and 0 <= y <= 32 and (x - cx) ** 2 + (y - cy) ** 2 <= RADIUS**2


def _seg_dist(x: float, y: float, a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


def _on_chevron(x: float, y: float) -> bool:
    # Round caps and a round join: the stroke is every point within HALF_STROKE of the path.
    return min(_seg_dist(x, y, CHEVRON[i], CHEVRON[i + 1]) for i in range(2)) <= HALF_STROKE


def render(size: int) -> bytes:
    """RGBA rows, each prefixed with PNG filter byte 0."""
    rows = bytearray()
    n = SAMPLES * SAMPLES
    for py in range(size):
        rows.append(0)
        for px in range(size):
            bg = fg = 0
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    x = (px + (sx + 0.5) / SAMPLES) * 32 / size
                    y = (py + (sy + 0.5) / SAMPLES) * 32 / size
                    if _in_rounded_square(x, y):
                        if _on_chevron(x, y):
                            fg += 1
                        else:
                            bg += 1
            covered = bg + fg
            if covered == 0:
                rows += b"\0\0\0\0"
                continue
            rows += bytes(round((BG[c] * bg + FG[c] * fg) / covered) for c in range(3))
            rows.append(round(255 * covered / n))
    return bytes(rows)


def png(size: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(render(size), 9))
        + chunk(b"IEND", b"")
    )


def ico(sizes: tuple[int, ...]) -> bytes:
    """An ICO whose entries are PNGs (supported by every current browser)."""
    images = [png(s) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for s, data in zip(sizes, images, strict=True):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return header + entries + b"".join(images)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / "favicon.png").write_bytes(png(96))
    (OUT / "apple-touch-icon.png").write_bytes(png(180))
    (OUT / "favicon.ico").write_bytes(ico((16, 32, 48)))


if __name__ == "__main__":
    main()
