"""D-63: the owner's compact layout (commit 8dc98a7) gets the 20-contact edge with the serial scan bus and is made
1.5 mm wider on the left.

- J401 becomes the 20-contact footprint; the left edge (hole centres) moves from x 110.85 to 109.35, every part stays.
- Pad nets of J401 and U201 follow the regenerated schematic (netlist from check_schematic.py): the rows are gone,
  COL_*/RSV_* become SCAN_*/KEY_INT, LED_SDB becomes LED_DATA.
- Tracks and vias of the rows and of the old column/reserved lines are removed (their contacts moved or are gone);
  the branches of CC1_B/CC2_B that ran to their old contacts are pruned back to where they still connect.
- The owner's fan-in to contacts that keep their place (VBUS_B 2-3, USB D- 5, D+ 6, 3V0 8, SCL 9, SDA 10,
  LED_DATA 18) is extended to the new edge; LED_5V is re-attached to its new contacts 19-20.

One-off migration, kept as the record of what was changed. Run once with KiCad's Python:
    /usr/bin/python3 hardware/core/tools/d63_scan_bus_rework.py hardware/core/ko-core.kicad_pcb <ko-core.net>
"""
import pathlib
import re
import sys

import pcbnew

PCB, NETLIST = sys.argv[1], sys.argv[2]
LIB = str(pathlib.Path(__file__).resolve().parent.parent / "lib" / "ko.pretty")
NEW = "Castellated_1x20_P1.50mm_Edge_1-20"
OLD_EDGE = 110.85
EDGE_X = OLD_EDGE - 1.5          # owner's choice: +1.5 mm, on the left (routing channel)
TOP_Y, FRONT_Y, RIGHT_X = 20.15, 79.0, 125.1
C1_Y, PITCH = 22.15, 1.5
X = EDGE_X + 0.5                 # thin stubs start in the middle of the contact copper
XB = EDGE_X + 0.65               # 0.6 mm tracks: 0.3 mm copper-to-edge clearance

mm = pcbnew.FromMM
b = pcbnew.LoadBoard(PCB)
KEEP = []                        # removed items stay referenced: freeing them breaks board iteration in KiCad 10
F, B = pcbnew.F_Cu, pcbnew.B_Cu


def P(x, y):
    return pcbnew.VECTOR2I(mm(x), mm(y))


def xy(v):
    return (round(pcbnew.ToMM(v.x), 4), round(pcbnew.ToMM(v.y), 4))


def close(a, c, tol=0.002):
    return abs(a[0] - c[0]) < tol and abs(a[1] - c[1]) < tol


def cy(n):
    return C1_Y + (n - 1) * PITCH


def remove(item):
    b.Remove(item)
    KEEP.append(item)


def net(name):
    n = b.FindNet(name)
    if n is None:
        n = pcbnew.NETINFO_ITEM(b, name)
        b.Add(n)
    return n


# ---- 1. pad nets of U201 and J401 from the regenerated schematic
txt = open(NETLIST).read()
pad_net = {}
for m in re.finditer(r'\(net\s+\(code "\d+"\)\s+\(name "([^"]*)"\)(.*?)(?=\(net\s+\(code|\Z)', txt, re.S):
    for ref, pin in re.findall(r'\(ref "([^"]+)"\)\s*\(pin "([^"]+)"\)', m.group(2)):
        pad_net[(ref, pin)] = m.group(1)
assert pad_net.get(("J401", "16")) == "SCAN_CLK", pad_net.get(("J401", "16"))

# ---- 2. footprint swap
old = b.FindFootprintByReference("J401")
new = pcbnew.FootprintLoad(LIB, NEW)
new.SetFPID(pcbnew.LIB_ID("ko", NEW))
new.SetReference("J401")
new.SetValue(old.GetValue())
new.SetPath(old.GetPath())
new.SetSheetname(old.GetSheetname())
new.SetSheetfile(old.GetSheetfile())
new.SetAttributes(old.GetAttributes())
grp = old.GetParentGroup()
remove(old)
b.Add(new)
if grp:
    grp.AddItem(new)
new.SetPosition(P(EDGE_X, C1_Y))
new.Reference().SetVisible(False)
new.Value().SetVisible(False)

renamed = {}
for ref in ("J401", "U201"):
    fp = b.FindFootprintByReference(ref)
    for p in fp.Pads():
        name = pad_net.get((ref, p.GetNumber()))
        if name is None:
            continue
        if p.GetNetname() != name:
            renamed.setdefault(p.GetNetname(), set()).add(name)
            p.SetNet(net(name))

# ---- 3. tracks: drop the rows and the moved scan lines, rename LED_SDB
GONE = re.compile(r"^(ROW\d|COL_LAT|COL_DAT|COL_CLK|RSV_MISO|RSV_INT)$")
for t in list(b.GetTracks()):
    if GONE.match(t.GetNetname()):
        remove(t)
