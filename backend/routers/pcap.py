"""5GHz パケットキャプチャ API（/api/pcap）。

- 実行は非同期ジョブ（スレッド）。サイトごとに同時 1 本
- キャプチャ用トークン（Helpdesk）は任意。アクティブな環境（credentials）に保存し、値は返さない
- トークンの使い分け: 起動・停止・状態はキャプチャ用（未設定なら標準のトークン）、一覧・ダウンロード・AP 統計は標準のトークン
"""
from __future__ import annotations

import hmac
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from pcap import store
from pcap import candidates as cand
from pcap.analysis import CRITERIA, parse_reason
from pcap.grouping import estimate_seconds, make_groups
from pcap.mist_api import MistCaptureApi
from pcap.radios import radios_from_ap_stats, norm_mac
from pcap.runner import ABORT_CODES, CaptureRunner, cleanup_interrupted
import routers.credentials as _credentials
from routers.credentials import _check_settings_key
from utils import fmt_dt

router = APIRouter(prefix="/api/pcap")
logger = logging.getLogger(__name__)

#: 1 グループのキャプチャ秒数。静かなチャネルでも件数が取れるよう既定は 10 秒（範囲 3〜30 秒）
SECONDS_DEFAULT = 10
SECONDS_MIN = 3
SECONDS_MAX = 30

_MAC_RE = re.compile(r"^[0-9a-f]{12}$")
_SITE_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")

_LOCK = threading.RLock()
_RUNNERS: dict[str, CaptureRunner] = {}
_SITE_ACTIVE: dict[str, str] = {}


# ---------------------------------------------------------------------------
# 書き込み操作の認可（fail-closed）
# ---------------------------------------------------------------------------

SETTINGS_SECRET_REQUIRED = (
    "パケットキャプチャの書き込み操作には管理パスワード（SETTINGS_SECRET）の設定が必要です。"
    ".env に SETTINGS_SECRET を設定してバックエンドを再起動し、画面のサイドバーの「管理パスワード」に同じ値を入力してください"
)


def _require_settings_key(x_settings_key: str = Header(default="")) -> None:
    """Helpdesk トークンで顧客の Mist に書き込む操作の認可。

    既存の _check_settings_key と違い、SETTINGS_SECRET が未設定なら拒否する（他の API の挙動は変えない）。
    """
    secret = _credentials._settings_secret or ""
    if not secret.strip():  # 空白だけの値も未設定として拒否する
        raise HTTPException(status_code=403, detail=SETTINGS_SECRET_REQUIRED)
    if not hmac.compare_digest(x_settings_key.strip().encode(), secret.strip().encode()):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Settings-Key header")


# ---------------------------------------------------------------------------
# 資格情報
# ---------------------------------------------------------------------------


def _active_credential(db):
    from models import Credentials
    return (db.query(Credentials).filter(Credentials.is_active == 1).first()
            or db.query(Credentials).first())


TOKEN_SOURCE_CAPTURE = "capture"
TOKEN_SOURCE_STANDARD = "standard"


def _token_source(cred) -> Optional[str]:
    """キャプチャの起動・停止・状態に使うトークンの種類。キャプチャ用が無ければ標準のトークン。"""
    if cred is None:
        return None
    if cred.capture_api_token:
        return TOKEN_SOURCE_CAPTURE
    return TOKEN_SOURCE_STANDARD if cred.mist_api_token else None


def _api_for_credential(cred) -> Optional[MistCaptureApi]:
    if cred is None or not cred.mist_api_token:
        return None
    # 標準のトークンが読み取り専用なら Mist が 403 を返し、run は「権限不足」で中止する（DELETE は送らない）
    return MistCaptureApi(cred.mist_base_url or "https://api.mist.com/api/v1",
                          cred.mist_api_token, cred.capture_api_token or cred.mist_api_token)


