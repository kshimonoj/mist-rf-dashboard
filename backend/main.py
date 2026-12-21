import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

load_dotenv()

import admin_auth
import features
from database import Base, SessionLocal, engine, migrate_db
from models import AppSettings, Credentials
from routers import aps, clients, credentials, features as features_router, floor_map, floorpeak, hangap, insights, logs, pcap, poll, pseudonymize, radio, report, rrm, settings, sites, sle, snapshot_db, snapshots, tags
import scheduler as sched_module
from scheduler import scheduler

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def _init_credentials() -> None:
    """起動時に credentials テーブルを初期化する。
    テーブルが空なら .env の値から "Default" 環境を is_active=1 でシードする。
    （Mist API クライアントは毎回 is_active=1 のレコードを参照する）"""
    db = SessionLocal()
    try:
        if db.query(Credentials).count() == 0:
            cred = Credentials(
                name="Default",
                mist_api_token=os.getenv("MIST_API_TOKEN", ""),
                mist_org_id=os.getenv("MIST_ORG_ID", ""),
                mist_base_url=os.getenv("MIST_BASE_URL", "https://api.mist.com/api/v1"),
                is_active=1,
            )
            db.add(cred)
            db.commit()
            logger.info("Credentials seeded from .env (name=Default)")
        else:
            active = db.query(Credentials).filter(Credentials.is_active == 1).first()
            logger.info(f"Active credentials: {active.name if active else 'none'}")
    except Exception as e:
        logger.warning(f"_init_credentials failed: {e}")
    finally:
        db.close()


def _init_app_settings() -> None:
    """DBからアプリ設定を読み込み、各モジュール変数を初期化する。初回起動時はDBに初期値を書き込む。"""
    import scheduler as sched_module
    from routers import settings as settings_module

    db = SessionLocal()
    try:
        row = db.query(AppSettings).first()
        if row is None:
            tz = os.getenv("TIMEZONE", "Asia/Tokyo")
            row = AppSettings(id=1, timezone=tz, last_log_saved_at=None)
            db.add(row)
            db.commit()
            logger.info(f"AppSettings initialized: timezone={tz}")

        if row.last_log_saved_at is not None:
            dt = row.last_log_saved_at
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            sched_module.last_log_saved_at = dt
            logger.info(f"Restored last_log_saved_at: {dt.isoformat()}")

        tz = row.timezone or "Asia/Tokyo"
        sched_module._app_timezone = tz
        settings_module._current_timezone = tz
        logger.info(f"Active timezone: {tz}")

        if row.monitored_site_ids:
            try:
                ids = json.loads(row.monitored_site_ids)
                sched_module._monitored_site_ids = ids
                settings_module._monitored_site_ids = ids
                logger.info(f"Restored monitored_site_ids: {ids}")
            except Exception:
                pass

        client_interval = row.client_polling_interval_seconds
        if client_interval is None:
            client_interval = 600
            row.client_polling_interval_seconds = client_interval
            db.commit()
        sched_module._client_polling_interval_seconds = client_interval
        settings_module._current_client_polling = client_interval
        logger.info(f"Client polling interval: {client_interval}s")

        retention = row.metrics_retention_days
        if retention is None:
            retention = 7
            row.metrics_retention_days = retention
            db.commit()
        long_history = bool(row.long_history_enabled)
        sched_module._metrics_retention_days = retention
        sched_module._long_history_enabled = long_history
        settings_module._current_metrics_retention = retention
        settings_module._long_history_enabled = long_history
        logger.info(f"Metrics retention: {retention}d (long_history={long_history})")

        log_retention = row.log_retention_days
        if log_retention is None:
            log_retention = 30
            row.log_retention_days = log_retention
            db.commit()
        sched_module._log_retention_days = log_retention
        settings_module._current_retention_days = log_retention
        logger.info(f"Log retention: {log_retention}d")
    except Exception as e:
        logger.warning(f"_init_app_settings failed: {e}")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs("/app/data/snapshots", exist_ok=True)
    migrate_db()
    Base.metadata.create_all(bind=engine)
    # 初回の判定（新しい環境 = 全部無効 / 既存の環境 = 全部有効）は、.env からの資格情報のシードより前に行う
    features.initialize(SessionLocal, engine)
    _init_credentials()
    _init_app_settings()
    logger.info(f"Admin password (SETTINGS_SECRET): enabled={admin_auth.is_enabled()} "
                f"configured={admin_auth.is_configured()}")
    if admin_auth.is_configured() and not admin_auth.is_enabled():
        # 以前のリリースは SETTINGS_SECRET に値があれば保護していた。更新で保護が外れたことに気づけるようにする
        logger.warning("SETTINGS_SECRET is set but SETTINGS_SECRET_ENABLED is not 'true': the admin password is OFF "
                       "and every write is allowed without it. Add SETTINGS_SECRET_ENABLED=true to .env to keep it on.")
    pcap.gate_by_feature = True
    # 後片付け（Mist API を呼ばない）は常に動かし、収集・定期分析は有効な機能が使うものだけ動かす
    sched_module.add_housekeeping_jobs()
    sched_module.sync_jobs()
    # パケットキャプチャ: 前回プロセスの後始末（自分の capture id だけ止める）とローテート。
    # radiocheck が無効でも起動時に 1 回だけ行う（実行中の run が DB に残っているときだけ Mist を呼ぶ。
    # 残っていなければ Mist は呼ばない）。有効化のたびに行うと、有効化の直後に始めたキャプチャを
    # 前回の残りと取り違えて止めてしまうため、起動時だけにする
    import threading
    threading.Thread(target=pcap.startup_cleanup, daemon=True, name="pcap-startup").start()
    scheduler.start()
    yield
    scheduler.shutdown()


