"""D-71: 100 kOhm in series between each USB-C CC line and its nRF52840 analog input (R313-R316).

Without them the unpowered nRF52840 (power switch off, or battery flat) clamps CC through its input protection
diodes to about 0.6 V; a 3 A source reads that as Ra and never turns VBUS on, so the board would not charge.

For each net (CC1, CC2, CC1_B, CC2_B) the script finds the copper branch that runs from the module pad to the
first junction (the Rd resistor / ESD node), cuts one segment of it and puts the 0402 resistor on F.Cu over that
segment: pad 1 on the connector side (net CCx), pad 2 on the module side (new net CCx_ADC). If the segment is on an
inner or bottom layer, the cut ends rise to F.Cu through two 0.45 / 0.2 mm vias. Only positions whose new copper
keeps 0.15 mm to all other copper, 0.35 mm to the board edge and whose courtyard overlaps no other courtyard are
taken; the shortest stubs win. Everything else on the board stays as it is. Pours are refilled, KiCad DRC must stay
clean before the board is saved.

Run with KiCad's Python:
    /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
        hardware/core/tools/d71_cc_series.py hardware/core/ko-core.kicad_pcb
"""
import json
import math
import pathlib
import shutil
import subprocess
import sys
import tempfile

import pcbnew

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tools"))   # hardware/tools: maze.py

PCB = sys.argv[1]
KICAD_CLI = shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
FPLIB = "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints/Resistor_SMD.pretty"
SHEET = "/70ee7887-3ba5-52d6-9ea0-f931cba6c248/"          # USB sheet (gen_schematic.py, deterministic UUIDs)
PARTS = {  # ref: (connector-side net, MCU net, module pad, symbol UUID)
    "R313": ("/USB/CC1", "CC1_ADC", "15", "79d2a6b2-8fbf-548a-ae21-afdb252e18ac"),
    "R314": ("/USB/CC2", "CC2_ADC", "12", "f023e80b-5138-58fa-afdf-f179fb150186"),
    "R315": ("CC1_B", "CC1_B_ADC", "19", "c98d2955-7cfc-57dd-9106-d7a58928e0b1"),
    "R316": ("CC2_B", "CC2_B_ADC", "21", "160388d3-0763-50c8-a2e1-009a578a726c"),
}
CLR, HOLE_CLR, EDGE = 0.16, 0.26, 0.35
VIA_D, VIA_H, W = 0.45, 0.2, 0.15
CU = [pcbnew.F_Cu, pcbnew.In1_Cu, pcbnew.In2_Cu, pcbnew.B_Cu]
BOTTOM = set(filter(None, __import__("os").environ.get("KO_BOTTOM", "").split(",")))   # refs placed on B.Cu
RL, CRT = pcbnew.F_Cu, pcbnew.F_CrtYd           # resistor side; set per part in try_part
REROUTE = set(filter(None, __import__("os").environ.get("KO_REROUTE", "").split(",")))  # skip the inline search

mm = pcbnew.FromMM
b = pcbnew.LoadBoard(PCB)
KEEP = []
EB = b.GetBoardEdgesBoundingBox()
X0, Y0 = pcbnew.ToMM(EB.GetX()) + EDGE, pcbnew.ToMM(EB.GetY()) + EDGE
X1, Y1 = pcbnew.ToMM(EB.GetRight()) - EDGE, pcbnew.ToMM(EB.GetBottom()) - EDGE


def P(x, y):
    return pcbnew.VECTOR2I(mm(x), mm(y))


def xy(v):
    return (pcbnew.ToMM(v.x), pcbnew.ToMM(v.y))


def net(name):
    n = b.FindNet(name)
    if n is None:
        n = pcbnew.NETINFO_ITEM(b, name)
        b.Add(n)
    return n


def poly(it, layer, clr):
    sp = pcbnew.SHAPE_POLY_SET()
    it.TransformShapeToPolygon(sp, layer, mm(clr), mm(0.002), pcbnew.ERROR_OUTSIDE)
    return sp


def collide(a, layer, c, clr):
    pa = poly(a, layer, clr)
    pa.BooleanIntersection(poly(c, layer, 0))
    return pa.OutlineCount() > 0


