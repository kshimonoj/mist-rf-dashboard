/**
 * デモ用マスク（src/lib/mask.ts）の単体テスト。
 *
 * フロントにテスト基盤が無いので、**新しい依存は足さず** Node 標準の
 * `node --test` と型ストリップ（Node 22.6+）だけで動かす。
 *
 *   cd frontend && npm test
 *
 * 変換は純関数として切り出してあるので、UI を起動せずにここだけを検証できる。
 */
import assert from "node:assert/strict";
import { test, beforeEach } from "node:test";

import {
  createRegistry,
  useRegistry,
  setMaskEnabled,
  maskPayload,
  maskResponse,
  maskScalar,
  scrubText,
  resolveKind,
  DEMO_ADDRESS,
  downloadsDisabled,
  floorMapBlocked,
  prefetchForMask,
  classifyMac,
} from "../src/lib/mask.ts";

/** 各テストを独立したレジストリで始める（採番の持ち越しを避ける） */
function reset() {
  useRegistry(createRegistry());
}

beforeEach(reset);

// ---------------------------------------------------------------------------
// 1. 種別ごとの書式
// ---------------------------------------------------------------------------

test("AP名は AP-001 形式の連番になる", () => {
  const out = maskPayload([{ ap_name: "STASW-05F-AP63E-0190" }, { ap_name: "STASW-05F-AP63E-0191" }]);
  const names = out.map((r) => r.ap_name).sort();
  assert.deepEqual(names, ["AP-001", "AP-002"]);
});

test("サイト名は Site A / Site B になり、住所は固定の架空値になる", () => {
  const out = maskPayload([
    { id: "s1", name: "1_Kyobashi", address: "東京都中央区京橋1-2-3", ap_count: 3 },
    { id: "s2", name: "2_Osaka", address: "大阪府大阪市北区4-5-6", ap_count: 1 },
  ]);
  const names = out.map((r) => r.name).sort();
  assert.deepEqual(names, ["Site A", "Site B"]);
  assert.equal(out[0].address, DEMO_ADDRESS);
  assert.equal(out[1].address, DEMO_ADDRESS);
});

test("フロア名 / マップ名は Floor 1 形式になる", () => {
  const out = maskPayload([{ map_name: "10_STA-05F-Floorplan" }, { map_name: "11_STA-06F-Floorplan" }]);
  const names = out.map((r) => r.map_name).sort();
  assert.deepEqual(names, ["Floor 1", "Floor 2"]);
});

test("ホスト名は Client-001 形式になる", () => {
  const out = maskPayload({ hostname: "kshimono-mbp" });
  assert.equal(out.hostname, "Client-001");
});

test("MAC はローカル管理アドレス 02:f… になる", () => {
  const out = maskPayload({ mac: "02:00:00:81:e2:da" });
  assert.equal(out.mac, "02:f0:00:00:00:01");
});

test("IP は RFC 5737 のドキュメント用アドレスになる", () => {
  const out = maskPayload({ ip: "10.1.2.3" });
  assert.match(out.ip, /^192\.0\.2\.\d+$/);
});

test("シリアルは同じ桁数の英数字になる", () => {
  assert.equal(maskScalar("serial", "A1B2C3D4E5F6"), "DEMO00000001");
  assert.equal(maskScalar("serial", "A1B2C3D4E5F6").length, "A1B2C3D4E5F6".length);
});

test("SSID / Device Profile / RF Template / タグ / 環境名は CSV 仮名化と違う形になる", () => {
  assert.equal(maskScalar("ssid", "kyobashi-guest"), "SSID-001"); // CSV は SSID_001
  assert.equal(maskScalar("profileName", "Kyobashi-DP"), "Profile-001");
  assert.equal(maskScalar("rfTemplateName", "Kyobashi-RF"), "RF-Template-001");
  assert.equal(maskScalar("tag", "京橋3F"), "Tag-001");
  assert.equal(maskScalar("envName", "A社本番"), "Env-001");
});

