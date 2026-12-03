"""D-62: swap the switch board's J1 for the 1.5 mm single-row castellated footprint (contact 1 2.0 mm from the back edge).
One-off migration of the placed (unrouted) 65 % ISO-CH board; a regenerated board gets the same from ko_gen.
Run once from the repository root with KiCad's Python: /usr/bin/python3 hardware/core/tools/d62_switch_j1.py
"""
import pcbnew
PCB = "hardware/switch/ko-65-iso-ch/ko-65-iso-ch.kicad_pcb"
NEW = "Castellated_1x33_P1.50mm_Edge_Right_1-33"
b = pcbnew.LoadBoard(PCB)
KEEP = []
old = b.FindFootprintByReference("J1")
nets = {p.GetNumber(): p.GetNet() for p in old.Pads()}
new = pcbnew.FootprintLoad("hardware/switch/lib/ko-switch.pretty", NEW)
new.SetFPID(pcbnew.LIB_ID("ko-switch", NEW))
new.SetReference("J1"); new.SetValue(old.GetValue()); new.SetPath(old.GetPath())
new.SetSheetname(old.GetSheetname()); new.SetSheetfile(old.GetSheetfile())
new.SetAttributes(old.GetAttributes())
new.SetExcludedFromBOM(True); new.SetExcludedFromPosFiles(True)
new.Reference().SetTextSize(old.Reference().GetTextSize())
new.Reference().SetVisible(old.Reference().IsVisible())
for p in new.Pads():
    p.SetNet(nets[p.GetNumber()])
x = old.GetPosition().x
grp = old.GetParentGroup()
b.Remove(old); KEEP.append(old)
b.Add(new)
if grp:
    grp.AddItem(new)
new.SetPosition(pcbnew.VECTOR2I(x, pcbnew.FromMM(102.0)))
new.Reference().SetPosition(pcbnew.VECTOR2I(x - pcbnew.FromMM(2.2), pcbnew.FromMM(101.1)))
b.Save(PCB)
print("J1 swapped")
