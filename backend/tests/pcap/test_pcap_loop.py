"""pcap.loop: 再起動ループ検証の状態遷移（Mist と時間をモック）。"""
from __future__ import annotations

import os
import time
from typing import Optional

import pytest

import _pcapsynth as S
from conftest import SITE, FakeApi, ap_stat, new_run
from pcap import loop as L
from pcap import store
from pcap.mist_api import Resp
from pcap.runner import CaptureRunner
from pcap.grouping import make_groups
from pcap.radios import radios_from_ap_stats

A, B = "020000000001", "020000000002"
RADIO = {A: ("020000a00010", 36, 5180), B: ("020000b00010", 100, 5500)}
OTHER = "020000ee0001"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class LoopFake(FakeApi):
    """AP の再起動と起動の経過（uptime・接続・5GHz のチャネル）を、偽の時計で再現する。"""

    def __init__(self, clock: Clock, silent=None, silent_alone=None):
        self.clock = clock
        #: 0 件にする AP（グループのキャプチャ）と、単独の再キャプチャでも 0 件にする AP
        self.silent = set(silent or ())
        self.silent_alone = set(silent_alone or ())
        super().__init__([], self._frames)
        self.boot_at = {A: clock.t - 50000, B: clock.t - 50000}
        self.down_until = {A: 0.0, B: 0.0}
        self.down_start = {A: 0.0, B: 0.0}
        self.channel_at = {A: 0.0, B: 0.0}
        self.never_up: set[str] = set()
        self.ignore_restarts: dict[str, int] = {}
        self.restart_script: list[Resp] = []
        self.boot_seconds = 60
        self.channel_delay = 30
        self.restarts: list[str] = []
        self.natural_end = False
        self.never_up_after_restart: set[str] = set()  # 再起動を受けたあと戻らない AP
        # ビーコン確認（scan）の再現
        self.models_resp = Resp(200, [{"model": "APX", "has_scanning_radio": True},
                                      {"model": "NOSCAN", "has_scanning_radio": False}])
        self.models: dict[str, str] = {}  # AP ごとの機種（既定 APX）
        self.beacon_dead: set[str] = set()  # スキャン無線にもビーコンが聞こえない AP
        self.scan_other_beacons = True  # 聞き手が他のビーコン（他社 AP）を拾う
        self.scan_channel_override: Optional[int] = None  # pcap_aps のチャネルを指定と違う値にする
        self.scan_bodies: list[dict] = []
        self.scan_cids: dict[str, dict] = {}

    def _frames(self, aps):
        out = []
        for m in aps:
            if m in self.silent and (len(aps) > 1 or m in self.silent_alone):
                continue
            rmac, _ch, freq = RADIO[m]
            out.append(S.frame(freq, *S.PROBE_RESP, OTHER, rmac[:11] + "1", direction="tx"))
        return out

    def _stat(self, m):
        t = self.clock.t
        rmac, ch, _f = RADIO[m]
        down = t < self.down_until[m] or m in self.never_up
        # Mist の統計は約 60 秒ごと。接続中は last_seen が（再起動しなくても）進み、落ちている間は止まる
        last_seen = int(self.down_start[m] if down else t // 60 * 60)
        return {"id": f"00000000-0000-0000-1000-{m}", "mac": m, "name": f"AP-{m[-1]}",
                "model": self.models.get(m, "APX"), "last_seen": last_seen,
                "status": "disconnected" if down else "connected",
                "uptime": max(0, int(t - self.boot_at[m])) if not down else None,
                "radio_stat": {"band_5": {"channel": ch if (not down and t >= self.channel_at[m]) else 0,
                                          "bandwidth": 20, "mac": rmac, "usage": "5"}}}

    def ap_stats(self, site_id):
        self.calls.append(("STATS",))
        return Resp(200, [self._stat(m) for m in (A, B)])

    def ap_stats_capture_token(self, site_id):
        self.calls.append(("STATS_CAP",))
        return Resp(200, [self._stat(m) for m in (A, B)])

    def restart_device(self, site_id, device_id):
        m = device_id.rsplit("-", 1)[1]
        self.calls.append(("RESTART", m))
        self.restarts.append(m)
        if m in self.never_up_after_restart:
            self.never_up.add(m)
        if self.restart_script:
            r = self.restart_script.pop(0)
            if r.code != 200:
                if getattr(r, "_applied", False):  # 応答は通信エラーだが、命令は届いて再起動した
                    self._apply_restart(m)
                return r
        if self.ignore_restarts.get(m, 0) > 0:
            self.ignore_restarts[m] -= 1
            return Resp(200, {})
        self._apply_restart(m)
        return Resp(200, {})

    def _apply_restart(self, m):
        t = self.clock.t
        self.down_start[m] = t
        self.down_until[m] = t + self.boot_seconds
        self.boot_at[m] = t + self.boot_seconds
        self.channel_at[m] = t + self.boot_seconds + self.channel_delay

    def device_models(self):
        self.calls.append(("MODELS",))
        return self.models_resp

    def capture_start(self, site_id, body):
        r = super().capture_start(site_id, body)
        if body.get("type") == "scan":
            self.scan_bodies.append(body)
            if r.code == 200:
                cid = r.body["id"]
                pa = {m: {"band": "5", "bandwidth": v.get("width"),
                          "channel": self.scan_channel_override or int(v["channel"]),
                          "tcpdump_expression": v.get("tcpdump_expression")}
                      for m, v in body["aps"].items()}
                r.body["pcap_aps"] = pa
                r.body["channel"] = "7"  # Mist はトップレベルを "7" で返すことがある（41番）
                self.listed[cid]["pcap_aps"] = pa
                self.scan_cids[cid] = body
                frames = self._scan_frames(body)
                if not frames:
                    # 0 件のキャプチャはファイルが出ず、一覧に num_packets=0 で載る
                    self.listed[cid].pop("pcap_url", None)
                    self.listed[cid]["num_packets"] = 0
        return r

    def _scan_frames(self, body):
        ch = int(body["channel"])
        target = next(m for m, (_r, c, _f) in RADIO.items() if c == ch)
        rmac, _c, freq = RADIO[target]
        out = []
        if target not in self.beacon_dead:
            out += [S.frame(freq, *S.BEACON, S.BCAST, rmac[:11] + "2") for _ in range(3)]
        if self.scan_other_beacons:
            out.append(S.frame(freq, *S.BEACON, S.BCAST, OTHER))
        return out

    def download(self, url, dest):
        cid = url.split("c=")[-1]
        if cid in self.scan_cids:
            self.calls.append(("DOWNLOAD",))
            data = S.pcapng(self._scan_frames(self.scan_cids[cid]))
            with open(dest, "wb") as f:
                f.write(data)
            return len(data)
        return super().download(url, dest)

    def capture_status(self, site_id):
        if self.natural_end and self.running and not self.status_script:
            self.running = None  # 全 AP が num_packets に達して Mist 側で終わった
        return super().capture_status(site_id)


def make_runner(pcap_db, tmp_path, api, clock, max_hours=24, max_cycles=None, on_wait=None, lid="a" * 32, **extra):
    from models import PcapLoop
    db = pcap_db()
    db.add(PcapLoop(id=lid, site_id=SITE, status="queued", max_hours=max_hours, max_cycles=max_cycles,
                    cycles_done=0, current_cycle=0, created_at=store.now_utc()))
    db.commit()
    db.close()
    holder = {}

    def wait(sec):
        if on_wait:
            on_wait(holder["r"], sec)
        clock.t += sec
        return holder["r"].cancel_event.is_set()

    r = L.LoopRunner(api, lid, SITE, max_hours, max_cycles, pcap_dir=str(tmp_path), wait=wait,
                     sleep=lambda s: None, clock=clock, url_wait_seconds=5, url_poll_seconds=1,
                     download_retry_delays=(0.0, 0.0, 0.0, 0.0), **extra)
    holder["r"] = r
    return r, lid


def loop_row(factory, lid):
    from models import PcapLoop
    db = factory()
    try:
        r = db.query(PcapLoop).filter(PcapLoop.id == lid).first()
        return {"status": r.status, "stop_code": r.stop_code, "detail": store.loads(r.stop_detail, {}),
                "cycles_done": r.cycles_done, "detected": store.loads(r.detected_json, []), "phase": r.phase}
    finally:
        db.close()


def cycles(factory, lid):
    from models import PcapLoopCycle
    db = factory()
    try:
        return [{"no": c.cycle_no, "status": c.status, "error": c.error, "files_kept": c.files_kept,
                 "counts": store.loads(c.counts_json, {}), "recaps": store.loads(c.recaptures_json, []),
                 "resent": store.loads(c.resent_ap_macs, []), "restart": c.restart_sent_at,
                 "resent_detail": store.loads(c.resent_detail, []), "retries": c.retries,
                 "redone": c.capture_redone,
                 "up": c.all_up_at, "cap_start": c.capture_started_at, "cap_end": c.capture_ended_at,
                 "run": c.pcap_run_id, "latest": c.latest_pass_kept}
                for c in db.query(PcapLoopCycle).filter(PcapLoopCycle.loop_id == lid)
                .order_by(PcapLoopCycle.cycle_no).all()]
    finally:
        db.close()


def run_dir_exists(tmp_path, run_id):
    return os.path.isdir(store.run_dir(SITE, run_id, str(tmp_path)))


# ---------------------------------------------------------------------------


def test_two_cycles_complete_and_keep_only_the_latest_passed_files(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=2)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed" and row["stop_code"] == "max_cycles" and row["cycles_done"] == 2
    assert row["detail"]["own_capture_running"] is False
    cs = cycles(pcap_db, lid)
    assert [c["status"] for c in cs] == ["passed", "passed"]
    for c in cs:
        assert c["restart"] and c["up"] and c["cap_start"] and c["cap_end"]
        assert c["up"] <= c["cap_start"]
        assert {m: v["count"] for m, v in c["counts"].items()} == {A: 1, B: 1}
        assert c["files_kept"] == 0
    # 最新の合格周回（52番）の pcapng だけ残す。前の合格周回の分は次の合格周回で消す
    assert not run_dir_exists(tmp_path, cs[0]["run"]) and run_dir_exists(tmp_path, cs[1]["run"])
    assert [c["latest"] for c in cs] == [0, 1]
    assert api.restarts == [A, B, A, B]
    assert api.running is None
    # キャプチャは num_packets=10・duration 60（Mist の最小）で起動する
    posts = [c for c in api.calls if c[0] == "POST"]
    assert len(posts) == 2


def test_capture_waits_settle_after_all_up(pcap_db, tmp_path):
    """全台が起動して 5GHz にチャネルが付いてから 120 秒待ってキャプチャする。"""
    clock = Clock()
    api = LoopFake(clock)
    seen = {}

    def on_wait(runner, sec):
        if runner.phase == L.PHASE_SETTLING:
            seen["settle"] = sec
            seen["up_at"] = clock.t
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1, on_wait=on_wait)
    r.run()
    assert seen["settle"] == L.SETTLE_SECONDS
    assert seen["up_at"] >= api.channel_at[A] and seen["up_at"] >= api.channel_at[B]