test("CSV 仮名化（AP_0001 / SITE_001 / FLOOR_001 / HOST_0001）と同じ形にならない", () => {
  const out = maskPayload({ ap_name: "x", site_name: "y", map_name: "z", hostname: "w" });
  assert.doesNotMatch(out.ap_name, /^AP_\d+$/);
  assert.doesNotMatch(out.site_name, /^SITE_\d+$/);
  assert.doesNotMatch(out.map_name, /^FLOOR_\d+$/);
  assert.doesNotMatch(out.hostname, /^HOST_\d+$/);
});

// ---------------------------------------------------------------------------
// 2. 決定論性（同じ入力 → 常に同じ出力）
// ---------------------------------------------------------------------------

test("同じ入力は常に同じ出力になる（同一レジストリ内で繰り返し）", () => {
  const payload = { ap_name: "AP-西館-01", site_name: "1_Kyobashi", mac: "02:00:00:81:e2:da" };
  const a = maskPayload(payload);
  const b = maskPayload(payload);
  assert.deepEqual(a, b);
});

test("レジストリを作り直しても同じ入力なら同じ出力になる", () => {
  const payload = [
    { ap_name: "AP-A", mac: "aa:bb:cc:dd:ee:01", ip: "10.0.0.1" },
    { ap_name: "AP-B", mac: "aa:bb:cc:dd:ee:02", ip: "10.0.0.2" },
    { ap_name: "AP-C", mac: "aa:bb:cc:dd:ee:03", ip: "10.0.0.3" },
  ];
  const first = maskPayload(payload);
  reset();
  const second = maskPayload(payload);
  assert.deepEqual(first, second);
});

test("配列の並び順が変わっても同じ実名には同じ仮名が付く", () => {
  const rows = [{ ap_name: "AP-A" }, { ap_name: "AP-B" }, { ap_name: "AP-C" }];
  const forward = maskPayload(rows);
  const map = new Map(rows.map((r, i) => [r.ap_name, forward[i].ap_name]));
  reset();
  const reversed = maskPayload([...rows].reverse());
  for (let i = 0; i < reversed.length; i++) {
    const real = [...rows].reverse()[i].ap_name;
    assert.equal(reversed[i].ap_name, map.get(real));
  }
});

// ---------------------------------------------------------------------------
// 3. 衝突しないこと
// ---------------------------------------------------------------------------

test("数百件の異なる入力が、すべて異なる出力になる", () => {
  const rows = [];
  for (let i = 0; i < 500; i++) {
    rows.push({
      ap_name: `STASW-05F-AP63E-${String(i).padStart(4, "0")}`,
      mac: `02:00:00:${String(i % 256).padStart(2, "0")}:${String((i >> 8) % 256).padStart(2, "0")}:01`,
      hostname: `host-${i}`,
      site_name: `site-${i}`,
      map_name: `floor-${i}`,
    });
  }
  const out = maskPayload(rows);
  for (const key of ["ap_name", "hostname", "site_name", "map_name"]) {
    assert.equal(new Set(out.map((r) => r[key])).size, 500, `${key} が衝突した`);
  }
  // mac は入力側に重複があるので、実名の異なり数と一致していればよい
  const distinctMacs = new Set(rows.map((r) => r.mac)).size;
  assert.equal(new Set(out.map((r) => r.mac)).size, distinctMacs);
});

// ---------------------------------------------------------------------------
// 4. ネストしたオブジェクト・配列
// ---------------------------------------------------------------------------

test("ネストしたオブジェクト・配列の中の値も変換される", () => {
  const payload = {
    summary: {
      loader: {
        site_periods: [{ site_id: "uuid-1", site_name: "1_Kyobashi", rows: 10 }],
      },
    },
    recommendations: [{ ap_name: "AP-西館-01", actions: ["ch変更"], site_name: "1_Kyobashi" }],
  };
  const out = maskPayload(payload);
  assert.equal(out.summary.loader.site_periods[0].site_name, "Site A");
  assert.equal(out.recommendations[0].site_name, "Site A");
  assert.equal(out.recommendations[0].ap_name, "AP-001");
  // 元データは壊さない
  assert.equal(payload.summary.loader.site_periods[0].site_name, "1_Kyobashi");
});

