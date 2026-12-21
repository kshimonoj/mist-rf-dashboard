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

export const LOOP_PHASES = ["restarting", "booting", "settling", "capturing", "recapturing", "beacon_check"] as const;
export const LOOP_STATUSES = [
  "queued", "running", "completed", "detected", "failed", "cancelled", "interrupted",
] as const;
export const LOOP_STOP_CODES = [
  "detected", "boot_timeout", "restart_forbidden", "restart_failed", "capture_busy",
  "capture_forbidden", "capture_failed", "stats_failed", "comm_errors", "no_aps", "aps_not_ready", "time_limit", "max_cycles",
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
export const CYCLE_STATUSES = [
  "running", "passed", "detected", "failed", "cancelled", "interrupted", "unmeasured",
] as const;

export function cycleStatusKey(status: string | null | undefined): string {
  return status && (CYCLE_STATUSES as readonly string[]).includes(status) ? `rc.cycleStatus.${status}` : "rc.status.unknown";
}

/** 再送の根拠（再起動の証拠）。backend/pcap/loop.py の RebootEvidence と同じキー */
export const EVIDENCE_KEYS = ["disconnect", "uptime", "last_seen_gap"] as const;
export type RebootEvidence = Partial<Record<(typeof EVIDENCE_KEYS)[number], boolean>>;

/** 得られなかった証拠の i18n キー（再送は、証拠が 1 つも無かったときだけ行う。記録が無ければ空） */
export function missingEvidenceKeys(ev: RebootEvidence | null | undefined): string[] {
  if (!ev) return [];
  return EVIDENCE_KEYS.filter((k) => !ev[k]).map((k) => `rc.evidence.${k}`);
}

export function bootReasonKey(reason: string | null | undefined): string {
  return reason && (BOOT_REASONS as readonly string[]).includes(reason) ? `rc.boot.${reason}` : "rc.boot.unknown";
}

/** 状態の色。detected = 赤、failed/interrupted = 黄、completed = 緑、cancelled = 灰、実行中 = シアン */
export function statusColor(status: string | null | undefined): string {
  switch (status) {
    case "detected": return "var(--red)";
    case "failed":
    case "unmeasured":
    case "interrupted": return "var(--yellow)";
    case "completed": return "var(--green)";
    case "queued":
    case "running": return "var(--cyan)";
    default: return "var(--text-muted)";
  }
}

// ---------------------------------------------------------------------------
// AP ごとの判定（48番: 0 件の AP はビーコン確認の結果で「静か」「確認不可」「検出」に分ける）
// ---------------------------------------------------------------------------

/** ビーコン確認が「確認不可」になった理由（backend/pcap/beacon.py の R_*） */
export const BEACON_REASONS = [
  "no_listeners", "models_unavailable", "stats_failed", "target_no_radio", "channel_not_applied",
  "listeners_rejected", "nothing_received", "capture_failed",
] as const;

/**
 * 1 台の AP の判定。
 * - ok: 10 秒のキャプチャで 1 件以上
 * - recovered: 0 件だったが単独 30 秒の取り直しで 1 件以上
 * - quiet: 取り直しも 0 件だが、他の AP のスキャン無線にビーコンが聞こえた（静か。電波は出ている）
 * - unverifiable: 取り直しも 0 件で、ビーコンを確かめられなかった（止めない。黄）
 * - detected: 聞き手がいて、対象のビーコンが聞こえなかった（赤。ループは止まる）
 * - pending: 取り直し・ビーコン確認の途中、または記録が無い
 */
export type ApVerdict = "ok" | "recovered" | "quiet" | "unverifiable" | "detected" | "pending";
export const AP_VERDICTS: readonly ApVerdict[] = ["ok", "recovered", "quiet", "unverifiable", "detected", "pending"];

export interface ApCountLike {
  count: number | null;
  recaptured?: boolean;
  recapture_count?: number | null;
  beacon?: { result?: string | null } | null;
}

export function apVerdict(c: ApCountLike): ApVerdict {
  if (c.count !== null && c.count > 0) return "ok";
  if (c.count === null) return "pending";
  if (!c.recaptured || c.recapture_count === null || c.recapture_count === undefined) return "pending";
  if (c.recapture_count > 0) return "recovered";
  const r = c.beacon?.result;
  if (r === "heard") return "quiet";
  if (r === "not_heard") return "detected";
  if (r === "unverifiable") return "unverifiable";
  return "pending";
}

export function verdictKey(v: ApVerdict): string {
  return `rc.verdict.${v}`;
}

/** 判定の色。検出 = 赤、確認不可 = 黄、静か = シアン、正常・回復 = 緑 */
export function verdictColor(v: ApVerdict): string {
  switch (v) {
    case "detected": return "var(--red)";
    case "unverifiable": return "var(--yellow)";
    case "quiet": return "var(--cyan)";
    case "ok":
    case "recovered": return "var(--green)";
    default: return "var(--text-muted)";
  }
}

export function beaconReasonKey(reason: string | null | undefined): string {
  return reason && (BEACON_REASONS as readonly string[]).includes(reason)
    ? `rc.beaconReason.${reason}` : "rc.beaconReason.unknown";
}

/** 周回の中の「静か」「確認不可」「検出」の台数（周回の見出しに出す） */
export function cycleVerdictCounts(counts: ApCountLike[]): { quiet: number; unverifiable: number; detected: number } {
  const out = { quiet: 0, unverifiable: 0, detected: 0 };
  for (const c of counts) {
    const v = apVerdict(c);
    if (v === "quiet" || v === "unverifiable" || v === "detected") out[v] += 1;
  }
  return out;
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

// ---------------------------------------------------------------------------
// 合格した判定の証拠（52番）
// ---------------------------------------------------------------------------

export const EVIDENCE_KINDS = ["capture", "recapture", "beacon_check", "none"] as const;
export const EVIDENCE_PICKS = ["tx", "rx", "beacon"] as const;

export function evidenceKindKey(kind: string | null | undefined): string {
  return (EVIDENCE_KINDS as readonly string[]).includes(kind ?? "") ? `rc.ev.kind.${kind}` : "rc.ev.kind.unknown";
}

export function evidencePickKey(pick: string | null | undefined): string | null {
  return (EVIDENCE_PICKS as readonly string[]).includes(pick ?? "") ? `rc.ev.pick.${pick}` : null;
}

/** コロンなし 12 桁の 16 進を aa:bb:... にする。マスク後の値（同じ形）も同じ。それ以外はそのまま */
export function formatMac(mac: string | null | undefined): string {
  if (!mac) return "-";
  return /^[0-9a-fA-F]{12}$/.test(mac) ? mac.match(/../g)!.join(":") : mac;
}

/**
 * 宛先などの MAC の表示。broadcast は「ブロードキャスト」、multicast は「マルチキャスト + MAC」にする
 * （マスクの対象外のアドレス。classifyMac と同じ判定）。それ以外は formatMac と同じ。
 * `t` は i18n の翻訳関数。
 */
export function formatMacLabel(
  mac: string | null | undefined,
  t: (key: string) => string,
): string {
  const shown = formatMac(mac);
  const hex = (mac ?? "").trim().replace(/[:.-]/g, "").toLowerCase();
  if (!/^[0-9a-f]{12}$/.test(hex)) return shown;
  if (hex === "ffffffffffff") return t("mac.broadcast");
  return (parseInt(hex.slice(0, 2), 16) & 1) === 1 ? `${t("mac.multicast")} ${shown}` : shown;
}

export function formatSignal(dbm: number | null | undefined): string {
  return typeof dbm === "number" && Number.isFinite(dbm) ? `${dbm} dBm` : "-";
}

/** マイクロ秒の端数（".123456"）。秒までの表示（toLocalString）に足す */
export function microSuffix(tsUs: number | null | undefined): string {
  if (typeof tsUs !== "number" || !Number.isFinite(tsUs)) return "";
  return "." + String(((tsUs % 1_000_000) + 1_000_000) % 1_000_000).padStart(6, "0");
}

/** 周回の証拠から、AP の 1 件を探す */
export function evidenceOf<T extends { ap_mac: string }>(list: T[] | undefined | null, apMac: string): T | undefined {
  return (list ?? []).find((e) => e.ap_mac === apMac);
}