def test_detected_after_recapture_stops_and_keeps_files(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.beacon_dead = {B}
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=5)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "detected" and row["stop_code"] == "detected"
    assert [d["ap_mac"] for d in row["detected"]] == [B]
    assert row["detected"][0]["cycle"] == 1 and row["detected"][0]["channel"] == 100
    cs = cycles(pcap_db, lid)
    assert len(cs) == 1 and cs[0]["status"] == "detected" and cs[0]["files_kept"] == 1
    assert cs[0]["counts"][B]["recaptured"] is True and cs[0]["counts"][B]["recapture_count"] == 0
    assert cs[0]["counts"][A]["recaptured"] is False
    assert run_dir_exists(tmp_path, cs[0]["run"]) and run_dir_exists(tmp_path, cs[0]["recaps"][0]["run_id"])
    # 再キャプチャは B だけ。そのあと A のスキャン無線でビーコン確認
    posts = [c for c in api.calls if c[0] == "POST"]
    assert posts[-2][1] == (B,) and posts[-1][1] == (A,)
    bc = cs[0]["counts"][B]["beacon"]
    assert bc["result"] == "not_heard" and bc["target_beacons"] == 0 and bc["other_beacons"] == 1
    assert run_dir_exists(tmp_path, bc["run_id"])
    assert row["detected"][0]["listeners"] == 1
    assert api.running is None


def test_recapture_recovers_and_continues(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B})  # グループでは 0 件、単独なら件数が出る
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=2)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed" and row["cycles_done"] == 2
    cs = cycles(pcap_db, lid)
    assert all(c["status"] == "passed" for c in cs)
    assert cs[0]["counts"][B]["count"] == 0 and cs[0]["counts"][B]["recapture_count"] == 1
    assert not run_dir_exists(tmp_path, cs[0]["recaps"][0]["run_id"])


def test_ap_that_never_comes_back_stops_after_15_minutes(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.never_up_after_restart = {B}
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=3)
    t0 = clock.t
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "failed" and row["stop_code"] == "boot_timeout"
    assert row["detail"]["aps"] == [{"ap_mac": B, "ap_name": "AP-2", "reason": "not_connected", "resent": False}]
    assert clock.t - t0 >= L.BOOT_TIMEOUT_SECONDS
    assert api.count("POST") == 0  # キャプチャしない
    assert api.restarts == [A, B]  # 切断中の AP には再送しない


