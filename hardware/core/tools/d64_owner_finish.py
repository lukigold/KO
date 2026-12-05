"""D-64: finish the owner's compact core layout (p1/core-owner-compact) so it is complete and DRC-clean.

Steps (each prints what it did):
1. Footprints follow the regenerated schematic (netlist from check_schematic.py): fields (LCSC, ...), values and
   pad nets; J101 becomes two solder pads for the LiPo leads (ko:WirePads_Battery, bottom side, placed on the
   first free spot found nearest the charger); the second TP522 (on GND, beside USB-C) becomes TP523.
2. GND pours on all four layers (In1 solid reference plane, as in the scripted board, gen_pcb.py).
3. GND fan-out: a via (or a stub to a nearby GND via) for every SMD GND pad (route_pcb.gnd_fanout).
4a. Owner copper closer than the rules where no nudge helps: U101 pin 18 VBUS entry, MUXA_PR1 via, VBUS strip by
    J503, J503 courtyard (the rest is waived in ko-core.kicad_dru).
4. Every connection still open is routed with the grid maze router (hardware/tools/maze.py) on F.Cu, In2.Cu
   and B.Cu, in the net class width.
5. Clearance fixes: vias and track corners that DRC reports are nudged by the smallest step (<= 0.2 mm) that clears.
6. GND stitching: a via into every GND pour island, a 2.5 mm stitching grid, maze routes and via stubs for GND
   pads boxed in by other nets.
6b. GND pins with no way to the planes (OPEN-27, D-65): U101 pin 15 gets a via inside the package (the SYS via moves
    above pin 9, SYS and CHG_PMID re-routed on B.Cu), U303 pin 3 a via below it (VBUS_B re-routed on B.Cu), and
    U104 pin 4, U106 pin 2, U201 pads 29 / 30 the via their pour piece lacked (CC1_B re-routed).
7. Labels: designators in Univers Next Pro Black, 0.9 mm, clear of pads and courtyards; else on the Fab layer.
7b. Silkscreen fixes (D-65): board texts onto the board, BAT+ / BAT- off the edge, labels DRC finds too thin at 1.0 mm,
    colliding footprint outlines trimmed.
Pours refilled, board saved. Steps can be run alone: third argument, e.g. "labels" or "sync,pours".

The owner's tracks are left as they are, except where steps 1, 4a and 6b say otherwise.
Run with KiCad's Python (numpy needed for the maze router), e.g. on macOS:
    /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
        hardware/core/tools/d64_owner_finish.py hardware/core/ko-core.kicad_pcb <ko-core.net>
"""
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import pcbnew

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "tools"))
PCB, NETLIST = sys.argv[1], sys.argv[2]
STEPS = set(sys.argv[3].split(",")) if len(sys.argv) > 3 else {"sync", "pours", "fanout", "route", "fixes", "stitch", "gndpins", "labels", "silkfix"}
LIB = str(HERE.parent / "lib" / "ko.pretty")
KICAD_CLI = shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"

mm = pcbnew.FromMM
b = pcbnew.LoadBoard(PCB)
KEEP = []                      # removed items stay referenced: freeing them breaks board iteration in KiCad 10
bb = b.GetBoardEdgesBoundingBox()
OX, OY = pcbnew.ToMM(bb.GetX()), pcbnew.ToMM(bb.GetY())
W, H = pcbnew.ToMM(bb.GetWidth()), pcbnew.ToMM(bb.GetHeight())

import route_pcb  # noqa: E402  (after the board: its helpers read the board frame from module globals)
route_pcb.OX, route_pcb.OY, route_pcb.BOARD_W, route_pcb.BOARD_H = OX, OY, W, H
route_pcb.PRE_GND_PADS = set()
_obs_init = route_pcb.Obstacles.__init__


def _obs_init_shapes(self, board):
    """The owner draws some copper as graphic shapes with a net: the fan-out must keep clear of them too."""
    _obs_init(self, board)
    for d in board.GetDrawings():
        if d.IsOnCopperLayer() and d.GetNetCode() > 0:
            self.add(d)


route_pcb.Obstacles.__init__ = _obs_init_shapes


def P(x, y):
    return pcbnew.VECTOR2I(mm(x), mm(y))


def net(name):
    n = b.FindNet(name)
    if n is None:
        n = pcbnew.NETINFO_ITEM(b, name)
        b.Add(n)
    return n


# ------------------------------------------------------------------------------------------ 1. netlist sync
def read_netlist(path):
    txt = open(path).read()
    pad_net, comps = {}, {}
    for m in re.finditer(r'\(net\s+\(code "\d+"\)\s+\(name "([^"]*)"\)(.*?)(?=\(net\s+\(code|\Z)', txt, re.S):
        for ref, pin in re.findall(r'\(node\s+\(ref "([^"]+)"\)\s*\(pin "([^"]+)"\)', m.group(2)):
            pad_net[(ref, pin)] = m.group(1)
    for m in re.finditer(r'\(comp\s+\(ref "([^"]+)"\)(.*?)(?=\(comp\s+\(ref|\(libparts|\Z)', txt, re.S):
        body = m.group(2)
        val = re.search(r'\(value "([^"]*)"\)', body)
        fp = re.search(r'\(footprint "([^"]*)"\)', body)
        fields = {"Description": ""}
        fields.update(re.findall(r'\(field\s+\(name "([^"]+)"\)\s*"([^"]*)"\)', body))
        comps[m.group(1)] = (val.group(1) if val else "", fp.group(1) if fp else "", fields)
    return pad_net, comps


def free_spot(fp, prefer, layer=pcbnew.B_Cu, margin=0.25, edge=0.5):
    """Nearest position to `prefer` (mm) where the flipped footprint's pads keep `margin` to all copper on
    `layer`, to every via and hole, and `edge` to the board edge; tries 0 and 90 degrees."""
    others = []
    for f in b.GetFootprints():
        if f.GetReference() == fp.GetReference():
            continue
        for p in f.Pads():
            if p.IsOnLayer(layer) or p.HasHole():
                others.append(p)
    for t in b.GetTracks():
        if t.GetClass() == "PCB_VIA" or t.IsOnLayer(layer):
            others.append(t)
    crt = pcbnew.B_CrtYd if layer == pcbnew.B_Cu else pcbnew.F_CrtYd
    yards = [f.GetCourtyard(crt).BBox() for f in b.GetFootprints()
             if f.GetReference() != fp.GetReference() and f.GetCourtyard(crt).OutlineCount()]
    best = None
    for rot in (0, 90):
        fp.SetOrientationDegrees(rot)
        y = OY + edge
        while y < OY + H - edge:
            x = OX + edge
            while x < OX + W - edge:
                d = math.hypot(x - prefer[0], y - prefer[1])
                if best is None or d < best[0]:
                    fp.SetPosition(P(x, y))
                    fp.BuildCourtyardCaches()
                    own = fp.GetCourtyard(crt).BBox() if fp.GetCourtyard(crt).OutlineCount() else None
                    ok = own is None or not any(y_.Intersects(own) for y_ in yards)
                    for p in (fp.Pads() if ok else []):
                        r = p.GetBoundingBox()
                        r.Inflate(mm(margin))
                        if (pcbnew.ToMM(r.GetLeft()) < OX + edge - margin or pcbnew.ToMM(r.GetRight()) > OX + W - edge + margin
                                or pcbnew.ToMM(r.GetTop()) < OY + edge - margin or pcbnew.ToMM(r.GetBottom()) > OY + H - edge + margin):
                            ok = False
                            break
                        if any(o.GetBoundingBox().Intersects(r) and o.HitTest(r, False, 0) for o in others):
                            ok = False
                            break
                    if ok:
                        best = (d, x, y, rot)
                x += 0.1
            y += 0.1
    return best


