/**
 * 設定キー（X-Settings-Key = バックエンドの SETTINGS_SECRET と同じ値）の保持。
 *
 * - **sessionStorage** に保存する（タブを閉じれば消える。localStorage には置かない）
 * - プライベートモード等で使えなくても落ちないように try/catch で保護し、その場合はメモリだけに持つ
 * - 値を画面に出すときは伏せ字（maskedSettingsKey）にする。ログには出さない
 *
 * このファイルは他のモジュールを import しない（`node --test` から直接読むため）。
 */

export const SETTINGS_KEY_STORAGE = "settingsKey.v1";
/** 値が変わったときに window に投げるイベント名（同じタブの他のコンポーネントへ知らせる） */
export const SETTINGS_KEY_EVENT = "settings-key-change";

let memory = "";

function storage(): Storage | null {
  try {
    return typeof sessionStorage === "undefined" ? null : sessionStorage;
  } catch {
    return null;
  }
}

export function getSettingsKey(): string {
  try {
    const s = storage();
    const v = s ? s.getItem(SETTINGS_KEY_STORAGE) : null;
    return v ?? memory;
  } catch {
    return memory;
  }
}

export function setSettingsKey(value: string): void {
  const v = value.trim();
  memory = v;
  try {
    const s = storage();
    if (s) {
      if (v) s.setItem(SETTINGS_KEY_STORAGE, v);
      else s.removeItem(SETTINGS_KEY_STORAGE);
    }
  } catch {
    /* 保存できなくてもメモリには持つ */
  }
  try {
    if (typeof window !== "undefined") window.dispatchEvent(new Event(SETTINGS_KEY_EVENT));
  } catch {
    /* 通知できなくても値は保存済み */
  }
}

/** 伏せ字（長さも出さない）。未設定は空文字 */
export function maskedSettingsKey(value: string): string {
  return value ? "••••••••" : "";
}

/** 書き込み系 API に付けるヘッダ。キーが無ければ付けない（サーバが 401 / 403 で理由を返す） */
export function settingsKeyHeaders(explicit?: string): Record<string, string> {
  const key = (explicit ?? getSettingsKey()).trim();
  return key ? { "X-Settings-Key": key } : {};
}
