"""pcap.runner: Mist をモックしたキャプチャ実行（停止の保証・失敗の扱い・パイプライン）。"""
from __future__ import annotations

import threading
import time

import pytest

import _pcapsynth as S
from conftest import SITE, FakeApi, ap_stat, new_run
from pcap import store
from pcap.grouping import make_groups
from pcap.mist_api import Resp
from pcap.radios import radios_from_ap_stats
from pcap.runner import ABORT_BUSY, ABORT_FORBIDDEN, CaptureRunner, cleanup_interrupted

A, B, C = "020000000001", "020000000002", "020000000003"
STATS = [ap_stat(A, "A", 36, "020000a00010"), ap_stat(B, "B", 36, "020000b00010"),
         ap_stat(C, "C", 100, "020000c00010")]


def frames_for(aps):
    out = []
    if A in aps:
        out.append(S.frame(5180, *S.BEACON, S.BCAST, "020000b00011"))       # A が B のビーコンを受信
        out.append(S.frame(5500, *S.PROBE_RESP, "020000ee0001", "020000c00011", direction="tx"))
    if B in aps:
        out.append(S.frame(5180, *S.BEACON, S.BCAST, "020000a00011"))       # B が A のビーコンを受信
    return out


def setup(pcap_db, tmp_path, api=None, **kw):
    api = api or FakeApi(STATS, frames_for)
    groups = make_groups(radios_from_ap_stats(STATS))
    rid = new_run(pcap_db, groups)
    r = CaptureRunner(api, rid, SITE, groups, seconds=kw.pop("seconds", 0), pcap_dir=str(tmp_path),
                      sleep=lambda s: None, url_wait_seconds=kw.pop("url_wait", 10), url_poll_seconds=1, **kw)
    return api, groups, rid, r


def run_row(factory, rid):
    from models import PcapRun
    db = factory()
    try:
        row = db.query(PcapRun).filter(PcapRun.id == rid).first()
        return {c: getattr(row, c) for c in ("status", "abort_reason", "active_capture_id", "groups_done")}
    finally:
        db.close()


def group_rows(factory, rid):
    from models import PcapGroup
    db = factory()
    try:
        return {g.group_index: (g.status, g.error) for g in db.query(PcapGroup).filter(PcapGroup.run_id == rid)}
    finally:
        db.close()


def test_normal_run_stops_every_capture_and_saves_rows(pcap_db, tmp_path):
    api, groups, rid, r = setup(pcap_db, tmp_path)
    assert [g.ap_macs for g in groups] == [[A, C], [B]]
    rows = r.run()
    assert api.count("POST") == 2 and api.count("DELETE") == 2 and api.running is None
    assert all(c[2] == 60 for c in api.calls if c[0] == "POST")  # duration は 60 を送る
    st = run_row(pcap_db, rid)
    assert st["status"] == "completed" and st["active_capture_id"] is None and st["groups_done"] == 2
    v = {(x["ap_mac"]): x for x in rows}
    assert v[A]["total"] == 1 and v[C]["total"] == 1 and v[B]["total"] == 1
    assert [h["ap_mac"] for h in v[A]["heard_by"]] == [B]
    assert [h["ap_mac"] for h in v[B]["heard_by"]] == [A]
    files = list(tmp_path.rglob("*.pcapng"))
    assert len(files) == 2 and all(SITE in str(f) and rid in str(f) for f in files)


def test_exception_during_wait_still_deletes(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path)

    def boom(_s):
        raise KeyboardInterrupt  # 想定外の割り込みでも DELETE する
    r.cancel_event.wait = boom
    with pytest.raises(KeyboardInterrupt):
        r.capture_group(r.states[0])
    assert api.count("DELETE") == 1 and api.running is None
    assert run_row(pcap_db, rid)["active_capture_id"] is None


def test_unexpected_exception_marks_failed_and_deletes(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path)

    def boom(_s):
        raise RuntimeError("x")
    r.cancel_event.wait = boom
    r.run()
    assert api.count("DELETE") == 1 and api.running is None
    assert run_row(pcap_db, rid)["status"] == "failed"


def test_busy_on_post_does_not_delete(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path)
    api.start_script = [Resp(400, {"detail": "Recording already in progress"})]
    r.run()
    assert api.count("DELETE") == 0
    st = run_row(pcap_db, rid)
    assert st["status"] == "failed" and st["abort_reason"] == ABORT_BUSY
    assert set(s for s, _e in group_rows(pcap_db, rid).values()) == {"not_measured"}


