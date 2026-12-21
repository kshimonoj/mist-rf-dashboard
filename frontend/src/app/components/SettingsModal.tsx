"use client";

import { X, Settings, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import useSWR, { mutate as globalMutate } from "swr";
import { fetchSettings, fetchAllSites, updateSettings, pollNow } from "@/lib/api";
import { useTimezone } from "@/app/providers";
import { useI18n } from "@/app/i18n";
import EnvironmentsSection from "./EnvironmentsSection";
import { FeaturesSection, useFeatures } from "./FeaturesContext";
import ModalShell from "./ModalShell";
import SiteListError from "./SiteListError";

interface SettingsButtonProps {
  /** ドロップダウンのメニュー項目として表示する(ボタン枠なしの全幅・左寄せ) */
  asMenuItem?: boolean;
  /**
   * 開く処理を親に任せる。ドロップダウンの中に置くときに使う（メニューを閉じるとこのボタンごと消えるため、
   * モーダルの開閉状態は親が持つ）。省略時はこのボタン自身が開閉を持つ
   */
  onOpen?: () => void;
}

export default function SettingsButton({ asMenuItem, onOpen }: SettingsButtonProps = {}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        onClick={() => (onOpen ? onOpen() : setOpen(true))}
        role={asMenuItem ? "menuitem" : undefined}
        className={
          asMenuItem
            ? "w-full flex items-center gap-2 px-3 py-2 text-sm text-left transition-colors"
            : "flex items-center gap-2 px-3 py-2 border rounded-lg text-sm transition-all"
        }
        style={asMenuItem ? { color: "var(--cyan)" } : { borderColor: "var(--border-cyan)", color: "var(--cyan)" }}
        onMouseEnter={asMenuItem ? (e) => (e.currentTarget.style.backgroundColor = "var(--bg-hover)") : undefined}
        onMouseLeave={asMenuItem ? (e) => (e.currentTarget.style.backgroundColor = "") : undefined}
      >
        <Settings className="w-4 h-4" />
        Settings
      </button>
      {open && <SettingsModal onClose={() => setOpen(false)} />}
    </>
  );
}