def test_restart_not_applied_is_resent_once(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.ignore_restarts = {A: 1}  # 1 回目の restart が効かない
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    assert loop_row(pcap_db, lid)["status"] == "completed"
    assert api.restarts == [A, B, A]
    assert cycles(pcap_db, lid)[0]["resent"] == [A]


def test_restart_never_applied_stops_after_one_resend(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.ignore_restarts = {A: 99}
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["stop_code"] == "boot_timeout"
    assert row["detail"]["aps"] == [{"ap_mac": A, "ap_name": "AP-1", "reason": "not_rebooted", "resent": True}]
    assert api.restarts.count(A) == 2


def test_restart_403_stops_immediately_without_capture(pcap_db, tmp_path):
    """標準のトークンが読み取り専用（Observer）なら restart が 403。1 台目で止め、キャプチャしない。"""
    clock = Clock()
    api = LoopFake(clock)
    api.restart_script = [Resp(403, {"detail": "forbidden"})]
    r, lid = make_runner(pcap_db, tmp_path, api, clock)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "failed" and row["stop_code"] == "restart_forbidden"
    assert api.restarts == [A]
    assert api.count("POST") == 0


def test_someone_elses_capture_blocks_before_restart(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.running = {"id": "99999999-0000-4000-8000-000000000000", "aps": [], "timestamp": 1}
    r, lid = make_runner(pcap_db, tmp_path, api, clock)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["stop_code"] == "capture_busy"
    assert api.restarts == [] and api.count("DELETE") == 0 and api.running is not None


def test_capture_forbidden_on_precheck(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.status_script = [Resp(403, {"detail": "forbidden"})]
    r, lid = make_runner(pcap_db, tmp_path, api, clock)
    r.run()
    assert loop_row(pcap_db, lid)["stop_code"] == "capture_forbidden"
    assert api.restarts == []


def test_time_limit_ends_normally(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_hours=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed" and row["stop_code"] == "time_limit"
    assert row["cycles_done"] >= 2


@pytest.mark.parametrize("phase", [L.PHASE_BOOTING, L.PHASE_SETTLING, L.PHASE_CAPTURING, L.PHASE_RECAPTURING])
def test_force_stop_in_each_phase(pcap_db, tmp_path, phase):
    clock = Clock()
    api = LoopFake(clock, silent={B})

    def on_wait(runner, sec):
        if runner.phase == phase:
            runner.cancel()
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=3, on_wait=on_wait)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "cancelled" and row["stop_code"] == "cancelled"
    assert row["detail"]["phase"] == phase
    assert row["detail"]["own_capture_running"] is False
    assert api.running is None  # 自分のキャプチャは止めた
    assert cycles(pcap_db, lid)[0]["status"] == "cancelled"
    if phase in (L.PHASE_CAPTURING, L.PHASE_RECAPTURING):
        assert api.count("DELETE") >= 1
    assert api.restarts == [A, B]


def test_force_stop_while_sending_restarts(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    r, lid = make_runner(pcap_db, tmp_path, api, clock)
    orig = api.restart_device

    def restart(site, dev):
        res = orig(site, dev)
        r.cancel()
        return res
    api.restart_device = restart
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["stop_code"] == "cancelled" and row["detail"]["phase"] == L.PHASE_RESTARTING
    assert api.restarts == [A]


def test_app_restart_marks_running_loop_interrupted(pcap_db, tmp_path):
    from models import PcapLoop, PcapLoopCycle
    db = pcap_db()
    db.add(PcapLoop(id="b" * 32, site_id=SITE, status="running", phase="booting", max_hours=24, cycles_done=1))
    db.add(PcapLoop(id="c" * 32, site_id=SITE, status="running", phase="settling", max_hours=24))
    db.add(PcapLoopCycle(loop_id="b" * 32, cycle_no=2, status="running"))
    db.commit()
    db.close()
    assert L.cleanup_interrupted_loops(exclude={"c" * 32}) == 1
    row = loop_row(pcap_db, "b" * 32)
    assert row["status"] == "interrupted" and row["stop_code"] == "interrupted" and row["phase"] is None
    assert row["detail"]["phase"] == "booting"
    assert cycles(pcap_db, "b" * 32)[0]["status"] == "interrupted"
    assert loop_row(pcap_db, "c" * 32)["status"] == "running"


def test_natural_end_moves_on_without_waiting(pcap_db, tmp_path):
    """全 AP が 10 件に達して Mist 側で終わったら、上限（10 秒）を待たずに次へ進む。"""
    clock = Clock()
    api = LoopFake(clock)
    api.natural_end = True
    waits = []

    def on_wait(runner, sec):
        if runner.phase == L.PHASE_CAPTURING:
            waits.append(sec)
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1, on_wait=on_wait)
    r.run()
    assert loop_row(pcap_db, lid)["status"] == "completed"
    assert sum(waits) < L.CAPTURE_MAX_SECONDS
    assert api.count("DELETE") == 0  # 止まっていたので DELETE は送らない


def test_delete_400_after_natural_end_counts_as_stopped(pcap_db, tmp_path):
    """GET で動いていると見えた直後に自然終了し、DELETE が 400（No pcap currently running）でも停止済み。"""
    stats = [ap_stat(A, "A", 36, RADIO[A][0])]
    api = FakeApi(stats, lambda aps: [S.frame(5180, *S.PROBE_RESP, OTHER, "020000a00011", direction="tx")])
    groups = make_groups(radios_from_ap_stats(stats))
    rid = new_run(pcap_db, groups)

    def stop(site_id):
        api.calls.append(("DELETE",))
        api.running = None
        return Resp(400, {"detail": "No pcap currently running"})
    api.capture_stop = stop
    clock = Clock()

    def wait(sec):
        clock.t += sec
        return False
    r = CaptureRunner(api, rid, SITE, groups, seconds=10, pcap_dir=str(tmp_path), sleep=lambda s: None,
                      url_wait_seconds=5, url_poll_seconds=1, num_packets=10, early_end_poll_seconds=2,
                      wait=wait, clock=clock)
    r.run()
    from models import PcapRun
    db = pcap_db()
    row = db.query(PcapRun).filter(PcapRun.id == rid).first()
    assert row.status == "completed" and row.active_capture_id is None
    db.close()
    assert api.count("DELETE") == 1
    post = [c for c in api.calls if c[0] == "POST"][0]
    assert post[2] == 60


def test_capture_body_uses_num_packets():
    from pcap.runner import capture_body
    g = make_groups(radios_from_ap_stats([{"mac": A, "name": "A", "radio_stat": {
        "band_5": {"channel": 36, "bandwidth": 20, "mac": RADIO[A][0]}}}]))[0]
    assert capture_body(g, 10)["num_packets"] == 10
    assert capture_body(g)["num_packets"] == 0


def test_boot_state_fields():
    a = {"status": "connected", "uptime": 30, "radio_stat": {"band_5": {"channel": 100}}}
    assert L.ap_boot_state(a, 20, 5000) == {"connected": True, "rebooted": True, "channel": True}
    assert L.ap_boot_state({**a, "uptime": 5000}, 20, 4990)["rebooted"] is False
    assert L.ap_boot_state({**a, "radio_stat": {"band_5": {"channel": 0}}}, 20, 5000)["channel"] is False
    assert L.ap_boot_state({**a, "status": "disconnected"}, 20, 5000)["connected"] is False
    # 直前の周回で再起動したばかりの AP: 再起動前の uptime より小さくなければ再起動済みにしない
    assert L.ap_boot_state({**a, "uptime": 70}, 20, 60)["rebooted"] is False


def test_rotate_keeps_running_loop_captures(pcap_db, tmp_path):
    from datetime import timedelta
    from models import PcapLoop, PcapRun
    old = store.now_utc() - timedelta(days=30)
    db = pcap_db()
    db.add(PcapLoop(id="d" * 32, site_id=SITE, status="running", max_hours=24, created_at=old))
    db.add(PcapRun(id="e" * 32, site_id=SITE, status="completed", seconds=10, loop_id="d" * 32, created_at=old))
    db.add(PcapLoop(id="f" * 32, site_id=SITE, status="completed", max_hours=24, created_at=old))
    db.add(PcapRun(id="1" * 32, site_id=SITE, status="completed", seconds=10, loop_id="f" * 32, created_at=old))
    db.commit()
    db.close()
    store.rotate(base=str(tmp_path))
    db = pcap_db()
    try:
        assert db.query(PcapRun).filter(PcapRun.id == "e" * 32).first() is not None
        assert db.query(PcapRun).filter(PcapRun.id == "1" * 32).first() is None
        assert db.query(PcapLoop).filter(PcapLoop.id == "f" * 32).first() is None
        assert db.query(PcapLoop).filter(PcapLoop.id == "d" * 32).first() is not None
    finally:
        db.close()


def test_api_estimate_is_within_limit():
    est = L.estimate_api_calls_per_hour(n_aps=4, n_groups=1, cycle_seconds=400, zero_aps_per_cycle=1)
    assert est["per_hour"] < 5000
    big = L.estimate_api_calls_per_hour(n_aps=250, n_groups=20, cycle_seconds=1200, zero_aps_per_cycle=2)
    assert big["per_hour"] < 5000


def test_estimate_includes_beacon_checks():
    """ビーコン確認は、取り直しても 0 件だった AP 1 台につき 1 回（既定は取り直した AP の数）。"""
    no_bc = L.estimate_api_calls_per_hour(n_aps=4, n_groups=1, cycle_seconds=480, zero_aps_per_cycle=1,
                                          beacon_checks_per_cycle=0)
    with_bc = L.estimate_api_calls_per_hour(n_aps=4, n_groups=1, cycle_seconds=480, zero_aps_per_cycle=1)
    assert with_bc["per_cycle"] - no_bc["per_cycle"] == L.PER_BEACON_CHECK_CALLS
    big = L.estimate_api_calls_per_hour(n_aps=250, n_groups=20, cycle_seconds=1200, zero_aps_per_cycle=2)
    assert big["per_hour"] < 5000


# ---------------------------------------------------------------------------
# ビーコン確認（48番）


def test_beacon_heard_marks_quiet_and_continues(pcap_db, tmp_path):
    """取り直しても 0 件だが、A のスキャン無線に B のビーコンが聞こえる → 静か。止めずに次の周回へ。"""
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=2)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed" and row["stop_code"] == "max_cycles" and row["cycles_done"] == 2
    assert row["detected"] == []
    cs = cycles(pcap_db, lid)
    assert [c["status"] for c in cs] == ["passed", "passed"]
    for c in cs:
        bc = c["counts"][B]["beacon"]
        assert bc["result"] == "heard" and bc["reason"] is None and bc["target_beacons"] == 3
        assert bc["listeners"] == [{"ap_mac": A, "ap_name": "AP-1"}] and bc["control"] is None
        assert bc["channel"] == 100 and bc["bandwidth"] == 20
        assert "beacon" not in c["counts"][A]
    # 合格した周回のファイルは、最新の 1 周回だけ残す
    assert not run_dir_exists(tmp_path, cs[0]["counts"][B]["beacon"]["run_id"])
    assert run_dir_exists(tmp_path, cs[1]["counts"][B]["beacon"]["run_id"])
    # 機種の一覧はループで 1 回だけ取る
    assert api.count("MODELS") == 1
    assert api.running is None


def test_beacon_scan_request_sets_channel_band_and_filter_per_ap(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    assert len(api.scan_bodies) == 1
    body = api.scan_bodies[0]
    assert body["type"] == "scan" and body["band"] == "5" and body["duration"] == 60
    assert body["channel"] == 100 and body["bandwidth"] == 20 and body["format"] == "pcap"
    assert body["num_packets"] == 200
    # 対象（B）は聞き手に入れない。チャネル・帯域・フィルタは AP ごとに明示する
    assert body["aps"] == {A: {"band": "5", "channel": "100", "width": "20",
                               "tcpdump_expression": "type mgt subtype beacon"}}
    # 自分のキャプチャを止めて停止を確かめた（DELETE → GET が空）
    assert api.running is None
    from models import PcapRun
    db = pcap_db()
    try:
        assert all(x.active_capture_id is None for x in db.query(PcapRun).all())
        bc_runs = [x for x in db.query(PcapRun).all() if store.loads(x.criteria_json, {}).get("kind") == "beacon_check"]
        assert len(bc_runs) == 1 and bc_runs[0].loop_id == lid and bc_runs[0].status == "completed"
    finally:
        db.close()


def test_beacon_no_listener_is_unverifiable_and_continues(pcap_db, tmp_path):
    """スキャン無線の無い機種しか残らない → 確認不可。止めない。"""
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.beacon_dead = {B}
    api.models = {A: "NOSCAN"}
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed" and row["detected"] == []
    bc = cycles(pcap_db, lid)[0]["counts"][B]["beacon"]
    assert bc["result"] == "unverifiable" and bc["reason"] == "no_listeners" and bc["run_id"] is None
    assert api.scan_bodies == []


def test_beacon_models_unavailable_is_unverifiable_and_retried(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.beacon_dead = {B}
    api.models_resp = Resp(500, None)
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=2)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed"
    for c in cycles(pcap_db, lid):
        assert c["counts"][B]["beacon"]["reason"] == "models_unavailable"
    assert api.count("MODELS") == 2  # 取れなければ次の周回で取り直す


def test_beacon_channel_not_applied_is_unverifiable(pcap_db, tmp_path):
    """pcap_aps のチャネルが指定と違う（"7" 問題の再発）→ 聞こえなくても検出にしない。"""
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.beacon_dead = {B}
    api.scan_channel_override = 7
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed" and row["detected"] == []
    bc = cycles(pcap_db, lid)[0]["counts"][B]["beacon"]
    assert bc["result"] == "unverifiable" and bc["reason"] == "channel_not_applied"


def test_beacon_heard_wins_even_if_channel_differs(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.scan_channel_override = 7
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    assert cycles(pcap_db, lid)[0]["counts"][B]["beacon"]["result"] == "heard"


def test_beacon_nothing_received_is_unverifiable(pcap_db, tmp_path):
    """聞き手が何も受信しない（対象も他も 0 件。ファイルが出ない）→ 聞き手の故障と区別できないので確認不可。"""
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.beacon_dead = {B}
    api.scan_other_beacons = False
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed" and row["detected"] == []
    c = cycles(pcap_db, lid)[0]
    bc = c["counts"][B]["beacon"]
    assert bc["result"] == "unverifiable" and bc["reason"] == "nothing_received"
    assert bc["target_beacons"] == 0 and bc["other_beacons"] == 0
    # 確認不可のあった周回は、合格でも pcapng を残す
    assert c["status"] == "passed" and c["files_kept"] == 1 and run_dir_exists(tmp_path, c["run"])


def test_detection_kept_when_later_beacon_check_stops(pcap_db, tmp_path):
    """A を検出したあと、B のビーコン確認が他の人のキャプチャで止まっても、A の検出を捨てない。"""
    clock = Clock()
    api = LoopFake(clock, silent={A, B}, silent_alone={A, B})
    api.beacon_dead = {A}
    orig = api.capture_start
    other = {"id": "99999999-0000-4000-8000-000000000009", "aps": [OTHER], "timestamp": 1.0}

    def capture_start(site_id, body):
        if body.get("type") == "scan" and len(api.scan_bodies) == 1:
            api.running = dict(other)  # 2 回目のビーコン確認（B）の直前に他の人が起動した
        return orig(site_id, body)
    api.capture_start = capture_start
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=2)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "detected" and row["stop_code"] == "detected"
    assert [d["ap_mac"] for d in row["detected"]] == [A]
    assert row["detail"]["interrupted_by"] == "capture_busy"
    assert api.running == other
    assert cycles(pcap_db, lid)[0]["status"] == "detected"


def test_beacon_run_marked_failed_on_unexpected_error(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    orig = api.list_pcaps

    def list_pcaps(site_id):
        if api.scan_cids:
            raise ValueError("boom")
        return orig(site_id)
    api.list_pcaps = list_pcaps
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    assert loop_row(pcap_db, lid)["stop_code"] == "unexpected"
    from models import PcapRun
    db = pcap_db()
    try:
        bc = [x for x in db.query(PcapRun).all() if store.loads(x.criteria_json, {}).get("kind") == "beacon_check"]
        assert len(bc) == 1 and bc[0].status == "failed"
    finally:
        db.close()
    assert api.running is None


def test_beacon_listener_rejected_is_unverifiable(pcap_db, tmp_path):
    """聞き手が Mist に受け付けられない（invalid_aps）→ 確認不可。"""
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.beacon_dead = {B}
    orig = api.capture_start

    def capture_start(site_id, body):
        if body.get("type") == "scan":
            api.invalid = {"offline": 1}
            api.drop_from_listing = {A}
        return orig(site_id, body)
    api.capture_start = capture_start
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    bc = cycles(pcap_db, lid)[0]["counts"][B]["beacon"]
    assert bc["result"] == "unverifiable" and bc["reason"] == "listeners_rejected"
    assert loop_row(pcap_db, lid)["status"] == "completed"


def test_beacon_download_failure_is_unverifiable(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.beacon_dead = {B}
    orig = api.download

    def download(url, dest):
        if url.split("c=")[-1] in api.scan_cids:
            raise RuntimeError("download failed: HTTP 500")
        return orig(url, dest)
    api.download = download
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    bc = cycles(pcap_db, lid)[0]["counts"][B]["beacon"]
    assert bc["result"] == "unverifiable" and bc["reason"] == "capture_failed"
    assert loop_row(pcap_db, lid)["status"] == "completed"


def test_beacon_check_busy_stops_without_stopping_others(pcap_db, tmp_path):
    """ビーコン確認の起動時に他の人のキャプチャが動いていたら、止めずにループを止める。"""
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    orig = api.capture_start
    other = {"id": "99999999-0000-4000-8000-000000000009", "aps": [OTHER], "timestamp": 1.0}

    def capture_start(site_id, body):
        if body.get("type") == "scan":
            api.running = dict(other)  # POST の直前に他の人が起動した
        return orig(site_id, body)
    api.capture_start = capture_start
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "failed" and row["stop_code"] == "capture_busy"
    assert row["detail"]["step"] == "beacon_check"
    assert api.running == other  # 他の人のキャプチャは止めていない


def test_cancel_during_beacon_check_stops_own_capture(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})

    def on_wait(runner, sec):
        if runner.phase == L.PHASE_BEACON_CHECK and api.running:
            runner.cancel()
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=3, on_wait=on_wait)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "cancelled" and row["detail"]["phase"] == L.PHASE_BEACON_CHECK
    assert row["detail"]["own_capture_running"] is False
    assert api.running is None
    assert cycles(pcap_db, lid)[0]["status"] == "cancelled"


def test_listing_with_zero_packets_and_no_url_counts_as_zero(pcap_db, tmp_path):
    """1 台だけの再キャプチャで 5GHz が止まっていると、一覧に num_packets=0 で載り URL が出ないことがある。"""
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.beacon_dead = {B}
    orig = api.list_pcaps

    def list_pcaps(site_id):
        r = orig(site_id)
        for e in r.body["results"]:
            if e["aps"] == [B]:
                e.pop("pcap_url", None)
                e["num_packets"] = 0
        return r
    api.list_pcaps = list_pcaps
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "detected" and [d["ap_mac"] for d in row["detected"]] == [B]


def test_listing_without_url_and_unknown_count_is_capture_failure(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.list_visible = False
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "failed" and row["stop_code"] == "capture_failed"
    assert api.running is None
    # 途中で止まった周回にも、キャプチャの run はひも付いている（取れた pcapng を画面から引けるように）
    cyc = cycles(pcap_db, lid)
    assert cyc[0]["run"] and cyc[0]["status"] == "failed"


@pytest.mark.parametrize("state", ["offline", "no_5ghz"])
def test_ap_not_ready_before_restart_stops_without_restarting(pcap_db, tmp_path, state):
    """オフラインや 5GHz が無効の AP があれば、全台を再起動して 15 分待つ前に止める（再起動しない）。"""
    clock = Clock()
    api = LoopFake(clock)
    if state == "offline":
        api.never_up = {B}
    else:
        api.channel_at[B] = clock.t + 10 ** 9  # チャネルが付かない
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=2)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "failed" and row["stop_code"] == "aps_not_ready"
    reason = "not_connected" if state == "offline" else "no_channel"
    assert row["detail"]["aps"] == [{"ap_mac": B, "ap_name": "AP-2", "reason": reason}]
    assert api.restarts == []
    assert api.count("POST") == 0
    assert api.calls.count(("STATS_CAP",)) == 2  # 1 回だけ取り直してから止める


def test_ap_briefly_without_channel_is_rechecked_and_cycle_runs(pcap_db, tmp_path):
    """DFS のチャネル変更などで一瞬チャネルが空でも、取り直しで揃えば再起動に進む。"""
    clock = Clock()
    api = LoopFake(clock)
    api.channel_at[B] = clock.t + 5  # 取り直し（20 秒後）には付いている
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed" and row["stop_code"] == "max_cycles"
    assert api.restarts == [A, B]


def test_ap_with_non_uuid_id_stops_before_any_restart(pcap_db, tmp_path):
    """id が UUID の形でない AP があれば、一部だけ再起動して止まらないよう、再起動の前に止める。"""
    clock = Clock()
    api = LoopFake(clock)
    orig = api._stat

    def stat(m):
        d = orig(m)
        if m == B:
            d["id"] = "../not-a-uuid"
        return d
    api._stat = stat
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["stop_code"] == "aps_not_ready"
    assert row["detail"]["aps"] == [{"ap_mac": B, "ap_name": "AP-2", "reason": "invalid_id"}]
    assert api.restarts == []


# ---------------------------------------------------------------------------
# API（/api/pcap/loops）
# ---------------------------------------------------------------------------

SETTINGS_KEY = "fake-settings-secret"


@pytest.fixture
def client(pcap_db, tmp_path, monkeypatch):
    import threading
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from models import Credentials
    from routers import pcap as api_mod
    import admin_auth as cred

    db = pcap_db()
    db.add(Credentials(name="Test", mist_api_token="READ-TOKEN-SECRET-999", mist_org_id="test-org-id",
                       mist_base_url="https://api.mist.com/api/v1", is_active=1))
    db.commit()
    db.close()
    monkeypatch.setattr(api_mod.store, "PCAP_DIR", str(tmp_path / "pcaps"))
    clock = Clock()
    fake = LoopFake(clock)
    gate = threading.Event()

    def wait(sec):
        # テストが gate を開けるまで、起動待ちで止めておく（実時間は使わない）
        runner = next(iter(api_mod._LOOPS.values()), None)
        if runner is not None and runner.phase == L.PHASE_BOOTING and not gate.is_set():
            gate.wait(5)
        clock.t += sec
        return runner.cancel_event.is_set() if runner is not None else False
    monkeypatch.setattr(api_mod, "loop_api_factory", lambda cid: fake)
    monkeypatch.setattr(api_mod, "api_factory", lambda cid: fake)
    monkeypatch.setattr(api_mod, "loop_runner_kwargs",
                        {"wait": wait, "sleep": lambda s: None, "clock": clock,
                         "url_wait_seconds": 5, "url_poll_seconds": 1, "pcap_dir": str(tmp_path / "pcaps")})
    monkeypatch.setattr(cred, "_settings_secret", SETTINGS_KEY)
    monkeypatch.setattr(cred, "_enabled", True)  # SETTINGS_SECRET_ENABLED=true
    app = FastAPI()
    app.include_router(api_mod.router)
    with TestClient(app, headers={"X-Settings-Key": SETTINGS_KEY}) as c:
        yield c, fake, gate, api_mod
    gate.set()
    for r in list(api_mod._LOOPS.values()):
        r.cancel()
    import time
    end = time.time() + 5
    while api_mod._LOOPS and time.time() < end:
        time.sleep(0.02)
    api_mod._LOOPS.clear()
    api_mod._RUNNERS.clear()
    api_mod._SITE_ACTIVE.clear()


def _wait_loop(c, lid, timeout=20):
    import time
    end = time.time() + timeout
    while time.time() < end:
        r = c.get(f"/api/pcap/loops/{lid}").json()
        if r["status"] not in ("queued", "running"):
            return r
        time.sleep(0.02)
    raise AssertionError("loop did not finish")


def _wait_phase(c, lid, phase, timeout=10):
    import time
    end = time.time() + timeout
    while time.time() < end:
        if c.get(f"/api/pcap/loops/{lid}").json()["phase"] == phase:
            return
        time.sleep(0.02)
    raise AssertionError(f"phase {phase} not reached")


def test_api_requires_confirm_and_admin_password(client):
    c, fake, gate, _m = client
    assert c.post("/api/pcap/loops", json={"site_id": SITE}).status_code == 400
    assert c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True},
                  headers={"X-Settings-Key": "wrong"}).status_code == 401
    assert c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True, "max_hours": 0}).status_code == 400
    assert c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True, "max_hours": 169}).status_code == 400
    assert c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True, "max_cycles": 0}).status_code == 400
    assert fake.restarts == []


