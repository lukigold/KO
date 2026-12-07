# SPDX-License-Identifier: GPL-3.0-or-later
"""Functional blocks of the core board: one table for the PCB groups, the frames and notes on the PCB's
User.Comments / User.Drawings layers, the block numbers in the schematic and the routing guide
(docs/design/core-routing-guide.md). Edit the blocks here, then run hardware/core/tools/annotate_core.py.

Each block: id, name, parts, what it does (plain words), how to route it (rules that matter for this block).
The connections between blocks are not written here; annotate_core.py reads them from the board's nets.
"""

R = lambda a, b, p="R": [f"{p}{i}" for i in range(a, b + 1)]  # noqa: E731

BLOCKS = [
    ("B01", "USB-C port A", ["J301", "U301", "U302", "R301", "R302", "C302"],
     "Where the computer or a charger plugs in. Brings 5 V (VBUS_A) and the USB data pair. "
     "R301/R302 (5.1k on CC1/CC2) tell the source 'I am a device, give me 5 V'. U301 (data) and U302 (CC, D-79) catch ESD "
     "on the data and CC lines. C302 buffers VBUS_A.",
     "USB_A_DP/DN as a pair (0.2 mm, gap 0.2 mm), J301 -> U301 -> U304, no stubs, no vias if possible. "
     "VBUS_A 0.6 mm to U303. U301/U302 GND pins: via straight down to the GND plane."),
    ("B02", "Port B CC resistors", ["R311", "R312"],
     "Same job as R301/R302, for USB-C port B on the switch board. The CC lines arrive at contacts 7 and 11.",
     "Short tracks from contacts 7/11; GND via next to each resistor."),
    ("B03", "VBUS mux TPS2121", ["U303", "C301", "C303"] + R(303, 309),
     "Chooses which port powers the keyboard: port A while it has more than 4.0 V, else port B. Cuts a port off "
     "above 5.57 V and limits the current to 3.5 A. R303/R304 set the 4.0 V priority, R305-R308 the over-voltage "
     "cut-off, R309 the current limit, C301 the soft start. C303 buffers VBUS_B. Output: VBUS.",
     "VBUS_A, VBUS_B and VBUS 0.6 mm, short, several vias per layer change. Divider resistors right at the PR1, "
     "OV1, OV2, ILIM pins; these sense tracks stay thin and away from the inductors."),
    ("B04", "USB data switch TS3USB221A", ["U304", "C304", "R310"],
     "Connects the radio's USB to port A or port B, always the port that powers the board. U303's ST output "
     "(USB_SEL, pulled up by R310) selects. C304 decouples 3V0.",
     "All USB lines as pairs (A pair, B pair, module pair), same length within a pair. C304 at pin VCC."),
    ("B05", "Charger BQ25628E", ["U101", "L101", "J102", "RT101", "C108"] + R(101, 107, "C") + R(101, 105),
     "Charges the LiPo from VBUS and makes SYS, the rail the whole keyboard runs on (from USB or battery). "
     "Switching converter: VBUS -> PMID -> SW -> L101 -> SYS. C104 is the bootstrap capacitor (BTST-SW), "
     "C105 the internal regulator (REGN). R101 sets the input limit, R102/R103 + NTC on J102 watch the battery "
     "temperature (RT101 is a 10k stand-in, not fitted when the NTC is used), R104 keeps charging enabled, "
     "R105 is the interrupt pull-up.",
     "Most important loop on the board: PMID caps C102/C103 -> U101 -> SW -> L101 -> SYS caps C106/C107 -> GND, "
     "all on the top layer, as short and wide as possible, no vias in it. Keep the SW copper small. "
     "GND vias at every capacitor. Sense/TS tracks away from L101."),
    ("B06", "Fuel gauge MAX17048", ["U102", "C109", "R106"],
     "Measures how full the battery is (percent) and reports it over I2C (address 0x36). R106 pulls up its "
     "alert line, C109 decouples.",
     "CELL/VDD track straight from the battery side (VBAT), thin is fine. C109 at the pin."),
    ("B07", "Battery pads", ["J101"],
     "Two solder pads for the LiPo cell's leads (D-64): BAT+ and BAT-.",
     "VBAT 0.6 mm to the charger (C108, U101 BAT pins); several GND vias at pin 2."),
    ("B08", "I2C pull-ups", ["R201", "R202"],
     "4.7k pull-ups for the I2C bus (SDA, SCL) shared by charger, fuel gauge, switch-board EEPROM and haptic pads.",
     "Anywhere on the bus; one pair only."),
    ("B09", "3.0 V LDO TPS7A0230", ["U103", "C110", "C111", "R107", "J103"],
     "Makes 3V0 (radio, logic, switch board) from SYS. J103 are the pads for the power switch: closed = on "
     "(PWR_EN to SYS); R107 holds it off when open.",
     "SYS in, 3V0 out 0.3 mm. C110 at IN, C111 at OUT, both with a GND via."),
    ("B10", "5 V boost TPS61023", ["U104", "L102", "C112", "C113", "C114", "R108", "R109", "R110"],
     "Makes 5 V (VBOOST) from the battery when no USB is plugged in. Switched on by the radio (BOOST_EN, "
     "R110 keeps it off by default). R108/R109 set the output voltage.",
     "Switching loop: C112 -> L102 -> U104 SW, U104 VOUT -> C113/C114 -> GND, top layer, tight. "
     "Feedback divider at the FB pin, FB track short and away from L102."),
    ("B11", "5 V mux TPS2116", ["U105", "R111", "R112", "C115", "C116"],
     "Picks V5: VBUS while USB is there, else the boost. R111/R112 tell it when VBUS is present (switches "
     "below 4.03 V).",
     "VBUS, VBOOST, V5 0.6 mm. Divider at the PR1 pin."),
    ("B12", "LED rail switch AP22653", ["U106", "R113", "R114", "R115", "C117", "C118"],
     "Switches V5 to LED_5V for all LEDs; off by default (R114), current limit 1.7 A (R113). R115 pulls up "
     "the fault line to the radio.",
     "V5 in, LED_5V out 0.6 mm. C118 at the output, LED_5V then to contacts 19-20 and the underglow pads."),
    ("B13", "Radio module BMD-341", ["U201", "C201", "C202", "C203"],
     "The brain: nRF52840 microcontroller with Bluetooth and antenna, pre-certified. Scans the keys, talks USB, "
     "runs the LEDs. C201/C202 decouple 3V0, C203 its USB supply (VBUS).",
     "Antenna end: no copper and no parts on any layer inside the module's keep-out. Decoupling caps at their "
     "pins. Many GND vias under the module's GND pads."),
    ("B14", "32.768 kHz crystal", ["Y201", "C204", "C205"],
     "Low-power clock for Bluetooth timing in sleep. C204/C205 are its load capacitors.",
     "XL1/XL2 as short as possible, next to the module; GND around it; no other track under the crystal."),
    ("B15", "Switch-board contacts", ["J401", "C401", "C402"],
     "20 castellated half holes in one row on the left edge, soldered to the switch board: serial scan bus, I2C, "
     "LED data, 3V0, LED_5V and USB-C port B (D-63). C401 (3V0) and C402 (LED_5V) buffer the supplies at the contacts.",
     "LED_5V (19-20) and VBUS_B (2-3) 0.6 mm; scan bus 0.15 mm, beside the module; nothing crosses the edge pads."),
    ("B16", "SWD pads", ["J501"],
     "Pads for a debug probe: first flash and recovery (3V0, SWCLK, SWDIO, GND, NRESET).",
     "Thin tracks; keep the pads free for soldering wires."),
    ("B17", "Haptic pads", ["J503"],
     "Pads for a future haptic driver: V5, 3V0, GND, I2C, HAPTIC_EN.",
     "V5 0.3 mm, rest thin."),
    ("B18", "Underglow port", ["U501", "C501", "R501", "J504"],
     "Pads for an extra addressable LED strip. U501 lifts the 3.0 V data (EXP_IO2) to 5 V; R501 330 ohm in "
     "series. Powered from LED_5V, so it is dead while the LEDs are off.",
     "LED_5V 0.6 mm to J504; C501 at U501."),
]
