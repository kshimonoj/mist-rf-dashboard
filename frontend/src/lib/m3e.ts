/**
 * M3E（@m3e/web）の登録。**ブラウザでだけ**、必要なコンポーネントとアイコンを読み込む。
 *
 * @m3e/web はモジュールの評価時に customElements.define するので、サーバ側で import すると
 * 落ちる（HTMLElement が無い）。サーバは未登録のタグをそのまま出力し、ブラウザで登録された
 * 時点で中身が描画される。登録は useEffect（= ハイドレーション後）から呼ぶので、
 * ハイドレーションのずれは増えない。
 *
 * アイコンは @m3e/icons の SVG を登録する（Material Symbols フォントを CDN から読まない）。
 */

let loading: Promise<unknown> | null = null;

export function registerM3e(): Promise<unknown> {
  if (typeof window === "undefined") return Promise.resolve();
  loading ??= Promise.all([
    import("@m3e/web/nav-rail"),
    import("@m3e/web/nav-bar"),
    import("@m3e/web/icon"),
    import("@m3e/web/icon-button"),
    import("@m3e/web/button"),
    import("@m3e/web/switch"),
    import("@m3e/web/segmented-button"),
    // ナビ・設定で使うアイコン（lib/nav.ts の icon と AppShell の操作）
    import("@m3e/icons/outlined/dashboard"),
    import("@m3e/icons/outlined/map"),
    import("@m3e/icons/outlined/search"),
    import("@m3e/icons/outlined/history"),
    import("@m3e/icons/outlined/wifi_off"),
    import("@m3e/icons/outlined/bar_chart"),
    import("@m3e/icons/outlined/cell_tower"),
    import("@m3e/icons/outlined/description"),
    import("@m3e/icons/outlined/menu"),
    import("@m3e/icons/outlined/menu_open"),
    import("@m3e/icons/outlined/close"),
    import("@m3e/icons/outlined/translate"),
    import("@m3e/icons/outlined/dark_mode"),
    import("@m3e/icons/outlined/light_mode"),
    import("@m3e/icons/outlined/visibility"),
    import("@m3e/icons/outlined/visibility_off"),
    import("@m3e/icons/outlined/refresh"),
    import("@m3e/icons/outlined/radar"),
    import("@m3e/icons/outlined/key"),
  ]).catch((e) => {
    // 読み込みに失敗しても画面は動く（未登録タグの中身＝ラベル文字がそのまま出る）
    loading = null;
    console.error("[m3e] register failed", e);
  });
  return loading;
}

/** React 18 のカスタム要素向け真偽属性（false で "false" を付けないため） */
export function flag(on: boolean | undefined): "" | undefined {
  return on ? "" : undefined;
}