def test_api_loop_runs_and_blocks_single_capture(client):
    c, fake, gate, m = client
    r = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True, "max_cycles": 1})
    assert r.status_code == 202
    lid = r.json()["loop_id"]
    _wait_phase(c, lid, L.PHASE_BOOTING)
    # ループ中は単発キャプチャを拒否し、理由を返す
    rr = c.post("/api/pcap/runs", json={"site_id": SITE})
    assert rr.status_code == 409 and rr.json()["detail"]["code"] == "loop_running"
    # 2 本目のループも拒否
    r2 = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True})
    assert r2.status_code == 409
    st = c.get("/api/pcap/loops/status").json()
    assert st["running"]["loop_id"] == lid and st["running"]["phase"] == L.PHASE_BOOTING
    gate.set()
    done = _wait_loop(c, lid)
    assert done["status"] == "completed" and done["stop_code"] == "max_cycles"
    assert len(done["cycles"]) == 1 and done["cycles"][0]["status"] == "passed"
    # 1 周だけ合格した。最新の合格周回の pcapng は残る（52番）
    assert done["cycles"][0]["latest_pass"] is True and len(done["cycles"][0]["files"]) == 1
    # AP ごとの件数は配列で返す（画面のマスクは辞書のキーを置き換えないため、MAC をキーにしない）
    assert [(x["ap_mac"], x["count"]) for x in done["cycles"][0]["counts"]] == [(A, 1), (B, 1)]
    # 周回のキャプチャは単発の一覧に出さない
    assert c.get("/api/pcap/runs").json()["items"] == []
    st = c.get("/api/pcap/loops/status").json()
    assert st["running"] is None and st["last"]["status"] == "completed"
    assert c.get("/api/pcap/loops").json()["items"][0]["loop_id"] == lid
    # 終わったらサイトの排他を外す（単発キャプチャを開始できる）
    assert SITE not in m._SITE_ACTIVE and not m._LOOPS