test("周辺AP名（カンマ区切りの一覧）は要素ごとに変換され、件数と区切りが保たれる", () => {
  const out = maskPayload({ ap_name: "AP-X", "周辺AP名": "AP-A, AP-B, AP-C" });
  const parts = out["周辺AP名"].split(", ");
  assert.equal(parts.length, 3);
  for (const p of parts) assert.match(p, /^AP-\d{3}$/);
  assert.equal(new Set(parts).size, 3);
  // 一覧の中の AP も、単独で出てくる AP と同じ番号空間で採番される
  assert.ok(!parts.includes(out.ap_name));
});

test("metrics_json（JSON 文字列）の中の ap_name も変換される", () => {
  const out = maskPayload({ metrics_json: '{"avg_rssi":-70,"ap_name":"AP-西館-01"}' });
  const parsed = JSON.parse(out.metrics_json);
  assert.equal(parsed.ap_name, "AP-001");
  assert.equal(parsed.avg_rssi, -70);
});

// ---------------------------------------------------------------------------
// 5. 対象外のフィールド
// ---------------------------------------------------------------------------

test("数値・タイムスタンプ・ID・ファイル名は変換されない", () => {
  const payload = {
    id: "00000000-1111-2222-3333-444455556666",
    site_id: "aaaa-bbbb",
    ap_id: "cccc-dddd",
    target_id: "eeee-ffff",
    timestamp: "2026-08-19T03:00:00Z",
    saved_at: "2026-08-19T03:00:00Z",
    num_clients: 42,
    channel: 36,
    model: "AP45",
    status: "connected",
    filename: "ap_metrics_20260819_1200_JST.csv",
    country_code: "JP",
    vlan_id: 100,
  };
  const out = maskPayload(payload);
  assert.deepEqual(out, payload);
});

test("保存済み結果の name（ダウンロード・削除のキー）は変換されない", () => {
  const saved = maskPayload({
    name: "hangap_result_20260819_120000",
    saved_at: "2026-08-19T03:00:00Z",
    files: { csv: 100 },
    total_bytes: 100,
  });
  assert.equal(saved.name, "hangap_result_20260819_120000");

  const page = maskPayload({ job_id: null, name: "hangap_result_20260819_120000", columns: [], rows: [] });
  assert.equal(page.name, "hangap_result_20260819_120000");
});

test("column_kinds（キーが列名の入れ物）の値は壊さない", () => {
  const out = maskPayload({
    columns: ["ap_name", "site_name"],
    column_kinds: { ap_name: "text", site_name: "text" },
    rows: [{ ap_name: "AP-西館-01", site_name: "1_Kyobashi" }],
  });
  assert.deepEqual(out.column_kinds, { ap_name: "text", site_name: "text" });
  assert.deepEqual(out.columns, ["ap_name", "site_name"]);
  assert.equal(out.rows[0].ap_name, "AP-001");
  assert.equal(out.rows[0].site_name, "Site A");
});

// ---------------------------------------------------------------------------
// 6. トグル OFF
// ---------------------------------------------------------------------------

test("トグル OFF のときは入力がそのまま返る", () => {
  setMaskEnabled(false);
  const payload = { ap_name: "STASW-05F-AP63E-0190", mac: "02:00:00:81:e2:da" };
  assert.equal(maskResponse(payload), payload); // 同一オブジェクトがそのまま返る
});

test("トグル ON のときだけ変換される", () => {
  setMaskEnabled(true);
  try {
    const out = maskResponse({ ap_name: "STASW-05F-AP63E-0190" });
    assert.equal(out.ap_name, "AP-001");
  } finally {
    setMaskEnabled(false);
  }
});

// ---------------------------------------------------------------------------
// 7. 桁数・区切りの保持
// ---------------------------------------------------------------------------

