# SPDX-License-Identifier: GPL-3.0-or-later
"""Switch board routing (SWB-009: no manual routing), on the board written by pcb.py.

Layers: F.Cu (switch side, only the switches' holes) carries the straight lines between the key rows,
In1.Cu is a solid GND plane, In2.Cu and B.Cu (parts) take everything the maze router finds.

1. Structured lines (locked), per key row, in the band between this row's LEDs and the next row's sockets:
   y + 7.6 mm   the row's own LED anode line (SW), 0.4 mm
   y + 8.6 mm   the matrix row (ROWn), 0.2 mm
   y + 9.4 / 10.1 / 10.8 mm  further SW lines used in this row (spare lines: wide rows, underglow)
   Each diode cathode and LED anode drops straight down on B.Cu to a via on its line. A line segment between two
   vias is drawn only where it keeps clear of every hole; the maze router closes the rest.
2. GND fan-out: a via beside every bottom-side GND pad (In1 plane), then GND pours on F and B.
3. Everything still open: hardware/tools/maze.py (grid A*, PathFinder negotiation) on F.Cu, In2.Cu and B.Cu.
"""
from __future__ import annotations

import json
import math
import os
import pathlib
import re
import subprocess
import sys
import tempfile

import pcbnew

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hardware" / "tools"))
import maze  # noqa: E402

from pcb import MB, ML, OX, OY, mm  # noqa: E402

LINE_OWN, LINE_ROW, LINE_SPARE = 7.6, 8.6, (9.4, 10.1, 10.8)
# Mixed routing (owner's choice, D-66): with KO_ROUTE_KEYS=1 only the key field is routed (switch -> diode, row
# and column lines between keys, the LED data chain and the LED / capacitor power vias); every connection that
# ends at a control part (registers, pull-downs, KEY_INT diodes, LED buffer, EEPROM, port B, core contacts) is
# left for the owner to route by hand.
KEYS_ONLY = os.environ.get("KO_ROUTE_KEYS") == "1"


def dup(item):
    """A copy of a board item with new (seeded) UUIDs. KiCad 10 tracks take no argument, footprints and some other
    items take one (add_to_parent); a copy of the removed object, because re-adding the object itself crashes."""
    try:
        d = item.Duplicate(False)
    except TypeError:
        d = item.Duplicate()
    return d.Cast() if hasattr(d, "Cast") else d


def hand_refs(board) -> set:
    """Parts the owner routes by hand: every U, R and J, the BAT54C KEY_INT diodes and the capacitors on VLOGIC."""
    out = set()
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        nets = {p.GetNetname() for p in fp.Pads()}
        if ref[0] in "URJ" or fp.GetValue().startswith("BAT54") or (ref.startswith("C") and "VLOGIC" in nets):
            out.add(ref)
    return out


def to_hand(item, hand: set) -> bool:
    """A DRC item at one of the owner's parts: named in its description, or (drc_unconnected) in its piece."""
    m = re.search(r" of (\S+)", item["description"])
    return bool(m and m.group(1) in hand) or bool(hand & set(item.get("refs", ())))
LAYER = {"F.Cu": 0, "B.Cu": 1}                 # In2 stays a whole LED_5V plane: the maze routes on F and B
KLAYER = [pcbnew.F_Cu, pcbnew.B_Cu]
VIA = (0.6, 0.3)


def P(x, y):
    return pcbnew.VECTOR2I(mm(OX + x), mm(OY + y))


class Copper:
    def __init__(self, board):
        self.b = board
        self.holes = []                    # (x, y, r) of every hole, board mm; LED holes as two circles
        for fp in board.GetFootprints():
            for p in fp.Pads():
                if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                    c = p.GetPosition()
                    x, y = pcbnew.ToMM(c.x) - OX, pcbnew.ToMM(c.y) - OY
                    w, h = pcbnew.ToMM(p.GetDrillSize().x), pcbnew.ToMM(p.GetDrillSize().y)
                    if abs(w - h) < 1e-3:
                        self.holes.append((x, y, w / 2))
                    else:                  # vertical slot (LED light hole)
                        r = min(w, h) / 2
                        for t in (-1, 0, 1):
                            self.holes.append((x, y + t * (max(w, h) / 2 - r), r))
        self.rects = []                            # LED cut-outs (board mm): x0, y0, x1, y1
        for fp in board.GetFootprints():
            if "SK6812" in fp.GetFPID().GetLibItemName().wx_str():
                c = fp.GetPosition()
                x, y = pcbnew.ToMM(c.x) - OX, pcbnew.ToMM(c.y) - OY
                self.rects.append((x - 1.7, y - 1.5, x + 1.7, y + 1.5))
        for t in board.GetTracks():                # vias already placed block lines too
            if t.GetClass() == "PCB_VIA":
                c = t.GetPosition()
                self.holes.append((pcbnew.ToMM(c.x) - OX, pcbnew.ToMM(c.y) - OY, 0.3 - 0.12))

    def clear(self, a, c, hw, gap=0.27) -> bool:
        ax, ay = a
        cx, cy = c
        dx, dy = cx - ax, cy - ay
        ll = dx * dx + dy * dy
        for hx, hy, r in self.holes:
            t = 0 if ll == 0 else max(0.0, min(1.0, ((hx - ax) * dx + (hy - ay) * dy) / ll))
            if math.hypot(ax + t * dx - hx, ay + t * dy - hy) < r + hw + gap:
                return False
        steps = max(1, int(math.sqrt(ll) / 0.1))
        m = hw + 0.31
        for x0, y0, x1, y1 in self.rects:
            for i in range(steps + 1):
                px, py = ax + dx * i / steps, ay + dy * i / steps
                if x0 - m < px < x1 + m and y0 - m < py < y1 + m:
                    return False
        return True

    def track(self, net, layer, a, c, w, lock=True):
        t = pcbnew.PCB_TRACK(self.b)
        t.SetStart(P(*a))
        t.SetEnd(P(*c))
        t.SetWidth(mm(w))
        t.SetLayer(layer)
        t.SetNet(net)
        t.SetLocked(lock)
        self.b.Add(t)

    def via(self, net, x, y, lock=True):
        v = pcbnew.PCB_VIA(self.b)
        v.SetPosition(P(x, y))
        v.SetWidth(mm(VIA[0]))
        v.SetDrill(mm(VIA[1]))
        v.SetNet(net)
        v.SetLocked(lock)
        self.b.Add(v)


def add_route(cu, board, net, segs, vias, hw, lock=False):
    """Router result -> tracks and vias (page mm). A via within 0.7 mm of a via the net already has is not
    drilled again: the tracks that end at it are extended to the existing via instead (hole-to-hole rule)."""
    have = [(pcbnew.ToMM(t.GetPosition().x), pcbnew.ToMM(t.GetPosition().y)) for t in board.GetTracks()
            if t.GetClass() == "PCB_VIA" and t.GetNetCode() == net.GetNetCode()]
    moved = {}
    for x, y in vias:
        near = [h for h in have if math.hypot(h[0] - x, h[1] - y) < 0.7]
        if near:
            moved[(round(x, 4), round(y, 4))] = near[0]
        else:
            cu.via(net, x - OX, y - OY, lock=lock)
            have.append((x, y))
    for layer, pts in segs:
        for p0, p1 in zip(pts, pts[1:]):
            cu.track(net, KLAYER[layer], (p0[0] - OX, p0[1] - OY), (p1[0] - OX, p1[1] - OY), 2 * hw, lock=lock)
        for p in (pts[0], pts[-1]):
            q = moved.get((round(p[0], 4), round(p[1], 4)))
            if q and q != tuple(p):
                cu.track(net, KLAYER[layer], (p[0] - OX, p[1] - OY), (q[0] - OX, q[1] - OY), 2 * hw, lock=lock)


