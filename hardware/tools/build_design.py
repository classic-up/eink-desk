#!/usr/bin/env python3
"""Generate the pendant PCB, schematic, and placement preview.

Coordinates of parts are in the assembler view (looking at the back, where the
components sit). KiCad stores the board looking at the front, so X is mirrored
at export. The coil and the FPC pads are on the front.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "pendant154"
PREV = ROOT / "preview"

BOARD_W = 36.0
BOARD_H = 42.0
CORNER_R = 1.2

# Coil centerline, front-view millimetres. Bottom is lifted so the FPC fanout
# sits below the winding.
COIL_L, COIL_B, COIL_R, COIL_T = 0.95, 5.30, 35.05, 41.05
COIL_TURNS = 9
COIL_PITCH = 0.40
COIL_W = 0.25

GRID = 0.10
CLR = 0.16


def uid() -> str:
    return str(uuid.uuid4())


def rrect(x0, y0, x1, y1, r, n=8):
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


def spiral(l, b, r, t, turns, pitch):
    pts = [(l, b)]
    left, bot, right, top = l, b, r, t
    x, y = l, b
    direction = 0
    for _ in range(int(turns * 4)):
        if right - left < pitch * 0.6 or top - bot < pitch * 0.6:
            break
        if direction == 0:
            x = right
            pts.append((x, y))
            bot += pitch
        elif direction == 1:
            y = top
            pts.append((x, y))
            right -= pitch
        elif direction == 2:
            x = left
            pts.append((x, y))
            top -= pitch
        else:
            y = bot
            pts.append((x, y))
            left += pitch
        direction = (direction + 1) % 4
    return pts


class Pad:
    def __init__(self, ref, num, x, y, w, h, layer, net, shape="rect"):
        self.ref = ref
        self.num = str(num)
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.layer = layer  # "F" or "B"
        self.net = net
        self.shape = shape


class Design:
    def __init__(self):
        self.pads: list[Pad] = []
        self.parts = []  # (ref, value, back_x, back_y, w, h, dnp, note)
        self.traces = []  # (x1,y1,x2,y2,width,layer,net) front-view
        self.vias = []  # (x,y,net) front-view
        self.silk = []  # (x,y,text,layer,size) front-view
        self.notes = []

    def add_part_back(self, ref, value, bx, by, bw, bh, pads, dnp=False, note=""):
        """pads: list of (num, local_x, local_y, w, h, net) in package view."""
        self.parts.append((ref, value, bx, by, bw, bh, dnp, note))
        for num, lx, ly, w, h, net in pads:
            back_x = bx + lx
            back_y = by + ly
            front_x = BOARD_W - back_x
            front_y = back_y
            self.pads.append(Pad(ref, num, front_x, front_y, w, h, "B", net))

    def add_pad_front(self, ref, num, fx, fy, w, h, net, shape="rect"):
        self.pads.append(Pad(ref, num, fx, fy, w, h, "F", net, shape))


def sot23(nets):
    # pin1 left, pin2 right, pin3 up. nets is (gnd/gate/etc for 1, 2, 3)
    return [
        (1, -0.95, -1.05, 0.60, 0.70, nets[0]),
        (2, 0.95, -1.05, 0.60, 0.70, nets[1]),
        (3, 0.00, 1.05, 0.60, 0.70, nets[2]),
    ]


def sod(nets):
    # pin1 cathode (band, left), pin2 anode
    return [
        (1, -1.55, 0.0, 0.90, 1.10, nets[0]),
        (2, 1.55, 0.0, 0.90, 1.10, nets[1]),
    ]


def chip2(nets, span, pw, ph):
    return [
        (1, -span, 0.0, pw, ph, nets[0]),
        (2, span, 0.0, pw, ph, nets[1]),
    ]


def so8(nets):
    """nets[1..8]."""
    pads = []
    ys = [1.905, 0.635, -0.635, -1.905]
    for i, y in enumerate(ys):
        pads.append((i + 1, -2.70, y, 1.45, 0.55, nets[i + 1]))
        pads.append((8 - i, 2.70, y, 1.45, 0.55, nets[8 - i]))
    return pads


def qfn28(pin_nets):
    """pin_nets: dict pin->net. Package view, pin 1 at top of the left side."""
    pads = []
    pitch = 0.40
    inset = 2.20
    pw, ph = 0.22, 0.75
    for i in range(7):
        y = 1.20 - i * pitch
        pads.append((i + 1, -inset, y, ph, pw, pin_nets[i + 1]))
    for i in range(7):
        x = -1.20 + i * pitch
        pads.append((8 + i, x, -inset, pw, ph, pin_nets[8 + i]))
    for i in range(7):
        y = -1.20 + i * pitch
        pads.append((15 + i, inset, y, ph, pw, pin_nets[15 + i]))
    for i in range(7):
        x = 1.20 - i * pitch
        pads.append((22 + i, x, inset, pw, ph, pin_nets[22 + i]))
    return pads


def build():
    d = Design()
    p3 = "+3V0"
    gnd = "GND"
    rect = "VRECT"

    # --- STM32L031G6U6, assembler view ---
    mcu = {
        1: p3, 2: "PC14", 3: "PC15", 4: "NRST", 5: p3,
        6: "RST", 7: "DC", 8: "BUSY", 9: "VSENSE", 10: "CS",
        11: "SCK", 12: "PA6", 13: "MOSI", 14: "PB0", 15: "PB1",
        16: gnd, 17: p3, 18: "GPO", 19: "SCL", 20: "SDA",
        21: "SWDIO", 22: "SWCLK", 23: "PA15", 24: "PB3", 25: "PB6",
        26: "PB7", 27: "BOOT0", 28: gnd,
    }
    d.add_part_back("U1", "STM32L031G6U6", 22.6, 23.2, 4.0, 4.0, qfn28(mcu), note="C96514")
    # exposed pad
    d.add_part_back("U1EP", "EP", 22.6, 23.2, 2.4, 2.4, [
        (1, 0, 0, 2.4, 2.4, gnd)
    ], note="exposed pad to GND")

    # ST25DV04KC, pins 1-4 down the left side in assembler view
    st = {
        1: "VEH", 2: "AC0", 3: "AC1", 4: gnd,
        5: "SDA", 6: "SCL", 7: "GPO", 8: p3,
    }
    d.add_part_back("U2", "ST25DV04KC-IE6S3", 10.4, 17.4, 4.9, 3.9, so8(st), note="C3304276")

    # LDO XC6206P302: 1 GND, 2 VOUT, 3 VIN
    d.add_part_back("U3", "XC6206P302MR", 12.0, 33.4, 2.9, 1.3, sot23((gnd, p3, rect)), note="3.0V")

    # Harvest path
    d.add_part_back("D4", "BAT54", 8.2, 35.6, 2.7, 1.6, sod((rect, "VEH")), note="band to VRECT")
    d.add_part_back("D5", "BZT52C5V6", 16.4, 35.6, 2.7, 1.6, sod((rect, gnd)), note="clamp")
    d.add_part_back("C1", "100uF", 7.6, 30.2, 2.0, 1.2, chip2((rect, gnd), 0.95, 0.90, 1.20), note="6.3V 0805")
    d.add_part_back("C2", "100uF", 16.6, 30.2, 2.0, 1.2, chip2((rect, gnd), 0.95, 0.90, 1.20), note="6.3V 0805")
    d.add_part_back("C3", "10uF", 12.0, 30.0, 1.6, 0.8, chip2((p3, gnd), 0.75, 0.70, 0.90), note="6.3V 0603")
    d.add_part_back("C4", "100nF", 20.2, 28.6, 1.0, 0.5, chip2((p3, gnd), 0.48, 0.55, 0.50), note="0402")
    d.add_part_back("C5", "100nF", 25.4, 20.4, 1.0, 0.5, chip2((p3, gnd), 0.48, 0.55, 0.50), note="0402 MCU")
    d.add_part_back("C6", "100nF", 20.0, 20.6, 1.0, 0.5, chip2((p3, gnd), 0.48, 0.55, 0.50), note="0402 VDDA")
    d.add_part_back("C7", "100nF", 25.2, 26.2, 1.0, 0.5, chip2(("NRST", gnd), 0.48, 0.55, 0.50), note="0402 NRST")

    d.add_part_back("R1", "10k", 27.6, 26.6, 1.0, 0.5, chip2(("BOOT0", gnd), 0.48, 0.55, 0.50), note="BOOT0")
    d.add_part_back("R2", "4.7k", 14.6, 21.6, 1.0, 0.5, chip2(("SCL", p3), 0.48, 0.55, 0.50))
    d.add_part_back("R3", "4.7k", 14.6, 20.2, 1.0, 0.5, chip2(("SDA", p3), 0.48, 0.55, 0.50))
    d.add_part_back("R4", "100k", 14.8, 23.4, 1.0, 0.5, chip2(("GPO", p3), 0.48, 0.55, 0.50))
    d.add_part_back("R5", "2.2M", 8.4, 24.8, 1.0, 0.5, chip2((rect, "VSENSE"), 0.48, 0.55, 0.50))
    d.add_part_back("R6", "2.2M", 8.4, 23.4, 1.0, 0.5, chip2(("VSENSE", gnd), 0.48, 0.55, 0.50))

    # Booster
    d.add_part_back("L1", "47uH", 28.4, 13.6, 3.0, 3.0, chip2((p3, "SW"), 1.05, 1.10, 1.20), note="NRH3010T470MN")
    d.add_part_back("Q1", "NX3008NBK", 30.2, 17.6, 2.9, 1.3, sot23(("GDR", "RESE", "SW")), note="1 G, 2 S, 3 D")
    d.add_part_back("R7", "2.2", 26.4, 17.8, 1.0, 0.5, chip2(("RESE", gnd), 0.48, 0.55, 0.50), note="1% sense")
    d.add_part_back("R8", "10k", 30.4, 20.2, 1.0, 0.5, chip2(("GDR", gnd), 0.48, 0.55, 0.50))
    # D1 negative pump: cathode (pin1) = X, anode (pin2) = VGL
    d.add_part_back("D1", "MBR0530", 22.4, 12.2, 2.7, 1.6, sod(("X", "VGL")))
    # D2 clamp: cathode = GND, anode = X
    d.add_part_back("D2", "MBR0530", 18.6, 12.2, 2.7, 1.6, sod((gnd, "X")))
    # D3 positive: cathode = VGH, anode = SW
    d.add_part_back("D3", "MBR0530", 26.2, 11.2, 2.7, 1.6, sod(("VGH", "SW")))
    d.add_part_back("C8", "1uF", 22.6, 14.8, 1.6, 0.8, chip2(("SW", "X"), 0.75, 0.70, 0.90), note="25V fly")

    # Reservoir caps. Pin 21/23 are the pump outputs.
    caps = [
        ("C10", "SRC5", 6.2, 11.4),
        ("C11", "VDDD", 9.4, 11.4),
        ("C12", "VSH", 12.6, 11.4),
        ("C13", "VGH", 15.6, 14.6),
        ("C14", "VSL", 15.8, 11.4),
        ("C15", "VGL", 19.0, 14.8),
        ("C16", "VCOM", 12.6, 14.2),
    ]
    for ref, net, x, y in caps:
        note = "50V" if net in ("VGH", "VGL", "VCOM") else "25V"
        d.add_part_back(ref, "1uF", x, y, 1.6, 0.8, chip2((net, gnd), 0.75, 0.70, 0.90), note=note)

    # 4-color / 6-color stuffing
    d.add_part_back("R16", "0R", 6.4, 14.2, 1.0, 0.5, chip2(("P16", p3), 0.48, 0.55, 0.50), note="FIT 4-color only")
    d.add_part_back("C17", "1uF", 6.4, 9.6, 1.6, 0.8, chip2(("P16", gnd), 0.75, 0.70, 0.90), dnp=True, note="FIT 6-color only, 50V")
    d.add_part_back("R17", "0R", 9.2, 9.4, 1.0, 0.5, chip2(("TSCL", gnd), 0.48, 0.55, 0.50), note="FIT 4-color only")
    d.add_part_back("R18", "0R", 11.6, 9.4, 1.0, 0.5, chip2(("TSDA", gnd), 0.48, 0.55, 0.50), note="FIT 4-color only")
    d.add_part_back("C18", "1uF", 14.6, 9.4, 1.6, 0.8, chip2(("P19", gnd), 0.75, 0.70, 0.90), dnp=True, note="FIT 6-color only")
    d.add_part_back("R19", "0R", 17.6, 9.6, 1.0, 0.5, chip2(("P4", p3), 0.48, 0.55, 0.50), dnp=True, note="6-color experiment, DNP")
    d.add_part_back("C19", "1uF", 20.2, 9.6, 1.6, 0.8, chip2(("P4", gnd), 0.75, 0.70, 0.90), dnp=True, note="6-color experiment, DNP")

    # Antenna tune parts, near the coil ends (placed after we know the ends)
    # Temporary positions; moved once the spiral is built.
    # Tune parts sit on the back-side right edge, clear of the FPC risers.
    # Front view puts them under the right-hand coil turns, which is fine:
    # the winding is on the front copper only.
    d.add_part_back("R20", "0R", 6.2, 17.4, 1.0, 0.5, chip2(("AC0", "ANTA"), 0.48, 0.55, 0.50), note="series, short")
    d.add_part_back("R21", "0R", 6.2, 19.6, 1.0, 0.5, chip2(("AC1", "ANTB"), 0.48, 0.55, 0.50), note="series, short")
    d.add_part_back("C20", "2.2pF", 6.2, 21.8, 1.0, 0.5, chip2(("ANTA", "ANTB"), 0.48, 0.55, 0.50), dnp=True, note="NP0 tune")
    d.add_part_back("C21", "4.7pF", 6.2, 24.0, 1.0, 0.5, chip2(("ANTA", "ANTB"), 0.48, 0.55, 0.50), dnp=True, note="NP0 tune")
    d.add_part_back("C22", "6.8pF", 6.2, 26.2, 1.0, 0.5, chip2(("ANTA", "ANTB"), 0.48, 0.55, 0.50), dnp=True, note="NP0 tune")

    # SWD pads, assembler view along the top inner edge. 1.5 mm pitch.
    swd = [("3V3", p3), ("SWD", "SWDIO"), ("SWC", "SWCLK"), ("RST", "NRST"), ("GND", gnd)]
    for i, (name, net) in enumerate(swd):
        bx = 20.0 + i * 1.8
        by = 36.2
        d.add_part_back(name, name, bx, by, 1.0, 1.4, [
            (1, 0, 0, 0.9, 1.3, net)
        ], note="test pad")

    # FPC on the front. Pin 1 is on the left when looking at the glass, FPC down.
    fpc_nets = {
        1: "NC1",
        2: "GDR",
        3: "RESE",
        4: "P4",
        5: "SRC5",
        6: "TSCL",
        7: "TSDA",
        8: gnd,
        9: "BUSY",
        10: "RST",
        11: "DC",
        12: "CS",
        13: "SCK",
        14: "MOSI",
        15: p3,
        16: "P16",
        17: gnd,
        18: "VDDD",
        19: "P19",
        20: "VSH",
        21: "VGH",
        22: "VSL",
        23: "VGL",
        24: "VCOM",
    }
    # A 0.50 mm via cannot sit on a 0.50 mm pitch. Fan out to 0.66 mm.
    # The elbow is high enough that a neighbour's diagonal stays 0.16 mm
    # off the trace. The coil's bottom turn is at y=5.30.
    via_pitch = 0.66
    via_x0 = (BOARD_W - 23 * via_pitch) / 2
    via_y = 4.30
    elbow = 2.50
    for i in range(1, 25):
        fx = 18.0 - 11.5 / 2 + (i - 1) * 0.50
        vx = via_x0 + (i - 1) * via_pitch
        d.add_pad_front("J1", i, fx, 1.40, 0.28, 1.20, fpc_nets[i])
        d.vias.append((vx, via_y, fpc_nets[i]))
        d.traces.append((fx, 1.40, fx, elbow, 0.20, "F", fpc_nets[i]))
        d.traces.append((fx, elbow, vx, via_y, 0.20, "F", fpc_nets[i]))

    # Coil on the front. Ends become ANTA (outer) and ANTB (inner) through vias.
    coil = spiral(COIL_L, COIL_B, COIL_R, COIL_T, COIL_TURNS, COIL_PITCH)
    for (x1, y1), (x2, y2) in zip(coil, coil[1:]):
        d.traces.append((x1, y1, x2, y2, COIL_W, "F", "COIL"))
    outer, inner = coil[0], coil[-1]
    d.vias.append((outer[0], outer[1], "ANTA"))
    d.vias.append((inner[0], inner[1], "ANTB"))
    d.notes.append(f"coil outer end {outer[0]:.2f},{outer[1]:.2f} inner {inner[0]:.2f},{inner[1]:.2f}")

    # Open a clear bus between the FPC fanout and the booster parts.
    lift = {ref for ref, _v, _x, by, *_r in d.parts if by < 15.2}
    for p in d.pads:
        if p.ref in lift:
            p.y += 1.6
    d.parts = [
        (ref, val, bx, by + (1.6 if ref in lift else 0), bw, bh, dnp, note)
        for ref, val, bx, by, bw, bh, dnp, note in d.parts
    ]
    escape_dense_parts(d)
    route(d)
    return d, coil


def escape_dense_parts(d: Design):
    """Stub every fine-pitch pad out into open copper, and lift the FPC vias
    up into the empty band under the coil. The autorouter then joins the stubs."""
    d.jumpers = []  # (net, x, y)
    skip = {"NC1", "PC14", "PC15", "PA6", "PB0", "PB1", "PA15", "PB3", "PB6", "PB7"}
    for ref, dist in (("U1", 2.0), ("U2", 2.4)):
        pads = [p for p in d.pads if p.ref == ref and p.layer == "B"]
        if not pads:
            continue
        cx = sum(p.x for p in pads) / len(pads)
        cy = sum(p.y for p in pads) / len(pads)
        for p in pads:
            if p.net in skip:
                continue
            dx, dy = p.x - cx, p.y - cy
            mag = math.hypot(dx, dy) or 1.0
            ex = min(max(p.x + dx / mag * dist, 0.9), BOARD_W - 0.9)
            ey = min(max(p.y + dy / mag * dist, 0.9), BOARD_H - 0.9)
            d.traces.append((p.x, p.y, ex, ey, 0.20, "B", p.net))
            d.jumpers.append((p.net, ex, ey))
            p.jumped = True
    # Carry every FPC net up into the open band, on a 0.78 mm pitch so the
    # risers do not seal the board. The router starts at the top of the riser.
    for x, y, net in list(d.vias):
        if y > 5.0 or net in skip:
            continue
        top = 9.35
        d.traces.append((x, y, x, top, 0.20, "B", net))
        d.jumpers.append((net, x, top))


def stitch(d, net, a, b, width=0.15, gap=0.12):
    """Fine maze for a pair the coarse router left behind."""
    import heapq
    step = 0.08
    half = width / 2
    cols = int(BOARD_W / step) + 2
    rows = int(BOARD_H / step) + 2
    grid = [bytearray(cols) for _ in range(rows)]

    def mark_rect(cx, cy, w, h):
        x0 = int((cx - w / 2) / step)
        y0 = int((cy - h / 2) / step)
        x1 = int((cx + w / 2) / step)
        y1 = int((cy + h / 2) / step)
        for iy in range(max(0, y0), min(rows, y1 + 1)):
            row = grid[iy]
            for ix in range(max(0, x0), min(cols, x1 + 1)):
                row[ix] = 1

    def mark_disk(cx, cy, radius):
        r = int(radius / step) + 1
        gx = int(round(cx / step))
        gy = int(round(cy / step))
        rr = (radius / step) ** 2
        for iy in range(gy - r, gy + r + 1):
            if not 0 <= iy < rows:
                continue
            row = grid[iy]
            for ix in range(gx - r, gx + r + 1):
                if 0 <= ix < cols and (ix - gx) ** 2 + (iy - gy) ** 2 <= rr:
                    row[ix] = 1

    for iy in range(rows):
        y = iy * step
        if y < 0.55 or y > BOARD_H - 0.55:
            grid[iy][:] = b"\x01" * cols
    for ix in range(cols):
        if ix * step < 0.55 or ix * step > BOARD_W - 0.55:
            for iy in range(rows):
                grid[iy][ix] = 1
    for p in d.pads:
        if p.net == net or p.layer != "B":
            continue
        mark_rect(p.x, p.y, p.w + 2 * (half + gap), p.h + 2 * (half + gap))
    for x1, y1, x2, y2, width, layer, tnet in d.traces:
        if tnet == net or layer != "B":
            continue
        radius = width / 2 + half + gap
        steps = int(max(abs(x2 - x1), abs(y2 - y1)) / step) + 1
        for i in range(steps + 1):
            t = i / max(1, steps)
            mark_disk(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, radius)
    for x, y in (a, b):
        mark_rect(x, y, 0.45, 0.45)  # placeholder, cleared next
        # undo by clearing a slightly smaller disk
    for x, y in (a, b):
        r = int(0.28 / step)
        gx = int(round(x / step))
        gy = int(round(y / step))
        for iy in range(gy - r, gy + r + 1):
            for ix in range(gx - r, gx + r + 1):
                if 0 <= ix < cols and 0 <= iy < rows:
                    grid[iy][ix] = 0

    inner_l = COIL_L + (COIL_TURNS - 1) * COIL_PITCH + 0.55
    inner_b = COIL_B + (COIL_TURNS - 1) * COIL_PITCH + 0.55
    inner_r = COIL_R - (COIL_TURNS - 1) * COIL_PITCH - 0.55
    inner_t = COIL_T - (COIL_TURNS - 1) * COIL_PITCH - 0.55
    grid_f = [bytearray(b"\x01" * cols) for _ in range(rows)]
    for iy in range(rows):
        y = iy * step
        if y < inner_b or y > inner_t:
            continue
        row = grid_f[iy]
        x0 = int(inner_l / step)
        x1 = int(inner_r / step)
        for ix in range(max(0, x0), min(cols, x1 + 1)):
            row[ix] = 0
    for x1, y1, x2, y2, width, layer, tnet in d.traces:
        if layer != "F":
            continue
        radius = width / 2 + half + gap
        steps = int(max(abs(x2 - x1), abs(y2 - y1)) / step) + 1
        for i in range(steps + 1):
            t = i / max(1, steps)
            cx = x1 + (x2 - x1) * t
            cy = y1 + (y2 - y1) * t
            r = int(radius / step) + 1
            gx0 = int(round(cx / step))
            gy0 = int(round(cy / step))
            rr = (radius / step) ** 2
            for iy in range(gy0 - r, gy0 + r + 1):
                if not 0 <= iy < rows:
                    continue
                row = grid_f[iy]
                for ix in range(gx0 - r, gx0 + r + 1):
                    if 0 <= ix < cols and (ix - gx0) ** 2 + (iy - gy0) ** 2 <= rr:
                        row[ix] = 1

    def snap(pt):
        x = min(max(int(round(pt[0] / step)), 0), cols - 1)
        y = min(max(int(round(pt[1] / step)), 0), rows - 1)
        if not grid[y][x]:
            return x, y
        for rad in range(1, 10):
            for iy in range(y - rad, y + rad + 1):
                for ix in range(x - rad, x + rad + 1):
                    if 0 <= ix < cols and 0 <= iy < rows and not grid[iy][ix]:
                        return ix, iy
        return None

    s = snap(a)
    g = snap(b)
    if s is None or g is None:
        return None
    if s == g:
        return [(a[0], a[1], "B"), (b[0], b[1], "B")]
    sx, sy = s
    gx, gy = g
    grids = (grid, grid_f)
    openh = [(abs(gx - sx) + abs(gy - sy), 0, sx, sy, 0)]
    came = {}
    gscore = {(sx, sy, 0): 0}
    seen = set()
    expansions = 0
    while openh:
        _, cost, x, y, layer = heapq.heappop(openh)
        state = (x, y, layer)
        if state in seen:
            continue
        seen.add(state)
        expansions += 1
        if expansions > 250000:
            return None
        if layer == 0 and (x, y) == (gx, gy):
            path = [(x, y, 0)]
            cur = state
            while cur in came:
                cur = came[cur]
                path.append(cur)
            path.reverse()
            mm = [(px * step, py * step, "B" if pl == 0 else "F") for px, py, pl in path]
            if math.hypot(mm[0][0] - a[0], mm[0][1] - a[1]) <= step:
                mm[0] = (a[0], a[1], "B")
            if math.hypot(mm[-1][0] - b[0], mm[-1][1] - b[1]) <= step:
                mm[-1] = (b[0], b[1], "B")
            return mm
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if not (0 <= nx < cols and 0 <= ny < rows) or grids[layer][ny][nx]:
                continue
            ng = cost + 1
            nstate = (nx, ny, layer)
            if ng < gscore.get(nstate, 1e18):
                gscore[nstate] = ng
                came[nstate] = state
                heapq.heappush(openh, (ng + abs(gx - nx) + abs(gy - ny), ng, nx, ny, layer))
        other = 1 - layer
        if not grids[other][y][x]:
            ng = cost + 12
            nstate = (x, y, other)
            if ng < gscore.get(nstate, 1e18):
                gscore[nstate] = ng
                came[nstate] = state
                heapq.heappush(openh, (ng + abs(gx - x) + abs(gy - y), ng, x, y, other))
    return None


def same_copper(d, net, a, b):
    """True when a and b land on the same set of traces and vias."""
    eps = 0.35
    nodes = []
    edges = []
    for x1, y1, x2, y2, width, layer, tnet in d.traces:
        if tnet != net:
            continue
        edges.append(((x1, y1), (x2, y2)))
        nodes.append((x1, y1))
        nodes.append((x2, y2))
    for x, y, tnet in d.vias:
        if tnet == net:
            nodes.append((x, y))
    nodes.append(a)
    nodes.append(b)
    parent = list(range(len(nodes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        parent[find(i)] = find(j)

    def near(p, q):
        return abs(p[0] - q[0]) <= eps and abs(p[1] - q[1]) <= eps

    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            if near(nodes[i], nodes[j]):
                union(i, j)
    # A trace joins its own ends even when they are far apart.
    index = {id(p): i for i, p in enumerate(nodes)}
    # ends were appended as tuples, so match by value with the eps union above.
    for (p, q) in edges:
        ip = next(i for i, n in enumerate(nodes) if n == p)
        iq = next(i for i, n in enumerate(nodes) if n == q)
        union(ip, iq)
    ia = len(nodes) - 2
    ib = len(nodes) - 1
    return find(ia) == find(ib)


def route(d: Design):
    cols = int(BOARD_W / GRID) + 2
    rows = int(BOARD_H / GRID) + 2
    blocked = [[0 for _ in range(cols)] for _ in range(rows)]

    def mark_disk(cx, cy, radius):
        mark_disk_grid(blocked, cx, cy, radius, 1)

    def mark_rect(cx, cy, w, h, extra):
        hw = w / 2 + extra
        hh = h / 2 + extra
        x0 = int((cx - hw) / GRID)
        y0 = int((cy - hh) / GRID)
        x1 = int((cx + hw) / GRID)
        y1 = int((cy + hh) / GRID)
        for iy in range(max(0, y0), min(rows, y1 + 1)):
            row = blocked[iy]
            for ix in range(max(0, x0), min(cols, x1 + 1)):
                row[ix] = 1

    for iy in range(rows):
        y = iy * GRID
        row = blocked[iy]
        for ix in range(cols):
            x = ix * GRID
            if x < 0.40 or y < 0.40 or x > BOARD_W - 0.40 or y > BOARD_H - 0.40:
                row[ix] = 1

    # Keep the trace center this far off foreign copper.
    extra = 0.20 / 2 + CLR
    for p in d.pads:
        if p.layer == "B":
            mark_rect(p.x, p.y, p.w, p.h, extra)
    for x, y, _net in d.vias:
        mark_disk(x, y, 0.50 / 2 + CLR)

    # Reserve the escape stubs so a later net cannot cross them.
    for x1, y1, x2, y2, width, layer, net in d.traces:
        if layer == "B":
            block_seg(blocked, x1, y1, x2, y2, width / 2 + 0.10 + CLR)

    own = defaultdict(list)
    for p in d.pads:
        if p.layer == "B" and not getattr(p, "jumped", False):
            own[p.net].append(("pad", p.x, p.y, p.w, p.h))
    for x, y, net in d.vias:
        # FPC vias are already brought up to a jumper at y=9.35.
        if y < 6.0:
            continue
        own[net].append(("via", x, y, 0.7, 0.7))
    for net, x, y in getattr(d, "jumpers", []):
        own[net].append(("stub", x, y, 0.6, 0.6))

    skip = {"NC1", "PC14", "PC15", "PA6", "PB0", "PB1", "PA15", "PB3", "PB6", "PB7", "COIL"}
    def rank(n):
        # The FPC risers end in a thin channel. Connect those nets while the
        # channel is still empty; power fills whatever is left.
        ys = [p[2] for p in own[n]]
        if n == "GND":
            return (4, 0, n)
        if n in ("+3V0", "VRECT", "SW"):
            return (3, 0, n)
        if min(ys) < 9.6:
            return (0, min(ys), n)
        return (1, -len(own[n]), n)

    # Front copper inside the winding is free. The router may jump there
    # when the back is sealed by a fine-pitch pad.
    inner_l = COIL_L + (COIL_TURNS - 1) * COIL_PITCH + 0.70
    inner_b = COIL_B + (COIL_TURNS - 1) * COIL_PITCH + 0.70
    inner_r = COIL_R - (COIL_TURNS - 1) * COIL_PITCH - 0.70
    inner_t = COIL_T - (COIL_TURNS - 1) * COIL_PITCH - 0.70
    blocked_f = [[1 for _ in range(cols)] for _ in range(rows)]
    for iy in range(rows):
        y = iy * GRID
        if y < inner_b or y > inner_t:
            continue
        row = blocked_f[iy]
        for ix in range(cols):
            x = ix * GRID
            if inner_l <= x <= inner_r:
                row[ix] = 0
    for x1, y1, x2, y2, width, layer, net in d.traces:
        if layer == "F":
            block_seg(blocked_f, x1, y1, x2, y2, width / 2 + 0.10 + CLR)

    order = sorted((n for n in own if n not in skip and len(own[n]) >= 2), key=rank)
    failed = []
    for net in order:
        terms = own[net]
        width = 0.20
        grid = [row[:] for row in blocked]
        grid_f = [row[:] for row in blocked_f]
        for kind, x, y, w, h in terms:
            # Open this pad's own keep-out so the trace can step off it.
            clear_rect(grid, x, y, w, h, extra + 0.05)
        # The clear also erases foreign traces that pass the pad. Put those
        # back, or the new trace will be drawn straight across them.
        for x1, y1, x2, y2, width, layer, tnet in d.traces:
            if tnet == net or layer != "B":
                continue
            block_seg(grid, x1, y1, x2, y2, width / 2 + 0.10 + CLR)
        for p in d.pads:
            if p.net == net or p.layer != "B":
                continue
            x0 = int((p.x - p.w / 2 - extra) / GRID)
            y0 = int((p.y - p.h / 2 - extra) / GRID)
            x1 = int((p.x + p.w / 2 + extra) / GRID)
            y1 = int((p.y + p.h / 2 + extra) / GRID)
            for iy in range(max(0, y0), min(rows, y1 + 1)):
                row = grid[iy]
                for ix in range(max(0, x0), min(cols, x1 + 1)):
                    row[ix] = 1
        pts = [(t[1], t[2]) for t in terms]
        left = set(range(len(pts)))
        seed = 0
        left.remove(seed)
        linked = {seed}
        while left:
            best = None
            for i in linked:
                for j in left:
                    dist = abs(pts[i][0] - pts[j][0]) + abs(pts[i][1] - pts[j][1])
                    if best is None or dist < best[0]:
                        best = (dist, i, j)
            candidates = []
            for i in linked:
                for j in left:
                    dist = abs(pts[i][0] - pts[j][0]) + abs(pts[i][1] - pts[j][1])
                    candidates.append((dist, i, j))
            candidates.sort()
            best_path = None
            for dist, i, j in candidates[:6]:
                path = astar2(grid, grid_f, pts[i], pts[j], cols, rows)
                if path is not None:
                    best_path = path
                    best = (dist, i, j)
                    break
            if best_path is None:
                failed.append((net, pts[best[1]], pts[best[2]]))
                linked.add(best[2])
                left.remove(best[2])
                continue
            commit_path(d, best_path, width, net, blocked, blocked_f, grid, grid_f)
            linked.add(best[2])
            left.remove(best[2])
    still = []
    for net, a, b in failed:
        path = stitch(d, net, a, b)
        if path is None:
            still.append((net, a, b))
            continue
        run = [path[0]]
        layer = path[0][2]
        for pt in path[1:]:
            if pt[2] != layer:
                simp = simplify([(p[0], p[1]) for p in run])
                for (x1, y1), (x2, y2) in zip(simp, simp[1:]):
                    d.traces.append((x1, y1, x2, y2, 0.15, layer, net))
                d.vias.append((pt[0], pt[1], net))
                run = [pt]
                layer = pt[2]
            else:
                run.append(pt)
        simp = simplify([(p[0], p[1]) for p in run])
        for (x1, y1), (x2, y2) in zip(simp, simp[1:]):
            d.traces.append((x1, y1, x2, y2, 0.15, layer, net))
    # D2's ground pad reaches (18.90, 13.00). The via at (19.60, 12.16) is
    # already on the ground island, just above the SCK trace.
    d.traces.append((18.90, 13.00, 19.60, 13.00, 0.15, "B", "GND"))
    d.traces.append((19.60, 13.00, 19.60, 12.40, 0.15, "B", "GND"))
    # Ground pads left in pockets. A 0.12 mm trace is within JLC's 5 mil rule
    # and fits where 0.15 mm does not.
    left = []
    for net, a, b in still:
        path = stitch(d, net, a, b, width=0.12, gap=0.10)
        if path is None:
            left.append((net, a, b))
            continue
        run = [path[0]]
        layer = path[0][2]
        for pt in path[1:]:
            if pt[2] != layer:
                simp = simplify([(p[0], p[1]) for p in run])
                for (x1, y1), (x2, y2) in zip(simp, simp[1:]):
                    d.traces.append((x1, y1, x2, y2, 0.12, layer, net))
                d.vias.append((pt[0], pt[1], net))
                run = [pt]
                layer = pt[2]
            else:
                run.append(pt)
        simp = simplify([(p[0], p[1]) for p in run])
        for (x1, y1), (x2, y2) in zip(simp, simp[1:]):
            d.traces.append((x1, y1, x2, y2, 0.12, layer, net))
    left = [item for item in left if not same_copper(d, item[0], item[1], item[2])]
    d.notes.append("unrouted " + str(len(left)))
    d.failed = left


def clear_rect(grid, cx, cy, w, h, margin):
    rows = len(grid)
    cols = len(grid[0])
    x0 = int((cx - w / 2 - margin) / GRID)
    y0 = int((cy - h / 2 - margin) / GRID)
    x1 = int((cx + w / 2 + margin) / GRID)
    y1 = int((cy + h / 2 + margin) / GRID)
    for iy in range(max(0, y0), min(rows, y1 + 1)):
        row = grid[iy]
        for ix in range(max(0, x0), min(cols, x1 + 1)):
            row[ix] = 0


def block_seg(grid, x1, y1, x2, y2, radius):
    steps = int(max(abs(x2 - x1), abs(y2 - y1)) / GRID) + 1
    for i in range(steps + 1):
        t = i / max(1, steps)
        mark_disk_grid(grid, x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, radius)


def mark_disk_grid(grid, cx, cy, radius, value=1):
    r = int(radius / GRID) + 1
    gx = int(round(cx / GRID))
    gy = int(round(cy / GRID))
    rows = len(grid)
    cols = len(grid[0])
    rr = (radius / GRID) ** 2
    for iy in range(gy - r, gy + r + 1):
        for ix in range(gx - r, gx + r + 1):
            if 0 <= ix < cols and 0 <= iy < rows:
                if (ix - gx) ** 2 + (iy - gy) ** 2 <= rr:
                    grid[iy][ix] = value


def commit_path(d, path, width, net, blocked, blocked_f, grid, grid_f):
    """path is (x, y, layer) with layer 'B' or 'F'."""
    run = [path[0]]
    layer = path[0][2]
    for pt in path[1:]:
        if pt[2] != layer:
            lay_grid = blocked if layer == "B" else blocked_f
            work = grid if layer == "B" else grid_f
            simp = simplify([(p[0], p[1]) for p in run])
            for (x1, y1), (x2, y2) in zip(simp, simp[1:]):
                d.traces.append((x1, y1, x2, y2, width, layer, net))
                block_seg(lay_grid, x1, y1, x2, y2, width / 2 + 0.10 + CLR)
                block_seg(work, x1, y1, x2, y2, width / 2 + 0.10 + CLR)
            vx, vy = pt[0], pt[1]
            d.vias.append((vx, vy, net))
            for g in (blocked, blocked_f, grid, grid_f):
                mark_disk_grid(g, vx, vy, 0.50 / 2 + CLR)
            run = [pt]
            layer = pt[2]
        else:
            run.append(pt)
    lay_grid = blocked if layer == "B" else blocked_f
    work = grid if layer == "B" else grid_f
    simp = simplify([(p[0], p[1]) for p in run])
    for (x1, y1), (x2, y2) in zip(simp, simp[1:]):
        d.traces.append((x1, y1, x2, y2, width, layer, net))
        block_seg(lay_grid, x1, y1, x2, y2, width / 2 + 0.10 + CLR)
        block_seg(work, x1, y1, x2, y2, width / 2 + 0.10 + CLR)


def astar2(grid_b, grid_f, start, goal, cols, rows):
    """Two-layer Manhattan router. Layer 0 is the back, layer 1 is the front."""
    import heapq

    def snap(grid, pt):
        x = min(max(int(round(pt[0] / GRID)), 0), cols - 1)
        y = min(max(int(round(pt[1] / GRID)), 0), rows - 1)
        if not grid[y][x]:
            return x, y
        return nearest_free(grid, x, y)

    sx, sy = snap(grid_b, start)
    gx, gy = snap(grid_b, goal)
    if (sx, sy) == (gx, gy):
        return [start + ("B",), goal + ("B",)]
    via_cost = 16
    openh = [(abs(gx - sx) + abs(gy - sy), 0, sx, sy, 0)]
    came = {}
    gscore = {(sx, sy, 0): 0}
    seen = set()
    grids = (grid_b, grid_f)
    expansions = 0
    while openh:
        _, g, x, y, layer = heapq.heappop(openh)
        state = (x, y, layer)
        if state in seen:
            continue
        seen.add(state)
        expansions += 1
        if expansions > 120000:
            return None
        if layer == 0 and (x, y) == (gx, gy):
            path = [(x, y, 0)]
            while (x, y, layer) in came:
                x, y, layer = came[(x, y, layer)]
                path.append((x, y, layer))
            path.reverse()
            mm = []
            for px, py, pl in path:
                mm.append((px * GRID, py * GRID, "B" if pl == 0 else "F"))
            # Keep the orthogonal path. A straight jump back to the pad
            # center cuts across the neighbouring pin.
            if math.hypot(mm[0][0] - start[0], mm[0][1] - start[1]) <= GRID:
                mm[0] = (start[0], start[1], "B")
            if math.hypot(mm[-1][0] - goal[0], mm[-1][1] - goal[1]) <= GRID:
                mm[-1] = (goal[0], goal[1], "B")
            return mm
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if not (0 <= nx < cols and 0 <= ny < rows):
                continue
            if grids[layer][ny][nx]:
                continue
            ng = g + 1
            nstate = (nx, ny, layer)
            if ng < gscore.get(nstate, 1e18):
                gscore[nstate] = ng
                came[nstate] = state
                heapq.heappush(openh, (ng + abs(gx - nx) + abs(gy - ny), ng, nx, ny, layer))
        other = 1 - layer
        if not grids[other][y][x]:
            ng = g + via_cost
            nstate = (x, y, other)
            if ng < gscore.get(nstate, 1e18):
                gscore[nstate] = ng
                came[nstate] = state
                heapq.heappush(openh, (ng + abs(gx - x) + abs(gy - y), ng, x, y, other))
    return None


def astar_unused(grid, start, goal, cols, rows):
    sx, sy = int(round(start[0] / GRID)), int(round(start[1] / GRID))
    gx, gy = int(round(goal[0] / GRID)), int(round(goal[1] / GRID))
    sx = min(max(sx, 0), cols - 1)
    sy = min(max(sy, 0), rows - 1)
    gx = min(max(gx, 0), cols - 1)
    gy = min(max(gy, 0), rows - 1)
    if grid[sy][sx]:
        # find nearest free cell
        sx, sy = nearest_free(grid, sx, sy)
    if grid[gy][gx]:
        gx, gy = nearest_free(grid, gx, gy)
    if (sx, sy) == (gx, gy):
        return [start, goal]
    import heapq
    openh = [(abs(gx - sx) + abs(gy - sy), 0, sx, sy)]
    came = {}
    gscore = {(sx, sy): 0}
    seen = set()
    while openh:
        _, g, x, y = heapq.heappop(openh)
        if (x, y) in seen:
            continue
        seen.add((x, y))
        if (x, y) == (gx, gy):
            path = [(x, y)]
            while (x, y) in came:
                x, y = came[(x, y)]
                path.append((x, y))
            path.reverse()
            mm = [(p[0] * GRID, p[1] * GRID) for p in path]
            mm[0] = start
            mm[-1] = goal
            return mm
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if not (0 <= nx < cols and 0 <= ny < rows):
                continue
            if grid[ny][nx]:
                continue
            ng = g + 1
            if ng < gscore.get((nx, ny), 1e18):
                gscore[(nx, ny)] = ng
                came[(nx, ny)] = (x, y)
                heapq.heappush(openh, (ng + abs(gx - nx) + abs(gy - ny), ng, nx, ny))
    return None


def nearest_free(grid, x, y):
    rows = len(grid)
    cols = len(grid[0])
    for rad in range(0, 30):
        for iy in range(y - rad, y + rad + 1):
            for ix in range(x - rad, x + rad + 1):
                if 0 <= ix < cols and 0 <= iy < rows and not grid[iy][ix]:
                    return ix, iy
    return x, y


def simplify(path):
    if len(path) < 3:
        return path
    out = [path[0]]
    for i in range(1, len(path) - 1):
        ax, ay = out[-1]
        bx, by = path[i]
        cx, cy = path[i + 1]
        if abs((bx - ax) * (cy - by) - (by - ay) * (cx - bx)) > 1e-6:
            out.append(path[i])
    out.append(path[-1])
    return out


def pour_gnd(d: Design, blocked):
    """Horizontal GND fill inside the coil, on the back."""
    inner_l = COIL_L + (COIL_TURNS - 1) * COIL_PITCH + 0.55
    inner_b = COIL_B + (COIL_TURNS - 1) * COIL_PITCH + 0.55
    inner_r = COIL_R - (COIL_TURNS - 1) * COIL_PITCH - 0.55
    inner_t = COIL_T - (COIL_TURNS - 1) * COIL_PITCH - 0.55
    y = inner_b
    rows = len(blocked)
    cols = len(blocked[0])
    while y < inner_t:
        iy = int(round(y / GRID))
        if 0 <= iy < rows:
            x = inner_l
            run = None
            while x < inner_r:
                ix = int(round(x / GRID))
                free = 0 <= ix < cols and not blocked[iy][ix]
                if free and run is None:
                    run = x
                if not free and run is not None:
                    if x - run > 0.8:
                        d.traces.append((run, y, x - GRID, y, 0.20, "B", "GND"))
                    run = None
                x += GRID
            if run is not None and inner_r - run > 0.8:
                d.traces.append((run, y, inner_r, y, 0.20, "B", "GND"))
        y += 0.30


def write_pcb(d: Design):
    nets = []
    index = {}

    def net_id(name):
        if name not in index:
            index[name] = len(index) + 1
            nets.append(name)
        return index[name]

    for p in d.pads:
        net_id(p.net)
    for t in d.traces:
        net_id(t[6])
    for v in d.vias:
        net_id(v[2])

    lines = []
    w = lines.append
    w("(kicad_pcb (version 20240108) (generator \"pendant154\")")
    w("  (general (thickness 0.8) (legacy_teardrops no))")
    w("  (paper \"A4\")")
    w("  (layers")
    w("    (0 \"F.Cu\" signal) (31 \"B.Cu\" signal)")
    w("    (32 \"B.Adhes\" user) (33 \"F.Adhes\" user) (34 \"B.Paste\" user) (35 \"F.Paste\" user)")
    w("    (36 \"B.SilkS\" user) (37 \"F.SilkS\" user) (38 \"B.Mask\" user) (39 \"F.Mask\" user)")
    w("    (40 \"Dwgs.User\" user) (41 \"Cmts.User\" user) (44 \"Edge.Cuts\" user)")
    w("    (45 \"Margin\" user) (46 \"B.CrtYd\" user) (47 \"F.CrtYd\" user) (48 \"B.Fab\" user) (49 \"F.Fab\" user)")
    w("  )")
    w("  (setup (pad_to_mask_clearance 0.05) (solder_mask_min_width 0)")
    w("    (pcbplotparams (layerselection 0) (plot_on_all_layers_selection 0)))")
    for i, name in enumerate(nets, start=1):
        w(f"  (net {i} \"{name}\")")

    # Group pads into footprints by ref, using the first pad's layer.
    groups = defaultdict(list)
    for p in d.pads:
        groups[p.ref].append(p)
    for ref, pads in groups.items():
        cx = sum(p.x for p in pads) / len(pads)
        cy = sum(p.y for p in pads) / len(pads)
        layer = "B.Cu" if pads[0].layer == "B" else "F.Cu"
        w(f"  (footprint \"pendant:{ref}\" (layer \"{layer}\") (uuid \"{uid()}\") (at {cx:.3f} {cy:.3f})")
        w(f"    (property \"Reference\" \"{ref}\" (at 0 -2 0) (layer \"{('B.SilkS' if pads[0].layer=='B' else 'F.SilkS')}\")")
        w("      (effects (font (size 0.6 0.6) (thickness 0.1)) (justify mirror)))" if pads[0].layer == "B"
          else "      (effects (font (size 0.6 0.6) (thickness 0.1)))))")
        # fix the botched ternary above by rewriting properly below if needed
        for p in pads:
            lx = p.x - cx
            ly = p.y - cy
            # Bottom footprints are mirrored in X by KiCad. Store the mirrored local X
            # so the fabricated position matches p.x.
            if p.layer == "B":
                lx = -lx
            layers = "B.Cu B.Paste B.Mask" if p.layer == "B" else "F.Cu F.Paste F.Mask"
            nid = net_id(p.net)
            w(f"    (pad \"{p.num}\" smd {p.shape} (at {lx:.3f} {ly:.3f}) (size {p.w:.3f} {p.h:.3f})")
            w(f"      (layers {layers}) (net {nid} \"{p.net}\") (uuid \"{uid()}\"))")
        w("  )")

    for x1, y1, x2, y2, width, layer, net in d.traces:
        nid = net_id(net)
        lay = "F.Cu" if layer == "F" else "B.Cu"
        w(f"  (segment (start {x1:.3f} {y1:.3f}) (end {x2:.3f} {y2:.3f}) (width {width:.3f}) (layer \"{lay}\") (net {nid}))")
    for x, y, net in d.vias:
        nid = net_id(net)
        w(f"  (via (at {x:.3f} {y:.3f}) (size 0.55) (drill 0.30) (layers \"F.Cu\" \"B.Cu\") (net {nid}) (uuid \"{uid()}\"))")

    outline = rrect(0, 0, BOARD_W, BOARD_H, CORNER_R, 8)
    for a, b in zip(outline, outline[1:]):
        w(f"  (gr_line (start {a[0]:.3f} {a[1]:.3f}) (end {b[0]:.3f} {b[1]:.3f}) (stroke (width 0.05) (type solid)) (layer \"Edge.Cuts\"))")
    w(f"  (gr_line (start {outline[-1][0]:.3f} {outline[-1][1]:.3f}) (end {outline[0][0]:.3f} {outline[0][1]:.3f}) (stroke (width 0.05) (type solid)) (layer \"Edge.Cuts\"))")

    # Panel outline and pin-1 mark on the front silk.
    gx0 = (BOARD_W - 31.80) / 2
    w(f"  (gr_rect (start {gx0:.3f} 0) (end {gx0+31.80:.3f} 37.32) (stroke (width 0.12) (type solid)) (layer \"F.SilkS\"))")
    pin1x = 18.0 - 11.5 / 2
    w(f"  (gr_text \"1\" (at {pin1x:.3f} 3.6) (layer \"F.SilkS\") (effects (font (size 0.7 0.7) (thickness 0.12))))")
    w("  (gr_text \"PENDANT154  F=panel  B=parts\" (at 18 40.4) (layer \"F.SilkS\") (effects (font (size 0.7 0.7) (thickness 0.12))))")
    w(")")
    text = "\n".join(lines) + "\n"
    # The property effects line was concatenated awkwardly for bottom parts.
    # Rebuild footprints' property lines cleanly if the join produced broken parentheses.
    # Validate and repair the property syntax with a second pass below.
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "pendant154.kicad_pcb").write_text(text)
    return text


def write_pcb_clean(d: Design):
    """Write a KiCad 8 board. Bottom footprints store mirrored local X."""
    index = {}
    nets = []

    def net_id(name):
        if name not in index:
            index[name] = len(nets) + 1
            nets.append(name)
        return index[name]

    for p in d.pads:
        net_id(p.net)
    for t in d.traces:
        net_id(t[6])
    for v in d.vias:
        net_id(v[2])

    o = []
    a = o.append
    a("(kicad_pcb (version 20240108) (generator \"pendant154\")")
    a("  (general (thickness 0.8) (legacy_teardrops no))")
    a("  (paper \"A4\")")
    a("  (layers")
    a("    (0 \"F.Cu\" signal)")
    a("    (31 \"B.Cu\" signal)")
    a("    (34 \"B.Paste\" user) (35 \"F.Paste\" user)")
    a("    (36 \"B.SilkS\" user) (37 \"F.SilkS\" user)")
    a("    (38 \"B.Mask\" user) (39 \"F.Mask\" user)")
    a("    (44 \"Edge.Cuts\" user) (46 \"B.CrtYd\" user) (47 \"F.CrtYd\" user)")
    a("    (48 \"B.Fab\" user) (49 \"F.Fab\" user)")
    a("  )")
    a("  (setup (pad_to_mask_clearance 0.05))")
    for i, name in enumerate(nets, start=1):
        a(f"  (net {i} \"{esc(name)}\")")

    groups = defaultdict(list)
    for p in d.pads:
        groups[p.ref].append(p)
    for ref, pads in groups.items():
        cx = sum(p.x for p in pads) / len(pads)
        cy = sum(p.y for p in pads) / len(pads)
        bottom = pads[0].layer == "B"
        layer = "B.Cu" if bottom else "F.Cu"
        silk = "B.SilkS" if bottom else "F.SilkS"
        just = " (justify mirror)" if bottom else ""
        a(f"  (footprint \"pendant:{ref}\" (layer \"{layer}\") (uuid \"{uid()}\") (at {cx:.3f} {cy:.3f})")
        a(f"    (property \"Reference\" \"{ref}\" (at 0 2.4 0) (layer \"{silk}\")")
        a(f"      (effects (font (size 0.5 0.5) (thickness 0.08)){just}))")
        a(f"    (property \"Value\" \"{ref}\" (at 0 0 0) (layer \"{silk}\")")
        a(f"      (effects (font (size 0.4 0.4) (thickness 0.08)) hide))")
        a("    (attr smd)")
        for p in pads:
            lx = p.x - cx
            ly = p.y - cy
            if bottom:
                lx = -lx
            layers = "\"B.Cu\" \"B.Paste\" \"B.Mask\"" if bottom else "\"F.Cu\" \"F.Paste\" \"F.Mask\""
            nid = net_id(p.net)
            a(f"    (pad \"{p.num}\" smd rect (at {lx:.3f} {ly:.3f}) (size {p.w:.3f} {p.h:.3f})")
            a(f"      (layers {layers}) (net {nid} \"{esc(p.net)}\") (uuid \"{uid()}\"))")
        a("  )")

    for x1, y1, x2, y2, width, layer, net in d.traces:
        lay = "F.Cu" if layer == "F" else "B.Cu"
        a(f"  (segment (start {x1:.3f} {y1:.3f}) (end {x2:.3f} {y2:.3f}) (width {width:.3f}) (layer \"{lay}\") (net {net_id(net)}))")
    for x, y, net in d.vias:
        a(f"  (via (at {x:.3f} {y:.3f}) (size 0.50) (drill 0.30) (layers \"F.Cu\" \"B.Cu\") (net {net_id(net)}) (uuid \"{uid()}\"))")

    outline = rrect(0, 0, BOARD_W, BOARD_H, CORNER_R, 8)
    ring = outline + [outline[0]]
    for p, q in zip(ring, ring[1:]):
        a(f"  (gr_line (start {p[0]:.3f} {p[1]:.3f}) (end {q[0]:.3f} {q[1]:.3f}) (stroke (width 0.05) (type solid)) (layer \"Edge.Cuts\"))")
    gx0 = (BOARD_W - 31.80) / 2
    a(f"  (gr_rect (start {gx0:.3f} 0.2) (end {gx0 + 31.80:.3f} 37.32) (stroke (width 0.12) (type solid)) (layer \"F.SilkS\"))")
    pin1x = 18.0 - 11.5 / 2
    a(f"  (gr_text \"PIN1\" (at {pin1x:.3f} 3.9 0) (layer \"F.SilkS\") (effects (font (size 0.6 0.6) (thickness 0.1))))")
    a("  (gr_text \"PENDANT154\" (at 18 40.35 0) (layer \"F.SilkS\") (effects (font (size 0.7 0.7) (thickness 0.12))))")
    a(")")
    text = "\n".join(o) + "\n"
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "pendant154.kicad_pcb").write_text(text)
    # parenthesis check
    if text.count("(") != text.count(")"):
        raise SystemExit(f"paren mismatch {text.count('(')} vs {text.count(')')}")
    return nets


def esc(name: str) -> str:
    return name.replace("\\", "\\\\").replace("\"", "\\\"")


def write_project():
    (OUT / "pendant154.kicad_pro").write_text(
        """{
  "board": {
    "design_settings": {
      "rules": {
        "min_clearance": 0.16,
        "min_track_width": 0.16,
        "min_via_diameter": 0.55,
        "min_via_drill": 0.3
      }
    }
  },
  "meta": {"filename": "pendant154.kicad_pro", "version": 1},
  "sheets": [],
  "text_variables": {}
}
"""
    )


def render(d: Design, coil):
    scale = 28
    margin = 30

    def img_for(title):
        w = int(BOARD_W * scale) + margin * 2
        h = int(BOARD_H * scale) + margin * 2 + 36
        im = Image.new("RGB", (w, h), (12, 18, 28))
        dr = ImageDraw.Draw(im)
        dr.text((margin, 8), title, fill=(230, 230, 230))
        return im, dr

    def X(x):
        return margin + x * scale

    def Y(y):
        # image y down, board y up
        return margin + 28 + (BOARD_H - y) * scale

    def seg(dr, t, color):
        x1, y1, x2, y2, width, layer, net = t
        ww = max(1, int(width * scale))
        dr.line((X(x1), Y(y1), X(x2), Y(y2)), fill=color, width=ww)

    # Front view
    im, dr = img_for("Front (panel side)  — red coil, gold FPC, cyan = back copper seen through")
    outline = rrect(0, 0, BOARD_W, BOARD_H, CORNER_R, 8)
    dr.polygon([(X(x), Y(y)) for x, y in outline], outline=(220, 220, 220))
    gx0 = (BOARD_W - 31.80) / 2
    dr.rectangle((X(gx0), Y(37.32), X(gx0 + 31.80), Y(0)), outline=(180, 180, 80))
    for t in d.traces:
        if t[5] == "F":
            seg(dr, t, (220, 60, 60) if t[6] == "COIL" else (240, 180, 60))
        else:
            seg(dr, t, (40, 90, 140))
    for p in d.pads:
        if p.layer == "F":
            dr.rectangle((X(p.x - p.w / 2), Y(p.y + p.h / 2), X(p.x + p.w / 2), Y(p.y - p.h / 2)), fill=(230, 190, 70))
    for x, y, _n in d.vias:
        dr.ellipse((X(x) - 3, Y(y) - 3, X(x) + 3, Y(y) + 3), fill=(200, 200, 200))
    dr.text((X(12.2), Y(3.8)), "PIN 1", fill=(255, 220, 120))
    PREV.mkdir(parents=True, exist_ok=True)
    im.save(PREV / "pcb-front.png")

    # Back view: mirror X so it matches looking at the components.
    im, dr = img_for("Back (component side, X mirrored)  — blue copper, white pads")

    def XB(x):
        return margin + (BOARD_W - x) * scale

    dr.polygon([(XB(x), Y(y)) for x, y in outline], outline=(220, 220, 220))
    for t in d.traces:
        if t[5] == "B":
            color = (70, 140, 230) if t[6] != "GND" else (30, 80, 120)
            x1, y1, x2, y2, width, layer, net = t
            ww = max(1, int(width * scale))
            dr.line((XB(x1), Y(y1), XB(x2), Y(y2)), fill=color, width=ww)
    for p in d.pads:
        if p.layer == "B":
            dr.rectangle(
                (XB(p.x + p.w / 2), Y(p.y + p.h / 2), XB(p.x - p.w / 2), Y(p.y - p.h / 2)),
                fill=(235, 235, 235),
            )
    # part labels in back view
    drawn = set()
    for ref, value, bx, by, bw, bh, dnp, note in d.parts:
        if ref in drawn or ref in ("U1EP",):
            continue
        drawn.add(ref)
        if ref in ("3V3", "SWD", "SWC", "RST", "GND"):
            continue
        dr.rectangle((X(bx - bw / 2), Y(by + bh / 2), X(bx + bw / 2), Y(by - bh / 2)), outline=(255, 180, 60))
        dr.text((X(bx - bw / 2), Y(by + bh / 2) - 10), ref, fill=(255, 200, 80))
    for net, a, b in getattr(d, "failed", []):
        dr.line((XB(a[0]), Y(a[1]), XB(b[0]), Y(b[1])), fill=(255, 40, 40), width=2)
    im.save(PREV / "pcb-back.png")


def write_netlist(d: Design):
    lines = ["net,ref,pin,x_front_mm,y_front_mm,layer"]
    for p in sorted(d.pads, key=lambda q: (q.net, q.ref, q.num)):
        lines.append(f"{p.net},{p.ref},{p.num},{p.x:.3f},{p.y:.3f},{p.layer}")
    (OUT / "pendant154.net.csv").write_text("\n".join(lines) + "\n")


def write_bom(d: Design):
    rows = ["Ref,Value,Fit,Note,LCSC"]
    lcsc = {
        "U1": "C96514",
        "U2": "C3304276",
    }
    for ref, value, bx, by, bw, bh, dnp, note in d.parts:
        if ref in ("U1EP", "3V3", "SWD", "SWC", "RST", "GND"):
            continue
        fit = "DNP" if dnp else "fit"
        rows.append(f"{ref},{value},{fit},{note},{lcsc.get(ref, '')}")
    rows.append("J1,FPC solder pads 24x0.5mm,fit,pin 1 at the left looking at the glass,")
    rows.append("PCB,36x42mm 0.8mm 2-layer ENIG,fit,JLC,,")
    (OUT / "BOM.csv").write_text("\n".join(rows) + "\n")


def main():
    d, coil = build()
    write_pcb_clean(d)
    write_project()
    write_netlist(d)
    write_bom(d)
    render(d, coil)
    print("coil points", len(coil), "start", coil[0], "end", coil[-1])
    print("pads", len(d.pads), "traces", len(d.traces), "vias", len(d.vias))
    print("failed", len(d.failed))
    for item in d.failed[:30]:
        print(" FAIL", item[0], item[1], item[2])
    for note in d.notes:
        print(note)


if __name__ == "__main__":
    main()
