/**
 * 左サイドナビのデスティネーション定義（純データ）。
 *
 * 9 個（> 7）あるので、既定は展開型のレール（ラベル付き）。Site Overview と Floor Map は
 * どちらもトップページ（"/"）の中の表示切替で、Floor Map だけ `?tab=floormap` を付ける。
 *
 * マスク ON 中に選べない項目（`maskBlocked`）:
 * - Floor Map: 背景画像に部屋名・棟名が焼き込まれていて匿名化できない
 * - Report: レポートはサーバ側で実データから組み立てるため、画面のマスクが効かない
 *
 * このファイルは他のモジュールを import しない（`node --test` から直接読むため）。
 */

export type NavId =
  | "overview"
  | "floormap"
  | "insights"
  | "history"
  | "hangap"
  | "floorpeak"
  | "rrm"
  | "radiocheck"
  | "report";

export interface NavItem {
  id: NavId;
  href: string;
  /** i18n キー（表示ラベル） */
  labelKey: string;
  /** @m3e/icons（outlined）のアイコン名 */
  icon: string;
  /** マスク ON 中は選択不可にする */
  maskBlocked: boolean;
  /** maskBlocked のときに出す理由（i18n キー） */
  blockedReasonKey?: string;
}

export const NAV_ITEMS: readonly NavItem[] = [
  { id: "overview", href: "/", labelKey: "nav.overview", icon: "dashboard", maskBlocked: false },
  {
    id: "floormap", href: "/?tab=floormap", labelKey: "nav.floormap", icon: "map",
    maskBlocked: true, blockedReasonKey: "mask.floorMapBlocked",
  },
  { id: "insights", href: "/insights", labelKey: "nav.insights", icon: "search", maskBlocked: false },
  { id: "history", href: "/history", labelKey: "nav.history", icon: "history", maskBlocked: false },
  { id: "hangap", href: "/hangap", labelKey: "nav.hangap", icon: "wifi_off", maskBlocked: false },
  { id: "floorpeak", href: "/floorpeak", labelKey: "nav.floorpeak", icon: "bar_chart", maskBlocked: false },
  { id: "rrm", href: "/rrm", labelKey: "nav.rrm", icon: "cell_tower", maskBlocked: false },
  // Radio Stuck Check（旧 Packet Capture。/pcap は next.config.mjs で /radio-check へ転送する）。
  // マスク ON でも選べる（AP 名・MAC・サイト名は仮名で表示し、pcapng のダウンロードだけ無効にする）
  { id: "radiocheck", href: "/radio-check", labelKey: "nav.radioCheck", icon: "radar", maskBlocked: false },
  {
    id: "report", href: "/report", labelKey: "nav.report", icon: "description",
    maskBlocked: true, blockedReasonKey: "mask.reportBlocked",
  },
];

/** マスク状態を加味して選択可能か */
export function isNavItemEnabled(item: NavItem, masked: boolean): boolean {
  return !(masked && item.maskBlocked);
}

export type HomeTab = "overview" | "floormap";

/**
 * トップページの `?tab=` から表示するタブを決める。左ナビの無効判定（isNavItemEnabled）と
 * 同じ判定を使うので、マスク ON 中は直接 URL（`/?tab=floormap`）でも Floor Map にならない。
 */
export function resolveHomeTab(tabParam: string | null, masked: boolean): HomeTab {
  if (tabParam !== "floormap") return "overview";
  const floormap = NAV_ITEMS.find((x) => x.id === "floormap");
  return floormap && isNavItemEnabled(floormap, masked) ? "floormap" : "overview";
}

/**
 * 現在地のデスティネーション。トップページでは homeTab で決まり、
 * サイト詳細・スナップショット配下は Site Overview の下位として扱う。
 */
export function activeNavId(pathname: string, homeTab: HomeTab): NavId | null {
  if (pathname === "/") return homeTab;
  if (pathname.startsWith("/sites/") || pathname.startsWith("/snapshot/")) return "overview";
  const hit = NAV_ITEMS.find((x) => x.href !== "/" && !x.href.startsWith("/?") &&
    (pathname === x.href || pathname.startsWith(`${x.href}/`)));
  return hit ? hit.id : null;
}

/** 折りたたみ状態の保存キー（localStorage） */
export const NAV_COLLAPSED_KEY = "nav-collapsed";
