# Bench test: port B with a 3 A charger and a flat battery (P1)

**For:** the owner, on the first assembled switch board (`ko-75-iso-ch` rev A) and compact core (rev A).
**Checks:** SWB-015 (port B passes VBUS_B, D±, CC to the core), CORE-003 (charging from either port at 5 V),
CORE-004 (power path), CORE-024 (no back-feeding), CORE-066 (VBUS mux, CC sensing, cut-off below 6 V),
and the open points of D-71 and D-73: a 3 A charger must turn on VBUS for a board that is switched off with a flat
battery, and VBUS_B must carry 3 A.
**Results go to** [`docs/verification/p1.md`](../p1.md) (one table per part, with photos of the meter readings).

## What you can and cannot test today

- **No firmware is needed** for parts A–E. Without firmware the charger's input limit is set by its ILIM resistor
  (R101, 5.1 kΩ → **about 490 mA from VBUS**), so a 3 A charger will deliver at most about 0.5 A. That is enough to
  prove that the charger is recognised and that charging starts.
- **The full 3 A copper path** is tested without the core in part A (a bench supply drives 3 A through VBUS_B alone).
- **Charging at full input current** (firmware reads CC, sets IINDPM to 3 A) is part F, once the P2 firmware exists.

## Safety (AGENTS.md §7, read before you start)

- **Supervise every charging step.** Stay at the bench. Work on a non-flammable surface, the cell in a LiPo bag or on
  a ceramic tile, nothing flammable within 30 cm.
- **The cell must have its protection board** (CORE-001). Never bypass it, never connect a bare cell.
- **"Flat" means 3.0–3.5 V,** not deep-discharged. If the cell reads **below 2.5 V**, or is swollen, warm or damaged:
  **do not charge it**. Note it and use another cell.
- **The battery NTC must be fitted** on pads J102 and taped to the cell. Without it the charger keeps charging
  suspended, and a test without temperature monitoring is not allowed.
- **First charge from a current-limited bench supply** (part D), the real charger only afterwards (part E).
- **Abort at once** if anything smells, smokes, a part is too hot to touch (> 60 °C), the cell exceeds 45 °C, the cell
  voltage goes above 4.25 V, or a current is far outside the expected range. Abort = unplug USB first, then the cell.
- Solder the battery leads one at a time, the other insulated; never let the bare ends touch (design note §11).

## Equipment

| Item | Note |
|---|---|
| Bench supply, 0–6 V, ≥ 3 A, with current limit | constant-current mode needed for part A |
| USB-C **plug** breakout (male) with VBUS, GND, CC1, CC2 on terminals | feeds the bench supply into port B; "USB-C male breakout with CC" |
| USB-C inline power meter (V, A; shows CC voltage if possible) | between charger cable and port B |
| USB-C charger with a 3 A advertisement and a 3 A (e-marked or 5 A) C-to-C cable | most PD chargers advertise 3 A on CC at 5 V; note the model |
| 2 multimeters | one for voltage, one for current, or the bench supply's display for current |
| 10 kΩ resistor, ¼ W | stands in for a 3 A source's Rp in part C |
| 2 short wires, 1 mm² or thicker, with clips | for part A |
| Thermometer (IR or thermocouple), better a thermal camera | cell, U101 (BQ25628E), U303 (TPS2121), the VBUS_B trunk |
| 1S LiPo with protection board, at 3.0–3.5 V, NTC 10 kΩ (103AT) taped on | the cell chosen for the build (OPEN-11) |
| Optional: oscilloscope | hot-plug overshoot, part E5 |

## Where to measure

| Point | Board | Where |
|---|---|---|
| VBUS at the receptacle | switch board | J2 VBUS pins, or on the plug breakout's VBUS terminal |
| VBUS_B at the core | switch board / core | core contacts 2 and 3 (J1 on the switch board, J401 on the core) |
| CC1_B, CC2_B | core | core contacts 7 and 11, or CC1/CC2 on the plug breakout |
| VBUS after the mux | core | **TP501** (bottom) |
| VBUS_A | core | **TP522** |
| Battery | core | **TP503** (VBAT), GND at **TP523** |
| USB data after the switch | core | TP509 (D+), TP510 (D−) |

Contact numbers are printed on the silkscreen; contact 1 is GND.

---

## Part A — VBUS_B copper at 3 A (switch board alone, before the core is soldered on)

The trunk is 1.8 mm × 320 mm of 1 oz copper plus legs and vias: **about 0.1 Ω** by calculation (D-73).