def on(it, layer):
    return it.IsOnLayer(layer)


def copper():
    out = [p for f in b.GetFootprints() for p in f.Pads()]
    out += list(b.GetTracks())
    out += [d for d in b.GetDrawings() if d.IsOnCopperLayer()]
    return out


def clear(new, obstacles):
    """new: list of (item, layers). True if every item keeps CLR (and vias HOLE_CLR) to every obstacle."""
    for it, layers in new:
        box = it.GetBoundingBox()
        x0, y0 = pcbnew.ToMM(box.GetX()), pcbnew.ToMM(box.GetY())
        if x0 < X0 or y0 < Y0 or pcbnew.ToMM(box.GetRight()) > X1 or pcbnew.ToMM(box.GetBottom()) > Y1:
            return False
        box.Inflate(mm(0.7))
        for o in obstacles:
            if not o.GetBoundingBox().Intersects(box):
                continue
            for layer in layers:
                if on(o, layer) and collide(it, layer, o, CLR):
                    return False
            if it.GetClass() == "PCB_VIA":
                drilled = o.GetClass() == "PCB_VIA" or (o.GetClass() == "PAD" and o.HasHole())
                if drilled:
                    od = o.GetDrill() if o.GetClass() == "PCB_VIA" else o.GetDrillSize().x
                    d = (o.GetPosition() - it.GetPosition()).EuclideanNorm()
                    if d < it.GetDrill() / 2 + od / 2 + mm(0.25):
                        return False
    return True


def courtyards():
    out = []
    for f in b.GetFootprints():
        for g in f.GraphicalItems():
            if g.GetLayer() == CRT:
                out.append((f.GetReference(), f.GetBoundingBox(False, False)))
                break
    boxes = []
    for f in b.GetFootprints():
        shapes = [g for g in f.GraphicalItems() if g.GetLayer() == CRT]
        if not shapes:
            continue
        bb = shapes[0].GetBoundingBox()
        for g in shapes[1:]:
            bb.Merge(g.GetBoundingBox())
        boxes.append((f.GetReference(), bb))
    return boxes


YARDS = courtyards()


def yard_free(fp):
    """Courtyard boxes (line width taken off: the outline is drawn 0.05 mm wide) must not overlap."""
    shapes = [g for g in fp.GraphicalItems() if g.GetLayer() == CRT]
    bb = shapes[0].GetBoundingBox()
    for g in shapes[1:]:
        bb.Merge(g.GetBoundingBox())
    bb.Inflate(-mm(0.03))
    for _, o in YARDS:
        o2 = pcbnew.BOX2I(o.GetPosition(), o.GetSize())
        o2.Inflate(-mm(0.03))
        if bb.Intersects(o2):
            return False
    return True


# ------------------------------------------------------------------------------------------ the branch
def key(p):
    return (round(p[0], 2), round(p[1], 2))