def test_api_force_stop_during_boot_wait(client):
    c, fake, gate, m = client
    lid = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True}).json()["loop_id"]
    _wait_phase(c, lid, L.PHASE_BOOTING)
    assert c.post(f"/api/pcap/loops/{lid}/cancel", headers={"X-Settings-Key": "wrong"}).status_code == 401
    rc = c.post(f"/api/pcap/loops/{lid}/cancel")
    assert rc.status_code == 200 and rc.json()["phase"] == L.PHASE_BOOTING
    gate.set()
    done = _wait_loop(c, lid)
    assert done["status"] == "cancelled" and done["stop_detail"]["phase"] == L.PHASE_BOOTING
    assert done["stop_detail"]["own_capture_running"] is False
    assert fake.count("POST") == 0
    assert c.delete(f"/api/pcap/loops/{lid}", headers={"X-Settings-Key": "wrong"}).status_code == 401
    assert c.delete(f"/api/pcap/loops/{lid}").json()["deleted"] is True
    assert c.get(f"/api/pcap/loops/{lid}").status_code == 404


def test_api_cannot_delete_running_loop(client):
    c, fake, gate, m = client
    lid = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True}).json()["loop_id"]
    _wait_phase(c, lid, L.PHASE_BOOTING)
    assert c.delete(f"/api/pcap/loops/{lid}").status_code == 409
    c.post(f"/api/pcap/loops/{lid}/cancel")
    gate.set()
    _wait_loop(c, lid)


