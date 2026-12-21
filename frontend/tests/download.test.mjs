/**
 * 管理パスワード付きダウンロード（src/lib/download.ts）と、DownloadLink の配線の単体テスト。
 * 値はすべて架空（test-secret-value 等）。
 */
import assert from "node:assert/strict";
import { test, beforeEach } from "node:test";
import { readFileSync } from "node:fs";

import { fetchDownload, filenameFromDisposition, downloadAuthKey, DownloadError } from "../src/lib/download.ts";
import { setSettingsKey, settingsKeyHeaders } from "../src/lib/settingsKey.ts";
import { ja } from "../src/lib/i18n/ja.ts";
import { en } from "../src/lib/i18n/en.ts";

beforeEach(() => setSettingsKey(""));

function fakeFetch(status, { headers = {}, body = "x", json } = {}) {
  const calls = [];
  const f = async (url, init) => {
    calls.push({ url, init });
    return new Response(json !== undefined ? JSON.stringify(json) : body, { status, headers });
  };
  f.calls = calls;
  return f;
}

test("管理パスワードあり: ヘッダ X-Settings-Key で送り、URL には載せない", async () => {
  setSettingsKey("test-secret-value");
  const f = fakeFetch(200, { headers: { "Content-Disposition": 'attachment; filename="a_b.pcapng"' } });
  const url = "http://localhost:8008/api/pcap/runs/r1/files/c1";
  const r = await fetchDownload(url, settingsKeyHeaders(), "fallback", f);
  assert.equal(f.calls.length, 1);
  assert.equal(f.calls[0].url, url);
  assert.ok(!f.calls[0].url.includes("test-secret-value"));
  assert.equal(f.calls[0].init.headers["X-Settings-Key"], "test-secret-value");
  assert.equal(f.calls[0].init.cache, "no-store"); // キャッシュ経由でパスワードの確認を飛ばさない
  assert.equal(r.filename, "a_b.pcapng");
  assert.equal(await r.blob.text(), "x");
});

test("管理パスワードなし（未入力）: ヘッダを付けず、同じ経路で取得できる", async () => {
  const f = fakeFetch(200);
  const r = await fetchDownload("http://x/api/f", settingsKeyHeaders(), "file.pcapng", f);
  assert.deepEqual(f.calls[0].init.headers, {});
  assert.equal(r.filename, "file.pcapng"); // Content-Disposition が無ければ fallback
});

test("401 / 403: DownloadError に理由の i18n キーが入る（既存の管理パスワードの文言）", async () => {
  for (const [status, key] of [[401, "settingsKey.err401"], [403, "settingsKey.err403"]]) {
    await assert.rejects(
      () => fetchDownload("http://x/api/f", {}, "f", fakeFetch(status, { json: { detail: "denied" } })),
      (e) => e instanceof DownloadError && e.status === status && e.authKey === key,
    );
    assert.ok(ja[key] && en[key]);
  }
  assert.equal(downloadAuthKey(404), null);
});

test("401 / 403 以外の失敗と通信エラー", async () => {
  await assert.rejects(
    () => fetchDownload("http://x/f", {}, "f", fakeFetch(404, { json: { detail: "not found" } })),
    (e) => e instanceof DownloadError && e.status === 404 && e.authKey === null && e.message === "not found",
  );
  await assert.rejects(
    () => fetchDownload("http://x/f", {}, "f", async () => { throw new TypeError("fail"); }),
    (e) => e instanceof DownloadError && e.status === 0 && e.authKey === null,
  );
  assert.ok(ja["download.failed"] && en["download.failed"]);
});

test("ファイル名: filename / filename* / パス区切りの除去 / fallback", () => {
  assert.equal(filenameFromDisposition('attachment; filename="loop_ab12_cycle003_pcapng.zip"', "f"), "loop_ab12_cycle003_pcapng.zip");
  assert.equal(filenameFromDisposition("attachment; filename=plain.pcapng", "f"), "plain.pcapng");
  assert.equal(filenameFromDisposition("attachment; filename*=utf-8''a%20b.pcapng", "f"), "a b.pcapng");
  assert.equal(filenameFromDisposition('attachment; filename="../../etc/x"', "f"), "_.._etc_x");
  assert.equal(filenameFromDisposition('attachment; filename=".."', "fb"), "fb");
  assert.equal(filenameFromDisposition(null, "fb.bin"), "fb.bin");
  assert.equal(filenameFromDisposition('attachment; filename=""', "fb.bin"), "fb.bin");
});

test("配線: pcapng の 3 つの導線は auth、マスク中の無効化は auth より先", () => {
  const link = readFileSync(new URL("../src/app/components/DownloadLink.tsx", import.meta.url), "utf8");
  assert.ok(link.indexOf("if (blocked)") < link.indexOf("if (auth)"), "マスク中は auth でも無効のまま");
  assert.match(link, /settingsKeyHeaders\(\)/);
  assert.ok(!/[?&]key=|settingsKey.*href/.test(link), "キーを URL に載せない");
  const loop = readFileSync(new URL("../src/app/components/RadioLoopTab.tsx", import.meta.url), "utf8");
  assert.match(loop, /href=\{getPcapFileUrl\(f\.run_id, f\.capture_id\)\}\s+auth/);
  assert.match(loop, /getLatestPassUrl\(loop\.loop_id\)\} auth/);
  const rc = readFileSync(new URL("../src/app/radio-check/page.tsx", import.meta.url), "utf8");
  assert.match(rc, /href=\{getPcapFileUrl\(run\.run_id, g\.capture_id as string\)\}\s+auth/);
});