def branch(netname, mpad):
    """Ordered track segments (and vias) from module pad `mpad` to the first junction or other pad."""
    tracks = [t for t in b.GetTracks() if t.GetNetname() == netname]
    segs = [t for t in tracks if t.GetClass() == "PCB_TRACK" and t.GetLength() > mm(0.005)]
    vias = {key(xy(v.GetPosition())): v for v in tracks if v.GetClass() == "PCB_VIA"}
    pads = [p for f in b.GetFootprints() for p in f.Pads() if p.GetNetname() == netname]
    start = next(p for p in pads if p.GetParentFootprint().GetReference() == "U201" and p.GetNumber() == mpad)

    def pad_at(pt, layer):
        for p in pads:
            if p.IsOnLayer(layer) and p.HitTest(P(*pt)):
                return p
        return None

    def ends(t):
        return [xy(t.GetStart()), xy(t.GetEnd())]

    def touching(pt, layer_any=True):
        """segments with an end at pt (any layer if a via sits there)"""
        k = key(pt)
        out = []
        for t in segs:
            for e in ends(t):
                if key(e) == k or math.dist(e, pt) < 0.012:
                    out.append(t)
        return out

    def mid_touch(pt, layer):
        """another segment of this layer passes through pt (a T junction), not just ends there"""
        for t in segs:
            if t.GetLayer() != layer:
                continue
            a, c = ends(t)
            if math.dist(a, pt) < 0.012 or math.dist(c, pt) < 0.012:
                continue
            L = math.dist(a, c)
            u = ((c[0] - a[0]) / L, (c[1] - a[1]) / L)
            s = (pt[0] - a[0]) * u[0] + (pt[1] - a[1]) * u[1]
            if 0 < s < L and abs(-(pt[0] - a[0]) * u[1] + (pt[1] - a[1]) * u[0]) < 0.012:
                return True
        return False

    order, used = [], set()
    cur_pt, cur_layer = None, None
    # first segment: the one ending inside the module pad
    first = [t for t in segs if t.GetLayer() == pcbnew.F_Cu
             and sum(start.HitTest(P(*e)) for e in ends(t)) == 1]
    assert len(first) == 1, (netname, len(first))
    t = first[0]
    while True:
        used.add(id(t))
        a, c = ends(t)
        far = c if start.HitTest(P(*a)) or (order and math.dist(a, order[-1][1]) < 0.012) else a
        near = a if far == c else c
        order.append((t, far, near))
        layer = t.GetLayer()
        v = vias.get(key(far))
        if pad_at(far, layer) is not None and pad_at(far, layer) is not start:
            break
        if mid_touch(far, layer):
            break
        nxt = [s for s in touching(far) if id(s) not in used and (v is not None or s.GetLayer() == layer)]
        if len(nxt) != 1:
            break
        if v is not None:
            order.append((v, far, far))
        t = nxt[0]
    return start, order


# ------------------------------------------------------------------------------------------ placement
def make_fp():
    fp = pcbnew.FootprintLoad(FPLIB, "R_0402_1005Metric")
    fp.SetFPID(pcbnew.LIB_ID("Resistor_SMD", "R_0402_1005Metric"))
    return fp


def rename_net(old, new):
    """CC1 and CC2 now stay on the USB sheet, so the schematic names them /USB/CC1 and /USB/CC2."""
    o = b.FindNet(old)
    if o is None or b.FindNet(new) is not None:
        return
    n = net(new)
    items = [p for f in b.GetFootprints() for p in f.Pads()] + list(b.GetTracks()) + list(b.Zones()) + \
        [d for d in b.GetDrawings() if d.IsOnCopperLayer()]
    moved = 0
    for it in items:
        if it.GetNetCode() == o.GetNetCode():
            it.SetNet(n)
            moved += 1
    print(f"net {old} -> {new} ({moved} items)")


def candidates(netname, adcname, start, order):
    """Yield (cost, plan) for every way to cut one straight segment of the branch."""
    segs = [(i, o) for i, o in enumerate(order) if o[0].GetClass() == "PCB_TRACK"]
    for i, (t, far, near) in segs:
        layer = t.GetLayer()
        # near = module side, far = connector side
        L = math.dist(near, far)
        if L < 0.6:
            continue
        ux, uy = (far[0] - near[0]) / L, (far[1] - near[1]) / L
        need_via = layer != RL
        steps = [k * 0.1 for k in range(int(L / 0.1) + 1)]
        mid = ((near[0] + far[0]) / 2, (near[1] + far[1]) / 2)
        span = L / 2 + 1.8
        for ang in (0, 90, 45, 135):
            a = math.radians(ang)
            dx, dy = math.cos(a) * 0.51, math.sin(a) * 0.51
            for gx in range(-int(span * 10), int(span * 10) + 1, 1):
                for gy in range(-int(span * 10), int(span * 10) + 1, 1):
                    cx, cy = mid[0] + gx * 0.1, mid[1] + gy * 0.1
                    along = (cx - near[0]) * ux + (cy - near[1]) * uy
                    perp = abs(-(cx - near[0]) * uy + (cy - near[1]) * ux)
                    if perp > 1.6 or along < -0.8 or along > L + 0.8:
                        continue
                    # pad 2 (module side) is the pad nearer to `near`
                    pA, pB = (cx - dx, cy - dy), (cx + dx, cy + dy)
                    if math.dist(pA, near) > math.dist(pB, near):
                        pA, pB = pB, pA
                    p2, p1 = pA, pB
                    # cut points on the segment: s2 (module side) <= s1 (connector side)
                    def proj(p):
                        return (p[0] - near[0]) * ux + (p[1] - near[1]) * uy
                    gap = (VIA_D + 0.3) if need_via else 0.35
                    s2 = min(max(proj(p2), 0.0), L)
                    s1 = min(max(proj(p1), 0.0), L)
                    if s1 - s2 < gap:
                        if s2 + gap <= L:
                            s1 = s2 + gap
                        elif s1 - gap >= 0:
                            s2 = s1 - gap
                        else:
                            continue
                    q2 = (near[0] + ux * s2, near[1] + uy * s2)
                    q1 = (near[0] + ux * s1, near[1] + uy * s1)
                    best = (math.dist(q2, p2) + math.dist(q1, p1), s2, s1, q2, q1)
                    if best is None or best[0] > 3.5:
                        continue
                    cost, s2, s1, q2, q1 = best
                    if need_via and (math.dist(q2, p2) < 0.55 or math.dist(q1, p1) < 0.55):
                        continue
                    yield (cost + (1.0 if need_via else 0.0), dict(seg=t, near=near, far=far, layer=layer,
                           q2=q2, q1=q1, p2=p2, p1=p1, rot=ang, c=(cx, cy), via=need_via, idx=i))


