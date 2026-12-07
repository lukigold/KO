#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""JLCPCB fabrication and assembly files for a generated switch board (generator contract: fab/, GEN-006).

    python3 generator/ko_gen/fab.py hardware/switch/<slug>            # refuses unless DRC and parity are clean
    python3 generator/ko_gen/fab.py hardware/switch/<slug> --force    # review copies only, never order these

Writes <board>/fab/:
  <slug>-rev-a-gerbers.zip     Gerbers (4 copper layers, mask, paste, silkscreen, outline) + Excellon drills
  <slug>-rev-a-bom.csv         JLCPCB assembly BOM: Comment, Designator, Footprint, LCSC Part #
  <slug>-rev-a-cpl.csv         JLCPCB placement: Designator, Mid X, Mid Y, Layer, Rotation
  <slug>-rev-a-fit-1to1.pdf    print at 100 % to check outline, holes and parts against plate and case
  <slug>-rev-a-top.png, -bottom.png   renders
  README.md                    order settings, part notes, checks
Only parts with an LCSC number are in BOM and CPL: the castellated core contacts (J1) and the stabilizer holes are
bare-board features. Output is deterministic apart from the timestamps KiCad writes into Gerbers and PDFs.
"""
import argparse
import csv
import json
import math
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PARTS = ROOT / "hardware" / "switch" / "bom" / "parts.csv"
LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu", "F.Paste", "B.Paste", "F.Silkscreen", "B.Silkscreen",
          "F.Mask", "B.Mask", "Edge.Cuts"]


def cli(*args) -> str:
    r = subprocess.run(["kicad-cli", *args], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"kicad-cli {' '.join(args[:3])} failed:\n{r.stdout}\n{r.stderr}")
    return r.stdout


def checks(pcb: pathlib.Path) -> dict:
    with tempfile.TemporaryDirectory() as t:
        out = pathlib.Path(t) / "drc.json"
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--schematic-parity", "--severity-all",
                        "-o", str(out), str(pcb)], capture_output=True)
        d = json.loads(out.read_text())
    return {"violations": len(d["violations"]), "parity": len(d.get("schematic_parity", [])),
            "unconnected": len(d["unconnected_items"])}


def natural(ref: str):
    m = re.match(r"([A-Z]+)(\d+)", ref)
    return (m.group(1), int(m.group(2))) if m else (ref, 0)


def corrections() -> dict:
    """LCSC number -> (degrees added to KiCad's rotation, (dx, dy) mm) for the CPL (parts.csv `jlc_rot`, `jlc_dx`,
    `jlc_dy`; D-78).

    JLCPCB places its own footprint (EasyEDA), whose zero orientation and origin are not always KiCad's. For a part on
    the bottom side the rotation is 180 deg minus the turn that takes JLCPCB's pads onto KiCad's (checked in JLCPCB's
    placement preview for SOT-23, SOIC-16, TSSOP-8 and the USB-C receptacle). (dx, dy) is JLCPCB's origin in the
    KiCad footprint's own coordinates (mm, y down, before flipping to the bottom)."""
    out = {}
    with PARTS.open() as f:
        for r in csv.DictReader(f):
            if r["lcsc"] and (r["jlc_rot"] or r["jlc_dx"] or r["jlc_dy"]):
                out[r["lcsc"]] = (int(r["jlc_rot"] or 0), (float(r["jlc_dx"] or 0), float(r["jlc_dy"] or 0)))
    return out


def parts() -> dict:
    """LCSC number -> (manufacturer part, note) from the switch-board parts list."""
    out = {}
    for r in csv.DictReader(PARTS.open()):
        if r["lcsc"]:
            out[r["lcsc"]] = (r["mfr"], r["description"])
    return out


def schematic_parts(sch: pathlib.Path) -> list:
    with tempfile.TemporaryDirectory() as t:
        raw = pathlib.Path(t) / "bom.csv"
        cli("sch", "export", "bom", "--output", str(raw), "--fields", "Reference,Value,Footprint,LCSC",
            "--group-by", "", "--exclude-dnp", str(sch))
        return [r for r in csv.DictReader(raw.open()) if r["LCSC"].strip()]


def bom(rows: list, names: dict, path: pathlib.Path) -> list:
    groups = {}
    for r in rows:
        fp = r["Footprint"].split(":")[-1]
        groups.setdefault((r["LCSC"].strip(), fp), []).append(r)
    lines = []
    for (lcsc, fp), rs in groups.items():
        refs = sorted((r["Reference"] for r in rs), key=natural)
        values = {r["Value"] for r in rs}
        comment = values.pop() if len(values) == 1 else names.get(lcsc, (lcsc, ""))[0]   # keys carry their legend
        lines.append((natural(refs[0]), [comment, ",".join(refs), fp, lcsc]))
    lines.sort()
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for _, line in lines:
            w.writerow(line)
    return [line for _, line in lines]


