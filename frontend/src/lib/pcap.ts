/**
 * 5GHz パケットキャプチャ画面の純データ・純関数（React に依存しない。tests/pcap.test.mjs から直接読む）。
 *
 * このファイルは他のモジュールを import しない（`node --test` から直接読むため）。
 */

// ---------------------------------------------------------------------------
// 判定の見せ方
// ---------------------------------------------------------------------------

export type PcapVerdict = "ok" | "suspect" | "dead" | "unknown" | "not_measured" | "excluded";

export interface VerdictStyle {
  /** i18n キー。null は表示しない（ok） */
  labelKey: string | null;
  /** 背景・文字の色（CSS 変数）。表示しないときは null */
  color: string | null;
}

/**
 * dead = 赤「停止の疑い」、suspect = 黄「要確認」（警報ではない）、
 * unknown = 灰「判定不可」、not_measured = 灰「未計測」、ok = 表示なし。
 * excluded（dual-5GHz の 2 本目）は既定で非表示。表示したときは灰「判定外」。
 */
export const VERDICT_STYLES: Record<PcapVerdict, VerdictStyle> = {
  dead: { labelKey: "pcap.verdict.dead", color: "var(--red)" },
  suspect: { labelKey: "pcap.verdict.suspect", color: "var(--yellow)" },
  unknown: { labelKey: "pcap.verdict.unknown", color: "var(--text-muted)" },
  not_measured: { labelKey: "pcap.verdict.not_measured", color: "var(--text-muted)" },
  excluded: { labelKey: "pcap.verdict.excluded", color: "var(--text-muted)" },
  ok: { labelKey: null, color: null },
};

export function verdictStyle(verdict: string): VerdictStyle {
  return VERDICT_STYLES[verdict as PcapVerdict] ?? VERDICT_STYLES.unknown;
}

// ---------------------------------------------------------------------------
// 要件2: 候補
// ---------------------------------------------------------------------------

/** 50番で判定不可（unknown）は無くなった（Mist のセッションの記録で判定するため） */
export type CandidateVerdict = "candidate" | "not_candidate";

/** 候補は既定でチェック、端末ありは既定でチェックなし */
export function defaultChecked(verdict: string): boolean {
  return verdict === "candidate";
}

export const CANDIDATE_LABEL_KEYS: Record<CandidateVerdict, string> = {
  candidate: "pcap.cand.candidate",
  not_candidate: "pcap.cand.not_candidate",
};

// ---------------------------------------------------------------------------
// 要件2: 時間帯の選び方（日付 + 時。表示のタイムゾーンで解釈する）
// ---------------------------------------------------------------------------

/** さかのぼれる日数（バックエンドの LOOKBACK_DAYS と同じ） */
export const LOOKBACK_DAYS = 7;
const HOUR_MS = 3600_000;

/** 表示のタイムゾーンでの日付（YYYY-MM-DD）と時（0〜23） */
export interface ZonedHour {
  date: string;
  hour: number;
}

function zonedParts(d: Date, tz: string): { y: number; mo: number; d: number; h: number; mi: number; s: number } {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  }).formatToParts(d);
  const get = (type: string) => Number(parts.find((p) => p.type === type)?.value ?? 0);
  return { y: get("year"), mo: get("month"), d: get("day"), h: get("hour") % 24, mi: get("minute"), s: get("second") };
}

/** tz の UTC からのずれ（ミリ秒、東が正） */
function tzOffsetMs(d: Date, tz: string): number {
  const p = zonedParts(d, tz);
  const asUtc = Date.UTC(p.y, p.mo - 1, p.d, p.h, p.mi, p.s);
  return asUtc - Math.floor(d.getTime() / 1000) * 1000;
}

const pad2 = (n: number) => String(n).padStart(2, "0");