app = FastAPI(title="Mist Dashboard API", lifespan=lifespan)

@app.middleware("http")
async def feature_and_admin_gate(request: Request, call_next):
    """無効な機能の API を拒否し（feature_disabled）、書き込み操作に管理パスワードを求める。

    CORS より内側に置く（拒否の応答にも CORS ヘッダが付き、画面が理由を読めるように）。
    """
    # ルーティングと同じ scope["path"] で判定する。request.url.path は Host ヘッダから URL を組み立て直すので、
    # Host に "#" や "/" を入れられるとパスがずれ、ゲートを素通りされる
    path = request.scope.get("path", "")
    method = request.method.upper()
    if path.startswith("/api/") and method != "OPTIONS":
        denied = features.denied_by(method, path)
        if denied is not None:
            return JSONResponse(status_code=403, content={"detail": denied})
        if method not in admin_auth.READ_METHODS:
            bad = admin_auth.check(request.headers.get("x-settings-key"))
            if bad is not None:
                return JSONResponse(status_code=bad[0], content={"detail": bad[1]})
    return await call_next(request)


cors_origins_str = os.getenv("CORS_ORIGINS", "http://localhost:3007")
cors_origins = [origin.strip() for origin in cors_origins_str.split(",")]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # ダウンロードのファイル名をフロントから読めるようにする
    # （仮名化ダウンロードはサーバ側で日付をずらした名前を付ける）
    # 復元レポート（置換件数・残存警告）もフロントから読めるようにする
    expose_headers=["Content-Disposition", "X-Restore-Report"],
)

app.include_router(sites.router)
app.include_router(aps.router)
app.include_router(clients.router)
app.include_router(tags.router)
app.include_router(insights.router)
app.include_router(sle.router)
app.include_router(floor_map.router)
app.include_router(radio.router)
app.include_router(logs.router)
app.include_router(snapshots.router)
app.include_router(snapshot_db.router)
app.include_router(settings.router)
app.include_router(credentials.router)
app.include_router(poll.router)
app.include_router(hangap.router)
app.include_router(floorpeak.router)
app.include_router(rrm.router)
app.include_router(report.router)
app.include_router(pseudonymize.router)
app.include_router(pcap.router)
app.include_router(features_router.router)


@app.get("/health")
async def health():
    return {"status": "ok"}