def socket_offsets(pcb: pathlib.Path) -> dict:
    """Hot-swap sockets: ref -> (dx, dy) from the footprint origin (the switch centre, on the top side) to the
    middle of the socket's two B.Cu pads, in board coordinates (mm, y down). The socket is a bottom-side part;
    JLCPCB places a part by its body centre, which for the Kailh sockets is the middle of their two pads."""
    text = pcb.read_text()
    out = {}
    for block in re.split(r"\n\t\(footprint ", text)[1:]:
        if not block.startswith('"ko-switch:Key_'):
            continue
        ref = re.search(r'\(property "Reference" "([^"]+)"', block).group(1)
        fa = re.search(r"\n\t\t\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", block)
        th = math.radians(float(fa.group(3) or 0))
        pads = [(float(m.group(1)), float(m.group(2))) for m in
                re.finditer(r'\(pad "\d+" smd \w+\s*\(at ([-\d.]+) ([-\d.]+)[^)]*\)[\s\S]*?\(layers "B\.Cu"', block)]
        if len(pads) != 2:
            sys.exit(f"{ref}: expected two B.Cu socket pads, found {len(pads)}")
        lx, ly = (pads[0][0] + pads[1][0]) / 2, (pads[0][1] + pads[1][1]) / 2
        out[ref] = (lx * math.cos(th) + ly * math.sin(th), -lx * math.sin(th) + ly * math.cos(th))
    return out


def cpl(pcb: pathlib.Path, refs: dict, path: pathlib.Path) -> int:
    """refs: reference -> LCSC number."""
    with tempfile.TemporaryDirectory() as t:
        pos = pathlib.Path(t) / "pos.csv"
        cli("pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both", "--exclude-dnp",
            "-o", str(pos), str(pcb))
        rows = [r for r in csv.DictReader(pos.open()) if r["Ref"] in refs]
    missing = set(refs) - {r["Ref"] for r in rows}
    if missing:
        sys.exit(f"parts in the BOM but not on the board: {sorted(missing, key=natural)[:10]}")
    rows.sort(key=lambda r: natural(r["Ref"]))
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        sockets, fix = socket_offsets(pcb), corrections()
        for r in rows:
            x, y, side = float(r["PosX"]), float(r["PosY"]), "Top" if r["Side"] == "top" else "Bottom"
            if r["Ref"] in sockets:            # the key footprint sits on top; its socket is a bottom part (D-77)
                dx, dy = sockets[r["Ref"]]
                x, y, side = x + dx, y - dy, "Bottom"      # the position file counts y upwards
            rot, (dx, dy) = fix.get(refs[r["Ref"]], (0, (0.0, 0.0)))
            if dx or dy:
                if side != "Bottom":
                    sys.exit(f"{r['Ref']}: CPL offsets are only worked out for bottom parts")
                th = math.radians(float(r["Rot"]))
                dy = -dy                                    # flipped to the bottom, then turned like the footprint
                bx, by = dx * math.cos(th) + dy * math.sin(th), -dx * math.sin(th) + dy * math.cos(th)
                x, y = x + bx, y - by                       # board y down, position file y up
            w.writerow([r["Ref"], f"{x:.3f}mm", f"{y:.3f}mm", side, f"{(float(r['Rot']) + rot) % 360:.0f}"])
    return len(rows)


def gerbers(pcb: pathlib.Path, path: pathlib.Path) -> None:
    with tempfile.TemporaryDirectory() as t:
        g = pathlib.Path(t)
        cli("pcb", "export", "gerbers", "--layers", ",".join(LAYERS), "--subtract-soldermask", "-o", str(g), str(pcb))
        cli("pcb", "export", "drill", "--format", "excellon", "--excellon-units", "mm",
            "--excellon-zeros-format", "decimal", "--excellon-separate-th", "-o", str(g), str(pcb))
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(g.iterdir()):
                z.write(f, f.name)


def drawing_and_renders(pcb: pathlib.Path, fab: pathlib.Path, name: str) -> None:
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        top, bot = t / "top.pdf", t / "bottom.pdf"
        cli("pcb", "export", "pdf", "--layers", "Edge.Cuts,F.Fab,F.Courtyard,F.Silkscreen", "--mode-single",
            "--ibt", "-o", str(top), str(pcb))
        cli("pcb", "export", "pdf", "--layers", "Edge.Cuts,B.Fab,B.Courtyard,B.Silkscreen", "--mode-single",
            "--ibt", "--mirror", "-o", str(bot), str(pcb))
        if shutil.which("pdfunite"):
            subprocess.run(["pdfunite", str(top), str(bot), str(fab / f"{name}-fit-1to1.pdf")], check=True)
        else:
            shutil.copy(top, fab / f"{name}-fit-1to1.pdf")
            shutil.copy(bot, fab / f"{name}-fit-1to1-bottom.pdf")
    for side in ("top", "bottom"):
        cli("pcb", "render", "--side", side, "--quality", "high", "-w", "2400", "-h", "1000",
            "--background", "opaque", "--zoom", "2.4", "-o", str(fab / f"{name}-{side}.png"), str(pcb))