def build(plan, netname, adcname):
    """Detached items for a plan: footprint, stubs, vias, the two remaining pieces of the cut segment."""
    fp = make_fp()
    fp.SetPosition(P(*plan["c"]))
    if RL == pcbnew.B_Cu:
        fp.SetParent(b)
        fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
    for ang in range(0, 360, 45):          # the orientation that puts pad 1 on p1 and pad 2 on p2
        fp.SetOrientationDegrees(ang)
        pads = {p.GetNumber(): p for p in fp.Pads()}
        if math.dist(xy(pads["1"].GetPosition()), plan["p1"]) < 0.05 and \
                math.dist(xy(pads["2"].GetPosition()), plan["p2"]) < 0.05:
            break
    pads = {p.GetNumber(): p for p in fp.Pads()}
    assert math.dist(xy(pads["1"].GetPosition()), plan["p1"]) < 0.05, "pad orientation"
    items = []

    def trk(a, c, layer, n, width=W):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(P(*a))
        t.SetEnd(P(*c))
        t.SetLayer(layer)
        t.SetWidth(mm(width))
        t.SetNet(net(n))
        return t

    w = pcbnew.ToMM(plan["seg"].GetWidth())
    pieces = []
    if math.dist(plan["near"], plan["q2"]) > 0.01:
        pieces.append(trk(plan["near"], plan["q2"], plan["layer"], adcname, w))
    if math.dist(plan["q1"], plan["far"]) > 0.01:
        pieces.append(trk(plan["q1"], plan["far"], plan["layer"], netname, w))
    stubs = [trk(plan["q2"], plan["p2"], RL, adcname), trk(plan["q1"], plan["p1"], RL, netname)]
    stubs = [s if s.GetLength() > mm(0.01) else None for s in stubs]   # pads right on the track: no stub
    vias = []
    if plan["via"]:
        for q, n in ((plan["q2"], adcname), (plan["q1"], netname)):
            v = pcbnew.PCB_VIA(b)
            v.SetWidth(mm(VIA_D))
            v.SetDrill(mm(VIA_H))
            v.SetPosition(P(*q))
            v.SetNet(net(n))
            vias.append(v)
    pads["1"].SetNet(net(netname))
    pads["2"].SetNet(net(adcname))
    return fp, pads, pieces, stubs, vias


