/**
 * Hang AP 結果表の列の「表示ラベル」。
 *
 * 列キー（API の columns / CSV のヘッダ / フィルタ・ソートの指定）は日本語のまま
 * 変えない。ここで変えるのは画面に出す見出しだけ。ja はキーをそのまま表示する。
 * 未知のキー（将来 backend に列が増えた場合など）は言語を問わず生のキーを表示する。
 *
 * このファイルは他のモジュールを import しない（`node --test` から直接読むため）。
 */

/** en の表示ラベル（キーは detector.RESULT_COLUMNS と同じ 31 列） */
export const HANGAP_COLUMN_LABELS_EN: Readonly<Record<string, string>> = {
  ap_name: "AP name",
  site_name: "Site name",
  "区間番号": "Interval #",
  "AP内区間数": "Intervals in AP",
  "ゼロ直前時刻": "Last non-zero time",
  "直前clients": "Clients before",
  "直後clients（回復時）": "Clients after (on recovery)",
  "ゼロ開始": "Zero start",
  "ゼロ終了": "Zero end",
  "連続ゼロ回数": "Zero samples",
  "回復状況": "Recovery",
  "回復時刻": "Recovered at",
  "AP最大clients": "AP max clients",
  "AP Event（±30分）": "AP Event (±30 min)",
  "Event時刻": "Event time",
  "ゼロ終了との差(分)": "Diff from zero end (min)",
  "Event種別": "Event type",
  "Event詳細": "Event detail",
  "サイト合計clients(ゼロ開始時)": "Site clients (at zero start)",
  "サイト合計clients(ゼロ終了時)": "Site clients (at zero end)",
  "サイト全体変化率": "Site-wide change rate",
  "退場疑い": "Exodus suspected",
  "周辺AP数": "Nearby APs",
  "周辺AP名": "Nearby AP names",
  "周辺AP距離": "Nearby AP distance",
  "周辺AP端末数": "Nearby AP clients",
  "周辺AP端末数合計": "Nearby AP clients total",
  "周辺AP判定": "Nearby AP verdict",
  "周辺AP RF隣接数": "Nearby AP RF neighbors",
  "周辺AP実測なし数": "Nearby APs without data",
  "検知理由": "Detection reason",
};

export function hangapColumnLabel(key: string, lang: "ja" | "en"): string {
  if (lang === "en") return HANGAP_COLUMN_LABELS_EN[key] ?? key;
  return key;
}
