"""pcap.radios / pcap.grouping（合成データのみ）。"""
from __future__ import annotations

import itertools
import random

from pcap.grouping import estimate_seconds, make_groups
from pcap.radios import ROLE_COLLISION_ONLY, ROLE_TARGET, Radio, band_range_mhz, radios_from_ap_stats


def R(ap: str, ch: int, bw: int = 20, radio: str = "band_5", role: str = ROLE_TARGET) -> Radio:
    return Radio(ap_mac=ap, ap_name=ap, model="APX", radio=radio, radio_mac="02" + ap[2:11] + "0",
                 channel=ch, bandwidth=bw, role=role)


def test_band_range():
    assert band_range_mhz(36, 20) == (5170, 5190)
    assert band_range_mhz(36, 80) == (5170, 5250)
    assert band_range_mhz(44, 80) == (5170, 5250)
    assert band_range_mhz(100, 40) == (5490, 5530)
    assert band_range_mhz(104, 40) == (5490, 5530)
    assert band_range_mhz(132, 80) == (5650, 5730)
    assert band_range_mhz(149, 80) == (5735, 5815)
    assert band_range_mhz(100, 160) == (5490, 5650)
    assert band_range_mhz(36, None) == (5170, 5190)


def test_radios_from_ap_stats_roles_and_filter():
    aps = [
        {"mac": "02:00:00:00:0a:01", "name": "A", "model": "APX", "radio_stat": {
            "band_24": {"channel": 36, "bandwidth": 80, "mac": "020000a00020", "usage": "5"},
            "band_5": {"channel": 100, "bandwidth": 20, "mac": "020000a00010", "usage": "5"},
            "band_6": {"channel": 5, "bandwidth": 20, "mac": "020000a00000", "usage": "6"}}},
        {"mac": "020000000a02", "name": "B", "model": "APX", "radio_stat": {
            "band_24": {"channel": 6, "bandwidth": 20, "mac": "020000b00020", "usage": "24"},
            "band_5": {"channel": 44, "bandwidth": 20, "mac": "020000b00010"}}},
        {"mac": "020000000a03", "name": "C", "radio_stat": {"band_5": {"channel": 52, "disabled": True}}},
    ]
    rs = radios_from_ap_stats(aps)
    assert [(r.ap_mac, r.radio, r.role, r.channel) for r in rs] == [
        ("020000000a01", "band_24", ROLE_COLLISION_ONLY, 36),
        ("020000000a01", "band_5", ROLE_TARGET, 100),
        ("020000000a02", "band_5", ROLE_TARGET, 44),
    ]
    only = radios_from_ap_stats(aps, {"020000000a02"})
    assert [r.ap_mac for r in only] == ["020000000a02"]


def _assert_valid(groups, radios):
    seen = [r.key for g in groups for r in g.radios]
    assert sorted(seen) == sorted(r.key for r in radios)  # 全無線が 1 回ずつ
    for g in groups:
        for a, b in itertools.combinations(g.radios, 2):
            if a.ap_mac != b.ap_mac:
                assert not a.overlaps(b), (a, b)
        assert sorted({r.ap_mac for r in g.radios}) == g.ap_macs  # 1 AP の無線は同じグループ


def test_no_overlap_within_group_and_all_assigned():
    rnd = random.Random(7)
    chans = [36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144]
    radios = []
    for i in range(60):
        ap = f"0200000{i:05x}"
        radios.append(R(ap, rnd.choice(chans), rnd.choice([20, 20, 40, 80])))
        if i % 5 == 0:
            radios.append(R(ap, rnd.choice(chans), 20, radio="band_24", role=ROLE_COLLISION_ONLY))
    groups = make_groups(radios)
    _assert_valid(groups, radios)
    assert estimate_seconds(len(groups), 10) == len(groups) * 15  # 既定 10 秒 + 往復 5 秒


def test_deterministic_regardless_of_input_order():
    radios = [R("020000000001", 36), R("020000000002", 36), R("020000000003", 44, 80), R("020000000004", 100)]
    a = make_groups(radios)
    b = make_groups(list(reversed(radios)))
    assert [(g.index, g.ap_macs) for g in a] == [(g.index, g.ap_macs) for g in b]


def test_dual5_radio_is_used_for_collision_avoidance():
    # AP1 の dual-5GHz 無線（ch36/80）は判定対象外だが、ch36 の AP2 と同じグループにしてはいけない
    ap1 = [R("020000000001", 36, 80, radio="band_24", role=ROLE_COLLISION_ONLY), R("020000000001", 100)]
    ap2 = [R("020000000002", 36)]
    ap3 = [R("020000000003", 132)]
    groups = make_groups(ap1 + ap2 + ap3)
    _assert_valid(groups, ap1 + ap2 + ap3)
    g_of = {m: g.index for g in groups for m in g.ap_macs}
    assert g_of["020000000001"] != g_of["020000000002"]
    assert len(groups) == 2