def replace_footprint(ref, lib_name, flip):
    old = b.FindFootprintByReference(ref)
    new = pcbnew.FootprintLoad(LIB, lib_name)
    new.SetFPID(pcbnew.LIB_ID("ko", lib_name))
    new.SetReference(ref)
    new.SetPath(old.GetPath())
    new.SetPosition(old.GetPosition())
    b.Remove(old)
    KEEP.append(old)
    b.Add(new)
    if flip:
        new.Flip(new.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    return new


def step_sync():
    pad_net, comps = read_netlist(NETLIST)
    # the owner's extra GND test point beside USB-C carries the second TP522: it becomes TP523
    tps = [f for f in b.GetFootprints() if f.GetReference() == "TP522"]
    for f in tps:
        if any(p.GetNetname() == "GND" for p in f.Pads()):
            f.SetReference("TP523")
            print("  TP522 on GND -> TP523")
    # J101: JST PH socket -> solder pads on the bottom, nearest the charger's BAT pin
    j = b.FindFootprintByReference("J101")
    if "JST" in j.GetFPIDAsString():
        new = replace_footprint("J101", "WirePads_Battery", flip=True)
        u101 = b.FindFootprintByReference("U101").GetPosition()
        spot = free_spot(new, (pcbnew.ToMM(u101.x), pcbnew.ToMM(u101.y) + 5.0))
        if spot is None:
            raise SystemExit("no free spot for the battery pads")
        _, x, y, rot = spot
        new.SetOrientationDegrees(rot)
        new.SetPosition(P(x, y))
        print(f"  J101 battery pads at ({x - OX:.2f}, {y - OY:.2f}) mm from the board corner, {rot} deg")
    # fields, values and pad nets
    changed = 0
    for f in b.GetFootprints():
        ref = f.GetReference()
        if ref not in comps:
            print("  not in schematic:", ref)
            continue
        val, fpid, fields = comps[ref]
        f.SetValue(val)
        for k, v in fields.items():
            if k in ("Footprint", "Datasheet"):
                continue
            if k == "Description":
                f.GetField("Description").SetText(v) if f.GetField("Description") else f.SetField(k, v)
                continue
            f.SetField(k, v)
            fld = f.GetField(k)
            if fld is not None:
                fld.SetVisible(False)
        for p in f.Pads():
            want = pad_net.get((ref, p.GetNumber()))
            if want is None and p.GetNumber() in ("", "MP", "SH"):
                continue
            if want is not None and p.GetNetname() != want:
                print(f"  {ref}.{p.GetNumber()}: {p.GetNetname() or '-'} -> {want}")
                p.SetNet(net(want))
                changed += 1
    missing = set(comps) - {f.GetReference() for f in b.GetFootprints()}
    if missing:
        print("  in schematic but not on the board:", ", ".join(sorted(missing)))
    print(f"  pad nets changed: {changed}")


# ----------------------------------------------------------------------------------------------- 2. pours
def step_pours():
    for z in list(b.Zones()):
        if not z.GetIsRuleArea() and z.GetNetname() == "GND":
            b.Remove(z)
            KEEP.append(z)
    gnd = net("GND")
    inset = 0.3
    for layer, name in ((pcbnew.In1_Cu, "GND plane"), (pcbnew.In2_Cu, "GND In2"),
                        (pcbnew.F_Cu, "GND top"), (pcbnew.B_Cu, "GND bottom")):
        z = pcbnew.ZONE(b)
        z.SetLayer(layer)
        z.SetNet(gnd)
        o = z.Outline()
        o.NewOutline()
        for x, y in ((inset, inset), (W - inset, inset), (W - inset, H - inset), (inset, H - inset)):
            o.Append(mm(OX + x), mm(OY + y))
        z.SetZoneName(name)
        z.SetMinThickness(mm(0.2))
        z.SetLocalClearance(mm(0.2))
        z.SetThermalReliefGap(mm(0.25))
        z.SetThermalReliefSpokeWidth(mm(0.3))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
        b.Add(z)
    b.SetLayerType(pcbnew.In1_Cu, pcbnew.LT_POWER)
    print("  GND pours on F.Cu, In1.Cu (plane), In2.Cu, B.Cu")


# --------------------------------------------------------------------------------------------- 3. fan-out
def step_fanout():
    nvias, failed = route_pcb.gnd_fanout(b)
    print(f"  GND fan-out: {nvias} vias" + (f", no via for {', '.join(failed)}" if failed else ""))


# ----------------------------------------------------------------------------------------------- 4. route
def drc(path):
    out = pathlib.Path(tempfile.mkdtemp()) / "drc.json"
    subprocess.run([KICAD_CLI, "pcb", "drc", "--refill-zones", "--format", "json", "-o", str(out), str(path)],
                   capture_output=True)
    return json.loads(out.read_text())


def step_route():
    import maze
    tmp = pathlib.Path(tempfile.mkdtemp()) / "ko-core.kicad_pcb"
    for ext in (".kicad_pro", ".kicad_dru"):
        src = pathlib.Path(PCB).with_suffix(ext)
        if src.exists():
            shutil.copy(src, tmp.with_suffix(ext))
    fill()
    b.Save(str(tmp))
    open_items = [u for u in drc(tmp)["unconnected_items"]]
    layers = [pcbnew.F_Cu, pcbnew.In2_Cu, pcbnew.B_Cu]
    r = maze.Router(b, (OX, OY, OX + W, OY + H), layers, clearance=0.18, hole_clearance=0.28)
    done = set()
    for u in open_items:
        m = re.search(r"\[([^\]]+)\]", u["items"][0]["description"])
        name = m.group(1) if m else None
        if not name or name == "GND":
            continue
        isl = route_pcb.net_islands(b, name)
        if len(isl) < 2:
            continue
        code = b.FindNet(name).GetNetCode()
        w0, vd, vdr = route_pcb.MAZE_WIDTH[route_pcb.net_class(name)]
        # connect the island holding the first DRC item to all the others
        q = (u["items"][0]["pos"]["x"], u["items"][0]["pos"]["y"])

        def dist(pts):
            return min(math.hypot(x - q[0], y - q[1]) for x, y, _ in pts)
        isl = [[pt for _, pts in island for pt in pts] for island in isl]
        isl.sort(key=dist)
        starts = isl[0]
        goals = [pt for island in isl[1:] for pt in island]
        for w, margin in [(w0, 8.0), (w0, 30.0), (0.15, 30.0)]:
            path, _ = r.route(code, starts, goals, w / 2, vd / 2, vdr, margin=margin)
            if path:
                break
        if path is None:
            print(f"  {name}: no route found")
            continue
        segs, vias = r.simplify(path, code, w / 2)
        r.add(len(r.routes), code, segs, vias, w / 2, vd / 2, vdr)
        for li, pts in segs:
            for a, c in zip(pts, pts[1:]):
                t = pcbnew.PCB_TRACK(b)
                t.SetStart(P(*a))
                t.SetEnd(P(*c))
                t.SetWidth(mm(w))
                t.SetLayer(layers[li])
                t.SetNet(b.FindNet(name))
                b.Add(t)
        for x, y in vias:
            v = pcbnew.PCB_VIA(b)
            v.SetPosition(P(x, y))
            v.SetWidth(mm(vd))
            v.SetDrill(mm(vdr))
            v.SetNet(b.FindNet(name))
            b.Add(v)
        print(f"  {name}: routed {w} mm, {sum(len(p) - 1 for _, p in segs)} segments, {len(vias)} vias")
        done.add(name)


# ------------------------------------------------------------------------------------------------ 5. fixes
CLR, HOLE_CLR = 0.148, 0.248       # board rules 0.15 / 0.25 mm less the 2 um polygon error; DRC is the judge
CU = [pcbnew.F_Cu, pcbnew.In1_Cu, pcbnew.In2_Cu, pcbnew.B_Cu]


def poly(it, layer, clr):
    sp = pcbnew.SHAPE_POLY_SET()
    it.TransformShapeToPolygon(sp, layer, mm(clr), mm(0.002), pcbnew.ERROR_OUTSIDE)
    return sp


def hits(a, layer, c, clr):
    pa = poly(a, layer, clr)
    pa.BooleanIntersection(poly(c, layer, 0))
    return pa.OutlineCount() > 0


def copper():
    out = [p for f in b.GetFootprints() for p in f.Pads()]
    out += list(b.GetTracks())
    out += [d for d in b.GetDrawings() if d.IsOnCopperLayer()]
    return out


def is_clear(it, items):
    """`it` keeps CLR to other-net copper on every copper layer it is on; a via also keeps HOLE_CLR."""
    box = it.GetBoundingBox()
    box.Inflate(mm(0.6))
    for o in items:
        if o.GetNetCode() == it.GetNetCode() and it.GetNetCode() > 0:
            continue
        if o.m_Uuid.AsString() == it.m_Uuid.AsString() or not o.GetBoundingBox().Intersects(box):
            continue
        for layer in CU:
            if it.IsOnLayer(layer) and o.IsOnLayer(layer) and hits(it, layer, o, CLR):
                return False
        if it.GetClass() == "PCB_VIA":
            r = it.GetDrill() / 2 + mm(HOLE_CLR)
            for layer in CU:
                if o.IsOnLayer(layer) and o.HitTest(it.GetPosition(), int(r)):
                    return False
            drilled = o.GetClass() == "PCB_VIA" or (o.GetClass() == "PAD" and o.HasHole())
            if drilled:
                d = math.hypot(o.GetPosition().x - it.GetPosition().x, o.GetPosition().y - it.GetPosition().y)
                od = o.GetDrill() if o.GetClass() == "PCB_VIA" else o.GetDrillSize().x
                if d < it.GetDrill() / 2 + od / 2 + mm(0.25):
                    return False
    return True


def node_items(net, pt, tol=mm(0.008)):
    near = lambda v: abs(v.x - pt.x) <= tol and abs(v.y - pt.y) <= tol
    vias, ends = [], []
    for t in b.GetTracks():
        if t.GetNetCode() != net:
            continue
        if t.GetClass() == "PCB_VIA":
            if near(t.GetPosition()):
                vias.append(t)
        else:
            if near(t.GetStart()):
                ends.append((t, "s"))
            if near(t.GetEnd()):
                ends.append((t, "e"))
    return vias, ends


def in_pad(net, pt):
    return any(p.GetNetCode() == net and p.HitTest(pt, 0) for f in b.GetFootprints() for p in f.Pads())


def nudge(net, pt, reach=0.2, must_clear=None):
    """Move one node (a via and/or the track ends meeting there) by the smallest step that clears it."""
    if in_pad(net, pt):
        return None
    vias, ends = node_items(net, pt)
    if not vias and not ends:
        return None
    items = copper()
    moved = vias + [t for t, _ in ends]
    if must_clear is not None and must_clear.m_Uuid.AsString() not in {m.m_Uuid.AsString() for m in moved}:
        return None

    def put(q):
        for v in vias:
            v.SetPosition(q)
        for t, which in ends:
            (t.SetStart if which == "s" else t.SetEnd)(q)
    cands = sorted({(round(dx * 0.01, 3), round(dy * 0.01, 3)) for dx in range(-20, 21) for dy in range(-20, 21)
                    if 0 < math.hypot(dx, dy) * 0.01 <= reach}, key=lambda d: math.hypot(*d))
    for dx, dy in cands:
        q = pcbnew.VECTOR2I(pt.x + mm(dx), pt.y + mm(dy))
        put(q)
        if all(is_clear(m, items) for m in moved):
            return (dx, dy)
    put(pt)
    return None


def fix_u101_vbus():
    """The VBUS entry into U101 pin 18 was drawn as a fan of graphic lines that reach pins 1 and 17: one 0.25 mm
    track from the VBUS via straight into the pin instead."""
    u = b.FindFootprintByReference("U101")
    pad = next(p for p in u.Pads() if p.GetNumber() == "18")
    c = pad.GetPosition()
    gone = 0
    for d in list(b.GetDrawings()):
        if (d.IsOnCopperLayer() and d.GetNetname() == "VBUS" and d.GetShapeStr() == "Line"
                and math.hypot(d.GetStart().x - c.x, d.GetStart().y - c.y) < mm(1.2)):
            b.Remove(d)
            KEEP.append(d)
            gone += 1
    via = min((t for t in b.GetTracks() if t.GetClass() == "PCB_VIA" and t.GetNetname() == "VBUS"),
              key=lambda t: math.hypot(t.GetPosition().x - c.x, t.GetPosition().y - c.y))
    t = pcbnew.PCB_TRACK(b)
    t.SetStart(via.GetPosition())
    t.SetEnd(c)
    t.SetWidth(mm(0.25))
    t.SetLayer(pcbnew.F_Cu)
    t.SetNet(pad.GetNet())
    b.Add(t)
    print(f"  U101 pin 18: {gone} VBUS lines -> one 0.25 mm track from the via")


def find_track(net, a, c, tol=0.012):
    for t in b.GetTracks():
        if t.GetClass() != "PCB_TRACK" or t.GetNetname() != net:
            continue
        s0, e0 = (pcbnew.ToMM(t.GetStart().x), pcbnew.ToMM(t.GetStart().y)), (pcbnew.ToMM(t.GetEnd().x), pcbnew.ToMM(t.GetEnd().y))
        for u, v in ((s0, e0), (e0, s0)):
            if math.hypot(u[0] - a[0], u[1] - a[1]) < tol and math.hypot(v[0] - c[0], v[1] - c[1]) < tol:
                return t
    return None


def move_node_to(net, a, c):
    """Move the node at a (track ends and via of `net`) to c, both in mm."""
    vias, ends = node_items(b.FindNet(net).GetNetCode(), P(*a), tol=mm(0.012))
    for v in vias:
        v.SetPosition(P(*c))
    for t, which in ends:
        (t.SetStart if which == "s" else t.SetEnd)(P(*c))
    return len(vias) + len(ends)


def add_path(net, layer, width, pts):
    out = []
    for a, c in zip(pts, pts[1:]):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(P(*a))
        t.SetEnd(P(*c))
        t.SetWidth(mm(width))
        t.SetLayer(layer)
        t.SetNet(net_(net))
        b.Add(t)
        out.append(t)
    return out


def net_(name):
    return b.FindNet(name)


def manual_fixes():
    """Owner's tracks that sat closer than 0.15 mm to a neighbour and that no small nudge can clear."""
    # MUXA_OV1 past R303 pad 2 (0.10 mm) and SYS beside R109 pad 1 (0.115 mm) have no room to move: waived in
    # ko-core.kicad_dru at 0.10 mm (JLCPCB 4-layer minimum spacing 0.09 mm)
    # MUXA_PR1 via beside R306 pad 1 (0.06 mm): the board's smallest via (0.45 / 0.2 mm), nudged afterwards
    for v in b.GetTracks():
        if (v.GetClass() == "PCB_VIA" and v.GetNetname() == "/USB/MUXA_PR1"
                and math.hypot(pcbnew.ToMM(v.GetPosition().x) - 99.265, pcbnew.ToMM(v.GetPosition().y) - 83.835) < 0.02):
            v.SetWidth(mm(0.45))
            v.SetDrill(mm(0.2))
            print("  MUXA_PR1: via beside R306 -> 0.45 / 0.2 mm")
    # VBUS strip on B.Cu beside J503 pad 2 (0.11 mm): its inner edge 0.05 mm further from the pad
    for d in b.GetDrawings():
        if d.IsOnCopperLayer() and d.GetNetname() == "VBUS" and d.GetShapeStr() == "Polygon" and d.GetLayer() == pcbnew.B_Cu:
            sp = d.GetPolyShape()
            moved = 0
            for i in range(sp.TotalVertices()):
                q = sp.CVertex(i)
                for (x, y) in ((104.505, 113.653), (104.555, 115.603), (105.105, 116.153)):
                    if math.hypot(pcbnew.ToMM(q.x) - x, pcbnew.ToMM(q.y) - y) < 0.01:
                        sp.SetVertex(i, P(x - 0.05, y + (0.05 if y > 116 else 0.0)))
                        moved += 1
            if moved:
                print(f"  VBUS strip by J503: {moved} vertices 0.05 mm away from pad 2")
    # J503 courtyard: around the copper only (as the regenerated WireGrid footprint), clear of J103
    f = b.FindFootprintByReference("J503")
    yard = [g for g in f.GraphicalItems() if g.GetLayer() in (pcbnew.F_CrtYd, pcbnew.B_CrtYd) and g.GetClass() == "PCB_SHAPE"]
    if yard:
        top_old = min(min(g.GetStart().y, g.GetEnd().y) for g in yard)
        top = min(p.GetBoundingBox().GetTop() for p in f.Pads()) - mm(0.25)
        if top > top_old + mm(0.01):
            for g in yard:
                if abs(g.GetStart().y - top_old) < mm(0.005):
                    g.SetStart(pcbnew.VECTOR2I(g.GetStart().x, top))
                if abs(g.GetEnd().y - top_old) < mm(0.005):
                    g.SetEnd(pcbnew.VECTOR2I(g.GetEnd().x, top))
            print(f"  J503: courtyard top {pcbnew.ToMM(top - top_old):.2f} mm lower, around the copper only")


def step_fixes():
    tmp = pathlib.Path(tempfile.mkdtemp()) / "ko-core.kicad_pcb"
    for ext in (".kicad_pro", ".kicad_dru"):
        src = pathlib.Path(PCB).with_suffix(ext)
        if src.exists():
            shutil.copy(src, tmp.with_suffix(ext))
    for rnd in range(3):
        fill()
        b.Save(str(tmp))
        errs = [v for v in drc(tmp)["violations"] if v["severity"] == "error"
                and v["type"] in ("clearance", "hole_clearance", "shorting_items")]
        if not errs:
            break
        n = 0
        for v in errs:
            for it in v["items"]:
                desc = it["description"]
                m = re.search(r"\[([^\]]+)\]", desc)
                if not m or not (desc.startswith("Via") or desc.startswith("Track")):
                    continue
                name = m.group(1)
                netc = b.FindNet(name).GetNetCode()
                q = P(it["pos"]["x"], it["pos"]["y"])
                kind = "PCB_VIA" if desc.startswith("Via") else "PCB_TRACK"
                cands = [t for t in b.GetTracks() if t.GetNetCode() == netc and t.GetClass() == kind]
                if not cands:
                    continue
                bad = min(cands, key=lambda t: seg_dist(t, q))
                pts = [bad.GetPosition()] if kind == "PCB_VIA" else [bad.GetStart(), bad.GetEnd()]
                for pt in pts:
                    d = nudge(netc, pt, must_clear=bad)
                    if d:
                        n += 1
                        print(f"  {name}: node ({pcbnew.ToMM(pt.x):.3f}, {pcbnew.ToMM(pt.y):.3f}) moved by {d} mm")
                        break
                else:
                    print(f"  {name}: no fix found at ({it['pos']['x']:.2f}, {it['pos']['y']:.2f})")
        if not n:
            break


def seg_dist(t, q):
    if t.GetClass() == "PCB_VIA":
        return math.hypot(t.GetPosition().x - q.x, t.GetPosition().y - q.y)
    ax, ay, bx, by = t.GetStart().x, t.GetStart().y, t.GetEnd().x, t.GetEnd().y
    L = (bx - ax) ** 2 + (by - ay) ** 2
    u = 0 if L == 0 else max(0.0, min(1.0, ((q.x - ax) * (bx - ax) + (q.y - ay) * (by - ay)) / L))
    return math.hypot(ax + u * (bx - ax) - q.x, ay + u * (by - ay) - q.y)

# --------------------------------------------------------------------------------------------- 6. stitching
def step_stitch(grid=True):
    """Every GND pour island on F.Cu, In2.Cu and B.Cu gets a via to the In1 plane, then a 2.5 mm grid of
    stitching vias wherever there is room (route_pcb.stitching)."""
    gnd = b.FindNet("GND")
    zones = [z for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetname() == "GND"]
    for z in zones:
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_NEVER)
    fill()
    dia, drill = route_pcb.FANOUT_VIA
    added = 0
    for z in zones:
        layer = z.GetFirstLayer()
        if layer == pcbnew.In1_Cu:
            continue
        polys = z.GetFilledPolysList(layer)
        for i in range(polys.OutlineCount()):
            ol = polys.Outline(i)
            anchors = [t.GetPosition() for t in b.GetTracks() if t.GetClass() == "PCB_VIA" and t.GetNetCode() == gnd.GetNetCode()]
            anchors += [p.GetPosition() for f in b.GetFootprints() for p in f.Pads()
                        if p.HasHole() and p.GetNetCode() == gnd.GetNetCode()]
            if any(ol.PointInside(a) for a in anchors):
                continue
            obs = route_pcb.Obstacles(b)
            bb = ol.BBox()
            best = None
            for vdia, vdrill in ((dia, drill), (0.45, 0.2)):
                r = mm(vdia / 2 - 0.1)               # the pour flows around the via afterwards
                y = bb.GetTop()
                while y <= bb.GetBottom() and best is None:
                    x = bb.GetLeft()
                    while x <= bb.GetRight():
                        q = pcbnew.VECTOR2I(x, y)
                        if ol.PointInside(q) and all(ol.PointInside(pcbnew.VECTOR2I(int(x + r * math.cos(k * math.pi / 4)),
                                                                                  int(y + r * math.sin(k * math.pi / 4))))
                                                     for k in range(8)) and obs.via_ok(q, vdia):
                            best = (q, vdia, vdrill)
                            break
                        x += mm(0.025)
                    y += mm(0.025)
                if best:
                    break
            if best is not None:
                v = pcbnew.PCB_VIA(b)
                v.SetPosition(best[0])
                v.SetWidth(mm(best[1]))
                v.SetDrill(mm(best[2]))
                v.SetNet(gnd)
                b.Add(v)
                added += 1
    n = route_pcb.stitching(b) if grid else 0
    for z in zones:
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    print(f"  {added} vias into GND islands, {n} stitching vias")


