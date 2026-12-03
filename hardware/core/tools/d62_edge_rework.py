"""D-62: swap the castellated edge J401 for the 1.5 mm single-row footprint on the owner's compact layout,
move the left board edge onto the new contacts, close the outline around the placed parts, and re-attach the
owner's fan-in stubs to the new contact positions. One-off migration of the owner's layout at commit 2a0f3db
(branch p1/core-owner-compact); kept as the record of what was changed. Run once with KiCad's Python:
    /usr/bin/python3 hardware/core/tools/d62_edge_rework.py hardware/core/ko-core.kicad_pcb
"""
import pathlib
import sys
import pcbnew

PCB = sys.argv[1]
LIB = str(pathlib.Path(__file__).resolve().parent.parent / "lib" / "ko.pretty")
NEW = "Castellated_1x33_P1.50mm_Edge_1-33"
EDGE_X = 110.85                 # new left edge (hole centres); copper reaches 1.0 mm in, to 111.85 as before
TOP_Y = 20.15                   # back edge (owner: 20.109); contact 1 exactly 2.0 mm behind it, as on the switch board
C1_Y = TOP_Y + 2.0             # contact 1 (JLCPCB: half hole > 2 mm from a corner)
PITCH = 1.5
RIGHT_X = 125.1                 # just outside the crystal's courtyard (125.0)
FRONT_Y = 79.0                  # just outside R312's courtyard (78.67)

mm = pcbnew.FromMM
b = pcbnew.LoadBoard(PCB)
KEEP = []          # removed items stay referenced: freeing them breaks later board iteration in KiCad 10


def P(x, y):
    return pcbnew.VECTOR2I(mm(x), mm(y))


def cy(n):
    return C1_Y + (n - 1) * PITCH


# ---- 1. swap the footprint, keeping reference, value, symbol link, nets and group
old = b.FindFootprintByReference("J401")
nets = {p.GetNumber(): p.GetNet() for p in old.Pads()}
new = pcbnew.FootprintLoad(LIB, NEW)
new.SetFPID(pcbnew.LIB_ID("ko", NEW))
new.SetReference("J401")
new.SetValue(old.GetValue())
new.SetPath(old.GetPath())
new.SetSheetname(old.GetSheetname())
new.SetSheetfile(old.GetSheetfile())
for fld in old.GetFields():
    if fld.GetName() not in ("Reference", "Value", "Footprint"):
        nf = new.GetField(fld.GetName()) if new.HasField(fld.GetName()) else None
        if nf is None:
            nf = pcbnew.PCB_FIELD(new, new.GetNextFieldOrdinal(), fld.GetName())
            new.Add(nf)
        nf.SetText(fld.GetText())
        nf.SetVisible(fld.IsVisible())
new.SetAttributes(old.GetAttributes())
new.SetPosition(P(EDGE_X, C1_Y))
for p in new.Pads():
    p.SetNet(nets[p.GetNumber()])
grp = old.GetParentGroup()
b.Remove(old)
KEEP.append(old)
b.Add(new)
if grp:
    grp.AddItem(new)
new.Reference().SetPosition(P(EDGE_X + 2.2, C1_Y - 0.9))
new.Reference().SetVisible(False)
new.Value().SetVisible(False)


# ---- 3. fan-in stubs: delete the old ones, add the new ones
def close(a, b_, tol=0.002):
    return abs(a[0] - b_[0]) < tol and abs(a[1] - b_[1]) < tol


def xy(v):
    return (round(pcbnew.ToMM(v.x), 4), round(pcbnew.ToMM(v.y), 4))


def find_seg(net, a, c):
    for t in b.GetTracks():
        if t.GetClass() == "PCB_TRACK" and t.GetNetname() == net:
            s, e = xy(t.GetStart()), xy(t.GetEnd())
            if (close(s, a) and close(e, c)) or (close(s, c) and close(e, a)):
                return t
    raise SystemExit(f"segment not found: {net} {a} {c}")


def delete(net, a, c):
    t = find_seg(net, a, c)
    b.Remove(t)
    KEEP.append(t)


def move_end(net, a, c, frm, to):
    t = find_seg(net, a, c)
    if close(xy(t.GetStart()), frm):
        t.SetStart(P(*to))
    else:
        t.SetEnd(P(*to))


def add(net, layer, w, *path):
    code = b.GetNetcodeFromNetname(net)
    for a, c in zip(path, path[1:]):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(P(*a))
        t.SetEnd(P(*c))
        t.SetWidth(mm(w))
        t.SetLayer(layer)
        t.SetNetCode(code)
        b.Add(t)


X = EDGE_X + 0.5                # middle of the contact copper on the board
XB = EDGE_X + 0.65              # 0.6 mm buses through several contacts: 0.3 mm copper-to-edge between the pads
F, B = pcbnew.F_Cu, pcbnew.B_Cu