def test_api_detected_loop_keeps_files_for_download(client):
    c, fake, gate, m = client
    gate.set()
    fake.silent, fake.silent_alone = {B}, {B}
    fake.beacon_dead = {B}
    lid = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True}).json()["loop_id"]
    done = _wait_loop(c, lid)
    assert done["status"] == "detected" and done["detected"][0]["ap_mac"] == B
    files = done["cycles"][0]["files"]
    assert len(files) == 3  # グループのキャプチャと、B の再キャプチャと、B のビーコン確認
    assert [f["kind"] for f in files] == ["capture", "capture", "beacon"]
    assert files[2]["ap_macs"] == [A]
    counts = {x["ap_mac"]: x for x in done["cycles"][0]["counts"]}
    assert counts[B]["beacon"]["result"] == "not_heard"
    assert counts[B]["beacon"]["listeners"] == [{"ap_mac": A, "ap_name": "AP-1"}]
    f = files[0]
    assert c.get(f"/api/pcap/runs/{f['run_id']}/files/{f['capture_id']}").status_code == 200
    # 周回のキャプチャは単独では削除できない（ループごと削除する）
    assert c.delete(f"/api/pcap/runs/{f['run_id']}").status_code == 409


def test_api_single_capture_running_blocks_loop(client):
    c, fake, gate, m = client
    m._SITE_ACTIVE[SITE] = "someone-run-id"
    r = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "run_running"
    assert fake.restarts == []


def test_api_loop_starting_on_another_site_blocks_second_start(client):
    """別サイトのループが開始の途中（_LOOPS に入る前）でも、2 本目は 409（並行した開始で 2 サイトが回らない）。"""
    c, fake, gate, m = client
    m._SITE_ACTIVE["99999999-0000-4000-8000-000000000001"] = m.LOOP_PREFIX + "pending"
    r = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "loop_running"
    assert fake.restarts == []
    assert SITE not in m._SITE_ACTIVE


def test_restart_device_refuses_non_uuid_device_id(monkeypatch):
    """Mist の応答の device id が UUID の形でなければ、URL に埋め込まずに送らない。"""
    from pcap.mist_api import MistCaptureApi
    sent = []
    api = MistCaptureApi.__new__(MistCaptureApi)
    monkeypatch.setattr(MistCaptureApi, "_call", lambda self, *a, **k: sent.append(a) or Resp(200, {}), raising=True)
    api._cap = "cap"
    for bad in ["../../orgs/x", "", "00000000-0000-0000-1000-aabbccddeeff/../x", "abc"]:
        assert api.restart_device(SITE, bad).code == 400
    assert sent == []
    assert api.restart_device(SITE, "00000000-0000-0000-1000-aabbccddeeff").code == 200
    assert sent == [("POST", f"/sites/{SITE}/devices/00000000-0000-0000-1000-aabbccddeeff/restart", "cap", {})]


