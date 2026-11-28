"use client";

/**
 * 仮名化の復元（再識別）。
 *
 * 加工・統合したあとのファイルは利用者の手元にあるので、復元はアップロードで行う。
 * サーバは一時ディレクトリで処理し、処理後に削除する（`data/` には保存しない）。
 *
 * **復元後のファイルは実名を含む。** 導線のすぐ隣に必ずその注意書きを出す。
 */

import { AlertTriangle, RotateCcw, Upload, X } from "lucide-react";
import { useRef, useState } from "react";
import useSWR from "swr";
import {
  fetchPseudonymizeLimits,
  restorePseudonymized,
  RESTORE_COUNT_LABELS,
  RESTORE_MAX_UPLOAD_BYTES,
  RESTORE_RESIDUAL_LABELS,
  RestoreReport,
} from "@/lib/api";
import { useMask } from "@/app/providers";
import { useI18n } from "@/app/i18n";

const DEFAULT_EXTENSIONS = [".csv", ".tsv", ".json", ".txt", ".md", ".log", ".xlsx"];

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export default function RestorePanel() {
  const { masked } = useMask();
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [noTime, setNoTime] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [report, setReport] = useState<RestoreReport | null>(null);
  const [savedName, setSavedName] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const { data: limits } = useSWR("pseudonymize-limits", fetchPseudonymizeLimits);
  const maxBytes = limits?.restore_max_upload_bytes ?? RESTORE_MAX_UPLOAD_BYTES;
  const maxFiles = limits?.restore_max_files ?? 50;
  const extensions = limits?.restore_extensions ?? DEFAULT_EXTENSIONS;

  const totalBytes = files.reduce((sum, f) => sum + f.size, 0);
  const tooBig = totalBytes > maxBytes;
  const tooMany = files.length > maxFiles;
  const canSubmit = files.length > 0 && !tooBig && !tooMany && !busy && !masked;

  const pickFiles = (list: FileList | null) => {
    setFiles(list ? Array.from(list) : []);
    setReport(null);
    setSavedName(null);
    setError(null);
  };

  const clearFiles = () => {
    if (inputRef.current) inputRef.current.value = "";
    pickFiles(null);
  };

  const handleRestore = async () => {
    setBusy(true);
    setError(null);
    setReport(null);
    setSavedName(null);
    try {
      const result = await restorePseudonymized(files, noTime);
      setReport(result.report);
      setSavedName(result.filename);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("restore.failed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="border rounded-lg mb-4"
      style={{ borderColor: "var(--border-cyan)", backgroundColor: "var(--bg-card)" }}
    >
      <button
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center gap-2 px-4 py-2.5 text-sm font-mono"
        style={{ color: "var(--yellow)" }}
      >
        <RotateCcw className="w-4 h-4" />
        {t("restore.title")}
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>
          {t("restore.subtitle")}
        </span>
        <span className="ml-auto text-xs" style={{ color: "var(--text-muted)" }}>
          {open ? "▲" : "▼"}
        </span>
      </button>

      {open && (
        <div className="px-4 pb-4 space-y-3">
          {/* 実名が戻ることを、操作するボタンと同じ視界に置く */}
          <p
            className="text-xs leading-relaxed px-3 py-2 rounded border"
            style={{
              color: "var(--yellow)",
              borderColor: "var(--yellow)",
              backgroundColor: "rgba(255,204,0,0.08)",
            }}
          >
            <AlertTriangle className="w-3.5 h-3.5 inline-block mr-1 -mt-0.5" />
            {t("restore.notice")}
          </p>

          <div className="flex items-center gap-3 flex-wrap">
            <input
              ref={inputRef}
              type="file"
              multiple
              accept={extensions.join(",")}
              onChange={(e) => pickFiles(e.target.files)}
              className="text-xs font-mono"
              style={{ color: "var(--text-secondary)" }}
            />
            {files.length > 0 && (
              <button
                onClick={clearFiles}
                className="flex items-center gap-1 text-xs px-2 py-1 border rounded"
                style={{ borderColor: "var(--chart-grid)", color: "var(--text-muted)" }}
              >
                <X className="w-3 h-3" />
                {t("restore.clear")}
              </button>
            )}
          </div>

          {files.length > 0 && (
            <p className="text-xs font-mono" style={{ color: "var(--text-secondary)" }}>
              {t("restore.fileSummary", { n: files.length, size: formatSize(totalBytes) })}
              {tooBig && (
                <span style={{ color: "var(--red)" }}>
                  {" "}{t("restore.tooBig", { size: formatSize(maxBytes) })}
                </span>
              )}
              {tooMany && (
                <span style={{ color: "var(--red)" }}>
                  {" "}{t("restore.tooMany", { n: maxFiles })}
                </span>
              )}
            </p>
          )}

          <div className="flex items-center gap-4 flex-wrap">
            <label
              className="flex items-center gap-1.5 text-xs font-mono cursor-pointer"
              style={{ color: "var(--text-secondary)" }}
            >
              <input
                type="checkbox"
                checked={noTime}
                onChange={(e) => setNoTime(e.target.checked)}
              />
              {t("restore.noTime")}
            </label>
            <button
              onClick={handleRestore}
              disabled={!canSubmit}
              title={masked ? t("mask.downloadDisabled") : undefined}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded border text-sm font-mono transition-all disabled:opacity-40"
              style={{
                borderColor: "var(--yellow)",
                color: "var(--yellow)",
                backgroundColor: "rgba(255,204,0,0.08)",
              }}
            >
              <Upload className={`w-4 h-4 ${busy ? "animate-pulse" : ""}`} />
              {busy ? t("restore.busy") : t("restore.run")}
            </button>
          </div>

          {masked && (
            <p className="text-xs" style={{ color: "var(--yellow)" }}>
              {t("restore.maskedNote")}
            </p>
          )}

          <p className="text-xs leading-relaxed" style={{ color: "var(--text-muted)" }}>
            {t("restore.limitsNotice")}
            {" "}{t("restore.notStored")}
            {" "}{t("restore.formats", { formats: extensions.join(" / ") })}
          </p>

          {error && (
            <p
              className="text-xs font-mono whitespace-pre-wrap"
              style={{ color: "var(--red)" }}
            >
              {error}
            </p>
          )}

          {report && <RestoreReportView report={report} savedName={savedName} />}
        </div>
      )}
    </div>
  );
}

/**
 * 置換件数・残存の種類の表示名。辞書にある種類は翻訳し、無い種類（バックエンドで
 * 増えたもの）は api.ts の日本語ラベル、それも無ければキーをそのまま出す。
 */
function restoreLabel(
  t: (key: string) => string, prefix: string, kind: string, fallback: Record<string, string>,
): string {
  const key = `${prefix}${kind}`;
  const label = t(key);
  return label !== key ? label : fallback[kind] ?? kind;
}

/** 復元レポート。「戻ったつもりで戻っていない」を防ぐため、件数と残存を必ず出す。 */
function RestoreReportView({
  report,
  savedName,
}: {
  report: RestoreReport;
  savedName: string | null;
}) {
  const { t } = useI18n();
  const entries = Object.entries(report.counts).sort((a, b) => b[1] - a[1]);
  return (
    <div
      className="border rounded px-3 py-2 space-y-2"
      style={{ borderColor: "var(--chart-grid)" }}
    >
      {savedName && (
        <p className="text-xs font-mono" style={{ color: "var(--green)" }}>
          {t("restore.downloaded", { name: savedName })}
        </p>
      )}
      <div>
        <p className="text-xs font-mono mb-1" style={{ color: "var(--text-secondary)" }}>
          {t("restore.counts")}
        </p>
        {entries.length === 0 ? (
          <p className="text-xs font-mono" style={{ color: "var(--yellow)" }}>
            {t("restore.noReplacements")}
          </p>
        ) : (
          <ul className="text-xs font-mono grid grid-cols-2 sm:grid-cols-3 gap-x-4">
            {entries.map(([key, count]) => (
              <li key={key} style={{ color: "var(--text-secondary)" }}>
                {restoreLabel(t, "restore.count.", key, RESTORE_COUNT_LABELS)}: {count}
              </li>
            ))}
          </ul>
        )}
      </div>

      {report.residual_total > 0 && (
        <div>
          <p className="text-xs font-mono" style={{ color: "var(--yellow)" }}>
            <AlertTriangle className="w-3.5 h-3.5 inline-block mr-1 -mt-0.5" />
            {t("restore.residual", { n: report.residual_total })}
          </p>
          <ul className="text-xs font-mono mt-1 space-y-0.5">
            {report.files.flatMap((file) =>
              file.residuals.map((group, i) => (
                <li key={`${file.filename}-${i}`} style={{ color: "var(--text-muted)" }}>
                  {file.filename}: {restoreLabel(t, "restore.residualKind.", group.kind, RESTORE_RESIDUAL_LABELS)}{" "}
                  {t("common.count", { n: group.count })}
                  {group.sheet && t("restore.sheet", { sheet: group.sheet })}
                  {group.column && t("restore.column", { column: group.column })}
                  {group.rows.length > 0 && t("restore.rows", { rows: group.rows.join(", ") })}
                </li>
              )),
            )}
          </ul>
        </div>
      )}
    </div>
  );
}