def step_gnd_route(pitch=0.05, clr=0.165):
    """GND pads that no pour reaches (boxed in by other nets): a maze route from the pad to the nearest GND via."""
    import maze
    tmp = pathlib.Path(tempfile.mkdtemp()) / "ko-core.kicad_pcb"
    for ext in (".kicad_pro", ".kicad_dru"):
        src = pathlib.Path(PCB).with_suffix(ext)
        if src.exists():
            shutil.copy(src, tmp.with_suffix(ext))
    fill()
    b.Save(str(tmp))
    gnd = b.FindNet("GND")
    pads = {}
    for u in drc(tmp)["unconnected_items"]:
        for it in u["items"]:
            m = re.match(r"(?:PTH )?[Pp]ad (\S+) \[GND\] of (\S+)", it["description"])
            if m:
                pads[(m.group(2), m.group(1))] = True
    layers = [pcbnew.F_Cu, pcbnew.In2_Cu, pcbnew.B_Cu]
    lay = {pcbnew.F_Cu: 0, pcbnew.B_Cu: 2}
    r = maze.Router(b, (OX, OY, OX + W, OY + H), layers, pitch=pitch, clearance=clr, hole_clearance=clr + 0.1)
    ok = 0
    for ref, num in pads:
        pad = next(p for p in b.FindFootprintByReference(ref).Pads() if p.GetNumber() == num)
        c = pad.GetPosition()
        li = lay[pcbnew.F_Cu if pad.IsOnLayer(pcbnew.F_Cu) else pcbnew.B_Cu]
        starts = [(c.x / 1e6, c.y / 1e6, li)]
        goals = [(t.GetPosition().x / 1e6, t.GetPosition().y / 1e6, k) for t in b.GetTracks()
                 if t.GetClass() == "PCB_VIA" and t.GetNetCode() == gnd.GetNetCode() for k in range(3)
                 if math.hypot(t.GetPosition().x - c.x, t.GetPosition().y - c.y) > mm(0.05)]
        path = None
        for w, vr, vd in ((0.2, 0.25, 0.25), (0.15, 0.225, 0.2), (0.12, 0.225, 0.2)):
            path, _ = r.route(gnd.GetNetCode(), starts, goals, w / 2, vr, vd, margin=4.0)
            if path:
                break
        if not path:
            print(f"  {ref}.{num}: no GND route")
            continue
        segs, vias = r.simplify(path, gnd.GetNetCode(), w / 2)
        r.add(len(r.routes) + 1000, gnd.GetNetCode(), segs, vias, w / 2, vr, vd)
        for li2, pts in segs:
            add_path("GND", layers[li2], w, pts)
        for x, y in vias:
            v = pcbnew.PCB_VIA(b)
            v.SetPosition(P(x, y))
            v.SetWidth(mm(vr * 2))
            v.SetDrill(mm(vd))
            v.SetNet(gnd)
            b.Add(v)
        ok += 1
    print(f"  {ok} of {len(pads)} boxed-in GND pads routed to a GND via")