def try_part(ref, netname, adcname, mpad, uuid):
    global RL, CRT, YARDS
    RL, CRT = (pcbnew.B_Cu, pcbnew.B_CrtYd) if ref in BOTTOM else (pcbnew.F_Cu, pcbnew.F_CrtYd)
    YARDS = courtyards()
    start, order = branch(netname, mpad)
    print(f"{ref}: {netname} branch from U201.{mpad}: " + " -> ".join(
        f"{b.GetLayerName(o[0].GetLayer()) if o[0].GetClass() == 'PCB_TRACK' else 'via'}" for o in order))
    branch_ids = {o[0].m_Uuid.AsString() for o in order}
    allcu = copper()
    tried = 0
    for cost, plan in sorted(candidates(netname, adcname, start, order), key=lambda x: x[0]):
        fp, pads, pieces, stubs, vias = build(plan, netname, adcname)
        if not yard_free(fp):
            continue
        tried += 1
        if tried > 40000:
            break
        cut = plan["seg"].m_Uuid.AsString()
        idx = plan["idx"]
        module_side = {o[0].m_Uuid.AsString() for o in order[:idx]} | {start.m_Uuid.AsString()}
        # obstacles: everything, minus the cut segment; same-net copper only counts where the net changes
        obst_adc = [o for o in allcu if o.m_Uuid.AsString() != cut and o.m_Uuid.AsString() not in module_side
                    and o.GetNetname() != adcname]
        obst_cc = [o for o in allcu if o.m_Uuid.AsString() != cut and
                   (o.GetNetname() != netname or o.m_Uuid.AsString() in module_side)]
        new_adc = [(pads["2"], [RL])] + ([(stubs[0], [RL])] if stubs[0] else []) + \
                  [(p, [plan["layer"]]) for p in pieces if p.GetNetname() == adcname] + \
                  ([(vias[0], CU)] if vias else [])
        new_cc = [(pads["1"], [RL])] + ([(stubs[1], [RL])] if stubs[1] else []) + \
                 ([(vias[1], CU)] if vias else [])
        # the two new halves must also keep clear of each other
        if not clear(new_adc, obst_adc + [pads["1"]] + [s for s in stubs[1:] if s] + vias[1:]):
            continue
        if not clear(new_cc, obst_cc):
            continue
        # apply
        KEEP.append(plan["seg"])
        b.Remove(plan["seg"])
        for it in pieces + [s for s in stubs if s] + vias:
            b.Add(it)
        fp.SetReference(ref)
        fp.SetValue("100k")
        fp.SetPath(pcbnew.KIID_PATH(SHEET + uuid))
        for k, v in (("LCSC", "C25741"), ("MPN", "0402WGF1003TCE")):
            fp.SetField(k, v)
            fp.GetField(k).SetVisible(False)
        fp.Reference().SetLayer(pcbnew.F_Fab if RL == pcbnew.F_Cu else pcbnew.B_Fab)   # no room for a silk label
        fp.Reference().SetTextSize(pcbnew.VECTOR2I(mm(0.5), mm(0.5)))
        fp.Reference().SetTextThickness(mm(0.08))
        b.Add(fp)
        for o in order[:idx]:
            o[0].SetNet(net(adcname))
        start.SetNet(net(adcname))
        YARDS.append((ref, [g for g in fp.GraphicalItems() if g.GetLayer() == CRT][0].GetBoundingBox()))
        c = plan["c"]
        print(f"  placed at ({c[0]:.2f}, {c[1]:.2f}) rot {plan['rot']} on the {b.GetLayerName(plan['layer'])} segment"
              f"{' with two vias' if plan['via'] else ''}; stubs {cost:.2f} mm ({tried} candidates checked)")
        return True
    print(f"  NO PLACE FOUND ({tried} candidates checked)")
    return False


# ------------------------------------------------------------------------------------------ fallback: reroute
def net_points(netname, skip=()):
    """(x, y, layer index) points of a net's copper for the maze router (F.Cu 0, In2.Cu 1, B.Cu 2)."""
    lay = {pcbnew.F_Cu: 0, pcbnew.In2_Cu: 1, pcbnew.B_Cu: 2}
    pts = []
    for f in b.GetFootprints():
        for pd in f.Pads():
            if pd.GetNetname() == netname and pd.m_Uuid.AsString() not in skip:
                c = xy(pd.GetPosition())
                pts += [(c[0], c[1], li) for l, li in lay.items() if pd.IsOnLayer(l)]
    for tr in b.GetTracks():
        if tr.GetNetname() != netname or tr.m_Uuid.AsString() in skip:
            continue
        if tr.GetClass() == "PCB_VIA":
            c = xy(tr.GetPosition())
            pts += [(c[0], c[1], li) for li in range(3)]
        elif tr.GetLayer() in lay:
            a, c = xy(tr.GetStart()), xy(tr.GetEnd())
            li = lay[tr.GetLayer()]
            pts += [(a[0], a[1], li), (c[0], c[1], li), ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2, li)]
    return pts


