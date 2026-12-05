# Contract: Switch board (and the core ↔ switch board interface)

**ID prefix:** `SWB` · **Status:** draft v0.1 · **First phase:** P1 · **License:** CERN-OHL-S-2.0
**Owns:** the core ↔ switch board interface.

## Purpose

The large board that carries switches, hot-swap sockets, diodes and per-key RGB. It is mostly passive
and is **generated** from a layout file ([generator.md](generator.md)), never hand-routed.
There is one switch board per layout and variant. All of them plug into the same core board through one
**size-independent** interface, and describe themselves to the firmware through an EEPROM.

## Variants

| Variant | Status | Notes |
|---|---|---|
| Choc v1/v2 hot-swap, per-key RGB, optional underglow | **v1** | D-57: MX and Choc hot-swap with per-key light do not fit one key (D-38); slim case |
| MX hot-swap, per-key RGB, optional underglow | **v1** | D-68: same board with the MX key footprint and the LED under the MX light window; tall case (OPEN-29); the owner's 75 % ISO-CH build |
| Soldered multi-footprint | Later (generator, GEN-015) | Holes for every selected switch type in one footprint, e.g. Choc v1 + v2 + MX + Gateron LP + Alps; switches are soldered |
| Hall-effect | Later | Own board, same interface (its controller answers on the scan bus, D-63) |
| Gateron low-profile | Later | Own board, same interface |

## Interface: core ↔ switch board

**Connection (v4, D-63; v3 was D-62, v2 D-41/D-43):** the core board is a strip beside the key area at the
right. Its left edge carries **20 castellated contacts in one row**: plated half holes of 0.6 mm centred on the
edge, **1.5 mm pitch**, contact 1 at the back, contact *n* at 2.0 + 1.5 · (*n* − 1) mm from the core's back end
(contact 1 at 2.0 mm, contact 20 at 30.5 mm). Each contact's copper is 1.0 mm along the edge and reaches
1.0 mm into its board, on both boards, so the joint takes 1.0 mm of each board's width. They are soldered to
the matching contact row on the switch board's right edge, the core's back end level with the switch board's
back edge.

