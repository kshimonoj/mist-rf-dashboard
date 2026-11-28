/**
 * 画面文言の翻訳（src/lib/i18n.ts と辞書 src/lib/i18n/{ja,en}.ts）の単体テスト。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync, readdirSync } from "node:fs";

import { translate, normalizeLang, DEFAULT_LANG } from "../src/lib/i18n.ts";
import { ja } from "../src/lib/i18n/ja.ts";
import { en } from "../src/lib/i18n/en.ts";

const DICTS = { ja, en };

test("ja と en のキーが完全に一致する", () => {
  const jaKeys = Object.keys(ja).sort();
  const enKeys = Object.keys(en).sort();
  assert.deepEqual(
    jaKeys.filter((k) => !(k in en)), [], "en に無いキー",
  );
  assert.deepEqual(
    enKeys.filter((k) => !(k in ja)), [], "ja に無いキー",
  );
  assert.equal(jaKeys.length, enKeys.length);
});

test("どちらの辞書にも空文字の値が無い", () => {
  for (const [lang, dict] of Object.entries(DICTS)) {
    for (const [k, v] of Object.entries(dict)) {
      assert.ok(typeof v === "string" && v.length > 0, `${lang}.${k} が空`);
    }
  }
});

test("プレースホルダ {name} の集合が ja と en で一致する", () => {
  const vars = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
  for (const k of Object.keys(ja)) {
    assert.deepEqual(vars(en[k]), vars(ja[k]), `キー ${k}`);
  }
});

test("辞書の文言に「版」を使っていない", () => {
  for (const [lang, dict] of Object.entries(DICTS)) {
    for (const [k, v] of Object.entries(dict)) {
      assert.ok(!v.includes("版"), `${lang}.${k}`);
    }
  }
});

test("指定言語の訳を返し、変数を埋め込む", () => {
  assert.equal(translate(DICTS, "en", "nav.history"), en["nav.history"]);
  assert.equal(translate(DICTS, "ja", "common.count", { n: 3 }), "3 件");
});

test("en に無いキーは ja にフォールバックする", () => {
  const dicts = { ja: { "only.ja": "日本語だけ" }, en: {} };
  assert.equal(translate(dicts, "en", "only.ja"), "日本語だけ");
});

test("どちらにも無いキーはキー自体を返す", () => {
  assert.equal(translate(DICTS, "en", "no.such.key"), "no.such.key");
  assert.equal(translate(DICTS, "ja", "no.such.key"), "no.such.key");
});

test("未指定の変数はプレースホルダのまま残す", () => {
  const dicts = { ja: { k: "{a} と {b}" }, en: {} };
  assert.equal(translate(dicts, "ja", "k", { a: 1 }), "1 と {b}");
});

test("言語の正規化（不明値は既定の ja）", () => {
  assert.equal(DEFAULT_LANG, "ja");
  assert.equal(normalizeLang("en"), "en");
  assert.equal(normalizeLang("ja"), "ja");
  assert.equal(normalizeLang(null), "ja");
  assert.equal(normalizeLang("fr"), "ja");
});

test("固有名詞は両言語で英字のまま", () => {
  for (const k of ["nav.hangap", "nav.floorpeak", "nav.rrm", "nav.report"]) {
    assert.equal(ja[k], en[k], k);
  }
});

test("UI ソースの t(…) のリテラルキーはすべて辞書に定義されている", () => {
  const root = new URL("../src/", import.meta.url);
  const files = readdirSync(root, { recursive: true })
    .filter((f) => /\.tsx?$/.test(f) && !f.includes("i18n/"));
  assert.ok(files.length > 20);
  const missing = [];
  for (const f of files) {
    const src = readFileSync(new URL(f, root), "utf8");
    for (const m of src.matchAll(/\bt\(\s*"([a-zA-Z0-9_.]+)"/g)) {
      if (!(m[1] in ja)) missing.push(`${f}: ${m[1]}`);
    }
  }
  assert.deepEqual(missing, []);
});
