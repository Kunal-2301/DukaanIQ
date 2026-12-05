"use client";

/* UI text comes only from the dictionaries in src/i18n. Keys are dotted paths; "{name}" placeholders are filled from
   the values passed to t(). A key missing from Hindi falls back to English (the i18n test fails if that happens). */

import { createContext, useCallback, useContext, useEffect, useMemo, useSyncExternalStore, type ReactNode } from "react";
import en from "@/i18n/en.json";
import hi from "@/i18n/hi.json";

export type Lang = "en" | "hi";
type Dict = { [k: string]: string | Dict };
export const DICTS: Record<Lang, Dict> = { en, hi };
export const LANGS: { code: Lang; label: string }[] = [
  { code: "en", label: "English" },
  { code: "hi", label: "हिन्दी" },
];
const LANG_KEY = "diq.lang";

export function lookup(dict: Dict, key: string): string | undefined {
  let cur: string | Dict | undefined = dict;
  for (const part of key.split(".")) {
    if (cur === undefined || typeof cur === "string") return undefined;
    cur = cur[part];
  }
  return typeof cur === "string" ? cur : undefined;
}

export function format(template: string, vars?: Record<string, string | number>): string {
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (m, k: string) => (k in vars ? String(vars[k]) : m));
}

export function translate(lang: Lang, key: string, vars?: Record<string, string | number>): string {
  const s = lookup(DICTS[lang], key) ?? lookup(DICTS.en, key);
  return s === undefined ? key : format(s, vars);
}

export type T = (key: string, vars?: Record<string, string | number>) => string;

const Ctx = createContext<{ lang: Lang; setLang: (l: Lang) => void; t: T }>({
  lang: "en",
  setLang: () => {},
  t: (k, v) => translate("en", k, v),
});

function savedLang(): Lang {
  const saved = window.localStorage.getItem(LANG_KEY);
  return saved === "hi" || saved === "en" ? saved : "en";
}

const langListeners = new Set<() => void>();
function subscribeLang(cb: () => void): () => void {
  langListeners.add(cb);
  window.addEventListener("storage", cb); // another tab changed it
  return () => {
    langListeners.delete(cb);
    window.removeEventListener("storage", cb);
  };
}

export function I18nProvider({ children }: { children: ReactNode }) {
  // English while rendering on the server and hydrating, then the saved choice, so both renders agree
  const lang = useSyncExternalStore(subscribeLang, savedLang, () => "en" as Lang);
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);
  const setLang = useCallback((l: Lang) => {
    window.localStorage.setItem(LANG_KEY, l);
    langListeners.forEach((f) => f());
  }, []);
  const t = useCallback<T>((key, vars) => translate(lang, key, vars), [lang]);
  const value = useMemo(() => ({ lang, setLang, t }), [lang, setLang, t]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useI18n = () => useContext(Ctx);
export const useT = () => useContext(Ctx).t;

/** Label for an open-ended value from the server (a model or event name): the dictionary entry when there is one,
    otherwise the value itself made readable, so a new server value never shows as a raw key. */
export function labelFor(t: T, prefix: string, value: string): string {
  const key = `${prefix}.${value}`;
  const s = t(key);
  return s === key ? value.replace(/_/g, " ") : s;
}
