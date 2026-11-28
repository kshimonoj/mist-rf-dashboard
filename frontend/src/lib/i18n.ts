/**
 * 画面の固定文言の翻訳（ja / en）。ライブラリは使わず、辞書の引き当てだけを行う。
 *
 * - 辞書は `src/lib/i18n/ja.ts` / `en.ts`（キーは意味ベース。日本語文言をキーにしない）
 * - 既定とフォールバックは ja。en に無いキーは ja を、ja にも無いキーはキー自体を返す
 * - `{name}` 形式のプレースホルダを vars で置き換える
 *
 * サーバーが生成するテキスト（warnings、condition_text、レポート本文、enum 値）は
 * 翻訳しない。lib/mask.ts のスクラブや pseudonymizer が日本語の文言に依存しているため。
 *
 * このファイルは他のモジュールを import しない（`node --test` から直接読むため）。
 */

export type Lang = "ja" | "en";

export const LANGS: readonly Lang[] = ["ja", "en"];
export const DEFAULT_LANG: Lang = "ja";
export const LANG_STORAGE_KEY = "lang";

export type Dict = Readonly<Record<string, string>>;
export type TranslateVars = Readonly<Record<string, string | number>>;

export function normalizeLang(value: unknown): Lang {
  return value === "en" ? "en" : DEFAULT_LANG;
}

function interpolate(text: string, vars?: TranslateVars): string {
  if (!vars) return text;
  return text.replace(/\{(\w+)\}/g, (m, name: string) =>
    Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : m,
  );
}

/** lang の辞書 → ja の辞書 → キー自体、の順に引く */
export function translate(
  dicts: Readonly<Record<Lang, Dict>>,
  lang: Lang,
  key: string,
  vars?: TranslateVars,
): string {
  const own = dicts[lang]?.[key];
  if (own !== undefined) return interpolate(own, vars);
  const fallback = dicts[DEFAULT_LANG]?.[key];
  if (fallback !== undefined) return interpolate(fallback, vars);
  return key;
}

/** localStorage から読む。使えない環境（プライベートモード等）では既定値 */
export function loadLang(): Lang {
  try {
    return normalizeLang(window.localStorage.getItem(LANG_STORAGE_KEY));
  } catch {
    return DEFAULT_LANG;
  }
}

export function saveLang(lang: Lang): void {
  try {
    window.localStorage.setItem(LANG_STORAGE_KEY, lang);
  } catch {
    // 保存できなくても切替自体は効かせる
  }
}
