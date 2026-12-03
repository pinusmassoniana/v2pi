import { afterEach, describe, expect, it, vi } from "vitest";
import { LANG_KEY, _setLangForTest, getLang, setLang, t } from ".";
import { RU } from "./ru";
import { common } from "./ru/common";
import { gateway } from "./ru/gateway";
import { home } from "./ru/home";
import { nodes } from "./ru/nodes";
import { shell } from "./ru/shell";
import { system } from "./ru/system";
import { tunnel } from "./ru/tunnel";

afterEach(() => {
  _setLangForTest("en");
  localStorage.clear();
});

describe("t", () => {
  it("English is the key and the default", () => {
    expect(getLang()).toBe("en");
    expect(t("Save")).toBe("Save");
    expect(t("{n} {n|node|nodes}", { n: 1 })).toBe("1 node");
    expect(t("{n} {n|node|nodes}", { n: 5 })).toBe("5 nodes");
  });

  it("Russian from the dictionary, three plural forms, English when an entry is missing", () => {
    _setLangForTest("ru");
    RU["{n} {n|node|nodes}"] = "{n} {n|узел|узла|узлов}";
    expect([1, 3, 5, 11, 21, 22, 112].map((n) => t("{n} {n|node|nodes}", { n }))).toEqual(
      ["1 узел", "3 узла", "5 узлов", "11 узлов", "21 узел", "22 узла", "112 узлов"],
    );
    expect(t("no such entry {x}", { x: "a" })).toBe("no such entry a");
    delete RU["{n} {n|node|nodes}"];
  });

  it("a switch stores the choice and reloads", () => {
    const reload = vi.fn();
    setLang("ru", reload);
    expect(localStorage.getItem(LANG_KEY)).toBe("ru");
    expect(reload).toHaveBeenCalledOnce();
  });

  it("every entry keeps the English placeholders, so no value is dropped or left raw", () => {
    const names = (s: string) => [...new Set([...s.matchAll(/\{(\w+)/g)].map((m) => m[1]))].sort();
    const broken = Object.entries(RU).filter(([en, ru]) => names(en).join() !== names(ru).join()).map(([en]) => en);
    expect(broken).toEqual([]);
  });
});

// Every literal passed to t()/tx() has a Russian entry: a missing one silently shows English in the Russian UI.
const SOURCES = import.meta.glob(["../**/*.{ts,tsx}", "!../**/*.test.{ts,tsx}", "!../i18n/**"], { query: "?raw", import: "default", eager: true }) as Record<string, string>;
const LITERAL = String.raw`("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\x60(?:[^\x60$\\]|\\.)*\x60)`;
const CALL = new RegExp(String.raw`\bt\(\s*(${LITERAL}(?:\s*\+\s*${LITERAL})*)\s*[,)]`, "g");
const CONTEXT_CALL = new RegExp(String.raw`\btx\(\s*${LITERAL}\s*,\s*${LITERAL}`, "g");
const unquote = (expr: string) => [...expr.matchAll(new RegExp(LITERAL, "g"))].map((m) => JSON.parse(`"${m[1]!.slice(1, -1).replace(/\\'/g, "'").replace(/"/g, '\\"').replace(/\\\\"/g, '\\"')}"`)).join("");

describe("dictionary coverage", () => {
  it("every t() key in the app has a Russian entry", () => {
    expect(Object.keys(SOURCES).length).toBeGreaterThan(100);
    const missing: string[] = [];
    for (const [file, source] of Object.entries(SOURCES)) {
      for (const m of source.matchAll(CALL)) if (!(unquote(m[1]!) in RU)) missing.push(`${file}: ${unquote(m[1]!)}`);
      for (const m of source.matchAll(CONTEXT_CALL)) if (!(unquote(m[2]!) in RU)) missing.push(`${file}: ${unquote(m[2]!)}`);
    }
    expect(missing).toEqual([]);
  });
});

it("a key shared by two areas reads the same in both: the merge would otherwise pick one silently", () => {
  const seen = new Map<string, Set<string>>();
  for (const area of [common, shell, home, nodes, tunnel, gateway, system]) {
    for (const [en, ru] of Object.entries(area)) seen.set(en, (seen.get(en) ?? new Set()).add(ru));
  }
  expect([...seen].filter(([, ru]) => ru.size > 1).map(([en, ru]) => `${en}: ${[...ru].join(" | ")}`)).toEqual([]);
});
