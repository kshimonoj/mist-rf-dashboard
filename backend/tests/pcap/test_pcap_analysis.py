"""pcap.analysis: 帰属・内訳・判定（合成データのみ）。"""
from __future__ import annotations

import _pcapsynth as S
from pcap import analysis as A
from pcap.parser import iter_packets
from pcap.radios import ROLE_COLLISION_ONLY, ROLE_TARGET, Radio

AP_A, AP_B, AP_C, AP_D = "020000000001", "020000000002", "020000000003", "020000000004"
RA = Radio(AP_A, "A", "APX", "band_5", "020000a00010", 36, 20, ROLE_TARGET)
RB = Radio(AP_B, "B", "APX", "band_5", "020000b00010", 36, 20, ROLE_TARGET)
RC = Radio(AP_C, "C", "APX", "band_5", "020000c00010", 100, 20, ROLE_TARGET)
RD = Radio(AP_D, "D", "APX", "band_24", "020000d00020", 36, 80, ROLE_COLLISION_ONLY)
CLIENT = "020000ee0001"


def counts(frames, radios):
    return A.count_group(iter_packets(S.pcapng(frames)), radios)


def G(i, radios, gc, measured=None):
    return A.GroupInput(i, radios, gc, set(measured if measured is not None else {r.ap_mac for r in radios}))


def by_key(rows):
    return {(r["ap_mac"], r["radio"]): r for r in rows}


def test_tx_and_rx_attribution_and_breakdown():
    frames = [
        S.frame(5180, *S.PROBE_RESP, CLIENT, "020000a00011", direction="tx"),   # A の送信
        S.frame(5500, *S.PROBE_RESP, CLIENT, "020000c00012", direction="tx"),   # C の送信
        S.frame(5180, *S.BEACON, S.BCAST, "020000990011"),                       # A が受信（隣接）
        S.frame(5180, *S.PROBE_REQ, S.BCAST, CLIENT),
        S.frame(5180, *S.AUTH, "020000a00011", CLIENT),
        S.frame(5180, *S.ASSOC_REQ, "020000a00011", CLIENT),
        S.frame(5180, *S.DEAUTH, "020000a00011", CLIENT),
        S.frame(5180, *S.DISASSOC, "020000a00011", CLIENT),
        S.frame(5180, *S.ACTION, "020000a00011", CLIENT),
        S.frame(5180, 0, 7, "020000a00011", CLIENT),                             # その他の management
        S.frame(5180, *S.CTRL_ACK, CLIENT, CLIENT),
        S.frame(5180, *S.QOS_DATA, "020000a00011", CLIENT, retry=True),
        S.frame(5500, *S.DATA, "020000c00011", CLIENT),
        S.frame(5745, *S.BEACON, S.BCAST, "020000990012"),                       # 誰のチャネルでもない
        S.frame(5180, *S.PROBE_RESP, CLIENT, "020000770011", direction="tx"),   # 送信だが誰の BSSID でもない
    ]
    gc = counts(frames, [RA, RC])
    a, c = gc.counts[RA.key], gc.counts[RC.key]
    assert (a.total, a.tx, a.rx, a.retry) == (11, 1, 10, 1)
    assert dict(a.breakdown) == {"probe_resp": 1, "beacon": 1, "probe_req": 1, "auth": 1, "assoc": 1,
                                 "deauth": 1, "disassoc": 1, "action": 1, "mgmt_other": 1,
                                 "control": 1, "data": 1}
    assert (c.total, c.tx, c.rx) == (2, 1, 1)
    assert gc.unattributed == {"rx_unknown_freq": 1, "tx_unmatched": 1}
    assert gc.beacons_heard[RA.key] == {"020000990011"}
    assert gc.packets == 15


def test_primary_channel_wins_over_band_overlap():
    # D（ch36/80）と E（ch44/20）は帯域が重なるが、周波数は受信無線の主チャネルなので分けられる
    re_ = Radio("020000000005", "E", "APX", "band_5", "020000e00010", 44, 20, ROLE_TARGET)
    gc = counts([S.frame(5220, *S.BEACON, S.BCAST, "020000990011"),
                 S.frame(5180, *S.BEACON, S.BCAST, "020000990012")], [RD, re_])
    assert gc.counts[re_.key].total == 1 and gc.counts[RD.key].total == 1


def test_same_primary_uses_model_marker_or_counts_ambiguous():
    ra47 = Radio(AP_A, "A", "AP47", "band_5", "020000a00010", 36, 20, ROLE_TARGET)
    rb45 = Radio(AP_B, "B", "AP45", "band_5", "020000b00010", 36, 20, ROLE_TARGET)
    frames = [S.frame(5180, *S.BEACON, S.BCAST, "020000990011", marker=b"\x00\x00"),
              S.frame(5180, *S.BEACON, S.BCAST, "020000990011", marker=b"\xff\xff"),
              S.frame(5180, *S.BEACON, S.BCAST, "020000990011", marker=b"\x12\x34")]
    gc = counts(frames, [ra47, rb45])
    assert gc.counts[ra47.key].total == 1 and gc.counts[rb45.key].total == 1
    assert gc.unattributed == {"rx_ambiguous": 1}


