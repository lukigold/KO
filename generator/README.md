# KO generator

Turns a layout into a complete keyboard package ([docs/contracts/generator.md](../docs/contracts/generator.md)).
The Python generator itself comes next in P1 (GEN-001); what exists today is its input side.

| Path | Content |
|---|---|
| `configurator/check_builder.js`, `check_schema.py` | Checks for the page and for layout files |
| `configurator/index.html` | Layout builder: one self-contained web page. Pick size, staggered or grid, standard and legends, connection, switch types (several at once), per-key light and underglow, add extra key rows or columns with functions, then save or copy the KO layout file |
| `schema/ko-layout-3.schema.json` | JSON Schema of the KO layout file v3, the generator's input (`ko-layout-1`, `-2`: older versions) |
| `switches/compat.py`, `compat.json` | Which switch types share a key position (soldered or hot-swap, with or without the per-key LED), from the footprint geometry. Running it also refreshes the data inside the layout builder page |
| `configurator/export_matrix.js` | Writes one layout file per builder setting (sizes, standards, styles, lighting, switches, extra keys) by running the page's script in Node |
| `check_matrix.py` | Generates and checks a switch board for every layout file in a folder (ERC, parity, DRC) |
| `ko_gen/` | The switch-board generator: `generate.py <layout> [--pcb] [--route] [--out <dir>]` |
| `examples/ko-75-iso-ch.json` | The owner's build as in SYS-01: 75 %, ISO-CH, staggered, wireless, hot-swap Choc v1, per-key RGB (file v3) |

## Using the layout builder

Open `configurator/index.html` in a browser (no server needed), or use the published copy on claude.ai, where builds
can also be saved on the page for Claude to pick up. In a plain browser, "Download .json" saves the file directly.

## Checks (GEN-011)

`check_builder.js` opens the page in headless Chromium (Playwright) and, for both layout styles and every size and standard with extra rows
and columns, checks for overlapping keys and duplicate ids, compares the KLE export with the KO file and reads the KO
file back. `check_schema.py` validates layout files against the schema.

```bash
node generator/configurator/check_builder.js /tmp/ko-layouts.json
```

```bash
python3 generator/configurator/check_schema.py /tmp/ko-layouts.json generator/examples/ko-75-iso-ch.json
```

## Generating a switch board

```bash
python3 generator/ko_gen/generate.py generator/examples/ko-65-iso-ch.json
```

```bash
/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 generator/ko_gen/generate.py generator/examples/ko-65-iso-ch.json --pcb
```

The owner's own board (75 % ISO-CH, MX, D-68) comes from `generator/examples/ko-75-iso-ch.json` the same way.
A board takes one socket family: Choc v1 / v2 or MX alone; the generator refuses MX mixed with Choc (D-38).

The first writes the schematic and runs ERC; `--pcb` (KiCad's Python, with numpy) also writes the placed PCB to
`hardware/switch/<name>/`. Same layout file, same files. `KO_ROUTE_KEYS=1 ... --pcb --route` additionally routes
the key matrix and the LED chain (about 4 minutes) and leaves port B, the registers, the EEPROM and the core
contacts open for routing by hand (D-66). Without `KO_ROUTE_KEYS`, `--route` routes every net (about 20 minutes for the
owner's 75 % board: DRC 0, parity 0, 0 open, D-70); the result is deterministic and may still be reworked by hand.

## JLCPCB order files (D-72)

```bash
python3 generator/ko_gen/fab.py hardware/switch/ko-75-iso-ch
```

Writes `fab/` beside the board: Gerbers + drills (zip), BOM, CPL, 1:1 fit-check PDF, renders and a README with
the order settings. It refuses a board that is not DRC-clean, parity-clean and fully routed.

## Every builder setting (D-66)

```bash
node generator/configurator/export_matrix.js /tmp/ko-matrix
```

```bash
/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 generator/check_matrix.py /tmp/ko-matrix
```

Every board must pass: ERC 0 errors, 0 parity issues, no DRC message of any severity (open connections are expected:
the boards are placed, not routed). Run it after any change to the builder or the generator.
