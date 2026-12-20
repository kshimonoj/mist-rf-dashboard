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

export type CandidateVerdict = "candidate" | "not_candidate" | "unknown";

/** 候補は既定でチェック、判定不可・候補でないは既定でチェックなし */
export function defaultChecked(verdict: string): boolean {
  return verdict === "candidate";
}

export const CANDIDATE_LABEL_KEYS: Record<CandidateVerdict, string> = {
  candidate: "pcap.cand.candidate",
  not_candidate: "pcap.cand.not_candidate",
  unknown: "pcap.cand.unknown",
};

/**
 * 過去 24 時間の 1 時間単位の選択肢（ブラウザのローカル時刻で正時）。
 * 返すのは時刻の境界 25 個（古い順）。開始は先頭 24 個、終了は 2 個目以降から選ぶ。
 * 最後の境界は「現在の時間の終わり」（切り上げ）。バックエンドの window_limits と同じ範囲。
 */
export function hourBoundaries(now: Date): Date[] {
  const upper = new Date(now.getTime());
  upper.setMinutes(0, 0, 0);
  if (upper.getTime() !== now.getTime()) upper.setHours(upper.getHours() + 1);
  const out: Date[] = [];
  for (let i = 24; i >= 0; i--) out.push(new Date(upper.getTime() - i * 3600_000));
  return out;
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
