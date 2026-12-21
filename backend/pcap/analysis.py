"""無線ごとの集計・相互確認（heard_by）・判定。

帰属のルール（41番の実測にもとづく）:
- 送信: Mist ベンダー領域が sub_ns=0 で、送信元（addr2）がグループ内の無線の BSSID 範囲にあり、
  周波数がその無線の帯域に入るもの
- 受信: 周波数がグループ内でただ 1 本の無線の主チャネルに一致するもの（一致が無ければ帯域に入るもの）。
  複数の無線に入る場合だけ、Mist の受信マーカーの値で機種を見分けられれば帰属する
  （RX_MARKER_MODELS。41番で京橋の AP47/AP45 で観測した値。通常はグループ分けで重ならない）
- AP 自身のビーコンはキャプチャに入らない。他の無線が受信したビーコンで相互確認する
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .parser import Packet
from .radios import ROLE_COLLISION_ONLY, ROLE_TARGET, Radio

# ---------------------------------------------------------------------------
# 判定基準（定数）
# ---------------------------------------------------------------------------

VERDICT_OK = "ok"
VERDICT_SUSPECT = "suspect"
VERDICT_DEAD = "dead"
VERDICT_UNKNOWN = "unknown"
VERDICT_NOT_MEASURED = "not_measured"
VERDICT_EXCLUDED = "excluded"  # dual-5GHz（衝突回避のみ）の無線

#: ok と判定する最小件数（合計がこれ以上なら ok）
OK_MIN_PACKETS = 1

#: 相互確認で「聞こえるはずの無線（listener）」とみなす条件。
#: 無線は主チャネルの 20MHz でしかビーコンを受信しないため、主チャネルが同じ無線に限る。
#: （帯域の重なりだけで listener にすると、主チャネルの違う無線を数えて赤を誤判定する）
LISTENER_RULE = "same_primary_channel"

#: Mist 受信マーカー（sub_ns=1 のデータ）→ その値を付ける機種（41番の実測）
RX_MARKER_MODELS: dict[str, frozenset[str]] = {
    "0000": frozenset({"AP47"}),
    "ffff": frozenset({"AP45"}),
}

CRITERIA: dict[str, Any] = {
    "ok": f"total >= {OK_MIN_PACKETS}",
    "suspect": "total == 0 and (no listener in other groups, or heard by a listener)",
    "dead": "total == 0 and listeners exist in other groups and none of them heard this radio's beacons",
    "listener_rule": LISTENER_RULE,
    "unknown": "channel or bandwidth changed between grouping and the end of capture",
    "not_measured": "capture failed, timed out, or the AP was not accepted by Mist",
}

MGMT_SUBTYPES: dict[int, str] = {
    0: "assoc", 1: "assoc", 2: "assoc", 3: "assoc",
    4: "probe_req", 5: "probe_resp", 8: "beacon",
    10: "disassoc", 11: "auth", 12: "deauth", 13: "action", 14: "action",
}
BREAKDOWN_KEYS = (
    "beacon", "probe_req", "probe_resp", "auth", "assoc", "deauth", "disassoc",
    "action", "mgmt_other", "control", "data",
)


def frame_kind(p: Packet) -> str:
    if p.fc_type == 0:
        return MGMT_SUBTYPES.get(p.fc_subtype if p.fc_subtype is not None else -1, "mgmt_other")
    if p.fc_type == 1:
        return "control"
    if p.fc_type == 2:
        return "data"
    return "mgmt_other"


@dataclass
class RadioCount:
    total: int = 0
    tx: int = 0
    rx: int = 0
    retry: int = 0
    breakdown: Counter = field(default_factory=Counter)
    attribution: Counter = field(default_factory=Counter)
    #: 証拠用（52番）: この無線に帰属した最初の送信・受信パケット（ファイルの並び順）
    first_tx: Optional[Packet] = None
    first_rx: Optional[Packet] = None

    def add(self, p: Packet, direction: str, how: str) -> None:
        self.total += 1
        if direction == "tx":
            self.tx += 1
            if self.first_tx is None:
                self.first_tx = p
        else:
            self.rx += 1
            if self.first_rx is None:
                self.first_rx = p
        if p.retry:
            self.retry += 1
        self.breakdown[frame_kind(p)] += 1
        self.attribution[how] += 1

    @property
    def retry_rate(self) -> float:
        return round(self.retry / self.total, 4) if self.total else 0.0


@dataclass
class GroupCounts:
    counts: dict[str, RadioCount]
    #: listener の無線キー -> 受信したビーコンの送信元 MAC の集合
    beacons_heard: dict[str, set[str]]
    unattributed: Counter
    packets: int = 0


def _rx_candidates(radios: list[Radio], freq: Optional[int]) -> tuple[list[Radio], str]:
    """受信の帰属先の候補。radiotap の周波数は受信した無線の主チャネル（41番の実測）なので、
    主チャネルが一致する無線を優先し、無ければ帯域に入る無線を候補にする。"""
    if freq is None:
        return [], ""
    primary = [r for r in radios if r.primary_mhz == freq]
    if primary:
        return primary, "rx_primary"
    return [r for r in radios if r.covers(freq)], "rx_band"


def _tie_break(cands: list[Radio], marker: Optional[str]) -> Optional[Radio]:
    models = RX_MARKER_MODELS.get(marker or "")
    if not models:
        return None
    hit = [r for r in cands if r.model in models]
    return hit[0] if len(hit) == 1 else None


def count_group(packets: Iterable[Packet], radios: list[Radio]) -> GroupCounts:
    """1 つのキャプチャ（= 1 グループ）のパケットを無線ごとに集計する。"""
    counts = {r.key: RadioCount() for r in radios}
    heard: dict[str, set[str]] = {r.key: set() for r in radios}
    unattr: Counter = Counter()
    n = 0
    for p in packets:
        n += 1
        who: Optional[Radio] = None
        how = ""
        if p.direction == "tx":
            own = [r for r in radios if r.owns_bssid(p.addr2) and (p.freq_mhz is None or r.covers(p.freq_mhz))]
            if own:
                who, how = own[0], "tx_own_bssid"
            else:
                unattr["tx_unmatched"] += 1
                continue
            counts[who.key].add(p, "tx", how)
            continue
        cands, basis = _rx_candidates(radios, p.freq_mhz)
        if len(cands) == 1:
            who, how = cands[0], basis
        elif len(cands) > 1:
            who = _tie_break(cands, p.rx_marker)
            if who is None:
                unattr["rx_ambiguous"] += 1
                continue
            how = basis + "_model_marker"
        else:
            unattr["rx_unknown_freq"] += 1
            continue
        counts[who.key].add(p, "rx", how)
        if p.fc_type == 0 and p.fc_subtype == 8 and p.addr2:
            heard[who.key].add(p.addr2)
    return GroupCounts(counts=counts, beacons_heard=heard, unattributed=unattr, packets=n)


@dataclass
class GroupInput:
    index: int
    radios: list[Radio]
    counts: Optional[GroupCounts]  # None = 未計測（失敗）
    measured_ap_macs: set[str] = field(default_factory=set)


def _is_listener(listener: Radio, target: Radio) -> bool:
    return listener.key != target.key and listener.ap_mac != target.ap_mac and listener.channel == target.channel


# 判定理由はコード（と件数）で保存し、画面で ja/en の文にする。形式は "code" または "code:N"
REASON_DUAL5_EXCLUDED = "dual5_excluded"            # dual-5GHz の 2 本目（グループ分けと帰属にだけ使う）
REASON_NOT_CAPTURED = "not_captured"                # そのグループ／AP のキャプチャ・取得に失敗した
REASON_CHANNEL_CHANGED = "channel_changed"          # 実行中にチャネルか帯域が変わった
REASON_FRAMES = "frames"                            # N 件のフレームがあった
REASON_NO_LISTENER = "zero_frames_no_listener"      # 0 件。同じ主チャネルの聞き手が他のグループにいない
REASON_HEARD_BY = "zero_frames_heard_by"            # 0 件。他のグループの N 本の無線がビーコンを受信した
REASON_NOT_HEARD_BY = "zero_frames_not_heard_by"    # 0 件。他のグループの聞き手 N 本の誰も受信していない
REASON_CODES = (REASON_DUAL5_EXCLUDED, REASON_NOT_CAPTURED, REASON_CHANNEL_CHANGED, REASON_FRAMES,
                REASON_NO_LISTENER, REASON_HEARD_BY, REASON_NOT_HEARD_BY)


def reason_code(code: str, n: Optional[int] = None) -> str:
    return code if n is None else f"{code}:{n}"


def parse_reason(reason: Optional[str]) -> tuple[Optional[str], Optional[int]]:
    """保存済みの理由を (コード, 件数) にする。古い英語の文はコードが無いので (None, None)。"""
    if not reason:
        return None, None
    code, _, num = reason.partition(":")
    if code not in REASON_CODES:
        return None, None
    if not num:
        return code, None
    return (code, int(num)) if num.isdigit() else (None, None)


def judge(groups: list[GroupInput], changed_radio_keys: Optional[set[str]] = None) -> list[dict[str, Any]]:
    """全グループの集計から、無線ごとの行（判定付き）を作る。"""
    changed = changed_radio_keys or set()
    # 計測できた無線（listener 候補）
    measured: list[tuple[int, Radio]] = []
    for g in groups:
        if g.counts is None:
            continue
        for r in g.radios:
            if r.ap_mac in g.measured_ap_macs and r.key not in changed:
                measured.append((g.index, r))
    rows: list[dict[str, Any]] = []
    for g in groups:
        for r in g.radios:
            rc = g.counts.counts.get(r.key) if g.counts else None
            # heard_by: 他のグループで、この無線の BSSID のビーコンを受信した無線
            heard_by: list[dict[str, Any]] = []
            listeners: list[dict[str, Any]] = []
            for og in groups:
                if og.index == g.index or og.counts is None:
                    continue
                for lr in og.radios:
                    if lr.ap_mac == r.ap_mac:
                        continue
                    srcs = og.counts.beacons_heard.get(lr.key) or set()
                    n_heard = sum(1 for s in srcs if r.owns_bssid(s))
                    if n_heard:
                        heard_by.append({"ap_mac": lr.ap_mac, "ap_name": lr.ap_name, "radio": lr.radio,
                                         "channel": lr.channel, "group": og.index})
            for gi, lr in measured:
                if gi != g.index and _is_listener(lr, r):
                    listeners.append({"ap_mac": lr.ap_mac, "ap_name": lr.ap_name, "radio": lr.radio,
                                      "channel": lr.channel, "group": gi})
            total = rc.total if rc else 0
            if r.role == ROLE_COLLISION_ONLY:
                verdict, reason = VERDICT_EXCLUDED, reason_code(REASON_DUAL5_EXCLUDED)
            elif g.counts is None or r.ap_mac not in g.measured_ap_macs:
                verdict, reason = VERDICT_NOT_MEASURED, reason_code(REASON_NOT_CAPTURED)
            elif r.key in changed:
                verdict, reason = VERDICT_UNKNOWN, reason_code(REASON_CHANNEL_CHANGED)
            elif total >= OK_MIN_PACKETS:
                verdict, reason = VERDICT_OK, reason_code(REASON_FRAMES, total)
            elif not listeners:
                verdict, reason = VERDICT_SUSPECT, reason_code(REASON_NO_LISTENER)
            elif heard_by:
                verdict, reason = VERDICT_SUSPECT, reason_code(REASON_HEARD_BY, len(heard_by))
            else:
                verdict, reason = VERDICT_DEAD, reason_code(REASON_NOT_HEARD_BY, len(listeners))
            rows.append({
                "group": g.index,
                "ap_mac": r.ap_mac,
                "ap_name": r.ap_name,
                "model": r.model,
                "radio": r.radio,
                "role": r.role,
                "channel": r.channel,
                "bandwidth": r.bandwidth,
                "total": total,
                "tx": rc.tx if rc else 0,
                "rx": rc.rx if rc else 0,
                "breakdown": {k: (rc.breakdown.get(k, 0) if rc else 0) for k in BREAKDOWN_KEYS},
                "retry": rc.retry if rc else 0,
                "retry_rate": rc.retry_rate if rc else 0.0,
                "attribution": dict(rc.attribution) if rc else {},
                "heard_by": heard_by,
                "listeners": listeners,
                "verdict": verdict,
                "verdict_reason": reason,
            })
    rows.sort(key=lambda x: (x["role"] != ROLE_TARGET, x["ap_name"], x["ap_mac"], x["radio"]))
    return rows