1. Bare switch board (sockets and LEDs may be fitted), nothing in port B.
2. Clip wire 1 from the bench supply **+** to the **VBUS_B** terminal of the plug breakout and plug it into port B.
   Clip wire 2 from the bench supply **−** to **core contacts 2 and 3** (both, they are the VBUS_B end of the trunk).
   The current then flows only through the VBUS_B copper; nothing else is in the loop.
3. Bench supply: voltage limit **1.0 V**, current limit **0.5 A**. Switch on. Read the voltage between a **VBUS pin of
   J2** (its solder joint on the bottom) and contact 2 with the multimeter, not at the supply or the breakout, so that
   the plug's contact resistance is not in the reading.
4. Raise the current limit to **3.0 A**. Read the voltage again right away, then after **5 minutes**.
   Measure the temperature along the trunk (back edge, top side) and at the receptacle.
5. Switch off.

| Check | Pass | Fail |
|---|---|---|
| Drop at 0.5 A | 0.03–0.07 V | outside: wrong path or a bad joint |
| Drop at 3.0 A, right away | ≤ 0.40 V (≤ 0.13 Ω) | > 0.40 V |
| Drop after 5 min at 3.0 A | rises by ≤ 10 % | rises more |
| Temperature rise after 5 min | ≤ 15 K anywhere (≈ 6 K expected on the trunk) | > 15 K, or a hot spot at a via or the receptacle |

## Part B — first power-up from port B (assembled, no battery)

Core soldered to the switch board. **No battery.** Power switch on J103 **open** (off).

1. Bench supply: **5.0 V, current limit 0.2 A**, off. Connect it to the plug breakout's VBUS and GND; leave CC open.
   Plug into port B.
2. Switch on. Read the current and VBUS at TP501.
3. Close the power switch (or bridge J103). Read the current again.
4. Read **TP522 (VBUS_A)**.
5. Over-voltage cut-off (CORE-066, D-60): with the current limit still at 0.2 A, raise the supply slowly from 5.0 V in
   0.05 V steps, watching TP501. Note where it drops to 0 V. Lower the voltage again and note where it comes back.
   Do not go above 6.0 V.
6. Back to 5.0 V. Switch off.

| Check | Pass | Fail |
|---|---|---|
| Current, switch off | < 30 mA, steady | > 50 mA, or the supply goes into current limit |
| TP501 | 4.9–5.0 V | < 4.8 V |
| Current, switch on | < 100 mA (radio idle, no LEDs) | supply in current limit |
| TP522 (VBUS_A), port A empty | < 0.3 V (no back-feeding, CORE-024) | > 0.5 V |
| Cut-off | TP501 drops between **5.45 and 5.70 V** and returns below that | no cut-off up to 6.0 V, or a cut-off below 5.4 V |

## Part C — CC as a 3 A charger sees it (board switched off, battery fitted and flat)

This is the D-71/D-73 check without risking anything: a 3 A source pulls CC up with 10 kΩ to 5 V and turns VBUS on
only if it reads Rd (5.1 kΩ) **and** sees VBUS below vSafe0V (0.8 V) — the Type-C state machine checks both before it
switches VBUS on. An unpowered chip clamping CC would look like Ra (< 0.85 V). **OPEN-31 / D-76:** a USBLC6 on CC would lead the CC pull-up into the unpowered VBUS_B through its rail diode; the switch board therefore carries ESD diodes to GND only on CC (U2, PESD5V0S2BT). Step 6 confirms that VBUS_B stays at 0 V.

1. Solder the flat battery to J101 (BAT+ = cell +) with the NTC taped to it. Power switch **open**. Nothing in port A.
   Measure **TP503**: note the cell voltage (3.0–3.5 V, otherwise stop, see Safety).
2. Plug the breakout into port B, **no supply** on VBUS.
3. Connect the 10 kΩ resistor from a 5.0 V source (the bench supply, its − to the breakout GND) to **CC1** of the
   breakout. Measure CC1 against GND.
4. Move the resistor to **CC2**. Measure again.
5. Repeat 3–4 with the power switch **closed** (board on from the battery).
6. With the resistor on CC1 again, measure **VBUS on the breakout** (= VBUS_B) against GND. Then remove the battery and
   measure once more.

