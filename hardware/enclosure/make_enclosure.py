#!/usr/bin/env python3
"""Dimensioned drawing and a simple STL of the pendant frame.

The STL is the outside shape: an aluminium front with a window, a bail,
and a slot so the metal is not a closed loop, plus a plastic back plate.
Machine from the drawing in preview/enclosure.png and hardware/README.md.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
PREV = ROOT / "preview"
OUT = Path(__file__).resolve().parent

# Millimetres.
OUTER_W, OUTER_H = 40.0, 46.0
CORNER = 5.0
WALL = 2.2
WIN = 27.6
# Window centre follows the glass centre. Board is centred in the frame
# with a 2 mm margin, glass is centred on the 36 mm board.
WIN_CX = 20.0
WIN_CY = 2.0 + 18.66
SLOT = 1.8
BAIL_W, BAIL_H, BAIL_HOLE = 8.0, 7.0, 3.2
FRAME_T = 2.6
BACK_T = 0.9


def rrect(x0, y0, x1, y1, r, n=10):
    pts = []
    arcs = [
        (x1 - r, y1 - r, 0, math.pi / 2),
        (x0 + r, y1 - r, math.pi / 2, math.pi),
        (x0 + r, y0 + r, math.pi, 3 * math.pi / 2),
        (x1 - r, y0 + r, 3 * math.pi / 2, 2 * math.pi),
    ]
    for cx, cy, a0, a1 in arcs:
        for i in range(n + 1):
            a = a0 + (a1 - a0) * i / n
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def box(x0, y0, z0, x1, y1, z1):
    v = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    faces = [
        (0, 1, 2, 3), (4, 7, 6, 5),
        (0, 4, 5, 1), (1, 5, 6, 2),
        (2, 6, 7, 3), (3, 7, 4, 0),
    ]
    tris = []
    for a, b, c, d in faces:
        tris.append((v[a], v[b], v[c]))
        tris.append((v[a], v[c], v[d]))
    return tris


def write_stl(path: Path, tris):
    buf = bytearray(b"pendant" + b"\0" * 73)
    buf += struct.pack("<I", len(tris))
    for a, b, c in tris:
        buf += struct.pack("<12fH", 0, 0, 0, *a, *b, *c, 0)
    path.write_bytes(buf)


def frame_mesh():
    t = FRAME_T
    # Outer ring as four bars. The bottom bar is split by the slot.
    x0, y0, x1, y1 = 0.0, 0.0, OUTER_W, OUTER_H
    tris = []
    tris += box(x0, y0 + WALL, 0, x0 + WALL, y1, t)          # left
    tris += box(x1 - WALL, y0 + WALL, 0, x1, y1, t)          # right
    tris += box(x0, y1 - WALL, 0, x1, y1, t)                 # top
    mid = OUTER_W / 2
    tris += box(x0, y0, 0, mid - SLOT / 2, y0 + WALL, t)     # bottom left
    tris += box(mid + SLOT / 2, y0, 0, x1, y0 + WALL, t)     # bottom right
    # Bail: two cheeks and a top bar, leaving a 3.2 mm hole.
    bx0 = mid - BAIL_W / 2
    bx1 = mid + BAIL_W / 2
    cheek = (BAIL_W - BAIL_HOLE) / 2
    tris += box(bx0, y1, 0, bx0 + cheek, y1 + BAIL_H, t)
    tris += box(bx1 - cheek, y1, 0, bx1, y1 + BAIL_H, t)
    tris += box(bx0, y1 + BAIL_H - cheek, 0, bx1, y1 + BAIL_H, t)
    return tris


def back_mesh():
    return box(0, 0, 0, OUTER_W, OUTER_H, BACK_T)


def draw():
    scale = 14
    margin = 70
    w = int((OUTER_W + 8) * scale) + margin * 2
    h = int((OUTER_H + BAIL_H + 16) * scale) + margin
    im = Image.new("RGB", (w, h), (245, 242, 234))
    dr = ImageDraw.Draw(im)

    def X(x):
        return margin + x * scale

    def Y(y):
        return margin + (OUTER_H + BAIL_H - y) * scale

    outline = rrect(0, 0, OUTER_W, OUTER_H, CORNER, 8)
    dr.polygon([(X(x), Y(y)) for x, y in outline], outline=(20, 20, 20), width=2)
    # Window
    wx0, wy0 = WIN_CX - WIN / 2, WIN_CY - WIN / 2
    dr.rectangle((X(wx0), Y(wy0 + WIN), X(wx0 + WIN), Y(wy0)), outline=(20, 20, 20), width=2)
    # Slot
    mid = OUTER_W / 2
    dr.line((X(mid), Y(0), X(mid), Y(WALL + 1.2)), fill=(180, 40, 40), width=3)
    # Bail
    bx0 = mid - BAIL_W / 2
    dr.rectangle((X(bx0), Y(OUTER_H + BAIL_H), X(bx0 + BAIL_W), Y(OUTER_H)), outline=(20, 20, 20), width=2)
    dr.ellipse(
        (X(mid - BAIL_HOLE / 2), Y(OUTER_H + BAIL_H - 1.6),
         X(mid + BAIL_HOLE / 2), Y(OUTER_H + 1.6)),
        outline=(20, 20, 20),
    )
    dr.text((margin, 16), "Front frame, looking at the glass. Slot in red, at the bottom.", fill=(20, 20, 20))
    dr.text((margin, 36), f"Outer {OUTER_W:.0f} x {OUTER_H:.0f} mm, window {WIN:.1f} mm, bail hole {BAIL_HOLE:.1f} mm", fill=(20, 20, 20))
    dr.text((margin, h - 64), "Stack: 0.70 lip + 1.05 glass + 0.30 fold + 0.80 PCB + 1.90 parts + 0.90 back = 5.65 mm", fill=(20, 20, 20))
    dr.text((margin, h - 42), "Aluminium front, plastic back. The slot opens the outer wall and the window lip.", fill=(20, 20, 20))
    dr.text((margin, h - 22), "Two M1.4 screws from the back into the side walls.", fill=(20, 20, 20))
    PREV.mkdir(parents=True, exist_ok=True)
    im.save(PREV / "enclosure.png")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    write_stl(OUT / "frame.stl", frame_mesh())
    write_stl(OUT / "back.stl", back_mesh())
    draw()
    print("frame", len(frame_mesh()), "back", len(back_mesh()))


if __name__ == "__main__":
    main()
