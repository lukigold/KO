"""D-79 (OPEN-31): U302 on port A becomes a PESD5V0S2BT (SOT-23) instead of a USBLC6-2SC6 (SOT-23-6).

The USBLC6 tied CC1/CC2 to VBUS_A through its steering diodes. The PESD5V0S2BT clamps each CC line to GND only.

The SOT-23 goes where the SOT-23-6 was, at 180 deg, so the existing copper lines up:
    new pad 1 (CC2) on old pad 4 (CC2): the CC2 route to R302 stays as it is
    new pad 2 (CC1) on old pad 6 (CC1): the CC1 via at the top right stays as it is
    new pad 3 (GND) on old pad 2 (GND): the GND fan-out stays as it is
Removed: the VBUS_A stub to old pad 5 (the VBUS_A via next to it is a node of the VBUS_A route and stays), the CC2
stub to old pad 3 and the CC1 branch to old pad 1 (F.Cu stub, via and the B.Cu tracks that end there). Pours are
refilled; KiCad DRC must stay clean (no violations, no unconnected items, no parity issues) before the board is saved.

Run with KiCad's Python:
    /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
        hardware/core/tools/d79_cc_esd.py hardware/core/ko-core.kicad_pcb
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

import pcbnew

PCB = sys.argv[1]
KICAD_CLI = shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
FPLIB = "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints/Package_TO_SOT_SMD.pretty"
CC1, CC2 = "/USB/CC1", "/USB/CC2"
PADNETS = {"1": CC2, "2": CC1, "3": "GND"}          # gen_schematic.py, U302
FIELDS = {"Value": "PESD5V0S2BT", "LCSC": "C49338", "MPN": "PESD5V0S2BT,215"}
STUBS = [  # (net, layer, start, end) of the tracks to old pads 5, 3 and 1
    ("VBUS_A", pcbnew.F_Cu, (103.455, 79.062), (102.730, 79.062)),
    (CC2, pcbnew.F_Cu, (101.855, 80.012), (100.455, 80.012)),
    (CC1, pcbnew.F_Cu, (100.455, 78.112), (101.005, 78.112)),
]
VIAS = [(CC1, (101.005, 78.112))]                    # CC1 via of old pad 1
TOL = 0.01

mm = pcbnew.FromMM
KEEP = []   # removed items stay referenced: SWIG has no destructor for them
b = pcbnew.LoadBoard(PCB)


def near(v, p):
    return abs(pcbnew.ToMM(v.x) - p[0]) < TOL and abs(pcbnew.ToMM(v.y) - p[1]) < TOL


# 1. Footprint swap: same place, symbol link, reference text; new library footprint, rotated 180 deg.
old = b.FindFootprintByReference("U302")
assert old.GetFPIDAsString() == "Package_TO_SOT_SMD:SOT-23-6", "U302 already swapped"
new = pcbnew.FootprintLoad(FPLIB, "SOT-23")
new.SetFPIDAsString("Package_TO_SOT_SMD:SOT-23")
new.SetReference("U302")
new.SetPosition(old.GetPosition())
new.SetOrientationDegrees(180)
new.SetPath(old.GetPath())
new.SetSheetname(old.GetSheetname())
new.SetSheetfile(old.GetSheetfile())
new.SetAttributes(old.GetAttributes())
ref_old, ref_new = old.Reference(), new.Reference()
ref_new.SetPosition(ref_old.GetPosition())
ref_new.SetTextAngle(ref_old.GetTextAngle())
ref_new.SetAttributes(ref_old)
for name, text in FIELDS.items():
    if name == "Value":
        new.SetValue(text)
        continue
    f = old.GetField(name)
    new.SetField(name, text)
    nf = new.GetField(name)
    nf.SetLayer(f.GetLayer())
    nf.SetVisible(False)
    nf.SetPosition(new.GetPosition())
for p in new.Pads():
    p.SetNet(b.FindNet(PADNETS[p.GetNumber()]))
b.Remove(old)
KEEP.append(old)
b.Add(new)

# 2. Stubs to the pads that are gone.
for t in list(b.GetTracks()):
    if t.GetClass() == "PCB_VIA":
        if any(t.GetNetname() == n and near(t.GetPosition(), p) for n, p in VIAS):
            b.Remove(t)
            KEEP.append(t)
        continue
    for n, layer, s, e in STUBS:
        if t.GetNetname() == n and t.GetLayer() == layer and {near(t.GetStart(), s), near(t.GetEnd(), e)} == {True} \
                or t.GetNetname() == n and t.GetLayer() == layer and near(t.GetStart(), e) and near(t.GetEnd(), s):
            b.Remove(t)
            KEEP.append(t)
            break
assert len([t for t in b.GetTracks() if t.GetClass() == "PCB_VIA" and near(t.GetPosition(), VIAS[0][1])]) == 0


# 3. CC1 tracks that now end in nothing (the B.Cu branch of the removed via), removed until none is left.
def touches(pt, layer, net, me):
    for p in b.GetPads():
        if p.GetNetname() == net and p.IsOnLayer(layer) and p.HitTest(pt):
            return True
    for o in b.GetTracks():
        if o.m_Uuid.AsString() == me or o.GetNetname() != net or not o.IsOnLayer(layer):
            continue
        if o.HitTest(pt, mm(0.001)):
            return True
    return False


removed = 0
while True:
    dead = [t for t in b.GetTracks() if t.GetClass() == "PCB_TRACK" and t.GetNetname() == CC1
            and not (touches(t.GetStart(), t.GetLayer(), CC1, t.m_Uuid.AsString())
                    and touches(t.GetEnd(), t.GetLayer(), CC1, t.m_Uuid.AsString()))]
    if not dead:
        break
    for t in dead:
        b.Remove(t)
        KEEP.append(t)
        removed += 1
print(f"U302 swapped to SOT-23; {len(STUBS)} stubs, {len(VIAS)} via and {removed} dangling CC1 tracks removed")

# 4. Refill, check, save.
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
src = pathlib.Path(PCB).parent
with tempfile.TemporaryDirectory() as d:
    tmp = f"{d}/ko-core.kicad_pcb"           # next to the project, rules and schematic: DRC as in KiCad
    for f in [p.name for p in src.glob("*.kicad_sch")] + ["ko-core.kicad_pro", "ko-core.kicad_dru",
                                                         "fp-lib-table", "sym-lib-table"]:
        if (src / f).exists():
            shutil.copy(src / f, d)
    shutil.copytree(src / "lib", f"{d}/lib")
    b.Save(tmp)
    rpt = f"{d}/drc.json"
    subprocess.run([KICAD_CLI, "pcb", "drc", "--schematic-parity", "--format", "json", "-o", rpt, tmp],
                   check=True, capture_output=True)
    r = json.load(open(rpt))
    errs = r["violations"]   # every violation counts, warnings too
    for v in errs + r["unconnected_items"] + r["schematic_parity"]:
        print(" ", v["type"], v["description"], [i["description"] for i in v["items"]])
    if errs or r["unconnected_items"] or r["schematic_parity"]:
        sys.exit(f"DRC: {len(errs)} violations, {len(r['unconnected_items'])} unconnected, "
                 f"{len(r['schematic_parity'])} parity - board not saved")
b.Save(PCB)
print("DRC clean, board saved")