export function SettingsModal({ onClose }: { onClose: () => void }) {
  const { setTimezone: setGlobalTimezone } = useTimezone();
  const { t } = useI18n();
  const { data, mutate } = useSWR("settings", fetchSettings);
  const { collectionActive, data: featuresData } = useFeatures();
  const { data: allSites, error: allSitesError, mutate: mutateAllSites } = useSWR("all-sites", fetchAllSites);

  const [pollInterval, setPollInterval] = useState<number | "">(data?.polling_interval_seconds ?? "");
  const [logInterval, setLogInterval] = useState<number | "">(data?.log_interval_minutes ?? "");
  const [retentionDays, setRetentionDays] = useState<number | "">(data?.log_retention_days ?? "");
  const [clientPollMinutes, setClientPollMinutes] = useState<number | "">(
    data ? Math.round(data.client_polling_interval_seconds / 60) : ""
  );
  const [timezone, setTimezone] = useState<string>(data?.timezone ?? "");
  const [longHistory, setLongHistory] = useState<boolean | null>(data?.long_history_enabled ?? null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [siteSearch, setSiteSearch] = useState("");
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<{ msg: string; ok: boolean } | null>(null);
  const sitesInitialized = useRef(false);

  useEffect(() => {
    if (data) {
      if (pollInterval === "") setPollInterval(data.polling_interval_seconds);
      if (logInterval === "") setLogInterval(data.log_interval_minutes);
      if (retentionDays === "") setRetentionDays(data.log_retention_days);
      if (clientPollMinutes === "") setClientPollMinutes(Math.round(data.client_polling_interval_seconds / 60));
      if (timezone === "") setTimezone(data.timezone ?? "Asia/Tokyo");
      if (longHistory === null) setLongHistory(data.long_history_enabled);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  // Initialize selectedIds from settings once allSites is loaded
  useEffect(() => {
    if (data && allSites && !sitesInitialized.current) {
      sitesInitialized.current = true;
      if (data.monitored_site_ids.length === 0) {
        setSelectedIds(new Set(allSites.map((s) => s.id)));
      } else {
        setSelectedIds(new Set(data.monitored_site_ids));
      }
    }
  }, [data, allSites]);

  const pollValid = pollInterval !== "" && Number(pollInterval) >= 30 && Number(pollInterval) <= 3600;
  const logValid = logInterval !== "" && Number(logInterval) >= 1 && Number(logInterval) <= 1440;
  const retentionValid = retentionDays !== "" && Number(retentionDays) >= 1 && Number(retentionDays) <= 365;
  const clientPollValid = clientPollMinutes !== "" && Number(clientPollMinutes) >= 5;
  const tzValid = timezone.trim().length > 0;
  const canApply = pollValid && logValid && retentionValid && clientPollValid && tzValid;

  const filteredSites = allSites?.filter((s) => {
    const q = siteSearch.toLowerCase();
    return s.name.toLowerCase().includes(q) || s.id.toLowerCase().includes(q);
  }) ?? [];

  const allSelected = !!allSites && selectedIds.size === allSites.length;
  const noneSelected = selectedIds.size === 0;

  const toggleSite = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectAll = () => setSelectedIds(new Set(allSites?.map((s) => s.id) ?? []));
  const deselectAll = () => setSelectedIds(new Set());

  const toggleLongHistory = () => {
    const next = !(longHistory ?? false);
    if (next && !window.confirm(t("settings.longHistoryConfirm"))) return;
    setLongHistory(next);
  };

  const handleApply = async () => {
    if (!canApply) return;
    const clientPollSeconds = Number(clientPollMinutes) * 60;
    if (clientPollSeconds < 300) {
      setToast({ msg: t("settings.clientPollMin"), ok: false });
      setTimeout(() => setToast(null), 5000);
      return;
    }
    setSaving(true);
    try {
      // 全選択 or 全未選択 → [] (全サイト対象)
      const monitoredIds = allSelected || noneSelected ? [] : Array.from(selectedIds);

      const result = await updateSettings({
        polling_interval_seconds: Number(pollInterval),
        log_interval_minutes: Number(logInterval),
        log_retention_days: Number(retentionDays),
        client_polling_interval_seconds: clientPollSeconds,
        timezone: timezone.trim(),
        monitored_site_ids: monitoredIds,
        // 変更時のみ送信（未変更時に retention の自動再設定を避ける）
        ...(longHistory !== null && longHistory !== data?.long_history_enabled
          ? { long_history_enabled: longHistory }
          : {}),
      });
      setGlobalTimezone(result.timezone);
      await mutate();

      // ホーム画面のサイト一覧を即時更新してポーリング再実行
      globalMutate("sites");
      // AP の統計を使う機能が 1 つも無効なら、ポーリングは呼ばない（API も拒否される）
      if (collectionActive("ap_stats")) pollNow().catch(() => {});
      // 収集間隔の説明（機能の一覧）を新しい値にする
      if (featuresData) globalMutate("features");

      setToast({ msg: t("settings.applied"), ok: true });
      setTimeout(() => setToast(null), 3000);
    } catch (err) {
      const msg = err instanceof Error ? err.message : t("settings.applyFailed");
      const isTimezoneError = msg.includes("タイムゾーン");
      setToast({
        msg: isTimezoneError ? `${msg}${t("settings.timezoneExample")}` : msg,
        ok: false,
      });
      setTimeout(() => setToast(null), 5000);
    } finally {
      setSaving(false);
    }
  };

  return (
    <ModalShell
      onClose={onClose}
      title="SETTINGS"
      widthClass="max-w-2xl"
      headerExtra={
        <button onClick={onClose} aria-label={t("common.close")} style={{ color: "var(--text-muted)" }}>
          <X className="w-5 h-5" />
        </button>
      }
      footer={toast && (
        <div
          className="mx-5 mb-4 px-4 py-2 rounded border text-sm font-mono flex-shrink-0"
          style={{
            borderColor: toast.ok ? "var(--green)" : "var(--red)",
            color: toast.ok ? "var(--green)" : "var(--red)",
            backgroundColor: toast.ok ? "rgba(0,255,128,0.05)" : "rgba(255,68,68,0.05)",
          }}
        >
          {toast.msg}
        </div>
      )}
    >
          {/* Environments (Mist 接続情報の管理・切り替え) */}
          <EnvironmentsSection />

          {/* 機能の有効・無効（51番） */}
          <FeaturesSection />

          {/* Polling Interval */}
          <div>
            <label className="block text-sm font-mono mb-2" style={{ color: "var(--text-secondary)" }}>
              Polling Interval
            </label>
            <div className="flex items-center gap-3">
              <input
                type="number"
                min={30}
                max={3600}
                value={pollInterval}
                onChange={(e) => setPollInterval(e.target.value === "" ? "" : Number(e.target.value))}
                placeholder={String(data?.polling_interval_seconds ?? 300)}
                className="w-28 px-3 py-2 rounded border bg-transparent text-sm font-mono"
                style={{ borderColor: "var(--border-cyan)", color: "var(--text-primary)" }}
              />
              <span className="text-sm" style={{ color: "var(--text-muted)" }}>{t("settings.secondsRange")}</span>
            </div>
            {data && (
              <p className="text-xs mt-1 font-mono" style={{ color: "var(--text-muted)" }}>
                {t("settings.currentSeconds", { n: data.polling_interval_seconds })}
              </p>
            )}
          </div>

          {/* Log Auto-Save Interval */}
          <div>
            <label className="block text-sm font-mono mb-2" style={{ color: "var(--text-secondary)" }}>
              Log Auto-Save Interval
            </label>
            <div className="flex items-center gap-3">
              <input
                type="number"
                min={1}
                max={1440}
                value={logInterval}
                onChange={(e) => setLogInterval(e.target.value === "" ? "" : Number(e.target.value))}
                placeholder={String(data?.log_interval_minutes ?? 60)}
                className="w-28 px-3 py-2 rounded border bg-transparent text-sm font-mono"
                style={{ borderColor: "var(--border-cyan)", color: "var(--text-primary)" }}
              />
              <span className="text-sm" style={{ color: "var(--text-muted)" }}>{t("settings.minutesRange")}</span>
            </div>
            {data && (
              <p className="text-xs mt-1 font-mono" style={{ color: "var(--text-muted)" }}>
                {t("settings.currentMinutes", { n: data.log_interval_minutes })}
              </p>
            )}
          </div>

          {/* Log Retention */}
          <div>
            <label className="block text-sm font-mono mb-2" style={{ color: "var(--text-secondary)" }}>
              Log Retention Days
            </label>
            <div className="flex items-center gap-3">
              <input
                type="number"
                min={1}
                max={365}
                value={retentionDays}
                onChange={(e) => setRetentionDays(e.target.value === "" ? "" : Number(e.target.value))}
                placeholder={String(data?.log_retention_days ?? 30)}
                className="w-28 px-3 py-2 rounded border bg-transparent text-sm font-mono"
                style={{ borderColor: "var(--border-cyan)", color: "var(--text-primary)" }}
              />
              <span className="text-sm" style={{ color: "var(--text-muted)" }}>{t("settings.daysRange")}</span>
            </div>
            {data && (
              <p className="text-xs mt-1 font-mono" style={{ color: "var(--text-muted)" }}>
                {t("settings.currentRetention", { n: data.log_retention_days })}
              </p>
            )}
          </div>

          {/* Client Polling Interval */}
          <div>
            <label className="block text-sm font-mono mb-2" style={{ color: "var(--text-secondary)" }}>
              Client Polling Interval
            </label>
            <div className="flex items-center gap-3">
              <input
                type="number"
                min={5}
                value={clientPollMinutes}
                onChange={(e) => setClientPollMinutes(e.target.value === "" ? "" : Number(e.target.value))}
                placeholder={String(data ? Math.round(data.client_polling_interval_seconds / 60) : 10)}
                className="w-28 px-3 py-2 rounded border bg-transparent text-sm font-mono"
                style={{ borderColor: "var(--border-cyan)", color: "var(--text-primary)" }}
              />
              <span className="text-sm" style={{ color: "var(--text-muted)" }}>{t("settings.minutesMin5")}</span>
            </div>
            {data && (
              <p className="text-xs mt-1 font-mono" style={{ color: "var(--text-muted)" }}>
                {t("settings.currentClientPoll", { min: Math.round(data.client_polling_interval_seconds / 60), sec: data.client_polling_interval_seconds })}
              </p>
            )}
          </div>

          {/* 30-Day Metrics History */}
          <div>
            <label className="block text-sm font-mono mb-2" style={{ color: "var(--text-secondary)" }}>
              30-Day Metrics History
            </label>
            <div className="flex items-center gap-3">
              <button
                role="switch"
                aria-checked={longHistory ?? false}
                onClick={toggleLongHistory}
                className="relative w-11 h-6 rounded-full border transition-all flex-shrink-0"
                style={{
                  borderColor: longHistory ? "var(--cyan)" : "var(--chart-grid)",
                  backgroundColor: longHistory ? "rgba(0,212,255,0.25)" : "var(--bg-hover)",
                }}
              >
                <span
                  className="absolute top-0.5 rounded-full transition-all"
                  style={{
                    width: "18px",
                    height: "18px",
                    left: longHistory ? "22px" : "3px",
                    backgroundColor: longHistory ? "var(--cyan)" : "var(--text-muted)",
                  }}
                />
              </button>
              <span className="text-sm font-mono" style={{ color: longHistory ? "var(--cyan)" : "var(--text-muted)" }}>
                {longHistory ? "Enabled" : "Disabled"}
              </span>
            </div>
            {data && (
              <p className="text-xs mt-1 font-mono" style={{ color: "var(--text-muted)" }}>
                {t("settings.currentLongHistory", { n: data.metrics_retention_days })}
              </p>
            )}
          </div>

          {/* Timezone */}
          <div>
            <label className="block text-sm font-mono mb-2" style={{ color: "var(--text-secondary)" }}>
              Timezone
            </label>
            <input
              type="text"
              value={timezone}
              onChange={(e) => setTimezone(e.target.value)}
              placeholder="Asia/Tokyo"
              className="w-full px-3 py-2 rounded border bg-transparent text-sm font-mono"
              style={{ borderColor: "var(--border-cyan)", color: "var(--text-primary)" }}
            />
            {data && (
              <p className="text-xs mt-1 font-mono" style={{ color: "var(--text-muted)" }}>
                {t("settings.currentTimezone", { tz: data.timezone })}
              </p>
            )}
          </div>

          {/* Monitored Sites */}
          <div>
            <div className="flex items-center justify-between mb-2">
              <label className="text-sm font-mono" style={{ color: "var(--text-secondary)" }}>
                Monitored Sites
              </label>
              <span className="text-xs font-mono" style={{ color: "var(--text-muted)" }}>
                {noneSelected || allSelected
                  ? "All Sites"
                  : `${selectedIds.size} / ${allSites?.length ?? 0} selected`}
              </span>
            </div>

            {/* Search */}
            <div className="relative mb-2">
              <Search
                className="absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5"
                style={{ color: "var(--text-muted)" }}
              />
              <input
                type="text"
                value={siteSearch}
                onChange={(e) => setSiteSearch(e.target.value)}
                placeholder={t("settings.siteFilter")}
                className="w-full pl-8 pr-3 py-1.5 rounded border bg-transparent text-xs font-mono"
                style={{ borderColor: "var(--border-cyan)", color: "var(--text-primary)" }}
              />
            </div>

            {/* Select All / Deselect All */}
            <div className="flex gap-3 mb-2">
              <button
                onClick={selectAll}
                className="text-xs font-mono px-2 py-1 rounded border transition-all"
                style={{ borderColor: "var(--border-cyan)", color: "var(--cyan)" }}
              >
                {t("settings.selectAll")}
              </button>
              <button
                onClick={deselectAll}
                className="text-xs font-mono px-2 py-1 rounded border transition-all"
                style={{ borderColor: "var(--chart-grid)", color: "var(--text-muted)" }}
              >
                {t("settings.deselectAll")}
              </button>
              {noneSelected && (
                <span className="text-xs font-mono self-center" style={{ color: "var(--text-muted)" }}>
                  {t("settings.noneMeansAll")}
                </span>
              )}
            </div>

            {/* Site checkboxes */}
            <div
              className="border rounded-lg overflow-y-auto"
              style={{
                borderColor: "var(--border-cyan)",
                backgroundColor: "var(--bg-hover)",
                maxHeight: "180px",
              }}
            >
              {!allSites && allSitesError ? (
                <SiteListError error={allSitesError} onRetry={() => { void mutateAllSites(); }} className="p-3" />
              ) : !allSites ? (
                <p className="text-xs font-mono p-3 text-center" style={{ color: "var(--text-muted)" }}>
                  Loading...
                </p>
              ) : filteredSites.length === 0 ? (
                <p className="text-xs font-mono p-3 text-center" style={{ color: "var(--text-muted)" }}>
                  {t("settings.noMatch")}
                </p>
              ) : (
                filteredSites.map((site) => (
                  <label
                    key={site.id}
                    className="flex items-center gap-2.5 px-3 py-2 cursor-pointer transition-colors hover:bg-opacity-20"
                    style={{ borderBottom: "1px solid var(--chart-grid)" }}
                  >
                    <input
                      type="checkbox"
                      checked={selectedIds.has(site.id)}
                      onChange={() => toggleSite(site.id)}
                      className="w-3.5 h-3.5 cursor-pointer accent-cyan-400 flex-shrink-0"
                    />
                    <span className="text-xs font-mono truncate" style={{ color: "var(--text-primary)" }}>
                      {site.name}
                    </span>
                    <span className="text-xs font-mono ml-auto flex-shrink-0" style={{ color: "var(--text-muted)" }}>
                      {site.id.slice(0, 8)}…
                    </span>
                  </label>
                ))
              )}
            </div>
          </div>

          <div className="flex justify-end">
            <button
              onClick={handleApply}
              disabled={saving || !canApply}
              className="px-5 py-2 rounded-lg text-sm font-mono transition-all disabled:opacity-40"
              style={{
                backgroundColor: "rgba(0,212,255,0.15)",
                borderWidth: 1,
                borderColor: "var(--border-cyan)",
                color: "var(--cyan)",
              }}
            >
              {saving ? "Applying..." : "Apply"}
            </button>
          </div>
    </ModalShell>
  );
}
