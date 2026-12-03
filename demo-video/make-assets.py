"""Make demo-video/assets/logo-hd.png from the brand original.

app/ui/brand/agentack-logo.png is only 505 px wide, too small for a 1920 px video, so this
takes app/ui/brand/originals/agentack-logo-original.jpg (2000 px, on a near-white ground),
crops it to the logo and turns the ground transparent: each pixel's alpha is how far it is
from the ground colour, and its colour is un-mixed from the ground so edges stay clean.
Standard library and ffmpeg only.

    python3 demo-video/make-assets.py
"""

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "app" / "ui" / "brand" / "originals" / "agentack-logo-original.jpg"
OUT = HERE / "assets" / "logo-hd.png"
# The logo's box in the 2000x1116 original, with a little room around it.
X, Y, W, H = 240, 360, 1640, 470


def main() -> None:
    raw = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", str(SRC), "-vf", f"crop={W}:{H}:{X}:{Y}",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True,
    ).stdout
    if len(raw) != W * H * 3:
        sys.exit(f"unexpected size {len(raw)}")
    # The ground: the median of the top row.
    top = sorted(raw[i : i + 3] for i in range(0, W * 3, 3))
    bg = top[len(top) // 2]
    out = bytearray(W * H * 4)
    cols = [0] * W
    for p in range(W * H):
        r, g, b = raw[3 * p], raw[3 * p + 1], raw[3 * p + 2]
        # Distance from the ground in the darkest direction; the logo is all darker.
        d = max(bg[0] - r, bg[1] - g, bg[2] - b, 0)
        a = min(1.0, max(0.0, (d - 6) / 70))
        if a > 0:
            cr = min(255, max(0, round((r - bg[0] * (1 - a)) / a)))
            cg = min(255, max(0, round((g - bg[1] * (1 - a)) / a)))
            cb = min(255, max(0, round((b - bg[2] * (1 - a)) / a)))
        else:
            cr = cg = cb = 0
        out[4 * p : 4 * p + 4] = bytes((cr, cg, cb, round(a * 255)))
        if a > 0.5:
            cols[p % W] += 1
    OUT.parent.mkdir(exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}",
         "-i", "-", "-compression_level", "9", str(OUT)],
        input=bytes(out), check=True,
    )
    # Print the empty column runs, to place the letter cuts in scene.js.
    gaps, start = [], None
    for x, n in enumerate(cols + [1]):
        if n == 0 and start is None:
            start = x
        elif n and start is not None:
            if x - start >= 4:
                gaps.append((start, x))
            start = None
    print(f"wrote {OUT.relative_to(HERE.parent)} ({W}x{H}), ground {tuple(bg)}")
    print("empty columns:", gaps)


if __name__ == "__main__":
    main()
