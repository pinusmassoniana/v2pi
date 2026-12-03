import { RU } from "./ru";

export type Lang = "en" | "ru";
export const LANG_KEY = "v2pi-lang";
export const LANGS: { value: Lang; label: string }[] = [{ value: "en", label: "English" }, { value: "ru", label: "Русский" }];

// Same guard as the theme: touching blocked localStorage throws, and this runs before the app mounts.
function readLang(): Lang {
  try {
    return globalThis.localStorage?.getItem(LANG_KEY) === "ru" ? "ru" : "en";
  } catch {
    return "en";
  }
}

// ponytail: the language is fixed for the page's life — copy lives in module-level constants evaluated at import,
// so a switch stores the choice and reloads instead of threading a context through every screen.
let lang: Lang = readLang();

export function getLang(): Lang {
  return lang;
}

/** Store the choice and reload, so every constant is evaluated again in the new language. */
export function setLang(next: Lang, reload: () => void = () => globalThis.location.reload()): void {
  try {
    globalThis.localStorage?.setItem(LANG_KEY, next);
  } catch {
    // blocked storage: nothing to remember, so a reload would come back in the old language
    lang = next;
    return;
  }
  reload();
}

/** Test hook: switch without a reload. */
export function _setLangForTest(next: Lang): void {
  lang = next;
}

// Russian has three plural forms, English two: `{n|node|nodes}` / `{n|узел|узла|узлов}`.
function pluralIndex(n: number, forms: number): number {
  if (forms === 2) return n === 1 ? 0 : 1;
  const mod10 = n % 10, mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return 0;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 1;
  return 2;
}

/**
 * `t` for a word whose Russian depends on where it stands ("down" on the traffic chart is a direction, on a node
 * a state): looks up `context:English` first, then plain English. The English output is the same as `t`.
 */
export function tx(context: string, en: string, vars?: Record<string, string | number>): string {
  return lang === "ru" && RU[`${context}:${en}`] ? t(`${context}:${en}`, vars) : t(en, vars);
}

/**
 * The English text is the key: `t("Save")`, `t("{n} nodes", { n })`, `t("{n|node|nodes} online", { n })`.
 * Russian comes from the dictionary; a missing entry falls back to the English text, never to a blank.
 */
export function t(en: string, vars?: Record<string, string | number>): string {
  const template = (lang === "ru" && RU[en]) || en;
  if (!vars) return template;
  return template.replace(/\{(\w+)(\|[^}]*)?\}/g, (whole, name: string, forms?: string) => {
    if (!(name in vars)) return whole;
    const value = vars[name];
    if (!forms) return String(value);
    const options = forms.slice(1).split("|");
    return options[Math.min(pluralIndex(Math.abs(Number(value)), options.length), options.length - 1)] ?? "";
  });
}