| Contact | Signal | Direction | Description |
|---|---|---|---|
| 1 | `GND` | — | Ground (port B return) |
| 2, 3 | `VBUS_B` | SWB → core | VBUS of USB-C port B (on the switch board), ≤ 3 A (≤ 1.5 A per contact), passed straight from the receptacle |
| 4 | `GND` | — | Ground, shields the USB pair |
| 5 | `USB_B_DN` | bidir | Port B D− (after the switch board's ESD array) |
| 6 | `USB_B_DP` | bidir | Port B D+ |
| 7 | `CC1_B` | SWB → core | Port B CC1; Rd 5.1 kΩ and sensing on the core |
| 8 | `VLOGIC` | core → SWB | Logic supply, 3.0 V ±5 % (core rail `3V0`), ≤ 50 mA. Switch-board logic must work from 2.7 V to 3.6 V |
| 9 | `I2C_SCL` | core → SWB | Descriptor EEPROM, 400 kHz (1 MHz allowed). Pull-ups (4.7 kΩ) on the core |
| 10 | `I2C_SDA` | bidir | |
| 11 | `CC2_B` | SWB → core | Port B CC2; Rd 5.1 kΩ and sensing on the core |
| 12 | `GND` | — | Ground (scan bus and LED return) |
| 13 | `SCAN_MISO` | SWB → core | Serial row data out of the switch board's input shift-register chain (74HC165 QH) |
| 14 | `SCAN_LAT` | core → SWB | Latch: rising edge moves the column word to the outputs (74HC595 RCLK); low = load rows, high = shift (74HC165 SH/LD̅) |
| 15 | `SCAN_MOSI` | core → SWB | Serial column data into the output shift-register chain (74HC595 SER) |
| 16 | `SCAN_CLK` | core → SWB | Shift clock of both chains (≤ 10 MHz; slow edges are enough, the switch board may add a series resistor) |
| 17 | `KEY_INT` | SWB → core | Key-activity wake line: high while any row is high (diode OR of all rows, pull-down on the switch board) |
| 18 | `LED_DATA` | core → SWB | Data for the addressable LED chain, 3.0 V logic, buffered to 5 V on the switch board (D-58; the core net was `LED_SDB` until D-63) |
| 19, 20 | `LED_5V` | core → SWB | Switched LED supply, ≤ 1.5 A total (≤ 0.75 A per contact), off by default |

The order follows the core strip's layout: port B power, data and CC at the back next to the core's VBUS mux,
data switch and CC resistors, then 3V0 and I²C, then the scan bus and `LED_DATA` level with the MCU module,
and `LED_5V` last. Three ground contacts are enough: one beside VBUS_B, one between port B's power and the USB
pair, one ahead of the fast scan lines; the LED return shares contact 12 and the switch board's ground plane.

**Matrix scheme (serial scan bus, D-63):** rows and columns both pass through shift-register chains on the
switch board, so neither the number of rows nor the number of columns ever changes the connector or the core.
- Columns: a chain of 74HC595 (8 columns each), data in on `SCAN_MOSI`, outputs updated on the rising edge of
  `SCAN_LAT`.
- Rows: a chain of 74HC165 (8 rows each), parallel-loaded while `SCAN_LAT` is low, shifted out on `SCAN_MISO`.
  Every row has a pull-down on the switch board.
- One scan step is one SPI transfer (SPI mode 0, ⌈columns/8⌉ bytes out, ⌈rows/8⌉ bytes in), then a low pulse
  on `SCAN_LAT` (idle high): while low the 74HC165s load the rows, the rising edge puts the new column word on
  the 74HC595 outputs. The rows shifted in during a transfer were therefore loaded while the column word of two
  transfers earlier was active (pipeline depth 2).
- Diodes run column → row (COL2ROW).
- `KEY_INT` is the diode OR of all rows. With all columns latched active (sleep), any key press raises it.
- A variant with its own scanning controller (Hall effect) uses the same five lines: `SCAN_*` as its SPI
  slave port, `KEY_INT` as its data-ready/wake line.

**Guarantees: core → switch board**
- `VLOGIC` within 3.0 V ±5 %. `LED_5V` stays off unless firmware enables lighting.
- Shift-register clock ≤ 10 MHz. Full matrix scan ≥ 1 kHz while keys are active.
- At least 5 µs between a column change (rising edge of `SCAN_LAT`) and the row load that reads it (next low
  level of `SCAN_LAT`), so released rows have settled through their pull-downs.
- In sleep, the core latches **all** columns active and waits for `KEY_INT`, so any key press wakes the MCU
  without clocking the scan bus.

**Guarantees: switch board → core**
- Idle current on `VLOGIC` ≤ 1 mA. With `LED_5V` off, the LED subsystem draws 0 µA.
- A descriptor EEPROM answers at I2C address `0x50` and holds: format version, variant, layout ID,
  board revision, row/column count, matrix-to-key map, LED map, stabilizer positions, default keymap ID.
- Row, column and LED counts as declared in the descriptor; the shift-register chains are ⌈rows/8⌉ and
  ⌈columns/8⌉ long. Unused shift-register inputs are tied low.
- `KEY_INT` is low (pull-down, ≥ 100 kΩ) while no row is high, and at least 0.7 · VLOGIC while one is.

**Preconditions**
- The core reads the descriptor before scanning or enabling LEDs. An unknown descriptor format
  version means: keys are scanned with a safe default, LEDs stay off, and the app reports the problem.

**Preconditions (switch board, for port B)**
- USB-C port B sits at the back-left corner of the switch board: a long-body 16-pin receptacle (as on the core,
  mouth through the case wall), ESD arrays on D± and CC next to it, and VBUS_B traces for 3 A.
- USB_B_DP/DN run as a differential pair (90 Ω where the stackup allows, Full Speed only).

**Invariants**
- A switch board never sources power into the core; the only power it passes in is VBUS_B, straight from its USB-C port.
- A new switch board of an existing variant needs **no firmware change**; the descriptor is enough.

## Requirements

| ID | Requirement | Phase | Verify |
|---|---|---|---|
| ~~SWB-001~~ | ~~Each key position shall accept both a Kailh MX hot-swap socket and a Kailh Choc (v1/v2) hot-swap socket.~~ Superseded by SWB-017 (D-57). | P1 | T |
| SWB-002 | Key pitch shall be 19.05 mm. | P1 | I |
| ~~SWB-003~~ | ~~Keys 2u and wider shall have stabilizer footprints for both MX-style and Choc stabilizers.~~ Superseded by SWB-025 (D-67). | P1 | I |
| SWB-004 | Each key shall have one reverse-mount RGB LED placed for the switches' light windows; if one position cannot serve both families, Choc takes priority (OPEN-12). | P1 | T |
| ~~SWB-005~~ | ~~LEDs shall be driven by I2C matrix LED driver(s) on the switch board, with hardware shutdown and a hard power cut.~~ Superseded by SWB-020 (D-58). | P1 | M |
| SWB-006 | Every key shall have its own diode (full n-key rollover, no ghosting). | P1 | T |
| ~~SWB-007~~ | ~~The matrix shall use ≤ 8 directly-read rows and shift-register-driven columns, so the interface is independent of keyboard size.~~ Superseded by SWB-023 (D-63). | P1 | T |
| SWB-008 | A descriptor EEPROM shall carry the data listed above; the generator writes it; the firmware configures itself from it. | P1 | T |
| ~~SWB-009~~ | ~~The board shall be generated entirely by the generator pipeline from a layout file, with no manual routing.~~ Superseded by SWB-021 (D-59). | P1 | I |
| SWB-010 | ERC/DRC shall be clean, the board orderable at JLCPCB as generated, and sockets assemblable by JLCPCB or by hand. | P1 | I |
| ~~SWB-011~~ | ~~v1 shall include a 75 % ISO board (the owner's Swiss build) and a 75 % ANSI board.~~ Superseded by SWB-018 (D-57). | P1 | I |
| SWB-012 | Mounting and soft-mount points shall support the Choc plate height (slim case) and the MX plate height (taller case). | P1 | I |
| SWB-013 | PCB thickness shall be 1.6 mm unless the height stack-up requires 1.2 mm (decided with OPEN-11). | P1 | I |
| SWB-014 | Hall-effect and Gateron low-profile switch boards shall use the same connector and descriptor, declaring their variant. | Later | A |
| SWB-015 | The board shall carry USB-C port B at its back-left corner (long-body 16-pin receptacle, ESD on D± and CC) and pass VBUS_B, D±, CC1/CC2 to the core contacts. | P1 | I/T |
| ~~SWB-016~~ | ~~The board's right edge shall carry the 33 castellated contacts of the core interface (2.0 mm pitch, contact 1 at the back, two groups at the positions given under "Interface"), aligned so the core's back end is level with the board's back edge.~~ Superseded by SWB-022 (D-62). | P1 | I |
| SWB-017 | On a Choc board, each key position shall accept a Kailh Choc v1/v2 hot-swap socket (CPG1350); the key footprint takes both switch generations (D-38). | P1 | T |
| SWB-018 | The generator shall build a switch board for every size, style and standard the layout builder offers, from the builder's KO layout file; v1 starts with the owner's 65 % ISO-CH board. | P1 | T |
| SWB-019 | With underglow selected in the layout file, the board shall carry underglow RGB LEDs on its underside on spare LED-driver channels (D-40 A, GEN-014). | P1 | T |
| SWB-020 | Per-key and underglow LEDs shall be addressable RGB LEDs in one data chain from contact 18, powered only from `LED_5V` (so they draw nothing while the rail is off), with the data buffered to 5 V by a buffer that is unpowered with the rail (D-58). | P1 | T |
| SWB-021 | The generator shall produce the schematic, the placed PCB and the descriptor from the layout file; the copper is routed by hand in KiCad (an optional autorouter may help) (D-59). | P1 | I |
| ~~SWB-022~~ | ~~The board's right edge shall carry the 33 castellated contacts of the core interface in one row (0.6 mm half holes, 1.5 mm pitch, copper 1.0 mm into the board, contact 1 at the back, positions as given under "Interface"), aligned so the core's back end is level with the board's back edge.~~ Superseded by SWB-024 (D-63). | P1 | I |
| SWB-023 | Rows and columns shall both be read and driven through shift-register chains on the switch board (serial scan bus, `KEY_INT` wake line), so neither the number of rows nor of columns changes the interface or the core. | P1 | T |
| SWB-024 | The board's right edge shall carry the 20 castellated contacts of the core interface in one row (0.6 mm half holes, 1.5 mm pitch, copper 1.0 mm into the board, contact 1 at the back, positions as given under "Interface"), aligned so the core's back end is level with the board's back edge. | P1 | I |
| SWB-025 | Keys 2u and longer shall have MX-style (Cherry) PCB-mount stabilizer holes, vertical for tall keys and the ISO enter (D-67). | P1 | I |
| SWB-026 | On an MX board (layout file `switch.types` = MX only), each key position shall accept a Kailh MX hot-swap socket (CPG151101S11) and 3- and 5-pin MX-style switches, with the per-key LED under the MX light window (5.08 mm south of the switch centre); one socket family per board, Choc and MX are never mixed (D-68). | P1 | T |