led_data = net("LED_DATA")
for t in b.GetTracks():
    if t.GetNetname() == "LED_SDB":
        t.SetNet(led_data)


# ---- 4. prune the CC branches that ran to the old contacts
def connected(t, pt, items, pads):
    for o in items:
        if o is t:
            continue
        if o.GetClass() == "PCB_VIA":
            if close(xy(o.GetPosition()), pt, 0.01):
                return True
        elif close(xy(o.GetStart()), pt) or close(xy(o.GetEnd()), pt):
            return True
    return any(p.HitTest(P(*pt)) for p in pads)


def prune(netname):
    while True:
        items = [t for t in b.GetTracks() if t.GetNetname() == netname]
        pads = [p for fp in b.GetFootprints() for p in fp.Pads() if p.GetNetname() == netname]
        dead = []
        for t in items:
            ends = [xy(t.GetPosition())] if t.GetClass() == "PCB_VIA" else [xy(t.GetStart()), xy(t.GetEnd())]
            if t.GetClass() == "PCB_VIA":
                n = sum(1 for o in items if o is not t and o.GetClass() != "PCB_VIA"
                        and (close(xy(o.GetStart()), ends[0], 0.01) or close(xy(o.GetEnd()), ends[0], 0.01)))
                if n < 2 and not any(p.HitTest(P(*ends[0])) for p in pads):
                    dead.append(t)
            elif not all(connected(t, e, items, pads) for e in ends):
                dead.append(t)
        if not dead:
            return
        for t in dead:
            remove(t)


for n in ("CC1_B", "CC2_B"):
    prune(n)


# ---- 5. fan-in to the contacts that keep their place, LED_5V to its new contacts
def find_seg(netname, a, c):
    for t in b.GetTracks():
        if t.GetClass() == "PCB_TRACK" and t.GetNetname() == netname:
            s, e = xy(t.GetStart()), xy(t.GetEnd())
            if (close(s, a) and close(e, c)) or (close(s, c) and close(e, a)):
                return t
    raise SystemExit(f"segment not found: {netname} {a} {c}")


def add(netname, layer, w, *path):
    code = b.GetNetcodeFromNetname(netname)
    for a, c in zip(path, path[1:]):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(P(*a))
        t.SetEnd(P(*c))
        t.SetWidth(mm(w))
        t.SetLayer(layer)
        t.SetNetCode(code)
        b.Add(t)


# VBUS_B: contacts 2-3 (contact 1 is GND now)
remove(find_seg("VBUS_B", (111.5, 22.15), (111.5, 25.15)))
add("VBUS_B", B, 0.6, (XB, cy(2)), (XB, cy(3)), (111.5, cy(3)))

for netname, n, layer, w, end in (("USB_B_DN", 5, F, 0.2, (111.35, cy(5))),
                                   ("USB_B_DP", 6, F, 0.2, (111.35, cy(6))),
                                   ("3V0", 8, B, 0.2, (111.35, cy(8))),
                                   ("I2C_SCL", 9, F, 0.15, (111.35, cy(9))),
                                   ("I2C_SDA", 10, F, 0.15, (111.35, cy(10))),
                                   ("LED_DATA", 18, F, 0.15, (OLD_EDGE, cy(18)))):
    add(netname, layer, w, (X, cy(n)), end)

# LED_5V: the bus through old contacts 14-16 goes; new bus through contacts 19-20, across to the owner's
# bottom track under the module at x 114.65
remove(find_seg("LED_5V", (111.5, 41.65), (111.5, 44.65)))
remove(find_seg("LED_5V", (111.5, 44.65), (111.95, 44.65)))
remove(find_seg("LED_5V", (111.95, 44.65), (114.65, 47.35)))
t = find_seg("LED_5V", (114.65, 47.35), (114.65, 51.75))
t.SetStart(P(114.65, cy(20))) if close(xy(t.GetStart()), (114.65, 47.35)) else t.SetEnd(P(114.65, cy(20)))
add("LED_5V", B, 0.6, (XB, cy(19)), (XB, cy(20)), (114.65, cy(20)))

# ---- 6. outline 1.5 mm wider on the left
for d in list(b.GetDrawings()):
    if d.GetLayer() == pcbnew.Edge_Cuts:
        remove(d)
pts = [(EDGE_X, TOP_Y), (RIGHT_X, TOP_Y), (RIGHT_X, FRONT_Y), (EDGE_X, FRONT_Y)]
for a, c in zip(pts, pts[1:] + pts[:1]):
    s = pcbnew.PCB_SHAPE(b, pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(P(*a))
    s.SetEnd(P(*c))
    s.SetLayer(pcbnew.Edge_Cuts)
    s.SetWidth(mm(0.1))
    b.Add(s)

b.Save(PCB)
print("saved; nets changed:", {k: sorted(v) for k, v in renamed.items()})
print(f"board {RIGHT_X - EDGE_X:.2f} x {FRONT_Y - TOP_Y:.2f} mm; contacts 1..20 at y {cy(1)}..{cy(20)}")
