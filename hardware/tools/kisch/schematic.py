# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate KiCad 9 hierarchical schematics from a Python design description.

Connectivity is expressed with net names, not drawn wires: every pin gets a
short wire stub and a label (local label if the net stays on one sheet, global
label if it spans sheets, a GND power symbol for GND, a no-connect flag for
"NC"). Output is deterministic (UUIDs are derived from names), so the files
diff cleanly in git and the generator, not the KiCad GUI, is the source of truth.
"""
from __future__ import annotations

import copy
import math
import os
import pathlib
import uuid
from dataclasses import dataclass, field

from .sexpr import Str, dumps, find, find_all, parse

# KiCad's stock symbol library: $KICAD_SYMBOL_DIR, else the Linux or the macOS install location
KICAD_SYMBOLS = next((pathlib.Path(p) for p in (os.environ.get("KICAD_SYMBOL_DIR", ""), "/usr/share/kicad/symbols",
                      "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols") if p and pathlib.Path(p).is_dir()),
                     pathlib.Path("/usr/share/kicad/symbols"))
SCH_VERSION = "20250114"
LIB_VERSION = "20241209"
GRID = 1.27
STUB = 2.54
FONT = 1.27
NS = uuid.UUID("6f1c8e4a-5b7d-4f2a-9a3e-2c1d0b9e8f7a")
PAPER = {"A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0)}


def uid(*parts: str) -> str:
    return str(uuid.uuid5(NS, "/".join(parts)))


def snap(v: float, g: float = GRID) -> float:
    return round(round(v / g) * g, 4)


def fmt(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def effects(hide: bool = False, justify: str | None = None) -> list:
    e = ["effects", ["font", ["size", fmt(FONT), fmt(FONT)]]]
    if justify:
        e.append(["justify", *justify.split()])
    if hide:
        e.append(["hide", "yes"])
    return e


# --------------------------------------------------------------------------- libraries

_lib_cache: dict[str, dict[str, list]] = {}


def _load_lib(path: pathlib.Path) -> dict[str, list]:
    key = str(path)
    if key not in _lib_cache:
        tree = parse(path.read_text())
        _lib_cache[key] = {str(s[1]): s for s in find_all(tree, "symbol")}
    return _lib_cache[key]


def _flatten(lib: dict[str, list], name: str) -> list:
    sym = copy.deepcopy(lib[name])
    ext = find(sym, "extends")
    if not ext:
        return sym
    parent = _flatten(lib, str(ext[1]))
    child_props = {str(p[1]): p for p in find_all(sym, "property")}
    out = [parent[0], Str(name)]
    for item in parent[2:]:
        if isinstance(item, list) and item and item[0] == "property" and str(item[1]) in child_props:
            out.append(child_props.pop(str(item[1])))
        elif isinstance(item, list) and item and item[0] == "symbol":
            sub = copy.deepcopy(item)
            sub[1] = Str(str(sub[1]).replace(str(ext[1]), name, 1))
            out.append(sub)
        else:
            out.append(item)
    out[2:2] = list(child_props.values())
    return out


def kicad_symbol(lib_id: str) -> list:
    lib, name = lib_id.split(":", 1)
    return _flatten(_load_lib(KICAD_SYMBOLS / f"{lib}.kicad_sym"), name)


@dataclass
class Pin:
    number: str
    name: str
    etype: str
    x: float          # symbol coordinates (y up)
    y: float
    angle: int
    hidden: bool = False

    def outward(self) -> tuple[int, int]:
        """Screen-space unit vector pointing away from the symbol body."""
        return {0: (-1, 0), 90: (0, 1), 180: (1, 0), 270: (0, -1)}[self.angle % 360]


def rot_xy(x: float, y: float, rot: int) -> tuple[float, float]:
    """Screen offset of a symbol point (symbol coordinates, y up) for an instance turned by rot (CCW on screen)."""
    sx, sy = x, -y
    for _ in range((rot // 90) % 4):
        sx, sy = sy, -sx
    return sx, sy


def rot_dir(u: tuple[int, int], rot: int) -> tuple[int, int]:
    ux, uy = u
    for _ in range((rot // 90) % 4):
        ux, uy = uy, -ux
    return ux, uy


def power_symbol(net: str) -> list:
    """A power port for `net`, made from KiCad's power:VCC (arrow up, pin at the origin), renamed to the net."""
    sym = copy.deepcopy(kicad_symbol("power:VCC"))
    sym[1] = Str(f"PWR_{net}")

    def walk(n):
        if not isinstance(n, list):
            return
        if n and n[0] == "property" and len(n) > 2 and str(n[1]) == "Value":
            n[2] = Str(net)
        if n and n[0] == "property" and len(n) > 2 and str(n[1]) == "Description":
            n[2] = Str(f"Power port {net}")
        if n and n[0] == "symbol" and len(n) > 1 and str(n[1]).startswith("VCC_"):
            n[1] = Str("PWR_" + net + str(n[1])[3:])
        if n and n[0] == "name" and len(n) > 1 and str(n[1]) == "VCC":
            n[1] = Str(net)
        for c in n:
            walk(c)
    walk(sym)
    return sym


def symbol_pins(sym: list) -> list[Pin]:
    name = str(sym[1]).split(":")[-1]
    pins = []
    for sub in find_all(sym, "symbol"):
        sub_name = str(sub[1])
        unit, style = sub_name[len(name) + 1:].split("_")
        if unit not in ("0", "1") or style not in ("0", "1"):
            continue
        for p in find_all(sub, "pin"):
            at = find(p, "at")
            hidden = "hide" in p or any(isinstance(x, list) and x[:2] == ["hide", "yes"] for x in p)
            pins.append(Pin(str(find(p, "number")[1]), str(find(p, "name")[1]), p[1],
                            float(at[1]), float(at[2]), int(float(at[3])) if len(at) > 3 else 0, hidden))
    return pins


def symbol_bbox(sym: list, pins: list[Pin]) -> tuple[float, float, float, float]:
    """Body bounding box in screen coordinates relative to the origin (x0, y0, x1, y1)."""
    xs, ys = [], []

    def walk(n):
        if not isinstance(n, list) or not n:
            return
        if n[0] in ("start", "end", "xy", "center", "mid") and len(n) >= 3:
            try:
                xs.append(float(n[1]))
                ys.append(-float(n[2]))
            except ValueError:
                pass
        if n[0] == "pin":
            return
        for c in n:
            walk(c)

    for sub in find_all(sym, "symbol"):
        walk(sub)
    if not xs:
        xs = [p.x for p in pins] or [0]
        ys = [-p.y for p in pins] or [0]
    return min(xs), min(ys), max(xs), max(ys)


