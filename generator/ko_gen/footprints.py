#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Custom footprints of the generated switch boards, written to hardware/switch/lib/ko-switch.pretty.

    python3 generator/ko_gen/footprints.py

Coordinates: KiCad (x right, y DOWN = towards the user), millimetres, origin at the part centre. Every footprint is
drawn as seen from the TOP of the board; parts that sit on the bottom are flipped by the PCB generator.
Sources:
  * Key (Choc v1 + v2 hot-swap): generator/switches/compat.py (kiswitch keyswitch-kicad-library geometry, D-38):
    Choc v1 centre 3.45 / pegs +-5.5 (1.9), Choc v2 centre 5.05 / peg (-5.0, 5.15) (1.6), Kailh CPG1350 socket
    holes 3.05 at the pins (0, -5.9), (5.0, -3.8) and its pads 2.55 x 2.5 at (-3.5, -6.0), (8.5, -3.8) on B.Cu.
  * EKINGLUX E6CC1205RGBC3UDA (C2802677): datasheet Rev. 2.4 p. 4 "Recommended Soldering Pad Design":
    pads 0.75 x 0.7, 2.0 mm between the pad columns, 0.47 mm between the rows; light hole 2.0 mm wide with round
    ends (3.9 mm long, read from the drawing). Pins (top view of the LED): 1 R, 2 anode, 3 G, 4 B.
  * IS31FL3741A QFN-60 7 x 7: datasheet Rev. D p. 22 "Recommended land pattern": 0.22 x 0.74 pads, 0.40 pitch,
    15 per side, 6.05 mm between the inner pad edges, exposed pad 5.40 x 5.40; pin 1 at the top of the left side,
    counter-clockwise (p. 4).
  * Castellated contacts: mirror of the core's edge (hardware/core/tools/gen_footprints.py, SWB-024, D-63).