test("MAC の桁数と区切りが保たれる", () => {
  assert.equal(maskScalar("mac", "02:00:00:81:e2:da"), "02:f0:00:00:00:01");
  assert.equal(maskScalar("mac", "02-00-00-81-e2-da"), "02-f0-00-00-00-01"); // 同じ AP → 同じ番号
  assert.equal(maskScalar("mac", "02000081e2da"), "02f000000001");
  assert.equal(maskScalar("mac", "02:00:00:81:E2:DA"), "02:F0:00:00:00:01"); // 大文字も維持
  assert.equal(maskScalar("mac", "0200.0081.e2da"), "02f0.0000.0001");
});

test("IP はドット区切り 4 オクテットのまま", () => {
  const masked = maskScalar("ip", "10.1.2.3");
  assert.match(masked, /^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$/);
});

test("すでにマスク済みの値を二重に変換しない", () => {
  assert.equal(maskScalar("mac", "02:f0:00:00:00:07"), "02:f0:00:00:00:07");
  assert.equal(maskScalar("ip", "192.0.2.11"), "192.0.2.11");
});

// ---------------------------------------------------------------------------
// 8. 自由文
// ---------------------------------------------------------------------------

test("分析条件の 対象サイト= はレジストリに無くても落ちる", () => {
  const out = scrubText("分析条件: 対象サイト=1_Kyobashi [abc-123] / 窓 2026-08-19 〜 / gap_factor=1.5");
  assert.ok(!out.includes("1_Kyobashi"), out);
  assert.ok(out.includes("Site A [abc-123]"), out);
  assert.ok(out.includes("gap_factor=1.5"), out);
});

test("対象サイト=すべて はそのまま残る", () => {
  const out = scrubText("分析条件: 対象サイト=すべて / 窓 なし");
  assert.ok(out.includes("対象サイト=すべて"), out);
});

test("同じ応答に入っている実名は、自由文からも落ちる", () => {
  const out = maskPayload({
    site_name: "1_Kyobashi",
    recommendations: [{ ap_name: "STASW-05F-AP63E-0190" }],
    detail: "RSSI -70dBm (1h平均) で STASW-05F-AP63E-0190 に接続継続（1_Kyobashi）",
  });
  assert.ok(!out.detail.includes("STASW-05F-AP63E-0190"), out.detail);
  assert.ok(!out.detail.includes("1_Kyobashi"), out.detail);
  assert.ok(out.detail.includes("AP-001"), out.detail);
  assert.ok(out.detail.includes("-70dBm"), out.detail);
});

test("自由文の中の MAC / IP も落ちる", () => {
  const out = scrubText("AP 02:00:00:81:e2:da (10.1.2.3) が応答しません");
  assert.ok(!out.includes("02:00:00:81:e2:da"), out);
  assert.ok(!out.includes("10.1.2.3"), out);
});

test("自由文の中の UUID は MAC と誤認されない", () => {
  const uuid = "20000000-0000-4000-8000-000000000001";
  assert.equal(scrubText(`site_id=${uuid}`), `site_id=${uuid}`);
});

// ---------------------------------------------------------------------------
// 9. フィールド名の判定
// ---------------------------------------------------------------------------

test("name の種別は同じオブジェクトの他のキーで決まる", () => {
  assert.equal(resolveKind("name", { id: "x", name: "y", mac: "z" }), "apName");
  assert.equal(resolveKind("name", { id: "x", name: "y", width: 100 }), "floorName");
  assert.equal(resolveKind("name", { id: "x", name: "y", mist_org_id: "o" }), "envName");
  assert.equal(resolveKind("name", { id: "x", name: "y", ap_count: 3 }), "siteName");
  assert.equal(resolveKind("name", { id: "x", name: "y" }), "siteName");
  assert.equal(resolveKind("name", { name: "y", saved_at: null, files: {} }), null);
});

test("target_name の種別は target_type で決まる", () => {
  const ap = maskPayload({ target_type: "ap", target_name: "STASW-AP-01" });
  assert.equal(ap.target_name, "AP-001");

  reset();
  const pair = maskPayload({ target_type: "ap_pair", target_name: "AP-A ↔ AP-B" });
  assert.equal(pair.target_name, "AP-001 ↔ AP-002");

  reset();
  const client = maskPayload({ target_type: "client", target_name: "kshimono-mbp" });
  assert.equal(client.target_name, "Client-001");
});

