"use client";

/**
 * 機能ごとの有効・無効（51番）の状態と、共通の部品（スイッチ・無効の画面・全部無効の案内）。
 *
 * 状態はサーバの DB（GET /api/features）が正。どのブラウザから見ても同じになるよう、
 * 30 秒ごと・フォーカス時に取り直す。切り替えは PUT /api/features/{id}（書き込み操作）。
 */

import { createContext, ReactNode, useCallback, useContext, useMemo, useState } from "react";
import useSWR from "swr";
import { useI18n } from "@/app/i18n";
import { ApiError, FeatureId, FeaturesResponse, fetchFeatures, setFeatureEnabled } from "@/lib/api";
import {
  collectionKey, enabledSet, FeatureKey, scheduleText, sortCollections, toggleErrorKey,
} from "@/lib/features";
import { NAV_ITEMS } from "@/lib/nav";

interface FeaturesContextValue {
  data: FeaturesResponse | undefined;
  /** 一度でも読み込めたか（読み込み前は「無効」と決めつけない） */
  loaded: boolean;
  error: unknown;
  enabled: Set<FeatureKey>;
  isEnabled: (id: FeatureKey) => boolean;
  collectionActive: (id: string) => boolean;
  adminEnabled: boolean;
  /** 切り替える。失敗したら画面に出す文を投げる */
  toggle: (id: FeatureKey, on: boolean) => Promise<void>;
  /** 直前に有効にした機能（「無効だった期間のデータはありません」の案内用） */
  justEnabled: FeatureKey | null;
  clearJustEnabled: () => void;
}

const FeaturesContext = createContext<FeaturesContextValue>({
  data: undefined,
  loaded: false,
  error: undefined,
  enabled: new Set(),
  isEnabled: () => false,
  collectionActive: () => false,
  adminEnabled: false,
  toggle: async () => {},
  justEnabled: null,
  clearJustEnabled: () => {},
});

export const useFeatures = () => useContext(FeaturesContext);

export const FEATURES_SWR_KEY = "features";