"""
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hardware" / "core" / "tools"))
import gen_footprints as core  # noqa: E402

LIB = ROOT / "hardware" / "switch" / "lib"
OUT = LIB / "ko-switch.pretty"
OUT3D = LIB / "ko-switch.3dshapes"


class FP(core.FP):
    def model(self):
        self.items.append(f'\t(model "${{KIPRJMOD}}/../lib/ko-switch.3dshapes/{self.name}.wrl"\n\t\t(offset\n'
                          f'\t\t\t(xyz 0 0 0)\n\t\t)\n\t\t(scale\n\t\t\t(xyz 1 1 1)\n\t\t)\n\t\t(rotate\n'
                          f'\t\t\t(xyz 0 0 0)\n\t\t)\n\t)\n')

    def write(self):
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{self.name}.kicad_mod").write_text(self.head + "".join(self.items) + "\t(embedded_fonts no)\n)\n")

    def npth_oval(self, x, y, w, h):
        self.items.append(f'\t(pad "" np_thru_hole oval\n\t\t(at {core.f(x)} {core.f(y)})\n'
                          f'\t\t(size {core.f(w)} {core.f(h)})\n\t\t(drill oval {core.f(w)} {core.f(h)})\n'
                          f'\t\t(layers "*.Cu" "*.Mask")\n\t\t(uuid "{core.uid(self.name, "npo", core.f(x), core.f(y))}")\n\t)\n')


def boxes(name, bx):
    core.OUT3D = OUT3D
    core.vrml_boxes(name, bx)


BCU = '"B.Cu" "B.Paste" "B.Mask"'
KEY = "Key_Choc_V1V2_Hotswap_CPG1350"
KEY_MX = "Key_MX_Hotswap_CPG151101S11"
LED = "LED_E6CC1205RGBC3UDA_ReverseMount"
QFN = "Lumissil_QFN-60_7x7mm_P0.4mm_EP5.4mm"


def key():
    """One key position: switch holes for Choc v1 and v2 and the Kailh CPG1350 socket pads on the bottom.
    Pad 1 = socket pin at (0, -5.9) (column side), pad 2 = pin at (5.0, -3.8) (diode side)."""
    fp = FP(KEY, "Kailh Choc v1/v2 switch with CPG1350 hot-swap socket on the bottom (KO switch board, SWB-017)",
            "keyswitch choc v1 v2 hotswap CPG1350", -10.4, 10.4)
    fp.npth(0, 0, 5.05)                                    # Choc v2 centre (takes the v1 centre post too)
    for sx in (-1, 1):
        fp.npth(sx * 5.5, 0, 1.9)                          # Choc v1 pegs
    fp.npth(-5.0, 5.15, 1.6)                               # Choc v2 peg
    fp.npth(0, -5.9, 3.05)                                 # socket sleeves at the switch pins
    fp.npth(5.0, -3.8, 3.05)
    fp.pad("1", -3.5, -6.0, 2.55, 2.5, "roundrect", 0.1, BCU)
    fp.pad("2", 8.5, -3.8, 2.55, 2.5, "roundrect", 0.1, BCU)
    fp.rect(-7.5, -7.5, 7.5, 7.5, "F.Fab", 0.1)            # Choc switch body (15 x 15)
    fp.rect(-9.0, -8.5, 9.0, 8.5, "Dwgs.User", 0.1)        # Choc keycap (18 x 17)
    fp.rect(-2.45, -8.45, 7.75, -1.25, "B.Fab", 0.1)       # socket body
    # switch body + 0.5 mm (the keycaps never overlap: the layout builder checks that, GEN-011); a keycap-sized
    # courtyard would flag the neighbouring key's stabilizer holes, which sit under its keycap edge (D-66)
    fp.rect(-8.0, -8.0, 8.0, 8.0, "F.CrtYd", 0.05)
    fp.rect(-4.9, -8.6, 9.9, -1.0, "B.CrtYd", 0.05)
    boxes(KEY, [(-2.45, -8.45, -1.85, 7.75, -1.25, -1.6, (0.15, 0.15, 0.15)),        # socket under the board
                (-7.5, -7.5, 0, 7.5, 7.5, 3.0, (0.2, 0.2, 0.22)),                   # switch housing
                (-2.0, -1.5, 3.0, 2.0, 1.5, 6.0, (0.85, 0.2, 0.2))])                # stem
    fp.model()
    fp.write()


def key_mx():
    """One key position for MX-style switches (SWB-026, D-68): centre post 4.0, 5-pin pegs 1.75 at +-5.08, Kailh
    CPG151101S11 socket sleeves 3.05 at the switch pins (-3.81, -2.54), (2.54, -5.08) and its pads 2.55 x 2.5 at
    (-7.085, -2.54), (5.842, -5.08) on B.Cu (generator/switches/compat.py, kiswitch geometry, D-38). The per-key
    LED sits under the MX light window, 5.08 mm south of the centre (placed by pcb.py). Pad 1 = left socket pin
    (column side), pad 2 = right pin (diode side), as on the Choc key."""
    fp = FP(KEY_MX, "MX-style switch with Kailh CPG151101S11 hot-swap socket on the bottom (KO switch board, SWB-026)",
            "keyswitch mx hotswap CPG151101S11", -10.4, 10.4)
    fp.npth(0, 0, 4.0)                                     # centre post
    for sx in (-1, 1):
        fp.npth(sx * 5.08, 0, 1.75)                        # 5-pin (PCB-mount) pegs
    fp.npth(-3.81, -2.54, 3.05)                            # socket sleeves at the switch pins
    fp.npth(2.54, -5.08, 3.05)
    fp.pad("1", -7.085, -2.54, 2.55, 2.5, "roundrect", 0.1, BCU)
    fp.pad("2", 5.842, -5.08, 2.55, 2.5, "roundrect", 0.1, BCU)
    fp.rect(-7.0, -7.0, 7.0, 7.0, "F.Fab", 0.1)            # MX switch bottom housing (14 x 14)
    fp.rect(-9.0, -9.0, 9.0, 9.0, "Dwgs.User", 0.1)        # MX keycap (18 x 18)
    fp.rect(-6.0, -6.8, 4.8, -0.8, "B.Fab", 0.1)           # socket body
    fp.rect(-8.0, -8.0, 8.0, 8.0, "F.CrtYd", 0.05)         # top housing 15.6 + margin, as the Choc key (D-66)
    fp.rect(-8.6, -7.1, 7.35, -0.5, "B.CrtYd", 0.05)
    boxes(KEY_MX, [(-6.0, -6.8, -1.85, 4.8, -0.8, -1.6, (0.15, 0.15, 0.15)),
                   (-7.8, -7.8, 0, 7.8, 7.8, 11.6, (0.2, 0.2, 0.22)),
                   (-2.0, -2.0, 11.6, 2.0, 2.0, 15.2, (0.85, 0.2, 0.2))])
    fp.model()
    fp.write()


def led():
    """Reverse-mount RGB LED, drawn as seen from the top of the board with the LED on the bottom (its lens
    facing up through the light hole). The PCB generator flips it onto B.Cu, which mirrors x, so pads are
    written mirrored here: after the flip pin 1 sits top-left as in the datasheet's top view."""
    fp = FP(LED, "EKINGLUX E6CC1205RGBC3UDA reverse-mount RGB LED, common anode (pin 2), light hole 2.0 x 3.9",
            "LED RGB reverse mount common anode", -2.6, 2.6)
    # datasheet pads start right at the 2.0 mm hole; here the hole is 1.7 mm wide (lens 1.4 mm) and the pads
    # 0.7 mm wide from 1.15 mm out, so copper keeps 0.3 mm from the hole edge and still covers 0.45 mm of each lead
    for num, x, y in (("1", 1.5, -0.585), ("2", -1.5, -0.585), ("3", 1.5, 0.585), ("4", -1.5, 0.585)):
        fp.pad(num, x, y, 0.7, 0.7)
    fp.npth_oval(0, 0, 1.7, 3.9)
    fp.rect(-1.6, -0.625, 1.6, 0.625, "F.Fab", 0.1)
    fp.rect(-2.0, -2.2, 2.0, 2.2, "F.CrtYd", 0.05)
    fp.circle(2.2, -0.9, 0.12, "F.SilkS", 0.1)              # pin 1 marker (mirrored side before the flip)
    boxes(LED, [(-1.6, -0.625, 0, 1.6, 0.625, 0.5, (0.95, 0.95, 0.95)),
                (-0.7, -0.5, 0.5, 0.7, 0.5, 1.1, (0.9, 0.95, 1.0))])
    fp.model()
    fp.write()


