"""52番: 合格した判定の証拠（AP ごとのパケット 1 件）と、最新の合格周回の pcapng。"""
from __future__ import annotations

import io
import os
import zipfile

import pytest

import _pcapsynth as S
from conftest import SITE
from pcap import evidence as E
from pcap import store
from pcap.analysis import count_group
from pcap.parser import ParseStats, iter_packets, parse_file
from pcap.radios import Radio
from test_pcap_loop import (A, B, OTHER, RADIO, Clock, LoopFake, cycles, loop_row, make_runner, run_dir_exists)
from test_pcap_loop import client  # noqa: F401  API のフィクスチャ（test_pcap_loop と同じもの）
from test_pcap_loop import _wait_loop

R_MAC = "020000a00010"
RADIOS = [Radio(ap_mac="020000000001", ap_name="AP-1", model="APX", radio="band_5", radio_mac=R_MAC,
                channel=36, bandwidth=20, role="target")]


def _parse(buf: bytes):
    st = ParseStats()
    return list(iter_packets(buf, st)), st


# ---------------------------------------------------------------------------
# 信号強度・時刻・長さ（パーサ）
# ---------------------------------------------------------------------------


def test_signal_dbm_is_read_when_radiotap_has_it_and_none_otherwise():
    pkts, st = _parse(S.pcapng([S.frame(5180, *S.BEACON, S.BCAST, R_MAC[:11] + "1", signal=-57),
                                S.frame(5180, *S.BEACON, S.BCAST, R_MAC[:11] + "1", signal=None)]))
    assert st.errors == []
    assert pkts[0].signal_dbm == -57
    assert pkts[1].signal_dbm is None
    assert pkts[1].freq_mhz == 5180  # 信号強度が無くても他のフィールドは読める


def test_timestamp_length_and_index():
    frames = [S.frame(5180, *S.PROBE_RESP, OTHER, R_MAC[:11] + "1", direction="tx") for _ in range(3)]
    pkts, _ = _parse(S.pcapng(frames, timestamps=[S.TS0 + 5, S.TS0 + 1_500_000, S.TS0 + 2_000_123]))
    assert [p.ts_us for p in pkts] == [S.TS0 + 5, S.TS0 + 1_500_000, S.TS0 + 2_000_123]
    assert [p.index for p in pkts] == [0, 1, 2]
    assert pkts[0].length == len(frames[0])


def test_timestamp_honors_if_tsresol_nanoseconds():
    f = S.frame(5180, *S.BEACON, S.BCAST, R_MAC[:11] + "1")
    pkts, _ = _parse(S.pcapng([f], tsresol=9, timestamps=[1_700_000_000_123_456_789]))
    assert pkts[0].ts_us == 1_700_000_000_123_456


def test_address_roles_follow_ds_bits():
    from pcap.parser import Packet
    base = dict(freq_mhz=5180, direction="rx", fc_type=2, fc_subtype=0, retry=False,
                addr1="111111111111", addr2="222222222222", addr3="333333333333", addr4="444444444444")
    assert E.addresses(Packet(**base)) == ("222222222222", "111111111111", "333333333333")  # 0/0: SA=a2 DA=a1 BSSID=a3
    assert E.addresses(Packet(**base, to_ds=True)) == ("222222222222", "333333333333", "111111111111")
    assert E.addresses(Packet(**base, from_ds=True)) == ("333333333333", "111111111111", "222222222222")
    assert E.addresses(Packet(**base, to_ds=True, from_ds=True)) == ("444444444444", "333333333333", None)
    ctl = dict(base, fc_type=1)
    assert E.addresses(Packet(**ctl)) == ("222222222222", "111111111111", None)


# ---------------------------------------------------------------------------
# 証拠の選び方
# ---------------------------------------------------------------------------


def _counts(frames):
    pkts, _ = _parse(S.pcapng(frames))
    return count_group(pkts, RADIOS).counts["020000000001/band_5"]


def test_transmission_is_preferred_over_an_earlier_reception():
    rc = _counts([
        S.frame(5180, *S.PROBE_REQ, S.BCAST, "020000c00001", direction="rx"),         # 先に受信
        S.frame(5180, *S.PROBE_RESP, "020000c00001", R_MAC[:11] + "1", direction="tx"),  # 後から送信
    ])
    pick, p = E.pick_from_count(rc)
    assert pick == "tx" and p.fc_subtype == 5 and p.index == 1
    item = E.from_count("020000000001", "AP-1", E.KIND_CAPTURE, rc, "run1")
    assert (item["kind"], item["pick"], item["frame_kind"], item["direction"]) == ("capture", "tx", "probe_resp", "tx")
    assert item["src_mac"] == R_MAC[:11] + "1" and item["dst_mac"] == "020000c00001" and item["bssid"] == R_MAC[:11] + "1"
    assert (item["freq_mhz"], item["channel"], item["signal_dbm"], item["retry"]) == (5180, 36, -60, False)
    assert item["ts_us"] == S.TS0 + 1000 and item["pkt_index"] == 1 and item["run_id"] == "run1"