def pad_xy(board, ref, num):
    fp = board.FindFootprintByReference(ref)
    p = next(p for p in fp.Pads() if p.GetNumber() == num)
    c = p.GetPosition()
    return pcbnew.ToMM(c.x) - OX, pcbnew.ToMM(c.y) - OY, p.GetNet()


def structured(board, b) -> int:
    """Rows and the LED data chain as straight lines on F.Cu, LED power on vias beside the pads (D-58).

    Per key (centre x, y; LED at y + 4.7): diode cathode -> via at (x + 7.6, y + 8.6) on the row line;
    data pads drop to vias at (+-2.7, y + 2.9) (upper pad) or (+-2.7, y + 6.6) (lower pad); a hop to the next LED
    of the row runs along y + 6.6 and turns up at the upper pad's via; VDD and GND pads get vias at
    (-4.0, y + 3.95) and (+4.0, y + 5.45). Segments that would come near a hole or cut-out are left to the maze."""
    cu = Copper(board)
    n = 0
    for r in range(b.rows):
        keys = [k for k in b.keys if k.row == r]
        row_cy = min(k.y for k in keys)
        line = [k for k in sorted(keys, key=lambda k: k.x) if abs(k.y - row_cy) < 1.0]
        yrow = MB + row_cy
        xs = []
        for k in line:
            x, y, net = pad_xy(board, f"D{100 + k.ref}", "1")              # diode cathode
            cu.track(net, pcbnew.B_Cu, (x, y), (x, yrow + LINE_ROW), 0.2)
            cu.via(net, x, yrow + LINE_ROW)
            xs.append((x, net))
            n += 2
        for (x0, net), (x1, _) in zip(xs, xs[1:]):
            if cu.clear((x0, yrow + LINE_ROW), (x1, yrow + LINE_ROW), 0.1):
                cu.track(net, pcbnew.F_Cu, (x0, yrow + LINE_ROW), (x1, yrow + LINE_ROW), 0.2)
                n += 1
    # LED pads: data vias, power vias
    data_via = {}                                                         # (ref, pad) -> via (x, y)
    for k in b.keys:
        if not k.led:
            continue
        ref = f"D{300 + k.ref}"
        cy = MB + k.y
        for num in ("1", "2", "3", "4"):
            x, y, net = pad_xy(board, ref, num)
            right = x > ML + k.x
            if num in ("2", "4"):                                         # DIN, DOUT
                vy = cy + (2.9 if y < cy + 4.7 else 6.6)
                v = (x, vy)
                data_via[(ref, num)] = v
            else:                                                         # GND, VDD
                v = (x + (1.3 if right else -1.3), y)
            cu.track(net, pcbnew.B_Cu, (x, y), v, 0.3 if num in ("1", "3") else 0.2)
            cu.via(net, *v)
            n += 2
    # the LED's 100 nF: LED_5V and GND vias beside its pads (y + 7.3, between the data line and the row line)
    for k in b.keys:
        if not k.led:
            continue
        ref = f"C{300 + k.ref}"
        for num in ("1", "2"):
            x, y, net = pad_xy(board, ref, num)
            v = (x + (0.8 if x > ML + k.x else -0.8), y)
            cu.track(net, pcbnew.B_Cu, (x, y), v, 0.3)
            cu.via(net, *v)
            n += 2
    # data hops between neighbours of one row (same nominal line)
    order = sorted((k for k in b.keys if k.led), key=lambda k: k.led[0])
    for a, c in zip(order, order[1:]):
        if a.row != c.row or abs(a.y - c.y) > 0.5:
            continue
        ra, rc = f"D{300 + a.ref}", f"D{300 + c.ref}"
        p_out, p_in = data_via[(ra, "4")], data_via[(rc, "2")]
        net = pad_xy(board, ra, "4")[2]
        y_low = MB + a.y + 6.6
        pts = [p_out] + ([(p_out[0], y_low)] if p_out[1] < y_low - 0.01 else []) \
            + ([(p_in[0], y_low)] if p_in[1] < y_low - 0.01 else []) + [p_in]
        if all(cu.clear(u, v_, 0.1) for u, v_ in zip(pts, pts[1:])):
            for u, v_ in zip(pts, pts[1:]):
                if u != v_:
                    cu.track(net, pcbnew.F_Cu, u, v_, 0.2)
                    n += 1
    return n


def qfn_fanout(board) -> int:
    """LED driver: every signal pad gets a 0.15 mm track straight out past its pad, then a diagonal to its own via
    on a ring 4.6 mm outside the pad row, the vias spread to twice the pad pitch (0.8 mm) so a track fits between
    neighbours further out. Pad rows at 0.4 mm pitch leave no room for the grid router to find these escapes."""
    cu = Copper(board)
    n = 0
    for fp in board.GetFootprints():
        if not fp.GetReference().startswith("U2") or len(fp.Pads()) < 60:
            continue
        c = fp.GetPosition()
        cx, cy = pcbnew.ToMM(c.x) - OX, pcbnew.ToMM(c.y) - OY
        for p in fp.Pads():
            net = p.GetNet()
            name = net.GetNetname()
            if not p.GetNumber() or name in ("GND", "") or name.startswith("unconnected"):
                continue
            q = p.GetPosition()
            px, py = pcbnew.ToMM(q.x) - OX - cx, pcbnew.ToMM(q.y) - OY - cy
            if abs(abs(px) - 3.395) < 0.05:          # left / right side
                ox, t = (1 if px > 0 else -1), py
                a = (cx + ox * 4.0, cy + t)
                v = (cx + ox * 8.0, cy + 2 * t)
            elif abs(abs(py) - 3.395) < 0.05:        # top / bottom side
                oy, t = (1 if py > 0 else -1), px
                a = (cx + t, cy + oy * 4.0)
                v = (cx + 2 * t, cy + oy * 8.0)
            else:
                continue
            cu.track(net, pcbnew.B_Cu, (cx + px, cy + py), a, 0.15)
            cu.track(net, pcbnew.B_Cu, a, v, 0.15)
            cu.via(net, *v)
            n += 1
    return n


