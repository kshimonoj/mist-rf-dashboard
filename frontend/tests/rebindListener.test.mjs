/**
 * F1 回帰テスト: スイッチ要素が作り直されてもリスナーが新しい要素に付くこと
 * （src/lib/rebindListener.ts。AppShell の useChangeEvent が使う）。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { createRebindingRef } from "../src/lib/rebindListener.ts";

const fire = (el) => el.dispatchEvent(new Event("change"));

test("展開 → 折りたたみ → 展開で作り直した要素でもハンドラが呼ばれる", () => {
  let calls = 0;
  const ref = createRebindingRef("change", () => () => { calls += 1; });
  const first = new EventTarget();
  ref(first);
  fire(first);
  assert.equal(calls, 1);

  // 折りたたみ: React が古い要素を外す（null）
  ref(null);
  fire(first);
  assert.equal(calls, 1, "外した要素では呼ばれない");

  // 展開: 新しい要素が付く
  const second = new EventTarget();
  ref(second);
  fire(second);
  assert.equal(calls, 2, "新しい要素で呼ばれる");
  fire(first);
  assert.equal(calls, 2, "古い要素には残っていない");
});

test("折りたたみ状態で開いた（最初は要素なし）→ 展開で付いた要素で呼ばれる", () => {
  let calls = 0;
  const ref = createRebindingRef("change", () => () => { calls += 1; });
  ref(null);
  const el = new EventTarget();
  ref(el);
  fire(el);
  assert.equal(calls, 1);
});

test("null を挟まず別の要素に置き換わっても二重に付かない", () => {
  let calls = 0;
  const ref = createRebindingRef("change", () => () => { calls += 1; });
  const a = new EventTarget();
  const b = new EventTarget();
  ref(a);
  ref(b);
  fire(a);
  fire(b);
  assert.equal(calls, 1);
});

test("ハンドラは呼び出し時点の最新を使う", () => {
  const seen = [];
  let current = () => seen.push("old");
  const ref = createRebindingRef("change", () => current);
  const el = new EventTarget();
  ref(el);
  current = () => seen.push("new");
  fire(el);
  assert.deepEqual(seen, ["new"]);
});

test("別のイベントでは呼ばれない", () => {
  let calls = 0;
  const ref = createRebindingRef("change", () => () => { calls += 1; });
  const el = new EventTarget();
  ref(el);
  el.dispatchEvent(new Event("input"));
  assert.equal(calls, 0);
});