def gnd_via_stub(ref, num, reach=1.2):
    """A 0.45 / 0.2 mm GND via as near as possible to a boxed-in GND pad, tied to it by a straight 0.15 mm stub;
    both checked against all copper with the exact shapes (is_clear)."""
    pad = next(p for p in b.FindFootprintByReference(ref).Pads() if p.GetNumber() == num)
    c = pad.GetPosition()
    layer = pcbnew.F_Cu if pad.IsOnLayer(pcbnew.F_Cu) else pcbnew.B_Cu
    gnd = b.FindNet("GND")
    items = copper()
    v = pcbnew.PCB_VIA(b)
    v.SetWidth(mm(0.45))
    v.SetDrill(mm(0.2))
    v.SetNet(gnd)
    t = pcbnew.PCB_TRACK(b)
    t.SetWidth(mm(0.15))
    t.SetLayer(layer)
    t.SetNet(gnd)
    t.SetStart(c)
    cands = sorted(((dx * 0.025, dy * 0.025) for dx in range(-48, 49) for dy in range(-48, 49)
                    if 0.3 <= math.hypot(dx, dy) * 0.025 <= reach), key=lambda d: math.hypot(*d))
    for dx, dy in cands:
        q = pcbnew.VECTOR2I(c.x + mm(dx), c.y + mm(dy))
        if not (OX + 0.5 < pcbnew.ToMM(q.x) < OX + W - 0.5 and OY + 0.5 < pcbnew.ToMM(q.y) < OY + H - 0.5):
            continue
        v.SetPosition(q)
        t.SetEnd(q)
        if is_clear(v, items) and is_clear(t, items):
            b.Add(v)
            b.Add(t)
            print(f"  {ref}.{num}: GND via 0.45 / 0.2 mm at ({dx:+.3f}, {dy:+.3f}) mm from the pad")
            return True
    print(f"  {ref}.{num}: no room for a GND via")
    return False


