/**
 * サイト一覧（/api/sites、/api/sites/all、/api/floor-map/sites）の取得失敗を画面の文にする。
 *
 * バックエンドは Mist の失敗を「0 件」の成功として返さず、503（呼び出し回数の上限）や 502 を返す（46 番）。
 * detail.code（mist_rate_limited / mist_auth / mist_unavailable）から i18n キーを選ぶ。
 *
 * このファイルは他のモジュールを import しない（`node --test` から直接読むため）。
 */

export const SITE_LIST_ERROR_KEYS = {
  mist_rate_limited: "sites.err.rateLimited",
  mist_auth: "sites.err.auth",
  mist_unavailable: "sites.err.unavailable",
} as const;

export const SITE_LIST_GENERIC_ERROR_KEY = "sites.err.generic";

/** 取得失敗の i18n キー。エラーでなければ null */
export function siteListErrorKey(err: unknown): string | null {
  if (!err) return null;
  const e = err as { code?: unknown; status?: unknown };
  const code = typeof e.code === "string" ? e.code : null;
  if (code && code in SITE_LIST_ERROR_KEYS) return SITE_LIST_ERROR_KEYS[code as keyof typeof SITE_LIST_ERROR_KEYS];
  if (e.status === 503) return SITE_LIST_ERROR_KEYS.mist_rate_limited;
  if (e.status === 502) return SITE_LIST_ERROR_KEYS.mist_unavailable;
  // ダッシュボード自身に届かない、または Mist 以外の理由で失敗した（Mist のせいと書かない）
  return SITE_LIST_GENERIC_ERROR_KEY;
}
