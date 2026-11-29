#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Functional groups of the core board (same blocks as the schematic). Run with KiCad's Python:
    /usr/bin/python3 hardware/core/tools/pcb_groups_core.py
"""
import pathlib
import sys

import pcbnew

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "tools"))
import pcb_groups  # noqa: E402

R = lambda a, b, p="R": [f"{p}{i}" for i in range(a, b + 1)]  # noqa: E731
GROUPS = {
    "USB-C port A (receptacle, ESD, CC 5.1k)": ["J301", "U301", "U302", "R301", "R302", "C302"],
    "Port B CC 5.1k (at switch-board contacts 21, 23)": ["R311", "R312"],
    "VBUS mux TPS2121 (port A first, else B)": ["U303", "C301", "C303"] + R(303, 309),
    "USB data switch TS3USB221A": ["U304", "C304", "R310"],
    "Charger BQ25628E (SW loop: L101, C104, PMID/SYS/BAT caps)": ["U101", "L101", "J102", "RT101", "C108"]
                                                               + R(101, 107, "C") + R(101, 105),
    "Fuel gauge MAX17048": ["U102", "C109", "R106"],
    "Battery connector": ["J101"],
    "I2C pull-ups 4.7k": ["R201", "R202"],
    "3.0 V LDO TPS7A0230 + power switch pads": ["U103", "C110", "C111", "R107", "J103"],
    "5 V boost TPS61023 (loop: L102, C112-C114)": ["U104", "L102", "C112", "C113", "C114", "R108", "R109", "R110"],
    "5 V mux TPS2116": ["U105", "R111", "R112", "C115", "C116"],
    "LED rail switch AP22653": ["U106", "R113", "R114", "R115", "C117", "C118"],
    "Radio module BMD-340 + decoupling": ["U201", "C201", "C202", "C203"],
    "32.768 kHz crystal": ["Y201", "C204", "C205"],
    "Switch-board contacts": ["J401", "C401", "C402"],
    "SWD pads": ["J501"],
    "Haptic pads": ["J503"],
    "Underglow port (5 V buffer)": ["U501", "C501", "R501", "J504"],
}

if __name__ == "__main__":
    p = HERE.parent / "ko-core.kicad_pcb"
    b = pcbnew.LoadBoard(str(p))
    n = pcb_groups.apply(b, GROUPS)
    pcbnew.SaveBoard(str(p), b)
    grouped = {r for refs in GROUPS.values() for r in refs}
    loose = sorted(f.GetReference() for f in b.GetFootprints() if f.GetReference() not in grouped)
    print(f"{n} groups; not grouped: {' '.join(loose)}")
