"""pcap.beacon: ビーコン確認の純関数（聞き手の選び方・起動本文・ビーコンの数え方・判定）。"""
from __future__ import annotations

import _pcapsynth as S
from pcap import beacon as BC
from pcap.parser import parse_packet

T = "020000000010"  # 対象
T_RADIO = "020000a00010"
OTHER = "020000ee0001"


def ap(mac, ch=36, model="APX", status="connected", map_id="map-1", x=None, y=None, radio=None, bw=20, **b5):
    return {"mac": mac, "name": f"AP-{mac[-2:]}", "model": model, "status": status, "map_id": map_id,
            "x": x, "y": y,
            "radio_stat": {"band_5": {"channel": ch, "bandwidth": bw, "mac": radio or mac[:-1] + "f", **b5}}}


def pkts(frames):
    return [parse_packet(f) for f in frames]


def test_scanning_models():
    body = [{"model": "AP45", "has_scanning_radio": True}, {"model": "AP12", "has_scanning_radio": False},
            {"model": "AP33"}, "junk"]
    assert BC.scanning_models(body) == {"AP45"}
    assert BC.scanning_models({"detail": "x"}) is None
    assert BC.scanning_models(None) is None


def test_target_radio():
    assert BC.target_radio(ap(T, ch=144, radio=T_RADIO, bw=40)) == {"channel": 144, "bandwidth": 40, "mac": T_RADIO}
    assert BC.target_radio(ap(T, ch=0)) is None
    assert BC.target_radio(ap(T, ch=36, disabled=True)) is None
    assert BC.target_radio(ap(T, ch=6)) is None  # 5GHz 以外のチャネル（防御）
    assert BC.target_radio({"mac": T}) is None
    assert BC.target_radio(ap(T, bw=None))["bandwidth"] == 20


def test_pick_listeners_excludes_target_offline_and_no_scan_models():
    aps = [ap(T), ap("020000000001"), ap("020000000002", status="disconnected"),
           ap("020000000003", model="NOSCAN"), ap("020000000004")]
    got = [a["mac"] for a in BC.pick_listeners(aps, T, {"APX"})]
    assert got == ["020000000001", "020000000004"]
    assert BC.pick_listeners(aps, T, set()) == []


def test_pick_listeners_prefers_same_floor_and_nearest_then_caps():
    aps = [ap(T, x=0, y=0), ap("020000000001", x=30, y=0), ap("020000000002", x=5, y=5),
           ap("020000000003", map_id="map-2", x=1, y=1), ap("020000000004")]
    got = [a["mac"] for a in BC.pick_listeners(aps, T, {"APX"})]
    # 同じフロアで座標あり（近い順）→ 同じフロアで座標なし → 別のフロア
    assert got == ["020000000002", "020000000001", "020000000004", "020000000003"]
    assert len(BC.pick_listeners(aps, T, {"APX"}, max_n=2)) == 2


def test_plan_channels_control_listener():
    l1, l2, l3 = ap("020000000001", ch=100), ap("020000000002", ch=120), ap("020000000003", ch=132)
    plan, control = BC.plan_channels([l1, l2, l3], 144)
    # 最も遠い聞き手を、最も近い聞き手のチャネルに合わせる（受信できていたことの確認）
    assert control == "020000000003"
    assert plan == {"020000000001": 144, "020000000002": 144, "020000000003": 100}
    # 1 台なら対照は作らない
    assert BC.plan_channels([l1], 144) == ({"020000000001": 144}, None)
    # 最も近い聞き手が対象と同じチャネルなら対照は作らない
    same = ap("020000000001", ch=144)
    assert BC.plan_channels([same, l2], 144)[1] is None


def test_beacon_body_sets_each_ap_explicitly():
    body = BC.beacon_body({"020000000001": 144, "020000000003": 100}, 144, 40)
    assert body["type"] == "scan" and body["band"] == "5" and body["duration"] == 60
    assert body["channel"] == 144 and body["bandwidth"] == 40 and body["num_packets"] == BC.BEACON_NUM_PACKETS
    assert body["aps"]["020000000001"] == {"band": "5", "channel": "144", "width": "40",
                                           "tcpdump_expression": "type mgt subtype beacon"}
    # 対照は 20MHz で自分のチャネルを聞く
    assert body["aps"]["020000000003"]["channel"] == "100" and body["aps"]["020000000003"]["width"] == "20"


def test_count_beacons_uses_bssid_prefix_and_beacons_only():
    frames = [
        S.frame(5720, *S.BEACON, S.BCAST, T_RADIO[:11] + "1"),
        S.frame(5720, *S.BEACON, S.BCAST, T_RADIO[:11] + "3"),  # 同じ無線の別 SSID
        S.frame(5720, *S.PROBE_RESP, OTHER, T_RADIO[:11] + "1"),  # ビーコン以外は数えない
        S.frame(5260, *S.BEACON, S.BCAST, OTHER),
        S.frame(5500, *S.BEACON, S.BCAST, "020000a00110"),  # 別の無線（先頭 11 桁が違う）
    ]
    assert BC.count_beacons(pkts(frames), T_RADIO) == (2, 2)
    assert BC.count_beacons([], T_RADIO) == (0, 0)


def test_applied_listeners_checks_pcap_aps_channel():
    plan = {"020000000001": 144, "020000000002": 144}
    entry = {"pcap_aps": {"020000000001": {"channel": 144}, "02:00:00:00:00:02": {"channel": "7"},
                          "020000000009": {"channel": 144}}}
    assert BC.applied_listeners(entry, plan) == {"020000000001"}
    assert BC.applied_listeners({}, plan) == set()
    assert BC.applied_listeners(None, plan) == set()
    assert BC.applied_listeners({"pcap_aps": {"020000000001": {"channel": None}}}, plan) == set()


def test_judge_branches():
    on, acc, app = {"a"}, {"a"}, {"a"}
    assert BC.judge(3, 0, on, acc, app, False) == (BC.HEARD, None)
    # 聞こえれば、チャネルの反映や受け付けによらず heard
    assert BC.judge(1, None, on, set(), set(), False) == (BC.HEARD, None)
    assert BC.judge(0, 5, on, acc, app, False) == (BC.NOT_HEARD, None)
    assert BC.judge(None, None, on, acc, app, False) == (BC.UNVERIFIABLE, BC.R_CAPTURE_FAILED)
    assert BC.judge(0, 5, on, set(), app, False) == (BC.UNVERIFIABLE, BC.R_LISTENERS_REJECTED)
    assert BC.judge(0, 5, on, acc, set(), False) == (BC.UNVERIFIABLE, BC.R_CHANNEL_NOT_APPLIED)
    assert BC.judge(0, 0, on, acc, app, True) == (BC.UNVERIFIABLE, BC.R_NOTHING_RECEIVED)
    # 対照の聞き手だけが受け付けられた（対象のチャネルの聞き手がいない）→ 検出にしない
    assert BC.judge(0, 5, {"a"}, {"c"}, {"a", "c"}, False) == (BC.UNVERIFIABLE, BC.R_LISTENERS_REJECTED)


def test_reason_codes_are_complete():
    assert BC.RESULTS == {"heard", "not_heard", "unverifiable"}
    assert BC.R_NO_LISTENERS in BC.REASONS and BC.R_NOTHING_RECEIVED in BC.REASONS