export function FeaturesProvider({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const { data, error, mutate } = useSWR<FeaturesResponse>(FEATURES_SWR_KEY, fetchFeatures, {
    refreshInterval: 30000,
    revalidateOnFocus: true,
  });
  const [justEnabled, setJustEnabled] = useState<FeatureKey | null>(null);

  const enabled = useMemo(() => enabledSet(data?.features), [data]);

  const toggle = useCallback(async (id: FeatureKey, on: boolean) => {
    try {
      const res = await setFeatureEnabled(id as FeatureId, on);
      await mutate(res, { revalidate: false });
      if (on) setJustEnabled(id);
      else setJustEnabled((cur) => (cur === id ? null : cur));
    } catch (e) {
      const key = toggleErrorKey(e as ApiError);
      const msg = key ? t(key) : (e instanceof Error ? e.message : String(e));
      throw new Error(t("features.toggleFailed", { msg }));
    }
  }, [mutate, t]);

  const value = useMemo<FeaturesContextValue>(() => ({
    data,
    loaded: data !== undefined,
    error,
    enabled,
    isEnabled: (id) => enabled.has(id),
    collectionActive: (id) => Boolean(data?.collections?.[id]?.active),
    adminEnabled: Boolean(data?.admin?.enabled),
    toggle,
    justEnabled,
    clearJustEnabled: () => setJustEnabled(null),
  }), [data, error, enabled, toggle, justEnabled]);

  return <FeaturesContext.Provider value={value}>{children}</FeaturesContext.Provider>;
}

export function featureLabelKey(id: FeatureKey): string {
  return NAV_ITEMS.find((x) => x.id === id)?.labelKey ?? id;
}

// ── 部品 ─────────────────────────────────────────────────────────────────────

/** 有効・無効のスイッチ（role="switch" のボタン。m3e-switch は change を配線しづらいので使わない） */
export function FeatureSwitch({
  id, compact, onError,
}: {
  id: FeatureKey;
  /** ラベル（有効／無効）を出さない */
  compact?: boolean;
  onError?: (msg: string | null) => void;
}) {
  const { t } = useI18n();
  const { isEnabled, toggle, loaded } = useFeatures();
  const [busy, setBusy] = useState(false);
  const on = isEnabled(id);
  const name = t(featureLabelKey(id));

  const click = async () => {
    if (busy || !loaded) return;
    setBusy(true);
    onError?.(null);
    try {
      await toggle(id, !on);
    } catch (e) {
      onError?.(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={t("features.switchAria", { name })}
      title={t("features.switchAria", { name })}
      onClick={click}
      disabled={busy || !loaded}
      data-feature-switch={id}
      className="inline-flex items-center gap-2 text-xs font-mono disabled:opacity-60"
      style={{ color: on ? "var(--cyan)" : "var(--text-muted)" }}
    >
      <span
        aria-hidden="true"
        className="relative inline-block w-9 h-5 rounded-full border transition-colors"
        style={{
          backgroundColor: on ? "var(--cyan)" : "var(--bg-hover)",
          borderColor: on ? "var(--cyan)" : "var(--border-cyan)",
        }}
      >
        <span
          className="absolute top-0.5 w-3.5 h-3.5 rounded-full transition-all"
          style={{ left: on ? "1.1rem" : "0.15rem", backgroundColor: on ? "var(--bg-card)" : "var(--text-muted)" }}
        />
      </span>
      {!compact && <span>{busy ? t("features.working") : on ? t("features.enabled") : t("features.disabled")}</span>}
    </button>
  );
}

/** その機能が使う収集の説明（「有効にすると、AP の統計を 300 秒ごとに収集します」など） */
export function FeatureCollections({ id }: { id: FeatureKey }) {
  const { t } = useI18n();
  const { data } = useFeatures();
  const item = data?.features.find((f) => f.id === id);
  const cols = sortCollections(item?.collections ?? []);
  if (cols.length === 0) {
    return (
      <p className="text-xs" style={{ color: "var(--text-muted)" }}>
        {t(id === "report" ? "features.noCollectionReport" : "features.noCollection")}
      </p>
    );
  }
  return (
    <div className="text-xs" style={{ color: "var(--text-muted)" }}>
      <p>{t("features.collects")}</p>
      <ul className="list-disc ml-5">
        {cols.map((c) => {
          const s = scheduleText(data?.collections?.[c]?.schedule);
          return <li key={c}>{t(collectionKey(c), { every: t(s.key, s.params) })}</li>;
        })}
      </ul>
    </div>
  );
}

/** 「無効だった期間のデータはありません」の案内（有効にした直後に出す） */
export function NoPastDataNotice({ id }: { id: FeatureKey }) {
  const { t } = useI18n();
  const { justEnabled, clearJustEnabled } = useFeatures();
  if (justEnabled !== id) return null;
  return (
    <div
      role="status"
      className="mb-4 px-4 py-2 rounded border text-sm flex items-start gap-3"
      style={{ borderColor: "var(--border-cyan)", color: "var(--text-secondary)", backgroundColor: "var(--bg-card)" }}
      data-no-past-data={id}
    >
      <span className="flex-1">{t("features.noPastData", { name: t(featureLabelKey(id)) })}</span>
      <button type="button" className="text-xs underline" onClick={clearJustEnabled} style={{ color: "var(--cyan)" }}>
        {t("features.dismiss")}
      </button>
    </div>
  );
}

/** C-06: 無効の画面に URL で直接来たときの表示（その場で有効にできる） */
export function FeatureDisabledPanel({ id }: { id: FeatureKey }) {
  const { t } = useI18n();
  const { toggle, adminEnabled } = useFeatures();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const name = t(featureLabelKey(id));

  const enable = async () => {
    setBusy(true);
    setErr(null);
    try {
      await toggle(id, true);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="max-w-xl mx-auto mt-12 p-6 rounded-lg border" data-feature-disabled={id}
      style={{ borderColor: "var(--border-cyan)", backgroundColor: "var(--bg-card)" }}>
      <h1 className="text-lg font-bold mb-2" style={{ color: "var(--text-primary)" }}>{t("features.disabledTitle")}</h1>
      <p className="text-sm mb-4" style={{ color: "var(--text-secondary)" }}>{t("features.disabledBody", { name })}</p>
      <div className="mb-4"><FeatureCollections id={id} /></div>
      {adminEnabled && <p className="text-xs mb-3" style={{ color: "var(--text-muted)" }}>{t("features.adminHint")}</p>}
      <button
        type="button"
        onClick={enable}
        disabled={busy}
        className="px-4 py-2 rounded border text-sm font-bold disabled:opacity-60"
        style={{ borderColor: "var(--cyan)", color: "var(--cyan)" }}
        data-feature-enable={id}
      >
        {busy ? t("features.working") : t("features.enableButton")}
      </button>
      {err && <p role="alert" className="mt-3 text-sm" style={{ color: "var(--red)" }}>{err}</p>}
    </div>
  );
}

/** すべての機能が無効なときの案内（トップページ） */
export function AllDisabledPanel({ onOpenSettings }: { onOpenSettings: () => void }) {
  const { t } = useI18n();
  return (
    <div className="max-w-xl mx-auto mt-12 p-6 rounded-lg border" data-all-disabled=""
      style={{ borderColor: "var(--border-cyan)", backgroundColor: "var(--bg-card)" }}>
      <h1 className="text-lg font-bold mb-2" style={{ color: "var(--text-primary)" }}>{t("features.allDisabledTitle")}</h1>
      <p className="text-sm mb-4" style={{ color: "var(--text-secondary)" }}>{t("features.allDisabledBody")}</p>
      <button
        type="button"
        onClick={onOpenSettings}
        className="px-4 py-2 rounded border text-sm font-bold"
        style={{ borderColor: "var(--cyan)", color: "var(--cyan)" }}
      >
        {t("features.openSettings")}
      </button>
    </div>
  );
}

/** 設定画面の「機能」の一覧 */
export function FeaturesSection() {
  const { t } = useI18n();
  const { data, error, adminEnabled } = useFeatures();
  const [errs, setErrs] = useState<Record<string, string | null>>({});
  return (
    <div data-features-section="">
      <label className="block text-sm font-mono mb-1" style={{ color: "var(--text-secondary)" }}>
        {t("features.section")}
      </label>
      <p className="text-xs mb-2" style={{ color: "var(--text-muted)" }}>{t("features.sectionHelp")}</p>
      {adminEnabled && <p className="text-xs mb-2" style={{ color: "var(--text-muted)" }}>{t("features.adminHint")}</p>}
      {!data && error ? (
        <p className="text-xs" style={{ color: "var(--red)" }}>{t("features.loadFailed")}</p>
      ) : null}
      <ul className="space-y-2">
        {(data?.features ?? []).map((f) => {
          const id = f.id as FeatureKey;
          return (
            <li key={id} className="p-3 rounded border" style={{ borderColor: "var(--border-cyan)" }} data-feature-row={id}>
              <div className="flex items-center gap-3">
                <span className="flex-1 text-sm font-bold" style={{ color: "var(--text-primary)" }}>
                  {t(featureLabelKey(id))}
                </span>
                <FeatureSwitch id={id} onError={(m) => setErrs((p) => ({ ...p, [id]: m }))} />
              </div>
              <p className="text-xs mt-1 mb-1" style={{ color: "var(--text-secondary)" }}>{t(`features.desc.${id}`)}</p>
              <FeatureCollections id={id} />
              {errs[id] && <p role="alert" className="text-xs mt-1" style={{ color: "var(--red)" }}>{errs[id]}</p>}
              <NoPastDataNotice id={id} />
            </li>
          );
        })}
      </ul>
    </div>
  );
}
