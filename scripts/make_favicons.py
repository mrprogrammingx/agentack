"""Rasterize the AgenTack favicon (app/ui/brand/agentack-favicon.svg) into the small PNG and
ICO files in app/ui/icons/. Needs `rsvg-convert` (librsvg; `brew install librsvg`); the
ICO is packed with the standard library (each size stored as PNG, which every browser
reads). Run after changing the SVG:

    uv run python scripts/make_favicons.py

The SVG is the simplified mark (no circuit traces), so it stays sharp at 16-48 px. The
larger home-screen icons come from the full mark instead: scripts/make_og_image.py.
"""

from __future__ import annotations

import pathlib
import struct
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SVG = ROOT / "app" / "ui" / "brand" / "agentack-favicon.svg"
OUT = ROOT / "app" / "ui" / "icons"


def png(size: int) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        target = pathlib.Path(tmp) / "icon.png"
        subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size), str(SVG), "-o", str(target)], check=True)
        return target.read_bytes()


def ico(sizes: tuple[int, ...]) -> bytes:
    images = [png(s) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for size, data in zip(sizes, images):
        # Width/height 0 means 256; every size here is smaller.
        entries += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return header + entries + b"".join(images)


def main() -> None:
    (OUT / "favicon.png").write_bytes(png(96))
    (OUT / "favicon.ico").write_bytes(ico((16, 32, 48)))
    (OUT / "agentack-icon-192.png").write_bytes(png(192))
    for name in ("favicon.png", "favicon.ico", "agentack-icon-192.png"):
        print(f"{name}: {(OUT / name).stat().st_size} bytes")


if __name__ == "__main__":
    main()