def _default_api_factory(credential_id: Optional[int]) -> Optional[MistCaptureApi]:
    from models import Credentials
    db = store.session()
    try:
        cred = (db.query(Credentials).filter(Credentials.id == credential_id).first()
                if credential_id is not None else _active_credential(db))
        return _api_for_credential(cred)
    finally:
        db.close()


#: テストで差し替える
api_factory: Callable[[Optional[int]], Optional[MistCaptureApi]] = _default_api_factory


CAPTURE_TOKEN_IS_SETTINGS_KEY = (
    "入力された値は管理パスワード（SETTINGS_SECRET）です。"
    "ここには Helpdesk 権限の Mist API トークンを入力してください"
)


class CaptureTokenBody(BaseModel):
    token: str


@router.get("/capture-token")
def capture_token_status() -> dict[str, Any]:
    db = store.session()
    try:
        cred = _active_credential(db)
        return {"configured": bool(cred and cred.capture_api_token),
                "token_source": _token_source(cred),
                "environment": (cred.name if cred else None)}
    finally:
        db.close()


@router.put("/capture-token", dependencies=[Depends(_require_settings_key)])
def set_capture_token(body: CaptureTokenBody) -> dict[str, Any]:
    token = (body.token or "").strip()
    if not token or len(token) > 512 or any(c.isspace() for c in token):
        raise HTTPException(status_code=400, detail="キャプチャ用トークンの形式が正しくありません")
    # 管理パスワード（SETTINGS_SECRET）の取り違えを拒否する。登録すると Mist へ Authorization として送られてしまう
    secret = _credentials._settings_secret or ""
    if secret.strip() and hmac.compare_digest(token.encode(), secret.strip().encode()):
        raise HTTPException(status_code=400, detail=CAPTURE_TOKEN_IS_SETTINGS_KEY)
    db = store.session()
    try:
        cred = _active_credential(db)
        if cred is None:
            raise HTTPException(status_code=400, detail="アクティブな環境がありません")
        cred.capture_api_token = token
        db.commit()
        logger.info(f"pcap: capture token set for environment id={cred.id}")
        return {"configured": True, "token_source": TOKEN_SOURCE_CAPTURE, "environment": cred.name}
    finally:
        db.close()


@router.delete("/capture-token", dependencies=[Depends(_require_settings_key)])
def delete_capture_token() -> dict[str, Any]:
    db = store.session()
    try:
        cred = _active_credential(db)
        if cred is not None:
            cred.capture_api_token = None
            db.commit()
            logger.info(f"pcap: capture token removed for environment id={cred.id}")
        return {"configured": False, "token_source": _token_source(cred), "environment": cred.name if cred else None}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 実行
# ---------------------------------------------------------------------------


class RunCreate(BaseModel):
    site_id: str
    ap_macs: Optional[list[str]] = Field(None, max_length=500)
    seconds: Optional[int] = None


def _run_summary(row, groups: Optional[list] = None) -> dict[str, Any]:
    d = {
        "run_id": row.id,
        "site_id": row.site_id,
        "requested_ap_macs": store.loads(row.requested_ap_macs),
        "seconds": row.seconds,
        "status": row.status,
        "abort_reason": row.abort_reason,
        # コード化した中止理由だけを返す（以前の英語の文は None。画面は abort_reason をそのまま出す）
        "abort_code": row.abort_reason if row.abort_reason in ABORT_CODES else None,
        "token_source": getattr(row, "token_source", None),
        "groups_total": row.groups_total,
        "groups_done": row.groups_done,
        "estimate_seconds": row.estimate_seconds,
        "created_at": fmt_dt(row.created_at) if row.created_at else None,
        "started_at": fmt_dt(row.started_at) if row.started_at else None,
        "finished_at": fmt_dt(row.finished_at) if row.finished_at else None,
    }
    if groups is not None:
        d["groups"] = [{
            "index": g.group_index,
            "ap_macs": store.loads(g.ap_macs, []),
            "capture_id": g.capture_id,
            "status": g.status,
            "num_packets": g.num_packets,
            "file_bytes": g.file_bytes,
            "invalid_aps": store.loads(g.invalid_aps),
            "accepted_ap_macs": store.loads(g.accepted_ap_macs),
            "unattributed": store.loads(g.unattributed),
            "error": g.error,
            "error_code": g.error if g.error in ABORT_CODES else None,
        } for g in groups]
    return d