def test_someone_elses_capture_running_is_not_touched(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path)
    api.running = {"id": "99999999-0000-4000-8000-000000000000", "aps": [], "timestamp": 1}
    r.run()
    assert api.count("POST") == 0 and api.count("DELETE") == 0 and api.running is not None
    assert run_row(pcap_db, rid)["abort_reason"] == ABORT_BUSY


def test_forbidden(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path)
    api.status_script = [Resp(403, {"detail": "forbidden"})]
    r.run()
    assert api.count("POST") == 0 and api.count("DELETE") == 0
    assert run_row(pcap_db, rid)["abort_reason"] == ABORT_FORBIDDEN
    api2, _g, rid2, r2 = setup(pcap_db, tmp_path)
    api2.start_script = [Resp(403, {"detail": "forbidden"})]
    r2.run()
    assert api2.count("DELETE") == 0 and run_row(pcap_db, rid2)["abort_reason"] == ABORT_FORBIDDEN


def test_network_error_on_post_stops_only_if_ours(pcap_db, tmp_path):
    # 通信エラーで結果が分からないが、実際には起動していた（aps と時刻が一致）→ 止める
    api, groups, rid, r = setup(pcap_db, tmp_path)
    resp = Resp(-1, None, "ReadTimeout")
    resp._side_effect_running = {"id": "x", "aps": groups[0].ap_macs, "timestamp": time.time()}
    api.start_script = [resp]
    r.run()
    assert api.count("DELETE") == 1 and api.running is None
    # 別の人のキャプチャ（aps が違う）なら止めない
    api2, _g, rid2, r2 = setup(pcap_db, tmp_path)
    resp2 = Resp(-1, None, "ReadTimeout")
    resp2._side_effect_running = {"id": "y", "aps": ["020000000fff"], "timestamp": time.time()}
    api2.start_script = [resp2]
    r2.run()
    assert api2.count("DELETE") == 0 and api2.running is not None


def test_invalid_aps_marks_missing_ap_not_measured(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path)
    api.invalid = {"offline": 1}
    api.drop_from_listing = {C}
    rows = {x["ap_mac"]: x for x in r.run()}
    assert rows[C]["verdict"] == "not_measured"
    assert rows[A]["verdict"] == "ok"


def test_url_timeout_marks_group_not_measured(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path, url_wait=3)
    api.list_visible = False
    rows = {x["ap_mac"]: x for x in r.run()}
    assert {x["verdict"] for x in rows.values()} == {"not_measured"}
    assert all(s == "not_measured" and "did not appear" in e for s, e in group_rows(pcap_db, rid).values())
    assert api.count("DELETE") == 2  # キャプチャ自体は止めている


def test_download_failure_marks_group_not_measured(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path)
    api.download_fail = True
    rows = r.run()
    assert {x["verdict"] for x in rows} == {"not_measured"}
    assert run_row(pcap_db, rid)["status"] == "completed"


def test_channel_change_marks_unknown(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path)
    api.ap_stats_body = [ap_stat(A, "A", 40, "020000a00010"), STATS[1], STATS[2]]
    rows = {x["ap_mac"]: x for x in r.run()}
    assert rows[A]["verdict"] == "unknown" and rows[C]["verdict"] == "ok"


def test_cancel_during_capture_deletes_and_skips_rest(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path, seconds=30)
    t = threading.Thread(target=r.run)
    t.start()
    for _ in range(1000):
        if api.running:
            break
        time.sleep(0.01)
    r.cancel()
    t.join(15)
    assert not t.is_alive()
    assert api.count("POST") == 1 and api.count("DELETE") == 1 and api.running is None
    assert run_row(pcap_db, rid)["status"] == "cancelled"
    gs = group_rows(pcap_db, rid)
    # 打ち切ったグループは計測窓が短いので集計しない（聞き手にもしない）
    assert gs[0][0] == "skipped" and "cut short" in gs[0][1] and gs[1][0] == "skipped"
    assert api.count("LIST") == 0


def test_pipeline_fetches_previous_group_during_next_capture(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path)
    second_started = threading.Event()
    api.start_hook = lambda aps: second_started.set() if aps == [B] else None
    # グループ 0 の一覧取得は、グループ 1 の POST が来るまで待つ（直列実行なら 10 秒で失敗）
    seen = {"ok": None}

    def hook():
        if seen["ok"] is None:
            seen["ok"] = second_started.wait(10)
    api.list_hook = hook
    r.run()
    assert seen["ok"] is True
    assert run_row(pcap_db, rid)["status"] == "completed"