// ---------------------------------------------------------------------------
// 10. ダウンロード / Floor Map の一律無効化（29番: マスク中の事故防止）
// ---------------------------------------------------------------------------

test("マスク ON のときダウンロードは無効化され、OFF のときは無効化されない", () => {
  setMaskEnabled(true);
  try {
    assert.equal(downloadsDisabled(), true);
  } finally {
    setMaskEnabled(false);
  }
  assert.equal(downloadsDisabled(), false);
});

test("マスク ON のとき Floor Map は表示をブロックされ、OFF のときはブロックされない", () => {
  setMaskEnabled(true);
  try {
    assert.equal(floorMapBlocked(), true);
  } finally {
    setMaskEnabled(false);
  }
  assert.equal(floorMapBlocked(), false);
});

// ---------------------------------------------------------------------------
// 11. 自由文の取りこぼし対策: AP 名の先行取得（29番）
// ---------------------------------------------------------------------------

test("先行取得（別応答）で採番済みの AP 名は、その後の自由文からも落ちる", () => {
  // Hang AP / Floor Peak の「サイト選択時に AP 一覧を先行取得する」を模する:
  // 1 つ目の応答（AP 一覧）で ap_name を採番したあと、2 つ目の応答（警告文）の中の
  // 同じ AP 名も置換されることを確認する。
  maskPayload([{ ap_name: "STASW-05F-AP63E-0190", mac: "02:00:00:81:e2:da" }]);
  const out = maskPayload({
    warnings: ["STASW-05F-AP63E-0190 の応答が途絶えています"],
  });
  assert.ok(!out.warnings[0].includes("STASW-05F-AP63E-0190"), out.warnings[0]);
  assert.ok(out.warnings[0].includes("AP-001"), out.warnings[0]);
});

test("既知の限界: 先行取得していない AP 名は自由文にそのまま残る", () => {
  // 一覧に含まれない AP（撤去済み等）の名前は、警告文の中だけに出てきても落とせない。
  // 挙動が変わったら気づけるよう、ここで固定する。
  const out = scrubText("STASW-05F-AP63E-9999 の応答が途絶えています");
  assert.ok(out.includes("STASW-05F-AP63E-9999"), out);
});

test("prefetchForMask はマスク OFF のとき取得関数を呼ばない", async () => {
  setMaskEnabled(false);
  let called = false;
  await prefetchForMask(async () => { called = true; });
  assert.equal(called, false);
});

test("prefetchForMask はマスク ON のとき取得関数を呼び、失敗しても投げない", async () => {
  setMaskEnabled(true);
  try {
    let called = false;
    await prefetchForMask(async () => { called = true; });
    assert.equal(called, true);

    await assert.doesNotReject(prefetchForMask(async () => { throw new Error("network error"); }));
  } finally {
    setMaskEnabled(false);
  }
});

test("ホスト名の欄に MAC が入っていれば MAC として変換する", () => {
  const out = maskPayload({ target_type: "client", target_name: "02:00:00:81:e2:da" });
  assert.equal(out.target_name, "02:f0:00:00:00:01");
});

test("API トークンは桁数を保って伏せられる", () => {
  const out = maskPayload({ mist_api_token: "abcdefghij", mist_org_id: "org-uuid" });
  assert.equal(out.mist_api_token, "**********");
  assert.equal(out.mist_org_id, "org-uuid");
});

// ---------------------------------------------------------------------------
// 複数サイトを扱う分析（RRM）の応答
// ---------------------------------------------------------------------------

