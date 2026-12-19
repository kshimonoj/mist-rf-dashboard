/**
 * パケットキャプチャ画面の純関数（src/lib/pcap.ts）と設定キー（src/lib/settingsKey.ts）の単体テスト。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  VERDICT_STYLES, verdictStyle, defaultChecked, CANDIDATE_LABEL_KEYS, hourBoundaries,
  SETTINGS_KEY_ENDPOINTS, authErrorKey, abortReasonKey, isRunActive,
} from "../src/lib/pcap.ts";
import {
  getSettingsKey, setSettingsKey, maskedSettingsKey, settingsKeyHeaders, SETTINGS_KEY_STORAGE,
} from "../src/lib/settingsKey.ts";
import { ja } from "../src/lib/i18n/ja.ts";
import { en } from "../src/lib/i18n/en.ts";

test("判定ラベル: dead=赤「停止の疑い」、suspect=黄「要確認」、unknown/not_measured=灰、ok=表示なし", () => {
  assert.equal(ja[VERDICT_STYLES.dead.labelKey], "停止の疑い");
  assert.equal(VERDICT_STYLES.dead.color, "var(--red)");
  assert.equal(ja[VERDICT_STYLES.suspect.labelKey], "要確認");
  assert.equal(VERDICT_STYLES.suspect.color, "var(--yellow)");
  assert.equal(ja[VERDICT_STYLES.unknown.labelKey], "判定不可");
  assert.equal(ja[VERDICT_STYLES.not_measured.labelKey], "未計測");
  assert.equal(VERDICT_STYLES.unknown.color, "var(--text-muted)");
  assert.equal(VERDICT_STYLES.not_measured.color, "var(--text-muted)");
  assert.equal(VERDICT_STYLES.ok.labelKey, null);
  // 知らない値は判定不可として扱う
  assert.equal(verdictStyle("???"), VERDICT_STYLES.unknown);
});

test("判定ラベルのキーが ja/en の両方にある", () => {
  for (const st of Object.values(VERDICT_STYLES)) {
    if (!st.labelKey) continue;
    assert.ok(st.labelKey in ja && st.labelKey in en, st.labelKey);
  }
  for (const k of Object.values(CANDIDATE_LABEL_KEYS)) assert.ok(k in ja && k in en, k);
  for (const s of ["queued", "running", "completed", "failed", "cancelled", "interrupted"]) {
    assert.ok(`pcap.status.${s}` in ja && `pcap.status.${s}` in en, s);
  }
  for (const s of ["pending", "capturing", "fetching", "done", "not_measured", "skipped"]) {
    assert.ok(`pcap.gstatus.${s}` in ja && `pcap.gstatus.${s}` in en, s);
  }
});

test("候補は既定でチェック、判定不可・端末ありは既定でチェックなし", () => {
  assert.equal(defaultChecked("candidate"), true);
  assert.equal(defaultChecked("unknown"), false);
  assert.equal(defaultChecked("not_candidate"), false);
});

test("時間の選択肢は正時の境界 25 個（過去 24 時間 + 現在の時間の終わり）", () => {
  const b = hourBoundaries(new Date(2030, 0, 2, 9, 15, 30));
  assert.equal(b.length, 25);
  assert.equal(b[24].getHours(), 10);
  assert.equal(b[24].getMinutes(), 0);
  assert.equal(b[24].getTime() - b[0].getTime(), 24 * 3600_000);
  for (const d of b) assert.equal(d.getMinutes() * 60 + d.getSeconds() + d.getMilliseconds(), 0);
  // ちょうど正時なら切り上げない
  assert.equal(hourBoundaries(new Date(2030, 0, 2, 9, 0, 0))[24].getHours(), 9);
});

test("X-Settings-Key を付ける API の一覧（pcap の書き込みと既存の資格情報の書き込み）", () => {
  assert.deepEqual([...SETTINGS_KEY_ENDPOINTS].sort(), [
    "DELETE /api/credentials/{id}",
    "DELETE /api/pcap/capture-token",
    "DELETE /api/pcap/runs/{id}",
    "POST /api/credentials",
    "POST /api/credentials/{id}/activate",
    "POST /api/pcap/runs",
    "POST /api/pcap/runs/{id}/cancel",
    "PUT /api/credentials/{id}",
    "PUT /api/pcap/capture-token",
  ]);
});

test("lib/api.ts の書き込み経路が一覧と一致する（pcapWrite / credentialsRequest を通す）", () => {
  const src = readFileSync(new URL("../src/lib/api.ts", import.meta.url), "utf8");
  const pcapWrites = [...src.matchAll(/pcapWrite<[^>]*>\(\s*`?["`]?(\/api\/pcap\/[^"`,]+)["`]?,\s*"(\w+)"/g)]
    .map((m) => `${m[2]} ${m[1].replace(/\$\{encodeURIComponent\(runId\)\}/g, "{id}")}`);
  const credWrites = [...src.matchAll(/credentialsRequest<[^>]*>\(\s*["`](\/api\/credentials[^"`]*)["`],\s*"(\w+)"/g)]
    .map((m) => `${m[2]} ${m[1].replace(/\$\{id\}/g, "{id}")}`);
  assert.deepEqual([...pcapWrites, ...credWrites].sort(), [...SETTINGS_KEY_ENDPOINTS].sort());
  // 書き込みはすべて settingsKeyHeaders を通す
  assert.match(src, /async function pcapWrite[\s\S]*?settingsKeyHeaders\(\)/);
  assert.match(src, /async function credentialsRequest[\s\S]*?settingsKeyHeaders\(/);
});

test("401 / 403 はそれぞれ別の理由を出す", () => {
  assert.equal(authErrorKey(401), "settingsKey.err401");
  assert.equal(authErrorKey(403), "settingsKey.err403");
  assert.equal(authErrorKey(400), null);
  assert.match(ja["settingsKey.err403"], /SETTINGS_SECRET/);
  assert.match(en["settingsKey.err401"], /settings key/i);
});

test("中止理由の対応（他の人が実行中・権限不足）", () => {
  assert.equal(abortReasonKey("another capture is already running on this site (not stopped)"), "pcap.abort.busy");
  assert.equal(abortReasonKey("capture token is not permitted (HTTP 403)"), "pcap.abort.forbidden");
  assert.equal(abortReasonKey("cancel requested after all captures had stopped; results kept"), "pcap.abort.cancelTooLate");
  assert.equal(abortReasonKey("something else"), null);
  assert.equal(isRunActive("running"), true);
  assert.equal(isRunActive("completed"), false);
});

test("設定キーは sessionStorage に保存し、使えなければメモリに持つ。表示は伏せ字", () => {
  const store = new Map();
  globalThis.sessionStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
  try {
    setSettingsKey("  fake-settings-secret  ");
    assert.equal(store.get(SETTINGS_KEY_STORAGE), "fake-settings-secret");
    assert.equal(getSettingsKey(), "fake-settings-secret");
    assert.deepEqual(settingsKeyHeaders(), { "X-Settings-Key": "fake-settings-secret" });
    assert.equal(maskedSettingsKey("fake-settings-secret").includes("fake"), false);
    setSettingsKey("");
    assert.equal(store.has(SETTINGS_KEY_STORAGE), false);
    assert.deepEqual(settingsKeyHeaders(), {});
    // sessionStorage が例外を投げても落ちない
    globalThis.sessionStorage = {
      getItem: () => { throw new Error("denied"); },
      setItem: () => { throw new Error("denied"); },
      removeItem: () => { throw new Error("denied"); },
    };
    setSettingsKey("fake-2");
    assert.equal(getSettingsKey(), "fake-2");
  } finally {
    delete globalThis.sessionStorage;
  }
});
