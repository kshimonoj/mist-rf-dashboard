/**
 * 左サイドナビの定義（src/lib/nav.ts）の単体テスト。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import { NAV_ITEMS, isNavItemEnabled, activeNavId, resolveHomeTab } from "../src/lib/nav.ts";
import { ja } from "../src/lib/i18n/ja.ts";

test("デスティネーションは 9 つで、順序が固定", () => {
  assert.deepEqual(
    NAV_ITEMS.map((x) => x.id),
    ["overview", "floormap", "insights", "history", "hangap", "floorpeak", "rrm", "radiocheck", "report"],
  );
  assert.equal(new Set(NAV_ITEMS.map((x) => x.href)).size, 9);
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

test("F2: マスク ON 中は ?tab=floormap でも Floor Map にならない", () => {
  assert.equal(resolveHomeTab("floormap", true), "overview");
  assert.equal(resolveHomeTab("floormap", false), "floormap");
});

test("F2: ?tab= が無い・不明な値は Site Overview", () => {
  for (const masked of [true, false]) {
    assert.equal(resolveHomeTab(null, masked), "overview");
    assert.equal(resolveHomeTab("", masked), "overview");
    assert.equal(resolveHomeTab("overview", masked), "overview");
    assert.equal(resolveHomeTab("FloorMap", masked), "overview");
  }
});

test("F2: タブ解決は左ナビの無効判定と一致する", () => {
  const floormap = NAV_ITEMS.find((x) => x.id === "floormap");
  for (const masked of [true, false]) {
    assert.equal(resolveHomeTab("floormap", masked) === "floormap", isNavItemEnabled(floormap, masked));
  }
});

test("Radio Stuck Check（旧 Packet Capture）は /radio-check で、マスク中も選べる", () => {
  const item = NAV_ITEMS.find((x) => x.id === "radiocheck");
  assert.equal(item.href, "/radio-check");
  assert.equal(item.labelKey, "nav.radioCheck");
  assert.equal(isNavItemEnabled(item, true), true);
  assert.equal(activeNavId("/radio-check", "overview"), "radiocheck");
  assert.equal(NAV_ITEMS.find((x) => x.id === "pcap"), undefined);
});