def gnd_fanout(board, router) -> int:
    """A via within 1.6 mm of every bottom-side SMD GND pad, on a free spot, with a 0.3 mm stub."""
    planes = {board.FindNet("GND").GetNetCode(): board.FindNet("GND")}
    if board.FindNet("LED_5V") is not None:
        planes[board.FindNet("LED_5V").GetNetCode()] = board.FindNet("LED_5V")
    bv = router.base_via(VIA[0] / 2, VIA[1])
    bt = router.base_track(0.15)
    placed = [(pcbnew.ToMM(t.GetPosition().x) - OX, pcbnew.ToMM(t.GetPosition().y) - OY) for t in board.GetTracks()
              if t.GetClass() == "PCB_VIA"]
    placed_stubs = []

    def seg_pt(ax, ay, bx, by, qx, qy):                 # distance from via q to stub a-b
        dx_, dy_ = bx - ax, by - ay
        ll_ = dx_ * dx_ + dy_ * dy_
        t_ = 0 if ll_ == 0 else max(0.0, min(1.0, ((qx - ax) * dx_ + (qy - ay) * dy_) / ll_))
        return math.hypot(ax + t_ * dx_ - qx, ay + t_ * dy_ - qy)
    cu = Copper(board)
    n = 0
    hand = hand_refs(board) if KEYS_ONLY else set()
    for fp in board.GetFootprints():
        if fp.GetReference() in hand:
            continue
        for p in fp.Pads():
            if p.GetNetCode() not in planes or p.GetAttribute() != pcbnew.PAD_ATTRIB_SMD or not p.IsOnLayer(pcbnew.B_Cu):
                continue
            gnd, code = planes[p.GetNetCode()], p.GetNetCode()
            c0 = p.GetPosition()
            if any(t.GetClass() != "PCB_VIA" and t.GetNetCode() == code and (p.HitTest(t.GetStart()) or p.HitTest(t.GetEnd()))
                   for t in board.GetTracks()):
                continue                                                  # already has its via (structured)
            c = p.GetPosition()
            px, py = pcbnew.ToMM(c.x) - OX, pcbnew.ToMM(c.y) - OY
            if p.GetSize().x > mm(4):                      # large pads (exposed pad) get vias inside
                for dx in (-1.2, 0, 1.2):
                    for dy in (-1.2, 0, 1.2):
                        cu.via(gnd, px + dx, py + dy)
                        n += 1
                continue
            done = False
            for d in (0.9, 1.2, 1.6):
                for ang in range(0, 360, 30):
                    vx, vy = px + d * math.cos(math.radians(ang)), py + d * math.sin(math.radians(ang))
                    i, j = router.cell(vx + OX, vy + OY)
                    if not (0 <= i < router.nx and 0 <= j < router.ny):
                        continue
                    if bv[j, i] not in (maze.FREE, code) or any(math.hypot(vx - a, vy - b_) < 0.95 for a, b_ in placed) \
                            or any(seg_pt(*st, vx, vy) < 0.65 for st in placed_stubs):
                        continue
                    steps = 8
                    ok = all(bt[len(KLAYER) - 1][router.cell(OX + px + (vx - px) * s / steps, OY + py + (vy - py) * s / steps)[::-1]]
                             in (maze.FREE, code) for s in range(steps + 1))
                    def seg_d(cx_, cy_):
                        dx_, dy_ = vx - px, vy - py
                        ll_ = dx_ * dx_ + dy_ * dy_
                        t_ = 0 if ll_ == 0 else max(0.0, min(1.0, ((cx_ - px) * dx_ + (cy_ - py) * dy_) / ll_))
                        return math.hypot(px + t_ * dx_ - cx_, py + t_ * dy_ - cy_)
                    ok = ok and all(seg_d(a, b_) >= 0.65 for a, b_ in placed)
                    if ok:
                        cu.track(gnd, pcbnew.B_Cu, (px, py), (vx, vy), 0.3)
                        cu.via(gnd, vx, vy)
                        placed.append((vx, vy))
                        placed_stubs.append((px, py, vx, vy))
                        n += 1
                        done = True
                        break
                if done:
                    break
    return n


