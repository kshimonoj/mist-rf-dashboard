/**
 * 機能ごとの有効・無効（51番）の画面側の判定（src/lib/features.ts）と、辞書・組み込みの確認。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  FEATURE_KEYS, collectionKey, enabledSet, featureForPath, homeFallback, scheduleText, sortCollections,
  toggleErrorKey, visibleFeatureIds,
} from "../src/lib/features.ts";
import { NAV_ITEMS } from "../src/lib/nav.ts";
import { ja } from "../src/lib/i18n/ja.ts";
import { en } from "../src/lib/i18n/en.ts";

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

test("機能の ID は左ナビの 9 項目と同じ順", () => {
  assert.deepEqual([...FEATURE_KEYS], NAV_ITEMS.map((x) => x.id));
});

test("左ナビは有効な機能だけ。全部無効なら空", () => {
  assert.deepEqual(visibleFeatureIds(NAV_ITEMS, new Set()), []);
  const only = visibleFeatureIds(NAV_ITEMS, enabledSet([{ id: "radiocheck", enabled: true }, { id: "rrm", enabled: false }]));
  assert.deepEqual(only.map((x) => x.id), ["radiocheck"]);
  const all = visibleFeatureIds(NAV_ITEMS, new Set(FEATURE_KEYS));
  assert.equal(all.length, 9);
});

test("ページ → 機能（URL 直接アクセスの判定）", () => {
  assert.equal(featureForPath("/", "overview"), "overview");
  assert.equal(featureForPath("/", "floormap"), "floormap");
  assert.equal(featureForPath("/sites/abc", "overview"), "overview");
  assert.equal(featureForPath("/sites/abc/aps/x", "overview"), "overview");
  assert.equal(featureForPath("/snapshot/1", "overview"), "overview");
  assert.equal(featureForPath("/tags", "overview"), "overview");
  assert.equal(featureForPath("/insights", "overview"), "insights");
  assert.equal(featureForPath("/history", "overview"), "history");
  assert.equal(featureForPath("/hangap", "overview"), "hangap");
  assert.equal(featureForPath("/floorpeak", "overview"), "floorpeak");
  assert.equal(featureForPath("/rrm", "overview"), "rrm");
  assert.equal(featureForPath("/radio-check", "overview"), "radiocheck");
  assert.equal(featureForPath("/report", "overview"), "report");
  assert.equal(featureForPath("/unknown", "overview"), null);
  // 左ナビの href はすべて機能に対応する
  for (const item of NAV_ITEMS) {
    const [path, query] = item.href.split("?");
    const tab = query === "tab=floormap" ? "floormap" : "overview";
    assert.equal(featureForPath(path, tab), item.id, item.href);
  }
});

test("トップページで Site Overview が無効なときの移動先", () => {
  assert.equal(homeFallback(NAV_ITEMS, new Set()), null);
  assert.equal(homeFallback(NAV_ITEMS, new Set(["overview"])), null);
  assert.equal(homeFallback(NAV_ITEMS, new Set(["radiocheck"])), "/radio-check");
  assert.equal(homeFallback(NAV_ITEMS, new Set(["floormap", "report"])), "/?tab=floormap");
});

test("収集の間隔の文", () => {
  assert.deepEqual(scheduleText({ kind: "interval", seconds: 300 }), { key: "features.every.seconds", params: { n: 300 } });
  assert.deepEqual(scheduleText({ kind: "interval", minutes: 30 }), { key: "features.every.minutes", params: { n: 30 } });
  assert.deepEqual(scheduleText({ kind: "hourly" }), { key: "features.every.hourly", params: {} });
  assert.deepEqual(scheduleText({ kind: "daily", time: "04:30" }), { key: "features.every.daily", params: { time: "04:30" } });
  assert.equal(ja["features.col.ap_stats"].replace("{every}", ja["features.every.seconds"].replace("{n}", "300")),
    "AP の統計を収集（300 秒ごと）");
});

test("収集の一覧は定義の順に並べる", () => {
  assert.deepEqual(sortCollections(["rf_neighbors", "ap_stats", "ap_events"]), ["ap_stats", "ap_events", "rf_neighbors"]);
});

test("切り替えの失敗の文", () => {
  assert.equal(toggleErrorKey({ status: 401 }), "settingsKey.err401");
  assert.equal(toggleErrorKey({ status: 403 }), "settingsKey.err403");
  assert.equal(toggleErrorKey({ status: 409, code: "busy.loop_running" }), "features.busy.loop_running");
  assert.equal(toggleErrorKey({ status: 500 }), null);
});

test("機能・収集・警告の文が ja/en の両方にある", () => {
  const keys = [
    ...FEATURE_KEYS.map((f) => `features.desc.${f}`),
    ...["ap_stats", "client_stats", "ap_metrics_log", "client_log", "floormap_log", "sle_log", "ap_events",
      "rf_neighbors", "insights_analysis"].map(collectionKey),
    ...["loop_running", "run_running", "candidates_running"].map((r) => `features.busy.${r}`),
    "rc.adminDisabledWarning", "features.noPastData", "features.disabledTitle", "features.enableButton",
    "features.allDisabledTitle", "features.navEmpty",
  ];
  for (const k of keys) {
    assert.ok(k in ja, `ja: ${k}`);
    assert.ok(k in en, `en: ${k}`);
  }
  const jaKeys = Object.keys(ja).filter((k) => k.startsWith("features."));
  const enKeys = Object.keys(en).filter((k) => k.startsWith("features."));
  assert.deepEqual(jaKeys.sort(), enKeys.sort());
  assert.match(ja["rc.adminDisabledWarning"], /SETTINGS_SECRET_ENABLED=true/);
  assert.match(en["rc.adminDisabledWarning"], /SETTINGS_SECRET_ENABLED=true/);
});

test("画面への組み込み: ナビの絞り込み・無効の画面・見出しのスイッチ・管理パスワード欄の出し分け", () => {
  const shell = src("app/components/AppShell.tsx");
  assert.match(shell, /visibleFeatureIds\(NAV_ITEMS, enabled\)/);
  assert.match(shell, /<FeatureDisabledPanel id=\{currentFeature\} \/>/);
  assert.match(shell, /<FeatureSwitch id=\{currentFeature\}/);
  assert.match(shell, /\{adminEnabled && <SettingsKeyRow/);
  // Radio Stuck Check が無効なら印の問い合わせをしない
  assert.match(shell, /isEnabled\("radiocheck"\) \? "rc-loops-status" : null/);
  const modal = src("app/components/SettingsModal.tsx");
  assert.match(modal, /<FeaturesSection \/>/);
  const rc = src("app/radio-check/page.tsx");
  assert.match(rc, /t\("rc\.adminDisabledWarning"\)/);
  // 管理パスワードが無効ならキー未入力で止めない
  assert.match(rc, /adminEnabled && !keyPresent/);
  assert.match(src("app/components/RadioLoopTab.tsx"), /adminEnabled && !keyPresent/);
});

test("書き込み（GET 以外）はすべて writeFetch（管理パスワードのヘッダ付き）を通す", () => {
  const api = src("lib/api.ts");
  // fetch( の直後 6 行に method: "POST|PUT|DELETE" があるものは writeFetch でなければならない
  const lines = api.split("\n");
  const bad = [];
  lines.forEach((l, i) => {
    if (!/[^a-zA-Z]fetch\(/.test(l)) return;
    const win = lines.slice(i, i + 6).join("\n");
    if (/method:\s*"(POST|PUT|DELETE|PATCH)"/.test(win) || /^\s*method,\s*$/m.test(win)) bad.push(`${i + 1}: ${l.trim()}`);
  });
  assert.deepEqual(bad, []);
  assert.ok((api.match(/writeFetch\(/g) ?? []).length >= 20);
});
