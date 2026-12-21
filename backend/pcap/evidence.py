"""合格した判定の証拠（52番）: AP ごとに、実際に取れたパケット 1 件を文字で残す。

選び方:
- 本キャプチャ（capture）/ 取り直し（recapture）: その AP の送信（Mist ベンダー領域 sub_ns=0 かつ自分の BSSID）を優先し、
  無ければその AP に帰属した受信を使う。どちらかを pick に記録する
- ビーコン確認（beacon_check）: 他の AP のスキャン無線で聞こえた、その AP の最初のビーコン
- 0 件・確認不可・検出（none）: 「パケットなし」
パケットの中身（時刻・アドレス・種類など）は、pcapng の中に実在するものをそのまま写す。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from . import store
from .analysis import RadioCount, frame_kind
from .parser import Packet

KIND_CAPTURE = "capture"
KIND_RECAPTURE = "recapture"
KIND_BEACON = "beacon_check"
KIND_NONE = "none"
KINDS = frozenset({KIND_CAPTURE, KIND_RECAPTURE, KIND_BEACON, KIND_NONE})

PICK_TX = "tx"
PICK_RX = "rx"
PICK_BEACON = "beacon"
PICKS = frozenset({PICK_TX, PICK_RX, PICK_BEACON})


def freq_to_channel(freq: Optional[int]) -> Optional[int]:
    if freq is None:
        return None
    if freq == 2484:
        return 14
    if 2412 <= freq <= 2472:
        return (freq - 2407) // 5
    if 5000 <= freq <= 5900:
        return (freq - 5000) // 5
    if 5955 <= freq <= 7115:
        return (freq - 5950) // 5
    return None


def addresses(p: Packet) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """(送信元, 宛先, BSSID)。802.11 の ToDS/FromDS でアドレスの意味が変わる。制御フレームは BSSID なし。"""
    if p.fc_type == 1:
        return p.addr2, p.addr1, None
    if p.to_ds and p.from_ds:
        return p.addr4, p.addr3, None
    if p.to_ds:
        return p.addr2, p.addr3, p.addr1
    if p.from_ds:
        return p.addr3, p.addr1, p.addr2
    return p.addr2, p.addr1, p.addr3


def packet_fields(p: Packet) -> dict[str, Any]:
    src, dst, bssid = addresses(p)
    return {
        "ts_us": p.ts_us, "direction": p.direction, "frame_kind": frame_kind(p),
        "fc_type": p.fc_type, "fc_subtype": p.fc_subtype,
        "src_mac": src, "dst_mac": dst, "bssid": bssid,
        "freq_mhz": p.freq_mhz, "channel": freq_to_channel(p.freq_mhz),
        "signal_dbm": p.signal_dbm, "retry": bool(p.retry), "length": p.length, "pkt_index": p.index,
    }


def pick_from_count(rc: Optional[RadioCount]) -> Optional[tuple[str, Packet]]:
    """送信を優先し、無ければ受信。"""
    if rc is None:
        return None
    if rc.first_tx is not None:
        return PICK_TX, rc.first_tx
    if rc.first_rx is not None:
        return PICK_RX, rc.first_rx
    return None


def first_target_beacon(packets: Iterable[Packet], target_radio_mac: str) -> Optional[Packet]:
    """対象の BSSID（無線 MAC の最後の 1 桁だけ違う）の最初のビーコン。"""
    pfx = (target_radio_mac or "")[:11]
    if not pfx:
        return None
    for p in packets:
        if p.fc_type == 0 and p.fc_subtype == 8 and p.addr2 and p.addr2[:11] == pfx:
            return p
    return None


_PACKET_COLS = ("ts_us", "direction", "frame_kind", "fc_type", "fc_subtype", "src_mac", "dst_mac", "bssid", "freq_mhz",
                "channel", "signal_dbm", "retry", "length", "pkt_index")


def make_item(ap_mac: str, ap_name: str, kind: str, *, pick: Optional[str] = None, packet: Optional[Packet] = None,
              run_id: Optional[str] = None, listeners: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    item: dict[str, Any] = {"ap_mac": ap_mac, "ap_name": ap_name, "kind": kind if packet is not None else KIND_NONE,
                            "pick": pick if packet is not None else None,
                            "run_id": run_id if packet is not None else None,
                            "listeners": listeners if (packet is not None and kind == KIND_BEACON) else []}
    item.update(packet_fields(packet) if packet is not None else {k: None for k in _PACKET_COLS})
    if packet is not None and pick in (PICK_TX, PICK_RX):
        item["direction"] = pick  # 帰属した向き（radiotap に Mist の名前空間が無いパケットは、パケット自体の向きが unknown）
    elif packet is not None and pick == PICK_BEACON:
        item["direction"] = PICK_RX  # 聞き手が受信した
    item["retry"] = bool(item.get("retry"))
    return item


def from_count(ap_mac: str, ap_name: str, kind: str, rc: Optional[RadioCount], run_id: Optional[str]) -> dict[str, Any]:
    picked = pick_from_count(rc)
    if picked is None:
        return make_item(ap_mac, ap_name, KIND_NONE)
    return make_item(ap_mac, ap_name, kind, pick=picked[0], packet=picked[1], run_id=run_id)


def from_beacon(ap_mac: str, ap_name: str, packet: Optional[Packet], run_id: Optional[str],
                listeners: list[dict[str, Any]]) -> dict[str, Any]:
    if packet is None:
        return make_item(ap_mac, ap_name, KIND_NONE)
    return make_item(ap_mac, ap_name, KIND_BEACON, pick=PICK_BEACON, packet=packet, run_id=run_id,
                     listeners=listeners)


# ---------------------------------------------------------------------------
# 保存
# ---------------------------------------------------------------------------

_COLS = ("ap_mac", "ap_name", "kind", "pick", "run_id", "ts_us", "direction", "frame_kind", "fc_type", "fc_subtype",
         "src_mac", "dst_mac", "bssid", "freq_mhz", "channel", "signal_dbm", "length", "pkt_index")


def save(loop_id: str, cycle_no: int, items: list[dict[str, Any]]) -> None:
    """周回の証拠を保存する（同じ周回の分は置き換える）。"""
    from models import PcapLoopEvidence
    db = store.session()
    try:
        db.query(PcapLoopEvidence).filter(PcapLoopEvidence.loop_id == loop_id,
                                          PcapLoopEvidence.cycle_no == cycle_no).delete(synchronize_session=False)
        for it in items:
            row = PcapLoopEvidence(loop_id=loop_id, cycle_no=cycle_no, retry=1 if it.get("retry") else 0,
                                   listeners=store.dumps(it.get("listeners") or []),
                                   **{c: it.get(c) for c in _COLS})
            db.add(row)
        db.commit()
    finally:
        db.close()


def row_to_dict(r: Any) -> dict[str, Any]:
    out = {c: getattr(r, c) for c in _COLS}
    out["retry"] = bool(r.retry)
    out["listeners"] = store.loads(r.listeners, [])
    return out