def drc_unconnected(pcb: pathlib.Path) -> list:
    """Open connections, in kicad-cli's JSON shape ({"items": [{"description", "pos"}, ...]}), computed here
    rather than taken from kicad-cli: its DRC runs in threads and picks the anchors of an open connection (which
    pad, via or track end) differently on every run, and the routes depend on them. Per signal net the
    connected pieces are found with KiCad's connectivity, then joined by a minimum spanning tree over the
    nearest anchor pairs (pad centres, vias, track ends), ties broken by coordinates: same board, same list.
    Each item also lists the parts of its piece under "refs"."""
    board = pcbnew.LoadBoard(str(pcb))
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    planes = {"GND", "LED_5V"}
    by_net = {}
    for fp in board.GetFootprints():
        for p in fp.Pads():
            if p.GetNetCode() > 0:
                by_net.setdefault(p.GetNetCode(), []).append(("pad", p))
    for t in board.GetTracks():
        if t.GetNetCode() > 0:
            by_net.setdefault(t.GetNetCode(), []).append(("via" if t.GetClass() == "PCB_VIA" else "track", t))
    out = []
    for code in sorted(by_net):
        net = board.FindNet(code).GetNetname()
        if net in planes:
            continue
        members = by_net[code]
        if sum(1 for k, _ in members if k == "pad") < 2:
            continue
        key = {}                                          # item -> index, by position in the member list
        for n, (_k, it) in enumerate(members):
            key[it.m_Uuid.AsString()] = n
        parent = list(range(len(members)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for n, (_k, it) in enumerate(members):
            for o in conn.GetConnectedItems(it):
                m = key.get(o.m_Uuid.AsString())
                if m is not None:
                    parent[find(m)] = find(n)
        groups = {}
        for n in range(len(members)):
            groups.setdefault(find(n), []).append(n)
        if len(groups) < 2:
            continue
        pieces = []
        for root in sorted(groups, key=lambda r: min(groups[r])):
            anchors, refs = [], set()
            for n in groups[root]:
                kind, it = members[n]
                if kind == "pad":
                    fp = it.GetParentFootprint()
                    refs.add(fp.GetReference())
                    c = it.GetPosition()
                    if it.GetAttribute() == pcbnew.PAD_ATTRIB_PTH:
                        d = f"PTH pad {it.GetNumber()} [{net}] of {fp.GetReference()}"
                    else:
                        d = f"Pad {it.GetNumber()} [{net}] of {fp.GetReference()} on " \
                            f"{'B.Cu' if it.IsOnLayer(pcbnew.B_Cu) else 'F.Cu'}"
                    anchors.append((c.x, c.y, 0, d))
                elif kind == "via":
                    c = it.GetPosition()
                    anchors.append((c.x, c.y, 1, f"Via [{net}] on F.Cu - B.Cu"))
                else:
                    d = f"Track [{net}] on {it.GetLayerName()}, length {pcbnew.ToMM(it.GetLength()):.4f} mm"
                    for c in (it.GetStart(), it.GetEnd()):
                        anchors.append((c.x, c.y, 2, d))
            pieces.append((sorted(set(anchors)), sorted(refs)))
        edges = []
        for i in range(len(pieces)):
            for j in range(i + 1, len(pieces)):
                best = min(((ax - bx) ** 2 + (ay - by) ** 2, (ax, ay, ak, ad), (bx, by, bk, bd))
                           for ax, ay, ak, ad in pieces[i][0] for bx, by, bk, bd in pieces[j][0])
                edges.append((best[0], i, j, best[1], best[2]))
        edges.sort()
        tree = list(range(len(pieces)))

        def top(i):
            while tree[i] != i:
                i = tree[i]
            return i
        for _d, i, j, ea, eb in edges:
            if top(i) == top(j):
                continue
            tree[top(i)] = top(j)
            out.append({"items": [
                {"description": ea[3], "pos": {"x": pcbnew.ToMM(ea[0]), "y": pcbnew.ToMM(ea[1])}, "refs": pieces[i][1]},
                {"description": eb[3], "pos": {"x": pcbnew.ToMM(eb[0]), "y": pcbnew.ToMM(eb[1])}, "refs": pieces[j][1]}]})
    return out


def ends(item, board=None):
    """Start/goal points of a DRC item; for a track also the vias of its net within 10 mm (a fan-out track
    starts in a pad row too tight for the grid; its via is the way out)."""
    d = item["description"]
    if board is not None and d.startswith("Track [") and "[" in d:
        net = board.FindNet(d.split("[", 1)[1].split("]", 1)[0])
        x, y = item["pos"]["x"], item["pos"]["y"]
        extra = []
        for t in board.GetTracks():
            if t.GetClass() == "PCB_VIA" and net is not None and t.GetNetCode() == net.GetNetCode():
                c = t.GetPosition()
                vx, vy = pcbnew.ToMM(c.x), pcbnew.ToMM(c.y)
                if math.hypot(vx - x, vy - y) < 10.0:
                    extra += [(vx, vy, li) for li in range(len(KLAYER))]
        if extra:
            return ends(item) + extra
    x, y = item["pos"]["x"], item["pos"]["y"]           # KiCad page mm, as the router works in
    if " of J1" in d:                                   # castellated contact: start inside its copper, off the edge
        return [(x - 0.6, y, li) for li in range(len(KLAYER))]     # middle of the 1.0 mm copper (D-62)
    if "PTH pad" in d or d.startswith("Via"):
        return [(x, y, li) for li in range(len(KLAYER))]
    for name, li in LAYER.items():
        if f"on {name}" in d:
            return [(x, y, li)]
    return [(x, y, li) for li in range(len(KLAYER))]


def end_pair(a, c, board):
    """Start and goal points of an open connection. ends() adds the net's vias within 10 mm of a track end, and
    both ends of one connection can get the same via: the search then starts on its goal, "routes" nothing and the
    connection stays open round after round (D-76). Points on both lists are dropped from both."""
    ea, ec = ends(a, board), ends(c, board)
    both = set(ea) & set(ec)
    if both:
        ea = [q for q in ea if q not in both] or ends(a)
        ec = [q for q in ec if q not in both] or ends(c)
    return ea, ec


def half_width(board, net: str, ends_desc: str) -> float:
    if net == "VBUS_B":
        # the USBLC6 supply pin (U1) only senses VBUS: a thin stub; the receptacle and contacts carry 3 A
        if " of U1 " in ends_desc:
            return 0.125
        # the receptacle's two VBUS pin pairs are joined in every USB-C plug: the link between them carries little
        return 0.15 if ends_desc.count(" of J2 ") == 2 else 0.3
    if "USB_B_D" in net:          # hierarchical name "/Core and port B/USB_B_D…": the maze only joins the receptacle
        return 0.1                # to U1 (0.5 mm pin pitch): 0.2 mm; the 90 ohm run is fixed in usb_b_pair (D-74)
    if net == "LED_5V":
        return 0.15
    if "_SW" in net:
        return 0.125
    return 0.1


VBUS_TRUNK = 1.8      # mm, F.Cu, 1 oz: 3 A over the 320 mm back band of a 75 % board drops 0.26 V, about 6 K rise
VBUS_LEG = 1.2        # mm, F.Cu, the short legs at the receptacle (D-73)


def vbus_b(board) -> int:
    """Port B's supply as fixed copper before the maze (3 A, SWB-015): every signal of port B and the scan bus
    crowds the back band, and a 0.6 mm VBUS track found no way through it once they were routed.
    - each VBUS pad pair of the receptacle J2: a 0.6 mm stub straight back (towards the user) to two vias,
      0.9 mm and 1.85 mm behind the pad row (1.5 A per pad pair, 0.75 A per via);
    - a 1.2 mm leg on F.Cu joins the first vias and passes behind the receptacle's shell leg; the 1.8 mm trunk
      runs along the back band, its back edge 0.25 mm in front of the ESD arrays' pin-5 row, to the core
      contacts 2 and 3 (J1), ending 0.35 mm from the board edge on the contacts' copper (D-70, D-73);
    - the D+/D- ESD array's supply pin (U1 pin 5) gets a via beside the pin and a stub to the trunk (it only
      senses VBUS); the CC diodes U2 have no VBUS pin (D-76)."""
    cu = Copper(board)
    j2 = board.FindFootprintByReference("J2")
    net = next(p.GetNet() for p in j2.Pads() if p.GetNetname() == "VBUS_B")
    pads = sorted({(round(pcbnew.ToMM(p.GetPosition().x) - OX, 3), round(pcbnew.ToMM(p.GetPosition().y) - OY, 3),
                    pcbnew.ToMM(p.GetSize().y)) for p in j2.Pads() if p.GetNetname() == "VBUS_B"})
    shell = max(pcbnew.ToMM(p.GetPosition().x) - OX + pcbnew.ToMM(p.GetSize().x) / 2
                for p in j2.Pads() if p.HasHole() and p.GetNetname() == "GND")
    vias = []
    n = 0
    for x, y, h in pads:
        vy = y + h / 2 + 0.9
        cu.track(net, pcbnew.B_Cu, (x, y), (x, vy + 0.95), 0.6)
        cu.via(net, x, vy)
        cu.via(net, x, vy + 0.95)
        cu.track(net, pcbnew.F_Cu, (x, vy), (x, vy + 0.95), 0.6)
        vias.append((x, vy))
        n += 4
    ux, uy, _ = pad_xy(board, "U1", "5")
    yt = uy + 0.25 + VBUS_TRUNK / 2                          # trunk centre line
    xs = shell + 0.2 + VBUS_LEG / 2                          # 0.2 mm beside the shell leg's pad
    j1 = [pad_xy(board, "J1", c)[:2] for c in ("2", "3")]
    xj = j1[0][0] - 0.625                                    # contacts' copper, 0.325 mm from the board edge
    for a, c in zip(vias + [(xs, vias[-1][1])], vias[1:] + [(xs, vias[-1][1]), (xs, yt)]):
        cu.track(net, pcbnew.F_Cu, a, c, VBUS_LEG)
        n += 1
    xt = shell + 0.2 + VBUS_TRUNK / 2                        # trunk start, its round end clear of the shell leg
    cu.track(net, pcbnew.F_Cu, (xt, yt), (j1[0][0] - 0.35 - VBUS_TRUNK / 2, yt), VBUS_TRUNK)
    cu.track(net, pcbnew.F_Cu, (xj, j1[0][1]), (xj, j1[1][1]), 0.6)
    n += 2
    px, py, gnd = pad_xy(board, "U1", "2")                    # ESD ground pins: their plane via is reserved here,
    cu.track(gnd, pcbnew.B_Cu, (px, py), (px + 0.97, py - 0.26), 0.3)   # before the maze can take the spot (D-73)
    cu.via(gnd, px + 0.97, py - 0.26)
    px, py, gnd = pad_xy(board, "U2", "3")                    # CC diodes (SOT-23): GND pin 3 sits where a USBLC6
    cu.track(gnd, pcbnew.B_Cu, (px, py), (px + 1.11, py - 0.26), 0.3)   # has its VBUS pin; via outside the pin,
    cu.via(gnd, px + 1.11, py - 0.26)                         # 0.21 mm clear of the VBUS_B trunk on F.Cu (D-76)
    n += 4
    for ref in ("U1",):
        px, py, _ = pad_xy(board, ref, "5")
        vx = px + 1.11
        cu.track(net, pcbnew.B_Cu, (px, py), (vx, py), 0.3)
        cu.via(net, vx, py)
        cu.track(net, pcbnew.F_Cu, (vx, py), (vx, yt), 0.6)
        n += 3
    return n


def usb_b_pair(board) -> int:
    """Port B's data lines as a fixed pair before the maze (SWB-015: differential pair, Full Speed): 0.3 mm lines,
    0.25 mm apart, on F.Cu over the In1 ground plane, D- on the row of core contact 5 and D+ just in front (D-73).
    With the F.Cu ground pour 0.25 mm beside the pair this is 90 ohm on JLC04161H-7628 by JLCPCB's calculator
    (coplanar differential pair: 0.306 mm for 90 ohm; 0.2 mm gave about 108 ohm, D-74). The B.Cu escapes under
    U1 stay 0.2 mm (a few mm between the ESD pins).
    - from the ESD array U1 (pins 6 = D-, 4 = D+) both lines cross under the VBUS_B trunk on B.Cu and rise through
      a via each; D+ passes between U1 and U2 so that D- runs behind D+, the order of the core contacts;
    - the 2.3 mm between trunk and pair stay free for plane vias and for lines crossing the band;
    - D- runs straight into contact 5; D+ steps 45 degrees into contact 6 for the last 3 mm."""
    cu = Copper(board)
    dnx, dny, dn = pad_xy(board, "U1", "6")
    dpx, dpy, dp = pad_xy(board, "U1", "4")
    x5, y5, _ = pad_xy(board, "J1", "5")
    _, y6, _ = pad_xy(board, "J1", "6")
    w, pitch, esc = 0.3, 0.55, 0.2
    y_dn, y_dp = y5, y5 + pitch
    xd = dpx + 2.16                                         # D+ channel between U1 and U2
    xe = x5 - 0.5                                           # ends on the contacts' copper, 0.4 mm from the edge
    xj = x5 - 3.0 - (y6 - y_dp)                             # D+ leaves the pair here
    cu.track(dn, pcbnew.B_Cu, (dnx, dny), (dnx, y_dn), esc)
    cu.via(dn, dnx, y_dn)
    cu.track(dn, pcbnew.F_Cu, (dnx, y_dn), (xe, y_dn), w)
    yv = y_dp + 0.65
    cu.track(dp, pcbnew.B_Cu, (dpx, dpy), (xd, dpy), esc)
    cu.track(dp, pcbnew.B_Cu, (xd, dpy), (xd, yv), esc)
    cu.via(dp, xd, yv)
    pts = [(xd, yv), (xd + yv - y_dp, y_dp), (xj, y_dp), (xj + y6 - y_dp, y6), (xe, y6)]
    for a, c in zip(pts, pts[1:]):
        cu.track(dp, pcbnew.F_Cu, a, c, w)
    return 3 + 3 + 4


def route(board_path: pathlib.Path, b, iters=15, workers=None) -> None:
    board = pcbnew.LoadBoard(str(board_path))
    print(f"  structured lines: {structured(board, b)} items")
    print(f"  VBUS_B: {vbus_b(board)} items")
    print(f"  USB_B pair: {usb_b_pair(board)} items")
    bb = board.GetBoardEdgesBoundingBox()
    box = (pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop()), pcbnew.ToMM(bb.GetRight()), pcbnew.ToMM(bb.GetBottom()))
    r0 = maze.Router(board, box, KLAYER, clearance=0.18, hole_clearance=0.28)
    print(f"  GND fan-out: {gnd_fanout(board, r0)} vias")
    pcbnew.SaveBoard(str(board_path), board)

    items = drc_unconnected(board_path)
    conns, nets = [], []
    hand = hand_refs(board) if KEYS_ONLY else set()
    for it in items:
        a, c = it["items"][0], it["items"][1]
        net = a["description"].split("[", 1)[1].split("]", 1)[0] if "[" in a["description"] else ""
        if not net or net in ("GND", "LED_5V"):
            continue
        if to_hand(a, hand) or to_hand(c, hand):
            continue
        ni = board.FindNet(net)
        if ni is None:
            continue
        hw = half_width(board, net, a["description"] + c["description"])
        conns.append((ni.GetNetCode(), *end_pair(a, c, board), hw, VIA[0] / 2, VIA[1]))
        nets.append(net)
    print(f"  maze: {len(conns)} connections")
    board = pcbnew.LoadBoard(str(board_path))
    r = maze.Router(board, box, KLAYER, clearance=0.22, hole_clearance=0.36, edge=0.36)
    neg = maze.Negotiator(r)
    paths = neg.run(conns, iters=iters, workers=workers or os.cpu_count(), max_nodes=4_000_000,
                    log=lambda s: print(s, flush=True))
    bad = neg.conflicts(conns, {})
    keep = [cid for cid, path in sorted(paths.items()) if path and cid not in bad]

    def raw(path):
        segs, vias = [], []
        for run in maze._runs(path):
            if run[0] == "seg":
                segs.append((run[2], [run[1][0], run[1][1]]))
            else:
                vias.append(run[1])
        return segs, vias
    for cid in keep:                       # every kept route in the router's maps first ...
        s_, v_ = raw(paths[cid])
        r.add(cid, conns[cid][0], s_, v_, conns[cid][3], conns[cid][4], conns[cid][5])
    cu = Copper(board)
    done = 0
    for cid in keep:                       # ... so each string-pulled shortcut keeps clear of all the others
        code, hw = conns[cid][0], conns[cid][3]
        net = board.FindNet(nets[cid])
        segs, vias = r.simplify(paths[cid], code, hw)
        r.add(cid, code, segs, vias, hw, conns[cid][4], conns[cid][5])
        add_route(cu, board, net, segs, vias, hw)
        done += 1
    print(f"  maze: {done} of {len(conns)} routed, {len(bad)} in conflict, "
          f"{sum(1 for c in range(len(conns)) if c not in paths)} not found")
    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())
    pcbnew.SaveBoard(str(board_path), board)
    pcbnew.SaveBoard(str(board_path), board)
    del board, r, neg, paths                     # the steps below run in child processes: free the grid maps first
    import gc
    gc.collect()
    finish(board_path)