def test_reception_is_used_when_the_ap_has_no_transmission():
    rc = _counts([S.frame(5180, *S.PROBE_REQ, S.BCAST, "020000c00001", direction="rx", retry=True)])
    pick, p = E.pick_from_count(rc)
    assert pick == "rx" and p.fc_subtype == 4
    item = E.from_count("020000000001", "AP-1", E.KIND_RECAPTURE, rc, "run2")
    assert item["kind"] == "recapture" and item["pick"] == "rx" and item["retry"] is True
    # Mist の名前空間が無いパケット（direction=unknown）でも、帰属した向きを出す
    rc2 = _counts([S.frame(5180, *S.PROBE_REQ, S.BCAST, "020000c00001", direction=None)])
    assert E.from_count("020000000001", "AP-1", E.KIND_CAPTURE, rc2, "r")["direction"] == "rx"


def test_zero_packets_is_recorded_as_none():
    assert E.pick_from_count(_counts([])) is None
    item = E.from_count("020000000001", "AP-1", E.KIND_CAPTURE, _counts([]), "run3")
    assert item["kind"] == "none" and item["pick"] is None and item["ts_us"] is None and item["run_id"] is None
    assert E.make_item("m", "n", E.KIND_BEACON)["kind"] == "none"  # パケットが無ければ種類は none


def test_beacon_evidence_picks_the_targets_beacon_not_other_aps():
    pkts, _ = _parse(S.pcapng([
        S.frame(5500, *S.BEACON, S.BCAST, OTHER),
        S.frame(5500, *S.BEACON, S.BCAST, "020000b00012"),
        S.frame(5500, *S.BEACON, S.BCAST, "020000b00013"),
    ]))
    p = E.first_target_beacon(pkts, "020000b00010")
    assert p is not None and p.addr2 == "020000b00012" and p.index == 1
    assert E.first_target_beacon(pkts, "020000d00010") is None
    item = E.from_beacon(B, "AP-2", p, "run4", [{"ap_mac": A, "ap_name": "AP-1"}])
    assert item["kind"] == "beacon_check" and item["pick"] == "beacon" and item["frame_kind"] == "beacon"
    assert item["listeners"] == [{"ap_mac": A, "ap_name": "AP-1"}]
    assert E.from_beacon(B, "AP-2", None, None, [])["kind"] == "none"


# ---------------------------------------------------------------------------
# ループ: 証拠の保存と最新の合格周回の pcapng
# ---------------------------------------------------------------------------


def evidence_rows(factory, lid):
    from models import PcapLoopEvidence
    db = factory()
    try:
        return {(r.cycle_no, r.ap_mac): E.row_to_dict(r)
                for r in db.query(PcapLoopEvidence).filter(PcapLoopEvidence.loop_id == lid).all()}
    finally:
        db.close()


def file_packets(tmp_path, run_id):
    d = store.run_dir(SITE, run_id, str(tmp_path))
    out = []
    for fn in sorted(os.listdir(d)):
        out += list(parse_file(os.path.join(d, fn)))
    return out


