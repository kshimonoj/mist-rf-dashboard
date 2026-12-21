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
  apVerdict, verdictKey, verdictColor, beaconReasonKey, cycleVerdictCounts, AP_VERDICTS, BEACON_REASONS,
  EVIDENCE_KINDS, EVIDENCE_PICKS, evidenceKindKey, evidencePickKey, formatMac, formatSignal, microSuffix, evidenceOf,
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


// ---------------------------------------------------------------------------
// ビーコン確認（48番）

test("AP の判定: 正常・取り直しで回復・静か・確認不可・検出・途中", () => {
  assert.equal(apVerdict({ count: 3, recaptured: false, recapture_count: null }), "ok");
  assert.equal(apVerdict({ count: 0, recaptured: true, recapture_count: 2 }), "recovered");
  assert.equal(apVerdict({ count: 0, recaptured: true, recapture_count: 0, beacon: { result: "heard" } }), "quiet");
  assert.equal(apVerdict({ count: 0, recaptured: true, recapture_count: 0, beacon: { result: "not_heard" } }), "detected");
  assert.equal(apVerdict({ count: 0, recaptured: true, recapture_count: 0, beacon: { result: "unverifiable" } }), "unverifiable");
  // 取り直し・ビーコン確認の途中、未計測
  assert.equal(apVerdict({ count: 0, recaptured: false, recapture_count: null }), "pending");
  assert.equal(apVerdict({ count: 0, recaptured: true, recapture_count: null }), "pending");
  assert.equal(apVerdict({ count: 0, recaptured: true, recapture_count: 0 }), "pending");
  assert.equal(apVerdict({ count: null, recaptured: false, recapture_count: null }), "pending");
  // 47 番の記録（beacon なし）で取り直しも 0 件 → 判定は出さない（検出の印はループの detected で出る）
  assert.equal(apVerdict({ count: 0, recaptured: true, recapture_count: 0, beacon: null }), "pending");
});

test("判定の色: 検出 = 赤、確認不可 = 黄、静か = シアン", () => {
  assert.equal(verdictColor("detected"), "var(--red)");
  assert.equal(verdictColor("unverifiable"), "var(--yellow)");
  assert.equal(verdictColor("quiet"), "var(--cyan)");
  assert.equal(verdictColor("ok"), "var(--green)");
});

test("周回の静か・確認不可・検出の台数", () => {
  const z = { count: 0, recaptured: true, recapture_count: 0 };
  assert.deepEqual(cycleVerdictCounts([
    { count: 5 }, { ...z, beacon: { result: "heard" } }, { ...z, beacon: { result: "heard" } },
    { ...z, beacon: { result: "unverifiable" } }, { ...z, beacon: { result: "not_heard" } },
  ]), { quiet: 2, unverifiable: 1, detected: 1 });
  assert.deepEqual(cycleVerdictCounts([]), { quiet: 0, unverifiable: 0, detected: 0 });
});

test("ビーコン確認の段階・結果・理由のコードがバックエンドと一致し、ja / en の文がある", () => {
  const bc = read("../../backend/pcap/beacon.py");
  for (const r of BEACON_REASONS) assert.match(bc, new RegExp(`R_\\w+ = "${r}"`), r);
  for (const r of ["heard", "not_heard", "unverifiable"]) assert.match(bc, new RegExp(`= "${r}"`), r);
  const reasonDefs = [...bc.matchAll(/^R_\w+ = "(\w+)"/gm)].map((m) => m[1]);
  assert.deepEqual([...reasonDefs].sort(), [...BEACON_REASONS].sort());
  assert.match(read("../../backend/pcap/loop.py"), /PHASE_BEACON_CHECK = "beacon_check"/);
  const keys = [
    ...AP_VERDICTS.map(verdictKey), ...BEACON_REASONS.map(beaconReasonKey), beaconReasonKey("nope"),
    "rc.phase.beacon_check", "rc.counts.verdict", "rc.counts.beacon", "rc.beacon.heard", "rc.beacon.notHeard",
    "rc.beacon.control", "rc.cycles.quiet", "rc.cycles.unverifiable", "rc.cycles.beaconFile",
    "rc.detected.listeners", "rc.explain.summary", "rc.explain.capture", "rc.explain.recapture",
    "rc.explain.beacon", "rc.explain.quiet", "rc.explain.detected", "rc.explain.unverifiable", "rc.explain.limit",
  ];
  for (const k of keys) {
    assert.ok(ja[k], `ja ${k}`);
    assert.ok(en[k], `en ${k}`);
  }
  assert.equal(beaconReasonKey("nope"), "rc.beaconReason.unknown");
  assert.equal(ja["rc.verdict.quiet"], "静か（電波は出ている）");
  assert.equal(ja["rc.verdict.unverifiable"], "確認不可");
  assert.equal(ja["rc.verdict.detected"], "検出");
});

