/**
 * パケットキャプチャ画面の純関数（src/lib/pcap.ts）と設定キー（src/lib/settingsKey.ts）の単体テスト。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  VERDICT_STYLES, verdictStyle, defaultChecked, CANDIDATE_LABEL_KEYS, CANDIDATE_PRESETS, LOOKBACK_DAYS,
  candidateRange, presetRange, rangeErrorKey, toZonedHour, fromZonedHour,
  SETTINGS_KEY_ENDPOINTS, authErrorKey, abortReasonKey, isRunActive, abortText, groupErrorText,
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

test("候補は既定でチェック、端末あり（と知らない値）は既定でチェックなし", () => {
  assert.equal(defaultChecked("candidate"), true);
  assert.equal(defaultChecked("unknown"), false);
  assert.equal(defaultChecked("not_candidate"), false);
});

const TOKYO = "Asia/Tokyo";
const iso = (d) => d.toISOString();

test("日付 + 時の変換: 表示のタイムゾーン（日本時間）の正時を UTC にする", () => {
  assert.equal(iso(fromZonedHour("2030-01-02", 19, TOKYO)), "2030-01-02T10:00:00.000Z");
  // 日本時間の 0〜8 時は UTC では前日
  assert.equal(iso(fromZonedHour("2030-01-02", 0, TOKYO)), "2030-01-01T15:00:00.000Z");
  assert.deepEqual(toZonedHour(new Date("2030-01-01T15:30:00Z"), TOKYO), { date: "2030-01-02", hour: 0 });
  assert.deepEqual(toZonedHour(new Date("2030-01-01T14:59:00Z"), TOKYO), { date: "2030-01-01", hour: 23 });
  assert.equal(iso(fromZonedHour("2030-01-02", 9, "UTC")), "2030-01-02T09:00:00.000Z");
  // 30 分ずれたタイムゾーン
  assert.equal(iso(fromZonedHour("2030-01-02", 15, "Asia/Kolkata")), "2030-01-02T09:30:00.000Z");
  // 夏時間（ニューヨーク、2030-03-10 に切り替わり）
  assert.equal(iso(fromZonedHour("2030-03-10", 12, "America/New_York")), "2030-03-10T16:00:00.000Z");
  assert.equal(iso(fromZonedHour("2030-03-09", 12, "America/New_York")), "2030-03-09T17:00:00.000Z");
  // 形の違う入力
  assert.equal(fromZonedHour("", 1, TOKYO), null);
  assert.equal(fromZonedHour("2030-01-02", 24, TOKYO), null);
});

test("選べる範囲: 現在の時間の終わり（切り上げ）から 7 日前まで", () => {
  const now = new Date("2030-01-02T10:15:30Z"); // 日本時間 19:15
  const { lower, upper } = candidateRange(now, TOKYO);
  assert.equal(iso(upper), "2030-01-02T11:00:00.000Z");
  assert.equal(upper.getTime() - lower.getTime(), LOOKBACK_DAYS * 24 * 3600_000);
  // ちょうど正時なら切り上げない
  assert.equal(iso(candidateRange(new Date("2030-01-02T10:00:00Z"), TOKYO).upper), "2030-01-02T10:00:00.000Z");
});

test("プリセット: 直近 1/3/24 時間・直近 7 日・昨日の 9〜18 時（日本時間）", () => {
  const now = new Date("2030-01-02T10:15:00Z"); // 日本時間 2030-01-02 19:15
  const r = (p) => { const x = presetRange(p, now, TOKYO); return [iso(x.from), iso(x.to)]; };
  assert.deepEqual(r("last1h"), ["2030-01-02T10:00:00.000Z", "2030-01-02T11:00:00.000Z"]);
  assert.deepEqual(r("last3h"), ["2030-01-02T08:00:00.000Z", "2030-01-02T11:00:00.000Z"]);
  assert.deepEqual(r("last24h"), ["2030-01-01T11:00:00.000Z", "2030-01-02T11:00:00.000Z"]);
  assert.deepEqual(r("last7d"), ["2029-12-26T11:00:00.000Z", "2030-01-02T11:00:00.000Z"]);
  // 昨日 = 日本時間 2030-01-01 の 9〜18 時
  assert.deepEqual(r("yesterdayWork"), ["2030-01-01T00:00:00.000Z", "2030-01-01T09:00:00.000Z"]);
  // 日付の境界: 日本時間 0:30（UTC では前日 15:30）の「昨日」は日本時間の前日
  const early = new Date("2030-01-01T15:30:00Z"); // 日本時間 2030-01-02 00:30
  const y = presetRange("yesterdayWork", early, TOKYO);
  assert.deepEqual([iso(y.from), iso(y.to)], ["2030-01-01T00:00:00.000Z", "2030-01-01T09:00:00.000Z"]);
  // 月・年の境界
  const ny = presetRange("yesterdayWork", new Date("2030-01-01T03:00:00Z"), TOKYO); // 日本時間 1/1 12:00
  assert.equal(iso(ny.from), "2029-12-31T00:00:00.000Z");
  // すべてのプリセットが選べる範囲に収まる
  for (const p of CANDIDATE_PRESETS) {
    const x = presetRange(p, now, TOKYO);
    assert.equal(rangeErrorKey(x.from, x.to, now, TOKYO), null, p);
  }
});

test("範囲の検証: 逆順・同じ・未来・7 日超・日付なし", () => {
  const now = new Date("2030-01-02T10:15:00Z");
  const at = (s) => new Date(s);
  assert.equal(rangeErrorKey(at("2030-01-02T10:00:00Z"), at("2030-01-02T09:00:00Z"), now, TOKYO), "pcap.cand.badRange");
  assert.equal(rangeErrorKey(at("2030-01-02T09:00:00Z"), at("2030-01-02T09:00:00Z"), now, TOKYO), "pcap.cand.badRange");
  assert.equal(rangeErrorKey(at("2030-01-02T10:00:00Z"), at("2030-01-02T12:00:00Z"), now, TOKYO), "pcap.cand.future");
  assert.equal(rangeErrorKey(at("2029-12-26T10:00:00Z"), at("2030-01-02T10:00:00Z"), now, TOKYO), "pcap.cand.tooOld");
  assert.equal(rangeErrorKey(at("2029-12-26T11:00:00Z"), at("2030-01-02T11:00:00Z"), now, TOKYO), null);
  assert.equal(rangeErrorKey(null, at("2030-01-02T11:00:00Z"), now, TOKYO), "pcap.cand.badDate");
  for (const k of ["pcap.cand.badRange", "pcap.cand.future", "pcap.cand.tooOld", "pcap.cand.badDate"]) {
    assert.ok(k in ja && k in en, k);
  }
});

test("候補の判定は 2 種類（判定不可は無い）、プリセットと新しい文言のキーが ja/en にある", () => {
  assert.deepEqual(Object.keys(CANDIDATE_LABEL_KEYS).sort(), ["candidate", "not_candidate"]);
  assert.ok(!("pcap.cand.unknown" in ja) && !("pcap.cand.coverage" in ja));
  for (const p of CANDIDATE_PRESETS) {
    const k = `pcap.cand.preset.${p}`;
    assert.ok(k in ja && k in en, k);
  }
  for (const k of ["pcap.cand.sessions", "pcap.cand.lagNote", "pcap.cand.rangeHint", "pcap.cand.offline",
    "pcap.cand.rebooted", "pcap.cand.connectedNow"]) assert.ok(k in ja && k in en, k);
  assert.match(ja["pcap.cand.help"], /Mist のクライアントセッションの記録で判定します/);
  assert.match(ja["pcap.cand.help"], /数分の遅れ/);
  assert.match(en["pcap.cand.help"], /Mist client session records/);
});

test("X-Settings-Key を付ける API の一覧（pcap の書き込みと既存の資格情報の書き込み）", () => {
  assert.deepEqual([...SETTINGS_KEY_ENDPOINTS].sort(), [
    "DELETE /api/credentials/{id}",
    "DELETE /api/pcap/capture-token",
    "DELETE /api/pcap/loops/{id}",
    "DELETE /api/pcap/runs/{id}",
    "POST /api/credentials",
    "POST /api/credentials/{id}/activate",
    "POST /api/pcap/loops",
    "POST /api/pcap/loops/{id}/cancel",
    "POST /api/pcap/runs",
    "POST /api/pcap/runs/{id}/cancel",
    "PUT /api/credentials/{id}",
    "PUT /api/pcap/capture-token",
  ]);
});

test("lib/api.ts の書き込み経路が一覧と一致する（pcapWrite / credentialsRequest を通す）", () => {
  const src = readFileSync(new URL("../src/lib/api.ts", import.meta.url), "utf8");
  const pcapWrites = [...src.matchAll(/pcapWrite<[^>]*>\(\s*`?["`]?(\/api\/pcap\/[^"`,]+)["`]?,\s*"(\w+)"/g)]
    .map((m) => `${m[2]} ${m[1].replace(/\$\{encodeURIComponent\((?:runId|loopId)\)\}/g, "{id}")}`);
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
  assert.match(en["settingsKey.err401"], /admin password/i);
});

test("中止理由の対応（他の人が実行中・権限不足）", () => {
  assert.equal(abortReasonKey("another capture is already running on this site (not stopped)"), "pcap.abort.busy");
  // 以前の 403 の英文は訳さず原文のまま出す（どちらのトークンか分からないため）
  assert.equal(abortReasonKey("capture token is not permitted (HTTP 403)"), null);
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

test("判定理由: コードは ja/en の文にし、古い結果（コードなし）は原文を出す", async () => {
  const { reasonText, REASON_CODES } = await import("../src/lib/pcap.ts");
  const tr = (dict) => (key, params = {}) =>
    (dict[key] ?? key).replace(/\{(\w+)\}/g, (_, k) => String(params[k] ?? ""));
  for (const code of REASON_CODES) {
    assert.ok(ja[`pcap.reason.${code}`], `ja pcap.reason.${code}`);
    assert.ok(en[`pcap.reason.${code}`], `en pcap.reason.${code}`);
  }
  const row = { reason_code: "zero_frames_heard_by", reason_count: 2, verdict_reason: "zero_frames_heard_by:2" };
  assert.equal(reasonText(row, tr(ja)), "0 件。ただし他のグループの 2 本の無線がビーコンを受信");
  assert.equal(reasonText(row, tr(en)), "0 frames; beacons heard by 2 radio(s) in other groups");
  assert.equal(reasonText({ reason_code: "frames", reason_count: 1234 }, tr(ja)), "1234 フレームを観測");
  // 古い結果: コードが無いので保存されていた英文をそのまま出す
  const old = { reason_code: null, reason_count: null, verdict_reason: "total=0; beacons heard by 1 radio(s) in other groups" };
  assert.equal(reasonText(old, tr(ja)), old.verdict_reason);
  // 知らないコードも原文
  assert.equal(reasonText({ reason_code: "future_code", verdict_reason: "raw" }, tr(ja)), "raw");
  assert.equal(reasonText({}, tr(ja)), null);
});

test("管理パスワード: 表示名と 401/403 の文が新しい名前、ヘッダ名は X-Settings-Key のまま", () => {
  assert.equal(ja["settingsKey.label"], "管理パスワード（SETTINGS_SECRET）");
  assert.equal(en["settingsKey.label"], "Admin password (SETTINGS_SECRET)");
  assert.equal(ja["settingsKey.hint"], ".env の SETTINGS_SECRET と同じ値を入力します。Mist のトークンとは別のものです");
  for (const d of [ja, en]) {
    assert.ok(!/設定キー|settings key/i.test(d["settingsKey.err401"] + d["settingsKey.err403"]));
  }
  assert.match(ja["settingsKey.err401"], /管理パスワード/);
  assert.match(en["settingsKey.err401"], /admin password/i);
  // どの文言にも旧名称が残っていない
  for (const [k, v] of Object.entries(ja)) assert.ok(!v.includes("設定キー"), k);
  for (const [k, v] of Object.entries(en)) assert.ok(!/settings key/i.test(v), k);
  assert.ok(SETTINGS_KEY_ENDPOINTS.length > 0);
});

test("キャプチャ用トークンは任意: 403 の中止理由は Helpdesk 権限の案内になる", () => {
  assert.equal(ja["pcap.abort.forbidden"],
    "キャプチャには Helpdesk 以上の権限のトークンが必要です。標準のトークンを Helpdesk 権限のものにするか、キャプチャ用トークンを登録してください");
  assert.match(en["pcap.abort.forbidden"], /Helpdesk/);
  assert.equal(ja["pcap.block.noToken"], undefined);
  assert.match(ja["pcap.token.notConfigured"], /標準のトークン/);
  // 44番の「サイト全体に端末の記録が無い時間は収集なし」の規則は 50番で廃止（Mist の記録で判定する）
  assert.doesNotMatch(ja["pcap.cand.help"], /サイト全体で端末の記録が無い時間帯/);
  assert.doesNotMatch(en["pcap.cand.help"], /no client records anywhere in the site/);
});

const tJa = (key, params = {}) => (ja[key] ?? key).replace(/\{(\w+)\}/g, (_m, k) => String(params[k] ?? ""));
const tEn = (key, params = {}) => (en[key] ?? key).replace(/\{(\w+)\}/g, (_m, k) => String(params[k] ?? ""));

test("403 の中止理由には、起動に使ったトークンの種類が入る（ja/en）。以前の run は原文のまま", () => {
  const std = abortText({ abort_code: "forbidden", token_source: "standard", abort_reason: "forbidden" }, tJa);
  assert.match(std, /^標準のトークンでは権限が足りません（HTTP 403）。/);
  assert.match(std, /Helpdesk/);
  const cap = abortText({ abort_code: "forbidden", token_source: "capture", abort_reason: "forbidden" }, tJa);
  assert.match(cap, /^キャプチャ用トークンでは権限が足りません（HTTP 403）。/);
  assert.match(abortText({ abort_code: "forbidden", token_source: "standard" }, tEn), /^The standard token does not have enough permission \(HTTP 403\)/);
  assert.match(abortText({ abort_code: "forbidden", token_source: "capture" }, tEn), /^The capture token does not have enough permission \(HTTP 403\)/);
  assert.match(abortText({ abort_code: "forbidden", token_source: null }, tJa), /^トークンの権限が足りません/);
  // 以前に保存した run（コード無し）
  const legacy = "capture token is not permitted (HTTP 403)";
  assert.equal(abortText({ abort_code: null, token_source: null, abort_reason: legacy }, tJa), legacy);
  assert.equal(abortText({ abort_reason: "cancelled by user" }, tJa), ja["pcap.abort.cancelled"]);
  assert.equal(abortText({ abort_reason: null }, tJa), null);
  // グループ行
  assert.equal(groupErrorText({ error: "forbidden", error_code: "forbidden" }, "standard", tJa), ja["pcap.forbidden.standard"]);
  assert.equal(groupErrorText({ error: legacy }, null, tJa), legacy);
  assert.equal(ja["pcap.progress.previous"].replace("{at}", "12/20 09:05"), "前回の実行（12/20 09:05）");
  assert.match(en["pcap.progress.previous"], /Previous run/);
});

test("管理パスワードの入力欄はサイドバーの 1 か所だけ。書き込みはすべて sessionStorage の値を送る", () => {
  const env = readFileSync(new URL("../src/app/components/EnvironmentsSection.tsx", import.meta.url), "utf8");
  const shell = readFileSync(new URL("../src/app/components/AppShell.tsx", import.meta.url), "utf8");
  const api = readFileSync(new URL("../src/lib/api.ts", import.meta.url), "utf8");
  const src = readFileSync(new URL("../src/lib/settingsKey.ts", import.meta.url), "utf8");
  // 環境設定の欄は削除済み（案内だけ）
  assert.ok(!/Admin Key/.test(env));
  assert.ok(!/setSettingsKey|settingsKey/.test(env));
  assert.match(ja["env.secretSidebarHint"], /サイドバー下部で入力します/);
  // サイドバーには入力欄がある
  assert.match(shell, /setSettingsKey\(/);
  // ヘッダは引数なしの settingsKeyHeaders() だけで作る（画面ごとの値で上書きできない）
  assert.match(src, /export function settingsKeyHeaders\(\): Record<string, string>/);
  const calls = api.match(/settingsKeyHeaders\([^)]*\)/g) ?? [];
  assert.ok(calls.length >= 2);
  for (const c of calls) assert.equal(c, "settingsKeyHeaders()");
  assert.ok(!/X-Settings-Key/.test(api.replace(/^\s*\/\/.*$/gm, "")));
  // 認証情報の書き込み関数は管理パスワードを引数に取らない
  for (const fn of ["createCredential", "updateCredential", "deleteCredential", "activateCredential"]) {
    const m = api.match(new RegExp(`export const ${fn} = \\(([^)]*)\\)`));
    assert.ok(m, fn);
    assert.ok(!/settingsKey/i.test(m[1]), fn);
  }
});

test("モーダルは body へポータルで描画し、上部バーの backdrop-filter の影響を受けない", () => {
  const read = (p) => readFileSync(new URL(p, import.meta.url), "utf8");
  const shell = read("../src/app/components/ModalShell.tsx");
  assert.match(shell, /createPortal\(/);
  assert.match(shell, /document\.body/);
  assert.match(shell, /role="dialog"/);
  assert.match(shell, /e\.key !== "Escape"/);
  assert.match(shell, /100dvh/);
  for (const f of ["SettingsModal.tsx", "SnapshotModal.tsx", "EnvironmentsSection.tsx"]) {
    const src = read(`../src/app/components/${f}`);
    assert.match(src, /<ModalShell/, f);
    assert.ok(!/fixed inset-0/.test(src), f);
  }
  // 開閉状態はドロップダウンの外（AppShell）で持ち、メニューは開くときに閉じる
  const app = read("../src/app/components/AppShell.tsx");
  assert.match(app, /onOpen=\{\(\) => \{ close\(\); setModal\("settings"\); \}\}/);
  assert.match(app, /onOpen=\{\(\) => \{ close\(\); setModal\("snapshot"\); \}\}/);
  assert.match(app, /modal === "settings" && <SettingsModal/);
});