/** 時刻を、表示のタイムゾーンの日付と時にする（分以下は切り捨て） */
export function toZonedHour(d: Date, tz: string): ZonedHour {
  const p = zonedParts(d, tz);
  return { date: `${p.y}-${pad2(p.mo)}-${pad2(p.d)}`, hour: p.h };
}

/** 表示のタイムゾーンの「日付 + 時（正時）」を時刻にする。日付の形が違えば null */
export function fromZonedHour(date: string, hour: number, tz: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!m || !Number.isInteger(hour) || hour < 0 || hour > 23) return null;
  const guess = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), hour);
  if (Number.isNaN(guess)) return null;
  let t = guess - tzOffsetMs(new Date(guess), tz);
  const off2 = tzOffsetMs(new Date(t), tz);
  if (guess - off2 !== t) t = guess - off2; // 夏時間の切り替わりの前後
  return new Date(t);
}

/**
 * 選べる範囲: 終わりは「現在の時間の終わり」（表示のタイムゾーンで正時に切り上げ）、始まりはその 7 日前。
 */
export function candidateRange(now: Date, tz: string): { lower: Date; upper: Date } {
  const z = toZonedHour(now, tz);
  const floor = fromZonedHour(z.date, z.hour, tz) ?? now;
  const upper = floor.getTime() === now.getTime() ? floor : new Date(floor.getTime() + HOUR_MS);
  return { lower: new Date(upper.getTime() - LOOKBACK_DAYS * 24 * HOUR_MS), upper };
}

export type CandidatePreset = "last1h" | "last3h" | "last24h" | "yesterdayWork" | "last7d";
export const CANDIDATE_PRESETS: readonly CandidatePreset[] = ["last1h", "last3h", "last24h", "yesterdayWork", "last7d"];

/** よく使う範囲。昨日の 9〜18 時は表示のタイムゾーンの昨日 */
export function presetRange(preset: CandidatePreset, now: Date, tz: string): { from: Date; to: Date } {
  const { upper } = candidateRange(now, tz);
  const back = (h: number) => ({ from: new Date(upper.getTime() - h * HOUR_MS), to: upper });
  switch (preset) {
    case "last1h": return back(1);
    case "last3h": return back(3);
    case "last24h": return back(24);
    case "last7d": return back(LOOKBACK_DAYS * 24);
    case "yesterdayWork": {
      const today = toZonedHour(now, tz).date;
      // 今日の正午から 24 時間戻すと昨日（夏時間でも日付がずれない）
      const noon = fromZonedHour(today, 12, tz) as Date;
      const yday = toZonedHour(new Date(noon.getTime() - 24 * HOUR_MS), tz).date;
      return { from: fromZonedHour(yday, 9, tz) as Date, to: fromZonedHour(yday, 18, tz) as Date };
    }
  }
}

/** 選んだ範囲が使えない理由（i18n キー）。使えれば null */
export function rangeErrorKey(from: Date | null, to: Date | null, now: Date, tz: string): string | null {
  if (!from || !to) return "pcap.cand.badDate";
  const { lower, upper } = candidateRange(now, tz);
  if (from.getTime() >= to.getTime()) return "pcap.cand.badRange";
  if (to.getTime() > upper.getTime()) return "pcap.cand.future";
  if (from.getTime() < lower.getTime()) return "pcap.cand.tooOld";
  return null;
}

// ---------------------------------------------------------------------------
// 設定キー（X-Settings-Key）を付ける書き込み API
// ---------------------------------------------------------------------------

/**
 * `X-Settings-Key` を付けて呼ぶ API の一覧（メソッド + パスの形）。
 * `lib/api.ts` の書き込み経路（settingsKeyHeaders を通すもの）と一致させる。
 */
export const SETTINGS_KEY_ENDPOINTS: readonly string[] = [
  "POST /api/pcap/runs",
  "POST /api/pcap/runs/{id}/cancel",
  "DELETE /api/pcap/runs/{id}",
  "PUT /api/pcap/capture-token",
  "DELETE /api/pcap/capture-token",
  "POST /api/pcap/loops",
  "POST /api/pcap/loops/{id}/cancel",
  "DELETE /api/pcap/loops/{id}",
  "POST /api/credentials",
  "PUT /api/credentials/{id}",
  "DELETE /api/credentials/{id}",
  "POST /api/credentials/{id}/activate",
];