def ic_symbol(name: str, left=(), right=(), top=(), bottom=(), ref: str = "U",
              datasheet: str = "", description: str = "", footprint: str = "") -> list:
    """Build a rectangular IC symbol. Pins are (number, name, electrical_type[, hidden]).
    Pins with the same name on the same side are stacked on one position (first one visible)."""

    def stack(side):
        groups, order = {}, []
        for p in side:
            key = p[1]
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(p)
        return [groups[k] for k in order]

    L, R, T, B = stack(left), stack(right), stack(top), stack(bottom)
    char = FONT * 0.8
    max_l = max((len(g[0][1]) for g in L), default=0)
    max_r = max((len(g[0][1]) for g in R), default=0)
    width = max((max_l + max_r) * char + 6, max(len(T), len(B), 1) * 2.54 + 5.08, 12.7)
    half_w = math.ceil(width / 2 / 2.54) * 2.54
    rows = max(len(L), len(R), 1)
    extra = (5.08 if T else 0) + (5.08 if B else 0)
    half_h = math.ceil(((rows - 1) * 2.54 / 2 + 2.54 + extra / 2) / 2.54) * 2.54
    pins = []

    def add(group, x, y, angle):
        for i, (num, pname, etype, *rest) in enumerate(group):
            hidden = i > 0 or (rest and rest[0])
            pins.append((num, pname, etype if i == 0 else "passive", x, y, angle, hidden))

    def col_y(i, n):
        top_y = (n - 1) * 2.54 / 2 + (2.54 if T and not B else 0) - (2.54 if B and not T else 0)
        return snap(top_y - i * 2.54)

    for i, g in enumerate(L):
        add(g, -(half_w + 2.54), col_y(i, len(L)), 0)
    for i, g in enumerate(R):
        add(g, half_w + 2.54, col_y(i, len(R)), 180)
    for i, g in enumerate(T):
        add(g, snap((i - (len(T) - 1) / 2) * 2.54), half_h + 2.54, 270)
    for i, g in enumerate(B):
        add(g, snap((i - (len(B) - 1) / 2) * 2.54), -(half_h + 2.54), 90)

    def prop(key, value, y, hide=False):
        return ["property", Str(key), Str(value), ["at", "0", fmt(y), "0"], effects(hide)]

    body = ["symbol", Str(f"{name}_0_1"),
            ["rectangle", ["start", fmt(-half_w), fmt(half_h)], ["end", fmt(half_w), fmt(-half_h)],
             ["stroke", ["width", "0.254"], ["type", "default"]], ["fill", ["type", "background"]]]]
    unit = ["symbol", Str(f"{name}_1_1")]
    for num, pname, etype, x, y, angle, hidden in pins:
        pin = ["pin", etype, "line", ["at", fmt(x), fmt(y), str(angle)], ["length", "2.54"]]
        if hidden:
            pin.append(["hide", "yes"])
        pin += [["name", Str(pname), effects()], ["number", Str(num), effects()]]
        unit.append(pin)
    return ["symbol", Str(name), ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"],
            prop("Reference", ref, half_h + 1.27), prop("Value", name, -half_h - 1.27),
            prop("Footprint", footprint, 0, True), prop("Datasheet", datasheet, 0, True),
            prop("Description", description, 0, True), body, unit, ["embedded_fonts", "no"]]


# --------------------------------------------------------------------------- design model

@dataclass
class Part:
    ref: str
    lib_id: str
    value: str
    pins: dict[str, str]
    footprint: str = ""
    lcsc: str = ""
    mpn: str = ""
    dnp: bool = False
    in_bom: bool = True
    datasheet: str = ""
    description: str = ""


@dataclass
class Sheet:
    name: str
    filename: str
    paper: str = "A3"
    note: str = ""
    parts: list[Part] = field(default_factory=list)
    # drawn layout (optional): parts at fixed positions with explicit wires; pins listed in `wired` get no stub
    fixed: dict = field(default_factory=dict)          # ref -> (x, y, rot)
    wired: dict = field(default_factory=dict)          # ref -> set of pin numbers wired by `wires`
    wires: list = field(default_factory=list)          # ((x1, y1), (x2, y2))
    junctions: list = field(default_factory=list)      # (x, y)
    labels: list = field(default_factory=list)         # (x, y, net, (ux, uy)) at a wire end
    texts: list = field(default_factory=list)          # (x, y, text, size)
    text_at: dict = field(default_factory=dict)        # ref -> ((ref dx, dy), (value dx, dy), justify)
    boxes: list = field(default_factory=list)          # (x0, y0, x1, y1, title): framed functional blocks
    autowire: bool = False                             # fixed layout: wire the remaining sheet-local nets too

    def add(self, ref, lib_id, value, pins, **kw) -> Part:
        p = Part(ref, lib_id, value, pins, **kw)
        self.parts.append(p)
        return p


