"use client";

/**
 * Radio Stuck Check の「再起動ループ検証」タブ（47番。バックエンドは /api/pcap/loops）。
 *
 * サイトの AP を同時に再起動 → 全台の 5GHz が戻るのを待つ → 短いキャプチャで AP ごとの件数を数える、を
 * 上限（時間・周回数）まで繰り返す。0 件の AP は単独 30 秒で取り直し、それでも 0 件なら他の AP のスキャン無線で
 * ビーコンを確かめる（48番）。聞こえれば「静か」、確かめられなければ「確認不可」で続け、聞こえなければ止まる。
 *
 * - 実行はサーバ側のスレッド。ブラウザを閉じても続き、画面は開き直すと実行中のループを表示する
 * - 書き込み（開始・強制停止・削除）は管理パスワード（X-Settings-Key）付き（lib/api.ts の pcapWrite）
 * - AP 名・MAC は API の応答をマスクしてから表示する（件数は配列で返り、MAC は値として持つ）
 */

import { Loader2, Square, Trash2 } from "lucide-react";
import { Fragment, useEffect, useMemo, useState } from "react";
import useSWR from "swr";
import DownloadLink from "@/app/components/DownloadLink";
import ModalShell from "@/app/components/ModalShell";
import SiteDropdown, { SiteListState } from "@/app/components/SiteDropdown";
import SiteListError from "@/app/components/SiteListError";
import { useI18n } from "@/app/i18n";
import { useTimezone } from "@/app/providers";
import {
  ApiError,
  cancelLoop,
  deleteLoop,
  fetchCycleEvidence,
  fetchLoop,
  fetchLoops,
  getLatestPassUrl,
  getPcapFileUrl,
  LoopApCount,
  LoopCycle,
  LoopDetail,
  LoopEvidence,
  LoopSummary,
  SiteInfo,
  startLoop,
} from "@/lib/api";
import { authErrorKey } from "@/lib/pcap";
import {
  apVerdict,
  beaconReasonKey,
  bootReasonKey,
  cycleStatusKey,
  missingEvidenceKeys,
  cycleVerdictCounts,
  evidenceKindKey,
  evidenceOf,
  evidencePickKey,
  formatDuration,
  formatMacLabel,
  formatSignal,
  microSuffix,
  isLoopActive,
  LOOP_HOURS_DEFAULT,
  LOOP_HOURS_MAX,
  LOOP_HOURS_MIN,
  phaseKey,
  secondsSince,
  secondsUntil,
  statusColor,
  statusKey,
  stopKey,
  validateLoopForm,
  verdictColor,
  verdictKey,
} from "@/lib/radioLoop";
import { getSettingsKey, SETTINGS_KEY_EVENT } from "@/lib/settingsKey";
import { useFeatures } from "@/app/components/FeaturesContext";
import { toLocalString } from "@/lib/time";

type TFn = (key: string, params?: Record<string, string | number>) => string;

const cardStyle = { borderColor: "var(--border-cyan)", backgroundColor: "var(--bg-card)" };
const inputStyle = {
  borderColor: "var(--chart-grid)",
  backgroundColor: "var(--bg-primary)",
  color: "var(--text-primary)",
};
const buttonStyle = { borderColor: "var(--border-cyan)", color: "var(--cyan)" };

/** API のエラーを、何が足りないかが分かる言葉にする */
function loopErrorText(e: unknown, t: TFn): string {
  if (e instanceof ApiError) {
    if (e.code === "loop_running") return t("rc.err.loopRunning");
    if (e.code === "run_running") return t("rc.err.runRunning");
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

/** 1 秒ごとに進む現在時刻（経過・残りの表示用）。active の間だけ動かす */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [active]);
  return now;
}

function Notice({ kind, children }: { kind: "error" | "info" | "ok" | "warn"; children: React.ReactNode }) {
  const color = kind === "error" ? "var(--red)" : kind === "ok" ? "var(--green)"
    : kind === "warn" ? "var(--yellow)" : "var(--text-secondary)";
  return (
    <p className="text-xs mt-2 whitespace-pre-wrap" style={{ color }} role={kind === "error" ? "alert" : undefined}>
      {children}
    </p>
  );
}

function SleepWarning() {
  const { t } = useI18n();
  return (
    <p className="text-xs px-3 py-2 rounded border" style={{ borderColor: "var(--yellow)", color: "var(--yellow)" }}>
      {t("rc.sleepWarning")}
    </p>
  );
}

function StatusBadge({ status }: { status: string }) {
  const { t } = useI18n();
  const color = statusColor(status);
  return (
    <span
      className="inline-block px-1.5 py-0.5 rounded border text-[11px] whitespace-nowrap"
      style={{ borderColor: color, color }}
    >
      {t(statusKey(status))}
    </span>
  );
}

function siteName(sites: SiteInfo[], id: string): string {
  return sites.find((s) => s.id === id)?.name ?? id;
}

// ---------------------------------------------------------------------------
// 開始フォームと確認ダイアログ
// ---------------------------------------------------------------------------