GLOW = "LED_E6CC1205RGBC3UDA_Underglow"


def glow():
    """The same LED mounted normally on the bottom, lens facing down (underglow). Standard top-view land pattern
    (pin 1 top-left); the flip onto B.Cu turns it into the view from below. No light hole."""
    fp = FP(GLOW, "EKINGLUX E6CC1205RGBC3UDA RGB LED, common anode (pin 2), normal mount (underglow on the bottom)",
            "LED RGB common anode underglow", -1.6, 1.6)
    for num, x, y in (("1", -1.375, -0.585), ("2", 1.375, -0.585), ("3", -1.375, 0.585), ("4", 1.375, 0.585)):
        fp.pad(num, x, y, 0.75, 0.7)
    fp.rect(-1.6, -0.625, 1.6, 0.625, "F.Fab", 0.1)
    fp.rect(-2.0, -1.2, 2.0, 1.2, "F.CrtYd", 0.05)
    fp.circle(-2.2, -0.9, 0.12, "F.SilkS", 0.1)
    boxes(GLOW, [(-1.6, -0.625, 0, 1.6, 0.625, 1.1, (0.95, 0.95, 0.95))])
    fp.model()
    fp.write()


SK = "LED_SK6812MINI-E_ReverseMount"
EC = "LED_SK6812-EC20"


def sk6812mini_e():
    """OPSCO SK6812MINI-E (C5149201), reverse mount: body 3.2 x 2.8 mm sits in a 3.4 x 3.0 mm cut-out, the
    leads (5.88 mm across, 0.68 mm wide) rest on pads on the bottom. Datasheet SK6812MINI-E-012 p. 4-5: pads
    0.82 mm high, 0.68 mm apart (centres at +-0.75); pins 1 GND, 2 DIN, 3 VDD, 4 DOUT, top view: 3 top-left,
    2 top-right, 4 bottom-left, 1 bottom-right. Pads start 0.3 mm outside the cut-out (copper to edge rule) and
    cover 0.94 mm of each lead. Drawn mirrored like the other reverse-mount LED: after the flip onto B.Cu the
    view from the top matches the datasheet's top view."""
    fp = FP(SK, "SK6812MINI-E addressable RGB LED, reverse mount in a 3.4 x 3.0 mm cut-out (KO switch board)",
            "LED RGB addressable SK6812MINI-E reverse mount", -2.4, 2.4)
    for num, x, y in (("3", 2.7, -0.75), ("2", -2.7, -0.75), ("4", 2.7, 0.75), ("1", -2.7, 0.75)):
        fp.pad(num, x, y, 1.4, 0.82)
    fp.rect(-1.7, -1.5, 1.7, 1.5, "Edge.Cuts", 0.05)
    fp.keepout("LED cut-out", [(-2.0, -1.8), (2.0, -1.8), (2.0, 1.8), (-2.0, 1.8)])   # 0.3 mm copper to edge
    fp.rect(-1.6, -1.4, 1.6, 1.4, "F.Fab", 0.1)
    fp.rect(-3.6, -1.7, 3.6, 1.7, "F.CrtYd", 0.05)
    boxes(SK, [(-1.6, -1.4, -0.94, 1.6, 1.4, 0.84, (0.95, 0.95, 0.95))])
    fp.model()
    fp.write()