def search_limit(ea, ec, margin=40.0, pitch=0.05) -> int:
    """Node budget of one clean-up search: two layers of the end points' box plus the margin, at least 8 million
    (a fixed 8 million ran out on the 75 % board's 200 mm KEY_INT line to the core contacts, D-68)."""
    xs = [p[0] for p in ea + ec]
    ys = [p[1] for p in ea + ec]
    cells = ((max(xs) - min(xs) + 2 * margin) / pitch) * ((max(ys) - min(ys) + 2 * margin) / pitch)
    return int(max(8_000_000, 2 * cells))


def cleanup(board_path: pathlib.Path, box) -> int:
    """Connections the negotiation left open, routed one after another on the finished board."""
    items = drc_unconnected(board_path)
    board = pcbnew.LoadBoard(str(board_path))
    r = maze.Router(board, box, KLAYER, clearance=0.22, hole_clearance=0.36, edge=0.36)
    cu = Copper(board)
    n = 0
    failed = []
    hand = hand_refs(board) if KEYS_ONLY else set()
    for k, it in enumerate(items):
        a, c = it["items"][0], it["items"][1]
        net = a["description"].split("[", 1)[1].split("]", 1)[0] if "[" in a["description"] else ""
        if not net or net in ("GND", "LED_5V") or board.FindNet(net) is None:
            continue
        if to_hand(a, hand) or to_hand(c, hand):
            continue
        ni = board.FindNet(net)
        hw = half_width(board, net, a["description"] + c["description"])
        ea, ec = end_pair(a, c, board)
        path, _ = r.route(ni.GetNetCode(), ea, ec, hw, VIA[0] / 2, VIA[1], margin=40,
                          max_nodes=search_limit(ea, ec))
        if not path:
            failed.append((k, ni, ea, ec, hw))
            continue
        segs, vias = r.simplify(path, ni.GetNetCode(), hw)
        r.add(100000 + k, ni.GetNetCode(), segs, vias, hw, VIA[0] / 2, VIA[1])
        add_route(cu, board, ni, segs, vias, hw)
        n += 1
    if failed:
        n += rip_up(board, box, failed, hand)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(str(board_path), board)
    return n


RIP_KEEP = []                                    # removed items stay referenced (freeing them crashes pcbnew)


