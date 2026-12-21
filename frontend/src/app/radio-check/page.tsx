"use client";

/**
 * Radio Stuck Check（47番で Packet Capture から改名。バックエンドは /api/pcap のまま）。
 *
 * タブは 2 つ:
 * - 単発キャプチャ（42〜46番）: 以下の要件1・要件2
 * - 再起動ループ検証（47番）: app/components/RadioLoopTab.tsx
 *
 * - 要件1: サイトの全 AP にキャプチャを打ち、AP（無線）ごとの件数と判定を出す
 * - 要件2: 最大 7 日前までの 1 時間単位の時間帯に 5GHz の端末が 1 台もつながらなかった AP を、Mist の
 *   クライアントセッションの記録で候補に出し（50番）、選んだ AP だけにキャプチャを打つ
 *
 * 書き込み系（起動・キャンセル・削除・トークン登録／削除）は、サイドバーの管理パスワード（X-Settings-Key）を
 * 付けて送る（lib/api.ts）。マスク ON のときも、キャプチャの対象 MAC は実際の値を送る必要があるので、
 * 候補の実 MAC は fetchPcapCandidates の realMacs から取り、画面には出さない。
 */

import { ChevronDown, Loader2, RefreshCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import DataTable, { DataTableColumn } from "@/app/components/DataTable";
import DownloadLink from "@/app/components/DownloadLink";
import SiteDropdown, { SiteListState } from "@/app/components/SiteDropdown";
import RadioLoopTab from "@/app/components/RadioLoopTab";
import SiteListError from "@/app/components/SiteListError";
import { useI18n } from "@/app/i18n";
import { useMask, useTimezone } from "@/app/providers";
import {
  ApiError,
  cancelPcapRun,
  deletePcapCaptureToken,
  deletePcapRun,
  fetchPcapCandidates,
  fetchPcapCaptureToken,
  fetchPcapResult,
  fetchPcapRun,
  fetchLoopsStatus,
  fetchPcapRuns,
  fetchSites,
  getPcapFileUrl,
  PcapCandidateItem,
  PcapCandidates,
  PcapResultRow,
  PcapRunInfo,
  setPcapCaptureToken,
  SiteInfo,
  startPcapRun,
} from "@/lib/api";
import {
  abortText,
  groupErrorText,
  authErrorKey,
  CANDIDATE_LABEL_KEYS,
  candidateRange,
  CANDIDATE_PRESETS,
  CandidatePreset,
  CandidateVerdict,
  defaultChecked,
  fromZonedHour,
  LOOKBACK_DAYS,
  presetRange,
  rangeErrorKey,
  toZonedHour,
  ZonedHour,
  isRunActive,
  reasonText,
  verdictStyle,
} from "@/lib/pcap";
import { isAlertStop, LOOP_ACK_EVENT, LOOP_ACK_STORAGE_KEY } from "@/lib/radioLoop";
import { getSettingsKey, SETTINGS_KEY_EVENT } from "@/lib/settingsKey";
import { useFeatures } from "@/app/components/FeaturesContext";
import { toLocalDateTimeShort, toLocalString } from "@/lib/time";

type TFn = (key: string, params?: Record<string, string | number>) => string;

const cardStyle = { borderColor: "var(--border-cyan)", backgroundColor: "var(--bg-card)" };
const inputStyle = {
  borderColor: "var(--chart-grid)",
  backgroundColor: "var(--bg-primary)",
  color: "var(--text-primary)",
};
const buttonStyle = { borderColor: "var(--border-cyan)", color: "var(--cyan)" };

const SECONDS_DEFAULT = 10;
const SECONDS_MIN = 3;
const SECONDS_MAX = 30;
/** バックエンドの GROUP_OVERHEAD_SECONDS と同じ（開始前の目安表示に使う） */
const GROUP_OVERHEAD_SECONDS = 5;
/** バックエンドの BREAKDOWN_KEYS（pcap/analysis.py）と同じ並び */
const BREAKDOWN_ORDER = [
  "beacon", "probe_req", "probe_resp", "auth", "assoc", "deauth", "disassoc",
  "action", "mgmt_other", "control", "data",
];

/** API のエラーを、何が足りないかが分かる言葉にする */
function errorText(e: unknown, t: TFn): string {
  if (e instanceof ApiError) {
    if (e.code === "loop_running") return t("pcap.block.loopRunning");
    const key = authErrorKey(e.status);
    return key ? `${t(key)}（${e.message}）` : e.message;
  }
  return e instanceof Error ? e.message : String(e);
}

function useSettingsKeyPresent(): boolean {
  const [present, setPresent] = useState(false);
  useEffect(() => {
    const update = () => setPresent(getSettingsKey() !== "");
    update();
    window.addEventListener(SETTINGS_KEY_EVENT, update);
    return () => window.removeEventListener(SETTINGS_KEY_EVENT, update);
  }, []);
  return present;
}

function Notice({ kind, children }: { kind: "error" | "info" | "ok"; children: React.ReactNode }) {
  const color = kind === "error" ? "var(--red)" : kind === "ok" ? "var(--green)" : "var(--text-secondary)";
  return (
    <p className="text-xs mt-2 whitespace-pre-wrap" style={{ color }} role={kind === "error" ? "alert" : undefined}>
      {children}
    </p>
  );
}

function VerdictBadge({ verdict, reason }: { verdict: string; reason?: string | null }) {
  const { t } = useI18n();
  const st = verdictStyle(verdict);
  if (!st.labelKey || !st.color) return <span style={{ color: "var(--text-muted)" }}>-</span>;
  return (
    <span
      className="inline-block px-1.5 py-0.5 rounded border text-[11px] whitespace-nowrap"
      style={{ borderColor: st.color, color: st.color }}
      title={reason ?? undefined}
    >
      {t(st.labelKey)}
    </span>
  );
}

// ---------------------------------------------------------------------------
// キャプチャ用トークン
// ---------------------------------------------------------------------------

function CaptureTokenCard({ onChanged }: { onChanged: () => void }) {
  const { t } = useI18n();
  const { data, error, mutate } = useSWR("pcap-capture-token", fetchPcapCaptureToken);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ kind: "error" | "ok"; text: string } | null>(null);

  const register = async () => {
    if (!value.trim()) return;
    setBusy(true);
    setMsg(null);
    try {
      await setPcapCaptureToken(value.trim());
      setMsg({ kind: "ok", text: t("pcap.token.saved") });
      await mutate();
      onChanged();
    } catch (e) {
      setMsg({ kind: "error", text: errorText(e, t) });
    } finally {
      setValue(""); // 送信後は成否によらず入力欄を空にする（値を画面に残さない）
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    setMsg(null);
    try {
      await deletePcapCaptureToken();
      setMsg({ kind: "ok", text: t("pcap.token.deleted") });
      await mutate();
      onChanged();
    } catch (e) {
      setMsg({ kind: "error", text: errorText(e, t) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="border rounded-lg p-4" style={cardStyle}>
      <h2 className="text-sm font-semibold mb-2" style={{ color: "var(--cyan)" }}>{t("pcap.token.title")}</h2>
      <p className="text-xs mb-2" style={{ color: "var(--text-secondary)" }}>{t("pcap.token.help")}</p>
      <p className="text-xs mb-3" style={{ color: "var(--text-primary)" }}>
        {error ? errorText(error, t) : !data ? t("common.loading") : data.token_source === "capture"
          ? t("pcap.token.configured", { env: data.environment ?? "-" })
          : t("pcap.token.notConfigured")}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="password"
          autoComplete="off"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={t("pcap.token.placeholder")}
          aria-label={t("pcap.token.placeholder")}
          className="px-2 py-1.5 rounded border text-sm font-mono w-72"
          style={inputStyle}
        />
        <button
          onClick={register}
          disabled={busy || !value.trim()}
          className="px-3 py-1.5 rounded border text-xs disabled:opacity-40"
          style={buttonStyle}
        >
          {t("pcap.token.register")}
        </button>
        {data?.configured && (
          <button
            onClick={remove}
            disabled={busy}
            className="px-3 py-1.5 rounded border text-xs disabled:opacity-40"
            style={{ borderColor: "var(--red)", color: "var(--red)" }}
          >
            {t("pcap.token.delete")}
          </button>
        )}
      </div>
      {msg && <Notice kind={msg.kind}>{msg.text}</Notice>}
    </section>
  );
}

// ---------------------------------------------------------------------------
// 要件2: 候補
// ---------------------------------------------------------------------------

/** 日付（ネイティブの date 入力）+ 時（00〜23）の 1 組 */
function ZonedHourInput({
  label, value, onChange, minDate, maxDate,
}: {
  label: string;
  value: ZonedHour;
  onChange: (v: ZonedHour) => void;
  minDate: string;
  maxDate: string;
}) {
  const { t } = useI18n();
  return (
    <fieldset className="flex flex-col gap-1">
      <legend className="mb-1">{label}</legend>
      <div className="flex gap-1">
        <input
          type="date"
          value={value.date}
          min={minDate}
          max={maxDate}
          onChange={(e) => onChange({ ...value, date: e.target.value })}
          aria-label={`${label} ${t("pcap.cand.date")}`}
          className="px-2 py-1 rounded border text-sm"
          style={{ ...inputStyle, colorScheme: "light dark" }}
        />
        <select
          value={value.hour}
          onChange={(e) => onChange({ ...value, hour: Number(e.target.value) })}
          aria-label={`${label} ${t("pcap.cand.hour")}`}
          className="px-2 py-1 rounded border text-sm"
          style={inputStyle}
        >
          {Array.from({ length: 24 }, (_v, h) => (
            <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>
          ))}
        </select>
      </div>
    </fieldset>
  );
}

function CandidatePicker({
  siteId, selected, onSelected,
}: {
  siteId: string;
  /** 選んだ AP の実 MAC */
  selected: string[];
  onSelected: (realMacs: string[]) => void;
}) {
  const { t } = useI18n();
  const { timezone } = useTimezone();
  // 「今」は 1 分ごとに進める（開いたままでも選べる範囲がずれないように）
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(id);
  }, []);
  const [fromV, setFromV] = useState<ZonedHour>(() => toZonedHour(presetRange("last1h", new Date(), timezone).from, timezone));
  const [toV, setToV] = useState<ZonedHour>(() => toZonedHour(presetRange("last1h", new Date(), timezone).to, timezone));
  const [result, setResult] = useState<{ data: PcapCandidates; realMacs: string[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // サイトを切り替えた後に古いサイトの応答が届いても、選択を上書きしない
  const reqRef = useRef(0);

  const applyPreset = useCallback((p: CandidatePreset) => {
    const d = new Date();
    setNow(d);
    const r = presetRange(p, d, timezone);
    setFromV(toZonedHour(r.from, timezone));
    setToV(toZonedHour(r.to, timezone));
  }, [timezone]);

  // 表示のタイムゾーンが決まった（設定から読み込まれた）ら、既定の直近 1 時間を選び直す
  useEffect(() => { applyPreset("last1h"); }, [applyPreset]);

  useEffect(() => {
    reqRef.current += 1;
    setResult(null);
    setLoading(false);
    setErr(null);
    onSelected([]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [siteId]);

  const label = (d: Date) => toLocalDateTimeShort(d.toISOString(), timezone);
  const { lower, upper } = candidateRange(now, timezone);
  const fromDate = fromZonedHour(fromV.date, fromV.hour, timezone);
  const toDate = fromZonedHour(toV.date, toV.hour, timezone);
  const rangeErr = rangeErrorKey(fromDate, toDate, now, timezone);
  const minDate = toZonedHour(lower, timezone).date;
  const maxDate = toZonedHour(upper, timezone).date;

  const load = async () => {
    const d = new Date();
    setNow(d);
    if (!siteId || !fromDate || !toDate || rangeErrorKey(fromDate, toDate, d, timezone)) return;
    const req = ++reqRef.current;
    setLoading(true);
    setErr(null);
    try {
      const r = await fetchPcapCandidates(siteId, fromDate.toISOString(), toDate.toISOString());
      if (req !== reqRef.current) return;
      setResult(r);
      onSelected(r.realMacs.filter((_m, i) => defaultChecked(r.data.items[i].verdict)));
    } catch (e) {
      if (req !== reqRef.current) return;
      setErr(errorText(e, t));
      setResult(null);
      onSelected([]);
    } finally {
      if (req === reqRef.current) setLoading(false);
    }
  };

  const toggle = (mac: string) =>
    onSelected(selected.includes(mac) ? selected.filter((m) => m !== mac) : [...selected, mac]);

  const items = result?.data.items ?? [];
  const nCandidates = items.filter((x) => x.verdict === "candidate").length;
  const offlineText = (o: PcapCandidateItem["offline"]) => {
    if (!o) return null;
    if (o.kind === "rebooted") return t("pcap.cand.rebooted", { at: o.at ? label(new Date(o.at)) : "-" });
    return o.at ? t("pcap.cand.offline", { at: label(new Date(o.at)) }) : t("pcap.cand.offlineUnknown");
  };

  return (
    <div className="mt-3 space-y-2">
      <div className="flex flex-wrap gap-1.5 text-xs">
        {CANDIDATE_PRESETS.map((p) => (
          <button
            key={p}
            onClick={() => applyPreset(p)}
            className="px-2 py-1 rounded border"
            style={buttonStyle}
          >
            {t(`pcap.cand.preset.${p}`)}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-end gap-3 text-xs" style={{ color: "var(--text-secondary)" }}>
        <ZonedHourInput label={t("pcap.cand.from")} value={fromV} onChange={setFromV} minDate={minDate} maxDate={maxDate} />
        <ZonedHourInput label={t("pcap.cand.to")} value={toV} onChange={setToV} minDate={minDate} maxDate={maxDate} />
        <button
          onClick={load}
          disabled={!siteId || loading || rangeErr !== null}
          className="flex items-center gap-1 px-3 py-1.5 rounded border text-xs disabled:opacity-40"
          style={buttonStyle}
        >
          {loading ? <Loader2 className="w-3 h-3 animate-spin" /> : <RefreshCw className="w-3 h-3" />}
          {t("pcap.cand.load")}
        </button>
      </div>
      <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
        {t("pcap.cand.rangeHint", { from: label(lower), to: label(upper), days: LOOKBACK_DAYS })}
      </p>
      {rangeErr && <Notice kind="error">{t(rangeErr, { days: LOOKBACK_DAYS })}</Notice>}
      <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>{t("pcap.cand.help")}</p>
      {err && <Notice kind="error">{err}</Notice>}
      {result && (
        <div>
          <p className="text-xs mb-1" style={{ color: nCandidates ? "var(--text-primary)" : "var(--text-secondary)" }}>
            {nCandidates
              ? t("pcap.cand.found", { n: nCandidates, total: items.length })
              : t("pcap.cand.none", { total: items.length })}
          </p>
          {result.data.lag_note && <Notice kind="info">{t("pcap.cand.lagNote")}</Notice>}
          {items.length > 0 && (
            <div className="overflow-x-auto">
              <table className="text-xs w-full">
                <thead>
                  <tr style={{ color: "var(--text-muted)" }}>
                    <th className="text-left px-2 py-1 w-8" />
                    <th className="text-left px-2 py-1">AP</th>
                    <th className="text-left px-2 py-1">MAC</th>
                    <th className="text-left px-2 py-1">{t("pcap.cand.verdict")}</th>
                    <th className="text-right px-2 py-1">{t("pcap.cand.sessions")}</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((x, i) => {
                    const real = result.realMacs[i];
                    const note = offlineText(x.offline);
                    return (
                      <tr key={`${x.ap_mac}-${i}`} className="border-t" style={{ borderColor: "var(--chart-grid)" }}>
                        <td className="px-2 py-1">
                          <input
                            type="checkbox"
                            checked={selected.includes(real)}
                            onChange={() => toggle(real)}
                            aria-label={x.ap_name ?? x.ap_mac}
                          />
                        </td>
                        <td className="px-2 py-1" style={{ color: "var(--text-primary)" }}>{x.ap_name ?? "-"}</td>
                        <td className="px-2 py-1 font-mono" style={{ color: "var(--text-secondary)" }}>{x.ap_mac}</td>
                        <td className="px-2 py-1">
                          <span style={{ color: x.verdict === "candidate" ? "var(--yellow)" : "var(--text-secondary)" }}>
                            {t(CANDIDATE_LABEL_KEYS[x.verdict as CandidateVerdict] ?? "pcap.cand.not_candidate")}
                          </span>
                          {note && (
                            <span className="ml-2 text-[11px]" style={{ color: "var(--text-muted)" }}>{note}</span>
                          )}
                        </td>
                        <td className="px-2 py-1 text-right font-mono">
                          {x.sessions_5g}
                          {x.connected_5g > 0 && (
                            <span className="ml-1" style={{ color: "var(--text-muted)" }}>
                              {t("pcap.cand.connectedNow", { n: x.connected_5g })}
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 実行フォーム
// ---------------------------------------------------------------------------

function RunForm({
  sites, siteState, activeRun, loopSiteId, onStarted,
}: {
  sites: SiteInfo[];
  siteState: SiteListState;
  activeRun: PcapRunInfo | null;
  /** 再起動ループ検証を実行中のサイト（同じサイトでは開始できない） */
  loopSiteId: string | null;
  onStarted: (runId: string) => void;
}) {
  const { t } = useI18n();
  const keyPresent = useSettingsKeyPresent();
  // 管理パスワードが無効（SETTINGS_SECRET_ENABLED が true でない）ならキーは要らない（51番）
  const { adminEnabled } = useFeatures();
  const [mode, setMode] = useState<"site" | "zero">("site");
  const [siteId, setSiteId] = useState("");
  const [seconds, setSeconds] = useState(SECONDS_DEFAULT);
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!siteId && sites.length === 1) setSiteId(sites[0].id);
  }, [sites, siteId]);

  const site = sites.find((s) => s.id === siteId);
  const secondsOk = Number.isInteger(seconds) && seconds >= SECONDS_MIN && seconds <= SECONDS_MAX;
  const blockers: string[] = [];
  if (adminEnabled && !keyPresent) blockers.push(t("pcap.block.noKey"));
  if (activeRun) blockers.push(t("pcap.block.running"));
  if (siteId && loopSiteId === siteId) blockers.push(t("pcap.block.loopRunning"));
  if (!siteId) blockers.push(t("pcap.block.noSite"));
  if (!secondsOk) blockers.push(t("pcap.block.seconds", { min: SECONDS_MIN, max: SECONDS_MAX }));
  if (mode === "zero" && selected.length === 0) blockers.push(t("pcap.block.noAps"));
  // 管理パスワードの欠如はサーバが理由を返すので、押せるようにしておく（押すと拒否の理由が出る）
  const hardBlockers = blockers.filter((b) => b !== t("pcap.block.noKey"));

  const start = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await startPcapRun({
        site_id: siteId,
        seconds,
        ...(mode === "zero" ? { ap_macs: selected } : {}),
      });
      onStarted(r.run_id);
    } catch (e) {
      setErr(errorText(e, t));
    } finally {
      setBusy(false);
    }
  };

  const targetCount = mode === "zero" ? selected.length : site?.ap_count ?? 0;

  return (
    <section className="border rounded-lg p-4" style={cardStyle}>
      <h2 className="text-sm font-semibold mb-3" style={{ color: "var(--cyan)" }}>{t("pcap.run.title")}</h2>
      <div className="flex flex-wrap gap-2 mb-3" role="tablist">
        {(["site", "zero"] as const).map((m) => (
          <button
            key={m}
            role="tab"
            aria-selected={mode === m}
            onClick={() => { setMode(m); setSelected([]); }}
            className="px-3 py-1.5 rounded border text-xs"
            style={mode === m
              ? { borderColor: "var(--cyan)", color: "var(--cyan)", backgroundColor: "rgba(0,212,255,0.08)" }
              : { borderColor: "var(--chart-grid)", color: "var(--text-secondary)" }}
          >
            {t(m === "site" ? "pcap.mode.site" : "pcap.mode.zero")}
          </button>
        ))}
      </div>
      <p className="text-xs mb-3" style={{ color: "var(--text-secondary)" }}>
        {t(mode === "site" ? "pcap.mode.siteHelp" : "pcap.mode.zeroHelp")}
      </p>

      <div className="flex flex-wrap items-end gap-4 text-xs" style={{ color: "var(--text-secondary)" }}>
        <div className="flex flex-col gap-1">
          {t("pcap.site")}
          <SiteDropdown sites={sites} value={siteId} onChange={setSiteId} state={siteState} />
          {sites.length === 0 && <SiteListError error={siteState.error} onRetry={siteState.retry} />}
        </div>
        <label className="flex flex-col gap-1">
          {t("pcap.seconds", { min: SECONDS_MIN, max: SECONDS_MAX })}
          <input
            type="number"
            min={SECONDS_MIN}
            max={SECONDS_MAX}
            value={Number.isNaN(seconds) ? "" : seconds}
            onChange={(e) => setSeconds(parseInt(e.target.value, 10))}
            className="px-2 py-1.5 rounded border text-sm w-24"
            style={inputStyle}
          />
        </label>
        <p className="pb-1.5" style={{ color: "var(--text-muted)" }}>
          {t("pcap.estimateHint", { per: (secondsOk ? seconds : SECONDS_DEFAULT) + GROUP_OVERHEAD_SECONDS })}
        </p>
      </div>

      {mode === "zero" && siteId && (
        <CandidatePicker siteId={siteId} selected={selected} onSelected={setSelected} />
      )}

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          onClick={start}
          disabled={busy || hardBlockers.length > 0}
          className="flex items-center gap-1.5 px-4 py-2 rounded border text-sm disabled:opacity-40"
          style={buttonStyle}
        >
          {busy && <Loader2 className="w-4 h-4 animate-spin" />}
          {t("pcap.start", { n: targetCount })}
        </button>
        {blockers.length > 0 && (
          <span className="text-xs" style={{ color: "var(--text-muted)" }}>{blockers.join(" / ")}</span>
        )}
      </div>
      {err && <Notice kind="error">{err}</Notice>}
    </section>
  );
}

// ---------------------------------------------------------------------------
// 進捗
// ---------------------------------------------------------------------------

function targetApCount(run: PcapRunInfo): number {
  const set = new Set<string>();
  for (const g of run.groups ?? []) for (const m of g.ap_macs) set.add(m);
  return set.size;
}

function RunProgress({ run, onCancelled }: { run: PcapRunInfo; onCancelled: () => void }) {
  const { t } = useI18n();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const active = isRunActive(run.status);
  const { timezone } = useTimezone();
  const startedAt = run.started_at ?? run.created_at;

  const cancel = async () => {
    setBusy(true);
    setErr(null);
    try {
      await cancelPcapRun(run.run_id);
      onCancelled();
    } catch (e) {
      setErr(errorText(e, t));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="border rounded-lg p-4" style={cardStyle} aria-live="polite">
      <div className="flex flex-wrap items-center gap-3 mb-2">
        <h2 className="text-sm font-semibold" style={{ color: "var(--cyan)" }}>{t("pcap.progress.title")}</h2>
        <span className="text-xs" style={{ color: "var(--text-primary)" }}>
          {t(`pcap.status.${run.status}`)}
        </span>
        {startedAt && (
          <span className="text-xs" style={{ color: "var(--text-muted)" }}>
            {t(active ? "pcap.progress.startedAt" : "pcap.progress.previous", {
              at: toLocalDateTimeShort(startedAt, timezone),
            })}
          </span>
        )}
        {active && <Loader2 className="w-4 h-4 animate-spin" style={{ color: "var(--cyan)" }} />}
        {active && (
          <button
            onClick={cancel}
            disabled={busy}
            className="ml-auto px-3 py-1.5 rounded border text-xs disabled:opacity-40"
            style={{ borderColor: "var(--red)", color: "var(--red)" }}
          >
            {t("pcap.cancel")}
          </button>
        )}
      </div>
      <p className="text-xs mb-2" style={{ color: "var(--text-secondary)" }}>
        {t("pcap.progress.summary", {
          done: run.groups_done, total: run.groups_total, aps: targetApCount(run),
          sec: run.seconds, est: run.estimate_seconds ?? "-",
        })}
      </p>
      <ul className="text-xs space-y-1">
        {(run.groups ?? []).map((g) => (
          <li key={g.index} className="flex flex-wrap gap-2" style={{ color: "var(--text-secondary)" }}>
            <span className="font-mono">{t("pcap.progress.group", { i: g.index + 1, n: run.groups_total })}</span>
            <span style={{ color: "var(--text-primary)" }}>{t(`pcap.gstatus.${g.status}`)}</span>
            <span>{t("pcap.apCount", { n: g.ap_macs.length })}</span>
            {g.num_packets != null && <span>{t("pcap.progress.packets", { n: g.num_packets })}</span>}
            {g.error && <span style={{ color: "var(--yellow)" }}>{groupErrorText(g, run.token_source, t)}</span>}
          </li>
        ))}
      </ul>
      {run.abort_reason && (
        <Notice kind={run.status === "cancelled" || run.status === "completed" ? "info" : "error"}>
          {abortText(run, t)}
        </Notice>
      )}
      {err && <Notice kind="error">{err}</Notice>}
    </section>
  );
}

// ---------------------------------------------------------------------------
// 結果
// ---------------------------------------------------------------------------

function CriteriaExplanation() {
  const { t } = useI18n();
  return (
    <details className="text-xs mb-3 border rounded-lg" style={cardStyle}>
      <summary className="px-3 py-2 cursor-pointer select-none" style={{ color: "var(--cyan)" }}>
        {t("pcap.explain.summary")}
      </summary>
      <div className="px-3 pb-3 pt-1 space-y-2" style={{ color: "var(--text-secondary)" }}>
        <p>{t("pcap.explain.count")}</p>
        <p>{t("pcap.explain.quiet")}</p>
        <p>{t("pcap.explain.dead")}</p>
        <p>{t("pcap.explain.unknown")}</p>
        <p>{t("pcap.explain.dual")}</p>
      </div>
    </details>
  );
}

function rowKey(r: PcapResultRow): string {
  return `${r.ap_mac}/${r.radio}`;
}

function ResultView({ run }: { run: PcapRunInfo }) {
  const { t } = useI18n();
  const [showExcluded, setShowExcluded] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const { data, error } = useSWR(
    ["pcap-result", run.run_id, showExcluded, run.status],
    () => fetchPcapResult(run.run_id, showExcluded),
  );
  const rows = data?.items ?? [];

  const columns: DataTableColumn<PcapResultRow>[] = useMemo(() => [
    {
      key: "ap", label: "AP", kind: "text", getValue: (r) => r.ap_name ?? r.ap_mac,
      render: (r) => (
        <span>
          <span style={{ color: "var(--text-primary)" }}>{r.ap_name ?? "-"}</span>
          <span className="block text-[10px] font-mono" style={{ color: "var(--text-muted)" }}>{r.ap_mac}</span>
        </span>
      ),
    },
    {
      key: "channel", label: t("pcap.col.channel"), kind: "number", getValue: (r) => r.channel,
      render: (r) => `${r.channel ?? "-"} / ${r.bandwidth ?? "-"}MHz${r.role !== "target" ? ` (${r.radio})` : ""}`,
    },
    { key: "total", label: t("pcap.col.total"), kind: "number", getValue: (r) => r.total },
    { key: "tx", label: t("pcap.col.tx"), kind: "number", getValue: (r) => r.tx },
    { key: "rx", label: t("pcap.col.rx"), kind: "number", getValue: (r) => r.rx },
    {
      key: "retry", label: t("pcap.col.retry"), kind: "number", getValue: (r) => r.retry_rate,
      render: (r) => `${(r.retry_rate * 100).toFixed(1)}%`,
    },
    {
      key: "heard_by", label: "heard_by", kind: "text",
      getValue: (r) => r.heard_by.map((h) => h.ap_name ?? h.ap_mac).join(", "),
      render: (r) => r.heard_by.length
        ? r.heard_by.map((h) => h.ap_name ?? h.ap_mac).join(", ")
        : <span style={{ color: "var(--text-muted)" }}>{r.listeners.length ? t("pcap.heardNone") : "-"}</span>,
    },
    {
      key: "verdict", label: t("pcap.col.verdict"), kind: "enum", getValue: (r) => r.verdict,
      render: (r) => <VerdictBadge verdict={r.verdict} reason={reasonText(r, t)} />,
    },
    {
      key: "detail", label: t("pcap.col.detail"), kind: "text", filterable: false, getValue: () => "",
      render: (r) => (
        <button
          onClick={() => setOpen((v) => (v === rowKey(r) ? null : rowKey(r)))}
          className="flex items-center gap-0.5 text-[11px]"
          style={{ color: "var(--cyan)" }}
          aria-expanded={open === rowKey(r)}
        >
          {t("pcap.breakdown")}
          <ChevronDown className={`w-3 h-3 transition-transform ${open === rowKey(r) ? "rotate-180" : ""}`} />
        </button>
      ),
    },
  ], [t, open]);

  const opened = rows.find((r) => rowKey(r) === open);

  return (
    <section className="border rounded-lg p-4" style={cardStyle}>
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <h2 className="text-sm font-semibold" style={{ color: "var(--cyan)" }}>{t("pcap.result.title")}</h2>
        <label className="text-xs flex items-center gap-1.5" style={{ color: "var(--text-secondary)" }}>
          <input type="checkbox" checked={showExcluded} onChange={(e) => setShowExcluded(e.target.checked)} />
          {t("pcap.result.showExcluded")}
        </label>
        <span className="text-[10px] flex flex-wrap items-center gap-2 ml-auto">
          {(["dead", "suspect", "unknown", "not_measured"] as const).map((v) => (
            <VerdictBadge key={v} verdict={v} />
          ))}
        </span>
      </div>
      <CriteriaExplanation />
      {error && <Notice kind="error">{errorText(error, t)}</Notice>}
      {!data && !error && <p className="text-xs" style={{ color: "var(--text-muted)" }}>{t("common.loading")}</p>}
      {data && (
        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(r) => rowKey(r)}
          rowStyle={(r) => r.verdict === "dead"
            ? { backgroundColor: "rgba(255,80,80,0.10)" }
            : r.verdict === "suspect" ? { backgroundColor: "rgba(255,200,0,0.08)" } : undefined}
          emptyMessage={isRunActive(run.status) ? t("pcap.result.pending") : t("pcap.result.empty")}
        />
      )}
      {opened && (
        <div className="mt-3 border rounded p-3 text-xs" style={{ borderColor: "var(--chart-grid)" }}>
          <p className="mb-2" style={{ color: "var(--text-primary)" }}>
            {t("pcap.breakdownOf", { ap: opened.ap_name ?? opened.ap_mac, ch: opened.channel ?? "-" })}
          </p>
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-x-4 gap-y-1 font-mono">
            {BREAKDOWN_ORDER.map((k) => (
              <span key={k} style={{ color: "var(--text-secondary)" }}>
                {k}: <span style={{ color: "var(--text-primary)" }}>{opened.breakdown[k] ?? 0}</span>
              </span>
            ))}
          </div>
          {reasonText(opened, t) && (
            <p className="mt-2" style={{ color: "var(--text-muted)" }}>{t("pcap.reason")}: {reasonText(opened, t)}</p>
          )}
        </div>
      )}
      <div className="mt-3 flex flex-wrap gap-3 text-xs">
        {(run.groups ?? []).filter((g) => g.capture_id && g.status === "done").map((g) => (
          <DownloadLink
            key={g.index}
            href={getPcapFileUrl(run.run_id, g.capture_id as string)}
            auth
            className="underline"
            style={{ color: "var(--cyan)" }}
            title={t("pcap.download")}
          >
            {t("pcap.downloadGroup", { i: g.index + 1 })}
          </DownloadLink>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// 過去の run
// ---------------------------------------------------------------------------

function RunHistory({
  runs, sites, selectedId, onSelect, onDeleted,
}: {
  runs: PcapRunInfo[];
  sites: SiteInfo[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onDeleted: (runId: string) => void;
}) {
  const { t } = useI18n();
  const { timezone } = useTimezone();
  const [err, setErr] = useState<string | null>(null);

  const remove = async (id: string) => {
    setErr(null);
    try {
      await deletePcapRun(id);
      onDeleted(id);
    } catch (e) {
      setErr(errorText(e, t));
    }
  };

  return (
    <section className="border rounded-lg p-4" style={cardStyle}>
      <h2 className="text-sm font-semibold mb-2" style={{ color: "var(--cyan)" }}>{t("pcap.history.title")}</h2>
      {runs.length === 0 ? (
        <p className="text-xs" style={{ color: "var(--text-muted)" }}>{t("pcap.history.empty")}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="text-xs w-full">
            <thead>
              <tr style={{ color: "var(--text-muted)" }}>
                <th className="text-left px-2 py-1">{t("pcap.history.when")}</th>
                <th className="text-left px-2 py-1">{t("pcap.site")}</th>
                <th className="text-right px-2 py-1">{t("pcap.history.aps")}</th>
                <th className="text-right px-2 py-1">{t("pcap.history.seconds")}</th>
                <th className="text-left px-2 py-1">{t("pcap.history.status")}</th>
                <th className="px-2 py-1" />
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr
                  key={r.run_id}
                  className="border-t"
                  style={{
                    borderColor: "var(--chart-grid)",
                    backgroundColor: r.run_id === selectedId ? "rgba(0,212,255,0.06)" : undefined,
                  }}
                >
                  <td className="px-2 py-1 font-mono">{r.created_at ? toLocalString(r.created_at, timezone) : "-"}</td>
                  <td className="px-2 py-1">{sites.find((s) => s.id === r.site_id)?.name ?? r.site_id}</td>
                  <td className="px-2 py-1 text-right">
                    {r.requested_ap_macs ? r.requested_ap_macs.length : t("pcap.history.allAps")}
                  </td>
                  <td className="px-2 py-1 text-right">{r.seconds}</td>
                  <td className="px-2 py-1">{t(`pcap.status.${r.status}`)}</td>
                  <td className="px-2 py-1 text-right whitespace-nowrap">
                    <button onClick={() => onSelect(r.run_id)} className="mr-3" style={{ color: "var(--cyan)" }}>
                      {t("pcap.history.show")}
                    </button>
                    {!isRunActive(r.status) && (
                      <button
                        onClick={() => remove(r.run_id)}
                        aria-label={t("pcap.history.delete")}
                        title={t("pcap.history.delete")}
                        style={{ color: "var(--red)" }}
                      >
                        <Trash2 className="w-3.5 h-3.5 inline" />
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {err && <Notice kind="error">{err}</Notice>}
    </section>
  );
}

// ---------------------------------------------------------------------------
// ページ
// ---------------------------------------------------------------------------

function SingleCaptureTab({
  sites, siteState, loopSiteId,
}: {
  sites: SiteInfo[] | undefined;
  siteState: SiteListState;
  loopSiteId: string | null;
}) {
  const { mutate: mutateToken } = useSWR("pcap-capture-token", fetchPcapCaptureToken);
  const { data: runsResp, mutate: mutateRuns } = useSWR("pcap-runs", fetchPcapRuns, { refreshInterval: 5000 });
  const runs = useMemo(() => runsResp?.items ?? [], [runsResp]);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  // ページを離れて戻ってきたとき: 実行中の run があればそれを、無ければ最新の run を表示する
  useEffect(() => {
    if (selectedId || runs.length === 0) return;
    const active = runs.find((r) => isRunActive(r.status));
    setSelectedId((active ?? runs[0]).run_id);
  }, [runs, selectedId]);

  const { data: run, mutate: mutateRun } = useSWR(
    selectedId ? ["pcap-run", selectedId] : null,
    () => fetchPcapRun(selectedId as string),
    { refreshInterval: (latest) => (latest && isRunActive(latest.status) ? 1500 : 0) },
  );

  const activeRun = runs.find((r) => isRunActive(r.status)) ?? null;

  // 実行中 → 終了に変わったら一覧も更新する
  const runStatus = run?.status;
  useEffect(() => {
    if (runStatus && !isRunActive(runStatus)) mutateRuns();
  }, [runStatus, mutateRuns]);

  const onStarted = useCallback((id: string) => {
    setSelectedId(id);
    mutateRuns();
  }, [mutateRuns]);

  return (
    <div className="space-y-4">
      <CaptureTokenCard onChanged={() => mutateToken()} />

      <RunForm
        sites={sites ?? []}
        siteState={siteState}
        activeRun={activeRun}
        loopSiteId={loopSiteId}
        onStarted={onStarted}
      />

      {run && <RunProgress run={run} onCancelled={() => { mutateRun(); mutateRuns(); }} />}
      {run && (run.status !== "queued") && <ResultView run={run} />}

      <RunHistory
        runs={runs}
        sites={sites ?? []}
        selectedId={selectedId}
        onSelect={setSelectedId}
        onDeleted={async (runId) => {
          // 一覧を取り直してから選び直す（削除した run を古い一覧から選び直さないように）
          try { await mutateRuns(); } catch { /* 次の自動更新で取り直す */ }
          setSelectedId((cur) => (cur === runId ? null : cur));
        }}
      />
    </div>
  );
}

type RadioTab = "single" | "loop";

export default function RadioCheckPage() {
  const { t } = useI18n();
  const { masked } = useMask();
  const { loaded: featuresLoaded, adminEnabled: adminEnabledTop } = useFeatures();
  const { data: sites, error: sitesError, isLoading: sitesLoading, mutate: mutateSites } =
    useSWR<SiteInfo[]>("sites", fetchSites);
  const siteState: SiteListState = {
    loading: sitesLoading, error: sitesError, retry: () => { void mutateSites(); },
  };
  // 左ナビの印と同じ取得（AppShell と SWR のキーを共有する）
  const { data: loopStatus } = useSWR("rc-loops-status", fetchLoopsStatus, { refreshInterval: 10000 });
  const { data: runsResp } = useSWR("pcap-runs", fetchPcapRuns, { refreshInterval: 5000 });
  const busySiteIds = useMemo(
    () => (runsResp?.items ?? []).filter((r) => isRunActive(r.status)).map((r) => r.site_id),
    [runsResp],
  );
  const loopSiteId = loopStatus?.running?.site_id ?? null;

  // 既定のタブ: 再起動ループ検証を実行中ならそちら（最初の 1 回だけ決める）
  const [tab, setTab] = useState<RadioTab | null>(null);
  useEffect(() => {
    if (tab !== null || loopStatus === undefined) return;
    setTab(loopStatus.running ? "loop" : "single");
  }, [loopStatus, tab]);
  const current: RadioTab = tab ?? "single";

  // このページを開いたら、検出で止まったループの赤い印を消す（左ナビに知らせる）
  const lastAlertId = loopStatus?.last && isAlertStop(loopStatus.last) ? loopStatus.last.loop_id : null;
  useEffect(() => {
    if (!lastAlertId) return;
    try {
      if (window.localStorage.getItem(LOOP_ACK_STORAGE_KEY) === lastAlertId) return;
      window.localStorage.setItem(LOOP_ACK_STORAGE_KEY, lastAlertId);
    } catch { /* localStorage が使えないときは印が残るだけ */ }
    window.dispatchEvent(new Event(LOOP_ACK_EVENT));
  }, [lastAlertId]);

  const tabs: { id: RadioTab; label: string }[] = [
    { id: "single", label: t("rc.tab.single") },
    { id: "loop", label: t("rc.tab.loop") },
  ];

  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-lg font-semibold" style={{ color: "var(--text-primary)" }}>Radio Stuck Check</h1>
        <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>{t("rc.description")}</p>
        {masked && <p className="text-xs mt-1" style={{ color: "var(--text-muted)" }}>{t("pcap.maskNote")}</p>}
        {/* 管理パスワードが無効なら、誰でもキャプチャ・再起動を実行できることを知らせる（51番） */}
        {featuresLoaded && !adminEnabledTop && (
          <p role="note" data-admin-disabled-warning=""
            className="text-xs mt-2 px-3 py-2 rounded border"
            style={{ color: "var(--yellow)", borderColor: "var(--yellow)" }}>
            {t("rc.adminDisabledWarning")}
          </p>
        )}
      </header>

      <div className="flex gap-1 border-b" style={{ borderColor: "var(--chart-grid)" }} role="tablist">
        {tabs.map((x) => (
          <button
            key={x.id}
            role="tab"
            aria-selected={current === x.id}
            onClick={() => setTab(x.id)}
            className="px-4 py-2 text-sm -mb-px border-b-2 flex items-center gap-2"
            style={current === x.id
              ? { borderColor: "var(--cyan)", color: "var(--cyan)" }
              : { borderColor: "transparent", color: "var(--text-secondary)" }}
          >
            {x.label}
            {x.id === "loop" && loopStatus?.running && (
              <span className="inline-block w-2 h-2 rounded-full animate-pulse" style={{ backgroundColor: "var(--cyan)" }}
                aria-label={t("rc.nav.running")} />
            )}
          </button>
        ))}
      </div>

      {current === "single" ? (
        <>
          <p className="text-xs" style={{ color: "var(--text-secondary)" }}>{t("pcap.description")}</p>
          <SingleCaptureTab sites={sites} siteState={siteState} loopSiteId={loopSiteId} />
        </>
      ) : (
        <RadioLoopTab sites={sites ?? []} siteState={siteState} busySiteIds={busySiteIds} />
      )}
    </div>
  );
}