def step_gnd_pads():
    tmp = pathlib.Path(tempfile.mkdtemp()) / "ko-core.kicad_pcb"
    for ext in (".kicad_pro", ".kicad_dru"):
        src = pathlib.Path(PCB).with_suffix(ext)
        if src.exists():
            shutil.copy(src, tmp.with_suffix(ext))
    fill()
    b.Save(str(tmp))
    pads = set()
    for u in drc(tmp)["unconnected_items"]:
        for it in u["items"]:
            m = re.match(r"(?:PTH )?[Pp]ad (\S+) \[GND\] of (\S+)", it["description"])
            if m:
                pads.add((m.group(2), m.group(1)))
    for ref, num in sorted(pads):
        gnd_via_stub(ref, num)


# --------------------------------------------------------------------------- 6b. walled-in GND pins (OPEN-27)
def drop(it):
    KEEP.append(it)
    b.Remove(it)


def find_via(net, x, y, tol=0.012):
    return next((v for v in b.GetTracks() if v.GetClass() == "PCB_VIA" and v.GetNetname() == net
                 and math.hypot(pcbnew.ToMM(v.GetPosition().x) - x, pcbnew.ToMM(v.GetPosition().y) - y) < tol), None)


def find_line(net, a, c, tol=0.012):
    for d in b.GetDrawings():
        if d.IsOnCopperLayer() and d.GetNetname() == net and d.GetShapeStr() == "Line":
            s0 = (pcbnew.ToMM(d.GetStart().x), pcbnew.ToMM(d.GetStart().y))
            e0 = (pcbnew.ToMM(d.GetEnd().x), pcbnew.ToMM(d.GetEnd().y))
            for u, v in ((s0, e0), (e0, s0)):
                if math.hypot(u[0] - a[0], u[1] - a[1]) < tol and math.hypot(v[0] - c[0], v[1] - c[1]) < tol:
                    return d
    return None


def via_stub(net, xy, pad_xy, width=0.15, add=True):
    """A 0.45 / 0.2 mm via of `net` at xy tied to the pad centre by a straight F.Cu stub. Added (and returned) only
    if both keep the board clearances to all copper (is_clear); else None."""
    items = copper()
    v = pcbnew.PCB_VIA(b)
    v.SetWidth(mm(0.45))
    v.SetDrill(mm(0.2))
    v.SetNet(net_(net))
    v.SetPosition(P(*xy))
    t = pcbnew.PCB_TRACK(b)
    t.SetWidth(mm(width))
    t.SetLayer(pcbnew.F_Cu)
    t.SetNet(net_(net))
    t.SetStart(P(*pad_xy))
    t.SetEnd(P(*xy))
    if not (is_clear(v, items) and is_clear(t, items)):
        return None
    if add:
        b.Add(v)
        b.Add(t)
    return [v, t]


def gnd_via_at(x, y, pad_xy, width=0.2):
    return via_stub("GND", (x, y), pad_xy, width) is not None


def route_b(net, start, goal, widths=(0.6, 0.5), box=None, detour=None):
    """Maze route on B.Cu from start to goal (mm); In2 is offered only as the router's second layer, a via costs
    too much to be taken. A route longer than `detour` times the straight distance is refused. Returns the added
    tracks and the width, or (None, None)."""
    import maze
    code = net_(net).GetNetCode()
    for w in widths:
        r = maze.Router(b, box or (OX, OY, OX + W, OY + H), [pcbnew.B_Cu, pcbnew.In2_Cu], clearance=0.16,
                        hole_clearance=0.27, pitch=0.025)
        path, _ = r.route(code, [(*start, 0)], [(*goal, 0)], w / 2, 0.3, 0.3, margin=6.0, via_cost=1e6)
        if path and all(l == 0 for _, _, l in path):
            pts = r.simplify(path, code, w / 2)[0][0][1]
            pts = [start] + pts[1:-1] + [goal]             # grid cells -> the exact end points
            k = 1
            while k < len(pts) - 1:                        # drop points on a straight line
                (x0, y0), (x1, y1), (x2, y2) = pts[k - 1], pts[k], pts[k + 1]
                if abs((x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)) < 1e-6:
                    del pts[k]
                else:
                    k += 1
            length = sum(math.hypot(c[0] - a[0], c[1] - a[1]) for a, c in zip(pts, pts[1:]))
            if detour and length > detour * math.hypot(goal[0] - start[0], goal[1] - start[1]):
                continue
            return add_path(net, pcbnew.B_Cu, w, pts), w
    return None, None