def test_api_start_failure_releases_site_and_marks_loop_failed(client, monkeypatch):
    """スレッドを起動できないなど開始の途中で失敗しても、サイトのロックと実行中の登録が残らない。"""
    import threading
    from models import PcapLoop
    c, fake, gate, m = client

    orig_start = threading.Thread.start

    def boom(self):
        # ループのスレッドだけ起動に失敗させる（TestClient も内部でスレッドを使う）
        if self.name.startswith("radio-check-"):
            raise RuntimeError("cannot start thread")
        return orig_start(self)
    with monkeypatch.context() as mp:
        mp.setattr(threading.Thread, "start", boom)
        with pytest.raises(RuntimeError):
            c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True})
    assert SITE not in m._SITE_ACTIVE and not m._LOOPS
    db = m.store.session()
    try:
        rows = db.query(PcapLoop).all()
        assert [r.status for r in rows] == ["failed"]
    finally:
        db.close()
    assert fake.restarts == []


# ---------------------------------------------------------------------------
# 49番: 一時的な通信エラーのやり直し・再起動の再送の見直し
# ---------------------------------------------------------------------------

import logging  # noqa: E402

from pcap.mist_api import DownloadError  # noqa: E402


def _transient(n=1):
    return [DownloadError("download failed: ConnectError", transient=True) for _ in range(n)]


def test_evidence_unit_last_seen_heartbeat_is_not_evidence():
    ev = L.RebootEvidence(pre_uptime=5000, last_seen=1000)
    # 接続中の AP は、再起動しなくても last_seen が約 60 秒ごとに進む。進んだだけでは証拠にしない
    for i, ls in enumerate((1060, 1120, 1180, 1240)):
        ev.observe({"status": "connected", "uptime": 5000 + 60 * (i + 1), "last_seen": ls}, 60.0 * (i + 1))
    assert not ev.any
    # 統計が途切れた（連続した値が 150 秒以上離れた）
    ev.observe({"status": "connected", "uptime": 5400, "last_seen": 1240 + L.LAST_SEEN_GAP_SECONDS}, 300.0)
    assert ev.last_seen_gap and not ev.disconnect and not ev.uptime


def test_evidence_unit_disconnect_and_uptime():
    ev = L.RebootEvidence(pre_uptime=5000)
    ev.observe({"status": "disconnected"}, 20.0)
    assert ev.as_dict() == {"disconnect": True, "uptime": False, "last_seen_gap": False}
    ev2 = L.RebootEvidence(pre_uptime=5000)
    ev2.observe({"status": "connected", "uptime": 90}, 120.0)  # 送信からの経過より小さい
    assert ev2.uptime and not ev2.disconnect
    ev3 = L.RebootEvidence(pre_uptime=100)
    ev3.observe({"status": "connected", "uptime": 150}, 300.0)  # 経過より小さいが、再起動前より大きい = 再起動していない
    assert not ev3.any
    ev3.observe({}, 320.0)  # 統計に載っていない AP は何も判断しない
    assert not ev3.any
    ev3.observe({"uptime": 500}, 330.0)  # status が無い統計は切断とみなさない
    assert not ev3.disconnect


