/**
 * Radio Stuck Check の「再起動ループ検証」の純データ・純関数（React に依存しない。tests/radioLoop.test.mjs から直接読む）。
 *
 * このファイルは他のモジュールを import しない（`node --test` から直接読むため）。
 * 値はバックエンドの pcap/loop.py（HOURS_*、PHASE_*、STATUS_*、STOP_*）と一致させる。
 */

// ---------------------------------------------------------------------------
// 入力
// ---------------------------------------------------------------------------

export const LOOP_HOURS_DEFAULT = 24;
export const LOOP_HOURS_MIN = 1;
export const LOOP_HOURS_MAX = 168;

export interface LoopFormInput {
  hours: number;
  /** 空欄なら無制限 */
  maxCycles: string;
}

export interface LoopFormResult {
  /** 入力の誤り（i18n キー）。空なら開始できる */
  errors: string[];
  maxCycles: number | null;
}

export function validateLoopForm(input: LoopFormInput): LoopFormResult {
  const errors: string[] = [];
  const h = input.hours;
  if (!Number.isInteger(h) || h < LOOP_HOURS_MIN || h > LOOP_HOURS_MAX) errors.push("rc.block.hours");
  let maxCycles: number | null = null;
  const raw = input.maxCycles.trim();
  if (raw !== "") {
    const n = Number(raw);
    if (!/^\d+$/.test(raw) || !Number.isInteger(n) || n < 1) errors.push("rc.block.cycles");
    else maxCycles = n;
  }
  return { errors, maxCycles };
}

// ---------------------------------------------------------------------------
// 状態・段階・止まった理由
// ---------------------------------------------------------------------------

export const LOOP_PHASES = ["restarting", "booting", "settling", "capturing", "recapturing"] as const;
export const LOOP_STATUSES = [
  "queued", "running", "completed", "detected", "failed", "cancelled", "interrupted",
] as const;
export const LOOP_STOP_CODES = [
  "detected", "boot_timeout", "restart_forbidden", "restart_failed", "capture_busy",
  "capture_forbidden", "capture_failed", "stats_failed", "no_aps", "aps_not_ready", "time_limit", "max_cycles",
  "cancelled", "interrupted", "unexpected",
] as const;
/** boot_timeout / aps_not_ready のときの AP ごとの理由 */
export const BOOT_REASONS = ["not_connected", "not_rebooted", "no_channel", "invalid_id"] as const;

export function isLoopActive(status: string | null | undefined): boolean {
  return status === "queued" || status === "running";
}

export function phaseKey(phase: string | null | undefined): string | null {
  return phase && (LOOP_PHASES as readonly string[]).includes(phase) ? `rc.phase.${phase}` : null;
}

export function statusKey(status: string | null | undefined): string {
  return status && (LOOP_STATUSES as readonly string[]).includes(status) ? `rc.status.${status}` : "rc.status.unknown";
}

export function stopKey(code: string | null | undefined): string | null {
  return code && (LOOP_STOP_CODES as readonly string[]).includes(code) ? `rc.stop.${code}` : null;
}

/** 周回の状態（pcap_loop_cycles.status） */
export const CYCLE_STATUSES = ["running", "passed", "detected", "failed", "cancelled", "interrupted"] as const;

export function cycleStatusKey(status: string | null | undefined): string {
  return status && (CYCLE_STATUSES as readonly string[]).includes(status) ? `rc.cycleStatus.${status}` : "rc.status.unknown";
}

export function bootReasonKey(reason: string | null | undefined): string {
  return reason && (BOOT_REASONS as readonly string[]).includes(reason) ? `rc.boot.${reason}` : "rc.boot.unknown";
}

/** 状態の色。detected = 赤、failed/interrupted = 黄、completed = 緑、cancelled = 灰、実行中 = シアン */
export function statusColor(status: string | null | undefined): string {
  switch (status) {
    case "detected": return "var(--red)";
    case "failed":
    case "interrupted": return "var(--yellow)";
    case "completed": return "var(--green)";
    case "queued":
    case "running": return "var(--cyan)";
    default: return "var(--text-muted)";
  }
}

// ---------------------------------------------------------------------------
// 時間
// ---------------------------------------------------------------------------

/** 秒を「h:mm:ss」（1 時間未満は「m:ss」）にする。負や NaN は 0 */
export function formatDuration(seconds: number): string {
  const s = Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) : 0;
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(sec)}` : `${m}:${pad(sec)}`;
}

/** ISO 時刻からの経過秒（無ければ null） */
export function secondsSince(iso: string | null | undefined, now: number): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : Math.max(0, (now - t) / 1000);
}

/** ISO 時刻までの残り秒（無ければ null、過ぎていれば 0） */
export function secondsUntil(iso: string | null | undefined, now: number): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : Math.max(0, (t - now) / 1000);
}

// ---------------------------------------------------------------------------
// 左ナビの印
// ---------------------------------------------------------------------------

/** 検出で止まったループを「見た」印（localStorage）。ページを開くと付ける */
export const LOOP_ACK_STORAGE_KEY = "radioCheck.ackedLoop.v1";
/** 印を付けたことを同じタブの左ナビに知らせるイベント */
export const LOOP_ACK_EVENT = "radio-check-ack";

/** 赤い印を出す止まり方（無線が止まった疑い、または再起動から戻らない AP がある） */
export function isAlertStop(last: { status?: string | null; stop_code?: string | null } | null | undefined): boolean {
  if (!last) return false;
  return last.status === "detected" || last.stop_code === "boot_timeout";
}

export type NavBadge = "alert" | "running" | null;

/**
 * 左ナビの印。
 * - まだ見ていない検出（または起動待ちの時間切れ）があれば "alert"（赤）
 * - 実行中なら "running"
 * - それ以外は印なし
 */
export function navBadge(
  status: {
    running: { loop_id: string } | null;
    last: { loop_id: string; status?: string | null; stop_code?: string | null } | null;
  } | null | undefined,
  ackedLoopId: string | null,
): NavBadge {
  if (!status) return null;
  if (status.last && isAlertStop(status.last) && status.last.loop_id !== ackedLoopId) return "alert";
  if (status.running) return "running";
  return null;
}
