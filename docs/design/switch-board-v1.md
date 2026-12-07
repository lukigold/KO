# Switch board v1: design note

**Implements:** [switch-board.md](../contracts/switch-board.md) (P1), [generator.md](../contracts/generator.md) (GEN-001, 002, 004, 011–015) ·
**Status:** schematic and placement generated for every builder setting (70 of 70 checked, D-66; Choc and MX boards, D-68); routing by hand or by the generator's optional router; the owner's 75 % board is routed in full (D-59, D-66, D-70) · **Date:** 2026-12-06

## 1. What is generated

`generator/ko_gen/` turns a KO layout file v3 (written by the layout builder `generator/configurator/index.html`)
into a complete KiCad project for the switch board: schematic, PCB with every part placed, BOM/CPL and the
descriptor EEPROM image. The owner routes the tracks by hand (D-59, SWB-021). Every size, style and standard the
builder offers goes through the same code (SWB-018); the owner changes the layout in the builder and regenerates.

First board: `generator/examples/ko-65-iso-ch.json` (65 % ISO-CH, 69 keys, Choc v1 + v2 hot-swap, per-key RGB,
underglow), D-57. Owner's own build: `generator/examples/ko-75-iso-ch.json` (75 % ISO-CH, 91 keys with 6 macro
keys at the left, **MX** hot-swap, per-key RGB, underglow), D-68, in `hardware/switch/ko-75-iso-ch/`.

## 2. Circuit (per board, independent of size)