def test_resend_only_after_6_minutes_with_evidence_recorded(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.ignore_restarts = {A: 1}  # 1 回目の restart が効かない（切断もしない）
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    t0 = clock.t
    r.run()
    c = cycles(pcap_db, lid)[0]
    assert api.restarts == [A, B, A] and c["resent"] == [A]
    d = c["resent_detail"][0]
    assert d["ap_mac"] == A and L.RESEND_AFTER_SECONDS == 360
    assert 360 <= d["at_seconds"] < 360 + 2 * L.BOOT_POLL_SECONDS
    assert d["evidence"] == {"disconnect": False, "uptime": False, "last_seen_gap": False}
    assert d["post_unknown"] is False
    assert clock.t - t0 > 360


def test_no_resend_when_uptime_shows_reboot_even_if_never_seen_disconnected(pcap_db, tmp_path):
    """切断を観測できないほど速く戻った AP（uptime は小さい）に、再起動を再送しない。"""
    clock = Clock()
    api = LoopFake(clock)
    api.boot_seconds = 5  # 最初の確認（20 秒後）までに戻り、切断を観測できない
    api.channel_delay = 500  # 5GHz のチャネルが付くのが 6 分より遅い（起動待ちが 6 分を超える）
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    assert loop_row(pcap_db, lid)["status"] == "completed"
    assert api.restarts == [A, B]
    assert cycles(pcap_db, lid)[0]["resent"] == []


def test_no_resend_when_disconnect_was_observed(pcap_db, tmp_path):
    """切断を観測した AP は、戻りが遅くても（6 分を超えても）再送しない。"""
    clock = Clock()
    api = LoopFake(clock)
    api.boot_seconds = 420
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    assert loop_row(pcap_db, lid)["status"] == "completed"
    assert api.restarts == [A, B]


def test_restart_post_unknown_is_not_resent_immediately_and_not_at_all_if_it_took_effect(pcap_db, tmp_path):
    """POST の結果が不明（通信エラー）でも、すぐには再送しない。実際に再起動していれば再送しない。"""
    clock = Clock()
    api = LoopFake(clock)
    resp = Resp(-1, None, "ReadTimeout")
    resp._applied = True
    api.restart_script = [resp]
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    assert loop_row(pcap_db, lid)["status"] == "completed"
    assert api.restarts == [A, B]  # 結果不明の A にも再送していない
    assert cycles(pcap_db, lid)[0]["resent"] == []


def test_restart_post_unknown_and_not_applied_is_resent_after_6_minutes_with_reason(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.restart_script = [Resp(-1, None, "ConnectError")]  # 命令は届いていない
    seen = []

    def on_wait(runner, sec):
        seen.append((clock.t, len(api.restarts)))
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1, on_wait=on_wait)
    t0 = clock.t
    r.run()
    c = cycles(pcap_db, lid)[0]
    assert loop_row(pcap_db, lid)["status"] == "completed"
    assert api.restarts == [A, B, A]
    d = c["resent_detail"][0]
    assert d["ap_mac"] == A and d["post_unknown"] is True and d["at_seconds"] >= 360
    assert not any(d["evidence"].values())
    # 6 分より前には再送していない
    assert all(n == 2 for t, n in seen if t - t0 < 360)


def test_restart_400_stops_and_is_not_treated_as_unknown(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.restart_script = [Resp(400, {"detail": "bad"})]
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["stop_code"] == "restart_failed" and row["detail"]["http"] == 400
    assert api.restarts == [A]


def test_download_transient_errors_recover_within_cycle_and_refetch_url(pcap_db, tmp_path, caplog):
    clock = Clock()
    api = LoopFake(clock)
    api.download_errors = [DownloadError("download failed: ConnectError", True),
                           DownloadError("download failed: HTTP 503", True)]
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    with caplog.at_level(logging.WARNING):
        r.run()
    c = cycles(pcap_db, lid)[0]
    assert c["status"] == "passed" and c["redone"] == 0 and c["retries"] == 2
    assert api.count("POST") == 1  # キャプチャは打ち直していない
    assert api.count("DOWNLOAD") == 3
    assert api.count("LIST") >= 3  # やり直すたびに一覧から pcap_url を取り直す
    text = caplog.text
    assert "retry download 1/4" in text and "retry download 2/4" in text
    assert "FAKEJWT" not in text and "jwt=" not in text


def test_download_all_retries_fail_then_capture_is_redone_once_and_recovers(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.download_errors = _transient(5)  # 1 + やり直し 4 回 = 最初のキャプチャは取れない
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    c = cycles(pcap_db, lid)[0]
    row = loop_row(pcap_db, lid)
    assert c["status"] == "passed" and c["redone"] == 1 and c["retries"] == 4 + 1
    assert row["status"] == "completed" and row["cycles_done"] == 1
    assert api.count("POST") == 2 and api.count("DELETE") >= 2  # 打ち直しても、停止は毎回行う
    assert api.running is None
    assert {m: v["count"] for m, v in c["counts"].items()} == {A: 1, B: 1}


def test_unmeasured_cycle_continues_and_never_counts_as_detection(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={A}, silent_alone={A})  # A は 0 件のはずの AP
    api.download_error_fn = lambda: _transient()[0] if len(api.restarts) <= 2 else None  # 1 周目はずっと失敗
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    cs = cycles(pcap_db, lid)
    row = loop_row(pcap_db, lid)
    assert cs[0]["status"] == "unmeasured" and cs[0]["error"] == "comm_error" and cs[0]["redone"] == 1
    assert cs[0]["files_kept"] == 0 and not run_dir_exists(tmp_path, cs[0]["run"])
    assert row["detected"] == [] and row["cycles_done"] <= 1
    assert row["stop_code"] != "comm_errors" and api.running is None


def test_unmeasured_recapture_keeps_the_zero_count_evidence(pcap_db, tmp_path):
    """本キャプチャで 0 件の AP があり、再キャプチャが通信エラーで未計測になっても、0 件の記録とファイルは残す。"""
    clock = Clock()
    api = LoopFake(clock, silent={A}, silent_alone={A})
    # 本キャプチャのダウンロードは通り、再キャプチャ（2 回目の POST 以降）のダウンロードだけが失敗する
    api.download_error_fn = lambda: _transient()[0] if api.count("POST") >= 2 else None
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1, max_unmeasured=1)
    r.run()
    c = cycles(pcap_db, lid)[0]
    row = loop_row(pcap_db, lid)
    assert c["status"] == "unmeasured" and c["counts"][A]["count"] == 0 and c["counts"][A]["recaptured"] is False
    assert c["files_kept"] == 1 and run_dir_exists(tmp_path, c["run"])
    assert row["detected"] == [] and row["stop_code"] == "comm_errors" and api.running is None


def test_three_unmeasured_cycles_in_a_row_stop_the_loop(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.download_error_fn = lambda: _transient()[0]
    r, lid = make_runner(pcap_db, tmp_path, api, clock)
    r.run()
    row = loop_row(pcap_db, lid)
    cs = cycles(pcap_db, lid)
    assert [c["status"] for c in cs] == ["unmeasured"] * 3
    assert row["status"] == "failed" and row["stop_code"] == "comm_errors"
    assert row["detail"]["consecutive"] == 3 and row["detected"] == []
    assert api.running is None and row["detail"]["own_capture_running"] is False


def test_unmeasured_limit_is_configurable(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.download_error_fn = lambda: _transient()[0]
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_unmeasured=2)
    r.run()
    assert [c["status"] for c in cycles(pcap_db, lid)] == ["unmeasured"] * 2
    assert loop_row(pcap_db, lid)["detail"]["consecutive"] == 2


def test_success_resets_the_unmeasured_count(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    # 周回（再起動の回数 / 2）が 1, 3, 4 の周回だけ失敗: 未計測・合格・未計測・未計測・合格
    api.download_error_fn = lambda: _transient()[0] if (len(api.restarts) // 2) in (1, 3, 4) else None
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=2)
    r.run()
    cs = cycles(pcap_db, lid)
    assert [c["status"] for c in cs] == ["unmeasured", "passed", "unmeasured", "unmeasured", "passed"]
    row = loop_row(pcap_db, lid)
    assert row["status"] == "completed" and row["stop_code"] == "max_cycles" and row["cycles_done"] == 2


def test_non_transient_download_error_is_not_retried_and_stops_as_capture_failed(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.download_error_fn = lambda: DownloadError("download failed: HTTP 403", transient=False)
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    row = loop_row(pcap_db, lid)
    assert row["stop_code"] == "capture_failed"
    assert api.count("DOWNLOAD") == 1 and api.count("POST") == 1  # やり直しも打ち直しもしない


def test_capture_start_post_unknown_is_verified_by_get_before_redo(pcap_db, tmp_path):
    """起動の POST の結果が不明（実際は起動していた）。GET で自分のキャプチャと確かめて止めてから打ち直す。"""
    clock = Clock()
    api = LoopFake(clock)
    resp = Resp(-1, None, "ReadTimeout")

    # POST が通信エラーで返るが、サーバ側では自分のキャプチャが動いている
    resp._side_effect_running = {"id": "x", "aps": [A, B], "timestamp": time.time()}
    api.start_script = [resp]
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    c = cycles(pcap_db, lid)[0]
    assert c["status"] == "passed" and c["redone"] == 1
    posts = [x for x in api.calls if x[0] == "POST"]
    assert len(posts) == 2  # 盲目的な再送ではなく、確かめた後の打ち直し 1 回だけ
    # 2 回目の POST の前に、動いていた自分のキャプチャを DELETE している
    idx = [i for i, x in enumerate(api.calls) if x[0] in ("POST", "DELETE")]
    kinds = [api.calls[i][0] for i in idx]
    assert kinds[:3] == ["POST", "DELETE", "POST"]
    assert api.running is None


def test_capture_status_check_network_error_is_redone_not_stopped(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    # 周回の事前確認は通り、キャプチャ runner の事前確認だけが通信エラー
    api.status_script = [Resp(200, {}), Resp(-1, None, "ConnectError")]
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    c = cycles(pcap_db, lid)[0]
    assert c["status"] == "passed" and c["redone"] == 1
    assert api.count("POST") == 1


def test_forbidden_capture_is_not_redone(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    api.status_script = [Resp(200, {}), Resp(403, {"detail": "no"})]
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    assert loop_row(pcap_db, lid)["stop_code"] == "capture_forbidden"
    assert api.count("POST") == 0


def test_api_exposes_retries_resent_evidence_and_unmeasured(client):
    c, fake, gate, _m = client
    fake.ignore_restarts = {A: 1}
    gate.set()
    r = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True, "max_cycles": 1, "max_unmeasured": 2})
    assert r.status_code == 202 and r.json()["max_unmeasured"] == 2
    done = _wait_loop(c, r.json()["loop_id"])
    assert done["max_unmeasured"] == 2
    cyc = done["cycles"][0]
    assert cyc["retries"] == 0 and cyc["capture_redone"] is False
    assert cyc["resent"][0]["ap_mac"] == A and cyc["resent"][0]["at_seconds"] >= 360
    assert cyc["resent"][0]["evidence"] == {"disconnect": False, "uptime": False, "last_seen_gap": False}
    for bad in (0, 11):
        assert c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True,
                                                "max_unmeasured": bad}).status_code == 400

