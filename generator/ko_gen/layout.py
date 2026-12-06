# SPDX-License-Identifier: GPL-3.0-or-later
"""Read a KO layout file v3 and derive everything the switch board needs from it.

Positions are board millimetres of the key area: origin at the top-left corner of the key grid, x right,
y towards the user (KiCad's y). Nothing here depends on KiCad, so it runs and is tested on any host.

  key centres      from x/y/w/h in units (19.05 mm, SWB-002); the ISO enter's switch sits in its 1.25 u lower part
  matrix           rows = physical rows, columns = 1 u buckets of the key centre, made unique per row; columns are
                   shift-register outputs (8 per 74HC595), rows shift-register inputs (8 per 74HC165), so neither
                   count is limited by the core interface (SWB-023, D-63)
  LED chain        addressable LEDs (D-58): one data chain, snaking through the key rows (row 0 right to left, row 1
                   left to right, ...); LEDs of left-to-right rows are turned by 180 deg so DOUT always faces the next
                   key. The underglow LEDs follow at the end of the chain, around the board.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

U = 19.05
COLS_PER_REG = 8
ROWS_PER_REG = 8


@dataclass
class Key:
    id: str
    label: str
    x: float          # centre, mm
    y: float
    w: float          # units
    h: float
    shape: str = ""
    row: int = -1
    col: int = -1
    led: tuple | None = None      # (driver, sw, slot)

    @property
    def stab(self) -> bool:
        return self.w >= 2 or self.h >= 2


@dataclass
class Glow:
    x: float
    y: float
    led: tuple | None = None


@dataclass
class Board:
    name: str
    slug: str
    keys: list[Key]
    glow: list[Glow]
    rows: int
    cols: int
    regs: int         # 74HC595 (columns)
    row_regs: int     # 74HC165 (rows)
    drivers: int
    width: float      # key area, mm
    depth: float
    family: str = "choc"    # socket family: "choc" (Choc v1/v2, CPG1350) or "mx" (CPG151101S11), D-68
    source: dict = field(repr=False, default_factory=dict)


def slug_of(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-").replace("--", "-")


def read(path: str) -> Board:
    d = json.load(open(path))
    if d.get("format") != "ko-layout" or d.get("version") != 3:
        raise SystemExit(f"{path}: not a KO layout file v3 (GEN-012)")
    types = set(d["switch"]["types"])
    if d["switch"]["mount"] != "hotswap" or not types or not (types <= {"choc_v1", "choc_v2"} or types == {"mx"}):
        raise SystemExit("switch boards are hot-swap with one socket family: Choc v1/v2 or MX (D-57, D-68)")
    family = "mx" if types == {"mx"} else "choc"
    unit = d.get("unit_mm", U)
    keys = []
    for k in d["keys"]:
        x, y, w, h = k["x"], k["y"], k["w"], k["h"]
        if k.get("shape") == "iso-enter":                  # switch in the 1.25 u wide lower part, centred in height
            cx, cy = x + 0.25 + 1.25 / 2, y + h / 2
        else:
            cx, cy = x + w / 2, y + h / 2
        keys.append(Key(k["id"], k.get("label", k["id"]), cx * unit, cy * unit, w, h, k.get("shape", "")))
    width = max(k["x"] + k["w"] for k in d["keys"]) * unit
    depth = max(k["y"] + k["h"] for k in d["keys"]) * unit
    rows = assign_matrix(keys, unit)
    cols = max(k.col for k in keys) + 1
    glow = underglow(keys, width, depth) if d["lighting"].get("underglow") else []
    per_key = bool(d["lighting"].get("per_key"))
    chain(keys if per_key else [], glow)
    drivers = 0
    return Board(d["name"], slug_of(d["name"]), keys, glow, rows, cols, math.ceil(cols / COLS_PER_REG),
                 math.ceil(rows / ROWS_PER_REG), drivers, width, depth, family, d)


def assign_matrix(keys: list[Key], unit: float) -> int:
    ys = sorted({round(k.y / unit * 4) / 4 for k in keys})
    # ISO enter's centre lies between two rows: it joins the row of its top edge
    rowy = sorted({round((k.y / unit - (k.h - 1) / 2) * 4) / 4 for k in keys})
    for k in keys:
        k.row = rowy.index(round((k.y / unit - (k.h - 1) / 2) * 4) / 4)
    for r in range(len(rowy)):
        last = -1
        for k in sorted((k for k in keys if k.row == r), key=lambda k: k.x):
            k.col = max(last + 1, int(k.x / unit))
            last = k.col
    del ys
    # columns no key uses (a 1 u bucket every row skips) would leave a shift-register output with one pin:
    # number the used ones without gaps
    used = sorted({k.col for k in keys})
    for k in keys:
        k.col = used.index(k.col)
    return len(rowy)


def underglow(keys: list[Key], width: float, depth: float, spacing: float = 45.0) -> list[Glow]:
    """Underglow LEDs on a ring just inside the key area's outline, about every `spacing` mm. Each sits in the
    free bottom-side corner of the nearest key (offset (-6.0, +7.8) from its centre: clear of the socket, the
    per-key LED, the diode and the Choc pegs)."""
    perim = 2 * (width + depth)
    n = max(4, round(perim / spacing))
    pts = []
    for i in range(n):
        t = (i + 0.5) * perim / n
        if t < width:
            p = (t, 0)
        elif t < width + depth:
            p = (width, t - width)
        elif t < 2 * width + depth:
            p = (width - (t - width - depth), depth)
        else:
            p = (0, depth - (t - 2 * width - depth))
        pts.append(p)
    used, out = set(), []
    for px, py in pts:
        k = min((k for k in keys if k.id not in used), key=lambda k: (k.x - px) ** 2 + (k.y - py) ** 2)
        used.add(k.id)
        out.append(Glow(round(k.x - 6.0, 3), round(k.y + 7.8, 3)))
    return out


def chain(keys: list[Key], glow: list[Glow]) -> None:
    """k.led = (index in the data chain, turned 180 deg?). Rows alternate direction; the ISO enter and other keys
    off their row's line join their row by x like the rest."""
    n = 0
    for r in sorted({k.row for k in keys}):
        row = sorted((k for k in keys if k.row == r), key=lambda k: k.x, reverse=(r % 2 == 0))
        for k in row:
            k.led = (n, r % 2 == 1)
            n += 1
    # the underglow ring continues from the ring LED nearest the last key LED, in ring order: starting at a fixed
    # point made the 75 % chain jump 320 mm across the board (back-left after front-right), which nothing routes
    if glow:
        last = max((k for k in keys if k.led), key=lambda k: k.led[0], default=None)
        i0 = min(range(len(glow)), key=lambda i: (glow[i].x - last.x) ** 2 + (glow[i].y - last.y) ** 2) if last else 0
        ring = glow[i0:] + glow[:i0]
        # walk the ring in the direction whose second LED is nearer
        if len(ring) > 2 and last and (ring[-1].x - ring[0].x) ** 2 + (ring[-1].y - ring[0].y) ** 2 < \
                (ring[1].x - ring[0].x) ** 2 + (ring[1].y - ring[0].y) ** 2:
            ring = [ring[0]] + ring[1:][::-1]
        glow[:] = ring
    for g in glow:
        g.led = (n, False)
        n += 1


if __name__ == "__main__":
    import sys
    b = read(sys.argv[1])
    print(f"{b.name} ({b.family}): {len(b.keys)} keys, {b.rows} rows x {b.cols} cols ({b.regs} x 74HC595, {b.row_regs} x 74HC165), "
          f"{len(b.glow)} underglow, key area {b.width:.2f} x {b.depth:.2f} mm")
    for r in range(b.rows):
        print(f"row {r}:", " ".join(f"{k.id}:c{k.col}/led{k.led[0]}{'t' if k.led[1] else ''}"
                                    for k in sorted(b.keys, key=lambda k: k.x) if k.row == r))
    print("glow:", " ".join(f"({g.x:.0f},{g.y:.0f})led{g.led[0]}" for g in b.glow))