def sk6812_ec20():
    """OPSCO SK6812-EC20 (C2909058), 2 x 2 mm, mounted normally on the bottom, lens down (underglow), D-60.
    Land pattern from the JLCPCB/EasyEDA library footprint LED-SMD_4P-L2.0-W2.0-BR: 0.8 x 0.8 mm pads,
    1.3 mm centre to centre in both directions; top view: GND top-left, DOUT top-right, DIN bottom-left,
    VDD bottom-right (pin 1); pins 1 VDD, 2 DOUT, 3 GND, 4 DIN. Supply 3.7-5.5 V."""
    fp = FP(EC, "SK6812-EC20 addressable RGB LED 2 x 2 mm (underglow, bottom side)", "LED RGB addressable SK6812 2020",
            -1.8, 1.8)
    for num, x, y in (("3", -0.65, -0.65), ("2", 0.65, -0.65), ("4", -0.65, 0.65), ("1", 0.65, 0.65)):
        fp.pad(num, x, y, 0.8, 0.8)
    fp.rect(-1.0, -1.0, 1.0, 1.0, "F.Fab", 0.1)
    fp.rect(-1.5, -1.5, 1.5, 1.5, "F.CrtYd", 0.05)
    fp.circle(1.45, 1.25, 0.1, "F.SilkS", 0.1)
    boxes(EC, [(-1.0, -1.0, 0, 1.0, 1.0, 0.9, (0.95, 0.95, 0.95))])
    fp.model()
    fp.write()


def qfn60():
    fp = FP(QFN, "Lumissil IS31FL3741A QFN-60 7x7 mm, 0.4 mm pitch, EP 5.4 mm, per datasheet Rev. D land pattern",
            "QFN-60 IS31FL3741A", -4.6, 4.6)
    c = 3.025 + 0.37                                       # pad centre from the inner edge
    for i in range(15):
        t = -2.8 + i * 0.4
        fp.pad(str(1 + i), -c, t, 0.74, 0.22, "roundrect", 0.25)      # left side, top to bottom
        fp.pad(str(16 + i), t, c, 0.22, 0.74, "roundrect", 0.25)      # bottom, left to right
        fp.pad(str(31 + i), c, -t, 0.74, 0.22, "roundrect", 0.25)     # right, bottom to top
        fp.pad(str(46 + i), -t, -c, 0.22, 0.74, "roundrect", 0.25)    # top, right to left
    fp.pad("61", 0, 0, 5.4, 5.4, "rect", 0.25, '"F.Cu" "F.Mask"')        # exposed pad (paste below)
    for ix in (-1, 1):
        for iy in (-1, 1):
            fp.pad("", ix * 1.35, iy * 1.35, 2.2, 2.2, "rect", 0.25, '"F.Paste"')
    fp.rect(-3.5, -3.5, 3.5, 3.5, "F.Fab", 0.1)
    fp.rect(-4.0, -4.0, 4.0, 4.0, "F.CrtYd", 0.05)
    fp.circle(-3.9, -3.3, 0.12, "F.SilkS", 0.1)
    boxes(QFN, [(-3.5, -3.5, 0, 3.5, 3.5, 0.9, (0.1, 0.1, 0.1))])
    fp.model()
    fp.write()


CAST = "Castellated_1x20_P1.50mm_Edge_Right_1-20"


