"use client";

import {
  AlertTriangle, Archive, ChevronDown, Clock, Download, Eye, Play, RadioTower,
  RefreshCw, ShieldCheck, Trash2, X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import {
  deleteRrmSavedResult, downloadPseudonymized, fetchRrmJob, fetchRrmLogSites,
  fetchRrmResult, fetchRrmSavedResults, fetchRrmSavedRows, fetchSiteAps,
  getPseudonymizedResultUrl, getRrmDownloadUrl, startRrmAnalysis,
  HangapLogSite, HangapLogSites, RrmAnalyzeBody, RrmJob,
  RrmMeta, RrmPhase, RrmResult, RrmRow, RrmSavedResult, rrmClassColor,
} from "@/lib/api";
import DataTable, { DataTableColumn } from "@/app/components/DataTable";
import DownloadLink from "@/app/components/DownloadLink";
import RrmCharts from "@/app/components/RrmCharts";
import { ColumnKind } from "@/lib/tableSort";
import { prefetchForMask } from "@/lib/mask";
import { useI18n } from "@/app/i18n";
import { flag } from "@/lib/m3e";
import { toLocalString } from "@/lib/time";
import { useMask, useTimezone } from "@/app/providers";

type TFn = ReturnType<typeof useI18n>["t"];

const PHASE_LABELS: Record<RrmPhase, string> = {
  loading: "hangap.phase.loading",
  events: "rrm.phase.events",
  metrics: "rrm.phase.metrics",
  aggregate: "rrm.phase.aggregate",
  writing: "hangap.phase.writing",
};

const POLL_INTERVAL_MS = 2000;
/** ポーリングを続ける上限。これを過ぎたら止めて「状態を再取得」を出す */
const POLL_LIMIT_MS = 15 * 60 * 1000;
/** 画面を離れて戻ってきたときに実行中のジョブを拾うためのキー */
const JOB_STORAGE_KEY = "rrm:job_id";

/** 明細テーブルに描く行数の上限。**超えたら必ず画面に書く**（黙って切らない） */
const MAX_TABLE_ROWS = 500;

/** 期間のプリセット（値を入れるだけで自動実行はしない） */
const PRESETS = [
  { label: "hangap.preset.6h", hours: 6 },
  { label: "hangap.preset.24h", hours: 24 },
  { label: "rrm.preset.3d", hours: 72 },
  { label: "rrm.preset.7d", hours: 168 },
] as const;

const cardStyle = { borderColor: "var(--border-cyan)", backgroundColor: "var(--bg-card)" };

const pad = (n: number) => String(n).padStart(2, "0");

/**
 * Date を datetime-local の値（``YYYY-MM-DDTHH:mm``）にする。
 * **ローカルの日時要素をそのまま並べる。** ログの時刻は naive なので、
 * UTC への変換（toISOString など）を挟むと窓がずれる。
 */
function toLocalInput(d: Date): string {
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
    `T${pad(d.getHours())}:${pad(d.getMinutes())}`
  );
}

