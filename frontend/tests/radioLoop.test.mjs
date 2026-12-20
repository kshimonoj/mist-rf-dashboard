/**
 * Radio Stuck Check の再起動ループ検証（src/lib/radioLoop.ts と画面のソース）の単体テスト。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";

import {
  validateLoopForm, LOOP_HOURS_DEFAULT, LOOP_HOURS_MIN, LOOP_HOURS_MAX,
  LOOP_PHASES, LOOP_STATUSES, LOOP_STOP_CODES, BOOT_REASONS, CYCLE_STATUSES,
  phaseKey, statusKey, stopKey, bootReasonKey, cycleStatusKey, isLoopActive,
  formatDuration, secondsSince, secondsUntil, navBadge, isAlertStop,
} from "../src/lib/radioLoop.ts";
import { ja } from "../src/lib/i18n/ja.ts";
import { en } from "../src/lib/i18n/en.ts";

const read = (p) => readFileSync(new URL(p, import.meta.url), "utf8");

test("上限時間の既定は 24、範囲は 1〜168 時間（バックエンドの HOURS_* と同じ）", () => {
  assert.equal(LOOP_HOURS_DEFAULT, 24);
  assert.equal(LOOP_HOURS_MIN, 1);
  assert.equal(LOOP_HOURS_MAX, 168);
  const loop = read("../../backend/pcap/loop.py");
  assert.match(loop, /HOURS_DEFAULT = 24\b/);
  assert.match(loop, /HOURS_MIN = 1\b/);
  assert.match(loop, /HOURS_MAX = (168\b|24 \* 7\b)/);
});

test("入力の検査: 時間は整数で範囲内、周回数は空欄（無制限）か 1 以上の整数", () => {
  assert.deepEqual(validateLoopForm({ hours: 24, maxCycles: "" }), { errors: [], maxCycles: null });
  assert.deepEqual(validateLoopForm({ hours: 1, maxCycles: " 2 " }), { errors: [], maxCycles: 2 });
  assert.deepEqual(validateLoopForm({ hours: 168, maxCycles: "" }).errors, []);
  for (const h of [0, 169, 1.5, NaN]) {
    assert.deepEqual(validateLoopForm({ hours: h, maxCycles: "" }).errors, ["rc.block.hours"], `hours=${h}`);
  }
  for (const c of ["0", "-1", "1.5", "abc", "1e3"]) {
    assert.deepEqual(validateLoopForm({ hours: 24, maxCycles: c }).errors, ["rc.block.cycles"], `cycles=${c}`);
  }
});

test("段階・状態・止まった理由のコードがバックエンドと一致する", () => {
  const loop = read("../../backend/pcap/loop.py");
  for (const p of LOOP_PHASES) assert.match(loop, new RegExp(`PHASE_\\w+ = "${p}"`), p);
  for (const s of LOOP_STATUSES.filter((x) => x !== "queued" && x !== "running")) {
    assert.match(loop, new RegExp(`STATUS_\\w+ = "${s}"`), s);
  }
  for (const c of LOOP_STOP_CODES) assert.match(loop, new RegExp(`STOP_\\w+ = "${c}"`), c);
  for (const r of BOOT_REASONS) assert.match(loop, new RegExp(`"${r}"`), r);
});

test("コードの文は ja / en の両方にある。知らないコードは null（または不明）", () => {
  const keys = [
    ...LOOP_PHASES.map(phaseKey), ...LOOP_STATUSES.map(statusKey), ...LOOP_STOP_CODES.map(stopKey),
    ...BOOT_REASONS.map(bootReasonKey), ...CYCLE_STATUSES.map(cycleStatusKey),
    "rc.status.unknown", "rc.boot.unknown", "rc.phase.starting",
  ];
  for (const k of keys) {
    assert.ok(ja[k], `ja ${k}`);
    assert.ok(en[k], `en ${k}`);
  }
  assert.equal(phaseKey("nope"), null);
  assert.equal(phaseKey(null), null);
  assert.equal(stopKey("nope"), null);
  assert.equal(statusKey("nope"), "rc.status.unknown");
  assert.equal(bootReasonKey(undefined), "rc.boot.unknown");
  assert.equal(cycleStatusKey("nope"), "rc.status.unknown");
});

test("指示どおりの文言（確認・スリープの注意・再起動の権限・正常終了）", () => {
  assert.equal(ja["rc.confirm.check"], "対象サイトの AP {n} 台を、上限まで繰り返し同時に再起動します。再起動のたびに端末は切断されます");
  assert.equal(ja["rc.sleepWarning"], "このコンピュータがスリープすると検証は中断します。長時間の試験は常時稼働のサーバ（Ubuntu など）で実行してください");
  assert.equal(ja["rc.stop.restart_forbidden"], "再起動には Helpdesk 以上の権限が必要です");
  assert.equal(ja["rc.status.completed"], "正常終了（検出なし）");
  assert.equal(ja["rc.status.interrupted"], "中断");
});

test("実行中の判定", () => {
  assert.equal(isLoopActive("queued"), true);
  assert.equal(isLoopActive("running"), true);
  for (const s of ["completed", "detected", "failed", "cancelled", "interrupted", null, undefined]) {
    assert.equal(isLoopActive(s), false, String(s));
  }
});

test("時間の表示", () => {
  assert.equal(formatDuration(0), "0:00");
  assert.equal(formatDuration(65.9), "1:05");
  assert.equal(formatDuration(3600), "1:00:00");
  assert.equal(formatDuration(90061), "25:01:01");
  assert.equal(formatDuration(-5), "0:00");
  assert.equal(formatDuration(NaN), "0:00");
  const now = Date.parse("2030-01-01T00:10:00Z");
  assert.equal(secondsSince("2030-01-01T00:00:00Z", now), 600);
  assert.equal(secondsUntil("2030-01-01T01:10:00Z", now), 3600);
  assert.equal(secondsUntil("2029-12-31T00:00:00Z", now), 0);
  assert.equal(secondsSince(null, now), null);
  assert.equal(secondsUntil("not a date", now), null);
});

test("左ナビの印: 見ていない検出は赤、実行中はシアン、見たら消える", () => {
  const detected = { loop_id: "L1", status: "detected", stop_code: "detected" };
  const bootTimeout = { loop_id: "L2", status: "failed", stop_code: "boot_timeout" };
  const done = { loop_id: "L3", status: "completed", stop_code: "max_cycles" };
  assert.equal(navBadge(null, null), null);
  assert.equal(navBadge({ running: null, last: null }, null), null);
  assert.equal(navBadge({ running: null, last: detected }, null), "alert");
  assert.equal(navBadge({ running: null, last: detected }, "L1"), null);
  assert.equal(navBadge({ running: null, last: bootTimeout }, null), "alert");
  assert.equal(navBadge({ running: null, last: done }, null), null);
  assert.equal(navBadge({ running: { loop_id: "L4" }, last: done }, null), "running");
  assert.equal(navBadge({ running: { loop_id: "L4" }, last: detected }, "L1"), "running");
  assert.equal(isAlertStop({ status: "cancelled", stop_code: "cancelled" }), false);
});

test("画面: タブ 2 つ、確認のチェックが必須、/pcap は /radio-check へ転送", () => {
  const page = read("../src/app/radio-check/page.tsx");
  assert.match(page, />Radio Stuck Check</);
  assert.match(page, /t\("rc\.tab\.single"\)/);
  assert.match(page, /t\("rc\.tab\.loop"\)/);
  assert.match(page, /LOOP_ACK_STORAGE_KEY/);
  const tab = read("../src/app/components/RadioLoopTab.tsx");
  // 開始ボタンはチェックが入るまで押せない。送る confirm はチェックの値
  assert.match(tab, /disabled=\{!agreed \|\| busy\}/);
  assert.match(tab, /confirm: agreed/);
  assert.match(tab, /<SleepWarning \/>/);
  // pcapng はマスク中に押せない DownloadLink を通す
  assert.match(tab, /<DownloadLink[\s\S]*?getPcapFileUrl/);
  const cfg = read("../next.config.mjs");
  assert.match(cfg, /source: "\/pcap", destination: "\/radio-check"/);
  const shell = read("../src/app/components/AppShell.tsx");
  assert.match(shell, /item\.id === "radiocheck" \? radioBadge/);
});