def castellated(groups=((1, 20, 0.0),), pitch=1.5, hole=0.6, pad_w=1.0, reach=1.0, outside=0.5):
    """The switch board's half of the core interface (SWB-024, D-62, D-63): board edge along x = 0, board at -x
    (the core sits to the right). Mirror of the core's edge (hardware/core/tools/gen_footprints.py): one row,
    1.5 mm pitch, 0.6 mm half holes, copper 1.0 mm along the edge reaching 1.0 mm into this board."""
    fp = FP(CAST, f"{groups[-1][1]} castellated contacts to the KO core strip, {pitch} mm pitch, {hole} mm half holes, "
            f"copper {reach} mm into the board, board edge at x=0, board at -x",
            "castellated edge half hole board-to-board", 0, groups[-1][2] + (groups[-1][1] - groups[-1][0]) * pitch + 2.0)
    w = reach + outside
    for first, last, y0 in groups:
        for i in range(first, last + 1):
            fp.thpad(str(i), 0.0, y0 + (i - first) * pitch, w, pad_w, hole, "rect", offset=(-(reach - outside) / 2, 0),
                     castellated=True)
        y1 = y0 + (last - first) * pitch
        fp.line(0, y0 - pitch / 2, 0, y1 + pitch / 2, "F.Fab", 0.1)
        fp.rect(-(reach + 0.25), y0 - pitch / 2, 0.4, y1 + pitch / 2, "F.CrtYd", 0.05)
    fp.circle(-(reach + 0.45), 0.0, 0.15, "F.SilkS", 0.1)
    fp.write()


def copy_core(name):
    """Footprints shared with the core board (same part): copied with their render model."""
    src = ROOT / "hardware" / "core" / "lib"
    txt = (src / "ko.pretty" / f"{name}.kicad_mod").read_text().replace("${KIPRJMOD}/lib/ko.3dshapes",
                                                                         "${KIPRJMOD}/../lib/ko-switch.3dshapes")
    (OUT / f"{name}.kicad_mod").write_text(txt)
    wrl = src / "ko.3dshapes" / f"{name}.wrl"
    if wrl.exists():
        OUT3D.mkdir(parents=True, exist_ok=True)
        shutil.copy(wrl, OUT3D / wrl.name)


# MX-style (Cherry) PCB-mount stabilizer holes relative to the switch centre: 3.05 mm at -7.0 (towards the back)
# and 4.0 mm at +8.24 on both sides of the switch, at the wire spacing of the key length. Source: KiCad library
# Button_Switch_Keyboard SW_Cherry_MX_2.00u/2.25u/2.75u/6.25u_PCB, _2.00u_Vertical_PCB, _ISOEnter_PCB (Cherry MX
# catalogue); 3u, 6u, 7u from Cherry's spacing table (D-66, D-67: MX-style only; OPEN-28: 6u to be confirmed).
STABS = {"2u": 11.9, "3u": 19.05, "6u": 47.625, "6.25u": 50.0, "7u": 57.15}


def stab_name(label, vertical=False):
    return f"Stabilizer_MX_{label}{'_Vertical' if vertical else ''}"


def stabilizer(label, spacing, vertical=False):
    """Board-only footprint (no part, no schematic symbol) placed at the switch centre of a long key (SWB-025)."""
    name = stab_name(label, vertical)
    fp = FP(name, f"MX-style PCB-mount stabilizer holes, {label} key{' (vertical)' if vertical else ''}, "
                  f"wire spacing {2 * spacing:g} mm (KO switch board, SWB-025)", "stabilizer mx cherry", -10.4, 10.4)
    fp.items = [it.replace("(attr smd)", "(attr board_only exclude_from_pos_files exclude_from_bom)") for it in fp.items]
    for sx in (-1, 1):
        for along, dia in ((-7.0, 3.05), (8.24, 4.0)):
            fp.npth(*((along, sx * spacing) if vertical else (sx * spacing, along)), dia)
    fp.write()


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    key()
    key_mx()
    for label, spacing in STABS.items():
        stabilizer(label, spacing)
    stabilizer("2u", STABS["2u"], vertical=True)
    sk6812mini_e()
    sk6812_ec20()
    castellated()
    copy_core("USB_C_Receptacle_HX_TYPE-C-16P_L10.0")
    print(f"footprints written to {OUT}")


if __name__ == "__main__":
    main()
