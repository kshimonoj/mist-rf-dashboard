"use client";

/**
 * サイト選択のプルダウン（Radio Stuck Check の単発キャプチャと再起動ループ検証で共用）。
 * 0 件のときは「取得に失敗した／読み込み中／本当に無い」のどれかを出す（46番: 空の枠だけにしない）。
 */

import Dropdown from "@/app/components/Dropdown";
import SiteListError from "@/app/components/SiteListError";
import { useI18n } from "@/app/i18n";
import type { SiteInfo } from "@/lib/api";

/** サイト一覧の状態（読み込み中・取得失敗・再読み込み）。取得できないときに空の枠だけを出さないため */
export interface SiteListState {
  loading: boolean;
  error: unknown;
  retry: () => void;
}

export default function SiteDropdown({
  sites, value, onChange, state,
}: { sites: SiteInfo[]; value: string; onChange: (id: string) => void; state: SiteListState }) {
  const { t } = useI18n();
  const current = sites.find((s) => s.id === value);
  return (
    <Dropdown label={current ? current.name : t("pcap.selectSite")} align="left">
      {(close) => (
        <div className="py-1 max-h-80 overflow-y-auto min-w-[16rem]">
          {sites.length === 0 && (
            <div className="px-3 py-2 text-xs" style={{ color: "var(--text-muted)" }}>
              {state.error ? (
                <SiteListError error={state.error} alert={false} onRetry={() => { state.retry(); close(); }} />
              ) : state.loading ? t("common.loading") : t("sites.empty")}
            </div>
          )}
          {sites.map((s) => (
            <button
              key={s.id}
              onClick={() => { onChange(s.id); close(); }}
              className="w-full text-left px-3 py-1.5 text-xs hover:opacity-80"
              style={{
                color: "var(--text-primary)",
                backgroundColor: s.id === value ? "rgba(0,212,255,0.08)" : undefined,
              }}
            >
              {s.name} <span style={{ color: "var(--text-muted)" }}>({t("pcap.apCount", { n: s.ap_count })})</span>
            </button>
          ))}
        </div>
      )}
    </Dropdown>
  );
}
