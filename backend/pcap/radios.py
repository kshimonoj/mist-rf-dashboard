"""Mist の AP 統計（GET /sites/{site_id}/stats/devices?type=ap）から 5GHz 無線の一覧を作る。

- band_5 の無線: 判定の対象（role="target"）
- band_24 の無線で usage が "5"（dual-5GHz）: 表示・判定の対象外だが、
  グループ分けの衝突回避と受信の帰属には使う（role="collision_only"）
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable, Optional

ROLE_TARGET = "target"
ROLE_COLLISION_ONLY = "collision_only"


def norm_mac(mac: str | None) -> str:
    return (mac or "").replace(":", "").replace("-", "").lower()


def channel_to_mhz(ch: int) -> int:
    return 5000 + 5 * ch


def band_range_mhz(channel: int, bandwidth: Optional[int]) -> tuple[int, int]:
    """5GHz の主チャネルと帯域幅から、使用帯域（下端, 上端）MHz を返す。

    40/80/160MHz は 5GHz の標準のチャネルブロック（36 起点、149 以上は 149 起点）で中心を求める。
    帯域幅が不明・20 以下なら主チャネルの 20MHz とする。
    """
    bw = bandwidth if bandwidth in (40, 80, 160) else 20
    n = bw // 20
    if n == 1:
        center_ch = channel
    else:
        base = 149 if channel >= 149 else 36
        idx = (channel - base) // (4 * n)
        first = base + 4 * n * idx
        center_ch = first + 2 * (n - 1)
    center = channel_to_mhz(center_ch)
    return center - bw // 2, center + bw // 2


@dataclass(frozen=True)
class Radio:
    ap_mac: str
    ap_name: str
    model: str
    radio: str  # "band_5" | "band_24"
    radio_mac: str
    channel: int
    bandwidth: int
    role: str

    @property
    def key(self) -> str:
        return f"{self.ap_mac}/{self.radio}"

    @property
    def primary_mhz(self) -> int:
        return channel_to_mhz(self.channel)

    @property
    def range_mhz(self) -> tuple[int, int]:
        return band_range_mhz(self.channel, self.bandwidth)

    def covers(self, freq_mhz: int) -> bool:
        lo, hi = self.range_mhz
        return lo < freq_mhz < hi

    def overlaps(self, other: "Radio") -> bool:
        a_lo, a_hi = self.range_mhz
        b_lo, b_hi = other.range_mhz
        return a_lo < b_hi and b_lo < a_hi

    def owns_bssid(self, mac: Optional[str]) -> bool:
        """BSSID がこの無線のものか。Mist は無線 MAC の最後の 1 桁（16進）を変えて BSSID を作る。"""
        return bool(mac) and bool(self.radio_mac) and mac[:11] == self.radio_mac[:11]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Radio":
        return cls(
            ap_mac=norm_mac(d["ap_mac"]),
            ap_name=d.get("ap_name") or "",
            model=d.get("model") or "",
            radio=d["radio"],
            radio_mac=norm_mac(d.get("radio_mac")),
            channel=int(d["channel"]),
            bandwidth=int(d.get("bandwidth") or 20),
            role=d.get("role") or ROLE_TARGET,
        )


def radios_from_ap_stats(aps: Iterable[dict[str, Any]], ap_macs: Optional[set[str]] = None) -> list[Radio]:
    """AP 統計から 5GHz 無線を集める。ap_macs を渡すとその AP だけにする。決定論的な順で返す。"""
    out: list[Radio] = []
    for a in aps or []:
        mac = norm_mac(a.get("mac"))
        if not mac or (ap_macs is not None and mac not in ap_macs):
            continue
        rs = a.get("radio_stat") or {}
        for band, role in (("band_5", ROLE_TARGET), ("band_24", ROLE_COLLISION_ONLY)):
            r = rs.get(band) or {}
            if not r or r.get("disabled") or not r.get("channel"):
                continue
            if band == "band_24" and str(r.get("usage")) != "5":
                continue
            ch = int(r["channel"])
            if ch < 32:  # 5GHz 以外のチャネルは無視（防御）
                continue
            out.append(Radio(
                ap_mac=mac,
                ap_name=a.get("name") or mac,
                model=a.get("model") or "",
                radio=band,
                radio_mac=norm_mac(r.get("mac")),
                channel=ch,
                bandwidth=int(r.get("bandwidth") or 20),
                role=role,
            ))
    out.sort(key=lambda r: (r.ap_mac, r.radio))
    return out
