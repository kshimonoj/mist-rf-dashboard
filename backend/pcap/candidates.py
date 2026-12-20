"""要件2の候補出し: 指定した時間帯に 5GHz の接続端末が「ずっとゼロ」だった AP。

- 時間帯を 10 分のバケットに分ける
- バケットに「収集があった」かどうかは、その AP の ap_metrics の行（オンラインで取れていた証拠）で判断する
- 収集があったバケットで、client_metrics にその AP の band=5 の行が無ければ、5GHz の端末数は 0 とみなす
  （client_metrics は端末がいない時刻の行を作らないため）
- ただし、サイト内のどの AP にも端末の行（帯域を問わない）が無いバケットは、端末の収集が止まっていた可能性が
  あるので「収集なし」とする
- 収集のあったバケットがすべて 0 → candidate。収集のあったバケットが半分未満 → unknown（候補に自動で入れない）

DB に依存しない純粋関数（judge_candidates）と、DB から行を集める関数（load_candidates）に分ける。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable, Optional

BUCKET_MINUTES = 10
#: client_metrics.band の 5GHz の値（収集時に "5" で保存している）
BAND_5_VALUES = ("5",)
#: ap_metrics.status のうち「オンラインで取れていた」とみなす値
ONLINE_STATUSES = ("connected",)

VERDICT_CANDIDATE = "candidate"
VERDICT_NOT_CANDIDATE = "not_candidate"
VERDICT_UNKNOWN = "unknown"


@dataclass(frozen=True)
class ApSample:
    """ap_metrics の 1 行（必要な列だけ）。timestamp は UTC の naive datetime。"""
    ap_mac: str
    ap_name: Optional[str]
    timestamp: datetime
    status: Optional[str]


@dataclass(frozen=True)
class ClientSample:
    """client_metrics の 1 行（必要な列だけ）。"""
    ap_mac: str
    timestamp: datetime
    band: Optional[str]
    client_mac: str


def bucket_count(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds() // (BUCKET_MINUTES * 60))


def elapsed_bucket_count(start: datetime, end: datetime, now: Optional[datetime]) -> int:
    """判定の分母。now 以降に始まるバケット（まだ来ていない時間）は数えない。"""
    total = bucket_count(start, end)
    if now is None or now >= end:
        return total
    if now <= start:
        return 0
    size = BUCKET_MINUTES * 60
    return min(total, -(-int((now - start).total_seconds()) // size))  # 始まっているバケット数（切り上げ）


def _bucket(ts: datetime, start: datetime) -> int:
    return int((ts - start).total_seconds() // (BUCKET_MINUTES * 60))


def judge_candidates(
    start: datetime,
    end: datetime,
    ap_samples: Iterable[ApSample],
    client_samples: Iterable[ClientSample],
    known_aps: Optional[dict[str, Optional[str]]] = None,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """AP ごとに判定する。known_aps（mac → 名前）は、期間中に行が 1 つも無い AP も unknown として出すため。

    now を渡すと、まだ来ていないバケットを分母から外す（現在の時間を含む範囲でも判定できるように）。
    """
    total = elapsed_bucket_count(start, end, now)
    names: dict[str, Optional[str]] = dict(known_aps or {})
    collected: dict[str, set[int]] = defaultdict(set)
    for s in ap_samples:
        if not (start <= s.timestamp < end):
            continue
        if s.ap_name:
            names[s.ap_mac] = s.ap_name
        else:
            names.setdefault(s.ap_mac, None)
        if (s.status or "") in ONLINE_STATUSES:
            collected[s.ap_mac].add(_bucket(s.timestamp, start))

    # バケットごとの 5GHz 端末数 = そのバケット内の各収集時刻の端末数の最大値
    # サイト内のどの AP にも端末の行（帯域を問わない）が無いバケットは、端末の収集が止まっていた可能性が
    # あるので「収集なし」とする（0 台とはみなさない）
    site_buckets: set[int] = set()
    per_poll: dict[tuple[str, datetime], set[str]] = defaultdict(set)
    for c in client_samples:
        if not (start <= c.timestamp < end):
            continue
        site_buckets.add(_bucket(c.timestamp, start))
        if (c.band or "") not in BAND_5_VALUES:
            continue
        per_poll[(c.ap_mac, c.timestamp)].add(c.client_mac)
    clients: dict[str, dict[int, int]] = defaultdict(dict)
    for (mac, ts), macs in per_poll.items():
        b = _bucket(ts, start)
        clients[mac][b] = max(clients[mac].get(b, 0), len(macs))

    items = []
    for mac in sorted(names):
        got = collected.get(mac, set()) & site_buckets
        # 収集のあったバケットの端末数（行が無ければ 0）
        counts = [clients.get(mac, {}).get(b, 0) for b in got]
        max_clients = max(counts) if counts else None
        if total == 0 or len(got) * 2 < total:
            verdict = VERDICT_UNKNOWN
        elif max_clients == 0:
            verdict = VERDICT_CANDIDATE
        else:
            verdict = VERDICT_NOT_CANDIDATE
        items.append({
            "ap_mac": mac,
            "ap_name": names.get(mac),
            "verdict": verdict,
            "collected_buckets": len(got),
            "total_buckets": total,
            "max_clients_5g": max_clients,
        })
    order = {VERDICT_CANDIDATE: 0, VERDICT_UNKNOWN: 1, VERDICT_NOT_CANDIDATE: 2}
    items.sort(key=lambda x: (order[x["verdict"]], x["ap_name"] or "", x["ap_mac"]))
    return items


def load_candidates(db, site_id: str, start: datetime, end: datetime, known_since: datetime,
                    now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """DB から期間内の行を集めて judge_candidates に渡す。known_since 以降にサイトで見えた AP は、行が無くても出す。"""
    from models import ApMetrics, ClientMetrics

    known: dict[str, Optional[str]] = {}
    for mac, name in (db.query(ApMetrics.mac, ApMetrics.ap_name)
                      .filter(ApMetrics.site_id == site_id, ApMetrics.timestamp >= known_since)
                      .distinct().all()):
        if mac:
            known[mac] = name or known.get(mac)
    ap_rows = (db.query(ApMetrics.mac, ApMetrics.ap_name, ApMetrics.timestamp, ApMetrics.status)
               .filter(ApMetrics.site_id == site_id, ApMetrics.timestamp >= start, ApMetrics.timestamp < end)
               .all())
    cl_rows = (db.query(ClientMetrics.ap_mac, ClientMetrics.timestamp, ClientMetrics.band, ClientMetrics.mac)
               .filter(ClientMetrics.site_id == site_id, ClientMetrics.timestamp >= start,
                       ClientMetrics.timestamp < end)
               .all())
    return judge_candidates(
        start, end,
        [ApSample(m, n, t, s) for m, n, t, s in ap_rows if m and t],
        [ClientSample(a, t, b, c) for a, t, b, c in cl_rows if a and t and c],
        known,
        now=now,
    )


def hour_floor(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def window_limits(now: datetime) -> tuple[datetime, datetime]:
    """選べる範囲（UTC naive）: 現在の時間の終わり（切り上げ）から 24 時間前まで。"""
    upper = hour_floor(now) + (timedelta(hours=1) if now != hour_floor(now) else timedelta(0))
    return upper - timedelta(hours=24), upper