def track_on(net, layer, a, c, tol=0.012):
    for t in b.GetTracks():
        if t.GetClass() == "PCB_TRACK" and t.GetNetname() == net and t.GetLayer() == layer:
            s0 = (pcbnew.ToMM(t.GetStart().x), pcbnew.ToMM(t.GetStart().y))
            e0 = (pcbnew.ToMM(t.GetEnd().x), pcbnew.ToMM(t.GetEnd().y))
            for u, v in ((s0, e0), (e0, s0)):
                if math.hypot(u[0] - a[0], u[1] - a[1]) < tol and math.hypot(v[0] - c[0], v[1] - c[1]) < tol:
                    return t
    return None


def step_gnd_pins():
    """OPEN-27: GND pins with no way out to the GND planes: U101 pin 15 (charger), U303 pin 3 (TPS2121), and
    U104 pin 4 (boost), U106 pin 2, U201 pins 29 / 30 (radio module), whose pour pieces had no via."""
    # U101: inside the package outline there is room for two vias side by side, but not with the owner's SYS via
    # where it was and CHG_PMID's B.Cu diagonal under it. Pin 15 gets a GND via, pin 9 (SYS, walled in by pin 8,
    # the L-shaped corner pad 10 and the VBAT copper below) its own via a little lower and to the right; SYS (to
    # the north at (103.105, 121.133) and to the via at (103.405, 123.503)) and CHG_PMID (via (101.075, 121.72)
    # to via (102.305, 119.578)) are re-routed on B.Cu with the maze router.
    B, PM = pcbnew.B_Cu, "/Battery and charger/CHG_PMID"
    old = [find_line("SYS", (102.005, 123.003), (102.005, 122.203)), find_via("SYS", 102.035, 122.203),
           track_on("SYS", B, (103.105, 121.133), (102.035, 122.203)),
           track_on("SYS", B, (103.335, 123.503), (102.035, 122.203)),
           track_on("SYS", B, (103.405, 123.503), (103.335, 123.503)),
           track_on(PM, B, (101.075, 121.720), (101.457, 121.720)),
           track_on(PM, B, (101.457, 121.720), (102.355, 120.822)),
           track_on(PM, B, (102.355, 120.822), (102.355, 119.628)),
           track_on(PM, B, (102.355, 119.628), (102.305, 119.578))]
    if any(o is None for o in old):
        print("  U101: owner copper not where expected, left as it is:", [o is None for o in old])
    else:
        for o in old:
            drop(o)
        p15, p9 = (102.005, 121.128), (102.005, 123.028)
        grid = [(101.8 + i * 0.025, 121.6 + j * 0.025) for i in range(18) for j in range(38)]
        g_ok = [q for q in grid if via_stub("GND", q, p15, add=False)]
        s_ok = [q for q in grid if via_stub("SYS", q, p9, add=False)]
        pairs = sorted(((g, s) for g in g_ok for s in s_ok if math.hypot(g[0] - s[0], g[1] - s[1]) > 0.61),
                       key=lambda gs: -math.hypot(gs[0][0] - gs[1][0], gs[0][1] - gs[1][1]))
        box = (OX, 116.0, OX + W, 127.0)
        legs = [("SYS", None, (103.105, 121.133)), ("SYS", None, (103.405, 123.503)), (PM, (101.075, 121.720), (102.305, 119.578))]
        done = False
        # first pass: CHG_PMID (USB input, up to 3 A, CORE-003) and SYS in the owner's 0.6 mm; then 0.5 mm allowed
        # CHG_PMID's diagonal passes up-left of the GND via: lower-right GND via spots first for 0.6 mm
        by_pmid = sorted(pairs, key=lambda gs: -(gs[0][0] + gs[0][1]))
        for need, order in (({"SYS": (0.6, 0.5), PM: (0.6,)}, by_pmid), ({"SYS": (0.6, 0.5), PM: (0.6, 0.5)}, pairs)):
            for g, s in order[:60]:
                gv = via_stub("GND", g, p15)
                sv = gv and via_stub("SYS", s, p9)
                if not sv:
                    for it in gv or []:
                        drop(it)
                    continue
                added, widths = gv + sv, []
                for net, a, c in legs:
                    tr, w = route_b(net, a or s, c, widths=need[net], box=box)
                    if tr is None:
                        break
                    added += tr
                    widths.append(w)
                if len(widths) == 3:
                    print(f"  U101.15: GND via at ({g[0]:.3f}, {g[1]:.3f}); pin 9 SYS via at ({s[0]:.3f}, {s[1]:.3f});"
                          f" SYS {widths[0]} / {widths[1]} mm and CHG_PMID {widths[2]} mm re-routed on B.Cu")
                    done = True
                    break
                for it in added:
                    drop(it)
            if done:
                break
        if not done:
            for o in old:
                b.Add(o)
            print("  U101.15: no room found, owner copper restored")
    # U303: the VBUS_B track on B.Cu that walls pin 3 in is re-routed (maze router) around a GND via below pin 3
    t = find_track("VBUS_B", (101.785, 83.703), (104.555, 83.703))
    t2 = find_track("VBUS_B", (104.555, 83.703), (104.755, 83.903))
    if t is None or t2 is None:
        print("  U303: VBUS_B track not where expected, left as it is")
        return
    drop(t)
    drop(t2)
    # C303 pad 2 has two GND vias; the one at (103.045, 84.903) (and its stub) goes, so that 0.6 mm fits past
    # the new via (the pad keeps its track to the via at (103.005, 85.453))
    extra = [find_via("GND", 103.045, 84.903), track_on("GND", pcbnew.F_Cu, (103.345, 84.903), (103.045, 84.903))]
    if all(extra) and track_on("GND", pcbnew.F_Cu, (103.355, 84.903), (103.005, 85.453)):
        for it in extra:
            drop(it)
    pad = (102.305, 82.953)
    cands = sorted(((102.305 + dx * 0.025, 82.953 + dy * 0.025) for dx in range(-8, 9) for dy in range(12, 40)),
                   key=lambda q: math.hypot(q[0] - pad[0], q[1] - pad[1]))
    # the VBUS_B via beside pin 2 may step aside (its F.Cu stub from pin 2 follows) to make room; VBUS_B (USB
    # input, up to 3 A) is first tried in the owner's 0.6 mm, then 0.5 mm
    home, goal = (101.785, 83.703), (104.755, 83.903)
    vb = find_via("VBUS_B", *home)
    moves = sorted(((dx * 0.025, dy * 0.025) for dx in range(-12, 5) for dy in range(-4, 13)), key=lambda d: math.hypot(*d))
    box = (OX, 80.0, OX + W, 88.0)
    for need, tries in (((0.6,), 40), ((0.6, 0.5), 3)):
        start = home
        for dx, dy in moves:
            q = (home[0] + dx, home[1] + dy)
            move_node_to("VBUS_B", start, q)
            start = q
            stubs = [e for e, _ in node_items(vb.GetNetCode(), vb.GetPosition())[1]]
            items = copper()
            if not (is_clear(vb, items) and all(is_clear(e, items) for e in stubs)):
                continue
            for c in cands:
                gv = via_stub("GND", c, pad, width=0.15)
                if not gv:
                    continue
                tr, w = route_b("VBUS_B", start, goal, widths=need, box=box, detour=1.5)
                if tr:
                    print(f"  U303.3: GND via at ({c[0]:.3f}, {c[1]:.3f}); VBUS_B via moved to ({start[0]:.3f},"
                          f" {start[1]:.3f}); VBUS_B re-routed on B.Cu, {w} mm, {len(tr)} segments")
                    break
                for it in gv:
                    drop(it)
                tries -= 1
                break                                      # next via position
            else:
                continue
            if tr or tries <= 0:
                break
        if tr:
            break
        move_node_to("VBUS_B", start, home)
    if not tr:
        b.Add(t)
        b.Add(t2)
        print("  U303.3: no room for the GND via, owner copper restored")
    # GND pads whose pour piece had no via, reported by DRC only as an unconnected zone piece
    for ref, num in (("U104", "4"), ("U106", "2")):
        gnd_via_stub(ref, num, reach=1.5)
    # U201 (radio module) pads 29 and 30: one via between them; CC1_B on B.Cu re-routed below it
    old = [track_on("CC1_B", pcbnew.B_Cu, (99.080, 87.586), (99.982, 88.488)),
           track_on("CC1_B", pcbnew.B_Cu, (99.982, 88.488), (105.520, 88.488))]
    if any(o is None for o in old):
        print("  U201: CC1_B not where expected, left as it is")
        return
    for o in old:
        drop(o)
    p29, p30 = (100.755, 88.653), (99.655, 88.653)
    spot = None
    for q in sorted(((100.205 + dx * 0.025, 88.60 + dy * 0.0125) for dx in range(-8, 9) for dy in range(0, 12)),
                    key=lambda q: abs(q[0] - 100.205) + abs(q[1] - 88.653)):
        added = via_stub("GND", q, p30, width=0.2)
        if not added:
            continue
        t = pcbnew.PCB_TRACK(b)
        t.SetWidth(mm(0.2))
        t.SetLayer(pcbnew.F_Cu)
        t.SetNet(net_("GND"))
        t.SetStart(P(*p29))
        t.SetEnd(P(*q))
        if is_clear(t, copper()):
            b.Add(t)
            spot = q
            break
        for it in added:
            drop(it)
    tr, w = route_b("CC1_B", (99.080, 87.586), (105.520, 88.488), widths=(0.15,), box=(OX, 84.0, OX + W, 93.0)) if spot else (None, None)
    if not tr:
        for o in old:
            b.Add(o)
        print("  U201.29/30: no room, CC1_B restored")
        return
    print(f"  U201.29/30: GND via at ({spot[0]:.3f}, {spot[1]:.3f}); CC1_B re-routed below it, {len(tr)} segments")