| Check | Pass | Fail |
|---|---|---|
| CC1 and CC2, switch open and closed | **1.31–2.04 V** (expected ≈ 1.69 V: 5 V × 5.1 k / 15.1 k) | < 0.85 V (looks like Ra: charger stays off) or > 2.2 V (Rd missing) |
| VBUS on the breakout during the test (step 6) | **< 0.8 V** (vSafe0V; expected < 0.1 V with D-76) | ≥ 0.8 V: something leaks into VBUS_B: note the value, check U2's part number, go on to part E anyway (the charger's behaviour is the real answer) |

## Part D — first charge from the bench supply (supervised)

1. Battery and NTC as in part C, power switch **open**.
2. Bench supply **5.0 V, current limit 1.0 A**, off, on the breakout's VBUS/GND; leave CC open. Plug into port B.
3. Switch on. Watch the current for the first 10 s, then read TP501, TP503 and the current every 5 minutes for
   **30 minutes**. Measure the cell, U101 and U303 temperatures at the same times.
4. Pull the NTC off the cell and warm it gently with your fingers or a hair dryer on low (never the cell itself) until
   charging stops; let it cool and check that charging resumes (CORE-002; the full 0/45 °C check with a heat gun is in
   the rev A plan).
5. Unplug USB. Measure TP503 again after 1 minute.

| Check | Pass | Fail |
|---|---|---|
| Input current | rises within 2 s to **0.35–0.52 A** (ILIM ≈ 490 mA) and stays there | 0 A (charging not started), or the supply hits 1.0 A |
| TP501 | ≥ 4.75 V | lower: input collapsing |
| TP503 | rises steadily (≈ 0.1–0.2 V in 30 min from 3.3 V, depending on the cell) | falls, or jumps above 4.25 V |
| Temperatures after 30 min | cell ≤ 35 °C, U101 and U303 ≤ 60 °C | above: abort |
| NTC warmed | input current drops to a few mA, comes back after cooling | keeps charging |

## Part E — the 3 A charger (supervised)

1. Same set-up, power switch **open**, battery as left after part D (or a fresh flat cell, 3.0–3.5 V).
2. Plug the charger into the mains, the inline meter on its cable, the cable into **port B**.
3. Within 5 s: read the meter (V, A) and, if it shows it, the CC voltage. Then read TP501 and TP503.
4. Leave it **15 minutes**, supervised; read current and temperatures every 5 minutes.
5. Unplug, turn the plug over (other CC pin), plug in again, repeat step 3.
6. Optional, with an oscilloscope on TP501 (10× probe, short ground spring to TP523, single trigger at 5.5 V rising):
   plug the charger in five times and note the highest peak.
7. Optional, the mux: with the charger in port B, plug a computer into port A. TP501 stays up; the board now draws
   from port A. Unplug port A: charging continues from port B.

| Check | Pass | Fail |
|---|---|---|
| Charger turns VBUS on, both plug orientations | meter shows 4.9–5.25 V within 1 s | 0 V: the charger did not see Rd, or saw VBUS above vSafe0V (part C, D-76); try a second charger model and note both |
| CC (if the meter shows it) | 1.31–2.04 V | < 0.85 V |
| Input current | 0.35–0.52 A (no firmware: ILIM) | 0 A, or > 0.6 A (ILIM not working) |
| Temperatures after 15 min | as in part D | above: abort |
| Hot-plug peak at TP501 | < 10 V (D-73 estimate; the cut-off may flicker on the peak, that is fine) | ≥ 10 V |
| Mux | no reset or drop of TP501 when port A is plugged or unplugged | TP501 drops or the board resets |

## Part F — full input current (after the P2 firmware sets IINDPM)

To be done once firmware reads CC1_B/CC2_B and sets the charger's input limit to 3 A (design note §11):

1. As part E, with the firmware's charge current set to its default 1 A (CORE-005), then to the maximum the cell allows.
2. Read the inline meter current, the voltage at J2 VBUS and at core contact 2 (VBUS_B), and TP501.

| Check | Pass |
|---|---|
| Firmware reads the advertisement | 3 A charger → 3 A limit in the log (defmt) |
| Drop J2 VBUS → contact 2 | ≤ 0.13 V per ampere drawn (part A) |
| Temperatures after 30 min | cell ≤ 45 °C (charger stops above), everything else ≤ 60 °C |

---

## Record

For each part: date, board serial or photo, charger model and cable, cell type and starting voltage, every value in
the tables above, and pass/fail. Photos of the meter readings are enough. Failures: note what you saw, unplug, and
do not continue to the next part.