def _thread_main(runner: CaptureRunner, site_id: str) -> None:
    try:
        runner.run()
    except Exception:  # noqa: BLE001
        logger.exception("pcap: runner crashed")
        store.update_run(runner.run_id, status="failed", abort_reason="unexpected error",
                         finished_at=store.now_utc())  # active_capture_id は停止確認まで残す
    finally:
        with _LOCK:
            _RUNNERS.pop(runner.run_id, None)
            if _SITE_ACTIVE.get(site_id) == runner.run_id:
                _SITE_ACTIVE.pop(site_id, None)
        try:
            store.rotate()
        except Exception:  # noqa: BLE001
            logger.exception("pcap: rotate failed")


@router.post("/runs", status_code=202, dependencies=[Depends(_require_settings_key)])
def create_run(body: RunCreate) -> dict[str, Any]:
    from models import PcapGroup, PcapRun

    site_id = (body.site_id or "").strip()
    if not _SITE_RE.match(site_id):
        raise HTTPException(status_code=400, detail="site_id が正しくありません")
    seconds = SECONDS_DEFAULT if body.seconds is None else int(body.seconds)
    if not (SECONDS_MIN <= seconds <= SECONDS_MAX):
        raise HTTPException(status_code=400, detail=f"seconds は {SECONDS_MIN}〜{SECONDS_MAX} で指定してください")
    macs: Optional[set[str]] = None
    if body.ap_macs is not None:
        macs = {norm_mac(m) for m in body.ap_macs}
        bad = sorted(m for m in macs if not _MAC_RE.match(m))
        if bad or not macs:
            raise HTTPException(status_code=400, detail="ap_macs の形式が正しくありません")

    db = store.session()
    try:
        cred = _active_credential(db)
        cred_id = cred.id if cred else None
        token_source = _token_source(cred)
    finally:
        db.close()
    api = api_factory(cred_id)
    if api is None:
        raise HTTPException(status_code=400,
                            detail="Mist のトークンが未設定です。環境設定でトークンを登録してください")

    with _LOCK:
        if site_id in _SITE_ACTIVE:
            raise HTTPException(status_code=409, detail={"message": "このサイトでキャプチャを実行中です",
                                                         "run_id": _SITE_ACTIVE[site_id]})
        _SITE_ACTIVE[site_id] = "pending"
    try:
        r = api.ap_stats(site_id)
        if r.code != 200 or not isinstance(r.body, list):
            raise HTTPException(status_code=502, detail=f"AP 統計を取得できませんでした（HTTP {r.code}）")
        site_macs = {norm_mac(a.get("mac")) for a in r.body}
        if macs is not None:
            unknown = sorted(macs - site_macs)
            if unknown:
                raise HTTPException(status_code=400, detail={"message": "サイトに無い AP が含まれています",
                                                             "ap_macs": unknown})
        radios = radios_from_ap_stats(r.body, macs)
        if not any(x.role == "target" for x in radios):
            raise HTTPException(status_code=400, detail="判定対象の 5GHz 無線がありません")
        groups = make_groups(radios)
        run_id = uuid.uuid4().hex
        est = estimate_seconds(len(groups), seconds)
        db = store.session()
        try:
            db.add(PcapRun(
                id=run_id, site_id=site_id, credential_id=cred_id,
                requested_ap_macs=store.dumps(sorted(macs)) if macs is not None else None,
                seconds=seconds, status="queued", groups_total=len(groups), groups_done=0,
                estimate_seconds=est, radios_json=store.dumps([x.to_dict() for x in radios]),
                criteria_json=store.dumps(CRITERIA), created_at=store.now_utc(),
                token_source=token_source,
            ))
            for g in groups:
                db.add(PcapGroup(run_id=run_id, group_index=g.index, ap_macs=store.dumps(g.ap_macs),
                                 status="pending"))
            db.commit()
        finally:
            db.close()
        runner = CaptureRunner(api, run_id, site_id, groups, seconds)
        with _LOCK:
            _RUNNERS[run_id] = runner
            _SITE_ACTIVE[site_id] = run_id
        threading.Thread(target=_thread_main, args=(runner, site_id), daemon=True,
                         name=f"pcap-{run_id[:8]}").start()
    except BaseException:
        with _LOCK:
            if _SITE_ACTIVE.get(site_id) == "pending":
                _SITE_ACTIVE.pop(site_id, None)
        raise
    return {
        "run_id": run_id, "status": "queued", "groups_total": len(groups), "estimate_seconds": est,
        "groups": [{"index": g.index, "ap_macs": g.ap_macs,
                    "radios": [{"ap_mac": x.ap_mac, "radio": x.radio, "channel": x.channel,
                                "bandwidth": x.bandwidth, "role": x.role} for x in g.radios]}
                   for g in groups],
    }


