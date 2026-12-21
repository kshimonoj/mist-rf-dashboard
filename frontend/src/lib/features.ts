/**
 * 機能ごとの有効・無効（51番）の画面側の判定（純データ・純関数）。
 *
 * 依存の定義（機能 → 使う収集、API の分類）はバックエンドの features.py が唯一の出所。
 * 画面は GET /api/features の結果（features[].enabled / collections / schedule）だけを見て決める。
 *
 * このファイルは他のモジュールを import しない（`node --test` から直接読むため）。
 */

export type FeatureKey =
  | "overview" | "floormap" | "insights" | "history" | "hangap" | "floorpeak" | "rrm" | "radiocheck" | "report";

/** 左ナビの順（lib/nav.ts の NAV_ITEMS と同じ） */
export const FEATURE_KEYS: readonly FeatureKey[] = [
  "overview", "floormap", "insights", "history", "hangap", "floorpeak", "rrm", "radiocheck", "report",
];

/** 機能の画面のパス（左ナビの href。トップページの Floor Map は ?tab=floormap） */
const FEATURE_PATHS: Record<Exclude<FeatureKey, "overview" | "floormap">, string> = {
  insights: "/insights",
  history: "/history",
  hangap: "/hangap",
  floorpeak: "/floorpeak",
  rrm: "/rrm",
  radiocheck: "/radio-check",
  report: "/report",
};

/**
 * 今のページがどの機能のものか。機能に属さないページ（無いはずだが将来の設定画面など）は null。
 * サイト詳細・スナップショット・タグは Site Overview の下位として扱う。
 */
export function featureForPath(pathname: string, homeTab: "overview" | "floormap"): FeatureKey | null {
  if (pathname === "/") return homeTab;
  if (pathname.startsWith("/sites/") || pathname.startsWith("/snapshot/") || pathname === "/tags") return "overview";
  for (const [k, href] of Object.entries(FEATURE_PATHS)) {
    if (pathname === href || pathname.startsWith(`${href}/`)) return k as FeatureKey;
  }
  if (pathname === "/pcap") return "radiocheck";
  return null;
}

export function enabledSet(features: readonly { id: string; enabled: boolean }[] | undefined): Set<FeatureKey> {
  const out = new Set<FeatureKey>();
  for (const f of features ?? []) if (f.enabled) out.add(f.id as FeatureKey);
  return out;
}

/** 左ナビに出す ID（有効な機能だけ。順序は NAV の順） */
export function visibleFeatureIds<T extends { id: string }>(items: readonly T[], enabled: Set<FeatureKey>): T[] {
  return items.filter((x) => enabled.has(x.id as FeatureKey));
}

/**
 * トップページ（"/"。?tab なし）で Site Overview が無効なときの移動先。
 * ほかに有効な機能があれば最初のものの href、無ければ null（全部無効の案内を出す）。
 */
export function homeFallback<T extends { id: string; href: string }>(
  items: readonly T[], enabled: Set<FeatureKey>,
): string | null {
  const first = items.find((x) => x.id !== "overview" && enabled.has(x.id as FeatureKey));
  return first ? first.href : null;
}

export interface Schedule {
  kind: "interval" | "hourly" | "daily";
  seconds?: number;
  minutes?: number;
  time?: string;
}

/** 収集の間隔を i18n のキーと引数にする */
export function scheduleText(s: Schedule | null | undefined): { key: string; params: Record<string, string | number> } {
  if (!s) return { key: "features.every.hourly", params: {} };
  if (s.kind === "interval" && typeof s.seconds === "number") return { key: "features.every.seconds", params: { n: s.seconds } };
  if (s.kind === "interval" && typeof s.minutes === "number") return { key: "features.every.minutes", params: { n: s.minutes } };
  if (s.kind === "daily") return { key: "features.every.daily", params: { time: s.time ?? "" } };
  return { key: "features.every.hourly", params: {} };
}

/** 収集の説明の i18n キー */
export function collectionKey(id: string): string {
  return `features.col.${id}`;
}

/** 収集の一覧を出す順（バックエンドの COLLECTIONS の順） */
export const COLLECTION_ORDER: readonly string[] = [
  "ap_stats", "client_stats", "ap_metrics_log", "client_log", "floormap_log", "sle_log", "ap_events",
  "rf_neighbors", "insights_analysis",
];

export function sortCollections(ids: readonly string[]): string[] {
  return [...ids].sort((a, b) => COLLECTION_ORDER.indexOf(a) - COLLECTION_ORDER.indexOf(b));
}

/** 切り替えの失敗を i18n キーにする（null なら応答の文をそのまま出す） */
export function toggleErrorKey(err: { status?: number; code?: string } | null | undefined): string | null {
  if (!err) return null;
  if (err.code && err.code.startsWith("busy.")) return `features.busy.${err.code.slice(5)}`;
  if (err.status === 401) return "settingsKey.err401";
  if (err.status === 403) return "settingsKey.err403";
  return null;
}