def test_cleanup_interrupted_stops_only_own_capture(pcap_db, tmp_path):
    own = "22222222-0000-4000-8000-000000000001"
    rid = new_run(pcap_db, [], status="running")
    store.update_run(rid, active_capture_id=own)
    api = FakeApi(STATS)
    api.running = {"id": own, "aps": [], "timestamp": 1}
    assert cleanup_interrupted(lambda _cid: api) == 1
    assert api.count("DELETE") == 1 and api.running is None
    assert run_row(pcap_db, rid)["status"] == "interrupted"

    rid2 = new_run(pcap_db, [], status="running")
    store.update_run(rid2, active_capture_id=own)
    api2 = FakeApi(STATS)
    api2.running = {"id": "33333333-0000-4000-8000-000000000009", "aps": [], "timestamp": 1}
    assert cleanup_interrupted(lambda _cid: api2) == 0
    assert api2.count("DELETE") == 0 and api2.running is not None
    assert run_row(pcap_db, rid2)["status"] == "interrupted"


def test_stop_does_not_delete_someone_elses_capture(pcap_db, tmp_path):
    """自分のキャプチャが先に終わり、別の人が起動していたら DELETE しない。"""
    api, _g, rid, r = setup(pcap_db, tmp_path, seconds=3)
    orig_start = api.capture_start

    def start_then_replaced(site_id, body):
        resp = orig_start(site_id, body)
        api.running = {"id": "other-person-capture", "aps": ["020000ffffff"], "timestamp": time.time()}
        return resp
    api.capture_start = start_then_replaced
    r.run()
    assert api.count("DELETE") == 0
    assert api.running and api.running["id"] == "other-person-capture"
    assert run_row(pcap_db, rid)["active_capture_id"] is None


def test_stop_unconfirmed_keeps_capture_id(pcap_db, tmp_path):
    """停止を確かめられない（GET が 503）ときは DELETE を送らず、id を残して起動時の cleanup に任せる。"""
    from pcap.mist_api import Resp
    api, _g, rid, r = setup(pcap_db, tmp_path, seconds=3)
    orig_status = api.capture_status
    n = {"get": 0}

    def flaky_status(site_id):
        n["get"] += 1
        return orig_status(site_id) if n["get"] == 1 else Resp(503, None)
    api.capture_status = flaky_status
    r.run()
    assert api.count("DELETE") == 0
    assert run_row(pcap_db, rid)["active_capture_id"]


def test_empty_capture_file_is_not_measured(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path, api=FakeApi(STATS, lambda aps: []))
    rows = r.run()
    assert {x["verdict"] for x in rows} == {"not_measured"}


def test_cleanup_keeps_id_when_status_unavailable_and_retries_completed_run(pcap_db, tmp_path):
    from pcap.mist_api import Resp
    own = "22222222-0000-4000-8000-000000000002"
    rid = new_run(pcap_db, [], status="running")
    store.update_run(rid, active_capture_id=own)
    api = FakeApi(STATS)
    api.capture_status = lambda site_id: Resp(503, None)
    assert cleanup_interrupted(lambda _cid: api) == 0
    row = run_row(pcap_db, rid)
    assert row["status"] == "interrupted" and row["active_capture_id"] == own
    # 次回起動: 終了済みの run でも id が残っていれば確かめて止める
    api2 = FakeApi(STATS)
    api2.running = {"id": own, "aps": [], "timestamp": 1}
    assert cleanup_interrupted(lambda _cid: api2) == 1
    assert api2.running is None and run_row(pcap_db, rid)["active_capture_id"] is None


def test_uncertain_start_found_running_is_stopped_and_group_closed(pcap_db, tmp_path):
    """POST が 503 でも Mist 上で自分の AP 集合のキャプチャ（timestamp はミリ秒）が動いていれば止める。"""
    from pcap.mist_api import Resp
    api, groups, rid, r = setup(pcap_db, tmp_path)

    def start_503(site_id, body):
        api.calls.append(("POST", tuple(body["aps"]), body.get("duration")))
        api.running = {"id": "22222222-0000-4000-8000-00000000abcd", "aps": list(body["aps"]),
                       "timestamp": time.time() * 1000}
        return Resp(503, None)
    api.capture_start = start_503
    r.run()
    assert api.count("DELETE") == 1 and api.running is None
    row = run_row(pcap_db, rid)
    assert row["status"] == "failed" and row["active_capture_id"] is None
    assert {s for s, _e in group_rows(pcap_db, rid).values()} == {"not_measured"}