function LoopForm({
  sites, siteState, running, busySiteIds, onStarted,
}: {
  sites: SiteInfo[];
  siteState: SiteListState;
  running: LoopSummary | null;
  busySiteIds: string[];
  onStarted: (loopId: string) => void;
}) {
  const { t } = useI18n();
  const keyPresent = useSettingsKeyPresent();
  // 管理パスワードが無効（SETTINGS_SECRET_ENABLED が true でない）ならキーは要らない（51番）
  const { adminEnabled } = useFeatures();
  const [siteId, setSiteId] = useState("");
  const [hours, setHours] = useState(LOOP_HOURS_DEFAULT);
  const [maxCycles, setMaxCycles] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!siteId && sites.length === 1) setSiteId(sites[0].id);
  }, [sites, siteId]);

  const site = sites.find((s) => s.id === siteId);
  const form = validateLoopForm({ hours, maxCycles });
  const blockers: string[] = [];
  if (adminEnabled && !keyPresent) blockers.push(t("pcap.block.noKey"));
  if (running) blockers.push(t("rc.block.running"));
  if (siteId && busySiteIds.includes(siteId)) blockers.push(t("rc.block.captureRunning"));
  if (!siteId) blockers.push(t("pcap.block.noSite"));
  if (site && site.ap_count === 0) blockers.push(t("rc.block.noAps"));
  for (const k of form.errors) blockers.push(t(k, { min: LOOP_HOURS_MIN, max: LOOP_HOURS_MAX }));
  // 管理パスワードの欠如はサーバが理由を返すので、押せるようにしておく（押すと拒否の理由が出る）
  const hardBlockers = blockers.filter((b) => b !== t("pcap.block.noKey"));

  return (
    <section className="border rounded-lg p-4 space-y-3" style={cardStyle}>
      <h2 className="text-sm font-semibold" style={{ color: "var(--cyan)" }}>{t("rc.form.title")}</h2>
      <p className="text-xs" style={{ color: "var(--text-secondary)" }}>{t("rc.form.help")}</p>
      <SleepWarning />

      <div className="flex flex-wrap items-end gap-4 text-xs" style={{ color: "var(--text-secondary)" }}>
        <div className="flex flex-col gap-1">
          {t("pcap.site")}
          <SiteDropdown sites={sites} value={siteId} onChange={setSiteId} state={siteState} />
          {sites.length === 0 && <SiteListError error={siteState.error} onRetry={siteState.retry} />}
        </div>
        <label className="flex flex-col gap-1">
          {t("rc.form.hours", { min: LOOP_HOURS_MIN, max: LOOP_HOURS_MAX })}
          <input
            type="number"
            min={LOOP_HOURS_MIN}
            max={LOOP_HOURS_MAX}
            value={Number.isNaN(hours) ? "" : hours}
            onChange={(e) => setHours(parseInt(e.target.value, 10))}
            className="px-2 py-1.5 rounded border text-sm w-24"
            style={inputStyle}
          />
        </label>
        <label className="flex flex-col gap-1">
          {t("rc.form.maxCycles")}
          <input
            type="number"
            min={1}
            value={maxCycles}
            placeholder={t("rc.form.maxCyclesPlaceholder")}
            onChange={(e) => setMaxCycles(e.target.value)}
            className="px-2 py-1.5 rounded border text-sm w-40"
            style={inputStyle}
          />
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <button
          onClick={() => { setErr(null); setConfirming(true); }}
          disabled={hardBlockers.length > 0}
          className="flex items-center gap-1.5 px-4 py-2 rounded border text-sm disabled:opacity-40"
          style={buttonStyle}
        >
          {t("rc.form.start")}
        </button>
        {blockers.length > 0 && (
          <span className="text-xs" style={{ color: "var(--text-muted)" }}>{blockers.join(" / ")}</span>
        )}
      </div>
      {err && <Notice kind="error">{err}</Notice>}

      {confirming && site && (
        <ConfirmDialog
          site={site}
          hours={hours}
          maxCycles={form.maxCycles}
          onClose={() => setConfirming(false)}
          onStarted={(id) => { setConfirming(false); onStarted(id); }}
          onError={(m) => { setConfirming(false); setErr(m); }}
        />
      )}
    </section>
  );
}