def rip_up(board, box, failed, hand) -> int:
    """Connections that found no way: other nets' router tracks (unlocked, not at the owner's parts) within
    1.2 mm of their ends are taken out, the walled-in connection is routed first, and the next clean-up round
    routes the nets that were taken out (as the core's --repair does). Returns the connections routed."""
    def seg_d(t, x, y):
        a, b = t.GetStart(), t.GetEnd()
        ax, ay, bx, by = pcbnew.ToMM(a.x), pcbnew.ToMM(a.y), pcbnew.ToMM(b.x), pcbnew.ToMM(b.y)
        dx, dy = bx - ax, by - ay
        ll = dx * dx + dy * dy
        u = 0 if ll == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / ll))
        return math.hypot(ax + u * dx - x, ay + u * dy - y)
    hand_codes = {p.GetNetCode() for fp in board.GetFootprints() if fp.GetReference() in hand for p in fp.Pads()}
    plane = {board.FindNet(n).GetNetCode() for n in ("GND", "LED_5V") if board.FindNet(n) is not None}
    codes = {ni.GetNetCode() for _, ni, _, _, _ in failed}
    pts = [(x, y) for _, _, ea, ec, _ in failed for (x, y, _l) in ea + ec]
    gone = [t for t in board.GetTracks() if not t.IsLocked() and t.GetNetCode() not in codes | plane | hand_codes
            and any(seg_d(t, x, y) < 1.2 for x, y in pts)]
    if not gone:
        return 0
    for t in gone:
        board.Remove(t)
        RIP_KEEP.append(t)
    r = maze.Router(board, box, KLAYER, clearance=0.22, hole_clearance=0.36, edge=0.36)
    cu = Copper(board)
    n = 0
    for k, ni, ea, ec, hw in failed:
        path, _ = r.route(ni.GetNetCode(), ea, ec, hw, VIA[0] / 2, VIA[1], margin=40, max_nodes=search_limit(ea, ec))
        if not path:
            continue
        segs, vias = r.simplify(path, ni.GetNetCode(), hw)
        r.add(200000 + k, ni.GetNetCode(), segs, vias, hw, VIA[0] / 2, VIA[1])
        add_route(cu, board, ni, segs, vias, hw)
        n += 1
    if n == 0:                                   # nothing gained: put the other nets' tracks back
        for t in gone:
            board.Add(dup(t))
        return 0
    print(f"  rip-up: {len(gone)} tracks of other nets taken out for {n} walled-in connections", flush=True)
    return n + len(gone)


BAD = ("clearance", "shorting_items", "hole_to_hole", "holes_co_located", "tracks_crossing", "copper_edge_clearance",
       "hole_clearance")


def drc_violations(pcb: pathlib.Path) -> list:
    out = pathlib.Path(tempfile.mkdtemp()) / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error", "-o", str(out), str(pcb)],
                   capture_output=True)
    viol = [v for v in json.loads(out.read_text()).get("violations", []) if v["type"] in BAD]
    return sorted(viol, key=lambda v: [v["type"]] + [(i["description"], i["pos"]["x"], i["pos"]["y"]) for i in v["items"]])


def legalize(board_path: pathlib.Path) -> int:
    """Remove every router-made (unlocked) route that takes part in a DRC violation: the offending track or via
    and the unlocked copper of its net connected to it, up to pads and locked lines. cleanup() routes it again
    one connection at a time, against exact maps."""
    viol = drc_violations(board_path)
    board = pcbnew.LoadBoard(str(board_path))
    tracks = [t for t in board.GetTracks() if not t.IsLocked()]
    hit = set()
    for v in viol:
        for it in v["items"]:
            q = pcbnew.VECTOR2I(int(round(it["pos"]["x"] * 1e6)), int(round(it["pos"]["y"] * 1e6)))
            for t in tracks:
                if t.HitTest(q, 30000):
                    hit.add(t.m_Uuid.AsString())
    if not hit:
        return 0
    by_id = {t.m_Uuid.AsString(): t for t in tracks}

    def ends_of(t):
        if t.GetClass() == "PCB_VIA":
            return [t.GetPosition()]
        return [t.GetStart(), t.GetEnd()]
    pads = [p.GetPosition() for fp in board.GetFootprints() for p in fp.Pads()]

    def node(p, net):                      # a point where the removal stops: pad, locked copper or a branch
        if any((p - q).EuclideanNorm() < 20000 for q in pads):
            return True
        deg = sum(1 for o in tracks if o.GetNetCode() == net and any((p - e).EuclideanNorm() < 20000 for e in ends_of(o)))
        return deg > 2
    todo, gone = list(hit), set()
    while todo:
        u = todo.pop()
        if u in gone:
            continue
        gone.add(u)
        t = by_id[u]
        for p in ends_of(t):
            if t.GetClass() != "PCB_VIA" and node(p, t.GetNetCode()):
                continue
            for o in tracks:
                ou = o.m_Uuid.AsString()
                if ou not in gone and o.GetNetCode() == t.GetNetCode() and any(
                        (p - e).EuclideanNorm() < 20000 for e in ends_of(o)):
                    todo.append(ou)
    for u in gone:
        board.Remove(by_id[u])
    pcbnew.SaveBoard(str(board_path), board)
    return len(gone)


def prune(board_path: pathlib.Path) -> int:
    """Copper the router no longer uses. A signal via that touches at most one same-net item (track end or pad)
    goes, and so does a track with a free end. Every removal is undone if KiCad's ratsnest then shows more open
    connections, so pruning never opens a connection."""
    board = pcbnew.LoadBoard(str(board_path))
    planes = {n for n in ("GND", "LED_5V") if board.FindNet(n) is not None}
    pads = [p for fp in board.GetFootprints() for p in fp.Pads()]

    def unconnected():
        board.BuildConnectivity()
        return board.GetConnectivity().GetUnconnectedCount(True)

    by_net = {}
    for t in board.GetTracks():
        by_net.setdefault(t.GetNetCode(), []).append(t)
    pads_by_net = {}
    for p in pads:
        pads_by_net.setdefault(p.GetNetCode(), []).append(p)

    def near(item, pt):
        """Same-net copper touching pt on the item's layer (vias reach every layer); a track of the other layer
        crossing there does not connect, so a stub ending on it counts as free."""
        code, at, layer = item.GetNetCode(), pcbnew.VECTOR2I(pt.x, pt.y), item.GetLayer()
        return (sum(1 for t in by_net.get(code, ()) if t is not item and t.HitTest(at, 0)
                    and (t.GetClass() == "PCB_VIA" or t.GetLayer() == layer))
                + sum(1 for p in pads_by_net.get(code, ()) if p.HitTest(at) and p.IsOnLayer(layer)))

    def layers_at(v):
        at, layers = v.GetPosition(), set()
        for t in by_net.get(v.GetNetCode(), ()):
            if t.GetClass() == "PCB_TRACK" and (t.HitTest(at, 0) or v.HitTest(t.GetStart(), 0) or v.HitTest(t.GetEnd(), 0)):
                layers.add(t.GetLayer())
        for p in pads_by_net.get(v.GetNetCode(), ()):
            if p.HitTest(at):
                layers.update(l for l in (pcbnew.F_Cu, pcbnew.B_Cu) if p.IsOnLayer(l))
        return layers

    def useless(t):
        if t.GetClass() == "PCB_VIA":
            pos = t.GetPosition()
            twin = any(w is not t and w.GetClass() == "PCB_VIA" and w.GetPosition() == pos
                       for w in by_net.get(t.GetNetCode(), ()))
            return twin or len(layers_at(t)) <= 1
        if near(t, t.GetStart()) == 0 or near(t, t.GetEnd()) == 0:
            return True
        return any(w is not t and w.GetClass() == "PCB_TRACK" and w.GetLayer() == t.GetLayer()   # lies on a twin
                   and w.HitTest(t.GetStart(), 0) and w.HitTest(t.GetEnd(), 0) and w.GetWidth() >= t.GetWidth()
                   for w in by_net.get(t.GetNetCode(), ()))

    keep, gone = [], 0                            # removed items stay referenced (freeing them breaks iteration)
    stuck = set()                                 # items put back once are not tried again: every try costs a
                                                  # connectivity rebuild, and retrying them each pass took hours

    def key(t):
        a, c = t.GetStart(), t.GetEnd()
        return (t.GetNetCode(), t.GetClass(), t.GetLayer(), a.x, a.y, c.x, c.y)

    base = unconnected()
    changed = True
    while changed:
        changed = False
        # the proxies in by_net are the only ones compared by identity (each GetTracks() call makes new ones)
        for t in [t for code, lst in sorted(by_net.items()) for t in list(lst) if t.GetNetname() not in planes]:
            if key(t) in stuck or not any(t is w for w in by_net[t.GetNetCode()]) or not useless(t):
                continue
            board.Remove(t)
            keep.append(t)                        # stays referenced either way (freed items crash pcbnew)
            if unconnected() > base:
                twin = dup(t)              # re-adding the removed object itself crashes the save
                board.Add(twin)
                stuck.add(key(t))
                lst = by_net[t.GetNetCode()]
                lst[next(i for i, w in enumerate(lst) if w is t)] = twin
                continue
            by_net[t.GetNetCode()] = [w for w in by_net[t.GetNetCode()] if w is not t]
            gone += 1
            changed = True
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(str(board_path), board)
    return gone