test("site_names / site_labels / requested_sites の配列も仮名化される", () => {
  const out = maskPayload({
    requested_sites: ["1_Kyobashi", "3_HPEN_Osaka"],
    site_names: ["1_Kyobashi", "3_HPEN_Osaka"],
    site_labels: ["1_Kyobashi [site-uuid-1]", "3_HPEN_Osaka [site-uuid-2]"],
    site_ids: ["site-uuid-1", "site-uuid-2"],
  });

  // 採番の順序は実名のハッシュ順なので、値そのものではなく対応関係を見る
  assert.deepEqual([...out.site_names].sort(), ["Site A", "Site B"]);
  assert.deepEqual(out.requested_sites, out.site_names);
  assert.deepEqual(out.site_labels, [
    `${out.site_names[0]} [site-uuid-1]`,
    `${out.site_names[1]} [site-uuid-2]`,
  ]);
  // site_id は URL と同じ扱いで残す（機能のキーなので置き換えない）
  assert.deepEqual(out.site_ids, ["site-uuid-1", "site-uuid-2"]);
});

test("RRM の明細行と AP 別集計は AP 名・MAC・サイト名が仮名化される", () => {
  const out = maskPayload({
    job_id: "abc",
    columns: ["event_timestamp", "ap_name"],
    rows: [
      {
        event_timestamp: "2026-08-20 02:01:29",
        classification: "RADAR",
        reason: "radar-detected",
        site_name: "1_Kyobashi",
        ap_name: "STASW-05F-AP63E-0190",
        ap_mac: "02:00:00:81:e2:da",
        band: "5",
        match_status: "too_far",
        contaminated: true,
        impact_clients: 3,
      },
    ],
    meta: {
      by_ap: [{ site_name: "1_Kyobashi", ap_name: "STASW-05F-AP63E-0190", ap_mac: "02:00:00:81:e2:da", changes: 4 }],
      hourly: [{ bucket: "2026-08-20 02:00:00", changes_RADAR: 1, changes_total: 1 }],
      class_colors: { RADAR: "D62728", POST_RADAR: "FF7F0E", RRM: "1F77B4" },
    },
  });

  const row = out.rows[0];
  assert.equal(row.ap_name, "AP-001");
  assert.equal(row.site_name, "Site A");
  assert.equal(row.ap_mac, "02:f0:00:00:00:01");
  // 分類・理由・照合状態・数値は分析の意味そのものなので変えない
  assert.equal(row.classification, "RADAR");
  assert.equal(row.reason, "radar-detected");
  assert.equal(row.match_status, "too_far");
  assert.equal(row.contaminated, true);
  assert.equal(row.impact_clients, 3);

  assert.equal(out.meta.by_ap[0].ap_name, "AP-001");
  assert.equal(out.meta.by_ap[0].site_name, "Site A");
  assert.deepEqual(out.meta.hourly[0], { bucket: "2026-08-20 02:00:00", changes_RADAR: 1, changes_total: 1 });
  assert.deepEqual(out.meta.class_colors, { RADAR: "D62728", POST_RADAR: "FF7F0E", RRM: "1F77B4" });
});

test("site_id（UUID）は名前の欄に入っていても採番しない", () => {
  // requested_site(s) は UI からは site_id が来る。ID を名前として採番すると
  // 対応表に載り、自由文の中の `[site_id]` まで置き換わって読めなくなる
  const out = maskPayload({
    requested_sites: ["bcb8f2c8-5cdb-4c3d-86f7-fe1c3a24c1ed"],
    site_names: ["1_Kyobashi"],
    site_labels: ["1_Kyobashi [bcb8f2c8-5cdb-4c3d-86f7-fe1c3a24c1ed]"],
    condition_text: "分析条件: 対象サイト=1_Kyobashi [bcb8f2c8-5cdb-4c3d-86f7-fe1c3a24c1ed] / 期間 …",
  });

  assert.deepEqual(out.requested_sites, ["bcb8f2c8-5cdb-4c3d-86f7-fe1c3a24c1ed"]);
  assert.deepEqual(out.site_labels, ["Site A [bcb8f2c8-5cdb-4c3d-86f7-fe1c3a24c1ed]"]);
  assert.ok(out.condition_text.includes("Site A [bcb8f2c8-5cdb-4c3d-86f7-fe1c3a24c1ed]"));
  assert.ok(!out.condition_text.includes("1_Kyobashi"));
});

