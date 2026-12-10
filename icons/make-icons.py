#!/usr/bin/env python3
"""make-icons.py -- draw the fabspec plugin icons (original artwork, no dependencies)

Rasterises two simple glyphs with 4x4 supersampling and writes them as PNGs next to
this script: a set of sliders (the FabSpec toolbar button) at 24 and 48 px for
KiCad's light and dark themes, plus a 64 px icon for the package manager
(icon-64.png, drawn from the box glyph). Needs only the Python standard library.
Development tool: not shipped in the PCM zip.

Usage:
  make-icons.py [OUTDIR]
  make-icons.py -h | --help

Outputs:
  OUTDIR (default: this script's folder) gets spec-{light,dark}-{24,48}.png
  and icon-64.png, overwritten.
"""
import math
import struct
import sys
import zlib
from pathlib import Path

SS = 4  # samples per pixel side

THEMES = {  # (stroke, accent), light theme icons are dark on a transparent background
    "light": ((0x2B, 0x3A, 0x4A), (0x1F, 0x77, 0xB4)),
    "dark": ((0xE6, 0xED, 0xF3), (0x58, 0xA6, 0xFF)),
}


def capsule(x1, y1, x2, y2, r):
    def inside(x, y):
        dx, dy = x2 - x1, y2 - y1
        t = 0 if dx == dy == 0 else max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        return math.hypot(x - (x1 + t * dx), y - (y1 + t * dy)) <= r
    return inside


def disc(cx, cy, r):
    return lambda x, y: math.hypot(x - cx, y - cy) <= r


def rounded_rect(x1, y1, x2, y2, r):
    def inside(x, y):
        cx, cy = min(max(x, x1 + r), x2 - r), min(max(y, y1 + r), y2 - r)
        return x1 <= x <= x2 and y1 <= y <= y2 and math.hypot(x - cx, y - cy) <= r
    return inside


def glyph_spec(stroke, accent):
    """Three horizontal sliders with knobs at different positions (units: 0..1)."""
    shapes = []
    for y, k in ((0.25, 0.68), (0.5, 0.32), (0.75, 0.6)):
        shapes.append((capsule(0.14, y, 0.86, y, 0.045), stroke))
        shapes.append((disc(k, y, 0.115), accent))
    return shapes


def glyph_package(stroke, accent):
    """A box seen from the front: body, lid, and a tape band down the middle."""
    return [
        (rounded_rect(0.16, 0.36, 0.84, 0.86, 0.04), stroke),
        (rounded_rect(0.24, 0.43, 0.76, 0.79, 0.02), (0, 0, 0, 0)),  # hollow it out
        (rounded_rect(0.1, 0.18, 0.9, 0.36, 0.04), accent),
        (rounded_rect(0.44, 0.18, 0.56, 0.79, 0.0), accent),
    ]


def render(size, shapes, background=None):
    """RGBA bytes; shapes are (inside(x, y), colour) in 0..1 units, drawn in order."""
    n = size * SS
    rows = []
    for py in range(size):
        row = bytearray([0])  # PNG filter type 0
        for px in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(SS):
                for sx in range(SS):
                    x, y = (px * SS + sx + 0.5) / n, (py * SS + sy + 0.5) / n
                    c = background(x, y) if background else None
                    for inside, col in shapes:
                        if inside(x, y):
                            c = col if len(col) == 4 else (*col, 255)
                    if c:
                        a = c[3] / 255
                        acc[0] += c[0] * a; acc[1] += c[1] * a; acc[2] += c[2] * a; acc[3] += a
            a = acc[3] / (SS * SS)
            if acc[3]:
                row += bytes([round(acc[0] / acc[3]), round(acc[1] / acc[3]), round(acc[2] / acc[3]),
                              round(a * 255)])
            else:
                row += bytes(4)
        rows.append(bytes(row))
    return rows


def write_png(path, size, rows):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))
    Path(path).write_bytes(png)


def main(outdir):
    out = Path(outdir)
    for theme, (stroke, accent) in THEMES.items():
        for size in (24, 48):
            write_png(out / f"spec-{theme}-{size}.png", size, render(size, glyph_spec(stroke, accent)))
    # package-manager icon: white box on a rounded accent square
    bg = rounded_rect(0.02, 0.02, 0.98, 0.98, 0.16)
    shapes = [(bg, (0x1F, 0x77, 0xB4))]
    shapes += [(s, (255, 255, 255)) for s, _ in glyph_package((0, 0, 0), (0, 0, 0))[:1]]   # the body only;
    # the hollow, lid and band follow in the accent square's colours
    shapes += [(rounded_rect(0.24, 0.43, 0.76, 0.79, 0.02), (0x1F, 0x77, 0xB4)),
               (rounded_rect(0.1, 0.18, 0.9, 0.36, 0.04), (255, 255, 255)),
               (rounded_rect(0.44, 0.18, 0.56, 0.79, 0.0), (255, 255, 255))]
    write_png(out / "icon-64.png", 64, render(64, shapes))


if __name__ == "__main__":
    if sys.argv[1:2] in (["-h"], ["--help"]):
        print(__doc__)
        sys.exit(0)
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent)