def dangling(board_path: pathlib.Path, rounds=30) -> int:
    """Stubs KiCad's DRC reports with an unconnected end, taken out until there are none. The router's paths are
    joined by overlap, so a spur of several short pieces loses only its last piece per prune pass; here each round
    takes every reported end, and a piece whose removal opens a connection is put back and left alone."""
    gone, keep, stuck = 0, [], set()
    for _ in range(rounds):
        rpt = pathlib.Path(tempfile.mkdtemp()) / "drc.json"
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "-o", str(rpt), str(board_path)],
                       capture_output=True)
        ids = [v["items"][0]["uuid"] for v in json.loads(rpt.read_text())["violations"]
               if v["type"] == "track_dangling" and v["items"][0]["uuid"] not in stuck]
        if not ids:
            break
        board = pcbnew.LoadBoard(str(board_path))
        board.BuildConnectivity()
        base = board.GetConnectivity().GetUnconnectedCount(True)
        n = 0
        for u in sorted(ids):
            t = board.ResolveItem(pcbnew.KIID(u))
            if t is None:
                continue
            t = t.Cast()
            board.Remove(t)
            keep.append(t)
            board.BuildConnectivity()
            if board.GetConnectivity().GetUnconnectedCount(True) > base:
                board.Add(dup(t))
                stuck.add(u)
                continue
            n += 1
        if n == 0:
            break
        gone += n
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        pcbnew.SaveBoard(str(board_path), board)
    RIP_KEEP.extend(keep)
    return gone


def plane_patch(board_path: pathlib.Path) -> int:
    """GND and LED_5V pads on the bottom that the grid fan-out found no via spot for get one from the real
    geometry: a via up to 3 mm away and a stub, 0.2 mm from all other copper (0.15 mm, the board minimum, with a
    0.5 mm via and 0.2 mm stub where the normal via does not fit), holes and the edge."""
    board = pcbnew.LoadBoard(str(board_path))
    codes = {board.FindNet(n).GetNetCode() for n in ("GND", "LED_5V") if board.FindNet(n) is not None}
    hand = hand_refs(board) if KEYS_ONLY else set()
    err = mm(0.005)
    edge = pcbnew.SHAPE_POLY_SET()
    board.GetBoardPolygonOutlines(edge, True)
    tracks = list(board.GetTracks())
    pads = [p for fp in board.GetFootprints() for p in fp.Pads()]
    holes = [p for p in pads if p.HasHole()] + [t for t in tracks if t.GetClass() == "PCB_VIA"]
    n = 0

    def obstacles(code, layer, c, r, clear):
        poly = pcbnew.SHAPE_POLY_SET()
        box = pcbnew.BOX2I(pcbnew.VECTOR2I(c.x - r, c.y - r), pcbnew.VECTOR2I(2 * r, 2 * r))
        for it in tracks + pads:
            if it.GetNetCode() != code and it.IsOnLayer(layer) and it.GetBoundingBox().Intersects(box):
                it.TransformShapeToPolygon(poly, layer, clear, err, pcbnew.ERROR_OUTSIDE)
        for fp in board.GetFootprints():                   # cut-outs drawn inside footprints (LED windows)
            for g in fp.GraphicalItems():
                if g.GetLayer() == pcbnew.Edge_Cuts and g.GetBoundingBox().Intersects(box):
                    g.TransformShapeToPolygon(poly, pcbnew.Edge_Cuts, clear, err, pcbnew.ERROR_OUTSIDE)
        return poly

    def free(shape_fn, poly):
        sp = pcbnew.SHAPE_POLY_SET()
        shape_fn(sp)
        inter = pcbnew.SHAPE_POLY_SET(sp)
        inter.BooleanIntersection(poly)
        return inter.OutlineCount() == 0

    def spot(c, code, clear_mm, via_d, stub_w):
        """Place a via and stub for the pad at c if one fits; True when placed."""
        nonlocal n
        clear = mm(clear_mm)
        obs_b = obstacles(code, pcbnew.B_Cu, c, mm(4), clear)
        obs_f = obstacles(code, pcbnew.F_Cu, c, mm(4), clear)
        for d in (0.8, 1.0, 1.2, 1.5, 1.8, 2.2, 2.6, 3.0):
            for ang in range(0, 360, 15):
                q = pcbnew.VECTOR2I(c.x + mm(d * math.cos(math.radians(ang))), c.y + mm(d * math.sin(math.radians(ang))))
                if any((h.GetPosition() - q).EuclideanNorm() < mm(via_d / 2 + 0.15 + 0.25) for h in holes):
                    continue
                via = pcbnew.PCB_VIA(board)
                via.SetPosition(q)
                via.SetWidth(mm(via_d))
                via.SetDrill(mm(VIA[1]))
                via.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
                via.SetNetCode(code)
                st = pcbnew.PCB_TRACK(board)
                st.SetStart(c)
                st.SetEnd(q)
                st.SetWidth(mm(stub_w))
                st.SetLayer(pcbnew.B_Cu)
                st.SetNetCode(code)
                ring = pcbnew.SHAPE_POLY_SET()
                via.TransformShapeToPolygon(ring, pcbnew.B_Cu, mm(0.3), err, pcbnew.ERROR_OUTSIDE)
                ring.BooleanSubtract(edge)                 # copper to edge 0.3 mm
                if ring.OutlineCount():
                    continue
                if not (free(lambda sp: via.TransformShapeToPolygon(sp, pcbnew.B_Cu, 0, err, pcbnew.ERROR_OUTSIDE), obs_b)
                        and free(lambda sp: via.TransformShapeToPolygon(sp, pcbnew.F_Cu, 0, err, pcbnew.ERROR_OUTSIDE), obs_f)
                        and free(lambda sp: st.TransformShapeToPolygon(sp, pcbnew.B_Cu, 0, err, pcbnew.ERROR_OUTSIDE), obs_b)):
                    continue
                board.Add(st)
                board.Add(via)
                tracks.extend([st, via])
                holes.append(via)
                n += 1
                return True
        return False

    for fp in board.GetFootprints():
        if fp.GetReference() in hand:
            continue
        for p in fp.Pads():
            code = p.GetNetCode()
            if code not in codes or p.GetAttribute() != pcbnew.PAD_ATTRIB_SMD or not p.IsOnLayer(pcbnew.B_Cu):
                continue
            if any(t.GetNetCode() == code and (p.HitTest(t.GetStart()) or p.HitTest(t.GetEnd())
                                               or (t.GetClass() == "PCB_VIA" and p.HitTest(t.GetPosition())))
                   for t in tracks):
                continue
            done = any(spot(p.GetPosition(), code, *size) for size in ((0.2, VIA[0], 0.3), (0.15, 0.5, 0.2)))
            if not done:
                print(f"  plane patch: no via spot for {fp.GetReference()} pad {p.GetNumber()}", flush=True)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(str(board_path), board)
    return n