# ----------------------------------------------------------------------------------------------- 7. labels
FONT = "Univers Next Pro"         # the owner's typeface (assembly layer)
SILK_FONT = os.environ.get("KO_SILK_FONT", "Univers Next Pro Medium")   # + bold = the Black cut (upright)
SILK_BOLD = os.environ.get("KO_SILK_BOLD", "1") == "1"
SILK_W = float(os.environ.get("KO_SILK_W", "0.85"))                     # character width / height
LABEL_H = float(os.environ.get("KO_SILK_H", "0.9"))   # board rule >= 0.8 mm; at 0.9 mm the Black cut keeps its strokes


def set_face(t, face, bold=False):
    t.SetUnresolvedFontName(face)
    t.ResolveFont(None)
    t.SetBold(bold)
    t.SetItalic(False)


def step_labels():
    """Reference designators in Univers Next Pro, 0.8 mm, bold, on the silkscreen of the part's side, placed on the
    nearest spot clear of pads, other parts' courtyards, other labels and the board edge; a part with no room
    keeps its designator on the assembly drawing (Fab layer) only. All other silkscreen text -> Univers Next Pro."""
    edge = b.GetBoardEdgesBoundingBox()
    edge.Inflate(-mm(0.25))
    placed = []
    for d in b.GetDrawings():                      # board texts (logo, licence, rev) stay where the owner put them
        if d.GetClass() == "PCB_TEXT" and d.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
            placed.append((d.GetLayer(), d.GetBoundingBox()))
    for f in b.GetFootprints():
        for g in f.GraphicalItems():               # wire-pad labels etc. drawn in the footprints
            if g.GetClass() == "PCB_TEXT" and g.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                set_face(g, SILK_FONT, SILK_BOLD)
                if g.GetTextHeight() < mm(LABEL_H):
                    g.SetTextSize(pcbnew.VECTOR2I(mm(LABEL_H * 0.65), mm(LABEL_H)))
                placed.append((g.GetLayer(), g.GetBoundingBox()))
            if g.GetClass() == "PCB_TEXT" and g.GetLayer() in (pcbnew.F_Fab, pcbnew.B_Fab):
                set_face(g, FONT)
    pads = {pcbnew.F_SilkS: [], pcbnew.B_SilkS: []}
    yards = {pcbnew.F_SilkS: [], pcbnew.B_SilkS: []}
    for f in b.GetFootprints():
        silk = pcbnew.B_SilkS if f.IsFlipped() else pcbnew.F_SilkS
        crt = pcbnew.B_CrtYd if f.IsFlipped() else pcbnew.F_CrtYd
        for p in f.Pads():
            for lay, cu in ((pcbnew.F_SilkS, pcbnew.F_Cu), (pcbnew.B_SilkS, pcbnew.B_Cu)):
                if p.IsOnLayer(cu):
                    bb = p.GetBoundingBox()
                    bb.Inflate(mm(0.1))
                    pads[lay].append(bb)
        f.BuildCourtyardCaches()
        if f.GetCourtyard(crt).OutlineCount():
            yards[silk].append((f.GetReference(), f.GetCourtyard(crt).BBox()))
    # vias are mask-tented, but keep labels off them where possible for readability
    on_fab = []
    # big parts first: they have the most room around them
    order = sorted(b.GetFootprints(), key=lambda f: -f.GetBoundingBox(False).GetArea())
    for f in order:
        ref = f.Reference()
        silk = pcbnew.B_SilkS if f.IsFlipped() else pcbnew.F_SilkS
        set_face(ref, SILK_FONT, SILK_BOLD)
        ref.SetTextSize(pcbnew.VECTOR2I(mm(LABEL_H * SILK_W), mm(LABEL_H)))
        ref.SetTextThickness(mm(0.15))
        ref.SetLayer(silk)
        ref.SetMirrored(f.IsFlipped())
        ref.SetKeepUpright(True)
        ref.SetVisible(True)
        own = f.GetBoundingBox(False)
        c = own.GetCenter()
        hw, hh = own.GetWidth() // 2, own.GetHeight() // 2
        cands = []
        for rot in (0, 90):
            for k in range(0, 12):
                gap = mm(0.15 + 0.15 * k)
                for dx, dy in ((0, -1), (0, 1), (1, 0), (-1, 0), (1, -1), (-1, -1), (1, 1), (-1, 1)):
                    cands.append((k + (0.5 if dx and dy else 0) + (0.2 if rot else 0), rot,
                                  pcbnew.VECTOR2I(int(c.x + dx * (hw + gap + (mm(LABEL_H) if dx else 0))),
                                                  int(c.y + dy * (hh + gap + mm(LABEL_H) / 2)))))
        cands.sort(key=lambda t: t[0])
        done = False
        for _, rot, q in cands:
            ref.SetTextAngleDegrees(rot)
            ref.SetPosition(q)
            bb = ref.GetBoundingBox()
            if not edge.Contains(bb):
                continue
            if any(bb.Intersects(o) for o in pads[silk]):
                continue
            if any(r_ != f.GetReference() and bb.Intersects(o) for r_, o in yards[silk]):
                continue
            g = pcbnew.BOX2I(bb.GetOrigin(), bb.GetSize())
            g.Inflate(mm(0.1))
            if any(lay == silk and g.Intersects(o) for lay, o in placed):
                continue
            placed.append((silk, bb))
            done = True
            break
        if not done:
            ref.SetLayer(pcbnew.B_Fab if f.IsFlipped() else pcbnew.F_Fab)
            set_face(ref, FONT)
            ref.SetTextAngleDegrees(0)
            ref.SetPosition(c)
            ref.SetTextSize(pcbnew.VECTOR2I(mm(0.4), mm(0.4)))
            ref.SetTextThickness(mm(0.06))
            on_fab.append(f.GetReference())
        # the Value stays on the assembly layer, hidden
        set_face(f.Value(), FONT)
        f.Value().SetVisible(False)
    n = len(b.GetFootprints()) - len(on_fab)
    print(f"  {n} designators on the silkscreen; {len(on_fab)} on the assembly drawing only: {', '.join(sorted(on_fab))}")


BOARD_TEXTS = ("JLCJLCJLCJLC", "CERN-OHL-S-2.0", "KO core rev A")