def _get_run(db, run_id: str):
    from models import PcapRun
    row = db.query(PcapRun).filter(PcapRun.id == run_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="run が見つかりません")
    return row


# ---------------------------------------------------------------------------
# 要件2: 指定した時間帯に 5GHz の端末がずっとゼロだった AP の候補
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    """UTC の naive datetime（DB の timestamp と同じ形）。テストで差し替える。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_hour(value: str, name: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail=f"{name} の日時の形式が正しくありません（ISO 8601）")
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    if dt != cand.hour_floor(dt):
        raise HTTPException(status_code=400, detail=f"{name} は 1 時間単位（分・秒が 0）で指定してください")
    return dt


@router.get("/candidates")
def get_candidates(
    site_id: str = Query(...),
    from_: str = Query(..., alias="from"),
    to: str = Query(...),
) -> dict[str, Any]:
    """過去 24 時間のうち 1 時間単位で選んだ時間帯について、AP ごとに候補かどうかを返す。"""
    if not _SITE_RE.match(site_id or ""):
        raise HTTPException(status_code=400, detail="site_id の形式が正しくありません")
    start, end = _parse_hour(from_, "from"), _parse_hour(to, "to")
    now = _utcnow()
    lower, upper = cand.window_limits(now)
    if start >= end:
        raise HTTPException(status_code=400, detail="from は to より前にしてください")
    if end > upper:
        raise HTTPException(status_code=400, detail="未来の時刻は指定できません")
    if start < lower:
        raise HTTPException(status_code=400, detail="過去 24 時間より前は指定できません")
    db = store.session()
    try:
        items = cand.load_candidates(db, site_id, start, end, known_since=lower, now=now)
    finally:
        db.close()
    return {
        "site_id": site_id,
        "from": fmt_dt(start),
        "to": fmt_dt(end),
        "bucket_minutes": cand.BUCKET_MINUTES,
        "total_buckets": cand.elapsed_bucket_count(start, end, now),
        "items": items,
    }


@router.get("/runs")
def list_runs(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    from models import PcapRun
    db = store.session()
    try:
        rows = db.query(PcapRun).order_by(PcapRun.created_at.desc()).limit(limit).all()
        return {"items": [_run_summary(r) for r in rows]}
    finally:
        db.close()


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    from models import PcapGroup
    db = store.session()
    try:
        row = _get_run(db, run_id)
        groups = (db.query(PcapGroup).filter(PcapGroup.run_id == run_id)
                  .order_by(PcapGroup.group_index.asc()).all())
        return _run_summary(row, groups)
    finally:
        db.close()


@router.get("/runs/{run_id}/result")
def get_result(run_id: str, include_excluded: bool = Query(False)) -> dict[str, Any]:
    from models import PcapRadioCount
    db = store.session()
    try:
        row = _get_run(db, run_id)
        q = db.query(PcapRadioCount).filter(PcapRadioCount.run_id == run_id)
        if not include_excluded:
            q = q.filter(PcapRadioCount.role == "target")
        items = [{
            "group": c.group_index, "ap_mac": c.ap_mac, "ap_name": c.ap_name, "model": c.model,
            "radio": c.radio, "role": c.role, "channel": c.channel, "bandwidth": c.bandwidth,
            "total": c.total, "tx": c.tx, "rx": c.rx, "breakdown": store.loads(c.breakdown, {}),
            "retry": c.retry, "retry_rate": c.retry_rate, "attribution": store.loads(c.attribution, {}),
            "heard_by": store.loads(c.heard_by, []), "listeners": store.loads(c.listeners, []),
            "verdict": c.verdict, "verdict_reason": c.verdict_reason,
            # 画面で ja/en の文にするためのコードと件数（古い英語の文は None。そのときは verdict_reason を出す）
            "reason_code": parse_reason(c.verdict_reason)[0], "reason_count": parse_reason(c.verdict_reason)[1],
        } for c in q.order_by(PcapRadioCount.id.asc()).all()]
        return {"run_id": run_id, "status": row.status, "seconds": row.seconds,
                "criteria": store.loads(row.criteria_json, {}), "items": items}
    finally:
        db.close()


@router.post("/runs/{run_id}/cancel", dependencies=[Depends(_require_settings_key)])
def cancel_run(run_id: str) -> dict[str, Any]:
    with _LOCK:
        runner = _RUNNERS.get(run_id)
    if runner is None:
        raise HTTPException(status_code=409, detail="実行中ではありません")
    runner.cancel()
    return {"run_id": run_id, "cancelling": True}


@router.delete("/runs/{run_id}", dependencies=[Depends(_require_settings_key)])
def delete_run(run_id: str) -> dict[str, Any]:
    with _LOCK:
        if run_id in _RUNNERS:
            raise HTTPException(status_code=409, detail="実行中の run は削除できません。先にキャンセルしてください")
    db = store.session()
    try:
        row = _get_run(db, run_id)
        if row.status in store.ACTIVE_STATUSES:
            raise HTTPException(status_code=409, detail="実行中の run は削除できません")
    finally:
        db.close()
    store.delete_run_data(run_id)
    return {"run_id": run_id, "deleted": True}


@router.get("/runs/{run_id}/files/{capture_id}", dependencies=[Depends(_check_settings_key)])
def download_file(run_id: str, capture_id: str):
    from models import PcapGroup
    db = store.session()
    try:
        row = _get_run(db, run_id)
        g = (db.query(PcapGroup)
             .filter(PcapGroup.run_id == run_id, PcapGroup.capture_id == capture_id).first())
        if g is None or not g.file_name:
            raise HTTPException(status_code=404, detail="ファイルがありません")
        try:
            path = store.capture_path(row.site_id, row.id, g.capture_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="ファイルがありません")
    finally:
        db.close()
    base = os.path.realpath(store.PCAP_DIR)
    real = os.path.realpath(path)
    if not real.startswith(base + os.sep) or not os.path.isfile(real):
        raise HTTPException(status_code=404, detail="ファイルがありません")
    return FileResponse(real, filename=os.path.basename(real), media_type="application/octet-stream")


# ---------------------------------------------------------------------------
# 起動時・定期処理
# ---------------------------------------------------------------------------


def startup_cleanup() -> None:
    """前回のプロセスで残った run の後始末（自分の capture id だけ止める）とローテート。"""
    try:
        n = cleanup_interrupted(api_factory)
        if n:
            logger.info(f"pcap: stopped {n} leftover capture(s) started by this app")
    except Exception:  # noqa: BLE001
        logger.exception("pcap: startup cleanup failed")
    try:
        store.rotate()
    except Exception:  # noqa: BLE001
        logger.exception("pcap: rotate failed")