def _step(name: str, board_path: pathlib.Path) -> int:
    """Run one step in its own KiCad Python process: pcbnew objects of removed items break later loads."""
    r = subprocess.run([sys.executable, __file__, name, str(board_path)], capture_output=True, text=True)
    found = re.findall(r"RESULT (\d+)", r.stdout)     # SWIG writes leak notes to stdout without a line break
    for line in r.stdout.splitlines():                # the step's own notes ("no via spot", "rip-up: ...")
        if line.startswith("  ") and ("no via spot" in line or "rip-up" in line):
            print(line, flush=True)
    if not found:
        raise SystemExit(f"{name} failed (exit {r.returncode}):\n{r.stderr[-2000:]}")
    return int(found[-1])


def snap(board_path: pathlib.Path, name: str) -> None:
    """Debugging: KO_ROUTE_SNAP=<dir> keeps a copy of the board after each step."""
    if os.environ.get("KO_ROUTE_SNAP"):
        import shutil
        shutil.copy(board_path, pathlib.Path(os.environ["KO_ROUTE_SNAP"]) / f"{name}.kicad_pcb")


def joints(board_path: pathlib.Path) -> int:
    """Layer changes without a via: a front and a back track of one net ending at the same point with no via or
    plated hole there (legalize can take out a via and leave both tracks). A via is set there when it fits
    (0.6 / 0.3 mm with 0.2 mm, else 0.5 / 0.3 mm with the 0.15 mm board minimum); otherwise the back track goes,
    so the next clean-up routes that connection again. Returns the joints repaired either way."""
    board = pcbnew.LoadBoard(str(board_path))
    err = mm(0.005)
    tracks = list(board.GetTracks())
    pads = [p for fp in board.GetFootprints() for p in fp.Pads()]
    vias = [t for t in tracks if t.GetClass() == "PCB_VIA"]
    holes = [p for p in pads if p.HasHole()] + vias
    ends = {}
    for t in tracks:
        if t.GetClass() == "PCB_VIA":
            continue
        for q in (t.GetStart(), t.GetEnd()):
            ends.setdefault((t.GetNetCode(), q.x, q.y), []).append(t)
    n, gone = 0, []

    def hole_r(h):
        return h.GetDrillValue() // 2 if h.GetClass() == "PCB_VIA" else max(h.GetDrillSize().x, h.GetDrillSize().y) // 2

    def fits(via, clear):
        for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
            shape = pcbnew.SHAPE_POLY_SET()
            via.TransformShapeToPolygon(shape, layer, mm(clear), err, pcbnew.ERROR_OUTSIDE)
            for it in tracks + pads:
                if it.GetNetCode() == via.GetNetCode() or not it.IsOnLayer(layer):
                    continue
                if not it.GetBoundingBox().Intersects(shape.BBox()):
                    continue
                other = pcbnew.SHAPE_POLY_SET()
                it.TransformShapeToPolygon(other, layer, 0, err, pcbnew.ERROR_OUTSIDE)
                other.BooleanIntersection(shape)
                if other.OutlineCount():
                    return False
        return True

    for (code, x, y), ts in sorted(ends.items(), key=lambda kv: kv[0]):
        layers = {t.GetLayer() for t in ts}
        if layers != {pcbnew.F_Cu, pcbnew.B_Cu}:
            continue
        q = pcbnew.VECTOR2I(x, y)
        if any(v.GetNetCode() == code and (v.GetPosition() - q).EuclideanNorm() < mm(0.05) for v in vias) or \
                any(p.GetNetCode() == code and p.HasHole() and p.HitTest(q) for p in pads):
            continue
        placed = False
        for d, clear in ((VIA[0], 0.2), (0.5, 0.15)):
            # hole to hole 0.25 mm (any net) and hole to copper: the other hole's drill, not its pad
            if any((h.GetPosition() - q).EuclideanNorm() < hole_r(h) + mm(VIA[1] / 2 + 0.25) for h in holes):
                continue
            via = pcbnew.PCB_VIA(board)
            via.SetPosition(q)
            via.SetWidth(mm(d))
            via.SetDrill(mm(VIA[1]))
            via.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
            via.SetNetCode(code)
            if fits(via, clear):
                board.Add(via)
                vias.append(via)
                holes.append(via)
                placed = True
                break
        if not placed:
            for t in ts:
                if t.GetLayer() == pcbnew.B_Cu:
                    board.Remove(t)
                    gone.append(t)
        n += 1
    RIP_KEEP.extend(gone)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(str(board_path), board)
    return n


def finish(board_path: pathlib.Path, rounds=12) -> None:
    snap(board_path, "maze")
    for k in range(rounds):
        removed = _step("legalize", board_path)
        snap(board_path, f"legalize{k + 1}")
        added = _step("cleanup", board_path)
        snap(board_path, f"cleanup{k + 1}")
        print(f"  legalize {k + 1}: removed {removed} router items, routed {added} connections", flush=True)
        if removed == 0 and added == 0:
            break
    fixed = _step("joints", board_path)
    if fixed:
        print(f"  joints: {fixed} layer changes without a via repaired, clean-up routed "
              f"{_step('cleanup', board_path)} connections", flush=True)
    snap(board_path, "pre-prune")
    print(f"  prune: {_step('prune', board_path)} unused vias and stubs removed", flush=True)
    print(f"  dangling: {_step('dangling', board_path)} loose stubs removed", flush=True)
    # During the rounds above, legalize leaves same-net via islands behind; ends() may take such a via as the
    # goal, so a clean-up route can end on an island that prune then removes, and the connection is open again.
    # On the pruned board the islands are gone and a clean-up round connects the real pieces (D-69). The plane
    # vias come first: legalize can take a fan-out via out, and a repair route must not take its place.
    print(f"  plane patch: {_step('patch', board_path)} pads tied to their plane", flush=True)
    for k in range(3):
        if not drc_unconnected(board_path):
            break
        added = _step("cleanup", board_path)
        removed = _step("legalize", board_path)
        if removed:
            added += _step("cleanup", board_path)
        print(f"  repair {k + 1}: routed {added} connections, removed {removed} router items, "
              f"prune {_step('prune', board_path)}, dangling {_step('dangling', board_path)}", flush=True)
        print(f"  plane patch: {_step('patch', board_path)} pads tied to their plane", flush=True)


if __name__ == "__main__":
    step, path = sys.argv[1], pathlib.Path(sys.argv[2])
    pcbnew.KIID.SeedGenerator(0x4B4F + len(step))  # new items get the same UUIDs on every run
    if step == "legalize":
        n = legalize(path)
    elif step == "prune":
        n = prune(path)
    elif step == "patch":
        n = plane_patch(path)
    elif step == "joints":
        n = joints(path)
    elif step == "dangling":
        n = dangling(path)
    else:
        b0 = pcbnew.LoadBoard(str(path))
        bb = b0.GetBoardEdgesBoundingBox()
        n = cleanup(path, (pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop()), pcbnew.ToMM(bb.GetRight()),
                           pcbnew.ToMM(bb.GetBottom())))
    print(f"\nRESULT {n}", flush=True)
    os._exit(0)
