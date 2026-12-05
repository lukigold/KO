// SPDX-License-Identifier: GPL-3.0-or-later
// Exports one KO layout file per builder setting the switch-board generator accepts (GEN-011, D-66):
//   node generator/configurator/export_matrix.js <out-dir>
// Every size x standard x style, Choc v1 / Choc v1 + v2 / MX hot-swap (D-68), per-key light on/off, underglow on/off, and extra
// key rows/columns at their limits. generator/check_matrix.py then generates and checks a board for each file.
// The page's own script runs in Node against a do-nothing DOM (no browser needed): only its layout functions
// (window.__ko) are used, so what it would draw does not matter.
const fs = require("fs");
const path = require("path");
const vm = require("vm");

function dummy() {                       // any property, call or construction gives another dummy
  const f = function () { return dummy(); };
  return new Proxy(f, {
    get(t, k) {
      if (k === Symbol.toPrimitive) return () => "";
      if (k === Symbol.iterator) return function* () {};
      if (k === "length") return 0;
      if (k === "then") return undefined;
      return dummy();
    },
    set() { return true; },
    apply() { return dummy(); },
    construct() { return dummy(); },
  });
}

const out = process.argv[2];
if (!out) { console.error("usage: export_matrix.js <out-dir>"); process.exit(2); }
fs.mkdirSync(out, { recursive: true });
const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
const code = html.split("<script>")[1].split("</script>")[0];
const store = {};
const ctx = {
  document: dummy(), navigator: dummy(), location: dummy(), console,
  localStorage: { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } },
  structuredClone, setTimeout: () => 0, clearTimeout: () => {}, requestAnimationFrame: () => 0,
  addEventListener: () => {}, matchMedia: () => ({ matches: false, addEventListener() {} }),
  getComputedStyle: () => dummy(), Blob: function () {}, URL: { createObjectURL: () => "" }, fetch: async () => dummy(),
};
ctx.window = ctx;
ctx.self = ctx;
vm.createContext(ctx);
vm.runInContext(code, ctx, { filename: "index.html" });
const ko = ctx.__ko;

const extras = {
  none: { top: [], left: [], right: [] },
  max: { top: [{ keys: Array.from({ length: 12 }, () => ({ fn: "play_pause" })) }, { keys: Array.from({ length: 6 }, () => ({ fn: "mute" })) }],
         left: [{ keys: Array.from({ length: 5 }, () => ({ fn: "stealth" })) }, { keys: Array.from({ length: 3 }, () => ({ fn: "mute" })) }],
         right: [{ keys: Array.from({ length: 4 }, () => ({ fn: "mute" })) }] },
};
let n = 0;
for (const style of ["staggered", "grid"]) for (const sz of ko.SIZES) for (const st of ko.STANDARDS) {
  // lighting and switch variants rotate through the files, so each combination occurs without 4x the files
  const v = n++ % 4;
  const s = structuredClone(ko.state);
  Object.assign(s, { size: sz.id, standard: st.id, style, mount: "hotswap",
    types: [["choc_v1"], ["choc_v1", "choc_v2"], ["mx"]][n % 3], rgb: v !== 3, underglow: v >= 2,
    name: `KO ${style} ${sz.id} ${st.id}`, nameAuto: false,
    extra: structuredClone(n % 5 === 0 ? extras.max : extras.none) });
  ko.applyState(s);
  const file = ko.exportKO();
  fs.writeFileSync(path.join(out, `${style}-${sz.id}-${st.id}.json`), JSON.stringify(file, null, 1));
}
console.log(`${n} layout files written to ${out}`);