| Block | Parts | Notes |
|---|---|---|
| Key | Choc board: Kailh Choc hot-swap socket CPG1350 (Choc v1 + v2, SWB-017); MX board: Kailh MX hot-swap socket CPG151101S11 (C2803348, SWB-026, D-68); 1N4148W SOD-123 (C81598, basic) | COL2ROW: column → switch → diode anode → cathode → row. One diode per key (SWB-006) |
| Columns | 74HC595 SOIC-16 (C431479), daisy-chained (Q7S → SER), 100 nF each | One register per 8 columns: 65 % = 2, full size = 3. Powered from `VLOGIC` (3.0 V; the 74HC595 runs from 2 V). Shares `SCAN_CLK` (SRCLK) and `SCAN_LAT` (RCLK) with the row chain; data in on `SCAN_MOSI`. `SCAN_CLK` gets 33 Ω series resistance at the switch board's contact (slow edges, contract) |
| Rows | 74HC165D,653 SOIC-16 (C5613), daisy-chained (QH → SER of the next), 100 nF each; 47 kΩ pull-down per row; BAT54C,215 SOT-23 (C37704, two diodes each) | One register per 8 rows (D-63, SWB-023). CLK = `SCAN_CLK`, SH/LD̅ = `SCAN_LAT` (low loads, high shifts), CLK INH = GND, QH of the last register → `SCAN_MISO`; unused inputs to GND. The BAT54C diode-OR all rows onto `KEY_INT` with a 470 kΩ pull-down (wake line). Levels at VLOGIC 3.0 V: a pressed key pulls its row to ≈ 2.4 V (1N4148W at 50 µA), `KEY_INT` ≈ 2.3 V (BAT54 at 5 µA), above 0.7 · VLOGIC = 2.1 V for both the 74HC165 and the nRF52840 |
| Per-key light | OPSCO SK6812MINI-E (C5149201), reverse mount in a 3.4 × 3.0 mm cut-out at (0, +4.7 mm) of every key on a Choc board (Choc light window, D-58) or (0, +5.08 mm) on an MX board (MX light window, D-68), 100 nF each | One data chain snaking through the rows; alternate rows turned 180° so DOUT faces the next key |
| Underglow | OPSCO SK6812-EC20 (C2909058, 2 × 2 mm, 3.7–5.5 V) on the underside, lens down, 100 nF each (D-60) | End of the data chain (SWB-019) |
| LED data | 74AHCT1G125 SOT-23-5 (C7484) from `LED_5V`, 330 Ω series, 100 kΩ pull-down on the input, 10 µF + 100 nF | Contact 18 `LED_DATA` (3.0 V from the core) to the first LED; the buffer is unpowered while `LED_5V` is off, so the chain draws nothing (SWB-020) |
| Descriptor | M24C02-WDW6TP TSSOP-8 (C283436) at 0x50, `VLOGIC` (2.5–5.5 V part, runs at 3.0 V), 100 nF | E0–E2 to GND (0x50); the generator writes the image (GEN-002); programmed by the core over I²C at first start |
| Port B | HX TYPE-C 16P L10.0 (C41427495, same footprint as the core's port A), USBLC6-2SC6 on D± (C5261088), PESD5V0S2BT on CC (C49338; ESD to GND only, no VBUS rail, D-76) | Back-left corner, mouth through the back wall (SWB-015). VBUS_B for 3 A to contacts 2–3 |
| Core contacts | 20 castellated half holes on the right edge in one row: 0.6 mm holes, 1.5 mm pitch, copper 1.0 mm into the board, at the core's positions (SWB-024, D-63) | The core's back end level with the board's back edge; contact 1 at 2.0 mm from it |

I²C addresses on the shared bus: EEPROM 0x50, core: MAX17048 0x36, BQ25628E 0x6A. No clash.

## 3. Board

- **Stackup:** 4 layers, 1.6 mm (SWB-013): F.Cu switch side with the row and LED-data lines, In1 GND plane, In2 `LED_5V` plane, B.Cu parts. All parts on the **bottom** side (single-sided assembly; switches and
  plate on the top). Bottom-side heights stay under the battery foam (MECH-003; battery position: OPEN-11).
- **Rules:** 0.15 mm track and clearance, 0.3/0.6 mm vias, matching the core (JLCPCB standard 2-layer rules allow
  0.127 mm). Power: `LED_5V`, SW lines and `VBUS_B` 0.5 mm or wider.
- **Key area:** 19.05 mm pitch (SWB-002), key centres from the layout file; 1.0 mm margin to the left, front and
  right edges of the key area, more at the right for the castellations.
- **Port B and the back edge:** the receptacle reaches 7 mm into the board from the back edge and is 10 mm wide;
  it does not fit between the top-row sockets. v1 leaves an 8 mm band behind the top row (owner's choice, D-66).
- **Control parts** (LED data buffer, registers, EEPROM): in the free space under the space bar and the wide
  modifier keys, chosen by the generator from the layout.
  Registers at 11 mm pitch where the space allows (else 8.5 mm), the EEPROM after the last register (D-70).
- **Routing (optional, D-70):** `--route` routes every net: structured row/column/LED lines, a 1.0 mm `VBUS_B`
  line along the back edge (1.8 mm, two vias per receptacle VBUS pin pair, D-73), the USB data pair on F.Cu over
  In1 (0.3 / 0.25 mm, 90 Ω on JLC04161H-7628, D-73, D-74), a GND via per bottom pad, then a maze router with legalize/clean-up rounds, layer-change
  joints, pruning and a final repair round. The owner's 75 % ISO-CH board: DRC 0, parity 0, 0 open, 967 vias,
  about 20 minutes. The underglow ring starts at the LED nearest the last key LED, so the chain has no long jump.

## 4. Every builder setting (D-66)

`node generator/configurator/export_matrix.js <dir>` writes a layout file for each size × standard × style (70),
with Choc v1 / v1 + v2 / MX (D-68), per-key light and underglow on and off and the extra key rows and columns at their limits;
`generator/check_matrix.py <dir>` generates each board and checks ERC, schematic parity and DRC (all severities).
2026-12-05: 70 of 70 pass, about 3 minutes on 16 threads. Placement rules that keep it so: matrix columns numbered
without gaps; the KEY_INT diodes in columns of three, 4.2 mm apart; the board text placed on the free spot nearest
the control parts; designators that would land on another part moved to the part's other side or hidden.

## 5. Open items

- **OPEN-28:** the 6 u stabilizer spacing (±47.625 mm, Cherry's table) needs confirming with the owner's stabilizer.
- **OPEN-12:** LED position checked against Choc v1/v2 light windows when the key footprint is drawn.
- Kailh CPG1350 socket: not in the JLCPCB catalogue (checked 2026-11-29); consign the sockets to JLCPCB or
  solder them by hand (SWB-010 allows both).
- Kailh CPG151101S11 (MX socket, D-68): LCSC C2803348; JLCPCB's parts search lists none (2026-12-05), stock not
  confirmed: consign or solder by hand, as the Choc socket (OPEN-29).
- **OPEN-29:** tall case and plate for MX boards.

## 6. Parts check (2026-11-29)

Every LCSC number in both schematics was looked up in the JLCPCB parts database (jlcsearch); all are listed, and
each part's package matches its footprint. The single source of truth for the switch board is now
`hardware/switch/bom/parts.csv` (hand-verified parts as `"kind": "fixed"` in `parts_query.json`).

| Check | Result |
|---|---|
| Supply ranges | SK6812MINI-E and SK6812-EC20, both 3.7–5.5 V, on `LED_5V`; 74HC595 (2–6 V) and M24C02 (2.5–5.5 V) on 3.0 V; 74AHCT1G125 on `LED_5V` |
| Logic levels | 3.0 V `LED_DATA` → 74AHCT1G125 (TTL input, V<sub>IH</sub> 2.0 V) → 5 V data (LED V<sub>IH</sub> 0.7 · V<sub>DD</sub> = 3.5 V) ✓; 74HC595 outputs 3.0 V to the switches, rows read by the 3.0 V MCU ✓ |
| I²C | EEPROM 0x50, MAX17048 0x36, BQ25628E 0x6A; one 4.7 kΩ pull-up pair on the core ✓ |
| Supply margin | On USB `LED_5V` follows VBUS. USB-C sources stay ≤ 5.5 V; the core's TPS2121 cuts an input off above ≈ 5.57 V (D-60), so the LEDs never see much more than their 5.5 V limit |
| Not stocked by JLCPCB | Kailh CPG135001S30 hot-swap socket (see above) |
| Basic vs extended | Diode, resistors and capacitors are basic parts; LEDs, ICs, USB-C and ESD are extended (one setup fee per part type) |

Stock counts were not re-read in bulk; re-check them in the JLCPCB order screen before ordering (last single checks:
SK6812MINI-E 137 k, 74HC595D(BJ) 38.9 k, M24C02 9.4 k, 74AHCT1G125 23 k, HX TYPE-C 16 k).
- Stabilizers (SWB-025, D-66, D-67: MX-style only, owner's choice): every key 2 u or longer gets a board-only footprint `ST<n>` (`Stabilizer_MX_<u>`,
  `_Vertical` for 2 u tall keys and the ISO enter) with MX-style PCB-mount holes: 3.05 mm at −7.0 mm and 4.0 mm at
  +8.24 mm from the switch centre, wire spacing ±11.9 mm (2–2.75 u), ±19.05 (3 u), ±47.625 (6 u), ±50.0 (6.25 u),
  ±57.15 (7 u). Source: KiCad `Button_Switch_Keyboard` `SW_Cherry_MX_*_PCB` (Cherry catalogue). They clear the
  socket pad (1.35 mm), the diode (1.7 mm) and the neighbouring key. The 6 u spacing is still to be confirmed (OPEN-28).
- Mounting / soft-mount points (SWB-012): with the plate design (P1 mechanical).
