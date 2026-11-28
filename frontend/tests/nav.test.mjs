/**
 * 左サイドナビの定義（src/lib/nav.ts）の単体テスト。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { NAV_ITEMS, isNavItemEnabled, activeNavId } from "../src/lib/nav.ts";
import { ja } from "../src/lib/i18n/ja.ts";

test("デスティネーションは 8 つで、順序が固定", () => {
  assert.deepEqual(
    NAV_ITEMS.map((x) => x.id),
    ["overview", "floormap", "insights", "history", "hangap", "floorpeak", "rrm", "report"],
  );
  assert.equal(new Set(NAV_ITEMS.map((x) => x.href)).size, 8);
});

test("ラベルと無効理由の i18n キーが辞書にある", () => {
  for (const item of NAV_ITEMS) {
    assert.ok(item.labelKey in ja, item.labelKey);
    if (item.blockedReasonKey) assert.ok(item.blockedReasonKey in ja, item.blockedReasonKey);
  }
});

test("マスク ON で無効になるのは Floor Map と Report だけ", () => {
  const disabled = NAV_ITEMS.filter((x) => !isNavItemEnabled(x, true)).map((x) => x.id);
  assert.deepEqual(disabled, ["floormap", "report"]);
  for (const x of NAV_ITEMS.filter((i) => i.maskBlocked)) {
    assert.ok(x.blockedReasonKey, `${x.id} に理由が無い`);
  }
});

test("マスク OFF ではすべて有効", () => {
  assert.ok(NAV_ITEMS.every((x) => isNavItemEnabled(x, false)));
});

test("現在地の判定", () => {
  assert.equal(activeNavId("/", "overview"), "overview");
  assert.equal(activeNavId("/", "floormap"), "floormap");
  assert.equal(activeNavId("/hangap", "overview"), "hangap");
  assert.equal(activeNavId("/history", "floormap"), "history");
  assert.equal(activeNavId("/sites/test-site-id", "overview"), "overview");
  assert.equal(activeNavId("/snapshot/1", "overview"), "overview");
  assert.equal(activeNavId("/tags", "overview"), null);
  assert.equal(activeNavId("/rrmx", "overview"), null);
});