def notes(fab: pathlib.Path, slug: str, name: str, lines: list, placed: int, res: dict, names: dict) -> None:
    sockets = [line for line in lines if "Key_" in line[2]]
    others = [line for line in lines if "Key_" not in line[2]]
    n_sockets = sum(len(line[1].split(",")) for line in sockets)
    rows = "\n".join(f"| {c} | {len(d.split(','))} | {lc} | {names.get(lc, ('', ''))[0]} |" for c, d, _f, lc in others)
    sock = ""
    if sockets:
        lc = sockets[0][3]
        sock = (f"| hot-swap socket (one per key) | {n_sockets} | {lc} | {names.get(lc, ('', ''))[0]} |\n")
    (fab / "README.md").write_text(f"""# {slug} rev A — JLCPCB order files

Generated by `generator/ko_gen/fab.py` from `hardware/switch/{slug}/`. Checks when written: DRC {res['violations']}
messages (all severities), parity {res['parity']}, {res['unconnected']} open connections.

## PCB order settings

| Setting | Value |
|---|---|
| Gerbers | `{name}-gerbers.zip` |
| Layers | 4, 1.6 mm FR-4, **stackup JLC04161H-7628** (impedance control: yes) |
| Impedance | USB_B_DP/DN on L1: coplanar differential pair 0.30 / 0.25 mm, 0.25 mm to the ground pour, reference L2 = 90 Ω by JLCPCB's calculator (D-74); with another stackup recalculate the width |
| Copper | 1 oz outer, 0.5 oz inner |
| Min. track / space, via | 0.15 / 0.15 mm, 0.3 mm drill / 0.6 mm pad (standard capability, no extra cost) |
| Surface | ENIG or HASL lead-free |
| **Castellated holes** | **Yes** — the core contacts (J1) on the right edge are half holes (SWB-024) |
| Remove order number | "Specify a location" if wanted; the board has free silkscreen at the back edge |

## Assembly (PCBA)

- **Side: bottom.** All parts sit on B.Cu (single-sided assembly); the top carries only the switch plate.
- BOM: `{name}-bom.csv`, placement: `{name}-cpl.csv` ({placed} parts placed).
- After upload, check every part's rotation in JLCPCB's placement preview (pin 1 of the ICs, the LEDs' notch,
  the USB-C receptacle at the back edge); correct a wrong one in the preview, not in KiCad.
- The hot-swap sockets ({n_sockets}) are in the BOM. If JLCPCB cannot source them (OPEN-29), untick that row and
  solder the sockets by hand (two large pads each, easy with a normal iron), or consign them through JLCPCB's
  parts service.

| Part | Qty | LCSC | Manufacturer part |
|---|---|---|---|
{rows}
{sock}
## Fit check

Print `{name}-fit-1to1.pdf` at 100 % (no "fit to page"), page 1 from the top, page 2 from the bottom (mirrored),
and lay plate, switches and the core board on it before ordering.
""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("board", type=pathlib.Path, help="generated board folder, e.g. hardware/switch/ko-75-iso-ch")
    ap.add_argument("--force", action="store_true", help="write review copies even if checks fail")
    a = ap.parse_args()
    slug = a.board.resolve().name
    pcb, sch = a.board / f"{slug}.kicad_pcb", a.board / f"{slug}.kicad_sch"
    res = checks(pcb)
    print(f"DRC {res['violations']}, parity {res['parity']}, unconnected {res['unconnected']}")
    if any(res.values()) and not a.force:
        sys.exit("refusing to write fabrication files for a board that is not clean and fully routed "
                 "(use --force for review copies, never order them)")
    fab = a.board / "fab"
    fab.mkdir(exist_ok=True)
    name = f"{slug}-rev-a"
    names = parts()
    rows = schematic_parts(sch)
    lines = bom(rows, names, fab / f"{name}-bom.csv")
    placed = cpl(pcb, {r["Reference"]: r["LCSC"].strip() for r in rows}, fab / f"{name}-cpl.csv")
    gerbers(pcb, fab / f"{name}-gerbers.zip")
    drawing_and_renders(pcb, fab, name)
    notes(fab, slug, name, lines, placed, res, names)
    print(f"{len(lines)} BOM lines, {placed} parts placed; written to {fab}")


if __name__ == "__main__":
    main()