test("自由文の対象サイトに括弧の無い生の site_id（UUID）が来ても、実名として採番しない", () => {
  // hangap.analysis.fmt_sites 等、ローダ解決前の site_id をそのままエコーする経路がある。
  // ここで採番すると ID が実名の対応表に載り、以後この UUID が出るたびに仮名（Site X）へ
  // 化けて固定化される（31番で実データにより確認したバグ）
  const uuid = "bcb8f2c8-5cdb-4c3d-86f7-fe1c3a24c1ed";
  const out = maskPayload({
    condition_text: `分析条件: 対象サイト=${uuid} / 窓 (指定なし) 〜 (指定なし)`,
  });
  assert.ok(out.condition_text.includes(uuid));

  // 採番されていれば、同じ UUID が別の自由文に現れたときも仮名に置き換わってしまう
  const out2 = maskPayload({
    result_summary_text: `参考: 対象サイト ${uuid} のログのみ使用`,
  });
  assert.ok(out2.result_summary_text.includes(uuid));
});

test("複数の生 site_id（UUID）が並んでも、どれも実名として採番しない", () => {
  const a = "bcb8f2c8-5cdb-4c3d-86f7-fe1c3a24c1ed";
  const b = "0a9b3e7a-a1ba-455c-996c-cefddd83c3b0";
  const out = maskPayload({
    condition_text: `分析条件: 対象サイト=${a}, ${b} / 期間 (指定なし)`,
  });
  assert.ok(out.condition_text.includes(a));
  assert.ok(out.condition_text.includes(b));
});

test("RRM の condition_text は対象サイトが落ちる", () => {
  const out = maskPayload({
    site_names: ["1_Kyobashi"],
    condition_text:
      "分析条件: 対象サイト=1_Kyobashi [site-uuid-1] / 期間 2026-08-20 00:00:00 〜 2026-08-22 00:00:00（半開区間 [start, end)） / バケット幅=3600 秒",
  });

  assert.ok(!out.condition_text.includes("1_Kyobashi"));
  assert.ok(out.condition_text.includes("Site A [site-uuid-1]"));
  assert.ok(out.condition_text.includes("バケット幅=3600 秒"));
});

// ---------------------------------------------------------------------------
// 再起動ループの証拠（52番）: パケットの MAC と AP 名がマスクされる
// ---------------------------------------------------------------------------

test("再起動ループの証拠は、送信元・宛先・BSSID・AP 名・聞き手が仮名になる（実 MAC が残らない）", () => {
  const real = {
    src: "0200aabb0001", dst: "0200ccdd0002", bssid: "0200aabb0003", ap: "0200aabb0000", listener: "0200eeff0000",
  };
  setMaskEnabled(true);
  const out = maskResponse({
    loop_id: "abc",
    cycles: [{
      cycle: 1,
      counts: [{ ap_mac: real.ap, ap_name: "TEST-AP-ONE", count: 1 }],
      evidence: [{
        ap_mac: real.ap, ap_name: "TEST-AP-ONE", kind: "beacon_check", pick: "beacon",
        src_mac: real.src, dst_mac: real.dst, bssid: real.bssid, frame_kind: "beacon", signal_dbm: -60,
        ts: "2026-12-21T01:02:03.123456Z", ts_us: 1_700_000_000_123_456, freq_mhz: 5180, channel: 36,
        listeners: [{ ap_mac: real.listener, ap_name: "TEST-AP-TWO" }],
      }],
    }],
  });
  const e = out.cycles[0].evidence[0];
  const dump = JSON.stringify(out);
  for (const v of Object.values(real)) assert.ok(!dump.includes(v), `実 MAC が残っている: ${v}`);
  assert.ok(!dump.includes("TEST-AP"), "実 AP 名が残っている");
  assert.match(e.src_mac, /^02f[0-9a-f]{9}$/);
  assert.match(e.dst_mac, /^02f[0-9a-f]{9}$/);
  assert.match(e.bssid, /^02f[0-9a-f]{9}$/);
  assert.match(e.ap_name, /^AP-\d{3}$/);
  assert.match(e.listeners[0].ap_name, /^AP-\d{3}$/);
  // 同じ MAC は件数の表と証拠で同じ仮名。意味のある値（種類・信号強度・時刻・チャネル）は変えない
  assert.equal(e.ap_mac, out.cycles[0].counts[0].ap_mac);
  assert.equal(e.ap_name, out.cycles[0].counts[0].ap_name);
  assert.deepEqual([e.frame_kind, e.signal_dbm, e.ts_us, e.channel, e.kind], ["beacon", -60, 1_700_000_000_123_456, 36, "beacon_check"]);
  setMaskEnabled(false);
});