def test_verdicts_ok_suspect_dead_heard():
    # group0: A(ch36) は 0 件、C(ch100) は 0 件 / group1: B(ch36) が listener
    g0 = counts([], [RA, RC])
    g1_silent = counts([S.frame(5180, *S.BEACON, S.BCAST, "020000990011")], [RB])
    rows = by_key(A.judge([G(0, [RA, RC], g0), G(1, [RB], g1_silent)]))
    assert rows[(AP_A, "band_5")]["verdict"] == A.VERDICT_DEAD      # listener B は A のビーコンを聞いていない
    assert [x["ap_mac"] for x in rows[(AP_A, "band_5")]["listeners"]] == [AP_B]
    assert rows[(AP_C, "band_5")]["verdict"] == A.VERDICT_SUSPECT   # ch100 の listener がいない
    assert rows[(AP_B, "band_5")]["verdict"] == A.VERDICT_OK

    g1_heard = counts([S.frame(5180, *S.BEACON, S.BCAST, "020000a00011")], [RB])
    rows = by_key(A.judge([G(0, [RA, RC], g0), G(1, [RB], g1_heard)]))
    ra = rows[(AP_A, "band_5")]
    assert ra["verdict"] == A.VERDICT_SUSPECT
    assert ra["heard_by"] == [{"ap_mac": AP_B, "ap_name": "B", "radio": "band_5", "channel": 36, "group": 1}]


def test_listener_must_share_primary_channel():
    # ch40 の無線は、ch36 の無線のビーコンを受信できないので listener にしない（赤にしない）
    r40 = Radio(AP_B, "B", "APX", "band_5", "020000b00010", 40, 20, ROLE_TARGET)
    rows = by_key(A.judge([G(0, [RA], counts([], [RA])), G(1, [r40], counts([], [r40]))]))
    assert rows[(AP_A, "band_5")]["verdict"] == A.VERDICT_SUSPECT
    assert rows[(AP_A, "band_5")]["listeners"] == []


def test_dual5_is_excluded_but_works_as_listener():
    g0 = counts([], [RA])
    g1 = counts([S.frame(5180, *S.BEACON, S.BCAST, "020000a00011")], [RD])
    rows = by_key(A.judge([G(0, [RA], g0), G(1, [RD], g1)]))
    assert rows[(AP_D, "band_24")]["verdict"] == A.VERDICT_EXCLUDED
    assert rows[(AP_A, "band_5")]["heard_by"][0]["ap_mac"] == AP_D
    assert rows[(AP_A, "band_5")]["verdict"] == A.VERDICT_SUSPECT


def test_unknown_and_not_measured():
    g0 = counts([S.frame(5180, *S.BEACON, S.BCAST, "020000990011")], [RA, RC])
    rows = by_key(A.judge([G(0, [RA, RC], g0, measured={AP_A}), G(1, [RB], None)],
                          changed_radio_keys={RA.key}))
    assert rows[(AP_A, "band_5")]["verdict"] == A.VERDICT_UNKNOWN
    assert rows[(AP_C, "band_5")]["verdict"] == A.VERDICT_NOT_MEASURED
    assert rows[(AP_B, "band_5")]["verdict"] == A.VERDICT_NOT_MEASURED


def test_unmeasured_or_changed_listener_does_not_make_dead():
    g0 = counts([], [RA])
    rows = by_key(A.judge([G(0, [RA], g0), G(1, [RB], None)]))
    assert rows[(AP_A, "band_5")]["verdict"] == A.VERDICT_SUSPECT
    rows = by_key(A.judge([G(0, [RA], g0), G(1, [RB], counts([], [RB]))], changed_radio_keys={RB.key}))
    assert rows[(AP_A, "band_5")]["verdict"] == A.VERDICT_SUSPECT


def test_rows_carry_reason_and_criteria_constants():
    rows = A.judge([G(0, [RA], counts([], [RA]))])
    assert rows[0]["verdict_reason"]
    assert set(A.CRITERIA) >= {"ok", "suspect", "dead", "listener_rule", "unknown", "not_measured"}


def test_reason_codes_round_trip_and_old_text_is_kept():
    assert A.parse_reason(A.reason_code(A.REASON_NOT_HEARD_BY, 2)) == (A.REASON_NOT_HEARD_BY, 2)
    assert A.parse_reason(A.reason_code(A.REASON_NO_LISTENER)) == (A.REASON_NO_LISTENER, None)
    # 保存済みの古い英語の文はコードとして扱わない（画面では元の文を出す）
    assert A.parse_reason("total=0; no listener on the same primary channel in other groups") == (None, None)
    assert A.parse_reason("frames:abc") == (None, None)
    assert A.parse_reason(None) == (None, None)