# VBUS_B, contacts 1-3, 0.6 mm on the bottom: bus through the three pads, out at the right of contact 3
delete("VBUS_B", (110.05, 21.15), (110.05, 23.15))
delete("VBUS_B", (110.05, 23.15), (110.05, 25.15))
delete("VBUS_B", (111.45, 25.15), (110.05, 25.15))
delete("VBUS_B", (112.7, 26.4), (111.45, 25.15))
move_end("VBUS_B", (112.7, 33.663), (112.7, 26.4), (112.7, 26.4), (112.7, 25.9))
add("VBUS_B", B, 0.6, (XB, cy(1)), (XB, cy(3)), (111.95, cy(3)), (112.7, 25.9))

# USB_B_DN, contact 5: straight across onto the owner's vertical at x 112.415
delete("USB_B_DN", (110.05, 29.15), (111.8, 29.15))
delete("USB_B_DN", (111.8, 29.15), (112.415, 28.535))
move_end("USB_B_DN", (112.415, 28.535), (112.415, 24.415), (112.415, 28.535), (112.415, cy(5)))
add("USB_B_DN", F, 0.2, (X, cy(5)), (112.415, cy(5)))

# USB_B_DP, contact 6: from the owner's vertical at x 112.765 down-left at 45 degrees
for a, c in (((112.765, 28.68), (112.1, 29.345)), ((112.1, 29.345), (112.1, 30.75)),
             ((112.1, 30.75), (111.7, 31.15)), ((111.7, 31.15), (110.05, 31.15))):
    delete("USB_B_DP", a, c)
add("USB_B_DP", F, 0.2, (112.765, 28.68), (112.765 - (cy(6) - 28.68), cy(6)), (X, cy(6)))

# 3V0, contact 8: on the bottom between the contacts and VBUS_B (0.2 mm, VLOGIC <= 50 mA), into the owner's
# bottom 3V0 junction at (112.5, 35.15); the via that served the old top stub is no longer needed
delete("3V0", (110.05, 35.15), (112.5, 35.15))
for v in list(b.GetTracks()):
    if v.GetClass() == "PCB_VIA" and v.GetNetname() == "3V0" and close(xy(v.GetPosition()), (112.5, 35.15)):
        b.Remove(v)
        KEEP.append(v)
add("3V0", B, 0.2, (X, cy(8)), (112.125, cy(8)), (112.125, 34.775), (112.5, 35.15))

# I2C_SCL, contact 9: top, across to x 112.55, down, then 45 degrees onto the owner's track at (113.925, 39.275)
delete("I2C_SCL", (110.05, 37.15), (111.8, 37.15))
delete("I2C_SCL", (111.8, 37.15), (113.925, 39.275))
add("I2C_SCL", F, 0.15, (X, cy(9)), (112.55, cy(9)), (112.55, 37.9), (113.925, 39.275))

# I2C_SDA, contact 10: top, across to x 112.1, down, then 45 degrees onto the owner's vertical at x 112.75
delete("I2C_SDA", (110.05, 39.15), (111.425, 39.15))
delete("I2C_SDA", (111.425, 39.15), (112.75, 40.475))
add("I2C_SDA", F, 0.15, (X, cy(10)), (112.1, cy(10)), (112.1, 39.825), (112.75, 40.475))

# LED_5V, contacts 14-16, 0.6 mm on the bottom: bus through the three pads, then down to the owner's track
delete("LED_5V", (110.05, 47.15), (110.05, 51.15))
delete("LED_5V", (110.05, 51.15), (111.45, 51.15))
delete("LED_5V", (111.45, 51.15), (113.35, 53.05))
add("LED_5V", B, 0.6, (XB, cy(14)), (XB, cy(16)), (111.95, cy(16)), (113.35, cy(16) + 1.4), (113.35, 53.05))

# ---- 2. outline: drop the old strip's lines and the owner's long back line, draw the compact rectangle
for d in list(b.GetDrawings()):
    if d.GetLayer() == pcbnew.Edge_Cuts:
        b.Remove(d)
        KEEP.append(d)
pts = [(EDGE_X, TOP_Y), (RIGHT_X, TOP_Y), (RIGHT_X, FRONT_Y), (EDGE_X, FRONT_Y)]
for a, c in zip(pts, pts[1:] + pts[:1]):
    s = pcbnew.PCB_SHAPE(b, pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(P(*a))
    s.SetEnd(P(*c))
    s.SetLayer(pcbnew.Edge_Cuts)
    s.SetWidth(mm(0.1))
    b.Add(s)


b.Save(PCB)
print("saved; contact 1 at y", cy(1), "contact 33 at y", cy(33), "; board", RIGHT_X - EDGE_X, "x", FRONT_Y - TOP_Y, "mm")
