/**
 * 管理パスワード（X-Settings-Key）が要るファイルのダウンロード（fetch → Blob → 保存）。
 *
 * 通常の `<a href>` はヘッダを付けられないので、管理パスワードが有効だと 401 になる。
 * 管理パスワードを URL のクエリに載せるとログ・履歴に残るため、ヘッダで送る。
 * 管理パスワードが無効なときも同じ経路で動く（ヘッダは付いていても無視される）。
 *
 * 純関数中心にして tests/download.test.mjs から直接呼ぶ（他のモジュールは import しない）。
 */

/** 失敗の理由。authKey があれば画面にその i18n キーの文を出す（401 / 403）。無ければ message を出す */
export class DownloadError extends Error {
  status: number;
  authKey: string | null;
  constructor(message: string, status: number, authKey: string | null) {
    super(message);
    this.status = status;
    this.authKey = authKey;
  }
}

/** 401 / 403 の理由（i18n キー。lib/pcap.ts の authErrorKey と同じ）。それ以外は null */
export function downloadAuthKey(status: number): string | null {
  if (status === 401) return "settingsKey.err401";
  if (status === 403) return "settingsKey.err403";
  return null;
}

/** Content-Disposition からファイル名を取る。無ければ fallback。パス区切りは除く */
export function filenameFromDisposition(header: string | null | undefined, fallback: string): string {
  let name: string | null = null;
  if (header) {
    const star = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/.exec(header);
    if (star) {
      try { name = decodeURIComponent(star[1].trim()); } catch { name = null; }
    }
    if (!name) {
      const plain = /filename\s*=\s*"([^"]*)"|filename\s*=\s*([^;]+)/.exec(header);
      if (plain) name = (plain[1] ?? plain[2] ?? "").trim();
    }
  }
  // パス区切り・制御文字・Windows で使えない文字は _ にし、先頭のドットは除く（".." 等を避ける）
  const clean = (name ?? "").replace(/[\x00-\x1f\\/:*?"<>|]/g, "_").trim().replace(/^\.+/, "");
  return clean || fallback;
}

export interface DownloadResult { blob: Blob; filename: string }

/**
 * `url` を取得する。`headers` に管理パスワードのヘッダを渡す（URL には載せない）。
 * 失敗（!ok / 通信エラー）は DownloadError を投げる。401 / 403 は authKey に理由のキーが入る。
 */
export async function fetchDownload(
  url: string,
  headers: Record<string, string>,
  fallbackName: string,
  fetchImpl: typeof fetch = fetch,
): Promise<DownloadResult> {
  let res: Response;
  try {
    // no-store: ブラウザの HTTP キャッシュを使わない（管理パスワードの有効化・変更後に、以前取得した
    // ファイルがパスワードの確認なしで返るのを防ぐ。FileResponse は ETag / Last-Modified だけで推定キャッシュされうる）
    res = await fetchImpl(url, { headers, cache: "no-store" });
  } catch {
    throw new DownloadError("network error", 0, null);
  }
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      const d = body?.detail;
      if (typeof d === "string") detail = d;
      else if (d && typeof d.message === "string") detail = d.message;
    } catch { /* 本文が JSON でなければ HTTP ステータスだけ */ }
    throw new DownloadError(detail, res.status, downloadAuthKey(res.status));
  }
  const blob = await res.blob();
  return { blob, filename: filenameFromDisposition(res.headers.get("Content-Disposition"), fallbackName) };
}

/** Blob をブラウザのダウンロードとして保存する（ブラウザ専用） */
export function saveBlob(blob: Blob, filename: string): void {
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objUrl;
  a.download = filename;
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 10_000);
}