// ---------------------------------------------------------------------------
// ブロードキャスト / マルチキャスト / ユニキャスト（53番）
// ---------------------------------------------------------------------------

test("MAC の種別: broadcast / multicast / unicast / 非 MAC", () => {
  assert.equal(classifyMac("ff:ff:ff:ff:ff:ff"), "broadcast");
  assert.equal(classifyMac("FFFFFFFFFFFF"), "broadcast");
  assert.equal(classifyMac("01:00:5e:00:00:fb"), "multicast");
  assert.equal(classifyMac("333300000001"), "multicast");
  assert.equal(classifyMac("aa:bb:cc:dd:ee:01"), "unicast");
  assert.equal(classifyMac("02:f0:00:00:00:01"), "unicast");
  assert.equal(classifyMac("not-a-mac"), null);
  assert.equal(classifyMac(null), null);
});

test("ブロードキャスト・マルチキャストはマスクしない（どの経路でも）", () => {
  setMaskEnabled(true);
  const out = maskPayload({ dst_mac: "ffffffffffff", src_mac: "aabbccddee01", bssid: "01005e0000fb" });
  assert.equal(out.dst_mac, "ffffffffffff");
  assert.equal(out.bssid, "01005e0000fb");
  assert.match(out.src_mac, /^02f/); // ユニキャストは従来どおり仮名
  assert.notEqual(out.src_mac, "aabbccddee01");
  assert.equal(maskScalar("mac", "FF:FF:FF:FF:FF:FF"), "FF:FF:FF:FF:FF:FF");
  assert.equal(maskScalar("mac", "01:00:5e:00:00:fb"), "01:00:5e:00:00:fb");
  assert.notEqual(maskScalar("mac", "aa:bb:cc:dd:ee:01"), "aa:bb:cc:dd:ee:01");
  // MAC 以外の欄（名前・ID）に 12 桁の 16 進が来ても、先頭ビットが 1 でも素通しにしない
  assert.notEqual(maskScalar("clientName", "a1b2c3d4e5f6"), "a1b2c3d4e5f6");
  assert.notEqual(maskScalar("apName", "3fb2c3d4e5f6"), "3fb2c3d4e5f6");
  // 自由文の中でも同じ
  const txt = scrubText("dst ff:ff:ff:ff:ff:ff from aa:bb:cc:dd:ee:02");
  assert.ok(txt.includes("ff:ff:ff:ff:ff:ff"));
  assert.ok(!txt.includes("aa:bb:cc:dd:ee:02"));
});

test("宛先の表示ラベル（ja / en）", async () => {
  const { formatMacLabel } = await import("../src/lib/radioLoop.ts");
  const { ja } = await import("../src/lib/i18n/ja.ts");
  const { en } = await import("../src/lib/i18n/en.ts");
  const tj = (k) => ja[k];
  const te = (k) => en[k];
  assert.equal(formatMacLabel("ffffffffffff", tj), "ブロードキャスト");
  assert.equal(formatMacLabel("ffffffffffff", te), "Broadcast");
  assert.equal(formatMacLabel("01005e0000fb", tj), "マルチキャスト 01:00:5e:00:00:fb");
  assert.equal(formatMacLabel("01005e0000fb", te), "Multicast 01:00:5e:00:00:fb");
  assert.equal(formatMacLabel("02f000000001", tj), "02:f0:00:00:00:01");
  assert.equal(formatMacLabel("aabbccddee01", tj), "aa:bb:cc:dd:ee:01");
  assert.equal(formatMacLabel(null, tj), "-");
});