def test_cancel_after_captures_keeps_results_with_reason(pcap_db, tmp_path):
    """最後のグループの取得・解析中に届いたキャンセルは、結果を残しつつ理由を記録する。"""
    from pcap.runner import CANCEL_AFTER_CAPTURE
    api, _g, rid, r = setup(pcap_db, tmp_path)

    def on_list():
        # すべてのグループを起動して止め終わった後（取得待ち）にだけキャンセルする
        if api.count("POST") == len(r.states) and api.count("DELETE") == len(r.states):
            r.cancel()
    api.list_hook = on_list
    rows = r.run()
    row = run_row(pcap_db, rid)
    assert row["status"] == "completed" and row["abort_reason"] == CANCEL_AFTER_CAPTURE
    assert rows and api.running is None


# ---------------------------------------------------------------------------
# 49番: ダウンロードの一時的なエラーのやり直し（単発キャプチャ画面の runner も同じ）
# ---------------------------------------------------------------------------

import logging  # noqa: E402

from pcap.mist_api import DownloadError  # noqa: E402

DELAYS = (0.0, 0.0, 0.0, 0.0)


def test_download_transient_errors_are_retried_with_url_refetch(pcap_db, tmp_path, caplog):
    api, _g, rid, r = setup(pcap_db, tmp_path, download_retry_delays=DELAYS)
    api.download_errors = [DownloadError("download failed: ConnectError", True),   # S3 への接続・DNS
                           DownloadError("download failed: HTTP 503", True),
                           DownloadError("download failed: ReadTimeout", True)]
    hooks = []
    r.on_retry = lambda what, attempt, reason: hooks.append((what, attempt))
    with caplog.at_level(logging.WARNING):
        rows = r.run()
    assert {x["verdict"] for x in rows} != {"not_measured"}
    first_group_downloads = api.count("DOWNLOAD")
    assert first_group_downloads == 2 + 3  # 2 グループ + やり直し 3 回
    assert api.count("LIST") >= 2 + 3  # やり直しのたびに pcap_url を取り直す
    assert hooks == [("download", 1), ("download", 2), ("download", 3)]
    assert "retry download 1/4" in caplog.text
    assert "FAKEJWT" not in caplog.text and "jwt=" not in caplog.text


def test_download_gives_up_after_4_retries_and_marks_transient(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path, download_retry_delays=DELAYS)
    api.download_error_fn = lambda: DownloadError("download failed: ConnectError", True)
    rows = r.run()
    assert {x["verdict"] for x in rows} == {"not_measured"}
    assert api.count("DOWNLOAD") == 5 * len(r.states)  # 1 + やり直し 4 回
    assert all(st.error_transient for st in r.states)
    assert run_row(pcap_db, rid)["status"] == "completed" and api.running is None


@pytest.mark.parametrize("msg", ["download failed: HTTP 400", "download failed: HTTP 401", "download failed: HTTP 403"])
def test_download_non_transient_errors_are_not_retried(pcap_db, tmp_path, msg):
    api, _g, rid, r = setup(pcap_db, tmp_path, download_retry_delays=DELAYS)
    api.download_error_fn = lambda: DownloadError(msg, transient=False)
    r.run()
    assert api.count("DOWNLOAD") == len(r.states)  # 1 回ずつ
    assert not any(st.error_transient for st in r.states)


def test_download_retry_stops_on_cancel(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path, download_retry_delays=(0.0, 0.0))
    api.download_error_fn = lambda: DownloadError("download failed: ConnectError", True)
    r.cancel_event.set()
    st = r.states[0]
    api.capture_start(SITE, {"aps": {A: {}}})
    st.capture_id = next(iter(api.listed))
    r.fetch_and_count(st)
    assert api.count("DOWNLOAD") == 1  # 取り直しの待ちで強制停止に気づき、続けない


def test_listing_network_error_is_transient_not_a_missing_file(pcap_db, tmp_path):
    api, _g, rid, r = setup(pcap_db, tmp_path, url_wait=2, download_retry_delays=DELAYS)
    api.list_pcaps = lambda site: Resp(-1, None, "ConnectError")
    r.run()
    assert all(st.error_transient for st in r.states if st.error)
