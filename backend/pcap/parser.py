"""pcapng（SHB/IDB/EPB/SPB）+ radiotap + 802.11 ヘッダの読み取り。依存なし。

Mist の radiotap キャプチャで確認した事実（41番）:
- IDB は 1 つで、AP を示すメタデータは無い（linktype 127 = radiotap）
- radiotap に Mist のベンダー名前空間（OUI 5c:5b:35）があり、
  sub_ns=0 は AP 自身の送信、sub_ns=1 は受信を表す
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Iterator, Optional

LINKTYPE_RADIOTAP = 127
MIST_OUI = "5c5b35"
MIST_SUBNS_TX = 0
MIST_SUBNS_RX = 1

_SHB = 0x0A0D0D0A
_IDB = 0x00000001
_SPB = 0x00000003
_EPB = 0x00000006

#: radiotap の標準フィールド: bit -> (アラインメント, サイズ)
_RT_FIELDS: dict[int, tuple[int, int]] = {
    0: (8, 8), 1: (1, 1), 2: (1, 1), 3: (2, 4), 4: (2, 2), 5: (1, 1), 6: (1, 1),
    7: (2, 2), 8: (2, 2), 9: (2, 2), 10: (1, 1), 11: (1, 1), 12: (1, 1), 13: (1, 1),
    14: (2, 2), 15: (2, 2), 16: (1, 1), 17: (1, 1), 18: (1, 3), 19: (1, 3),
    20: (4, 8), 21: (2, 12), 22: (8, 12), 23: (2, 12), 24: (2, 6), 25: (2, 4),
    26: (1, 1), 27: (2, 4), 28: (2, 2),
}


@dataclass(frozen=True)
class Packet:
    freq_mhz: Optional[int]
    direction: str  # "tx" | "rx" | "unknown"
    fc_type: Optional[int]  # 0=mgmt 1=ctrl 2=data
    fc_subtype: Optional[int]
    retry: bool
    addr1: Optional[str]
    addr2: Optional[str]
    addr3: Optional[str]
    #: Mist 受信マーカー（sub_ns=1 のデータの hex）。同じ帯域の無線を機種で分けるときだけ使う
    rx_marker: Optional[str] = None


@dataclass
class ParseStats:
    blocks: int = 0
    packets: int = 0
    skipped_non_radiotap: int = 0
    bad_radiotap: int = 0
    errors: list[str] = field(default_factory=list)


def _parse_radiotap(pkt: bytes) -> Optional[tuple[int, Optional[int], str, Optional[str]]]:
    """(radiotap 長, 周波数, direction, rx_marker) を返す。読めなければ None。"""
    if len(pkt) < 8:
        return None
    _ver, _pad, rlen = struct.unpack_from("<BBH", pkt, 0)
    if rlen < 8 or rlen > len(pkt):
        return None
    words: list[int] = []
    i = 4
    while True:
        if i + 4 > rlen:
            return None
        w = struct.unpack_from("<I", pkt, i)[0]
        words.append(w)
        i += 4
        if not (w & 0x80000000):
            break
    off = i
    freq: Optional[int] = None
    direction = "unknown"
    marker: Optional[str] = None
    in_rt = True
    rt_word_index = 0
    for w in words:
        if in_rt:
            for bit in range(29):
                if not (w >> bit) & 1:
                    continue
                spec = _RT_FIELDS.get(bit) if rt_word_index == 0 else None
                if spec is None:
                    # 未知のフィールド: これ以降の位置が分からないので打ち切る
                    return rlen, freq, direction, marker
                al, sz = spec
                off = (off + al - 1) & ~(al - 1)
                if off + sz > rlen:
                    return rlen, freq, direction, marker
                if bit == 3:
                    freq = struct.unpack_from("<H", pkt, off)[0]
                off += sz
            rt_word_index += 1
        if (w >> 30) & 1:
            # ベンダー名前空間: ヘッダ（OUI 3, sub_ns 1, skip_length 2）はデータ側にある
            off = (off + 1) & ~1
            if off + 6 > rlen:
                return rlen, freq, direction, marker
            oui = pkt[off:off + 3].hex()
            sub = pkt[off + 3]
            skip = struct.unpack_from("<H", pkt, off + 4)[0]
            data = pkt[off + 6:off + 6 + skip]
            if oui == MIST_OUI:
                if sub == MIST_SUBNS_TX:
                    direction = "tx"
                elif sub == MIST_SUBNS_RX:
                    direction = "rx"
                    marker = data.hex()
            off += 6 + skip
            in_rt = False
        elif (w >> 29) & 1:
            in_rt = True
            rt_word_index = 0
    return rlen, freq, direction, marker


def _mac(b: bytes) -> str:
    return b.hex()


def parse_packet(data: bytes) -> Optional[Packet]:
    rt = _parse_radiotap(data)
    if rt is None:
        return None
    rlen, freq, direction, marker = rt
    f = data[rlen:]
    if len(f) < 10:
        return Packet(freq, direction, None, None, False, None, None, None, marker)
    fc = struct.unpack_from("<H", f, 0)[0]
    ftype = (fc >> 2) & 3
    sub = (fc >> 4) & 0xF
    flags = fc >> 8
    return Packet(
        freq_mhz=freq,
        direction=direction,
        fc_type=ftype,
        fc_subtype=sub,
        retry=bool(flags & 0x08),
        addr1=_mac(f[4:10]),
        addr2=_mac(f[10:16]) if len(f) >= 16 else None,
        addr3=_mac(f[16:22]) if len(f) >= 22 else None,
        rx_marker=marker,
    )


def iter_packets(buf: bytes, stats: Optional[ParseStats] = None) -> Iterator[Packet]:
    """pcapng のバイト列からパケットを順に返す。壊れたブロックに当たったらそこで止め、stats.errors に記録する。"""
    st = stats if stats is not None else ParseStats()
    off = 0
    endian = "<"
    linktypes: list[int] = []
    n = len(buf)
    while off + 12 <= n:
        btype_le = struct.unpack_from("<I", buf, off)[0]
        if btype_le == _SHB:
            bom = buf[off + 8:off + 12]
            if bom == b"\x4d\x3c\x2b\x1a":
                endian = "<"
            elif bom == b"\x1a\x2b\x3c\x4d":
                endian = ">"
            else:
                st.errors.append(f"bad byte-order magic at {off}")
                return
            linktypes = []  # 新しいセクション
        btype, blen = struct.unpack_from(endian + "II", buf, off)
        if blen < 12 or blen % 4 != 0 or off + blen > n:
            st.errors.append(f"truncated or invalid block at {off} (type={btype:#x}, len={blen})")
            return
        body = buf[off + 8:off + blen - 4]
        st.blocks += 1
        if btype == _IDB:
            if len(body) >= 2:
                linktypes.append(struct.unpack_from(endian + "H", body, 0)[0])
        elif btype == _EPB:
            if len(body) < 20:
                st.errors.append(f"short EPB at {off}")
            else:
                ifid, _th, _tl, cap, _orig = struct.unpack_from(endian + "IIIII", body, 0)
                if 20 + cap > len(body):
                    st.errors.append(f"EPB caplen exceeds block at {off}")
                elif ifid >= len(linktypes) or linktypes[ifid] != LINKTYPE_RADIOTAP:
                    st.skipped_non_radiotap += 1
                else:
                    p = parse_packet(body[20:20 + cap])
                    if p is None:
                        st.bad_radiotap += 1
                    else:
                        st.packets += 1
                        yield p
        elif btype == _SPB:
            if linktypes and linktypes[0] == LINKTYPE_RADIOTAP and len(body) >= 4:
                orig = struct.unpack_from(endian + "I", body, 0)[0]
                p = parse_packet(body[4:4 + orig])
                if p is None:
                    st.bad_radiotap += 1
                else:
                    st.packets += 1
                    yield p
        off += blen
    if off != n:
        st.errors.append(f"trailing {n - off} bytes")


def parse_file(path: str, stats: Optional[ParseStats] = None) -> Iterator[Packet]:
    with open(path, "rb") as f:
        buf = f.read()
    yield from iter_packets(buf, stats)
