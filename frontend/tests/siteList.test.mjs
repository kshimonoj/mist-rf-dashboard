/**
 * サイト一覧の取得失敗の表示（46 番）。Mist の 429 を「サイト 0 件」と取り違えて空の枠だけを出さない。
 *
 *   cd frontend && npm test
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { siteListErrorKey, SITE_LIST_ERROR_KEYS, SITE_LIST_GENERIC_ERROR_KEY } from "../src/lib/siteList.ts";
import { ja } from "../src/lib/i18n/ja.ts";
import { en } from "../src/lib/i18n/en.ts";

test("取得失敗の理由コードから文を選ぶ。エラーでなければ null", () => {
  assert.equal(siteListErrorKey(undefined), null);
  assert.equal(siteListErrorKey(null), null);
  assert.equal(siteListErrorKey({ status: 503, code: "mist_rate_limited" }), "sites.err.rateLimited");
  assert.equal(siteListErrorKey({ status: 503 }), "sites.err.rateLimited");
  assert.equal(siteListErrorKey({ status: 502, code: "mist_auth" }), "sites.err.auth");
  assert.equal(siteListErrorKey({ status: 502, code: "mist_unavailable" }), "sites.err.unavailable");
  assert.equal(siteListErrorKey({ status: 502 }), "sites.err.unavailable");
  // バックエンドに届かない・Mist 以外の 500 は Mist のせいと書かない
  assert.equal(siteListErrorKey(new Error("network")), "sites.err.generic");
  assert.equal(siteListErrorKey({ status: 500 }), "sites.err.generic");
  for (const key of [...Object.values(SITE_LIST_ERROR_KEYS), SITE_LIST_GENERIC_ERROR_KEY, "sites.retry", "sites.empty"]) {
    assert.ok(ja[key], `ja ${key}`);
    assert.ok(en[key], `en ${key}`);
  }
  assert.match(ja["sites.err.rateLimited"], /HTTP 429/);
});

test("サイト一覧を使う画面は、取得失敗を空の一覧として扱わず案内を出す", () => {
  const read = (p) => readFileSync(new URL(p, import.meta.url), "utf8");
  // Radio Stuck Check のページと、そこから切り出したサイト選択のプルダウン
  const pcap = read("../src/app/radio-check/page.tsx") + read("../src/app/components/SiteDropdown.tsx");
  // サイト選択のプルダウン: 0 件のときは失敗・読み込み中・本当に無い、のどれかを表示する
  assert.match(pcap, /sites\.length === 0 &&/);
  assert.match(pcap, /<SiteListError error=\{state\.error\}/);
  assert.match(pcap, /t\("sites\.empty"\)/);
  assert.match(pcap, /error: sitesError/);
  for (const f of ["../src/app/page.tsx", "../src/app/history/page.tsx",
    "../src/app/components/FloorMapTab.tsx", "../src/app/components/SettingsModal.tsx"]) {
    assert.match(read(f), /<SiteListError /, f);
  }
  // apiFetch は detail.code を ApiError に持たせる
  const api = read("../src/lib/api.ts");
  assert.match(api, /throw new ApiError\(maskedDetail\(message\) \?\? `API error \$\{res\.status\}: \$\{path\}`, res\.status, code\)/);
});

test("Hang AP のサイト選択を label で囲まない（外側クリック用の覆いのクリックがボタンに転送され、閉じなくなる）", () => {
  const src = readFileSync(new URL("../src/app/hangap/page.tsx", import.meta.url), "utf8");
  const i = src.indexOf("<SiteSelect\n");
  assert.ok(i > 0);
  const before = src.slice(0, i);
  const lastLabelOpen = before.lastIndexOf("<label");
  const lastLabelClose = before.lastIndexOf("</label>");
  assert.ok(lastLabelOpen < lastLabelClose, "SiteSelect が <label> の内側にある");
});