class Design:
    def __init__(self, project: str, title: str, rev: str, company: str, comments: list[str]):
        self.project, self.title, self.rev, self.company, self.comments = project, title, rev, company, comments
        self.sheets: list[Sheet] = []
        self.custom: dict[str, list] = {}   # "lib:Name" -> symbol
        self.custom_lib = ""
        self.power_nets: set[str] = set()   # drawn as power ports (arrow up) instead of global labels
        self.autowire = True                # blocks: wire local nets with the schematic router
        self.layout = "rows"                # "blocks": IC-centred blocks, inline passives wired, decoupling columns

    def sheet(self, name, filename, **kw) -> Sheet:
        s = Sheet(name, filename, **kw)
        self.sheets.append(s)
        return s

    def add_symbol(self, lib: str, sym: list) -> None:
        self.custom_lib = lib
        self.custom[f"{lib}:{sym[1]}"] = sym

    def symbol(self, lib_id: str) -> list:
        return copy.deepcopy(self.custom[lib_id]) if lib_id in self.custom else kicad_symbol(lib_id)

    # ----------------------------------------------------------------------- checks

    def nets(self) -> dict[str, list[tuple[str, str, str]]]:
        """net -> [(sheet, ref, pin)], resolving name-based pin mappings."""
        out: dict[str, list] = {}
        for s in self.sheets:
            for p in s.parts:
                for pin, net in self.resolve_pins(p).items():
                    out.setdefault(net, []).append((s.name, p.ref, pin))
        return out

    def resolve_pins(self, part: Part) -> dict[str, str]:
        pins = symbol_pins(self.symbol(part.lib_id))
        out = {}
        for pin in pins:
            if pin.number in part.pins:
                out[pin.number] = part.pins[pin.number]
            elif pin.name in part.pins:
                out[pin.number] = part.pins[pin.name]
            elif pin.etype == "no_connect":
                out[pin.number] = "NC"
            else:
                raise ValueError(f"{part.ref}: pin {pin.number} ({pin.name}) has no net")
        unknown = set(part.pins) - {p.number for p in pins} - {p.name for p in pins}
        if unknown:
            raise ValueError(f"{part.ref}: unknown pins {sorted(unknown)}")
        return out

    def check(self) -> list[str]:
        problems = []
        for net, members in self.nets().items():
            if net in ("NC", "GND"):
                continue
            refs = {(s, r) for s, r, _ in members}
            if len(members) < 2:
                problems.append(f"net {net} has only one pin: {members}")
            elif len(refs) < 2 and not net.startswith("NC_"):
                problems.append(f"net {net} connects only pins of one part: {members}")
        return problems

    # ----------------------------------------------------------------------- writing

    def write(self, outdir: pathlib.Path) -> None:
        outdir.mkdir(parents=True, exist_ok=True)
        root_uuid = uid(self.project, "root")
        sheet_of_net: dict[str, set] = {}
        for net, members in self.nets().items():
            sheet_of_net[net] = {s for s, _, _ in members}
        global_nets = {n for n, ss in sheet_of_net.items() if len(ss) > 1 and n not in ("GND", "NC")}
        global_nets -= self.power_nets
        if self.power_nets and self.custom_lib:
            for net in sorted(self.power_nets):
                self.custom[f"{self.custom_lib}:PWR_{net}"] = power_symbol(net)

        for i, s in enumerate(self.sheets):
            sheet_uuid = uid(self.project, "sheet", s.filename)
            path = f"/{root_uuid}/{sheet_uuid}"
            text = _SheetWriter(self, s, path, global_nets, i + 2).render()
            (outdir / s.filename).write_text(text)
        (outdir / f"{self.project}.kicad_sch").write_text(self._root(root_uuid))
        if self.custom:
            lib_dir = outdir / "lib"
            lib_dir.mkdir(exist_ok=True)
            syms = [s for k, s in sorted(self.custom.items())]
            lib = ["kicad_symbol_lib", ["version", LIB_VERSION], ["generator", Str("ko-kisch")],
                   ["generator_version", Str("9.0")], *syms]
            (lib_dir / f"{self.custom_lib}.kicad_sym").write_text(dumps(lib) + "\n")
            (outdir / "sym-lib-table").write_text(
                "(sym_lib_table\n\t(version 7)\n"
                f'\t(lib (name "{self.custom_lib}")(type "KiCad")(uri "${{KIPRJMOD}}/lib/{self.custom_lib}.kicad_sym")'
                '(options "")(descr "KO project symbols (generated)"))\n)\n')

    def _title_block(self, title: str) -> list:
        tb = ["title_block", ["title", Str(title)], ["rev", Str(self.rev)], ["company", Str(self.company)]]
        for i, c in enumerate(self.comments, 1):
            tb.append(["comment", str(i), Str(c)])
        return tb

    def _root(self, root_uuid: str) -> str:
        items = [["kicad_sch", ["version", SCH_VERSION], ["generator", Str("ko-kisch")],
                  ["generator_version", Str("9.0")], ["uuid", Str(root_uuid)], ["paper", Str("A4")],
                  self._title_block(self.title), ["lib_symbols"]]]
        root = items[0]
        root.append(_text(f"{self.title}: block overview. Every block is a hierarchical sheet; "
                          "nets between sheets use global labels.\nGenerated by hardware/core/tools/"
                          "gen_schematic.py. Do not edit in KiCad; edit the design data and regenerate.",
                          25.4, 25.4, uid(self.project, "root-note")))
        for i, s in enumerate(self.sheets):
            x, y = 25.4 + (i % 3) * 88.9, 50.8 + (i // 3) * 50.8
            su = uid(self.project, "sheet", s.filename)
            root.append(["sheet", ["at", fmt(x), fmt(y)], ["size", "63.5", "25.4"],
                         ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"],
                         ["fields_autoplaced", "yes"],
                         ["stroke", ["width", "0.1524"], ["type", "solid"]], ["fill", ["color", "0", "0", "0", "0.0000"]],
                         ["uuid", Str(su)],
                         ["property", Str("Sheetname"), Str(s.name), ["at", fmt(x), fmt(y - 0.7), "0"],
                          effects(justify="left bottom")],
                         ["property", Str("Sheetfile"), Str(s.filename), ["at", fmt(x), fmt(y + 26.0), "0"],
                          effects(justify="left top")],
                         ["instances", ["project", Str(self.project),
                                        ["path", Str(f"/{root_uuid}"), ["page", Str(str(i + 2))]]]]])
        root.append(["sheet_instances", ["path", Str("/"), ["page", Str("1")]]])
        root.append(["embedded_fonts", "no"])
        return dumps(root) + "\n"


def _text(s: str, x: float, y: float, u: str, size: float = 2.0) -> list:
    return ["text", Str(s), ["exclude_from_sim", "no"], ["at", fmt(x), fmt(y), "0"],
            ["effects", ["font", ["size", fmt(size), fmt(size)]], ["justify", "left", "top"]], ["uuid", Str(u)]]


class _NoFit(Exception):
    pass


class _SheetWriter:
    def __init__(self, design: Design, sheet: Sheet, path: str, global_nets: set, page: int):
        self.d, self.s, self.path, self.global_nets, self.page = design, sheet, path, global_nets, page
        self.items: list = []
        self.lib_ids: dict[str, list] = {}
        self.pwr = 0
        self.key = f"{design.project}/{sheet.filename}"
        self.local_nets: set = set()       # nets wired by the schematic router (autowire)
        self.pending: dict = {}            # net -> [(x, y, ux, uy)] pin tips waiting for wires
        self.bodies: list = []             # (x0, y0, x1, y1) symbol bodies and pin lines
        self.segs: list = []               # (a, b, net) wires drawn so far
        self.marks: list = []              # (x, y, w, h) label / power texts to keep clear
        self.pin_tips: list = []           # (x, y, net) every pin end
        self.failed: list = []

    def u(self, *parts) -> str:
        return uid(self.key, *parts)

    def label_len(self, net: str) -> float:
        if net == "GND":
            return 3.0
        if net == "NC":
            return 0.0
        return len(net) * FONT * 0.85 + (3.5 if net in self.global_nets else 1.0)

    def render(self) -> str:
        papers = [self.s.paper] if self.s.fixed else (("A4", "A3", "A2") if self.d.layout == "blocks"
                                                       else dict.fromkeys([self.s.paper, "A4", "A3"]))
        for paper in papers:
            try:
                self.items, self.lib_ids, self.pwr = [], {}, 0
                self.pending, self.bodies, self.segs, self.marks, self.pin_tips = {}, [], [], [], []
                self.s.paper = paper
                if self.s.fixed:
                    return self._render_fixed()
                return self._render_blocks() if self.d.layout == "blocks" else self._render()
            except _NoFit:
                continue
        raise ValueError(f"sheet {self.s.name}: parts do not fit on A2")

    def _render(self) -> str:
        w, h = PAPER[self.s.paper]
        left, top, right, bottom = 20.32, 33.02, w - 20.32, h - 45.72
        x, y, row_h = left, top, 0.0
        if self.s.note:
            self.items.append(_text(self.s.note, left, 15.24, self.u("note"), 1.8))
        for part in self.s.parts:
            sym = self.d.symbol(part.lib_id)
            pins = symbol_pins(sym)
            nets = self.d.resolve_pins(part)
            bx0, by0, bx1, by1 = symbol_bbox(sym, pins)
            ex0, ey0, ex1, ey1 = bx0, by0, bx1, by1
            for p in pins:
                ux, uy = p.outward()
                reach = STUB + self.label_len(nets[p.number]) if nets[p.number] != "NC" else 0
                px, py = p.x + ux * reach, -p.y + uy * reach
                ex0, ex1 = min(ex0, px, p.x - 1), max(ex1, px, p.x + 1)
                ey0, ey1 = min(ey0, py, -p.y - 1), max(ey1, py, -p.y + 1)
            side_pins = any(p.outward()[0] != 0 for p in pins)
            if not side_pins:                     # room for ref/value text to the right
                ex1 = max(ex1, bx1 + 2 + max(len(part.ref), len(part.value)) * FONT * 0.8)
            ey0 -= 5.08 if side_pins else 0      # room for ref/value above the body
            ey1 += 2.54 if side_pins else 0
            pw, ph = ex1 - ex0 + 5.08, ey1 - ey0 + 5.08
            if x + pw > right and x > left:
                x, y, row_h = left, y + row_h, 0.0
            if y + ph > bottom:
                raise _NoFit()
            ox, oy = snap(x - ex0 + 2.54, 2.54), snap(y - ey0 + 2.54, 2.54)
            self.place(part, sym, pins, nets, ox, oy, (bx0, by0, bx1, by1), side_pins)
            x += pw
            row_h = max(row_h, ph)

        lib_symbols = ["lib_symbols"]
        for lib_id, sym in sorted(self.lib_ids.items()):
            s = copy.deepcopy(sym)
            s[1] = Str(lib_id)
            lib_symbols.append(s)
        root = ["kicad_sch", ["version", SCH_VERSION], ["generator", Str("ko-kisch")],
                ["generator_version", Str("9.0")], ["uuid", Str(self.u("sheet"))], ["paper", Str(self.s.paper)],
                self.d._title_block(f"{self.d.title}: {self.s.name}"), lib_symbols, *self.items,
                ["embedded_fonts", "no"]]
        return dumps(root) + "\n"

    # ------------------------------------------------------------------ block layout
    WIRE = 2.54

    def _info(self, part):
        sym = self.d.symbol(part.lib_id)
        pins = symbol_pins(sym)
        return sym, pins, self.d.resolve_pins(part), symbol_bbox(sym, pins)

    def _reach(self, net):
        if net == "NC":
            return 0.0
        if net == "GND" or net in self.d.power_nets:
            return STUB + 5.0
        return STUB + self.label_len(net)

    def _wire_len(self, net, extra=0.0):
        """Inline wire long enough to carry the net's label above it (the PCB keeps the schematic's net names);
        `extra` staggers neighbouring inline parts so their texts do not overlap."""
        return snap(max(self.WIRE, len(net) * FONT * 0.85 + 2.54) + extra, 2.54)

    def _stagger(self, a, pins, inline):
        """Extra wire length per inline pin: alternate pins of one side 12.7 mm further out."""
        out, count = {}, {}
        for pin in sorted(pins, key=lambda p: (p.outward(), -p.y if p.outward()[1] == 0 else p.x)):
            if (a.ref, pin.number) in inline:
                side = pin.outward()
                k = count.get(side, 0)
                out[pin.number] = 12.7 * (k % 2)
                count[side] = k + 1
        return out

    def _render_blocks(self) -> str:
        sheet_nets = {}
        for p in self.s.parts:
            for net in self.d.resolve_pins(p).values():
                sheet_nets[net] = sheet_nets.get(net, 0) + 1
        self.local_nets = {n for n, c in sheet_nets.items() if c >= 2 and n not in self.global_nets
                           and n not in self.d.power_nets and n not in ("GND", "NC")}
        w, h = PAPER[self.s.paper]
        left, top, right, bottom = 20.32, 33.02, w - 20.32, h - 45.72
        if self.s.note:
            self.items.append(_text(self.s.note, left, 15.24, self.u("note"), 1.8))
        info = {p.ref: self._info(p) for p in self.s.parts}
        power = self.d.power_nets | {"GND"}
        members = {}                                       # net -> number of pins on this sheet
        for p in self.s.parts:
            for net in info[p.ref][2].values():
                members[net] = members.get(net, 0) + 1
        anchors = [p for p in self.s.parts if len(info[p.ref][1]) > 2 and not p.ref.startswith("#")]
        pin_of = {}                                        # net -> [(anchor, pin)] for visible side pins
        for a in anchors:
            for pin in info[a.ref][1]:
                net = info[a.ref][2][pin.number]
                if net not in power and net != "NC" and not pin.hidden:
                    pin_of.setdefault(net, []).append((a, pin))
        inline, decap, rest, used = {}, {a.ref: [] for a in anchors}, [], set()
        for p in self.s.parts:
            if p in anchors:
                continue
            sym, pins, nets, _ = info[p.ref]
            if len(pins) != 2 or p.ref.startswith("#"):
                rest.append(p)
                continue
            ns = [nets[q.number] for q in pins]
            if all(n in power for n in ns) and set(ns) != {"GND"}:
                sup = next(n for n in ns if n != "GND")
                cands = [a for a in anchors if sup in info[a.ref][2].values()]

                def num(ref):
                    d = "".join(ch for ch in ref if ch.isdigit())
                    return int(d) if d else 0
                a = min(cands, key=lambda a: (abs(num(a.ref) - num(p.ref)), num(a.ref))) if cands else None
                if a is not None:
                    decap[a.ref].append(p)
                    continue
            hit = None
            far_power = lambda q: all(nets[o.number] in power for o in pins if o.number != q.number)
            for q in [q for q in pins if not self.d.autowire or far_power(q)]:
                if members.get(nets[q.number], 0) != 2 or nets[q.number] in self.global_nets:
                    continue                               # only a node that is just this pin and this part
                for a, pin in pin_of.get(nets[q.number], []):
                    if (a.ref, pin.number) not in used:
                        hit = (a, pin, q)
                        break
                if hit:
                    break
            if hit:
                a, pin, q = hit
                used.add((a.ref, pin.number))
                inline[(a.ref, pin.number)] = (p, q)
            else:
                rest.append(p)

        # parts that are neither inline nor decoupling join the IC they share most nets with (drawn under it)
        sat = {a.ref: [] for a in anchors}
        loose = []
        for p in rest:
            pn = set(info[p.ref][2].values()) - power - {"NC"}
            best, score = None, 0
            for a in anchors:
                an = set(info[a.ref][2].values())
                for (ar, _pin), (ip, _q) in inline.items():        # nets of the IC's inline parts count too
                    if ar == a.ref:
                        an |= set(info[ip.ref][2].values())
                sc = len(pn & an)
                if sc > score:
                    best, score = a, sc
            (sat[best.ref] if best else loose).append(p)
        rest = loose

        blocks = []                                        # (anchor, x0, y0, x1, y1) in anchor-local coordinates
        capx = {}
        satpos = {}
        for a in anchors:
            sym, pins, nets, (bx0, by0, bx1, by1) = info[a.ref]
            ex0, ey0, ex1, ey1 = bx0 - 2.54, by0 - 7.62, bx1 + 2.54, by1 + 2.54
            for pin in pins:
                dx, dy = rot_xy(pin.x, pin.y, 0)
                ux, uy = pin.outward()
                reach = self._reach(nets[pin.number])
                if (a.ref, pin.number) in inline:
                    pp, q = inline[(a.ref, pin.number)]
                    far = next(x for x in info[pp.ref][1] if x.number != q.number)
                    reach = STUB + self._wire_len(nets[pin.number], 12.7) + 7.62 + self._reach(info[pp.ref][2][far.number])
                px, py = dx + ux * reach, dy + uy * reach
                ex0, ex1 = min(ex0, px - (2.54 if uy else 0)), max(ex1, px + (2.54 if uy else 0))
                ey0, ey1 = min(ey0, py - (2.54 if ux else 0)), max(ey1, py + (2.54 if ux else 0))
            ncap = len(decap[a.ref])
            capx[a.ref] = ex1 + 5.08
            if ncap:
                ex1 += 5.08 + 10.16 * ncap
                ey0 = min(ey0, by0 - 12.7)
                ey1 = max(ey1, by0 + 12.7)
            ex1 = max(ex1, ex0 + len(f"{a.ref}  {a.value}") * 1.6 * 0.9 + 5.08)    # room for the block title
            sw, sh = self._sat_size(sat[a.ref], info)
            satpos[a.ref] = (ex0 + 7.62, ey1 + 12.7)
            ex1 = max(ex1, ex0 + 7.62 + sw)
            ey1 = ey1 + (sh + 17.78 if sh else 0)
            blocks.append((a, ex0, ey0 - 5.08, ex1, ey1))

        x, y, row_h = left, top, 0.0
        for a, ex0, ey0, ex1, ey1 in blocks:
            bw, bh = ex1 - ex0 + 7.62, ey1 - ey0 + 7.62
            if x + bw > right and x > left:
                x, y, row_h = left, y + row_h, 0.0
            if y + bh > bottom:
                raise _NoFit()
            ox, oy = snap(x - ex0, 2.54), snap(y - ey0, 2.54)
            self._draw_block(a, ox, oy, info, inline, decap[a.ref], members, ox + capx[a.ref])
            sx0, sy0 = satpos[a.ref]
            self._draw_sat(sat[a.ref], info, ox + sx0, oy + sy0)
            self.items.append(_text(f"{a.ref}  {a.value}", snap(x, 2.54), snap(y, 2.54), self.u("title", a.ref), 1.6))
            x += bw
            row_h = max(row_h, bh)
        x, y = left, y + row_h
        row_h = 0.0
        for part in rest:                                  # everything else: one after another with labels
            sym, pins, nets, (bx0, by0, bx1, by1) = info[part.ref]
            ex0, ey0, ex1, ey1 = bx0, by0, bx1, by1
            for pin in pins:
                ux, uy = pin.outward()
                reach = self._reach(nets[pin.number])
                px, py = pin.x + ux * reach, -pin.y + uy * reach
                ex0, ex1 = min(ex0, px, pin.x - 1), max(ex1, px, pin.x + 1)
                ey0, ey1 = min(ey0, py, -pin.y - 1), max(ey1, py, -pin.y + 1)
            side_pins = any(q.outward()[0] != 0 for q in pins)
            if not side_pins:
                ex1 = max(ex1, bx1 + 2 + max(len(part.ref), len(part.value)) * FONT * 0.8)
            ey0 -= 5.08 if side_pins else 0
            ey1 += 2.54 if side_pins else 0
            pw, ph = ex1 - ex0 + 5.08, ey1 - ey0 + 5.08
            if x + pw > right and x > left:
                x, y, row_h = left, y + row_h, 0.0
            if y + ph > bottom:
                raise _NoFit()
            ox, oy = snap(x - ex0 + 2.54, 2.54), snap(y - ey0 + 2.54, 2.54)
            self.place(part, sym, pins, nets, ox, oy, (bx0, by0, bx1, by1), side_pins)
            x += pw
            row_h = max(row_h, ph)
        self._autowire()
        if self.failed:
            print(f"  {self.s.name}: labels kept for {', '.join(sorted(set(self.failed)))}")
        return self._finish()

    def _sat_extent(self, part, info):
        sym, pins, nets, (bx0, by0, bx1, by1) = info[part.ref]
        ex0, ey0, ex1, ey1 = bx0, by0, bx1, by1
        for pin in pins:
            ux, uy = pin.outward()
            reach = self._reach(nets[pin.number])
            px, py = pin.x + ux * reach, -pin.y + uy * reach
            ex0, ex1 = min(ex0, px, pin.x - 1), max(ex1, px, pin.x + 1)
            ey0, ey1 = min(ey0, py, -pin.y - 1), max(ey1, py, -pin.y + 1)
        side_pins = any(q.outward()[0] != 0 for q in pins)
        if not side_pins:
            ex1 = max(ex1, bx1 + 2 + max(len(part.ref), len(part.value)) * FONT * 0.8)
        ey0 -= 5.08 if side_pins else 0
        ey1 += 2.54 if side_pins else 0
        return ex0, ey0, ex1, ey1, side_pins

    def _sat_size(self, parts, info):
        w, h = 0.0, 0.0
        for p in parts:
            ex0, ey0, ex1, ey1, _ = self._sat_extent(p, info)
            w += ex1 - ex0 + 10.16
            h = max(h, ey1 - ey0 + 2.54)
        return w, h

    def _draw_sat(self, parts, info, x, y):
        for p in parts:
            sym, pins, nets, bbox = info[p.ref]
            ex0, ey0, ex1, ey1, side_pins = self._sat_extent(p, info)
            self.place(p, sym, pins, nets, snap(x - ex0, 2.54), snap(y - ey0, 2.54), bbox, side_pins)
            x += ex1 - ex0 + 10.16

    def _draw_block(self, a, ox, oy, info, inline, caps, members, cap_x):
        sym, pins, nets, bbox = info[a.ref]
        skip = {pin.number for pin in pins if (a.ref, pin.number) in inline}
        stagger = self._stagger(a, pins, inline)
        side_pins = any(q.outward()[0] != 0 for q in pins)
        self.place(a, sym, pins, nets, ox, oy, bbox, side_pins, skip=skip)
        for pin in pins:
            if pin.number not in skip:
                continue
            dx, dy = rot_xy(pin.x, pin.y, 0)
            P = (snap(ox + dx), snap(oy + dy))
            u = pin.outward()
            E = (snap(P[0] + u[0] * STUB), snap(P[1] + u[1] * STUB))
            net = nets[pin.number]
            wl = self._wire_len(net, stagger.get(pin.number, 0.0))
            J = (snap(E[0] + u[0] * wl), snap(E[1] + u[1] * wl))
            tag = f"{a.ref}.{pin.number}"
            self.wire(P, E, tag + "s")
            self.wire(E, J, tag + "j")
            self.label(J[0], J[1], net, (-u[0], -u[1]), tag + "l")    # text runs back over the wire
            pp, q = inline[(a.ref, pin.number)]
            psym, ppins, pnets, pbbox = info[pp.ref]
            far = next(x for x in ppins if x.number != q.number)
            best = None
            for r in (0, 90, 180, 270):
                qc, fc = rot_xy(q.x, q.y, r), rot_xy(far.x, far.y, r)
                d = (fc[0] - qc[0], fc[1] - qc[1])
                if abs(d[0] * u[1] - d[1] * u[0]) < 1e-6 and d[0] * u[0] + d[1] * u[1] > 0:
                    best = (r, qc)
                    break
            r, qc = best
            self.place(pp, psym, ppins, pnets, snap(J[0] - qc[0]), snap(J[1] - qc[1]), pbbox, False, rot=r,
                       skip={q.number})
        sym_b = bbox
        cx = cap_x
        for i, c in enumerate(caps):            # decoupling column: supply port on top, GND below
            csym, cpins, cnets, cbbox = info[c.ref]
            top_pin = next((x for x in cpins if cnets[x.number] != "GND"), cpins[0])
            r = 0 if rot_xy(top_pin.x, top_pin.y, 0)[1] < 0 else 180
            self.place(c, csym, cpins, cnets, snap(cx + 10.16 * i), snap(oy + sym_b[1] + 3.81), cbbox, False, rot=r)

    def _render_fixed(self) -> str:
        w, h = PAPER[self.s.paper]
        if self.s.autowire:
            cnt = {}
            for p in self.s.parts:
                for net in self.d.resolve_pins(p).values():
                    cnt[net] = cnt.get(net, 0) + 1
            self.local_nets = {n for n, c in cnt.items() if c >= 2 and n not in self.global_nets
                               and n not in self.d.power_nets and n not in ("GND", "NC")}
        for i, (x0, y0, x1, y1, title) in enumerate(self.s.boxes):
            self.items.append(["rectangle", ["start", fmt(x0), fmt(y0)], ["end", fmt(x1), fmt(y1)],
                               ["stroke", ["width", "0.3"], ["type", "dash"], ["color", "60", "90", "160", "1"]],
                               ["fill", ["type", "none"]], ["uuid", Str(self.u("box", str(i)))]])
            self.items.append(_text(title, x0 + 2.54, y0 + 2.54, self.u("boxt", str(i)), 2.2))
            self.marks.append((x0 + 2.0, y0 + 1.5, len(title) * 2.2, 4.0))
        if self.s.note:
            self.items.append(_text(self.s.note, 20.32, 15.24, self.u("note"), 1.8))
        for part in self.s.parts:
            sym = self.d.symbol(part.lib_id)
            pins = symbol_pins(sym)
            nets = self.d.resolve_pins(part)
            x, y, rot = self.s.fixed[part.ref]
            if x > w - 20 or y > h - 45:
                raise _NoFit()
            side_pins = any(p.outward()[0] != 0 for p in pins)
            self.place(part, sym, pins, nets, snap(x), snap(y), symbol_bbox(sym, pins), side_pins, rot=rot,
                       skip=self.s.wired.get(part.ref, set()))
        # KiCad joins a pin or a wire only at wire ends: split every wire at the junctions on it
        js = [(snap(x), snap(y)) for x, y in self.s.junctions]
        n_w = 0
        for a, b in self.s.wires:
            a, b = (snap(a[0]), snap(a[1])), (snap(b[0]), snap(b[1]))
            cuts = [a, b] + [q for q in js if q not in (a, b) and (
                (a[0] == b[0] == q[0] and min(a[1], b[1]) < q[1] < max(a[1], b[1])) or
                (a[1] == b[1] == q[1] and min(a[0], b[0]) < q[0] < max(a[0], b[0])))]
            cuts.sort(key=lambda c: (c[0], c[1]))
            for c0, c1 in zip(cuts, cuts[1:]):
                self.wire(c0, c1, f"fw{n_w}")
                n_w += 1
        for i, (x, y) in enumerate(self.s.junctions):
            self.items.append(["junction", ["at", fmt(snap(x)), fmt(snap(y))], ["diameter", "0"],
                               ["color", "0", "0", "0", "0"], ["uuid", Str(self.u("j", str(i)))]])
        for i, (x, y, net, u) in enumerate(self.s.labels):
            if net == "GND":
                self.gnd(snap(x), snap(y), {(0, 1): 0, (0, -1): 180, (1, 0): 90, (-1, 0): 270}[u], f"fl{i}")
            elif net in self.d.power_nets:
                self.power(snap(x), snap(y), net, {(0, -1): 0, (0, 1): 180, (1, 0): 270, (-1, 0): 90}[u], f"fl{i}")
            else:
                self.label(snap(x), snap(y), net, u, f"fl{i}")
        for i, (x, y, t, size) in enumerate(self.s.texts):
            self.items.append(_text(t, snap(x), snap(y), self.u("ft", str(i)), size))
        if self.s.autowire:
            self._autowire()
            if self.failed:
                print(f"  {self.s.name}: labels kept for {', '.join(sorted(set(self.failed)))}")
        return self._finish()

    # ------------------------------------------------------------------ schematic router (autowire)
    def _autowire(self) -> None:
        """Wire every pending local net: orthogonal A* on the 1.27 mm grid between pin ends, around symbol bodies,
        labels and power ports; it may cross a straight wire of another net (no junction), never run along one or
        through another net's pin end. One local label per net keeps the name the PCB uses. A net that cannot be
        wired gets labels at its pins, as before."""
        import heapq
        G = GRID
        w, h = PAPER[self.s.paper]
        nx, ny = int(w / G) + 1, int(h / G) + 1
        BLOCK = -1
        occ = {}                                        # (i, j) -> BLOCK | (net, "H" | "V" | "N")

        def ij(x, y):
            return int(round(x / G)), int(round(y / G))

        def block_rect(x0, y0, x1, y1, pad=0.0):
            i0, j0 = ij(x0 - pad, y0 - pad)
            i1, j1 = ij(x1 + pad, y1 + pad)
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    occ[(i, j)] = BLOCK
        for b in self.bodies:
            block_rect(*b, pad=0.0)
        for x, y, ww, hh in self.marks:
            block_rect(x, y, x + ww, y + hh)

        def mark_seg(a, b, net):
            (i0, j0), (i1, j1) = ij(*a), ij(*b)
            if (i0, j0) == (i1, j1):
                occ[(i0, j0)] = (net, "N") if occ.get((i0, j0)) != BLOCK else BLOCK
                return
            d = "H" if j0 == j1 else "V"
            n = max(abs(i1 - i0), abs(j1 - j0))
            for k in range(n + 1):
                c = (i0 + (i1 - i0) * k // n, j0 + (j1 - j0) * k // n)
                cur = occ.get(c)
                if cur == BLOCK:
                    continue
                end = k in (0, n)
                if cur is None and not end:
                    occ[c] = (net, d)
                else:
                    occ[c] = (net, "N")
        for a, b, net in self.segs:
            mark_seg(a, b, net if net else "#")
        tips = {}
        for x, y, net in self.pin_tips:
            tips[ij(x, y)] = net
            occ[ij(x, y)] = (net, "N")

        def route(net, starts, goals):
            """starts: {(i, j): first direction or None}; goals: set of cells. Returns cell path or None."""
            DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))
            gi = [g[0] for g in goals]
            gj = [g[1] for g in goals]
            heap, best = [], {}
            for c, d0 in starts.items():
                for d in ([d0] if d0 else DIRS):
                    heapq.heappush(heap, (0, 0, c, d, None))
            came = {}
            while heap:
                f, g, c, d, prev = heapq.heappop(heap)
                key = (c, d)
                if key in best and best[key] <= g:
                    continue
                best[key] = g
                came[key] = prev
                if c in goals and prev is not None:
                    path, k = [c], prev
                    while k is not None:
                        path.append(k[0])
                        k = came[k]
                    return path[::-1]
                for nd in DIRS:
                    if nd == (-d[0], -d[1]) or (prev is None and nd != d):
                        continue                             # leave a pin straight out of the symbol
                    n2 = (c[0] + nd[0], c[1] + nd[1])
                    if not (0 < n2[0] < nx and 0 < n2[1] < ny):
                        continue
                    cur = occ.get(n2)
                    cost = 1.0 + (4.0 if nd != d else 0.0)
                    if n2 in goals:
                        pass
                    elif cur == BLOCK:
                        continue
                    elif cur is not None:
                        onet, od = cur
                        if onet == net:
                            cost += 0.5
                        elif od == "N" or (od == "H" and nd[1] == 0) or (od == "V" and nd[0] == 0):
                            continue
                        else:
                            cost += 6.0                      # crossing a straight wire of another net
                    # keep a grid step away from other nets where possible
                    for dd in DIRS:
                        o = occ.get((n2[0] + dd[0], n2[1] + dd[1]))
                        if o not in (None, BLOCK) and o[0] != net:
                            cost += 0.6
                    ng = g + cost
                    hh = min(abs(n2[0] - a) + abs(n2[1] - b) for a, b in zip(gi, gj))
                    heapq.heappush(heap, (ng + hh, ng, n2, nd, key))
                    if len(best) > 250000:
                        return None
            return None

        pending_labels = []
        nets = sorted(self.pending.items(), key=lambda kv: (len(kv[1]),
                      max(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a in kv[1] for b in kv[1])))
        for net, pins in nets:
            if len(pins) < 2:
                for x, y, ux, uy in pins:
                    self._stub_label(x, y, ux, uy, net)
                continue
            best_try = None
            for root in range(len(pins)):                    # the first pin that the others can reach
                first = pins[root]
                tree = {ij(first[0], first[1])}
                drawn, lonely = [], []
                rest_ = pins[:root] + pins[root + 1:]
                for x, y, ux, uy in sorted(rest_, key=lambda p: abs(p[0] - first[0]) + abs(p[1] - first[1])):
                    path = route(net, {ij(x, y): (ux, uy)}, tree)
                    if path is None:
                        lonely.append((x, y, ux, uy))        # this pin keeps a label, the rest is wired
                        continue
                    drawn.append(path)
                    for c in path:
                        tree.add(c)
                if best_try is None or len(lonely) < len(best_try[1]):
                    best_try = (drawn, lonely)
                if not lonely:
                    break
            drawn, lonely = best_try
            if not drawn:
                self.failed.append(net)
                for x, y, ux, uy in pins:
                    self._stub_label(x, y, ux, uy, net)
                continue
            if lonely:
                self.failed.append(net + f" ({len(lonely)} pin)")
                for x, y, ux, uy in lonely:
                    self._stub_label(x, y, ux, uy, net)
            # emit wires (straight runs), junctions where 3+ wire ends / T meet
            deg = {}
            runs = []
            for path in drawn:
                k = 0
                while k < len(path) - 1:
                    m = k + 1
                    dx, dy = path[m][0] - path[k][0], path[m][1] - path[k][1]
                    while m + 1 < len(path) and (path[m + 1][0] - path[m][0], path[m + 1][1] - path[m][1]) == (dx, dy):
                        m += 1
                    runs.append((path[k], path[m]))
                    k = m
            # split runs at every point another run ends on, so all connections are end to end
            pts = {c for c, n_ in tips.items() if n_ == net}
            for a, b in runs:
                pts.add(a)
                pts.add(b)
            final = []
            for a, b in runs:
                cut = [a, b]
                for q in pts:
                    if q in (a, b):
                        continue
                    if a[0] == b[0] == q[0] and min(a[1], b[1]) < q[1] < max(a[1], b[1]):
                        cut.append(q)
                    elif a[1] == b[1] == q[1] and min(a[0], b[0]) < q[0] < max(a[0], b[0]):
                        cut.append(q)
                cut.sort(key=lambda c: (c[0], c[1]))
                for c0, c1 in zip(cut, cut[1:]):
                    final.append((c0, c1))
            final = list(dict.fromkeys(tuple(sorted(r)) for r in final if r[0] != r[1]))
            for a, b in final:
                deg[a] = deg.get(a, 0) + 1
                deg[b] = deg.get(b, 0) + 1
            for n_, (a, b) in enumerate(final):
                A, B = (a[0] * G, a[1] * G), (b[0] * G, b[1] * G)
                self.wire((snap(A[0]), snap(A[1])), (snap(B[0]), snap(B[1])), f"aw:{net}:{n_}", net)
                mark_seg(A, B, net)
            for c, dg in deg.items():
                if dg >= 3 or (dg >= 2 and tips.get(c) == net):
                    self.items.append(["junction", ["at", fmt(snap(c[0] * G)), fmt(snap(c[1] * G))], ["diameter", "0"],
                                       ["color", "0", "0", "0", "0"], ["uuid", Str(self.u("aj", net, f"{c}"))]])
            pending_labels.append((net, final))
        # one label per wired net, on a spot of its own wire that no other net's wire touches (a label joins
        # every wire under its anchor)
        def covered(c, net):
            for (p0, p1, n_) in self.segs:
                if n_ == net:
                    continue
                (i0, j0), (i1, j1) = ij(*p0), ij(*p1)
                if min(i0, i1) <= c[0] <= max(i0, i1) and min(j0, j1) <= c[1] <= max(j0, j1):
                    return True
            return False
        for net, final in pending_labels:
            spots = []
            for a, b in final:
                hor = a[1] == b[1]
                n = max(abs(b[0] - a[0]), abs(b[1] - a[1]))
                for k in range(1, n):
                    c = (a[0] + (b[0] - a[0]) * k // n, a[1] + (b[1] - a[1]) * k // n)
                    if not covered(c, net):
                        spots.append((0 if hor else 1, -n, k, c, hor))
            if not spots:                                   # any end of its own wire
                for a, b in final:
                    for c in (a, b):
                        if not covered(c, net):
                            spots.append((2, 0, 0, c, a[1] == b[1]))
            if not spots:
                continue
            _, _, _, c, hor = min(spots)
            self.items.append(["label", Str(net), ["at", fmt(snap(c[0] * G)), fmt(snap(c[1] * G)), "0" if hor else "90"],
                               ["fields_autoplaced", "yes"], effects(justify="left bottom"),
                               ["uuid", Str(self.u("awl", net))]])

    def _stub_label(self, sx, sy, ux, uy, net):
        ex, ey = snap(sx + ux * STUB), snap(sy + uy * STUB)
        self.wire((sx, sy), (ex, ey), f"sl:{net}:{sx}:{sy}", net)
        self.label(ex, ey, net, (ux, uy), f"sl:{net}:{sx}:{sy}")


    def _finish(self) -> str:
        lib_symbols = ["lib_symbols"]
        for lib_id, sym in sorted(self.lib_ids.items()):
            s = copy.deepcopy(sym)
            s[1] = Str(lib_id)
            lib_symbols.append(s)
        root = ["kicad_sch", ["version", SCH_VERSION], ["generator", Str("ko-kisch")],
                ["generator_version", Str("9.0")], ["uuid", Str(self.u("sheet"))], ["paper", Str(self.s.paper)],
                self.d._title_block(f"{self.d.title}: {self.s.name}"), lib_symbols, *self.items,
                ["embedded_fonts", "no"]]
        return dumps(root) + "\n"

    def place(self, part, sym, pins, nets, ox, oy, bbox, side_pins, rot=0, skip=(), labels=None):
        """Draw a symbol at (ox, oy) turned by rot; pins in `skip` get no stub (the caller wires them);
        labels: {pin number: net} for a label at the end of a skipped pin's wire (drawn by the caller)."""
        self.lib_ids.setdefault(part.lib_id, sym)
        bx0, by0, bx1, by1 = bbox
        if rot:
            pts = [rot_xy(x, -y, rot) for x, y in ((bx0, by0), (bx1, by1))]
            bx0, bx1 = sorted((pts[0][0], pts[1][0]))
            by0, by1 = sorted((pts[0][1], pts[1][1]))
        bottom_pins = any(p.outward() == (0, 1) for p in pins)
        top_pins = any(p.outward() == (0, -1) for p in pins)
        if side_pins and top_pins:           # top-left corner, clear of the centred top pins
            ref_at, val_at, just = (ox + bx0, oy + by0 - 3.81), (ox + bx0, oy + by0 - 1.27), "left"
        elif side_pins and bottom_pins:      # both above the body: the bottom is taken by pins
            ref_at, val_at, just = (ox, oy + by0 - 3.81), (ox, oy + by0 - 1.27), None
        elif side_pins:
            ref_at, val_at, just = (ox, oy + by0 - 1.27), (ox, oy + by1 + 2.54), None
        else:
            ref_at, val_at, just = (ox + bx1 + 1.27, oy - 1.27), (ox + bx1 + 1.27, oy + 1.27), "left"
        self.bodies.append((ox + bx0, oy + by0, ox + bx1, oy + by1))
        if part.ref in self.s.text_at:
            (rdx, rdy), (vdx, vdy), just = self.s.text_at[part.ref]
            ref_at, val_at = (ox + rdx, oy + rdy), (ox + vdx, oy + vdy)
        hidden_ref = part.ref.startswith("#")
        props = [
            ["property", Str("Reference"), Str(part.ref), ["at", fmt(ref_at[0]), fmt(ref_at[1]), "0"],
             effects(hide=hidden_ref, justify=just)],
            ["property", Str("Value"), Str(part.value), ["at", fmt(val_at[0]), fmt(val_at[1]), "0"],
             effects(justify=just)],
            ["property", Str("Footprint"), Str(part.footprint), ["at", fmt(ox), fmt(oy), "0"], effects(hide=True)],
            ["property", Str("Datasheet"), Str(part.datasheet or "~"), ["at", fmt(ox), fmt(oy), "0"], effects(hide=True)],
            ["property", Str("Description"), Str(part.description), ["at", fmt(ox), fmt(oy), "0"], effects(hide=True)],
        ]
        if part.lcsc:
            props.append(["property", Str("LCSC"), Str(part.lcsc), ["at", fmt(ox), fmt(oy), "0"], effects(hide=True)])
        if part.mpn:
            props.append(["property", Str("MPN"), Str(part.mpn), ["at", fmt(ox), fmt(oy), "0"], effects(hide=True)])
        if rot and not side_pins and part.ref not in self.s.text_at:   # two-pin parts on their side
            ref_at, val_at, just = (ox, oy - 2.54), (ox, oy + 2.54), None
            props[0][3] = ["at", fmt(ref_at[0]), fmt(ref_at[1]), "0"]
            props[1][3] = ["at", fmt(val_at[0]), fmt(val_at[1]), "0"]
            props[0][4] = effects(hide=hidden_ref)
            props[1][4] = effects()
        inst = ["symbol", ["lib_id", Str(part.lib_id)], ["at", fmt(ox), fmt(oy), str(rot)], ["unit", "1"],
                ["exclude_from_sim", "no"], ["in_bom", "yes" if part.in_bom else "no"], ["on_board", "yes"],
                ["dnp", "yes" if part.dnp else "no"], ["uuid", Str(self.u("sym", part.ref))], *props]
        for p in pins:
            inst.append(["pin", Str(p.number), ["uuid", Str(self.u("pin", part.ref, p.number))]])
        inst.append(["instances", ["project", Str(self.d.project),
                                   ["path", Str(self.path), ["reference", Str(part.ref)], ["unit", "1"]]]])
        self.items.append(inst)

        done = {}
        for p in pins:
            dx, dy = rot_xy(p.x, p.y, rot)
            sx, sy = snap(ox + dx), snap(oy + dy)
            net = nets[p.number]
            if p.number in skip:
                continue
            key = (sx, sy)
            if key in done:
                if done[key] != net:
                    raise ValueError(f"{part.ref}: stacked pins at {key} on nets {done[key]} and {net}")
                continue
            done[key] = net
            ux_, uy_ = rot_dir(p.outward(), rot)
            self.pin_tips.append((sx, sy, net))
            self.bodies.append((min(sx, sx - ux_ * 2.54), min(sy, sy - uy_ * 2.54),
                                max(sx, sx - ux_ * 2.54), max(sy, sy - uy_ * 2.54)))
            self.connect(part.ref, p, sx, sy, net, rot)

    def connect(self, ref, pin, sx, sy, net, rot=0):
        tag = f"{ref}.{pin.number}"
        if net == "NC":
            self.items.append(["no_connect", ["at", fmt(sx), fmt(sy)], ["uuid", Str(self.u("nc", tag))]])
            return
        ux, uy = rot_dir(pin.outward(), rot)
        if net in self.local_nets:
            self.pending.setdefault(net, []).append((sx, sy, ux, uy))
            return
        ex, ey = snap(sx + ux * STUB), snap(sy + uy * STUB)
        self.segs.append(((sx, sy), (ex, ey), net))
        self.items.append(["wire", ["pts", ["xy", fmt(sx), fmt(sy)], ["xy", fmt(ex), fmt(ey)]],
                           ["stroke", ["width", "0"], ["type", "default"]], ["uuid", Str(self.u("wire", tag))]])
        if net == "GND":
            self.gnd(ex, ey, {(0, 1): 0, (0, -1): 180, (1, 0): 90, (-1, 0): 270}[(ux, uy)], tag)
            return
        if net in self.d.power_nets:
            self.power(ex, ey, net, {(0, -1): 0, (0, 1): 180, (1, 0): 270, (-1, 0): 90}[(ux, uy)], tag)
            return
        self.label(ex, ey, net, (ux, uy), tag)

    def label(self, ex, ey, net, u, tag):
        ux, uy = u
        ln = len(net) * FONT * 0.85 + 2.0
        x0, y0 = ex + ux * GRID, ey + uy * GRID
        self.marks.append((min(x0, x0 + ux * ln), min(y0, y0 + uy * ln) - (1.3 if ux else 0),
                           abs(ux) * ln + (1.3 if uy else 0), abs(uy) * ln + (1.3 if ux else 0)))
        angle, just = {(1, 0): (0, "left"), (-1, 0): (180, "right"),
                       (0, -1): (90, "left"), (0, 1): (270, "right")}[(ux, uy)]
        if net in self.global_nets:
            self.items.append(["global_label", Str(net), ["shape", "passive"], ["at", fmt(ex), fmt(ey), str(angle)],
                               ["fields_autoplaced", "yes"], effects(justify=just), ["uuid", Str(self.u("gl", tag))],
                               ["property", Str("Intersheetrefs"), Str("${INTERSHEET_REFS}"),
                                ["at", fmt(ex), fmt(ey), "0"], effects(hide=True)]])
        else:
            self.items.append(["label", Str(net), ["at", fmt(ex), fmt(ey), str(angle)], ["fields_autoplaced", "yes"],
                               effects(justify=f"{just} bottom"), ["uuid", Str(self.u("lbl", tag))]])

    def power(self, x, y, net, rot, tag):
        self.marks.append({0: (x - 2.0, y - 6.0, 4.0, 5.0), 180: (x - 2.0, y + 1.0, 4.0, 5.0),
                           90: (x - 6.0, y - 2.0, 5.0, 4.0), 270: (x + 1.0, y - 2.0, 5.0, 4.0)}[rot])
        self.pwr += 1
        ref = f"#PWR0{self.page}{self.pwr:02d}"
        lib_id = f"{self.d.custom_lib}:PWR_{net}"
        sym = copy.deepcopy(self.d.custom[lib_id])
        self.lib_ids.setdefault(lib_id, sym)
        vx, vy = {0: (x, y - 3.81), 180: (x, y + 3.81), 270: (x + 3.81, y), 90: (x - 3.81, y)}[rot]
        self.items.append(["symbol", ["lib_id", Str(lib_id)], ["at", fmt(x), fmt(y), str(rot)], ["unit", "1"],
                           ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"],
                           ["uuid", Str(self.u("pwr", tag))],
                           ["property", Str("Reference"), Str(ref), ["at", fmt(x), fmt(y), "0"], effects(hide=True)],
                           ["property", Str("Value"), Str(net), ["at", fmt(vx), fmt(vy), "0"], effects()],
                           ["property", Str("Footprint"), Str(""), ["at", fmt(x), fmt(y), "0"], effects(hide=True)],
                           ["property", Str("Datasheet"), Str(""), ["at", fmt(x), fmt(y), "0"], effects(hide=True)],
                           ["property", Str("Description"), Str(""), ["at", fmt(x), fmt(y), "0"], effects(hide=True)],
                           ["pin", Str("1"), ["uuid", Str(self.u("pwrpin", tag))]],
                           ["instances", ["project", Str(self.d.project),
                                          ["path", Str(self.path), ["reference", Str(ref)], ["unit", "1"]]]]])

    def wire(self, a, b, tag, net=None):
        self.segs.append((a, b, net))
        self.items.append(["wire", ["pts", ["xy", fmt(a[0]), fmt(a[1])], ["xy", fmt(b[0]), fmt(b[1])]],
                           ["stroke", ["width", "0"], ["type", "default"]], ["uuid", Str(self.u("w", tag))]])

    def gnd(self, x, y, rot, tag):
        self.pwr += 1
        ref = f"#PWR0{self.page}{self.pwr:02d}"
        sym = kicad_symbol("power:GND")
        self.lib_ids.setdefault("power:GND", sym)
        vx, vy = {0: (x, y + 3.81), 180: (x, y - 3.81), 90: (x + 3.81, y), 270: (x - 3.81, y)}[rot]
        self.items.append(["symbol", ["lib_id", Str("power:GND")], ["at", fmt(x), fmt(y), str(rot)], ["unit", "1"],
                           ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"],
                           ["uuid", Str(self.u("gnd", tag))],
                           ["property", Str("Reference"), Str(ref), ["at", fmt(x), fmt(y), "0"], effects(hide=True)],
                           ["property", Str("Value"), Str("GND"), ["at", fmt(vx), fmt(vy), "0"], effects()],
                           ["property", Str("Footprint"), Str(""), ["at", fmt(x), fmt(y), "0"], effects(hide=True)],
                           ["property", Str("Datasheet"), Str(""), ["at", fmt(x), fmt(y), "0"], effects(hide=True)],
                           ["property", Str("Description"), Str(""), ["at", fmt(x), fmt(y), "0"], effects(hide=True)],
                           ["pin", Str("1"), ["uuid", Str(self.u("gndpin", tag))]],
                           ["instances", ["project", Str(self.d.project),
                                          ["path", Str(self.path), ["reference", Str(ref)], ["unit", "1"]]]]])