test("画面: 件数の表に判定とビーコン確認の列、周回に静か・確認不可、判定の流れの折りたたみ", () => {
  const src = read("../src/app/components/RadioLoopTab.tsx");
  assert.match(src, /rc\.counts\.verdict/);
  assert.match(src, /rc\.counts\.beacon/);
  assert.match(src, /rc\.cycles\.unverifiable/);
  assert.match(src, /rc\.cycles\.beaconFile/);
  assert.match(src, /<LoopExplain \/>/);
  assert.match(src, /<details/);
});

// ---------------------------------------------------------------------------
// 合格した判定の証拠（52番）
// ---------------------------------------------------------------------------

test("証拠: 種類・選び方のコードがバックエンドと一致し、文は ja / en の両方にある", () => {
  const py = read("../../backend/pcap/evidence.py");
  for (const k of EVIDENCE_KINDS) assert.match(py, new RegExp(`KIND_\\w+ = "${k}"`), k);
  for (const k of EVIDENCE_PICKS) assert.match(py, new RegExp(`PICK_\\w+ = "${k}"`), k);
  const keys = [
    ...EVIDENCE_KINDS.map(evidenceKindKey), ...EVIDENCE_PICKS.map(evidencePickKey),
    evidenceKindKey("???"), "rc.ev.title", "rc.ev.none", "rc.ev.notRecorded", "rc.ev.dir.tx", "rc.ev.dir.rx",
    "rc.ev.dir.unknown", "rc.ev.loading", "rc.ev.retry.yes", "rc.ev.retry.no", "rc.latestPass.download", "rc.latestPass.none",
  ];
  for (const k of keys) {
    assert.ok(ja[k], `ja: ${k}`);
    assert.ok(en[k], `en: ${k}`);
  }
  assert.equal(evidenceKindKey("???"), "rc.ev.kind.unknown");
  assert.equal(evidencePickKey("???"), null);
  assert.equal(evidencePickKey(null), null);
});

test("証拠: MAC・信号強度・時刻の端数の表示", () => {
  assert.equal(formatMac("5c5b35aabbcc"), "5c:5b:35:aa:bb:cc");
  assert.equal(formatMac("02f000000001"), "02:f0:00:00:00:01"); // マスク後の値も同じ形
  assert.equal(formatMac("02:f0:00:00:00:01"), "02:f0:00:00:00:01");
  assert.equal(formatMac(null), "-");
  assert.equal(formatSignal(-60), "-60 dBm");
  assert.equal(formatSignal(null), "-"); // radiotap に無ければ空
  assert.equal(microSuffix(1_700_000_000_000_005), ".000005");
  assert.equal(microSuffix(1_700_000_001_123_456), ".123456");
  assert.equal(microSuffix(null), "");
  assert.equal(evidenceOf([{ ap_mac: "a" }, { ap_mac: "b", x: 1 }], "b").x, 1);
  assert.equal(evidenceOf(undefined, "b"), undefined);
});

test("画面: AP の行を開くと証拠を出し、最新の合格周回の pcapng は DownloadLink（マスク中は無効）を通す", () => {
  const tab = read("../src/app/components/RadioLoopTab.tsx");
  assert.match(tab, /<EvidenceView e=\{evidenceOf\(evidenceList, c\.ap_mac\)\}/);
  assert.match(tab, /aria-expanded=\{isOpen\}/);
  assert.match(tab, /<DownloadLink href=\{getLatestPassUrl\(loop\.loop_id\)\}/);
  assert.match(tab, /rc\.ev\.listeners/); // 「静か」の AP には聞き手を添える
  assert.match(tab, /fetchCycleEvidence\(loopId, cycle\.cycle\)/); // 古い周回の証拠は行を開いたときに取る
  const api = read("../src/lib/api.ts");
  assert.match(api, /getLatestPassUrl[\s\S]*?\/latest-pass/);
});