def test_every_ap_gets_one_evidence_and_it_exists_in_the_kept_pcapng(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    ev = evidence_rows(pcap_db, lid)
    assert sorted(ev) == [(1, A), (1, B)]
    cs = cycles(pcap_db, lid)
    pkts = file_packets(tmp_path, cs[0]["run"])  # 最新の合格周回のファイルは残っている
    for m, e in ((A, ev[(1, A)]), (B, ev[(1, B)])):
        assert e["kind"] == "capture" and e["pick"] == "tx" and e["run_id"] == cs[0]["run"]
        assert e["ap_name"] == f"AP-{m[-1]}" and e["frame_kind"] == "probe_resp"
        rmac = RADIO[m][0]
        assert e["src_mac"] == rmac[:11] + "1" and e["dst_mac"] == OTHER
        # N4: 証拠のパケット（時刻・アドレス・種類）がファイルの中に実在する
        hit = [p for p in pkts if p.ts_us == e["ts_us"] and E.addresses(p) == (e["src_mac"], e["dst_mac"], e["bssid"])
               and p.index == e["pkt_index"] and p.fc_subtype == e["fc_subtype"]]
        assert len(hit) == 1


def test_recapture_and_beacon_check_evidence(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B})  # グループでは B が 0 件、単独なら取れる
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    ev = evidence_rows(pcap_db, lid)
    assert ev[(1, A)]["kind"] == "capture" and ev[(1, B)]["kind"] == "recapture"
    cs = cycles(pcap_db, lid)
    assert ev[(1, B)]["run_id"] == cs[0]["recaps"][0]["run_id"] != ev[(1, A)]["run_id"]
    assert len(file_packets(tmp_path, ev[(1, B)]["run_id"])) == 1

    clock2 = Clock()
    api2 = LoopFake(clock2, silent={B}, silent_alone={B})  # 取り直しても 0 件。A の聞き手に B のビーコンが聞こえる
    r2, lid2 = make_runner(pcap_db, tmp_path / "b", api2, clock2, max_cycles=1, lid="b" * 32)
    r2.run()
    e = evidence_rows(pcap_db, lid2)[(1, B)]
    assert e["kind"] == "beacon_check" and e["pick"] == "beacon" and e["frame_kind"] == "beacon"
    assert e["listeners"] == [{"ap_mac": A, "ap_name": "AP-1"}] and e["src_mac"].startswith(RADIO[B][0][:11])
    hit = [p for p in file_packets(tmp_path / "b", e["run_id"]) if p.ts_us == e["ts_us"] and p.addr2 == e["src_mac"]]
    assert len(hit) == 1
    # 検出ではない AP の beacon 証拠が、結果の JSON（counts）に Packet として混ざらない
    cs2 = cycles(pcap_db, lid2)
    assert "evidence_packet" not in cs2[0]["counts"][B]["beacon"]


def test_detected_ap_has_no_packet_evidence_and_files_are_kept(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.beacon_dead = {B}
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=3)
    r.run()
    assert loop_row(pcap_db, lid)["status"] == "detected"
    ev = evidence_rows(pcap_db, lid)
    assert ev[(1, A)]["kind"] == "capture"
    assert ev[(1, B)]["kind"] == "none" and ev[(1, B)]["ts_us"] is None


def test_older_pass_is_overwritten_but_detected_cycle_files_stay(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock)

    def on_wait(runner, sec):
        if runner.cycles_done >= 2:  # 3 周目から B を静かにして検出させる
            api.silent, api.silent_alone, api.beacon_dead = {B}, {B}, {B}
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=5, on_wait=on_wait)
    r.run()
    cs = cycles(pcap_db, lid)
    assert [c["status"] for c in cs] == ["passed", "passed", "detected"]
    assert not run_dir_exists(tmp_path, cs[0]["run"])      # 1 周目の合格分は 2 周目の合格で上書きした
    assert run_dir_exists(tmp_path, cs[1]["run"])          # 最新の合格周回は残る
    assert run_dir_exists(tmp_path, cs[2]["run"])          # 検出した周回は従来どおり残る
    assert [c["latest"] for c in cs] == [0, 1, 0]
    # 証拠（文字）は全周回に残る
    ev = evidence_rows(pcap_db, lid)
    assert {k for k in ev} == {(n, m) for n in (1, 2, 3) for m in (A, B)}


def test_unverifiable_pass_is_not_overwritten(pcap_db, tmp_path):
    clock = Clock()
    api = LoopFake(clock, silent={B}, silent_alone={B})
    api.models = {A: "NOSCAN", B: "NOSCAN"}  # 聞き手がいない = 確認不可（合格だが、あとで確かめられるよう残す）
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=2)
    r.run()
    cs = cycles(pcap_db, lid)
    assert [c["status"] for c in cs] == ["passed", "passed"] and [c["files_kept"] for c in cs] == [1, 1]
    assert run_dir_exists(tmp_path, cs[0]["run"]) and run_dir_exists(tmp_path, cs[1]["run"])
    assert [c["latest"] for c in cs] == [0, 1]


