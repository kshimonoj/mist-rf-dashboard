"""pcap の DB 保存・ファイル配置・ローテート。

ローテートは ``scheduler.rotate_logs`` とは独立（対象は PCAP_DIR 配下だけ）。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

PCAP_DIR = os.getenv("PCAP_DIR", "/app/data/pcaps")
RETENTION_DAYS = int(os.getenv("PCAP_RETENTION_DAYS", "7"))
MAX_TOTAL_BYTES = int(os.getenv("PCAP_MAX_TOTAL_BYTES", str(2 * 1024 ** 3)))

ACTIVE_STATUSES = ("queued", "running")

_UUID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")
_HEX_RE = re.compile(r"^[0-9a-f]{32}$")

_session_factory: Optional[Callable[[], Any]] = None


def set_session_factory(factory: Optional[Callable[[], Any]]) -> None:
    """テスト用: DB セッションの作り方を差し替える。"""
    global _session_factory
    _session_factory = factory


def session():
    if _session_factory is not None:
        return _session_factory()
    from database import SessionLocal
    return SessionLocal()


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def safe_id(value: str, kind: str = "uuid") -> str:
    """パスに使う ID を検証する（パストラバーサル対策）。"""
    v = value or ""
    if kind == "run" and _HEX_RE.match(v):
        return v
    if kind == "uuid" and _UUID_RE.match(v):
        return v
    raise ValueError(f"invalid {kind} id")


def run_dir(site_id: str, run_id: str, base: Optional[str] = None) -> str:
    return os.path.join(base or PCAP_DIR, safe_id(site_id), safe_id(run_id, "run"))


def capture_path(site_id: str, run_id: str, capture_id: str, base: Optional[str] = None) -> str:
    return os.path.join(run_dir(site_id, run_id, base), f"{safe_id(capture_id)}.pcapng")


def dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)


def loads(v: Optional[str], default: Any = None) -> Any:
    if not v:
        return default
    try:
        return json.loads(v)
    except ValueError:
        return default


# ---------------------------------------------------------------------------
# 更新ヘルパー（各呼び出しで独立したセッションを使う。スレッドから呼ばれる）
# ---------------------------------------------------------------------------


def update_run(run_id: str, **fields: Any) -> None:
    from models import PcapRun
    db = session()
    try:
        row = db.query(PcapRun).filter(PcapRun.id == run_id).first()
        if row is None:
            return
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()
    finally:
        db.close()


def update_group(run_id: str, group_index: int, **fields: Any) -> None:
    from models import PcapGroup
    db = session()
    try:
        row = (db.query(PcapGroup)
               .filter(PcapGroup.run_id == run_id, PcapGroup.group_index == group_index).first())
        if row is None:
            return
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()
    finally:
        db.close()


def save_rows(run_id: str, rows: list[dict[str, Any]]) -> None:
    from models import PcapRadioCount
    db = session()
    try:
        db.query(PcapRadioCount).filter(PcapRadioCount.run_id == run_id).delete(synchronize_session=False)
        for r in rows:
            db.add(PcapRadioCount(
                run_id=run_id, group_index=r["group"], ap_mac=r["ap_mac"], ap_name=r["ap_name"],
                model=r["model"], radio=r["radio"], role=r["role"], channel=r["channel"],
                bandwidth=r["bandwidth"], total=r["total"], tx=r["tx"], rx=r["rx"],
                breakdown=dumps(r["breakdown"]), retry=r["retry"], retry_rate=r["retry_rate"],
                attribution=dumps(r["attribution"]), heard_by=dumps(r["heard_by"]),
                listeners=dumps(r["listeners"]), verdict=r["verdict"], verdict_reason=r["verdict_reason"],
            ))
        db.commit()
    finally:
        db.close()


def delete_run_data(run_id: str, base: Optional[str] = None) -> bool:
    """run の pcapng と DB 行をまとめて削除する。"""
    from models import PcapGroup, PcapRadioCount, PcapRun
    db = session()
    try:
        row = db.query(PcapRun).filter(PcapRun.id == run_id).first()
        if row is None:
            return False
        try:
            d = run_dir(row.site_id, row.id, base)
            if os.path.isdir(d):
                shutil.rmtree(d)
        except ValueError:
            pass
        db.query(PcapRadioCount).filter(PcapRadioCount.run_id == run_id).delete(synchronize_session=False)
        db.query(PcapGroup).filter(PcapGroup.run_id == run_id).delete(synchronize_session=False)
        db.delete(row)
        db.commit()
        return True
    finally:
        db.close()


def _dir_bytes(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def rotate(base: Optional[str] = None, retention_days: Optional[int] = None,
           max_total_bytes: Optional[int] = None, now: Optional[datetime] = None) -> list[str]:
    """古い run を削除する（日数、または PCAP_DIR の合計容量の上限）。実行中の run は消さない。"""
    from models import PcapRun
    base = base or PCAP_DIR
    days = RETENTION_DAYS if retention_days is None else retention_days
    cap = MAX_TOTAL_BYTES if max_total_bytes is None else max_total_bytes
    cutoff = (now or now_utc()) - timedelta(days=days)
    db = session()
    try:
        runs = (db.query(PcapRun).filter(~PcapRun.status.in_(ACTIVE_STATUSES))
                .order_by(PcapRun.created_at.asc(), PcapRun.id.asc()).all())
        candidates = [(r.id, r.site_id, r.created_at) for r in runs]
    finally:
        db.close()
    deleted: list[str] = []
    for run_id, _site, created in candidates:
        if created is not None and created < cutoff:
            if delete_run_data(run_id, base):
                deleted.append(run_id)
    remaining = [c for c in candidates if c[0] not in deleted]
    total = _dir_bytes(base) if os.path.isdir(base) else 0
    for run_id, site_id, _created in remaining:
        if total <= cap:
            break
        try:
            size = _dir_bytes(run_dir(site_id, run_id, base))
        except ValueError:
            size = 0
        if delete_run_data(run_id, base):
            deleted.append(run_id)
            total -= size
    if deleted:
        logger.info(f"[PCAP-ROTATE] deleted {len(deleted)} run(s); total={total} bytes cap={cap}")
    return deleted
