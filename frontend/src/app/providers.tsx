"use client";

import { createContext, useContext, useState, useEffect, ReactNode } from "react";
import { EyeOff } from "lucide-react";
import { fetchAllSites, fetchSettings } from "@/lib/api";
import { isMaskEnabled, setMaskEnabled } from "@/lib/mask";
import { I18nProvider, useI18n } from "./i18n";
import AppShell from "./components/AppShell";
import { FeaturesProvider, useFeatures } from "./components/FeaturesContext";

interface TimezoneContextValue {
  timezone: string;
  setTimezone: (tz: string) => void;
}

const TimezoneContext = createContext<TimezoneContextValue>({
  timezone: "Asia/Tokyo",
  setTimezone: () => {},
});

export const useTimezone = () => useContext(TimezoneContext);

// ── デモ用マスク ───────────────────────────────────────────────────────────────
// 実際の置き換えは lib/mask.ts（api.ts が全応答を通す）。ここは「状態を全画面から
// 参照できるようにする」ことと「ON 中であることを常時見せる」ことだけを担う。

interface MaskContextValue {
  /** マスク表示中か。サーバ描画時と初回描画時は必ず false（ハイドレーションずれを避ける） */
  masked: boolean;
  /**
   * localStorage からマスク状態を読み終えたか。false の間は masked も false なので、
   * 実名が出うる表示（Floor Map の背景画像など）は ready になるまで出さない。
   */
  ready: boolean;
  toggle: () => void;
}

const MaskContext = createContext<MaskContextValue>({ masked: false, ready: false, toggle: () => {} });

export const useMask = () => useContext(MaskContext);

/**
 * 切り替えたらページを再読み込みする。取得済みのデータ（SWR のキャッシュや
 * コンポーネントの state）は変換前／変換後のどちらかで固まっているので、
 * 作り直さないと画面に実名が残る。
 */
function toggleMask(next: boolean): void {
  setMaskEnabled(next);
  window.location.reload();
}

function MaskBanner({ onDisable }: { onDisable: () => void }) {
  const { t } = useI18n();
  return (
    <div
      className="flex items-center justify-center gap-3 px-4 py-2 text-sm font-bold"
      style={{ backgroundColor: "#f59e0b", color: "#1f2937" }}
      role="status"
    >
      <EyeOff className="w-4 h-4 shrink-0" />
      <span>{t("mask.banner")}</span>
      <button
        onClick={onDisable}
        className="px-2 py-0.5 rounded border text-xs font-bold whitespace-nowrap"
        style={{ borderColor: "#1f2937", color: "#1f2937" }}
      >
        {t("mask.disable")}
      </button>
    </div>
  );
}

export function Providers({ children }: { children: ReactNode }) {
  const [timezone, setTimezone] = useState("Asia/Tokyo");
  const [masked, setMasked] = useState(false);
  const [maskReady, setMaskReady] = useState(false);

  useEffect(() => {
    fetchSettings()
      .then((s) => { if (s.timezone) setTimezone(s.timezone); })
      .catch(() => {});
  }, []);

  useEffect(() => {
    setMasked(isMaskEnabled());
    setMaskReady(true);
  }, []);

  useEffect(() => {
    if (!masked) return;
    // タブのタイトルにも出す（画面共有ではタブが見える）
    // クライアント側の画面遷移で Next.js が <title> を書き戻すので、変わるたびに付け直す
    const prefix = "【マスク中】";
    const apply = () => {
      if (!document.title.startsWith(prefix)) document.title = `${prefix}${document.title}`;
    };
    apply();
    const observer = new MutationObserver(apply);
    observer.observe(document.head, { subtree: true, childList: true, characterData: true });
    return () => {
      observer.disconnect();
      if (document.title.startsWith(prefix)) document.title = document.title.slice(prefix.length);
    };
  }, [masked]);

  return (
    <MaskContext.Provider value={{ masked, ready: maskReady, toggle: () => toggleMask(!masked) }}>
      <TimezoneContext.Provider value={{ timezone, setTimezone }}>
        <I18nProvider>
          {/* バナーは上部バーと一緒に固定する（本文・左ナビと重ならない） */}
          {/* 機能の有効・無効（51番）。左ナビ・各画面・設定がここから読む */}
          <FeaturesProvider>
            <MaskSitePrefetch masked={masked} />
            <AppShell banner={masked ? <MaskBanner onDisable={() => toggleMask(false)} /> : null}>
              {children}
            </AppShell>
          </FeaturesProvider>
        </I18nProvider>
      </TimezoneContext.Provider>
    </MaskContext.Provider>
  );
}

/**
 * マスク中は、サイト名を先に採番しておく。自由文（分析条件など）の置き換えは
 * 「すでに採番済みの実名」を手掛かりにするため、早めに一覧を通しておく。
 * 一覧は Mist から取るので、有効な機能が 1 つも無いときは呼ばない（51番: 無効の機能は Mist を呼ばない）。
 */
function MaskSitePrefetch({ masked }: { masked: boolean }) {
  const { loaded, enabled } = useFeatures();
  const anyEnabled = loaded && enabled.size > 0;
  useEffect(() => {
    if (masked && anyEnabled) fetchAllSites().catch(() => {});
  }, [masked, anyEnabled]);
  return null;
}
