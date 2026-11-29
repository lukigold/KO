# SPDX-License-Identifier: GPL-3.0-or-later
"""Group the footprints of a board by function, so the PCB editor shows what belongs together.

Each block is a KiCad group named after its function (select one part, then "Select group" moves the whole block).
`groups` maps a group name to a list of references; references that are not on the board are skipped.
Existing groups made by this tool (name starting with "KO: ") are replaced.
"""
import pcbnew


def apply(board, groups: dict) -> int:
    for g in list(board.Groups()):
        if g.GetName().startswith("KO: "):
            g.RemoveAll()                       # free the members first, else KiCad's Python crashes later
            board.Remove(g)
    n = 0
    for name, refs in groups.items():
        fps = [board.FindFootprintByReference(r) for r in refs]
        fps = [f for f in fps if f is not None]
        if len(fps) < 1:
            continue
        g = pcbnew.PCB_GROUP(board)
        g.SetName("KO: " + name)
        for f in fps:
            g.AddItem(f)
        board.Add(g)
        n += 1
    return n
