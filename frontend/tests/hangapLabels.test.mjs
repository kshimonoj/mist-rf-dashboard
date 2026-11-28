/**
 * Hang AP 結果表の列ラベル（src/lib/hangapLabels.ts）の単体テスト。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";

import { HANGAP_COLUMN_LABELS_EN, hangapColumnLabel } from "../src/lib/hangapLabels.ts";

const detectorSrc = readFileSync(
  new URL("../../backend/hangap/detector.py", import.meta.url), "utf8",
);

test("en のラベルは backend の 31 列すべてを覆う", () => {
  const keys = Object.keys(HANGAP_COLUMN_LABELS_EN);
  assert.equal(keys.length, 31);
  for (const k of keys) {
    assert.ok(detectorSrc.includes(JSON.stringify(k)), `detector.py に列 ${k} が無い`);
  }
});

test("ja は列キーをそのまま表示する", () => {
  assert.equal(hangapColumnLabel("回復状況", "ja"), "回復状況");
  assert.equal(hangapColumnLabel("ap_name", "ja"), "ap_name");
});

test("en は表示ラベルに置き換える（キーは変えない）", () => {
  assert.equal(hangapColumnLabel("回復状況", "en"), HANGAP_COLUMN_LABELS_EN["回復状況"]);
  assert.notEqual(hangapColumnLabel("区間番号", "en"), "区間番号");
});

test("未知の列キーは言語を問わず生のキーを表示する", () => {
  assert.equal(hangapColumnLabel("新しい列", "en"), "新しい列");
  assert.equal(hangapColumnLabel("新しい列", "ja"), "新しい列");
});

test("en のラベルに日本語が残っていない", () => {
  for (const [k, v] of Object.entries(HANGAP_COLUMN_LABELS_EN)) {
    assert.ok(!/[぀-ヿ一-鿿]/.test(v), `${k} → ${v}`);
  }
});
