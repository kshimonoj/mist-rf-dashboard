"use client";

import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import {
  DEFAULT_LANG, Lang, TranslateVars, loadLang, saveLang, translate,
} from "@/lib/i18n";
import { ja } from "@/lib/i18n/ja";
import { en } from "@/lib/i18n/en";

const DICTS = { ja, en } as const;

interface I18nContextValue {
  lang: Lang;
  setLang: (lang: Lang) => void;
  t: (key: string, vars?: TranslateVars) => string;
}

const I18nContext = createContext<I18nContextValue>({
  lang: DEFAULT_LANG,
  setLang: () => {},
  t: (key, vars) => translate(DICTS, DEFAULT_LANG, key, vars),
});

export const useI18n = () => useContext(I18nContext);

/**
 * 言語の切替。**ページは再読み込みしない**（state を変えるだけ）。
 * サーバ描画と初回描画は必ず ja（ハイドレーションずれを避ける）。保存済みの言語は
 * マウント後に反映する。`<html lang>` もここで合わせる。
 */
export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(DEFAULT_LANG);

  useEffect(() => {
    setLangState(loadLang());
  }, []);

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  const setLang = useCallback((next: Lang) => {
    saveLang(next);
    setLangState(next);
  }, []);

  const value = useMemo<I18nContextValue>(
    () => ({ lang, setLang, t: (key, vars) => translate(DICTS, lang, key, vars) }),
    [lang, setLang],
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}