def test_deleting_or_rotating_a_loop_removes_its_evidence(pcap_db, tmp_path):
    from datetime import timedelta
    from models import PcapLoop
    clock = Clock()
    api = LoopFake(clock)
    r, lid = make_runner(pcap_db, tmp_path, api, clock, max_cycles=1)
    r.run()
    assert evidence_rows(pcap_db, lid)
    assert store.delete_loop_data(lid, str(tmp_path)) is True
    assert evidence_rows(pcap_db, lid) == {}

    clock2 = Clock()
    api2 = LoopFake(clock2)
    r2, lid2 = make_runner(pcap_db, tmp_path / "2", api2, clock2, max_cycles=1, lid="c" * 32)
    r2.run()
    assert evidence_rows(pcap_db, lid2)
    db = pcap_db()
    db.query(PcapLoop).filter(PcapLoop.id == lid2).first().created_at = store.now_utc() - timedelta(days=30)
    db.commit()
    db.close()
    store.rotate(str(tmp_path / "2"), retention_days=7)
    assert evidence_rows(pcap_db, lid2) == {}


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def test_api_returns_evidence_and_serves_the_latest_pass_zip(client):  # noqa: F811
    c, fake, gate, m = client
    gate.set()
    lid = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True, "max_cycles": 2}).json()["loop_id"]
    done = _wait_loop(c, lid)
    assert done["status"] == "completed"
    c1, c2 = done["cycles"]
    assert c1["latest_pass"] is False and c1["files"] == [] and c2["latest_pass"] is True and len(c2["files"]) == 1
    assert sorted(e["ap_mac"] for e in c2["evidence"]) == [A, B]
    e = next(x for x in c2["evidence"] if x["ap_mac"] == A)
    assert e["kind"] == "capture" and e["ts"].endswith("Z") and e["ts"].startswith("2023-11-1")
    assert e["ts_us"] % 1_000_000 == int(e["ts"][-7:-1])
    # 一覧には直近の周回の証拠だけ入れ、ほかは個別の API で取る（周回 × AP で増えるため）
    r1 = c.get(f"/api/pcap/loops/{lid}/cycles/1/evidence").json()
    assert r1["cycle"] == 1 and sorted(x["ap_mac"] for x in r1["evidence"]) == [A, B]
    assert c.get(f"/api/pcap/loops/{lid}/cycles/99/evidence").status_code == 404
    # ダウンロード: 管理パスワード必須、最新の合格周回のファイルだけを zip で返す
    url = f"/api/pcap/loops/{lid}/latest-pass"
    assert c.get(url, headers={"X-Settings-Key": "wrong"}).status_code == 401
    r = c.get(url)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert len(names) == 1 and names[0].startswith("cycle002_") and names[0].endswith(".pcapng")
    pkts, st = _parse(z.read(names[0]))
    assert st.errors == [] and any(p.ts_us == e["ts_us"] and p.index == e["pkt_index"] for p in pkts)
    # 削除するとファイルも証拠も消える
    assert c.delete(f"/api/pcap/loops/{lid}").json()["deleted"] is True
    assert c.get(url).status_code == 404


def test_api_embeds_evidence_only_for_recent_cycles(client, monkeypatch):  # noqa: F811
    c, fake, gate, m = client
    gate.set()
    monkeypatch.setattr(m, "EVIDENCE_EMBED_CYCLES", 1)
    lid = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True, "max_cycles": 3}).json()["loop_id"]
    done = _wait_loop(c, lid)
    ev = [x["evidence"] for x in done["cycles"]]
    assert ev[0] is None and ev[1] is None and len(ev[2]) == 2  # 古い周回は null（含めていない）
    got = c.get(f"/api/pcap/loops/{lid}/cycles/1/evidence").json()["evidence"]
    assert sorted(x["ap_mac"] for x in got) == [A, B]


def test_packet_index_counts_every_packet_block():
    f = S.frame(5180, *S.BEACON, S.BCAST, R_MAC[:11] + "1")
    buf = S.shb() + S.idb(127) + S.idb(105) + S.epb(b"\x00" * 24, 1) + S.epb(f, 0) + S.epb(f, 0)
    pkts, st = _parse(buf)
    assert st.skipped_non_radiotap == 1
    assert [p.index for p in pkts] == [1, 2]  # radiotap 以外のブロックも番号に数える（ツールの番号と合う）


def test_api_latest_pass_is_404_without_a_passed_cycle(client):  # noqa: F811
    c, fake, gate, m = client
    gate.set()
    fake.silent, fake.silent_alone, fake.beacon_dead = {B}, {B}, {B}
    lid = c.post("/api/pcap/loops", json={"site_id": SITE, "confirm": True}).json()["loop_id"]
    done = _wait_loop(c, lid)
    assert done["status"] == "detected"
    assert c.get(f"/api/pcap/loops/{lid}/latest-pass").status_code == 404
    ev = {x["ap_mac"]: x for x in done["cycles"][0]["evidence"]}
    assert ev[B]["kind"] == "none" and ev[A]["kind"] == "capture"
