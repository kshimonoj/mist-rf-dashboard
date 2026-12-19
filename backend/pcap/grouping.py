"""同じグループ内で無線の使用帯域が重ならないように AP をグループに分ける。

- 1 AP の無線（dual-5GHz の衝突回避用も含む）は同じグループに入る
- 決定論的: 無線の数が多い AP、帯域が広い AP、MAC の順に、入れる最初のグループに入れる
- 単独で自分の無線同士が重なる AP（通常ありえない）はそのまま 1 グループに入れる
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .radios import Radio

#: 1 グループあたりの固定のオーバーヘッド（GET/POST/DELETE/GET の往復）の見込み秒数
GROUP_OVERHEAD_SECONDS = 5


@dataclass
class Group:
    index: int
    ap_macs: list[str]
    radios: list[Radio]


def _conflicts(radios: list[Radio], existing: list[Radio]) -> bool:
    return any(a.overlaps(b) for a in radios for b in existing)


def make_groups(radios: Iterable[Radio]) -> list[Group]:
    by_ap: dict[str, list[Radio]] = {}
    for r in radios:
        by_ap.setdefault(r.ap_mac, []).append(r)
    order = sorted(
        by_ap.items(),
        key=lambda kv: (-len(kv[1]), -max(r.bandwidth for r in kv[1]), kv[0]),
    )
    groups: list[Group] = []
    for ap_mac, rs in order:
        rs = sorted(rs, key=lambda r: r.radio)
        for g in groups:
            if not _conflicts(rs, g.radios):
                g.ap_macs.append(ap_mac)
                g.radios.extend(rs)
                break
        else:
            groups.append(Group(index=len(groups), ap_macs=[ap_mac], radios=list(rs)))
    for g in groups:
        g.ap_macs.sort()
        g.radios.sort(key=lambda r: (r.ap_mac, r.radio))
    return groups


def estimate_seconds(n_groups: int, seconds: int) -> int:
    """見込み所要時間 = グループ数 ×（キャプチャ秒数 + 往復の見込み）。既定 10 秒なら 1 グループ 15 秒。

    最後のグループの URL 待ち・ダウンロードは含めない。
    """
    return n_groups * (seconds + GROUP_OVERHEAD_SECONDS)
