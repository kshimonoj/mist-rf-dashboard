"""pcap.parser: pcapng + radiotap + 802.11 の読み取り（合成データのみ）。"""
from __future__ import annotations

import struct

import _pcapsynth as S
from pcap.parser import ParseStats, iter_packets, parse_file


def _parse(buf: bytes):
    st = ParseStats()
    return list(iter_packets(buf, st)), st


def test_reads_fields_of_each_frame():
    frames = [
        S.frame(5180, *S.BEACON, S.BCAST, "020000a00011"),
        S.frame(5180, *S.PROBE_RESP, "020000c00001", "020000a00012", direction="tx"),
        S.frame(5500, *S.QOS_DATA, "020000c00002", "020000b00011", retry=True),
        S.frame(5220, *S.AUTH, "020000b00011", "020000c00003", broadcom=False, marker=b"\x00\x00"),
    ]
    pkts, st = _parse(S.pcapng(frames))
    assert st.errors == [] and st.packets == 4
    b, pr, d, a = pkts
    assert (b.freq_mhz, b.direction, b.fc_type, b.fc_subtype) == (5180, "rx", 0, 8)
    assert b.addr1 == S.BCAST and b.addr2 == "020000a00011" and b.rx_marker == "ffff"
    assert (pr.direction, pr.fc_subtype, pr.addr2) == ("tx", 5, "020000a00012")
    assert pr.rx_marker is None
    assert (d.freq_mhz, d.fc_type, d.fc_subtype, d.retry) == (5500, 2, 8, True)
    # Broadcom 名前空間なし（Mist 名前空間だけ）の並びでも読める
    assert (a.freq_mhz, a.direction, a.fc_subtype, a.rx_marker) == (5220, "rx", 11, "0000")


def test_without_mist_namespace_direction_is_unknown():
    pkts, _ = _parse(S.pcapng([S.frame(5180, *S.DATA, "020000000001", "020000000002", direction=None)]))
    assert pkts[0].direction == "unknown" and pkts[0].freq_mhz == 5180


def test_missing_channel_field_gives_none_freq():
    pkts, _ = _parse(S.pcapng([S.frame(None, *S.BEACON, S.BCAST, "020000000002")]))
    assert pkts[0].freq_mhz is None and pkts[0].direction == "rx"


def test_big_endian_section():
    buf = S.pcapng([S.frame(5180, *S.BEACON, S.BCAST, "020000000003")], big_endian=True)
    pkts, st = _parse(buf)
    assert st.errors == [] and len(pkts) == 1 and pkts[0].freq_mhz == 5180


def test_truncated_block_stops_and_records_error():
    good = S.pcapng([S.frame(5180, *S.BEACON, S.BCAST, "020000000004")] * 3)
    pkts, st = _parse(good[:-10])
    assert len(pkts) == 2
    assert st.errors and "truncated" in st.errors[0]


def test_invalid_block_length_is_reported():
    buf = S.shb() + S.idb() + struct.pack("<II", 6, 7) + b"\x00" * 20
    pkts, st = _parse(buf)
    assert pkts == [] and st.errors


def test_non_radiotap_interface_is_skipped():
    buf = S.shb() + S.idb(linktype=1) + S.epb(b"\x00" * 30)
    pkts, st = _parse(buf)
    assert pkts == [] and st.skipped_non_radiotap == 1


def test_bad_radiotap_header_is_counted():
    buf = S.shb() + S.idb() + S.epb(b"\x00\x00\xff\x00" + b"\x00" * 4)
    pkts, st = _parse(buf)
    assert pkts == [] and st.bad_radiotap == 1


def test_short_80211_frame_keeps_radiotap_fields():
    rt = S.radiotap(5180, "rx")
    pkts, _ = _parse(S.shb() + S.idb() + S.epb(rt + b"\x80\x00"))
    assert pkts[0].freq_mhz == 5180 and pkts[0].fc_type is None


def test_parse_file(tmp_path):
    p = tmp_path / "x.pcapng"
    p.write_bytes(S.pcapng([S.frame(5660, *S.PROBE_REQ, S.BCAST, "020000c00009")]))
    pkts = list(parse_file(str(p)))
    assert len(pkts) == 1 and pkts[0].fc_subtype == 4