/** 401 / 403 の理由（i18n キー）。それ以外は null（応答の detail をそのまま出す） */
export function authErrorKey(status: number): string | null {
  if (status === 401) return "settingsKey.err401";
  if (status === 403) return "settingsKey.err403";
  return null;
}

// ---------------------------------------------------------------------------
// 進捗
// ---------------------------------------------------------------------------

export const ACTIVE_RUN_STATUSES = ["queued", "running"] as const;

export function isRunActive(status: string | undefined): boolean {
  return status === "queued" || status === "running";
}

/** 中止の理由（バックエンドの英文）を i18n キーに寄せる。分からなければ null（原文を出す） */
export function abortReasonKey(reason: string | null | undefined): string | null {
  if (!reason) return null;
  if (reason.includes("already running")) return "pcap.abort.busy";
  if (reason.includes("cancelled by user")) return "pcap.abort.cancelled";
  if (reason.includes("interrupted by application restart")) return "pcap.abort.interrupted";
  if (reason.includes("after all captures had stopped")) return "pcap.abort.cancelTooLate";
  return null;
}

/** 中止理由のコード（バックエンドの runner.ABORT_CODES と同じ） */
export const ABORT_CODES = ["forbidden"] as const;

type TokenSource = "capture" | "standard" | null | undefined;
type Translate = (key: string, params?: Record<string, string | number>) => string;

function forbiddenKey(source: TokenSource): string {
  return source === "capture" || source === "standard" ? `pcap.forbidden.${source}` : "pcap.forbidden.unknown";
}

/**
 * run の中止理由を画面の文にする。
 * - コードがあれば、起動時のトークンの種類（token_source）を入れた ja/en の文と案内
 * - コードが無い（以前に保存した run）なら、知っている文だけ訳し、それ以外は原文をそのまま返す
 */
export function abortText(
  run: { abort_reason?: string | null; abort_code?: string | null; token_source?: TokenSource },
  t: Translate,
): string | null {
  if (run.abort_code === "forbidden") {
    const hint = run.token_source === "capture" ? "pcap.forbidden.hint.capture" : "pcap.abort.forbidden";
    return `${t(forbiddenKey(run.token_source))} ${t(hint)}`;
  }
  const key = abortReasonKey(run.abort_reason);
  return key ? t(key) : (run.abort_reason ?? null);
}

/** グループ行のエラー。コードがあれば短い文、無ければ原文 */
export function groupErrorText(
  g: { error?: string | null; error_code?: string | null },
  tokenSource: TokenSource,
  t: Translate,
): string | null {
  if (g.error_code === "forbidden") return t(forbiddenKey(tokenSource));
  return g.error ?? null;
}

/** 判定理由のコード（バックエンドの analysis.REASON_CODES と同じ） */
export const REASON_CODES = [
  "dual5_excluded", "not_captured", "channel_changed", "frames",
  "zero_frames_no_listener", "zero_frames_heard_by", "zero_frames_not_heard_by",
] as const;

/**
 * 判定理由を画面の文にする。コードがあれば ja/en の文、無ければ（古い結果）保存されていた原文をそのまま返す。
 * t は i18n の翻訳関数。
 */
export function reasonText(
  row: { reason_code?: string | null; reason_count?: number | null; verdict_reason?: string | null },
  t: (key: string, params?: Record<string, string | number>) => string,
): string | null {
  const code = row.reason_code;
  if (code && (REASON_CODES as readonly string[]).includes(code)) {
    return t(`pcap.reason.${code}`, { n: row.reason_count ?? 0 });
  }
  return row.verdict_reason ?? null;
}