def step_silkfix():
    """Silkscreen left over from the 19 x 80 mm strip and labels DRC flags: the board texts (JLCPCB order-number
    placeholder, licence, board name) sat 26 mm below the board and go onto free bottom silkscreen; BAT+ / BAT-
    move off the board edge; labels whose Univers strokes come out too thin (DRC text_thickness) get bigger;
    U105 and U201 move their designators off their own outline. Each text goes to the nearest spot clear of pads,
    other silkscreen and the board edge (vias are tented: text may cross them); a text with no room stays put."""
    edge = b.GetBoardEdgesBoundingBox()
    edge.Inflate(-mm(0.3))

    def boxes(silk, skip):
        cu = pcbnew.B_Cu if silk == pcbnew.B_SilkS else pcbnew.F_Cu
        out = []
        for f in b.GetFootprints():
            out += [pd.GetBoundingBox() for pd in f.Pads() if pd.IsOnLayer(cu)]
            for g in list(f.GraphicalItems()) + [f.Reference()]:
                if g.GetLayer() == silk and g.m_Uuid.AsString() != skip:
                    if g.GetClass() != "PCB_FIELD" or g.IsVisible():
                        out.append(g.GetBoundingBox())
        out += [d.GetBoundingBox() for d in b.GetDrawings() if d.GetLayer() == silk and d.m_Uuid.AsString() != skip]
        return out

    def place(t, near, rots=(0, 90), reach=25.0, sizes=(None,), margin=0.15):
        obs = boxes(t.GetLayer(), t.m_Uuid.AsString())
        keep = (t.GetPosition(), t.GetTextAngleDegrees(), t.GetTextSize())
        n = int(reach * 10)
        cands = sorted(((dx * 0.1, dy * 0.1) for dx in range(-n, n + 1) for dy in range(-n, n + 1)),
                       key=lambda d: math.hypot(*d))
        for h in sizes:
            if h:
                hh, ww = h if isinstance(h, tuple) else (h, h * SILK_W)
                t.SetTextSize(pcbnew.VECTOR2I(mm(ww), mm(hh)))
            for dx, dy in cands:
                for rot in rots:
                    t.SetTextAngleDegrees(rot)
                    t.SetPosition(P(near[0] + dx, near[1] + dy))
                    bb = t.GetBoundingBox()
                    if not edge.Contains(bb):
                        continue
                    g = pcbnew.BOX2I(bb.GetOrigin(), bb.GetSize())
                    g.Inflate(mm(margin))
                    if not any(g.Intersects(o) for o in obs):
                        return True
        t.SetPosition(keep[0])
        t.SetTextAngleDegrees(keep[1])
        t.SetTextSize(keep[2])
        return False

    def report(t, ok):
        x, y = pcbnew.ToMM(t.GetPosition().x), pcbnew.ToMM(t.GetPosition().y)
        print(f"  {t.GetText()!r}: " + (f"({x:.2f}, {y:.2f}), {t.GetTextAngleDegrees():.0f} deg, "
                                         f"{pcbnew.ToMM(t.GetTextHeight()):.1f} mm" if ok else "no room, left as it was"))

    def here(t):
        return pcbnew.ToMM(t.GetPosition().x), pcbnew.ToMM(t.GetPosition().y)

    # upright, side by side in the free middle of the bottom, well apart from the designators
    for d in b.GetDrawings():
        if d.GetClass() == "PCB_TEXT" and d.GetLayer() == pcbnew.B_SilkS and d.GetText() in BOARD_TEXTS:
            set_face(d, SILK_FONT, SILK_BOLD)
            d.SetTextSize(pcbnew.VECTOR2I(mm(LABEL_H * SILK_W), mm(LABEL_H)))
            d.SetPosition(P(OX - 50, OY))                 # out of the way while the others are placed
    for d in b.GetDrawings():
        if d.GetClass() == "PCB_TEXT" and d.GetLayer() == pcbnew.B_SilkS and d.GetText() in BOARD_TEXTS:
            report(d, place(d, (OX + W - 4.2, OY + 26.0), rots=(90,), margin=0.35))
    thin = ((1.0, 1.0), (1.1, 1.0), (1.2, 1.1))     # (height, width): wider glyphs keep thicker stems
    for f in b.GetFootprints():
        ref = f.GetReference()
        if ref in ("C106", "TP506", "TP516", "TP509"):
            report(f.Reference(), place(f.Reference(), here(f.Reference()), reach=3.0, sizes=thin))
        if ref in ("U105", "U201"):
            report(f.Reference(), place(f.Reference(), here(f.Reference()), reach=3.0))
        for g in f.GraphicalItems():
            if g.GetClass() == "PCB_TEXT" and g.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                if ref == "J101":                         # no room below the pads: just above its own pad
                    pad = next(pd for pd in f.Pads() if pd.GetNumber() == ("1" if "+" in g.GetText() else "2"))
                    px, py = pcbnew.ToMM(pad.GetPosition().x), pcbnew.ToMM(pad.GetPosition().y)
                    side = -1 if "+" in g.GetText() else 1   # else upright on the outer side of its pad
                    report(g, place(g, (px, py - 1.65), rots=(0,), reach=0.5)
                           or place(g, (px + side * 1.35, py), rots=(90,), reach=0.6)
                           or place(g, (px + side * 2.1, py + 0.3), rots=(0,), reach=0.6))
                if ref == "J503" and g.GetText() == "V5":
                    report(g, place(g, here(g), rots=(g.GetTextAngleDegrees(),), reach=1.5, sizes=thin))
    # footprint outlines the owner's tight placement makes collide (silk_overlap / silk_over_copper)
    for f in b.GetFootprints():
        ref = f.GetReference()
        for g in list(f.GraphicalItems()):
            if g.GetClass() != "PCB_SHAPE" or g.GetLayer() not in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                continue
            if ref == "R108":                          # wedged between the pin-1 marks of U104 and U106; no polarity
                f.Remove(g)
                KEEP.append(g)
            elif ref == "U104" and g.GetShapeStr() == "Polygon":
                pad = next(pd for pd in b.FindFootprintByReference("R108").Pads() if pd.GetNumber() == "2")
                if g.GetBoundingBox().GetTop() < pad.GetBoundingBox().GetBottom() + mm(0.08):
                    g.Move(P(0, 0.1) - P(0, 0))        # pin-1 mark 0.1 mm off R108 pad 2, still above pin 1
            elif ref in ("TP522", "TP523") and g.GetShapeStr() == "Circle":
                pad = next(iter(f.Pads()))             # the ring sat on the pad edge
                g.SetRadius(pad.GetSize(pcbnew.B_Cu).x // 2 + mm(0.16))
    print("  R108 outline removed, U104 pin-1 mark 0.1 mm lower, TP522 / TP523 rings 0.15 mm wider")


def fill():
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())


if "sync" in STEPS:
    print("1. footprints from the schematic")
    step_sync()
if "pours" in STEPS:
    print("2. pours")
    step_pours()
if "fanout" in STEPS:
    print("3. GND fan-out")
    step_fanout()
if "fixes" in STEPS:
    print("4a. owner copper closer than the rules")
    fix_u101_vbus()
    manual_fixes()
if "route" in STEPS:
    print("4. open connections")
    step_route()
if "fixes" in STEPS:
    print("5. clearance fixes")
    step_fixes()
if "labels" in STEPS:
    print("7. labels")
    step_labels()
if "stitch" in STEPS:
    print("6. GND stitching")
    step_stitch()
    step_gnd_route()
    step_gnd_route(pitch=0.025, clr=0.158)
    step_gnd_pads()
    step_stitch(grid=False)
if "gndpins" in STEPS:
    print("6b. walled-in GND pins")
    step_gnd_pins()
if "silkfix" in STEPS:
    print("7b. silkscreen fixes")
    step_silkfix()
fill()
b.Save(PCB)
print("saved", PCB)