function ConfirmDialog({
  site, hours, maxCycles, onClose, onStarted, onError,
}: {
  site: SiteInfo;
  hours: number;
  maxCycles: number | null;
  onClose: () => void;
  onStarted: (loopId: string) => void;
  onError: (message: string) => void;
}) {
  const { t } = useI18n();
  const [agreed, setAgreed] = useState(false);
  const [busy, setBusy] = useState(false);

  const start = async () => {
    setBusy(true);
    try {
      const r = await startLoop({ site_id: site.id, max_hours: hours, max_cycles: maxCycles, confirm: agreed });
      onStarted(r.loop_id);
    } catch (e) {
      onError(loopErrorText(e, t));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell onClose={onClose} title={t("rc.confirm.title")} widthClass="max-w-lg" dismissible={!busy}
      bodyClass="p-5 space-y-4">
      <dl className="text-xs grid grid-cols-[auto_1fr] gap-x-4 gap-y-1" style={{ color: "var(--text-secondary)" }}>
        <dt>{t("pcap.site")}</dt><dd style={{ color: "var(--text-primary)" }}>{site.name}</dd>
        <dt>{t("rc.confirm.limit")}</dt>
        <dd style={{ color: "var(--text-primary)" }}>
          {maxCycles === null
            ? t("rc.confirm.limitHours", { h: hours })
            : t("rc.confirm.limitBoth", { h: hours, n: maxCycles })}
        </dd>
      </dl>
      <SleepWarning />
      <label className="flex items-start gap-2 text-sm cursor-pointer" style={{ color: "var(--text-primary)" }}>
        <input
          type="checkbox"
          className="mt-1"
          checked={agreed}
          onChange={(e) => setAgreed(e.target.checked)}
        />
        <span>{t("rc.confirm.check", { n: site.ap_count })}</span>
      </label>
      <div className="flex justify-end gap-2">
        <button onClick={onClose} disabled={busy} className="px-3 py-1.5 rounded border text-xs disabled:opacity-40"
          style={{ borderColor: "var(--chart-grid)", color: "var(--text-secondary)" }}>
          {t("rc.confirm.cancel")}
        </button>
        <button onClick={start} disabled={!agreed || busy}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded border text-xs disabled:opacity-40"
          style={{ borderColor: "var(--red)", color: "var(--red)" }}>
          {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
          {t("rc.confirm.start")}
        </button>
      </div>
    </ModalShell>
  );
}

// ---------------------------------------------------------------------------
// AP ごとの件数（1 周分）
// ---------------------------------------------------------------------------

/** ビーコン確認の詳細（件数・聞き手の台数・確認不可の理由） */
function BeaconDetail({ c }: { c: LoopApCount }) {
  const { t } = useI18n();
  const b = c.beacon;
  if (!b) return null;
  const k = b.listeners.length;
  if (b.result === "heard") {
    return <>{t("rc.beacon.heard", { n: b.target_beacons ?? 0, k })}</>;
  }
  if (b.result === "not_heard") {
    return (
      <>
        {t("rc.beacon.notHeard", { k, o: b.other_beacons ?? 0 })}
        {b.control && <span className="ml-1">/ {t("rc.beacon.control", { ch: b.control.channel })}</span>}
      </>
    );
  }
  return <>{t(beaconReasonKey(b.reason))}</>;
}

/** 合格した判定の証拠（52番）: AP 1 台について、実際に取れたパケット 1 件の中身 */
function EvidenceView({ e, cycle, loading, failed }: { e: LoopEvidence | undefined; cycle: LoopCycle; loading?: boolean; failed?: boolean }) {
  const { t } = useI18n();
  const { timezone } = useTimezone();
  if (loading) return <p className="text-xs" style={{ color: "var(--text-muted)" }}>{t("rc.ev.loading")}</p>;
  if (failed && !e) return <p className="text-xs" style={{ color: "var(--yellow)" }}>{t("rc.ev.fetchFailed")}</p>;
  if (!e) return <p className="text-xs" style={{ color: "var(--text-muted)" }}>{t("rc.ev.notRecorded")}</p>;
  if (e.kind === "none" || !e.ts) {
    return <p className="text-xs" style={{ color: "var(--text-muted)" }}>{t("rc.ev.none")}</p>;
  }
  const pickKey = evidencePickKey(e.pick);
  const dir = e.direction === "tx" || e.direction === "rx" ? e.direction : "unknown";
  const rows: [string, string][] = [
    [t("rc.ev.time"), `${toLocalString(e.ts, timezone)}${microSuffix(e.ts_us)}`],
    [t("rc.ev.direction"), t(`rc.ev.dir.${dir}`)],
    [t("rc.ev.frame"), e.frame_kind ?? "-"],
    [t("rc.ev.src"), formatMacLabel(e.src_mac, t)],
    [t("rc.ev.dst"), formatMacLabel(e.dst_mac, t)],
    [t("rc.ev.bssid"), formatMacLabel(e.bssid, t)],
    [t("rc.ev.freq"), e.freq_mhz == null ? "-" : `${e.freq_mhz} MHz${e.channel == null ? "" : ` / ch ${e.channel}`}`],
    [t("rc.ev.signal"), formatSignal(e.signal_dbm)],
    [t("rc.ev.retry"), t(e.retry ? "rc.ev.retry.yes" : "rc.ev.retry.no")],
    [t("rc.ev.length"), e.length == null ? "-" : t("rc.ev.bytes", { n: e.length })],
    [t("rc.ev.position"), e.pkt_index == null ? "-" : t("rc.ev.positionValue", { n: e.pkt_index })],
  ];
  const names = e.listeners.map((l) => l.ap_name || l.ap_mac).join(", ");
  return (
    <div className="text-xs space-y-1" data-testid="loop-evidence">
      <p className="font-semibold" style={{ color: "var(--text-secondary)" }}>
        {t("rc.ev.title")}: {t(evidenceKindKey(e.kind))}
        {pickKey ? ` / ${t(pickKey)}` : ""}
      </p>
      <dl className="grid gap-x-4 gap-y-0.5" style={{ gridTemplateColumns: "max-content 1fr" }}>
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt style={{ color: "var(--text-muted)" }}>{k}</dt>
            <dd className="font-mono" style={{ color: "var(--text-primary)" }}>{v}</dd>
          </div>
        ))}
      </dl>
      {e.kind === "beacon_check" && names && (
        <p style={{ color: "var(--cyan)" }}>
          {t("rc.ev.listeners", { names })}
          {e.listeners.length > 1 && <span className="ml-1" style={{ color: "var(--text-muted)" }}>{t("rc.ev.listenersNote")}</span>}
        </p>
      )}
      {cycle.latest_pass && <p style={{ color: "var(--text-muted)" }}>{t("rc.ev.kept")}</p>}
    </div>
  );
}

