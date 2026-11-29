#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Make the core board readable for hand routing. Run with KiCad's Python:
    /usr/bin/python3 hardware/core/tools/annotate_core.py

From the block table (blocks_core.py) it
  1. groups the parts of each block (PCB groups "KO B01 ..."; click one part, then the group moves as one),
  2. draws a frame and the block number around each block on User.Comments (not manufactured),
  3. writes a legend beside the board on User.Drawings: what each block does, how to route it and which
     other blocks it connects to (read from the nets),
  4. colours the net classes (Power red, Supply orange, USB blue) so the ratsnest shows what kind of line it is,
  5. writes docs/design/core-routing-guide.md with the same content and a routing order.
Old KO groups and everything on User.Comments / User.Drawings are replaced; copper and parts are not touched.
"""
import json
import os
import pathlib
import re
import sys
import textwrap

HERE = pathlib.Path(__file__).resolve().parent
CORE = HERE.parent
ROOT = CORE.parent.parent
PCB = CORE / "ko-core.kicad_pcb"
PRO = CORE / "ko-core.kicad_pro"
GUIDE = ROOT / "docs" / "design" / "core-routing-guide.md"
sys.path.insert(0, str(HERE))
from blocks_core import BLOCKS  # noqa: E402

COLOURS = {"Power": "rgba(220, 40, 40, 1.000)", "Supply": "rgba(240, 150, 20, 1.000)",
           "USB": "rgba(40, 110, 230, 1.000)"}
USB_PATTERNS = ["USB_D*", "USB_A_D*", "USB_B_D*"]
SKIP_NETS = {"GND", ""}
COMMON = {"3V0", "I2C_SCL", "I2C_SDA"}      # reach almost every block: named once in the legend header


def strip_old(text: str) -> str:
    """Remove KO groups and all drawings on the two user layers (s-expression level, before pcbnew loads)."""
    out, i = [], 0
    pat = re.compile(r'\n\t\((group "KO|gr_[a-z]+)')
    while True:
        m = pat.search(text, i)
        if not m:
            out.append(text[i:])
            break
        start = m.start() + 2                       # the "(" after newline and tab
        depth, j = 0, start
        while True:
            c = text[j]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            elif c == '"':
                j += 1
                while text[j] != '"':
                    j += 2 if text[j] == "\\" else 1
            j += 1
        block = text[start:j + 1]
        drop = block.startswith('(group "KO') or re.search(r'\(layer "(Cmts|Dwgs)\.User"\)', block)
        out.append(text[i:m.start()] if drop else text[i:j + 1])
        i = j + 1
    return "".join(out)


def colour_netclasses():
    p = json.loads(PRO.read_text())
    ns = p["net_settings"]
    for c in ns["classes"]:
        if c["name"] in COLOURS:
            c["pcb_color"] = COLOURS[c["name"]]
    pats = ns.setdefault("netclass_patterns", [])
    have = {(x["netclass"], x["pattern"]) for x in pats}
    for pat in USB_PATTERNS:
        if ("USB", pat) not in have:
            pats.append({"netclass": "USB", "pattern": pat})
    PRO.write_text(json.dumps(p, indent=2) + "\n")


def connections(board, pcbnew):
    """Per block: other blocks that share a net with it (GND left out)."""
    owner = {r: bid for bid, _, refs, _, _ in BLOCKS for r in refs}
    nets = {}
    for fp in board.GetFootprints():
        b = owner.get(fp.GetReference())
        for pad in fp.Pads():
            n = pad.GetNetname().lstrip("/").split("/")[-1]
            if n not in SKIP_NETS | COMMON and not n.startswith("unconnected"):
                nets.setdefault(n, set()).add(b or fp.GetReference())
    con = {bid: {} for bid, *_ in BLOCKS}
    for n, owners in nets.items():
        for a in owners:
            if a in con:
                for o in owners - {a}:
                    con[a].setdefault(o, set()).add(n)
    return con


def fmt_con(c: dict) -> str:
    items = sorted(c.items(), key=lambda kv: (not kv[0].startswith("B"), kv[0]))
    return "; ".join(f"{k} ({', '.join(sorted(v))})" for k, v in items)


def main():
    PCB.write_text(strip_old(PCB.read_text()))
    colour_netclasses()

    import pcbnew
    board = pcbnew.LoadBoard(str(PCB))
    mm = pcbnew.FromMM
    fps = {f.GetReference(): f for f in board.GetFootprints()}
    lc, ld = board.GetLayerID("Cmts.User"), board.GetLayerID("Dwgs.User")

    def text(s, x, y, size, layer, bold=False):
        t = pcbnew.PCB_TEXT(board)
        t.SetText(s)
        t.SetLayer(layer)
        t.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
        t.SetTextSize(pcbnew.VECTOR2I(mm(size), mm(size)))
        t.SetTextThickness(mm(size * (0.2 if bold else 0.12)))
        t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
        t.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_TOP)
        board.Add(t)

    def rect(x0, y0, x1, y1, layer, w=0.1):
        r = pcbnew.PCB_SHAPE(board)
        r.SetShape(pcbnew.SHAPE_T_RECT)
        r.SetStart(pcbnew.VECTOR2I(mm(x0), mm(y0)))
        r.SetEnd(pcbnew.VECTOR2I(mm(x1), mm(y1)))
        r.SetLayer(layer)
        r.SetWidth(mm(w))
        board.Add(r)

    # 1 + 2: groups and frames (one frame per cluster of parts, so a part placed away from its block, e.g. at
    # the contacts, gets its own small frame with the block number instead of one frame over half the board)
    for bid, name, refs, _, _ in BLOCKS:
        g = pcbnew.PCB_GROUP(board)
        g.SetName(f"KO {bid} {name}")
        boxes, solo = [], []          # solo: the long edge strip, never merged (it would swallow its neighbours)
        for r in refs:
            f = fps[r]
            g.AddItem(f)
            bb = f.GetBoundingBox(False, False)
            bbs = [pad.GetBoundingBox() for pad in f.Pads()] if r == "J401" else [bb]   # edge: pads only
            (solo if r == "J401" else boxes).append([pcbnew.ToMM(min(b.GetLeft() for b in bbs)), pcbnew.ToMM(min(b.GetTop() for b in bbs)),
                          pcbnew.ToMM(max(b.GetRight() for b in bbs)), pcbnew.ToMM(max(b.GetBottom() for b in bbs))])
        board.Add(g)
        merged = True
        while merged:                 # single-linkage clustering: merge boxes closer than 2.5 mm
            merged = False
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    a, b = boxes[i], boxes[j]
                    if a[0] - 2.5 < b[2] and b[0] - 2.5 < a[2] and a[1] - 2.5 < b[3] and b[1] - 2.5 < a[3]:
                        boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                        del boxes[j]
                        merged = True
                        break
                if merged:
                    break
        for x0, y0, x1, y1 in boxes + solo:
            rect(x0 - 0.3, y0 - 0.3, x1 + 0.3, y1 + 0.3, lc)
            text(bid, x0 - 0.2, y0 - 0.2, 0.7, lc, bold=True)

    # 3: legend beside the board
    con = connections(board, pcbnew)
    edge = board.GetBoardEdgesBoundingBox()
    bx, by = pcbnew.ToMM(edge.GetRight()) + 4, pcbnew.ToMM(edge.GetTop())
    size, step, width = 0.55, 0.85, 95
    col_x, y = bx, by
    text("KO core rev A - blocks for hand routing (User.Comments: frames, User.Drawings: this legend)",
         col_x, y, 0.9, ld, bold=True)
    text("Track colours = net class: red Power 0.6 mm, orange Supply 0.3 mm, blue USB pair 0.2 mm, others 0.15 mm. "
         "In1 and In2 are GND planes: every GND pad gets a via. 3V0 and I2C (SDA, SCL) go to almost every block and are not listed under links.", col_x, y + 1.4, size, ld)
    y += 3.2
    for bid, name, refs, does, route in BLOCKS:
        head = textwrap.wrap(f"{bid}  {name}   [{' '.join(refs)}]", int(width / 1.15))
        lines = [head[0]] + [f"          {h}" for h in head[1:]]
        for head, body in (("does", does), ("route", route), ("links", fmt_con(con[bid]))):
            wrapped = textwrap.wrap(body, width - 9) or [""]
            lines += [f"   {head:6s} {wrapped[0]}"] + [f"          {w}" for w in wrapped[1:]]
        need = len(lines) * step + 0.8
        if y + need > by + 82:
            col_x, y = col_x + width * size * 1.0 + 6, by + 3.2
        for k, ln in enumerate(lines):
            text(ln, col_x, y + k * step, size if k else size * 1.15, ld, bold=(k == 0))
        y += need

    board.Save(str(PCB))
    write_guide(con)
    print(f"{len(BLOCKS)} blocks annotated; guide written to {GUIDE.relative_to(ROOT)}")
    sys.stdout.flush()
    os._exit(0)   # skip pcbnew's teardown (crashes after group edits)


ORDER = [
    ("Open and look", "Open `hardware/core/ko-core.kicad_pro` in KiCad, then the PCB. Layer User.Comments shows the "
     "block frames (B01-B18), User.Drawings the legend to the right of the board. Turn them off with the eye icon "
     "when they disturb. Clicking a part selects its whole block (group); double-click enters the group to move "
     "a single part."),
    ("Set the router", "Route > Interactive Router Settings: walk-around. Track width 'use net class': red lines "
     "get 0.6 mm, orange 0.3 mm, blue 0.2 mm automatically. The net-class colours also tint the ratsnest."),
    ("1. Switching loops", "B05 charger (C102/C103 -> U101 -> L101 -> C106/C107) and B10 boost (C112 -> L102 -> "
     "U104 -> C113/C114). Top layer only, short and wide, no vias inside the loop. These decide whether the "
     "board is quiet."),
    ("2. USB pairs", "B01 -> B04 -> B13: USB_A_DP/DN from J301 through U301 to U304, USB_B_DP/DN from the "
     "contacts to U304, USB_DP/DN from U304 to the module. Use the differential-pair router (key 6). "
     "Keep each pair together, avoid vias."),
    ("3. Power rails", "VBUS_A/VBUS_B -> B03 -> VBUS -> B05 and B11; SYS -> B09, B10; V5 -> B12 -> LED_5V -> "
     "contacts 14-16 and B18; 3V0 from B09 to everyone. Wide tracks, two vias where a rail changes layer."),
    ("4. Clock and decoupling", "B14 crystal right next to the module, short XL1/XL2. Every 100 nF / 1 uF next "
     "to its pin, GND via at the capacitor."),
    ("5. Signals", "Rows, column chain, I2C, LED data from the module to the contacts (B15). Thin, any layer "
     "except across the antenna keep-out."),
    ("6. GND and check", "One GND via per GND pad. Press B to fill the zones, then Inspect > Design Rules Checker "
     "with 'test for parity between PCB and schematic'. Goal: 0 errors, 0 unconnected."),
]


def write_guide(con):
    out = ["# Core rev A: hand-routing guide", "",
           "Generated by `hardware/core/tools/annotate_core.py` from `hardware/core/tools/blocks_core.py`. "
           "Same block numbers (B01-B18) on the PCB (frames on User.Comments, legend on User.Drawings, groups) "
           "and in the schematic (block titles and sheet notes). Implements the routing side of "
           "[core-board-rev-a.md](core-board-rev-a.md); hand routing: D-59.", "",
           "## Order", ""]
    for head, body in ORDER:
        out += [f"- **{head}:** {body}"]
    out += ["", "## Power flow", "", "```",
            'USB-C port A (B01) ───┐',
            '                      ├─► VBUS mux B03 ─► VBUS ─┬─► Charger B05 ─► SYS ─┬─► 3.0 V LDO B09 ─► 3V0 (radio B13, logic, switch board)',
            'Port B, contacts (B15)┘                         │           ▲           └─► 5 V boost B10 ─► VBOOST ─┐',
            '                                                │       battery B07                                  │',
            '                                                └─► 5 V mux B11 ◄────────────────────────────────────┘',
            '                                                    └─► V5 ─► LED switch B12 ─► LED_5V (contacts 14-16, B18)',
            "```", "", "## Blocks", "",
            "| Block | Parts | What it does | How to route | Connects to (nets) |", "|---|---|---|---|---|"]
    for bid, name, refs, does, route in BLOCKS:
        out.append(f"| **{bid}** {name} | {', '.join(refs)} | {does} | {route} | {fmt_con(con[bid])} |")
    out += ["", "GND, 3V0 and I2C (SDA, SCL) reach almost every block; they are left out of the last column.",
            "", "Test points (TP5xx) are not a block: each sits on its net (VBUS, VBAT, VBOOST, USB_DP/DN, CHG_QON, "
            "VBUS_A) where there is room.", ""]
    GUIDE.write_text("\n".join(out))


if __name__ == "__main__":
    main()
