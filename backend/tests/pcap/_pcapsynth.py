"""合成 pcapng の生成ヘルパー（テスト専用）。

MAC はすべてローカル管理アドレス（02: で始まる）の架空の値を使う。実データは使わない。
"""
from __future__ import annotations

import struct
from typing import Optional

MIST_OUI = bytes.fromhex("5c5b35")
BRCM_OUI = bytes.fromhex("001018")


def mac(s: str) -> bytes:
    return bytes.fromhex(s.replace(":", ""))


def _pad4(b: bytes) -> bytes:
    return b + b"\x00" * ((4 - len(b) % 4) % 4)


def shb(big_endian: bool = False) -> bytes:
    e = ">" if big_endian else "<"
    body = struct.pack(e + "IHHq", 0x1A2B3C4D, 1, 0, -1)
    blen = 12 + len(body)
    return struct.pack(e + "II", 0x0A0D0D0A, blen) + body + struct.pack(e + "I", blen)


def idb(linktype: int = 127, big_endian: bool = False, tsresol: Optional[int] = None) -> bytes:
    e = ">" if big_endian else "<"
    opts = struct.pack(e + "HH", 2, 8) + b"radiotap"
    if tsresol is not None:  # if_tsresol（コード 9）: 1 バイト + 3 バイトのパディング
        opts += struct.pack(e + "HH", 9, 1) + bytes([tsresol]) + b"\x00\x00\x00"
    opts += struct.pack(e + "HH", 0, 0)
    body = struct.pack(e + "HHI", linktype, 0, 512) + opts
    blen = 12 + len(body)
    return struct.pack(e + "II", 1, blen) + body + struct.pack(e + "I", blen)


def epb(data: bytes, ifid: int = 0, big_endian: bool = False, ts: int = 0) -> bytes:
    e = ">" if big_endian else "<"
    body = struct.pack(e + "IIIII", ifid, (ts >> 32) & 0xFFFFFFFF, ts & 0xFFFFFFFF, len(data), len(data)) + _pad4(data)
    blen = 12 + len(body)
    return struct.pack(e + "II", 6, blen) + body + struct.pack(e + "I", blen)


def radiotap(freq: Optional[int], direction: Optional[str] = "rx", marker: bytes = b"\xff\xff",
             broadcom: bool = True, signal: Optional[int] = -60) -> bytes:
    """Mist の実ファイルと同じ並び（標準フィールド → Broadcom 名前空間 → Mist 名前空間）。

    direction: "rx"（sub_ns=1）/ "tx"（sub_ns=0）/ None（Mist 名前空間なし）
    """
    fields = bytearray()
    w0 = 0
    # 標準フィールド: TSFT(0) flags(1) rate(2) channel(3) signal(5) noise(6) antenna(11)
    n_words = 1 + (1 if (broadcom and direction) else 0)
    hdr_len = 4 + 4 * n_words
    def pad_to(n: int) -> None:
        while (hdr_len + len(fields)) % n:
            fields.append(0)
    pad_to(8); fields += struct.pack("<Q", 123456); w0 |= 1 << 0
    fields += b"\x10"; w0 |= 1 << 1
    fields += b"\x0c"; w0 |= 1 << 2
    if freq is not None:
        pad_to(2); fields += struct.pack("<HH", freq, 0x0140); w0 |= 1 << 3
    if signal is not None:
        fields += struct.pack("b", signal); w0 |= 1 << 5
    fields += struct.pack("b", -95); w0 |= 1 << 6
    fields += b"\x00"; w0 |= 1 << 11
    words = []
    if broadcom and direction:
        w0 |= (1 << 30) | (1 << 31)
        pad_to(2); fields += BRCM_OUI + bytes([0]) + struct.pack("<H", 3) + b"\x02\x00\x00"
        w1 = (1 << 30) | 1
        words = [w0, w1]
    elif direction:
        w0 |= 1 << 30
        words = [w0]
    else:
        words = [w0]
    if direction:
        sub = 1 if direction == "rx" else 0
        data = marker if direction == "rx" else b"\x01\x00"
        pad_to(2); fields += MIST_OUI + bytes([sub]) + struct.pack("<H", len(data)) + data
    assert len(words) == n_words
    rlen = 4 + 4 * len(words) + len(fields)
    return struct.pack("<BBH", 0, 0, rlen) + b"".join(struct.pack("<I", w) for w in words) + bytes(fields)


def dot11(ftype: int, subtype: int, a1: str, a2: str, a3: Optional[str] = None, retry: bool = False,
          body: bytes = b"") -> bytes:
    fc = (ftype << 2) | (subtype << 4) | ((0x08 if retry else 0) << 8)
    return struct.pack("<HH", fc, 0) + mac(a1) + mac(a2) + mac(a3 or a2) + b"\x00\x00" + body


def frame(freq: Optional[int], ftype: int, subtype: int, a1: str, a2: str, direction: Optional[str] = "rx",
          retry: bool = False, marker: bytes = b"\xff\xff", broadcom: bool = True,
          signal: Optional[int] = -60) -> bytes:
    return radiotap(freq, direction, marker, broadcom, signal) + dot11(ftype, subtype, a1, a2, retry=retry)


#: 既定のタイムスタンプ（マイクロ秒）: 先頭のパケットがこの値、以降は 1 ミリ秒ずつ進む
TS0 = 1_700_000_000_000_000


def pcapng(frames: list[bytes], big_endian: bool = False, tsresol: Optional[int] = None,
           timestamps: Optional[list[int]] = None) -> bytes:
    """timestamps は各パケットのタイムスタンプ（tsresol の単位。既定はマイクロ秒）。"""
    ts = timestamps or [TS0 + i * 1000 for i in range(len(frames))]
    return shb(big_endian) + idb(127, big_endian, tsresol) + b"".join(
        epb(f, 0, big_endian, t) for f, t in zip(frames, ts))


BCAST = "ffffffffffff"
BEACON = (0, 8)
PROBE_REQ = (0, 4)
PROBE_RESP = (0, 5)
AUTH = (0, 11)
ASSOC_REQ = (0, 0)
DEAUTH = (0, 12)
DISASSOC = (0, 10)
ACTION = (0, 13)
DATA = (2, 0)
QOS_DATA = (2, 8)
CTRL_ACK = (1, 13)
