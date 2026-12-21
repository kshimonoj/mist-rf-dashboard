import json
import os
from typing import Any, Optional
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from admin_auth import require_admin
from database import get_db
from models import AppSettings
import scheduler as sched_module

router = APIRouter()

_current_polling: int = int(os.getenv("POLLING_INTERVAL_SECONDS", "300"))
_current_log_minutes: int = 60
_current_retention_days: int = 30
_current_timezone: str = "Asia/Tokyo"
_monitored_site_ids: list[str] = []
_current_client_polling: int = 600
_current_metrics_retention: int = 7
_long_history_enabled: bool = False

MIN_CLIENT_POLLING = 300


class SettingsUpdate(BaseModel):
    polling_interval_seconds: Optional[int] = Field(None, ge=30, le=3600)
    log_interval_minutes: Optional[int] = Field(None, ge=1, le=1440)
    log_retention_days: Optional[int] = Field(None, ge=1, le=365)
    timezone: Optional[str] = None
    monitored_site_ids: Optional[list[str]] = None
    client_polling_interval_seconds: Optional[int] = None
    metrics_retention_days: Optional[int] = Field(None, ge=1, le=365)
    long_history_enabled: Optional[bool] = None


@router.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return {
        "polling_interval_seconds": _current_polling,
        "log_interval_minutes": _current_log_minutes,
        "log_retention_days": _current_retention_days,
        "timezone": _current_timezone,
        "monitored_site_ids": _monitored_site_ids,
        "client_polling_interval_seconds": _current_client_polling,
        "metrics_retention_days": _current_metrics_retention,
        "long_history_enabled": _long_history_enabled,
    }


@router.post("/api/settings", dependencies=[Depends(require_admin)])
async def update_settings(body: SettingsUpdate, db: Session = Depends(get_db)) -> dict[str, Any]:
    global _current_polling, _current_log_minutes, _current_retention_days, _current_timezone, _monitored_site_ids, _current_client_polling, _current_metrics_retention, _long_history_enabled

    if body.client_polling_interval_seconds is not None:
        if body.client_polling_interval_seconds < MIN_CLIENT_POLLING:
            raise HTTPException(status_code=400, detail="クライアントポーリング間隔は最小5分（300秒）です")
        # ジョブが止まっている（その収集を使う機能が無効）ときは値だけ保存し、次に動かすときに使う
        try:
            sched_module.reschedule_if_running(
                "poll_clients", "interval", seconds=body.client_polling_interval_seconds
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Reschedule poll_clients failed: {e}")
        _current_client_polling = body.client_polling_interval_seconds
        sched_module._client_polling_interval_seconds = body.client_polling_interval_seconds
        row = db.query(AppSettings).first()
        if row:
            row.client_polling_interval_seconds = body.client_polling_interval_seconds
            db.commit()

    if body.polling_interval_seconds is not None:
        try:
            sched_module.reschedule_if_running("poll_mist", "interval", seconds=body.polling_interval_seconds)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Reschedule poll_mist failed: {e}")
        _current_polling = body.polling_interval_seconds
        sched_module._polling_interval_seconds = body.polling_interval_seconds

    if body.log_interval_minutes is not None:
        try:
            sched_module.reschedule_if_running("hourly_csv_log", "interval", minutes=body.log_interval_minutes)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Reschedule hourly_csv_log failed: {e}")
        _current_log_minutes = body.log_interval_minutes
        sched_module._log_interval_minutes = body.log_interval_minutes
        sched_module._log_interval_overridden = True

    if body.log_retention_days is not None:
        _current_retention_days = body.log_retention_days
        sched_module._log_retention_days = body.log_retention_days
        row = db.query(AppSettings).first()
        if row:
            row.log_retention_days = body.log_retention_days
            db.commit()

    if body.timezone is not None:
        if body.timezone not in available_timezones():
            raise HTTPException(status_code=400, detail="無効なタイムゾーンです")
        _current_timezone = body.timezone
        sched_module._app_timezone = body.timezone
        row = db.query(AppSettings).first()
        if row:
            row.timezone = body.timezone
            db.commit()

    if body.monitored_site_ids is not None:
        _monitored_site_ids = body.monitored_site_ids
        sched_module._monitored_site_ids = body.monitored_site_ids
        row = db.query(AppSettings).first()
        if row:
            row.monitored_site_ids = json.dumps(body.monitored_site_ids)
            db.commit()

    if body.long_history_enabled is not None or body.metrics_retention_days is not None:
        if body.long_history_enabled is not None:
            _long_history_enabled = body.long_history_enabled
            if body.long_history_enabled:
                # 有効化: 保持日数が未指定なら自動で30日に
                _current_metrics_retention = body.metrics_retention_days or 30
            else:
                # 無効化: 明示的に7日へ自動縮小
                _current_metrics_retention = 7
        elif body.metrics_retention_days is not None:
            _current_metrics_retention = body.metrics_retention_days
        sched_module._metrics_retention_days = _current_metrics_retention
        sched_module._long_history_enabled = _long_history_enabled
        row = db.query(AppSettings).first()
        if row:
            row.metrics_retention_days = _current_metrics_retention
            row.long_history_enabled = _long_history_enabled
            db.commit()

    return {
        "polling_interval_seconds": _current_polling,
        "log_interval_minutes": _current_log_minutes,
        "log_retention_days": _current_retention_days,
        "timezone": _current_timezone,
        "monitored_site_ids": _monitored_site_ids,
        "client_polling_interval_seconds": _current_client_polling,
        "metrics_retention_days": _current_metrics_retention,
        "long_history_enabled": _long_history_enabled,
    }
