"""Put back the TrueType text render caches of a reference board into a board saved on a machine without the
owner's font (KiCad then caches the substitute font's glyphs). Caches are matched by the uuid of the text item
they belong to; texts that are new keep their cache. Usage: keep_render_cache.py <reference.kicad_pcb> <board.kicad_pcb>"""
import re
import sys


def blocks(s):
    """(start, end, uuid of the enclosing item) of every (render_cache ...) block."""
    out = []
    for m in re.finditer(r"\(render_cache ", s):
        depth, k = 0, m.start()
        while True:
            c = s[k]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        u = re.findall(r'\(uuid "([^"]+)"\)', s[max(0, m.start() - 4000):m.start()])
        out.append((m.start(), k + 1, u[-1] if u else None))
    return out


ref, pcb = sys.argv[1], sys.argv[2]
r, s = open(ref).read(), open(pcb).read()
old = {u: r[a:b] for a, b, u in blocks(r) if u}
n, parts, pos = 0, [], 0
for a, b, u in blocks(s):
    if u in old:
        parts += [s[pos:a], old[u]]
        pos = b
        n += 1
parts.append(s[pos:])
open(pcb, "w").write("".join(parts))
print(f"{n} render caches restored")
