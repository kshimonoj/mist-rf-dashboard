"""機能の一覧・切り替え API（51番）。設定の一部なので、機能の有効・無効に関係なく常に使える。

- GET  /api/features            一覧（機能・使う収集・収集の間隔・管理パスワードの状態）
- PUT  /api/features/{feature}  切り替え（書き込み操作。管理パスワードが有効なら X-Settings-Key が要る）

切り替えは DB に保存し、その場でスケジューラのジョブを付け直す（再起動不要）。
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import admin_auth
import features
import scheduler as sched_module
from admin_auth import require_admin
from database import SessionLocal
from utils import fmt_dt

router = APIRouter(prefix="/api/features")
logger = logging.getLogger(__name__)

#: テストで差し替える
session_factory = SessionLocal


class FeatureToggle(BaseModel):
    enabled: bool


def _intervals() -> dict[str, Any]:
    """収集ごとの間隔（画面の説明文に使う）。"""
    hourly = (
        {"kind": "interval", "minutes": sched_module._log_interval_minutes}
        if sched_module._log_interval_overridden else {"kind": "hourly"}
    )
    return {
        "ap_stats": {"kind": "interval", "seconds": sched_module._polling_interval_seconds},
        "client_stats": {"kind": "interval", "seconds": sched_module._client_polling_interval_seconds},
        "ap_metrics_log": hourly,
        "client_log": hourly,
        "floormap_log": hourly,
        "sle_log": hourly,
        "ap_events": hourly,
        "rf_neighbors": {"kind": "daily", "time": "04:30"},
        "insights_analysis": {"kind": "hourly"},
    }


def _payload() -> dict[str, Any]:
    snap = features.snapshot()
    for f in snap["features"]:
        f["updated_at"] = fmt_dt(f["updated_at"]) if f["updated_at"] else None
    snap["decided_at"] = fmt_dt(snap["decided_at"]) if snap["decided_at"] else None
    intervals = _intervals()
    for cid, c in snap["collections"].items():
        c["schedule"] = intervals.get(cid)
    snap["running_jobs"] = sorted(
        j.id for j in sched_module.scheduler.get_jobs()
    ) if sched_module.scheduler.running else []
    snap["admin"] = admin_auth.status()
    return snap


@router.get("")
def list_features() -> dict[str, Any]:
    return _payload()


@router.put("/{feature}", dependencies=[Depends(require_admin)])
def toggle_feature(feature: str, body: FeatureToggle) -> dict[str, Any]:
    if feature not in features.FEATURES:
        raise HTTPException(status_code=404, detail={"code": "feature_unknown", "message": f"不明な機能です: {feature}"})
    was = features.is_enabled(feature)
    if was == body.enabled:
        # 状態は同じでも、ジョブを付け直す（前回の同期が失敗していたときに、再起動なしで直せるように。冪等）
        return {**_payload(), "changed": False, "jobs": sched_module.sync_jobs()}
    if feature == "radiocheck":
        # キャプチャ・ループの開始と同じロックの中で確かめて切り替える（確認と切り替えの間に開始されないように）
        from routers import pcap
        with pcap._LOCK:
            if not body.enabled:
                reason = pcap.busy_reason()
                if reason is not None:
                    raise HTTPException(status_code=409, detail={
                        **reason, "code": "feature_busy", "reason": reason["code"], "feature": feature})
            features.set_enabled(session_factory, feature, body.enabled)
    else:
        features.set_enabled(session_factory, feature, body.enabled)
    jobs = sched_module.sync_jobs()
    return {**_payload(), "changed": True, "jobs": jobs}