def stitching_vias():
    """GND vias with no track attached: pour stitching, free to move out of the way."""
    gnd = [tr for tr in b.GetTracks() if tr.GetNetname() == "GND"]
    ends = []
    for tr in gnd:
        if tr.GetClass() != "PCB_VIA":
            ends += [xy(tr.GetStart()), xy(tr.GetEnd())]
    pads = [pd for f in b.GetFootprints() for pd in f.Pads() if pd.GetNetname() == "GND"]
    out = []
    for v in gnd:
        if v.GetClass() != "PCB_VIA":
            continue
        vx, vy = xy(v.GetPosition())
        rad = v.GetWidth(pcbnew.F_Cu) / 2e6 + 0.05
        if any((ex - vx) ** 2 + (ey - vy) ** 2 < rad * rad for ex, ey in ends):
            continue   # a track ends on this via (even a few um off centre): not free to move
        if any(pd.HitTest(v.GetPosition(), mm(0.3)) for pd in pads):
            continue
        out.append(v)
    return out


def spots(order, start, removed_ids):
    """Free 0402 places on F.Cu within 3 mm of the branch, best (shortest new wiring) first."""
    pts = [xy(start.GetPosition())] + [o[1] for o in order] + [o[2] for o in order]
    junction = order[-1][1]
    mpad = xy(start.GetPosition())
    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
    soft = {v.m_Uuid.AsString() for v in stitching_vias()}
    obst = [o for o in copper() if o.m_Uuid.AsString() not in removed_ids and o.m_Uuid.AsString() not in soft]
    found = []
    global FP_PROBE
    FP_PROBE = make_fp()
    if RL == pcbnew.B_Cu:
        FP_PROBE.SetParent(b)
        FP_PROBE.Flip(FP_PROBE.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
    x = min(xs) - 3.0
    while x <= max(xs) + 3.0:
        y = min(ys) - 3.0
        while y <= max(ys) + 3.0:
            if X0 + 1.0 < x < X1 - 1.0 and Y0 + 1.0 < y < Y1 - 1.0 and \
                    min(math.dist((x, y), q) for q in pts) < 2.5:
                for rot in (0, 90):
                    fp = FP_PROBE
                    fp.SetPosition(P(x, y))
                    fp.SetOrientationDegrees(rot)
                    pads = {pd.GetNumber(): pd for pd in fp.Pads()}
                    # pad 1 (connector net) towards the junction, pad 2 towards the module pad
                    if math.dist(xy(pads["1"].GetPosition()), junction) > math.dist(xy(pads["2"].GetPosition()), junction):
                        fp.SetOrientationDegrees(rot + 180)
                        pads = {pd.GetNumber(): pd for pd in fp.Pads()}
                    if not yard_free(fp):
                        continue
                    if not clear([(pads["1"], [RL]), (pads["2"], [RL])], obst):
                        continue
                    cost = math.dist(xy(pads["1"].GetPosition()), junction) + \
                        math.dist(xy(pads["2"].GetPosition()), mpad)
                    found.append((cost, x, y, fp.GetOrientationDegrees()))
            y += 0.05
        x += 0.05
    found.sort()
    return found


def save_tmp():
    tmp = pathlib.Path(tempfile.mkdtemp()) / "ko-core.kicad_pcb"
    src = pathlib.Path(PCB).parent
    for f in ["ko-core.kicad_pro", "ko-core.kicad_dru", "fp-lib-table", "sym-lib-table"] + \
            [q.name for q in src.glob("*.kicad_sch")]:
        if (src / f).exists():
            shutil.copy(src / f, tmp.parent / f)
    shutil.copytree(src / "lib", tmp.parent / "lib")
    b.Save(str(tmp))
    return tmp


def reroute_part(ref, netname, adcname, mpad, uuid, max_spots=int(__import__("os").environ.get("KO_SPOTS", "30"))):
    import maze
    start, order = branch(netname, mpad)
    removed = [o[0] for o in order if o[0].GetClass() in ("PCB_TRACK", "PCB_VIA")]
    removed_ids = {o.m_Uuid.AsString() for o in removed}
    cand = spots(order, start, removed_ids)
    print(f"  reroute: {len(cand)} free places; branch of {len(removed)} items replaced")
    hw, vr, vd = 0.075, 0.225, 0.2
    for k, (cost, x, y, rot) in enumerate(cand[:max_spots]):
        for it in removed:
            b.Remove(it)
        area = [xy(start.GetPosition()), (x, y)] + [o[1] for o in order]
        xs_, ys_ = [q[0] for q in area], [q[1] for q in area]
        lifted = [v for v in stitching_vias()
                  if min(xs_) - 1.5 < xy(v.GetPosition())[0] < max(xs_) + 1.5
                  and min(ys_) - 1.5 < xy(v.GetPosition())[1] < max(ys_) + 1.5]
        for v in lifted:
            b.Remove(v)
        fp = make_fp()
        fp.SetPosition(P(x, y))
        if RL == pcbnew.B_Cu:
            fp.SetParent(b)
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
        fp.SetOrientationDegrees(rot)
        fp.SetReference(ref)
        fp.SetValue("100k")
        fp.SetPath(pcbnew.KIID_PATH(SHEET + uuid))
        for kk, v in (("LCSC", "C25741"), ("MPN", "0402WGF1003TCE")):
            fp.SetField(kk, v)
            fp.GetField(kk).SetVisible(False)
        fp.Reference().SetLayer(pcbnew.F_Fab if RL == pcbnew.F_Cu else pcbnew.B_Fab)
        fp.Reference().SetTextSize(pcbnew.VECTOR2I(mm(0.5), mm(0.5)))
        fp.Reference().SetTextThickness(mm(0.08))
        pads = {pd.GetNumber(): pd for pd in fp.Pads()}
        pads["1"].SetNet(net(netname))
        pads["2"].SetNet(net(adcname))
        old_start_net = start.GetNetname()
        start.SetNet(net(adcname))
        b.Add(fp)
        added = []
        r = maze.Router(b, (pcbnew.ToMM(EB.GetX()), pcbnew.ToMM(EB.GetY()), pcbnew.ToMM(EB.GetRight()),
                            pcbnew.ToMM(EB.GetBottom())), [pcbnew.F_Cu, pcbnew.In2_Cu, pcbnew.B_Cu],
                        clearance=0.18, hole_clearance=0.28)
        ok = True
        p1 = xy(pads["1"].GetPosition())
        p2 = xy(pads["2"].GetPosition())
        li0 = 0 if RL == pcbnew.F_Cu else 2
        jobs = [(netname, [(p1[0], p1[1], li0)], net_points(netname, {pads["1"].m_Uuid.AsString()})),
                (adcname, [(p2[0], p2[1], li0)], [(xy(start.GetPosition())[0], xy(start.GetPosition())[1], 0)])]
        for name, st, goals in jobs:
            code = b.FindNet(name).GetNetCode()
            path = None
            for margin in (4.0, 10.0):
                path, _ = r.route(code, st, goals, hw, vr, vd, margin=margin)
                if path:
                    break
            if not path:
                ok = False
                break
            segs, vias = r.simplify(path, code, hw)
            r.add(len(r.routes), code, segs, vias, hw, vr, vd)
            lays = [pcbnew.F_Cu, pcbnew.In2_Cu, pcbnew.B_Cu]
            for li, ptsl in segs:
                for a, c in zip(ptsl, ptsl[1:]):
                    tr = pcbnew.PCB_TRACK(b)
                    tr.SetStart(P(*a))
                    tr.SetEnd(P(*c))
                    tr.SetWidth(mm(0.15))
                    tr.SetLayer(lays[li])
                    tr.SetNet(b.FindNet(name))
                    b.Add(tr)
                    added.append(tr)
            for vx, vy in vias:
                v = pcbnew.PCB_VIA(b)
                v.SetPosition(P(vx, vy))
                v.SetWidth(mm(2 * vr))
                v.SetDrill(mm(vd))
                v.SetNet(b.FindNet(name))
                b.Add(v)
                added.append(v)
        back = []
        if ok:
            others = [o for o in copper()]
            for v in lifted:
                if clear([(v, CU)], others):
                    b.Add(v)
                    back.append(v)
                    others.append(v)
            pcbnew.ZONE_FILLER(b).Fill(b.Zones())
            d = drc(save_tmp())
            viol = d["violations"]
            if not viol and not d["unconnected_items"]:
                YARDS.append((ref, [g for g in fp.GraphicalItems() if g.GetLayer() == CRT][0].GetBoundingBox()))
                print(f"  placed at ({x:.2f}, {y:.2f}) rot {rot:.0f}, rerouted with {len(added)} items "
                      f"(place {k + 1}); stitching vias moved out of the way: {len(lifted) - len(back)}")
                KEEP.extend(removed)
                return True
            why = [v["description"] for v in viol][:2] + [f"{len(d['unconnected_items'])} open"] + \
                [" / ".join(i["description"] for i in u["items"]) for u in d["unconnected_items"]][:2]
        else:
            why = ["no route"]
        print(f"   place {k + 1} ({x:.2f}, {y:.2f}) rot {rot:.0f}: {why}")
        # revert
        for v in back:
            b.Remove(v)
        for v in lifted:
            b.Add(v)
        for it in added:
            b.Remove(it)
            KEEP.append(it)
        b.Remove(fp)
        KEEP.append(fp)
        start.SetNet(net(old_start_net))
        for it in removed:
            b.Add(it)
    return False


def drc(path):
    out = pathlib.Path(tempfile.mkdtemp()) / "drc.json"
    subprocess.run([KICAD_CLI, "pcb", "drc", "--schematic-parity", "--refill-zones", "--format", "json",
                    "-o", str(out), str(path)], capture_output=True)
    return json.loads(out.read_text())


rename_net("CC1", "/USB/CC1")
rename_net("CC2", "/USB/CC2")
ok = True
only = sys.argv[2].split(",") if len(sys.argv) > 2 else list(PARTS)
for ref in only:
    if b.FindFootprintByReference(ref) is not None:
        print(f"{ref}: already on the board")
        continue
    if ref in REROUTE:
        try_part.__globals__  # side and courtyards are set by try_part; set them here for a direct reroute
        RL, CRT = (pcbnew.B_Cu, pcbnew.B_CrtYd) if ref in BOTTOM else (pcbnew.F_Cu, pcbnew.F_CrtYd)
        YARDS = courtyards()
        ok &= reroute_part(ref, *PARTS[ref])
    elif not try_part(ref, *PARTS[ref]):
        ok &= reroute_part(ref, *PARTS[ref])
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
tmp = pathlib.Path(tempfile.mkdtemp()) / "ko-core.kicad_pcb"
for f in ("ko-core.kicad_pro", "ko-core.kicad_dru", "ko-core.kicad_sch") + tuple(
        p.name for p in pathlib.Path(PCB).parent.glob("*.kicad_sch")) + ("fp-lib-table", "sym-lib-table"):
    src = pathlib.Path(PCB).parent / f
    if src.exists():
        shutil.copy(src, tmp.parent / f)
for d in ("lib",):
    shutil.copytree(pathlib.Path(PCB).parent / d, tmp.parent / d)
b.Save(str(tmp))
d = drc(tmp)
viol = [v for v in d["violations"]]
print(f"DRC: {len(viol)} violations, {len(d['unconnected_items'])} unconnected, "
      f"{len(d.get('schematic_parity', []))} parity")
for v in viol[:20]:
    print("  ", v["type"], v["description"], [i["description"] for i in v["items"]][:2])
for v in d.get("schematic_parity", [])[:10]:
    print("   parity:", v["description"], [i["description"] for i in v["items"]][:2])
for v in d["unconnected_items"][:10]:
    print("   open:", [i["description"] for i in v["items"]])
if ok and not viol and not d["unconnected_items"] and not d.get("schematic_parity"):
    shutil.copy(tmp, PCB)
    print("saved", PCB)
else:
    print("NOT saved; board for inspection:", tmp)