function CountsTable({ cycle, detectedMacs, loopId }: { cycle: LoopCycle; detectedMacs?: Set<string>; loopId?: string }) {
  const { t } = useI18n();
  // 開いている AP の行（証拠を出す）
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  // 古い周回の証拠は一覧の応答に入っていないので、最初に行を開いたときに取る
  const [fetched, setFetched] = useState<LoopEvidence[] | null>(null);
  const [fetchFailed, setFetchFailed] = useState(false);
  const needFetch = open.size > 0 && cycle.evidence == null && fetched === null && !!loopId;
  useEffect(() => {
    if (!needFetch || !loopId) return;
    let alive = true;
    fetchCycleEvidence(loopId, cycle.cycle)
      .then((r) => { if (alive) setFetched(r.evidence); })
      .catch(() => { if (alive) { setFetchFailed(true); setFetched([]); } });
    return () => { alive = false; };
  }, [needFetch, loopId, cycle.cycle]);
  const evidenceList = cycle.evidence ?? fetched;
  const toggle = (mac: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(mac)) next.delete(mac);
      else next.add(mac);
      return next;
    });
  if (cycle.counts.length === 0) {
    return <p className="text-xs" style={{ color: "var(--text-muted)" }}>{t("rc.counts.none")}</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="text-xs">
        <thead>
          <tr style={{ color: "var(--text-muted)" }}>
            <th className="px-1 py-1" aria-hidden="true" />
            <th className="text-left px-2 py-1">{t("rc.counts.ap")}</th>
            <th className="text-right px-2 py-1">{t("rc.counts.channel")}</th>
            <th className="text-right px-2 py-1">{t("rc.counts.count")}</th>
            <th className="text-right px-2 py-1">{t("rc.counts.recapture")}</th>
            <th className="text-left px-2 py-1">{t("rc.counts.verdict")}</th>
            <th className="text-left px-2 py-1">{t("rc.counts.beacon")}</th>
          </tr>
        </thead>
        <tbody>
          {cycle.counts.map((c) => {
            // 47 番の記録（ビーコン確認なし）で検出した AP も赤で出す
            const v = detectedMacs?.has(c.ap_mac) ? "detected" : apVerdict(c);
            const dead = v === "detected";
            const color = verdictColor(v);
            const isOpen = open.has(c.ap_mac);
            return (
              <Fragment key={c.ap_mac}>
              <tr
                className="border-t"
                style={{
                  borderColor: "var(--chart-grid)",
                  color: dead ? "var(--red)" : "var(--text-primary)",
                  backgroundColor: dead ? "rgba(255,80,80,0.08)"
                    : v === "unverifiable" ? "rgba(255,200,0,0.06)" : undefined,
                }}
              >
                <td className="px-1 py-1">
                  <button type="button" onClick={() => toggle(c.ap_mac)} aria-expanded={isOpen}
                    aria-label={isOpen ? t("rc.ev.close") : t("rc.ev.open")}
                    title={isOpen ? t("rc.ev.close") : t("rc.ev.open")}
                    className="w-5 text-center" style={{ color: "var(--cyan)" }}>
                    {isOpen ? "▾" : "▸"}
                  </button>
                </td>
                <td className="px-2 py-1">{c.ap_name || c.ap_mac}</td>
                <td className="px-2 py-1 text-right font-mono">{c.channel ?? "-"}</td>
                <td className="px-2 py-1 text-right font-mono">{c.count ?? "-"}</td>
                <td className="px-2 py-1 text-right font-mono">{c.recaptured ? (c.recapture_count ?? "-") : ""}</td>
                <td className="px-2 py-1 whitespace-nowrap">
                  {v === "pending" ? (
                    <span style={{ color }}>{t(verdictKey(v))}</span>
                  ) : (
                    <span className="inline-block px-1.5 py-0.5 rounded border text-[11px]"
                      style={{ borderColor: color, color, fontWeight: dead ? 600 : undefined }}>
                      {t(verdictKey(v))}
                    </span>
                  )}
                </td>
                <td className="px-2 py-1" style={{ color: dead ? "var(--red)" : v === "unverifiable" ? "var(--yellow)" : "var(--text-secondary)" }}>
                  <BeaconDetail c={c} />
                </td>
              </tr>
              {isOpen && (
                <tr style={{ backgroundColor: "rgba(0,200,255,0.04)" }}>
                  <td />
                  <td colSpan={6} className="px-2 py-2">
                    <EvidenceView e={evidenceOf(evidenceList, c.ap_mac)} cycle={cycle} loading={evidenceList === null} failed={fetchFailed} />
                  </td>
                </tr>
              )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function cycleSeconds(c: LoopCycle): number | null {
  if (!c.restart_sent_at || !c.finished_at) return null;
  const a = Date.parse(c.restart_sent_at);
  const b = Date.parse(c.finished_at);
  return Number.isNaN(a) || Number.isNaN(b) ? null : Math.max(0, (b - a) / 1000);
}

function bootSeconds(c: LoopCycle): number | null {
  if (!c.restart_sent_at || !c.all_up_at) return null;
  const a = Date.parse(c.restart_sent_at);
  const b = Date.parse(c.all_up_at);
  return Number.isNaN(a) || Number.isNaN(b) ? null : Math.max(0, (b - a) / 1000);
}

// ---------------------------------------------------------------------------
// 実行中
// ---------------------------------------------------------------------------

function RunningView({ loop, sites, onCancelled }: { loop: LoopDetail; sites: SiteInfo[]; onCancelled: () => void }) {
  const { t } = useI18n();
  const now = useNow(true);
  const [busy, setBusy] = useState(false);
  const [requested, setRequested] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const stop = async () => {
    setBusy(true);
    setErr(null);
    try {
      await cancelLoop(loop.loop_id);
      setRequested(true);
      onCancelled();
    } catch (e) {
      setErr(loopErrorText(e, t));
    } finally {
      setBusy(false);
    }
  };

  const elapsed = secondsSince(loop.started_at, now);
  const remaining = secondsUntil(loop.deadline_at, now);
  const phaseElapsed = secondsSince(loop.phase_started_at, now);
  const pk = phaseKey(loop.phase);
  const lastDone = [...loop.cycles].reverse().find((c) => c.status === "passed" || c.counts.length > 0);

  return (
    <section className="border rounded-lg p-4 space-y-3" style={{ ...cardStyle, borderColor: "var(--cyan)" }}
      aria-live="polite">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold flex items-center gap-2" style={{ color: "var(--cyan)" }}>
          <Loader2 className="w-4 h-4 animate-spin" />
          {t("rc.run.title", { site: siteName(sites, loop.site_id) })}
        </h2>
        <button
          onClick={stop}
          disabled={busy || requested}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded border text-xs disabled:opacity-40"
          style={{ borderColor: "var(--red)", color: "var(--red)" }}
        >
          {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Square className="w-3.5 h-3.5" />}
          {requested ? t("rc.run.stopping") : t("rc.run.stop")}
        </button>
      </div>
      <dl className="text-xs grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div>
          <dt style={{ color: "var(--text-muted)" }}>{t("rc.run.cycle")}</dt>
          <dd className="font-mono text-sm" style={{ color: "var(--text-primary)" }}>
            {loop.max_cycles ? `${loop.current_cycle} / ${loop.max_cycles}` : loop.current_cycle}
          </dd>
        </div>
        <div>
          <dt style={{ color: "var(--text-muted)" }}>{t("rc.run.phase")}</dt>
          <dd className="text-sm" style={{ color: "var(--text-primary)" }}>
            {pk ? t(pk) : t("rc.phase.starting")}
            {phaseElapsed !== null && (
              <span className="ml-1 font-mono text-xs" style={{ color: "var(--text-muted)" }}>
                ({formatDuration(phaseElapsed)})
              </span>
            )}
          </dd>
        </div>
        <div>
          <dt style={{ color: "var(--text-muted)" }}>{t("rc.run.elapsed")}</dt>
          <dd className="font-mono text-sm" style={{ color: "var(--text-primary)" }}>
            {elapsed === null ? "-" : formatDuration(elapsed)}
          </dd>
        </div>
        <div>
          <dt style={{ color: "var(--text-muted)" }}>{t("rc.run.remaining")}</dt>
          <dd className="font-mono text-sm" style={{ color: "var(--text-primary)" }}>
            {remaining === null ? "-" : formatDuration(remaining)}
          </dd>
        </div>
      </dl>
      <p className="text-xs" style={{ color: "var(--text-muted)" }}>{t("rc.run.serverSide")}</p>
      {requested && <Notice kind="info">{t("rc.run.stopRequested")}</Notice>}
      {err && <Notice kind="error">{err}</Notice>}
      <LatestPassDownload loop={loop} />
      <div>
        <h3 className="text-xs font-semibold mb-1" style={{ color: "var(--text-secondary)" }}>
          {lastDone ? t("rc.run.lastCounts", { n: lastDone.cycle }) : t("rc.run.noCountsYet")}
        </h3>
        {lastDone && <CountsTable cycle={lastDone} loopId={loop.loop_id} />}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// 終わったループ（止まった理由・検出した AP・周回ごとの詳細）
// ---------------------------------------------------------------------------

function StopReason({ loop }: { loop: LoopDetail }) {
  const { t } = useI18n();
  const key = stopKey(loop.stop_code);
  const d = loop.stop_detail ?? {};
  const color = statusColor(loop.status);
  return (
    <div className="space-y-2">
      <p className="text-sm" style={{ color }} role={loop.status === "detected" ? "alert" : undefined}>
        {key ? t(key, { n: typeof d.consecutive === "number" ? d.consecutive : "-" }) : (loop.stop_code ?? t("rc.status.unknown"))}
      </p>
      {(loop.stop_code === "boot_timeout" || loop.stop_code === "aps_not_ready") && Array.isArray(d.aps) && d.aps.length > 0 && (
        <ul className="text-xs list-disc ml-5" style={{ color: "var(--yellow)" }}>
          {d.aps.map((a) => (
            <li key={a.ap_mac}>
              {a.ap_name || a.ap_mac}: {t(bootReasonKey(a.reason))}
              {a.resent ? ` ${t("rc.boot.resent")}` : ""}
            </li>
          ))}
        </ul>
      )}
      {loop.stop_code === "restart_failed" && typeof d.http === "number" && (
        <p className="text-xs" style={{ color: "var(--text-muted)" }}>HTTP {d.http}</p>
      )}
      {d.own_capture_running === true && <Notice kind="error">{t("rc.stop.ownCaptureRunning")}</Notice>}
    </div>
  );
}

function DetectedList({ loop }: { loop: LoopDetail }) {
  const { t } = useI18n();
  const { timezone } = useTimezone();
  if (loop.detected.length === 0) return null;
  return (
    <div className="border rounded p-3" style={{ borderColor: "var(--red)", backgroundColor: "rgba(255,80,80,0.06)" }}>
      <h3 className="text-xs font-semibold mb-1" style={{ color: "var(--red)" }}>{t("rc.detected.title")}</h3>
      <ul className="text-sm space-y-0.5" style={{ color: "var(--red)" }}>
        {loop.detected.map((a) => (
          <li key={a.ap_mac}>
            <span className="font-semibold">{a.ap_name || a.ap_mac}</span>
            <span className="ml-2 text-xs">
              {t("rc.detected.detail", { ch: a.channel ?? "-", n: a.cycle })}
              {typeof a.listeners === "number" && a.listeners > 0 ? ` / ${t("rc.detected.listeners", { k: a.listeners })}` : ""}
              {a.at ? ` / ${toLocalString(a.at, timezone)}` : ""}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function CycleDetails({ loop }: { loop: LoopDetail }) {
  const { t } = useI18n();
  const { timezone } = useTimezone();
  /** 周回ごとの検出した AP（47 番の記録はビーコン確認が無いので、ループの detected から赤にする） */
  const detectedByCycle = useMemo(() => {
    const m = new Map<number, Set<string>>();
    loop.detected.forEach((a) => {
      if (!m.has(a.cycle)) m.set(a.cycle, new Set());
      m.get(a.cycle)?.add(a.ap_mac);
    });
    return m;
  }, [loop.detected]);
  if (loop.cycles.length === 0) {
    return <p className="text-xs" style={{ color: "var(--text-muted)" }}>{t("rc.cycles.empty")}</p>;
  }
  return (
    <div className="space-y-2">
      {[...loop.cycles].reverse().map((c) => {
        const total = cycleSeconds(c);
        const boot = bootSeconds(c);
        const stoppedHere = c.files.length > 0 || c.status === "detected" || c.status === "failed"
          || c.status === "unmeasured" || c.resent.length > 0;
        const vc = cycleVerdictCounts(c.counts);
        return (
          <details key={c.cycle} className="border rounded px-3 py-2" style={{ borderColor: "var(--chart-grid)" }}
            open={stoppedHere}>
            <summary className="text-xs cursor-pointer flex flex-wrap gap-x-4 gap-y-1" style={{ color: "var(--text-secondary)" }}>
              <span className="font-semibold" style={{ color: "var(--text-primary)" }}>{t("rc.cycles.no", { n: c.cycle })}</span>
              <span>{t(cycleStatusKey(c.status))}</span>
              <span>{c.restart_sent_at ? toLocalString(c.restart_sent_at, timezone) : "-"}</span>
              <span>{t("rc.cycles.boot")}: {boot === null ? "-" : formatDuration(boot)}</span>
              <span>{t("rc.cycles.total")}: {total === null ? "-" : formatDuration(total)}</span>
              {c.resent.length > 0 && <span style={{ color: "var(--yellow)" }}>{t("rc.cycles.resent", { n: c.resent.length })}</span>}
              {(c.retries ?? 0) > 0 && <span style={{ color: "var(--yellow)" }}>{t("rc.cycles.retries", { n: c.retries ?? 0 })}</span>}
              {c.capture_redone && <span style={{ color: "var(--yellow)" }}>{t("rc.cycles.redone")}</span>}
              {vc.quiet > 0 && <span style={{ color: "var(--cyan)" }}>{t("rc.cycles.quiet", { n: vc.quiet })}</span>}
              {vc.unverifiable > 0 && (
                <span style={{ color: "var(--yellow)" }}>{t("rc.cycles.unverifiable", { n: vc.unverifiable })}</span>
              )}
            </summary>
            <div className="mt-2 space-y-2">
              {c.status === "unmeasured" && (
                <p className="text-xs" style={{ color: "var(--yellow)" }}>{t("rc.cycles.unmeasuredNote")}</p>
              )}
              {c.resent.length > 0 && (
                <div className="text-xs" style={{ color: "var(--yellow)" }}>
                  <p className="font-semibold">{t("rc.resent.title")}</p>
                  <ul className="list-disc ml-5">
                    {c.resent.map((r) => {
                      const name = c.counts.find((x) => x.ap_mac === r.ap_mac)?.ap_name || r.ap_mac;
                      const missing = missingEvidenceKeys(r.evidence).map((k) => t(k)).join(" / ") || "-";
                      return (
                        <li key={r.ap_mac}>
                          {t("rc.resent.row", { name, sec: r.at_seconds ?? "-", missing })}
                          {r.post_unknown ? ` ${t("rc.resent.postUnknown")}` : ""}
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}
              <CountsTable cycle={c} detectedMacs={detectedByCycle.get(c.cycle)} loopId={loop.loop_id} />
              {c.files.length > 0 && (
                <div className="flex flex-wrap gap-3 text-xs">
                  {c.files.map((f) => (
                    <DownloadLink
                      key={`${f.run_id}-${f.capture_id}`}
                      href={getPcapFileUrl(f.run_id, f.capture_id)}
                      auth
                      download
                      className="underline"
                      style={{ color: "var(--cyan)" }}
                    >
                      {f.kind === "beacon"
                        ? t("rc.cycles.beaconFile", { n: f.ap_macs.length })
                        : t("rc.cycles.file", { i: f.group + 1, n: f.ap_macs.length })}
                    </DownloadLink>
                  ))}
                </div>
              )}
            </div>
          </details>
        );
      })}
    </div>
  );
}

/** 最新の合格周回の pcapng（zip）。マスク中は DownloadLink が無効にする */
function LatestPassDownload({ loop }: { loop: LoopDetail }) {
  const { t } = useI18n();
  const cycle = [...loop.cycles].reverse().find((c) => c.latest_pass && c.files.length > 0);
  return (
    <div className="text-xs">
      {cycle ? (
        <DownloadLink href={getLatestPassUrl(loop.loop_id)} auth download className="underline" style={{ color: "var(--cyan)" }}>
          {t("rc.latestPass.download")}{t("rc.latestPass.cycle", { n: cycle.cycle })}
        </DownloadLink>
      ) : (
        <span style={{ color: "var(--text-muted)" }}>{t("rc.latestPass.none")}</span>
      )}
    </div>
  );
}

function FinishedView({ loop, sites }: { loop: LoopDetail; sites: SiteInfo[] }) {
  const { t } = useI18n();
  const { timezone } = useTimezone();
  return (
    <section className="border rounded-lg p-4 space-y-3"
      style={{ ...cardStyle, borderColor: loop.status === "detected" ? "var(--red)" : "var(--border-cyan)" }}>
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-sm font-semibold" style={{ color: "var(--cyan)" }}>
          {t("rc.done.title", { site: siteName(sites, loop.site_id) })}
        </h2>
        <StatusBadge status={loop.status} />
        <span className="text-xs" style={{ color: "var(--text-muted)" }}>
          {loop.started_at ? toLocalString(loop.started_at, timezone) : "-"}
          {" → "}
          {loop.finished_at ? toLocalString(loop.finished_at, timezone) : "-"}
          {" / "}
          {t("rc.done.cycles", { n: loop.cycles_done })}
        </span>
      </div>
      <StopReason loop={loop} />
      <DetectedList loop={loop} />
      <LatestPassDownload loop={loop} />
      <CycleDetails loop={loop} />
    </section>
  );
}

// ---------------------------------------------------------------------------
// 判定の流れ（折りたたみ）
// ---------------------------------------------------------------------------

function LoopExplain() {
  const { t } = useI18n();
  return (
    <details className="text-xs border rounded-lg" style={cardStyle}>
      <summary className="px-4 py-2 cursor-pointer" style={{ color: "var(--cyan)" }}>{t("rc.explain.summary")}</summary>
      <div className="px-4 pb-3 space-y-1.5" style={{ color: "var(--text-secondary)" }}>
        <p>{t("rc.explain.capture")}</p>
        <p>{t("rc.explain.recapture")}</p>
        <p>{t("rc.explain.beacon")}</p>
        <p style={{ color: verdictColor("quiet") }}>{t("rc.explain.quiet")}</p>
        <p style={{ color: verdictColor("detected") }}>{t("rc.explain.detected")}</p>
        <p style={{ color: verdictColor("unverifiable") }}>{t("rc.explain.unverifiable")}</p>
        <p style={{ color: "var(--text-muted)" }}>{t("rc.explain.limit")}</p>
      </div>
    </details>
  );
}

// ---------------------------------------------------------------------------
// 履歴
// ---------------------------------------------------------------------------

function LoopHistory({
  loops, sites, selectedId, onSelect, onDeleted,
}: {
  loops: LoopSummary[];
  sites: SiteInfo[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onDeleted: (id: string) => void;
}) {
  const { t } = useI18n();
  const { timezone } = useTimezone();
  const [err, setErr] = useState<string | null>(null);

  const remove = async (id: string) => {
    setErr(null);
    try {
      await deleteLoop(id);
      onDeleted(id);
    } catch (e) {
      setErr(loopErrorText(e, t));
    }
  };

  return (
    <section className="border rounded-lg p-4" style={cardStyle}>
      <h2 className="text-sm font-semibold mb-2" style={{ color: "var(--cyan)" }}>{t("rc.history.title")}</h2>
      {loops.length === 0 ? (
        <p className="text-xs" style={{ color: "var(--text-muted)" }}>{t("rc.history.empty")}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="text-xs w-full">
            <thead>
              <tr style={{ color: "var(--text-muted)" }}>
                <th className="text-left px-2 py-1">{t("pcap.history.when")}</th>
                <th className="text-left px-2 py-1">{t("pcap.site")}</th>
                <th className="text-right px-2 py-1">{t("rc.history.cycles")}</th>
                <th className="text-left px-2 py-1">{t("pcap.history.status")}</th>
                <th className="text-left px-2 py-1">{t("rc.history.reason")}</th>
                <th className="px-2 py-1" />
              </tr>
            </thead>
            <tbody>
              {loops.map((l) => {
                const sk = stopKey(l.stop_code);
                return (
                  <tr
                    key={l.loop_id}
                    className="border-t"
                    style={{
                      borderColor: "var(--chart-grid)",
                      backgroundColor: l.loop_id === selectedId ? "rgba(0,212,255,0.06)" : undefined,
                    }}
                  >
                    <td className="px-2 py-1 font-mono">{l.created_at ? toLocalString(l.created_at, timezone) : "-"}</td>
                    <td className="px-2 py-1">{siteName(sites, l.site_id)}</td>
                    <td className="px-2 py-1 text-right">
                      {isLoopActive(l.status) ? l.current_cycle : l.cycles_done}
                      {l.max_cycles ? ` / ${l.max_cycles}` : ""}
                    </td>
                    <td className="px-2 py-1"><StatusBadge status={l.status} /></td>
                    <td className="px-2 py-1" style={{ color: "var(--text-secondary)" }}>
                      {isLoopActive(l.status) ? "" : sk ? t(sk) : (l.stop_code ?? "")}
                    </td>
                    <td className="px-2 py-1 text-right whitespace-nowrap">
                      <button onClick={() => onSelect(l.loop_id)} className="mr-3" style={{ color: "var(--cyan)" }}>
                        {t("pcap.history.show")}
                      </button>
                      {!isLoopActive(l.status) && (
                        <button
                          onClick={() => remove(l.loop_id)}
                          aria-label={t("pcap.history.delete")}
                          title={t("pcap.history.delete")}
                          style={{ color: "var(--red)" }}
                        >
                          <Trash2 className="w-3.5 h-3.5 inline" />
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {err && <Notice kind="error">{err}</Notice>}
    </section>
  );
}

// ---------------------------------------------------------------------------
// タブ本体
// ---------------------------------------------------------------------------

export default function RadioLoopTab({
  sites, siteState, busySiteIds,
}: {
  sites: SiteInfo[];
  siteState: SiteListState;
  /** 単発キャプチャを実行中のサイト（同じサイトでは開始できない） */
  busySiteIds: string[];
}) {
  const { data: listResp, mutate: mutateList } = useSWR("rc-loops", fetchLoops, { refreshInterval: 5000 });
  const loops = useMemo(() => listResp?.items ?? [], [listResp]);
  const running = loops.find((l) => isLoopActive(l.status)) ?? null;
  const [selectedId, setSelectedId] = useState<string | null>(null);

  // 開き直したとき: 実行中のループがあればそれを、無ければ最新のループを表示する
  useEffect(() => {
    if (selectedId || loops.length === 0) return;
    setSelectedId((running ?? loops[0]).loop_id);
  }, [loops, running, selectedId]);

  const { data: loop, mutate: mutateLoop } = useSWR(
    selectedId ? ["rc-loop", selectedId] : null,
    () => fetchLoop(selectedId as string),
    { refreshInterval: (latest) => (latest && isLoopActive(latest.status) ? 3000 : 0) },
  );

  // 実行中 → 終了に変わったら一覧も更新する
  const loopStatus = loop?.status;
  useEffect(() => {
    if (loopStatus && !isLoopActive(loopStatus)) void mutateList();
  }, [loopStatus, mutateList]);

  return (
    <div className="space-y-4">
      <LoopForm
        sites={sites}
        siteState={siteState}
        running={running}
        busySiteIds={busySiteIds}
        onStarted={(id) => { setSelectedId(id); void mutateList(); }}
      />
      <LoopExplain />
      {loop && isLoopActive(loop.status) && (
        <RunningView loop={loop} sites={sites} onCancelled={() => { void mutateLoop(); }} />
      )}
      {loop && !isLoopActive(loop.status) && <FinishedView loop={loop} sites={sites} />}
      <LoopHistory
        loops={loops}
        sites={sites}
        selectedId={selectedId}
        onSelect={setSelectedId}
        onDeleted={async (id) => {
          try { await mutateList(); } catch { /* 次の自動更新で取り直す */ }
          setSelectedId((cur) => (cur === id ? null : cur));
        }}
      />
    </div>
  );
}