function formatDataRange(period: (string | null)[] | null | undefined): string | null {
  if (!period) return null;
  const [rawFirst, rawLast] = period;
  if (!rawFirst || !rawLast) return null;
  const first = rawFirst.slice(0, 16);
  const last = rawLast.slice(0, 16);
  const sameDay = first.slice(0, 10) === last.slice(0, 10);
  return `${first} 〜 ${sameDay ? last.slice(11) : last}`;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

const siteLabel = (site: HangapLogSite) => site.site_name || site.site_id;

function siteDetail(site: HangapLogSite, t: TFn): string {
  const range = formatDataRange([site.first, site.last]);
  return t("hangap.apCount", { n: site.ap_count }) + (range ? ` / ${range}` : "");
}

/**
 * 対象サイトの選択。**複数選択可・既定は全サイト。**
 * floorpeak と違い「サイト全体のピーク」のような単一サイト前提の定義が無く、
 * サイト別の比較を出すので複数のほうが有用。
 */
function SiteSelect({
  sites, loading, value, onChange, onRefresh,
}: {
  sites: HangapLogSite[] | undefined;
  loading: boolean;
  value: string[];
  onChange: (next: string[]) => void;
  onRefresh: () => void;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const list = sites ?? [];
  const summary =
    value.length === 0
      ? t("rrm.allSitesCount", { n: list.length || "-" })
      : value
          .map((id) => list.find((s) => s.site_id === id))
          .map((s, i) => (s ? siteLabel(s) : value[i]))
          .join(", ");

  const toggle = (siteId: string) => {
    onChange(
      value.includes(siteId) ? value.filter((v) => v !== siteId) : [...value, siteId]
    );
  };

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  return (
    <div className="relative" ref={containerRef}>
      <button
        ref={triggerRef}
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-2 mt-1 px-2 py-1.5 rounded border text-sm w-72 text-left"
        style={{
          borderColor: "var(--chart-grid)",
          backgroundColor: "var(--bg-primary)",
          color: "var(--text-primary)",
        }}
      >
        <span className="truncate">{loading && !sites ? t("common.loading") : summary}</span>
        <ChevronDown className="w-4 h-4 ml-auto shrink-0" />
      </button>

      {open && (
          <div
            className="absolute z-50 mt-1 w-96 max-h-80 overflow-y-auto p-2 border rounded-lg shadow-lg"
            style={cardStyle}
          >
            <div className="flex items-center gap-2 px-1 pb-2">
              <span className="text-[10px]" style={{ color: "var(--text-muted)" }}>
                {t("rrm.siteListNote")}
              </span>
              <button
                onClick={onRefresh}
                className="ml-auto flex items-center gap-1 px-1.5 py-0.5 border rounded text-[10px]"
                style={{ borderColor: "var(--border-cyan)", color: "var(--cyan)" }}
              >
                <RefreshCw className={`w-3 h-3 ${loading ? "animate-spin" : ""}`} />
                {t("hangap.refetch")}
              </button>
            </div>

            <button
              onClick={() => onChange([])}
              className="w-full text-left px-2 py-1.5 mb-1 rounded border text-xs"
              style={
                value.length === 0
                  ? { borderColor: "var(--cyan)", backgroundColor: "rgba(0,212,255,0.08)" }
                  : { borderColor: "var(--chart-grid)" }
              }
            >
              <span style={{ color: "var(--text-primary)" }}>{t("rrm.allSitesDefault")}</span>
            </button>

            {list.length === 0 && (
              <p className="px-2 py-3 text-xs" style={{ color: "var(--text-muted)" }}>
                {loading ? t("common.loading") : t("hangap.noSitesInLog")}
              </p>
            )}

            {list.map((site) => {
              const active = value.includes(site.site_id);
              return (
                <button
                  key={site.site_id}
                  onClick={() => toggle(site.site_id)}
                  className="w-full text-left px-2 py-1.5 mb-1 rounded border text-xs flex items-start gap-2"
                  style={
                    active
                      ? { borderColor: "var(--cyan)", backgroundColor: "rgba(0,212,255,0.08)" }
                      : { borderColor: "var(--chart-grid)" }
                  }
                >
                  <input type="checkbox" readOnly checked={active} className="mt-0.5" />
                  <span className="min-w-0">
                    <span className="block truncate" style={{ color: "var(--text-primary)" }}>
                      {siteLabel(site)}
                    </span>
                    <span className="block text-[10px] font-mono" style={{ color: "var(--text-muted)" }}>
                      {siteDetail(site, t)}
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
      )}
    </div>
  );
}

/** 警告。**結果より上に出す**（前提を知らずにグラフだけ見ると誤読する） */
function Warnings({ warnings }: { warnings: string[] }) {
  const { t } = useI18n();
  if (warnings.length === 0) return null;
  return (
    <section
      className="border rounded-lg p-4 mb-6"
      style={{ borderColor: "var(--yellow)", backgroundColor: "rgba(255,215,0,0.08)" }}
    >
      <div className="flex items-center gap-2 mb-2">
        <AlertTriangle className="w-5 h-5" style={{ color: "var(--yellow)" }} />
        <p className="text-sm font-semibold" style={{ color: "var(--yellow)" }}>
          {t("hangap.warnings", { n: warnings.length })}
        </p>
      </div>
      <ul className="space-y-1.5">
        {warnings.map((w) => (
          <li key={w} className="text-sm flex gap-2" style={{ color: "var(--text-primary)" }}>
            <span style={{ color: "var(--yellow)" }}>⚠</span>
            <span>{w}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** 分析条件。**常時表示する**（折りたたまない） */
function ConditionPanel({ meta }: { meta: RrmMeta }) {
  const { t } = useI18n();
  const unset = t("floorpeak.cond.unset");
  const sites = meta.site_labels?.length ? meta.site_labels.join(", ") : t("rrm.all");
  const rows: [string, string][] = [
    [t("floorpeak.cond.site"), meta.requested_sites?.length ? sites : t("rrm.allWith", { sites })],
    [
      t("floorpeak.cond.window"),
      t("rrm.cond.window", { from: meta.window_start ?? unset, to: meta.window_end ?? unset }),
    ],
    [t("floorpeak.cond.bucket"), t("rrm.cond.bucketValue", { n: Math.round((meta.bucket_seconds ?? 3600) / 60) })],
    [
      t("rrm.cond.interval"),
      t("hangap.info.seconds", { n: meta.interval_seconds ?? "-" })
        + (meta.interval_estimated === false ? t("floorpeak.cond.bucketDefault") : t("rrm.cond.estimated"))
        + t("rrm.cond.gapFactor", { n: meta.gap_factor ?? "-" }),
    ],
    [t("rrm.cond.radarDiff"), t("rrm.cond.radarDiffValue", { n: meta.radar_match_seconds ?? "-" })],
    [
      t("rrm.cond.logs"),
      t("rrm.cond.logsValue", {
        scanned: meta.files_scanned ?? "-", metrics: meta.metrics_files ?? "-", events: meta.events_files ?? "-",
      }),
    ],
    [
      t("rrm.cond.eventRows"),
      t("rrm.cond.eventRowsValue", { inWindow: meta.events_rows_in_window ?? "-", all: meta.events_rows_all ?? "-" }),
    ],
  ];
  return (
    <div className="border rounded-lg p-4" style={cardStyle}>
      <p className="text-xs mb-3" style={{ color: "var(--text-muted)" }}>{t("hangap.conditions")}</p>
      <dl className="grid grid-cols-1 gap-y-1.5 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex gap-3">
            <dt className="shrink-0 w-40" style={{ color: "var(--text-muted)" }}>{label}</dt>
            <dd className="font-mono text-xs pt-0.5 break-all" style={{ color: "var(--text-primary)" }}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function Stat({ label, value, note, color }: {
  label: string; value: string | number; note?: string; color?: string;
}) {
  return (
    <div className="border rounded-lg px-3 py-2" style={cardStyle}>
      <p className="text-[10px]" style={{ color: "var(--text-muted)" }}>{label}</p>
      <p className="font-mono text-lg" style={{ color: color ?? "var(--text-primary)" }}>{value}</p>
      {note && <p className="text-[10px]" style={{ color: "var(--text-muted)" }}>{note}</p>}
    </div>
  );
}

/** サマリ。**no-op / 照合不可 / 汚染 / レーダーの内訳を必ず出す。** */
function SummaryPanel({ meta }: { meta: RrmMeta }) {
  const { t } = useI18n();
  const classes = meta.classifications ?? ["RADAR", "POST_RADAR", "RRM"];
  const breakdown = (table: Partial<Record<string, number>>) =>
    classes.map((c) => `${c}=${table?.[c] ?? 0}`).join(" ");
  const matches = meta.match_status_counts ?? {};

  return (
    <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-4 gap-3">
      <Stat
        label={t("rrm.stat.events")}
        value={meta.event_count}
        note={t("rrm.stat.eventsNote")}
      />
      <Stat
        label={t("rrm.stat.changes")}
        value={meta.change_count}
        note={breakdown(meta.changes_by_class)}
        color="var(--cyan)"
      />
      <Stat
        label={t("rrm.stat.noop")}
        value={meta.noop_count}
        note={t("rrm.stat.noopNote", { breakdown: breakdown(meta.noop_by_class) })}
      />
      <Stat
        label={t("rrm.stat.impact")}
        value={t("rrm.stat.impactValue", { n: meta.impact_total })}
        note={t("rrm.stat.impactNote")}
        color="var(--cyan)"
      />
      <Stat
        label={t("rrm.stat.unmatched")}
        value={meta.unmatched_count}
        note={`ok=${matches.ok ?? 0} no_before=${matches.no_before ?? 0} no_after=${matches.no_after ?? 0} too_far=${matches.too_far ?? 0} no_ap=${matches.no_ap ?? 0}`}
        color={meta.unmatched_count > 0 ? "var(--yellow)" : undefined}
      />
      <Stat
        label={t("rrm.stat.contaminated")}
        value={meta.contaminated_count}
        note={t("rrm.stat.contaminatedNote")}
        color={meta.contaminated_count > 0 ? "var(--yellow)" : undefined}
      />
      <Stat
        label="AP_RADAR_DETECTED"
        value={meta.radar_detected}
        note={t("rrm.stat.radarNote", { n: meta.radar_with_change })}
      />
      <Stat
        label={t("rrm.stat.radarNoAction")}
        value={meta.radar_without_action}
        note={t("rrm.stat.radarNoActionNote")}
        color={meta.radar_without_action > 0 ? "var(--yellow)" : undefined}
      />
    </div>
  );
}

/** 分類別・サイト別の集計表 */
function SummaryTables({ meta }: { meta: RrmMeta }) {
  const { t } = useI18n();
  const head = [
    t("rrm.tbl.changes"), "no-op", t("rrm.tbl.impactTotal"), t("rrm.tbl.impactAvg"), t("rrm.tbl.deltaClients"),
    "Δ2.4G", "Δ5G", "Δ6G", t("rrm.tbl.contaminated"), t("rrm.tbl.unmatched"),
  ];
  const cell = (v: number | null | undefined) => (v === null || v === undefined ? "-" : v);

  return (
    <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
      {([
        ["byClass", "classification", meta.by_classification ?? []],
        ["bySite", "site_name", meta.by_site ?? []],
      ] as const).map(([title, key, list]) => (
        <div key={title} className="border rounded-lg p-4 overflow-x-auto" style={cardStyle}>
          <p className="text-xs mb-2" style={{ color: "var(--cyan)" }}>{t(`rrm.tbl.${title}`)}</p>
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b text-left" style={{ borderColor: "var(--chart-grid)" }}>
                <th className="py-1.5 px-2 font-normal" style={{ color: "var(--text-muted)" }}>
                  {title === "byClass" ? t("rrm.tbl.class") : t("rrm.tbl.site")}
                </th>
                {head.map((h) => (
                  <th key={h} className="py-1.5 px-2 font-normal whitespace-nowrap"
                      style={{ color: "var(--text-muted)" }}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {list.map((item) => {
                const label = String((item as unknown as Record<string, unknown>)[key] ?? "");
                return (
                  <tr key={label} className="border-b" style={{ borderColor: "var(--chart-grid)" }}>
                    <td className="py-1.5 px-2 whitespace-nowrap" style={{ color: "var(--text-primary)" }}>
                      {title === "byClass" && (
                        <span
                          className="inline-block w-2.5 h-2.5 rounded-sm mr-1.5 align-middle"
                          style={{ backgroundColor: rrmClassColor(label, meta) }}
                        />
                      )}
                      {label}
                    </td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--cyan)" }}>{item.changes}</td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{item.noop}</td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{item.impact_total}</td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{cell(item.impact_avg)}</td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{cell(item.delta_clients_avg)}</td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{cell(item.delta_util_24_avg)}</td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{cell(item.delta_util_5_avg)}</td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{cell(item.delta_util_6_avg)}</td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{item.contaminated}</td>
                    <td className="py-1.5 px-2 font-mono" style={{ color: "var(--text-secondary)" }}>{item.unmatched}</td>
                  </tr>
                );
              })}
              {list.length === 0 && (
                <tr>
                  <td colSpan={head.length + 1} className="py-6 text-center"
                      style={{ color: "var(--text-muted)" }}>
                    {t("rrm.tbl.empty")}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  );
}

const HIGHLIGHT_CONTAMINATED = "rgba(255,215,0,0.10)";
const HIGHLIGHT_UNMATCHED = "rgba(255,68,68,0.08)";

/** 27 列それぞれの型。DataTable のソート・フィルタに使う（列自体は API の columns をそのまま使う） */
const RRM_COLUMN_KIND: Record<string, ColumnKind> = {
  event_timestamp: "time",
  classification: "enum",
  reason: "text",
  site_name: "text",
  ap_name: "text",
  ap_mac: "text",
  band: "enum",
  pre_channel: "number",
  post_channel: "number",
  channel_changed: "bool",
  before_timestamp: "time",
  after_timestamp: "time",
  match_status: "enum",
  contaminated: "bool",
  clients_before: "number",
  clients_after: "number",
  clients_delta: "number",
  util_24_before: "number",
  util_24_after: "number",
  util_24_delta: "number",
  util_5_before: "number",
  util_5_after: "number",
  util_5_delta: "number",
  util_6_before: "number",
  util_6_after: "number",
  util_6_delta: "number",
  impact_clients: "number",
};

/** match_status の意味（rrm/metrics.py の判定基準と一致させること） */
const MATCH_STATUSES = ["ok", "no_before", "no_after", "too_far", "no_ap"] as const;

function renderCell(column: string, row: RrmRow, meta: RrmMeta, t: TFn) {
  const value = (row as unknown as Record<string, unknown>)[column];
  if (column === "classification") {
    return (
      <span className="whitespace-nowrap">
        <span
          className="inline-block w-2.5 h-2.5 rounded-sm mr-1.5 align-middle"
          style={{ backgroundColor: rrmClassColor(String(value), meta) }}
        />
        {String(value)}
      </span>
    );
  }
  if (column === "channel_changed") {
    return value ? t("rrm.cell.changed") : "no-op";
  }
  if (column === "contaminated") {
    return value ? t("rrm.cell.contaminated") : "-";
  }
  if (column === "match_status") {
    return String(value);
  }
  if (value === null || value === undefined || value === "") return "-";
  return String(value);
}

/**
 * 「汚染」「照合不可（match_status）」の意味の説明。常時表示ではなく折りたたみ
 * （details/summary）にする。読んだ人が「なぜこの行に印がついているか」
 * 「なぜあの行にはついていないか」を判断できることを基準にした文言。
 */
function ContaminationExplanation() {
  const { t } = useI18n();
  return (
    <details className="text-xs mb-3 border rounded-lg" style={cardStyle}>
      <summary
        className="px-3 py-2 cursor-pointer select-none"
        style={{ color: "var(--cyan)" }}
      >
        {t("rrm.explain.summary")}
      </summary>
      <div className="px-3 pb-3 pt-1 space-y-3" style={{ color: "var(--text-secondary)" }}>
        <div>
          <p className="font-semibold mb-1" style={{ color: "var(--text-primary)" }}>{t("rrm.explain.contTitle")}</p>
          <p>
            {t("rrm.explain.contBody")}
          </p>
          <p className="mt-1">
            <span style={{ color: "var(--text-muted)" }}>{t("rrm.explain.exclLabel")}</span>
            {t("rrm.explain.exclBody", { n: RADAR_MATCH_HINT })}
          </p>
        </div>
        <div>
          <p className="font-semibold mb-1" style={{ color: "var(--text-primary)" }}>{t("rrm.explain.matchTitle")}</p>
          <table className="text-xs">
            <tbody>
              {MATCH_STATUSES.map((status) => (
                <tr key={status}>
                  <td className="pr-3 py-0.5 font-mono align-top whitespace-nowrap" style={{ color: "var(--cyan)" }}>
                    {status}
                  </td>
                  <td className="py-0.5">{t(`rrm.match.${status}`)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </details>
  );
}

/** 汚染判定で「同一 RRM アクショングループ」とみなす時間窓（秒）。backend/rrm/metrics.py の CONTAMINATION_GROUP_SECONDS と同じ */
const RADAR_MATCH_HINT = 5;

/**
 * 明細テーブル。列は **API が返した columns をそのまま** 使う
 * （フロントで列を選び直すと csv / xlsx と食い違う）。
 * 汚染・照合不可の行は背景色と印で一目で分かるようにする。
 * 列ヘッダーのソート・列ごとのフィルタ（DataTable）は表示専用で、
 * ダウンロード（xlsx / csv）の内容には影響しない。
 */
function DetailTable({ result }: { result: RrmResult }) {
  const { t } = useI18n();
  const meta = result.meta;
  const [onlySuspect, setOnlySuspect] = useState(false);
  const columns = result.columns;

  const rows = useMemo(
    () =>
      onlySuspect
        ? result.rows.filter((r) => r.contaminated || r.match_status !== "ok")
        : result.rows,
    [result.rows, onlySuspect]
  );

  const tableColumns: DataTableColumn<RrmRow>[] = useMemo(
    () =>
      columns.map((c) => ({
        key: c,
        label: c,
        kind: RRM_COLUMN_KIND[c] ?? "text",
        getValue: (row: RrmRow) => (row as unknown as Record<string, unknown>)[c],
        render: (row: RrmRow) => renderCell(c, row, meta, t),
      })),
    [columns, meta, t]
  );

  return (
    <section className="border rounded-lg p-4" style={cardStyle}>
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <p className="text-xs" style={{ color: "var(--cyan)" }}>
          {t("rrm.detail.title", { n: result.rows.length })}
        </p>
        <label className="text-xs flex items-center gap-1.5" style={{ color: "var(--text-secondary)" }}>
          <input
            type="checkbox"
            checked={onlySuspect}
            onChange={(e) => setOnlySuspect(e.target.checked)}
          />
          {t("rrm.detail.onlySuspect", { n: result.rows.filter((r) => r.contaminated || r.match_status !== "ok").length })}
        </label>
        <span className="text-[10px] flex items-center gap-3 ml-auto" style={{ color: "var(--text-muted)" }}>
          <span className="flex items-center gap-1">
            <span className="inline-block w-3 h-3 rounded-sm" style={{ backgroundColor: HIGHLIGHT_CONTAMINATED }} />
            {t("rrm.detail.legendCont")}
          </span>
          <span className="flex items-center gap-1">
            <span className="inline-block w-3 h-3 rounded-sm" style={{ backgroundColor: HIGHLIGHT_UNMATCHED }} />
            {t("rrm.detail.legendUnmatched")}
          </span>
        </span>
      </div>

      <ContaminationExplanation />

      <DataTable
        columns={tableColumns}
        rows={rows}
        rowKey={(row, i) => `${row.event_timestamp}/${row.ap_mac}/${row.band}/${i}`}
        rowStyle={(row) =>
          row.match_status !== "ok"
            ? { backgroundColor: HIGHLIGHT_UNMATCHED }
            : row.contaminated ? { backgroundColor: HIGHLIGHT_CONTAMINATED } : undefined
        }
        maxRows={MAX_TABLE_ROWS}
      />
    </section>
  );
}

/**
 * 結果の表示。**分析直後と保存済み結果で同じコンポーネントを使う**
 * （別実装を作らないこと）。
 */
function ResultView({
  result, source,
}: {
  result: RrmResult;
  source: { kind: "job"; jobId: string } | { kind: "saved"; name: string };
}) {
  const { t } = useI18n();
  const meta = result.meta;
  const linkStyle = { borderColor: "var(--border-cyan)", color: "var(--cyan)" };

  return (
    <div className="flex flex-col gap-4 mb-6">
      <SummaryPanel meta={meta} />

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <ConditionPanel meta={meta} />
        <div className="lg:col-span-2 border rounded-lg p-4" style={cardStyle}>
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-xs" style={{ color: "var(--text-muted)" }}>
              {t("rrm.configChanged", { n: meta.config_changed_by_rrm_count })}
              <span className="ml-1">{t("rrm.configChangedNote")}</span>
            </p>
            <div className="ml-auto flex items-center gap-2">
              {(["xlsx", "csv"] as const).map((format) => (
                <DownloadLink
                  key={format}
                  href={getRrmDownloadUrl(source, format)}
                  className="flex items-center gap-1 px-2 py-1 border rounded text-xs"
                  style={linkStyle}
                >
                  <Download className="w-3.5 h-3.5" />
                  {format}
                </DownloadLink>
              ))}
            </div>
          </div>
          <p className="text-xs mt-3 whitespace-pre-wrap font-mono break-all"
             style={{ color: "var(--text-secondary)" }}>
            {meta.condition_text}
          </p>
          {meta.chart_buckets_total !== undefined
            && meta.chart_buckets_shown !== undefined
            && meta.chart_buckets_total > meta.chart_buckets_shown && (
            <p className="text-[10px] mt-2" style={{ color: "var(--text-muted)" }}>
              {t("rrm.xlsxBuckets", { shown: meta.chart_buckets_shown, total: meta.chart_buckets_total })}
            </p>
          )}
        </div>
      </div>

      <RrmCharts meta={meta} />
      <SummaryTables meta={meta} />
      <DetailTable result={result} />
    </div>
  );
}

/** 保存済み結果の表示（過去の結果であることが分かる帯を必ず上に出す） */
function SavedResultView({ row, onClose }: { row: RrmSavedResult; onClose: () => void }) {
  const { timezone } = useTimezone();
  const { t } = useI18n();
  const savedAt = row.saved_at ? toLocalString(row.saved_at, timezone) : row.name;
  const { data, error, isLoading } = useSWR<RrmResult>(
    ["rrm-saved-rows", row.name],
    () => fetchRrmSavedRows(row.name)
  );

  return (
    <section className="mb-8">
      <div
        className="border rounded-lg p-4 mb-4 flex flex-wrap items-center gap-3"
        style={{ borderColor: "var(--purple)", backgroundColor: "rgba(124,58,237,0.10)" }}
      >
        <Clock className="w-5 h-5 shrink-0" style={{ color: "var(--purple)" }} />
        <div>
          <p className="text-sm font-semibold" style={{ color: "var(--purple)" }}>
            {t("hangap.savedBanner", { time: savedAt })}
          </p>
          <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
            {t("hangap.savedBannerNote", { name: row.name })}
          </p>
        </div>
        <button
          onClick={onClose}
          className="ml-auto flex items-center gap-1.5 px-3 py-2 border rounded-lg text-sm"
          style={{ borderColor: "var(--border-cyan)", color: "var(--cyan)" }}
        >
          <X className="w-4 h-4" />
          {t("hangap.stopViewing")}
        </button>
      </div>

      {error && (
        <p className="text-sm mb-3" style={{ color: "var(--red)" }}>
          {error instanceof Error ? error.message : String(error)}
        </p>
      )}
      {isLoading && (
        <p className="text-sm mb-3" style={{ color: "var(--text-muted)" }}>{t("common.loading")}</p>
      )}
      {data && (
        <>
          <Warnings warnings={data.warnings ?? []} />
          <ResultView result={data} source={{ kind: "saved", name: row.name }} />
        </>
      )}
    </section>
  );
}

function SavedResults({
  doneJobId, viewingName, onView,
}: {
  doneJobId: string | null;
  viewingName: string | null;
  onView: (row: RrmSavedResult | null) => void;
}) {
  const { timezone } = useTimezone();
  const { masked } = useMask();
  const { t } = useI18n();
  const [deleting, setDeleting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pseudonymizing, setPseudonymizing] = useState<string | null>(null);

  const { data, isLoading, mutate } = useSWR<RrmSavedResult[]>(
    "rrm-saved-results",
    fetchRrmSavedResults
  );

  useEffect(() => {
    if (doneJobId) mutate();
  }, [doneJobId, mutate]);

  // 仮名化ダウンロードは csv のみ。xlsx は自由記述にサイト名・時刻が入るため対象外
  // （hangap/page.tsx の同名ハンドラと同じ設計。新しい設計をしない）。
  const handlePseudonymize = async (row: RrmSavedResult) => {
    setPseudonymizing(row.name);
    setError(null);
    try {
      await downloadPseudonymized(getPseudonymizedResultUrl(row.name, "rrm"), `${row.name}.csv`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPseudonymizing(null);
    }
  };

  const handleDelete = async (row: RrmSavedResult) => {
    const when = row.saved_at ? toLocalString(row.saved_at, timezone) : row.name;
    if (!window.confirm(t("hangap.saved.confirmDelete", { when }))) {
      return;
    }
    setDeleting(row.name);
    setError(null);
    try {
      await deleteRrmSavedResult(row.name);
      if (viewingName === row.name) onView(null);
      await mutate();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeleting(null);
    }
  };

  const linkStyle = { borderColor: "var(--border-cyan)", color: "var(--cyan)" };

  return (
    <section className="mt-8">
      <div className="flex items-center gap-2 mb-3">
        <Archive className="w-4 h-4" style={{ color: "var(--cyan)" }} />
        <h2 className="text-sm font-display font-semibold tracking-wider" style={{ color: "var(--cyan)" }}>
          {t("hangap.saved.title")}
        </h2>
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>
          {t("floorpeak.saved.note")}
        </span>
        <button
          onClick={() => mutate()}
          className="ml-auto flex items-center gap-1.5 px-2.5 py-1 border rounded text-xs"
          style={linkStyle}
        >
          <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? "animate-spin" : ""}`} />
          {t("hangap.refetch")}
        </button>
      </div>

      {/* 仮名化 ≠ 匿名化。落とす人がREADMEを読むとは限らないので導線の隣に置く */}
      <p className="text-xs mb-3 leading-relaxed" style={{ color: "var(--text-muted)" }}>
        {t("hangap.saved.pseudoNote")}{t("pseudo.notice")}
      </p>

      {error && (
        <p className="text-sm mb-3 whitespace-pre-wrap" style={{ color: "var(--red)" }}>{error}</p>
      )}

      {!data || data.length === 0 ? (
        <div
          className="border rounded-lg py-10 text-center text-sm"
          style={{ ...cardStyle, color: "var(--text-muted)" }}
        >
          {isLoading ? t("common.loading") : t("hangap.saved.empty")}
        </div>
      ) : (
        <div className="border rounded-lg overflow-x-auto" style={cardStyle}>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left" style={{ borderColor: "var(--chart-grid)" }}>
                {[
                  t("hangap.saved.col.savedAt"),
                  t("floorpeak.cond.site"),
                  t("rrm.tbl.changes"),
                  "no-op",
                  t("rrm.saved.col.radar"),
                  t("rrm.tbl.unmatched"),
                  t("rrm.tbl.contaminated"),
                  t("hangap.saved.col.warnings"),
                  t("hangap.saved.col.size"),
                  "",
                ].map((h) => (
                  <th key={h} className="py-3 px-3 font-normal whitespace-nowrap" style={{ color: "var(--text-muted)" }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.map((row) => (
                <tr
                  key={row.name}
                  className="border-b cursor-pointer"
                  style={{
                    borderColor: "var(--chart-grid)",
                    backgroundColor: viewingName === row.name ? "rgba(0,212,255,0.08)" : undefined,
                  }}
                  onClick={() => onView(row)}
                  title={t("hangap.saved.rowTitle")}
                >
                  <td className="py-2.5 px-3 whitespace-nowrap font-mono text-xs" style={{ color: "var(--text-primary)" }}>
                    {row.saved_at ? toLocalString(row.saved_at, timezone) : row.name}
                  </td>
                  <td className="py-2.5 px-3 text-xs" style={{ color: "var(--text-secondary)" }}>
                    {row.site_names?.length ? row.site_names.join(", ") : t("rrm.all")}
                  </td>
                  <td className="py-2.5 px-3 font-mono text-xs" style={{ color: "var(--cyan)" }}>{row.change_count}</td>
                  <td className="py-2.5 px-3 font-mono text-xs" style={{ color: "var(--text-secondary)" }}>{row.noop_count}</td>
                  <td className="py-2.5 px-3 font-mono text-xs" style={{ color: "var(--text-secondary)" }}>
                    {row.radar_detected}
                    {row.radar_without_action > 0 && (
                      <span style={{ color: "var(--yellow)" }}>{t("rrm.saved.radarNoAction", { n: row.radar_without_action })}</span>
                    )}
                  </td>
                  <td className="py-2.5 px-3 font-mono text-xs" style={{ color: "var(--text-secondary)" }}>{row.unmatched_count}</td>
                  <td className="py-2.5 px-3 font-mono text-xs" style={{ color: "var(--text-secondary)" }}>{row.contaminated_count}</td>
                  <td
                    className="py-2.5 px-3 font-mono text-xs"
                    style={{ color: row.warning_count > 0 ? "var(--yellow)" : "var(--text-muted)" }}
                  >
                    {row.warning_count}
                  </td>
                  <td className="py-2.5 px-3 whitespace-nowrap font-mono text-xs" style={{ color: "var(--text-muted)" }}>
                    {formatSize(row.total_bytes)}
                  </td>
                  <td className="py-2.5 px-3">
                    <div className="flex items-center justify-end gap-2" onClick={(e) => e.stopPropagation()}>
                      <button
                        onClick={() => onView(viewingName === row.name ? null : row)}
                        className="flex items-center gap-1 px-2 py-1 border rounded text-xs"
                        style={
                          viewingName === row.name
                            ? { borderColor: "var(--cyan)", color: "var(--cyan)", backgroundColor: "rgba(0,212,255,0.08)" }
                            : linkStyle
                        }
                      >
                        <Eye className="w-3.5 h-3.5" />
                        {viewingName === row.name ? t("hangap.saved.viewing") : t("hangap.saved.view")}
                      </button>
                      {(["xlsx", "csv"] as const).map((format) => (
                        <DownloadLink
                          key={format}
                          href={getRrmDownloadUrl({ kind: "saved", name: row.name }, format)}
                          className="flex items-center gap-1 px-2 py-1 border rounded text-xs"
                          style={linkStyle}
                          disabled={row.files[format] === undefined}
                        >
                          <Download className="w-3.5 h-3.5" />
                          {format}
                        </DownloadLink>
                      ))}
                      {/* 通常のダウンロードとは別の導線。csv だけに出す */}
                      <button
                        onClick={() => handlePseudonymize(row)}
                        disabled={masked || pseudonymizing === row.name || row.files.csv === undefined}
                        title={masked ? t("mask.downloadDisabled") : t("pseudo.notice")}
                        className="flex items-center gap-1 px-2 py-1 border rounded text-xs disabled:opacity-40"
                        style={{ borderColor: "var(--green)", color: "var(--green)" }}
                      >
                        <ShieldCheck className={`w-3.5 h-3.5 ${pseudonymizing === row.name ? "animate-pulse" : ""}`} />
                        {pseudonymizing === row.name ? t("pseudo.busy") : t("hangap.saved.pseudoCsv")}
                      </button>
                      <button
                        onClick={() => handleDelete(row)}
                        disabled={deleting === row.name}
                        className="flex items-center gap-1 px-2 py-1 border rounded text-xs disabled:opacity-40"
                        style={{ borderColor: "var(--red)", color: "var(--red)" }}
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                        {t("env.delete")}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default function RrmPage() {
  const { timezone } = useTimezone();
  const { masked } = useMask();
  const { t } = useI18n();

  const [sites, setSites] = useState<string[]>([]);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");

  const [jobId, setJobId] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<string | null>(null);
  const [pollStopped, setPollStopped] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  const [viewingSaved, setViewingSaved] = useState<RrmSavedResult | null>(null);

  const {
    data: logSites, isLoading: sitesLoading, error: sitesError, mutate: mutateSites,
  } = useSWR<HangapLogSites>("rrm-log-sites", () => fetchRrmLogSites());

  // マスク ON 中のみ: 対象サイトの AP 一覧を先行取得し、警告文（自由文）に
  // 出てくる AP 名をあらかじめ採番しておく。取りこぼし（一覧に無い AP 名）は残る。
  useEffect(() => {
    if (!masked || !logSites) return;
    const targets = sites.length > 0 ? sites : logSites.sites.map((s) => s.site_id);
    targets.forEach((siteId) => prefetchForMask(() => fetchSiteAps(siteId)));
  }, [masked, sites, logSites]);

  useEffect(() => {
    const saved = window.localStorage.getItem(JOB_STORAGE_KEY);
    if (saved) setJobId(saved);
  }, []);

  /**
   * ジョブの監視。**SWR の refreshInterval は使わない**
   * （毎秒再レンダーする画面ではポーリング用タイマーが張り直され続けて発火しない）。
   */
  const [job, setJob] = useState<RrmJob | null | undefined>(undefined);
  const [jobLoading, setJobLoading] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const reloadJob = () => setReloadToken((v) => v + 1);

  useEffect(() => {
    if (!jobId) {
      setJob(undefined);
      return;
    }
    let cancelled = false;
    let timer: number | undefined;

    const tick = async () => {
      setJobLoading(true);
      try {
        const state = await fetchRrmJob(jobId);
        if (cancelled) return;
        setJob(state);
        if (state?.status === "running" && !pollStopped) {
          timer = window.setTimeout(tick, POLL_INTERVAL_MS);
        }
      } catch {
        // 一時的な通信エラーでは諦めない（サーバ側でジョブは走り続けている）
        if (!cancelled) timer = window.setTimeout(tick, POLL_INTERVAL_MS);
      } finally {
        if (!cancelled) setJobLoading(false);
      }
    };
    tick();

    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [jobId, pollStopped, reloadToken]);

  // 破棄済み／TTL 切れ（404）のジョブは覚えておかない
  useEffect(() => {
    if (jobId && job === null) {
      window.localStorage.removeItem(JOB_STORAGE_KEY);
      setJobId(null);
    }
  }, [job, jobId]);

  useEffect(() => {
    if (job?.status !== "running" || pollStopped) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [job?.status, pollStopped]);

  const startedAtMs = job?.started_at ? Date.parse(job.started_at) : null;
  useEffect(() => {
    if (job?.status !== "running" || startedAtMs === null) return;
    if (now - startedAtMs > POLL_LIMIT_MS) setPollStopped(true);
  }, [now, job?.status, startedAtMs]);

  const elapsedSec =
    startedAtMs === null ? null : Math.max(0, Math.floor((now - startedAtMs) / 1000));

  const doneJobId = job?.status === "done" ? job.job_id : null;
  const { data: result } = useSWR<RrmResult>(
    doneJobId ? ["rrm-result", doneJobId] : null,
    () => fetchRrmResult(doneJobId as string)
  );

  const handleRun = async () => {
    setStarting(true);
    setStartError(null);
    setConflict(null);
    setViewingSaved(null);  // 新しい分析を始めたら保存済み結果の表示はやめる
    try {
      const body: RrmAnalyzeBody = {};
      if (sites.length > 0) body.sites = sites;
      // datetime-local の値（"2026-08-15T20:00"）は API がそのまま受け付ける
      // ISO8601（TZ なし）。**変換を挟まないこと。** ログの時刻は naive なので、
      // UTC などへ直すと窓がずれる。
      if (from.trim()) body.from = from.trim();
      if (to.trim()) body.to = to.trim();
      const started = await startRrmAnalysis(body);
      if (started.conflict) setConflict(started.message ?? t("hangap.conflictDefault"));
      if (started.job_id) {
        window.localStorage.setItem(JOB_STORAGE_KEY, started.job_id);
        setJobId(started.job_id);
        setPollStopped(false);
        reloadJob();
      }
    } catch (e) {
      setStartError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  };

  const running = job?.status === "running";
  const btnStyle = { borderColor: "var(--border-cyan)", color: "var(--cyan)" };
  const inputStyle = {
    borderColor: "var(--chart-grid)",
    backgroundColor: "var(--bg-primary)",
    color: "var(--text-primary)",
  };

  return (
    <main className="min-h-screen p-6">
      <header className="flex items-center justify-between mb-8">
        <div className="flex items-center gap-2">
          <RadioTower className="w-5 h-5" style={{ color: "var(--cyan)" }} />
          <h1 className="m3-page-title">
            RRM
          </h1>
        </div>
        <div className="flex items-center gap-2 flex-nowrap">
          <p className="text-xs mr-2 whitespace-nowrap" style={{ color: "var(--text-muted)" }}>
            {t("rrm.subtitle")}
          </p>
          <m3e-button variant="outlined" onClick={reloadJob} disabled={flag(!jobId)}>
            <span slot="icon" className="inline-flex"><RefreshCw className={`w-4 h-4 ${jobLoading ? "animate-spin" : ""}`} /></span>
            {t("common.reload")}
          </m3e-button>
        </div>
      </header>
      <section className="border rounded-lg p-4 mb-6" style={cardStyle}>
        <h2 className="text-sm font-display font-semibold mb-3 tracking-wider" style={{ color: "var(--cyan)" }}>
          {t("hangap.conditions")}
        </h2>

        <div className="flex flex-wrap items-end gap-4">
          <label className="text-xs" style={{ color: "var(--text-muted)" }}>
            {t("rrm.siteMulti")}
            <SiteSelect
              sites={logSites?.sites}
              loading={sitesLoading}
              value={sites}
              onChange={setSites}
              onRefresh={() => mutateSites(fetchRrmLogSites(true))}
            />
          </label>

          <label className="text-xs" style={{ color: "var(--text-muted)" }}>
            {t("hangap.from")}
            <input
              type="datetime-local" step={60} value={from}
              onChange={(e) => setFrom(e.target.value)}
              className="block mt-1 px-2 py-1.5 rounded border text-sm w-56 font-mono"
              style={inputStyle}
            />
          </label>
          <label className="text-xs" style={{ color: "var(--text-muted)" }}>
            {t("hangap.to")}
            <input
              type="datetime-local" step={60} value={to}
              onChange={(e) => setTo(e.target.value)}
              className="block mt-1 px-2 py-1.5 rounded border text-sm w-56 font-mono"
              style={inputStyle}
            />
          </label>

          <button
            onClick={handleRun}
            disabled={running || starting}
            className="flex items-center gap-2 px-4 py-2 border rounded-lg text-sm transition-all disabled:opacity-40"
            style={btnStyle}
          >
            <Play className="w-4 h-4" />
            {running ? t("hangap.running") : t("hangap.run")}
          </button>
        </div>

        {sitesError && (
          <p className="text-xs mt-2" style={{ color: "var(--red)" }}>
            {t("hangap.sitesError", { msg: sitesError instanceof Error ? sitesError.message : String(sitesError) })}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2 mt-3">
          <span className="text-xs" style={{ color: "var(--text-muted)" }}>{t("hangap.presets")}</span>
          {PRESETS.map((p) => (
            <button
              key={p.label}
              onClick={() => {
                const current = new Date();
                setTo(toLocalInput(current));
                setFrom(toLocalInput(new Date(current.getTime() - p.hours * 3600_000)));
              }}
              className="px-3 py-1 rounded border text-xs transition-all"
              style={{ borderColor: "var(--chart-grid)", color: "var(--text-secondary)" }}
            >
              {t(p.label)}
            </button>
          ))}
          <button
            onClick={() => { setFrom(""); setTo(""); }}
            className="px-3 py-1 rounded border text-xs transition-all"
            style={{ borderColor: "var(--chart-grid)", color: "var(--text-secondary)" }}
          >
            {t("hangap.clear")}
          </button>
        </div>

        <p className="text-xs mt-2" style={{ color: "var(--text-muted)" }}>
          {t("rrm.periodNote")}
        </p>
      </section>

      {startError && (
        <div
          className="border rounded-lg p-4 mb-6 flex gap-3"
          style={{ borderColor: "var(--red)", backgroundColor: "rgba(255,68,68,0.08)" }}
        >
          <AlertTriangle className="w-5 h-5 shrink-0" style={{ color: "var(--red)" }} />
          <div>
            <p className="text-sm font-semibold" style={{ color: "var(--red)" }}>{t("hangap.startFailed")}</p>
            <p className="text-sm mt-1" style={{ color: "var(--text-primary)" }}>{startError}</p>
          </div>
        </div>
      )}

      {conflict && (
        <div
          className="border rounded-lg p-4 mb-6 flex gap-3"
          style={{ borderColor: "var(--yellow)", backgroundColor: "rgba(255,215,0,0.08)" }}
        >
          <AlertTriangle className="w-5 h-5 shrink-0" style={{ color: "var(--yellow)" }} />
          <div>
            <p className="text-sm font-semibold" style={{ color: "var(--yellow)" }}>{t("hangap.conflictTitle")}</p>
            <p className="text-sm mt-1" style={{ color: "var(--text-primary)" }}>
              {t("hangap.conflictNote", { msg: conflict })}
            </p>
          </div>
        </div>
      )}

      {running && job && (
        <section className="border rounded-lg p-4 mb-6" style={cardStyle}>
          <div className="flex items-center gap-3">
            <RefreshCw className="w-4 h-4 animate-spin" style={{ color: "var(--cyan)" }} />
            <span className="text-sm" style={{ color: "var(--text-primary)" }}>
              {PHASE_LABELS[job.phase] ? t(PHASE_LABELS[job.phase]) : job.phase}
            </span>
            <span className="text-sm font-mono" style={{ color: "var(--text-secondary)" }}>
              {t("hangap.elapsed", { n: elapsedSec ?? 0 })}
            </span>
            {job.started_at && (
              <span className="text-xs" style={{ color: "var(--text-muted)" }}>
                {t("hangap.startedAt", { time: toLocalString(job.started_at, timezone) })}
              </span>
            )}
          </div>
          {pollStopped && (
            <p className="text-xs mt-2" style={{ color: "var(--yellow)" }}>
              {t("hangap.pollStopped", { n: Math.floor(POLL_LIMIT_MS / 60000) })}
            </p>
          )}
        </section>
      )}

      {job?.status === "failed" && (
        <section
          className="border rounded-lg p-4 mb-6 flex gap-3"
          style={{ borderColor: "var(--red)", backgroundColor: "rgba(255,68,68,0.08)" }}
        >
          <AlertTriangle className="w-6 h-6 shrink-0" style={{ color: "var(--red)" }} />
          <div>
            <p className="text-base font-semibold" style={{ color: "var(--red)" }}>
              {t("rrm.failedTitle")}
            </p>
            <p className="text-sm mt-2 whitespace-pre-wrap" style={{ color: "var(--text-primary)" }}>
              {job.error ?? t("hangap.noErrorRecorded")}
            </p>
            <p className="text-xs mt-2" style={{ color: "var(--text-muted)" }}>
              {t("rrm.failedNote")}
            </p>
          </div>
        </section>
      )}

      {/* 警告は結果より上に出す */}
      {job && !viewingSaved && <Warnings warnings={job.warnings} />}

      {viewingSaved && (
        <SavedResultView row={viewingSaved} onClose={() => setViewingSaved(null)} />
      )}

      {!viewingSaved && result && job?.status === "done" && (
        <>
          <ResultView result={result} source={{ kind: "job", jobId: job.job_id }} />
          {job.finished_at && (
            <p className="text-xs font-mono text-right mb-4" style={{ color: "var(--text-muted)" }}>
              {t("hangap.finishedAt", { time: toLocalString(job.finished_at, timezone) })}
            </p>
          )}
        </>
      )}

      {!jobId && !startError && !viewingSaved && (
        <div
          className="border rounded-lg py-16 text-center text-sm"
          style={{ ...cardStyle, color: "var(--text-muted)" }}
        >
          {t("rrm.emptyHint")}
        </div>
      )}

      <SavedResults
        doneJobId={doneJobId}
        viewingName={viewingSaved?.name ?? null}
        onView={setViewingSaved}
      />
    </main>
  );
}
