"use client";

import {
  AlertTriangle, Archive, BarChart3, ChevronDown, Clock, Download, Eye,
  Play, RefreshCw, ShieldCheck, Trash2, X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import {
  deleteFloorPeakSavedResult, downloadPseudonymized, fetchFloorPeakJob,
  fetchFloorPeakLogSites, fetchFloorPeakResult, fetchFloorPeakSavedResults,
  fetchFloorPeakSavedRows, fetchSiteAps, getFloorPeakDownloadUrl,
  getPseudonymizedResultUrl, startFloorPeakAnalysis,
  FloorPeakAnalyzeBody, FloorPeakJob, FloorPeakMeta, FloorPeakPhase, FloorPeakResult,
  FloorPeakRow, FloorPeakSavedResult, HangapLogSite, HangapLogSites,
} from "@/lib/api";
import DataTable, { DataTableColumn } from "@/app/components/DataTable";
import FloorPeakChart from "@/app/components/FloorPeakChart";
import DownloadLink from "@/app/components/DownloadLink";
import { ColumnKind } from "@/lib/tableSort";
import { toLocalString } from "@/lib/time";
import { useTimezone, useMask } from "@/app/providers";
import { prefetchForMask } from "@/lib/mask";
import { useI18n } from "@/app/i18n";
import { flag } from "@/lib/m3e";

type TFn = ReturnType<typeof useI18n>["t"];

const PHASE_LABELS: Record<FloorPeakPhase, string> = {
  loading: "hangap.phase.loading",
  peak: "floorpeak.phase.peak",
  floors: "floorpeak.phase.floors",
  writing: "hangap.phase.writing",
};

const POLL_INTERVAL_MS = 2000;
/** ポーリングを続ける上限。これを過ぎたら止めて「状態を再取得」を出す */
const POLL_LIMIT_MS = 15 * 60 * 1000;
/** 画面を離れて戻ってきたときに実行中のジョブを拾うためのキー */
const JOB_STORAGE_KEY = "floorpeak:job_id";

/** 期間のプリセット（値を入れるだけで自動実行はしない） */
const PRESETS = [
  { label: "hangap.preset.1h", hours: 1 },
  { label: "hangap.preset.6h", hours: 6 },
  { label: "hangap.preset.24h", hours: 24 },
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

/** 「12 分」「1.5 時間」。ずれは必ず人が読める形で出す */
function formatOffset(seconds: number | null | undefined, t: TFn): string {
  if (seconds === null || seconds === undefined) return "-";
  if (seconds < 60) return t("floorpeak.offset.sec", { n: Math.round(seconds) });
  if (seconds < 3600) return t("floorpeak.offset.min", { n: Math.round(seconds / 60) });
  return t("floorpeak.offset.hour", { n: (seconds / 3600).toFixed(1) });
}

const siteLabel = (site: HangapLogSite) => site.site_name || site.site_id;

function siteDetail(site: HangapLogSite, t: TFn): string {
  const range = formatDataRange([site.first, site.last]);
  return t("hangap.apCount", { n: site.ap_count }) + (range ? ` / ${range}` : "");
}

/**
 * 対象サイトの選択。**単一選択・未選択では実行できない。**
 * 「すべてのサイト」は選択肢に置かない（複数サイトを混ぜると
 * 「サイト全体のピーク」が定義できない）。
 */
function SiteSelect({
  sites, loading, value, onChange, onRefresh,
}: {
  sites: HangapLogSite[] | undefined;
  loading: boolean;
  value: string | null;
  onChange: (next: string) => void;
  onRefresh: () => void;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const list = sites ?? [];
  const selected = list.find((s) => s.site_id === value);
  const summary = value === null
    ? t("hangap.selectPrompt")
    : selected ? siteLabel(selected) : value;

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
          borderColor: value === null ? "var(--yellow)" : "var(--chart-grid)",
          backgroundColor: "var(--bg-primary)",
          color: value === null ? "var(--text-muted)" : "var(--text-primary)",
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
                {t("floorpeak.siteListNote")}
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

            {list.length === 0 && (
              <p className="px-2 py-3 text-xs" style={{ color: "var(--text-muted)" }}>
                {loading ? t("common.loading") : t("hangap.noSitesInLog")}
              </p>
            )}

            {list.map((site) => {
              const active = site.site_id === value;
              return (
                <button
                  key={site.site_id}
                  onClick={() => { onChange(site.site_id); setOpen(false); }}
                  className="w-full text-left px-2 py-1.5 mb-1 rounded border text-xs"
                  style={
                    active
                      ? { borderColor: "var(--cyan)", backgroundColor: "rgba(0,212,255,0.08)" }
                      : { borderColor: "var(--chart-grid)" }
                  }
                >
                  <span className="block truncate" style={{ color: "var(--text-primary)" }}>
                    {siteLabel(site)}
                  </span>
                  <span className="block text-[10px] font-mono" style={{ color: "var(--text-muted)" }}>
                    {siteDetail(site, t)}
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

/**
 * 分析条件。**グラフの横に常時出す。**
 * 「いつの・どこの・何の値か」がグラフ単体で分かることがこのパネルの目的なので、
 * 折りたたまない。
 */
function ConditionPanel({ meta }: { meta: FloorPeakMeta }) {
  const { t } = useI18n();
  const unset = t("floorpeak.cond.unset");
  const window = meta.requested_at
    ? t("floorpeak.cond.atWindow", { at: meta.requested_at })
    : `${meta.window_start ?? unset} 〜 ${meta.window_end ?? unset}`;
  const how = meta.selected_by === "auto"
    ? t("floorpeak.cond.auto")
    : t("floorpeak.cond.nearest");
  const rows: [string, string][] = [
    [t("floorpeak.cond.site"), meta.site_label || meta.site_name || meta.site_id],
    [t("floorpeak.cond.window"), window],
    [t("floorpeak.cond.peakTime"), `${meta.peak_time ?? "-"}（${how}）`],
    [t("floorpeak.cond.sampleRange"), `${meta.peak_sample_first ?? "-"} 〜 ${meta.peak_sample_last ?? "-"}`],
    [t("floorpeak.cond.totalClients"), t("floorpeak.cond.clientsValue", { n: meta.peak_total_clients })],
    [
      t("floorpeak.cond.bucket"),
      t("hangap.info.seconds", { n: meta.bucket_seconds ?? "-" }) + (meta.bucket_seconds_estimated === false ? t("floorpeak.cond.bucketDefault") : ""),
    ],
    [
      t("floorpeak.cond.floorSource"),
      meta.floormap_file
        ? t("floorpeak.cond.floorSourceValue", { file: meta.floormap_file, ts: meta.floormap_timestamp ?? "-", offset: formatOffset(meta.floormap_offset_seconds, t) })
        : t("floorpeak.cond.floorSourceNone"),
    ],
    [t("floorpeak.cond.apFloors"), t("floorpeak.cond.apFloorsValue", { aps: meta.ap_count, floors: meta.floor_count })],
    ...(meta.floor_resolution_notes && meta.floor_resolution_notes.length > 0
      ? ([[t("floorpeak.cond.notes"), meta.floor_resolution_notes.join(" / ")]] as [string, string][])
      : []),
  ];
  return (
    <div className="border rounded-lg p-4" style={cardStyle}>
      <p className="text-xs mb-3" style={{ color: "var(--text-muted)" }}>{t("hangap.conditions")}</p>
      <dl className="grid grid-cols-1 gap-y-1.5 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex gap-3">
            <dt className="shrink-0 w-36" style={{ color: "var(--text-muted)" }}>{label}</dt>
            <dd className="font-mono text-xs pt-0.5 break-all" style={{ color: "var(--text-primary)" }}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** 10 列それぞれの型。DataTable のソート・フィルタに使う（列自体は API の columns をそのまま使う） */
const FLOORPEAK_COLUMN_KIND: Record<string, ColumnKind> = {
  ap_name: "text",
  mac: "text",
  model: "enum",
  num_clients: "number",
  status: "enum",
  map_id: "text",
  map_name: "enum",
  x_m: "number",
  y_m: "number",
  rank_in_floor: "number",
};

/**
 * 結果テーブル（選択中フロア・トップ N の範囲）。グラフと同じ `shown` を使う
 * （フロア選択・トップ N の切り出しは ResultView 側で行う）。
 * ソート・フィルタは表示専用で、ダウンロード（xlsx / csv）の内容には影響しない。
 */
function FloorPeakResultTable({ rows, columns }: { rows: FloorPeakRow[]; columns: string[] }) {
  const { t } = useI18n();
  const tableColumns: DataTableColumn<FloorPeakRow>[] = useMemo(
    () =>
      columns.map((c) => ({
        key: c,
        label: c,
        kind: FLOORPEAK_COLUMN_KIND[c] ?? "text",
        getValue: (row: FloorPeakRow) => (row as unknown as Record<string, unknown>)[c],
      })),
    [columns]
  );

  return (
    <section className="border rounded-lg p-4" style={cardStyle}>
      <p className="text-xs mb-3" style={{ color: "var(--cyan)" }}>
        {t("floorpeak.detail", { n: rows.length })}
      </p>
      <DataTable
        columns={tableColumns}
        rows={rows}
        rowKey={(row, i) => `${row.mac}/${i}`}
      />
    </section>
  );
}

/**
 * 結果の表示。**分析直後と保存済み結果で同じコンポーネントを使う**
 * （別実装を作らないこと）。フロアの選択とトップ N の切り出しはここで行う
 * （バックエンドはサイトの全 AP 行を返す）。
 */
function ResultView({
  result, source,
}: {
  result: FloorPeakResult;
  source: { kind: "job"; jobId: string } | { kind: "saved"; name: string };
}) {
  const { t } = useI18n();
  const meta = result.meta;
  const floors = meta.floors ?? [];
  const [floor, setFloor] = useState<string>(meta.default_floor ?? floors[0]?.map_name ?? "");

  useEffect(() => {
    setFloor(meta.default_floor ?? floors[0]?.map_name ?? "");
    // 結果が入れ替わったらフロアの選択も作り直す
  }, [meta.default_floor, result.job_id, result.name]); // eslint-disable-line react-hooks/exhaustive-deps

  const topN = meta.top_n ?? 20;
  const shown: FloorPeakRow[] = useMemo(
    () =>
      result.rows
        .filter((r) => r.map_name === floor)
        .sort((a, b) => a.rank_in_floor - b.rank_in_floor)
        .slice(0, topN),
    [result.rows, floor, topN]
  );
  const floorTotal = floors.find((f) => f.map_name === floor);
  const linkStyle = { borderColor: "var(--border-cyan)", color: "var(--cyan)" };

  return (
    <>
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 mb-4">
        <ConditionPanel meta={meta} />
        <div className="lg:col-span-2 flex flex-col gap-4">
          <div className="border rounded-lg p-4" style={cardStyle}>
            <div className="flex flex-wrap items-center gap-3">
              <label className="text-xs" style={{ color: "var(--text-muted)" }}>
                {t("floorpeak.floor")}
                <select
                  value={floor}
                  onChange={(e) => setFloor(e.target.value)}
                  className="block mt-1 px-2 py-1.5 rounded border text-sm w-64"
                  style={{
                    borderColor: "var(--chart-grid)",
                    backgroundColor: "var(--bg-primary)",
                    color: "var(--text-primary)",
                  }}
                >
                  {floors.map((f) => (
                    <option key={f.map_name} value={f.map_name}>
                      {t("floorpeak.floorOption", { name: f.map_name, aps: f.ap_count, clients: f.num_clients })}
                    </option>
                  ))}
                </select>
              </label>
              <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
                {t("floorpeak.topN", { n: topN })}
                {floorTotal && floorTotal.ap_count > topN
                  ? t("floorpeak.topOf", { total: floorTotal.ap_count, n: shown.length })
                  : t("floorpeak.allOf", { n: shown.length })}
              </span>
              <div className="ml-auto flex items-center gap-2">
                {(["xlsx", "csv"] as const).map((format) => (
                  <DownloadLink
                    key={format}
                    href={getFloorPeakDownloadUrl(source, format, floor)}
                    className="flex items-center gap-1 px-2 py-1 border rounded text-xs"
                    style={linkStyle}
                  >
                    <Download className="w-3.5 h-3.5" />
                    {format}
                  </DownloadLink>
                ))}
              </div>
            </div>
            <p className="text-[10px] mt-2" style={{ color: "var(--text-muted)" }}>
              {t("floorpeak.xlsxNote")}
            </p>
          </div>

          <FloorPeakChart rows={shown} meta={meta} />
        </div>
      </div>

      <FloorPeakResultTable rows={shown} columns={result.columns} />
    </>
  );
}

/** 保存済み結果の表示（過去の結果であることが分かる帯を必ず上に出す） */
function SavedResultView({ row, onClose }: { row: FloorPeakSavedResult; onClose: () => void }) {
  const { timezone } = useTimezone();
  const { t } = useI18n();
  const savedAt = row.saved_at ? toLocalString(row.saved_at, timezone) : row.name;
  const { data, error, isLoading } = useSWR<FloorPeakResult>(
    ["floorpeak-saved-rows", row.name],
    () => fetchFloorPeakSavedRows(row.name)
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
  onView: (row: FloorPeakSavedResult | null) => void;
}) {
  const { timezone } = useTimezone();
  const { masked } = useMask();
  const { t } = useI18n();
  const [deleting, setDeleting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pseudonymizing, setPseudonymizing] = useState<string | null>(null);

  const { data, isLoading, mutate } = useSWR<FloorPeakSavedResult[]>(
    "floorpeak-saved-results",
    fetchFloorPeakSavedResults
  );

  useEffect(() => {
    if (doneJobId) mutate();
  }, [doneJobId, mutate]);

  // 仮名化ダウンロードは csv のみ。xlsx は自由記述にサイト名・時刻が入るため対象外
  // （hangap/page.tsx の同名ハンドラと同じ設計。新しい設計をしない）。
  const handlePseudonymize = async (row: FloorPeakSavedResult) => {
    setPseudonymizing(row.name);
    setError(null);
    try {
      await downloadPseudonymized(getPseudonymizedResultUrl(row.name, "floorpeak"), `${row.name}.csv`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPseudonymizing(null);
    }
  };

  const handleDelete = async (row: FloorPeakSavedResult) => {
    const when = row.saved_at ? toLocalString(row.saved_at, timezone) : row.name;
    if (!window.confirm(t("hangap.saved.confirmDelete", { when }))) {
      return;
    }
    setDeleting(row.name);
    setError(null);
    try {
      await deleteFloorPeakSavedResult(row.name);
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
                  t("floorpeak.saved.col.peakTime"),
                  t("floorpeak.saved.col.totalClients"),
                  t("floorpeak.saved.col.floors"),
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
                    {row.site_name || row.site_id}
                  </td>
                  <td className="py-2.5 px-3 whitespace-nowrap font-mono text-xs" style={{ color: "var(--text-secondary)" }}>
                    {row.peak_time ?? "-"}
                    <span className="ml-1" style={{ color: "var(--text-muted)" }}>
                      ({row.selected_by})
                    </span>
                  </td>
                  <td className="py-2.5 px-3 font-mono text-xs" style={{ color: "var(--cyan)" }}>
                    {row.peak_total_clients}
                  </td>
                  <td className="py-2.5 px-3 font-mono text-xs" style={{ color: "var(--text-secondary)" }}>
                    {row.floor_count}
                  </td>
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
                          href={getFloorPeakDownloadUrl({ kind: "saved", name: row.name }, format)}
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

export default function FloorPeakPage() {
  const { timezone } = useTimezone();
  const { masked } = useMask();
  const { t } = useI18n();

  const [site, setSite] = useState<string | null>(null);
  /** "window": 期間からピークを自動選択 / "at": 時点を手動指定 */
  const [mode, setMode] = useState<"window" | "at">("window");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [at, setAt] = useState("");

  const [jobId, setJobId] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<string | null>(null);
  const [pollStopped, setPollStopped] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  const [viewingSaved, setViewingSaved] = useState<FloorPeakSavedResult | null>(null);

  const {
    data: logSites, isLoading: sitesLoading, error: sitesError, mutate: mutateSites,
  } = useSWR<HangapLogSites>("floorpeak-log-sites", () => fetchFloorPeakLogSites());

  // 選択肢が 1 つしかない環境では、利用者が意識せずに済むよう自動で選択済みにする
  useEffect(() => {
    if (site !== null || !logSites) return;
    if (logSites.sites.length === 1) setSite(logSites.sites[0].site_id);
  }, [logSites, site]);

  // マスク ON 中のみ: 選択されたサイトの AP 一覧を先行取得し、警告文（自由文）に
  // 出てくる AP 名をあらかじめ採番しておく。取りこぼし（一覧に無い AP 名）は残る。
  useEffect(() => {
    if (!masked || !site) return;
    prefetchForMask(() => fetchSiteAps(site));
  }, [masked, site]);

  useEffect(() => {
    const saved = window.localStorage.getItem(JOB_STORAGE_KEY);
    if (saved) setJobId(saved);
  }, []);

  /**
   * ジョブの監視。**SWR の refreshInterval は使わない**
   * （毎秒再レンダーする画面ではポーリング用タイマーが張り直され続けて発火しない）。
   */
  const [job, setJob] = useState<FloorPeakJob | null | undefined>(undefined);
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
        const state = await fetchFloorPeakJob(jobId);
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
  const { data: result } = useSWR<FloorPeakResult>(
    doneJobId ? ["floorpeak-result", doneJobId] : null,
    () => fetchFloorPeakResult(doneJobId as string)
  );

  const handleRun = async () => {
    setStarting(true);
    setStartError(null);
    setConflict(null);
    setViewingSaved(null);  // 新しい分析を始めたら保存済み結果の表示はやめる
    try {
      if (!site) return;
      const body: FloorPeakAnalyzeBody = { site };
      // datetime-local の値（"2026-08-15T20:00"）は API がそのまま受け付ける
      // ISO8601（TZ なし）。**変換を挟まないこと。** ログの時刻は naive なので、
      // UTC などへ直すと窓がずれる。
      if (mode === "at") {
        if (at.trim()) body.at = at.trim();
      } else {
        if (from.trim()) body.from = from.trim();
        if (to.trim()) body.to = to.trim();
      }
      const started = await startFloorPeakAnalysis(body);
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
  /** 対象サイトを選ぶまで分析は実行できない（単一指定が必須） */
  const siteReady = site !== null;

  return (
    <main className="min-h-screen p-6">
      <header className="flex items-center justify-between mb-8">
        <div className="flex items-center gap-2">
          <BarChart3 className="w-5 h-5" style={{ color: "var(--cyan)" }} />
          <h1 className="m3-page-title">
            Floor Peak
          </h1>
        </div>
        <div className="flex items-center gap-2 flex-nowrap">
          <p className="text-xs mr-2 whitespace-nowrap" style={{ color: "var(--text-muted)" }}>
            {t("floorpeak.subtitle")}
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
            {t("floorpeak.siteRequired")}
            <SiteSelect
              sites={logSites?.sites}
              loading={sitesLoading}
              value={site}
              onChange={setSite}
              onRefresh={() => mutateSites(fetchFloorPeakLogSites(true))}
            />
          </label>

          <div className="text-xs" style={{ color: "var(--text-muted)" }}>
            {t("floorpeak.mode")}
            <div className="flex gap-1 mt-1">
              {([
                ["window", t("floorpeak.mode.window")],
                ["at", t("floorpeak.mode.at")],
              ] as const).map(([value, label]) => (
                <button
                  key={value}
                  onClick={() => setMode(value)}
                  className="px-3 py-1.5 rounded border text-xs"
                  style={
                    mode === value
                      ? { borderColor: "var(--cyan)", color: "var(--cyan)", backgroundColor: "rgba(0,212,255,0.08)" }
                      : { borderColor: "var(--chart-grid)", color: "var(--text-secondary)" }
                  }
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {mode === "window" ? (
            <>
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
            </>
          ) : (
            <label className="text-xs" style={{ color: "var(--text-muted)" }}>
              {t("floorpeak.at")}
              <input
                type="datetime-local" step={60} value={at}
                onChange={(e) => setAt(e.target.value)}
                className="block mt-1 px-2 py-1.5 rounded border text-sm w-56 font-mono"
                style={inputStyle}
              />
            </label>
          )}

          <button
            onClick={handleRun}
            disabled={running || starting || !siteReady}
            className="flex items-center gap-2 px-4 py-2 border rounded-lg text-sm transition-all disabled:opacity-40"
            style={btnStyle}
            title={siteReady ? undefined : t("hangap.selectSiteTitle")}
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
        {!siteReady && !sitesError && (
          <p className="text-xs mt-2" style={{ color: "var(--yellow)" }}>
            {t("floorpeak.selectSiteHint")}
          </p>
        )}

        {mode === "window" && (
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
        )}

        <p className="text-xs mt-2" style={{ color: "var(--text-muted)" }}>
          {mode === "window"
            ? t("floorpeak.windowNote")
            : t("floorpeak.atNote")}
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
              {t("floorpeak.failedTitle")}
            </p>
            <p className="text-sm mt-2 whitespace-pre-wrap" style={{ color: "var(--text-primary)" }}>
              {job.error ?? t("hangap.noErrorRecorded")}
            </p>
            <p className="text-xs mt-2" style={{ color: "var(--text-muted)" }}>
              {t("floorpeak.failedNote")}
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
          {t("floorpeak.emptyHint")}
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
