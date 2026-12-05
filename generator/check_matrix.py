#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate and check a switch board for every layout file in a folder (GEN-011, D-66).

    node generator/configurator/export_matrix.js /tmp/ko-matrix
    <KiCad python> generator/check_matrix.py /tmp/ko-matrix [/tmp/ko-matrix-out]

For each file: schematic + ERC, placed PCB, then `kicad-cli pcb drc --schematic-parity`. A board passes with
ERC 0 errors, 0 parity issues and no DRC violation of any severity; open connections are expected (the board is
placed, not routed). Runs one board per CPU core.
"""
import collections
import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent


def check(layout: pathlib.Path, out: pathlib.Path) -> dict:
    # one numpy thread per board: with a thread pool in each of many parallel boards the pools spin for minutes
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1")
    r = subprocess.run([sys.executable, str(HERE / "ko_gen" / "generate.py"), str(layout), "--pcb", "--out", str(out)],
                       capture_output=True, text=True, env=env)
    res = {"layout": layout.name}
    m = re.search(r"(\d+) keys, (\d+)x(\d+) matrix, (\d+) underglow.*?ERC (\d+) errors", r.stdout)
    if r.returncode != 0 or not m:
        res["fail"] = (r.stdout + r.stderr)[-1500:]
        return res
    res.update(keys=int(m[1]), rows=int(m[2]), cols=int(m[3]), glow=int(m[4]), erc=int(m[5]))
    sys.path.insert(0, str(HERE / "ko_gen"))
    import layout as lay
    slug = lay.slug_of(json.load(open(layout))["name"])
    pcb = out / slug / f"{slug}.kicad_pcb"
    rpt = pcb.with_suffix(".drc.json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--schematic-parity", "--severity-all", "-o", str(rpt),
                    str(pcb)], capture_output=True)
    d = json.loads(rpt.read_text())
    res["drc"] = dict(collections.Counter(f"{v['severity']}:{v['type']}" for v in d["violations"]))
    res["parity"] = len(d.get("schematic_parity", []))
    res["unconnected"] = len(d["unconnected_items"])
    res["examples"] = [[i["description"] for i in v["items"]] for v in d["violations"][:4]]
    res["pass"] = res["erc"] == 0 and res["parity"] == 0 and not res["drc"]
    return res


def main():
    src = pathlib.Path(sys.argv[1])
    out = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_name(src.name + "-out")
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(src.glob("*.json"))
    with concurrent.futures.ThreadPoolExecutor(max_workers=os.cpu_count()) as ex:
        results = list(ex.map(lambda f: check(f, out), files))
    bad = [r for r in results if not r.get("pass")]
    for r in results:
        flag = "PASS" if r.get("pass") else "FAIL"
        print(f"{flag} {r['layout']}: " + (r["fail"].splitlines()[-1] if "fail" in r else
              f"{r['keys']} keys {r['rows']}x{r['cols']}, glow {r['glow']}, ERC {r['erc']}, parity {r['parity']}, "
              f"DRC {r['drc'] or 0}"))
    (out / "results.json").write_text(json.dumps(results, indent=1))
    print(f"{len(results) - len(bad)} of {len(results)} boards pass")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
