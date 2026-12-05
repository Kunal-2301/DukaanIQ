import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import en from "./en.json";
import hi from "./hi.json";

/* Every key the interface asks for exists in English, Hindi has every English key, and translations keep the same
   {placeholders}, so a missing or mistyped key never reaches a user as a raw key. */

type Dict = { [k: string]: string | Dict };
const flat = (o: Dict, p = ""): [string, string][] => Object.entries(o).flatMap(([k, v]) => (typeof v === "string" ? [[p + k, v] as [string, string]] : flat(v, `${p}${k}.`)));
const EN = new Map(flat(en as Dict));
const HI = new Map(flat(hi as Dict));
const vars = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

function sources(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
    const p = path.join(dir, d.name);
    if (d.isDirectory()) return sources(p);
    return /\.tsx?$/.test(d.name) && !d.name.endsWith(".test.ts") ? [p] : [];
  });
}

describe("dictionaries", () => {
  it("Hindi has every English key and no extra ones", () => {
    expect([...EN.keys()].filter((k) => !HI.has(k))).toEqual([]);
    expect([...HI.keys()].filter((k) => !EN.has(k))).toEqual([]);
  });

  it("translations keep the same placeholders", () => {
    const bad = [...EN].filter(([k, v]) => HI.has(k) && vars(v).join() !== vars(HI.get(k)!).join()).map(([k]) => k);
    expect(bad).toEqual([]);
  });

  it("no value is empty", () => {
    expect([...EN, ...HI].filter(([, v]) => !v.trim()).map(([k]) => k)).toEqual([]);
  });

  it("every literal key used in the interface exists", () => {
    const used = new Set<string>();
    const prefixes = new Set<string>();
    for (const f of sources(path.resolve(__dirname, ".."))) {
      const s = fs.readFileSync(f, "utf8");
      for (const m of s.matchAll(/\bt\(\s*"([a-zA-Z0-9_.]+)"/g)) used.add(m[1]);
      for (const m of s.matchAll(/key: "(nav(?:\.group)?\.[a-zA-Z.]+)"/g)) used.add(m[1]);
      for (const m of s.matchAll(/\bt\(\s*`([a-zA-Z0-9_.]+)\.\$\{/g)) prefixes.add(m[1]);
    }
    expect(used.size).toBeGreaterThan(500);
    expect([...used].filter((k) => !EN.has(k)).sort()).toEqual([]);
    // template keys like t(`admin.sections.${key}`): the prefix must at least exist as a group
    const groups = new Set([...EN.keys()].flatMap((k) => k.split(".").slice(0, -1).map((_, i, a) => a.slice(0, i + 1).join("."))));
    expect([...prefixes].filter((p) => !groups.has(p)).sort()).toEqual([]);
  });
});
