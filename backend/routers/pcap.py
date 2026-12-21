"""5GHz パケットキャプチャ API（/api/pcap）。

- 実行は非同期ジョブ（スレッド）。サイトごとに同時 1 本
- キャプチャ用トークン（Helpdesk）は任意。アクティブな環境（credentials）に保存し、値は返さない
- トークンの使い分け: 起動・停止・状態はキャプチャ用（未設定なら標準のトークン）、一覧・ダウンロード・AP 統計は標準のトークン
"""
from __future__ import annotations

import hmac
import io
import logging
import os
import re
import threading
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from pcap import evidence as pcap_evidence
from pcap import store
from pcap import candidates as cand
from pcap.analysis import CRITERIA, parse_reason
from pcap.grouping import estimate_seconds, make_groups
from pcap.mist_api import MistCaptureApi
from pcap.radios import radios_from_ap_stats, norm_mac
from pcap import loop as rloop
from pcap.runner import ABORT_CODES, CaptureRunner, cleanup_interrupted
import admin_auth
from admin_auth import require_admin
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
#: サイトごとの実行中（単発キャプチャの run id、または "loop:<loop id>"）。単発と再起動ループで共有する
_SITE_ACTIVE: dict[str, str] = {}
_LOOPS: dict[str, "rloop.LoopRunner"] = {}
LOOP_PREFIX = "loop:"
#: 候補を判定中のサイト（同時に 1 本）
_CAND_ACTIVE: set[str] = set()


def _ensure_enabled_locked() -> None:
    """_LOCK の中で呼ぶ。機能の無効化（routers/features.py も _LOCK の中で切り替える）と開始が入れ違わないようにする。

    テストのようにルーター単体で使うときは、機能の状態に関係なく通す（main の機能ゲートが無いため）。
    """
    import features
    if gate_by_feature and not features.is_enabled("radiocheck"):
        raise HTTPException(status_code=403, detail={
            "code": "feature_disabled", "features": ["radiocheck"],
            "message": "この機能は無効です（radiocheck）。設定の「機能」で有効にしてください"})


#: main.py が True にする（ルーター単体のテストでは機能の状態を見ない）
gate_by_feature: bool = False


# 書き込み操作の認可は admin_auth.require_admin に統一した（51番。SETTINGS_SECRET_ENABLED=true のときだけ効く）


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


def _loop_api_for_credential(cred) -> Optional[MistCaptureApi]:
    """再起動ループ用: restart・キャプチャ・起動待ちの AP 統計まで、すべてキャプチャ用トークン
    （未設定なら標準のトークン）で行う。定期収集のトークンと API の上限を取り合わないため。"""
    if cred is None or not cred.mist_api_token:
        return None
    tok = cred.capture_api_token or cred.mist_api_token
    return MistCaptureApi(cred.mist_base_url or "https://api.mist.com/api/v1", tok, tok)


def _default_loop_api_factory(credential_id: Optional[int]) -> Optional[MistCaptureApi]:
    from models import Credentials
    db = store.session()
    try:
        cred = (db.query(Credentials).filter(Credentials.id == credential_id).first()
                if credential_id is not None else _active_credential(db))
        return _loop_api_for_credential(cred)
    finally:
        db.close()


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
loop_api_factory: Callable[[Optional[int]], Optional[MistCaptureApi]] = _default_loop_api_factory
#: テストで差し替える（LoopRunner に渡す追加の引数。時間を進める wait など）
loop_runner_kwargs: dict[str, Any] = {}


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


@router.put("/capture-token", dependencies=[Depends(require_admin)])
def set_capture_token(body: CaptureTokenBody) -> dict[str, Any]:
    token = (body.token or "").strip()
    if not token or len(token) > 512 or any(c.isspace() for c in token):
        raise HTTPException(status_code=400, detail="キャプチャ用トークンの形式が正しくありません")
    # 管理パスワード（SETTINGS_SECRET）の取り違えを拒否する。登録すると Mist へ Authorization として送られてしまう
    secret = admin_auth.secret()
    if secret and hmac.compare_digest(token.encode(), secret.encode()):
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


@router.delete("/capture-token", dependencies=[Depends(require_admin)])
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


@router.post("/runs", status_code=202, dependencies=[Depends(require_admin)])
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
        _ensure_enabled_locked()
        if site_id in _SITE_ACTIVE:
            cur = _SITE_ACTIVE[site_id]
            if cur.startswith(LOOP_PREFIX):
                raise HTTPException(status_code=409, detail={
                    "code": "loop_running",
                    "message": "このサイトでは再起動ループ検証を実行中です。終わるか停止してから開始してください",
                    "loop_id": cur[len(LOOP_PREFIX):]})
            raise HTTPException(status_code=409, detail={"code": "run_running",
                                                         "message": "このサイトでキャプチャを実行中です",
                                                         "run_id": cur})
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
# 要件2: 指定した時間帯に 5GHz の端末が 1 台もつながらなかった AP の候補（50番: Mist の記録で判定）
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    """UTC の naive datetime（DB の timestamp と同じ形）。テストで差し替える。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_hour(value: str, name: str) -> datetime:
    """時間帯の端。画面は表示のタイムゾーンの正時を送る。30 分・45 分ずれたタイムゾーンもあるので、
    UTC では 15 分単位（秒は 0）まで受け付ける。"""
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail=f"{name} の日時の形式が正しくありません（ISO 8601）")
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    if dt.second or dt.microsecond or dt.minute % 15:
        raise HTTPException(status_code=400, detail=f"{name} は 1 時間単位（正時）で指定してください")
    return dt


def _candidate_source_error(e: "cand.CandidateSourceError") -> HTTPException:
    """Mist から記録を取れなかったときの理由（46番の方式: 空の結果にせず、code と文を返す）。"""
    if e.code == "mist_unreadable_next":
        return HTTPException(status_code=502, detail={
            "code": e.code,
            "message": ("Mist のセッションの記録を最後まで読み切れなかったため、判定しませんでした"
                        "（端末の取りこぼしを避けるため）。しばらくしてから再度お試しください"),
        })
    if e.code == "mist_too_many_sessions":
        return HTTPException(status_code=502, detail={
            "code": e.code,
            "message": (f"時間帯のクライアントセッションが多すぎて読み切れませんでした"
                        f"（{cand.MAX_SESSION_PAGES * cand.SESSION_PAGE_LIMIT} 件超）。時間帯を短くしてください"),
        })
    if e.status == 429:
        return HTTPException(status_code=503, detail={
            "code": "mist_rate_limited",
            "message": "Mist API の呼び出し回数の上限に達しました（HTTP 429）。しばらく待ってから再度お試しください",
        })
    if e.status in (401, 403):
        return HTTPException(status_code=502, detail={
            "code": "mist_auth",
            "message": f"Mist API のトークンが拒否されました（HTTP {e.status}）。環境設定のトークンを確認してください",
        })
    where = f"HTTP {e.status}" if e.status not in (None, -1) else "通信エラー"
    return HTTPException(status_code=502, detail={
        "code": "mist_unavailable",
        "message": f"Mist API から {e.what} を取得できませんでした（{where}）",
    })


@router.get("/candidates")
def get_candidates(
    site_id: str = Query(...),
    from_: str = Query(..., alias="from"),
    to: str = Query(...),
) -> dict[str, Any]:
    """過去 7 日のうち 1 時間単位で選んだ時間帯について、AP ごとに候補かどうかを Mist の記録で返す。"""
    if not _SITE_RE.match(site_id or ""):
        raise HTTPException(status_code=400, detail="site_id の形式が正しくありません")
    start, end = _parse_hour(from_, "from"), _parse_hour(to, "to")
    now = _utcnow()
    lower, upper = cand.range_limits(now)
    if start >= end:
        raise HTTPException(status_code=400, detail="from は to より前にしてください")
    if end > upper:
        raise HTTPException(status_code=400, detail="未来の時刻は指定できません")
    if start < lower:
        raise HTTPException(status_code=400, detail=f"過去 {cand.LOOKBACK_DAYS} 日より前は指定できません")
    api = api_factory(None)
    if api is None:
        raise HTTPException(status_code=400, detail="Mist API のトークンが設定されていません")
    # 同じサイトの判定は同時に 1 本だけ（連打・並列で定期収集と共有のトークンの上限を使い切らないため）
    with _LOCK:
        _ensure_enabled_locked()
        if site_id in _CAND_ACTIVE:
            raise HTTPException(status_code=409, detail={
                "code": "candidates_running",
                "message": "このサイトの候補を判定中です。終わってから再度お試しください",
            })
        _CAND_ACTIVE.add(site_id)
    try:
        result = cand.load_candidates(api, site_id, start, end, now)
    except cand.CandidateSourceError as e:
        logger.warning(f"pcap candidates: {e.what} failed ({e.code}, {e.status})")
        raise _candidate_source_error(e)
    finally:
        with _LOCK:
            _CAND_ACTIVE.discard(site_id)
    return {
        "site_id": site_id,
        "from": fmt_dt(start),
        "to": fmt_dt(end),
        "source": "mist_sessions",
        "lookback_days": cand.LOOKBACK_DAYS,
        **result,
    }


@router.get("/runs")
def list_runs(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    from models import PcapRun
    db = store.session()
    try:
        # 再起動ループの周回で取ったキャプチャは、ループの詳細で見せる（単発の一覧には出さない）
        rows = (db.query(PcapRun).filter(PcapRun.loop_id.is_(None))
                .order_by(PcapRun.created_at.desc()).limit(limit).all())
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


@router.post("/runs/{run_id}/cancel", dependencies=[Depends(require_admin)])
def cancel_run(run_id: str) -> dict[str, Any]:
    with _LOCK:
        runner = _RUNNERS.get(run_id)
    if runner is None:
        raise HTTPException(status_code=409, detail="実行中ではありません")
    runner.cancel()
    return {"run_id": run_id, "cancelling": True}


@router.delete("/runs/{run_id}", dependencies=[Depends(require_admin)])
def delete_run(run_id: str) -> dict[str, Any]:
    with _LOCK:
        if run_id in _RUNNERS:
            raise HTTPException(status_code=409, detail="実行中の run は削除できません。先にキャンセルしてください")
    db = store.session()
    try:
        row = _get_run(db, run_id)
        if row.status in store.ACTIVE_STATUSES:
            raise HTTPException(status_code=409, detail="実行中の run は削除できません")
        if row.loop_id:
            raise HTTPException(status_code=409, detail="再起動ループのキャプチャは、ループごと削除してください")
    finally:
        db.close()
    store.delete_run_data(run_id)
    return {"run_id": run_id, "deleted": True}


@router.get("/runs/{run_id}/files/{capture_id}", dependencies=[Depends(require_admin)])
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
# 再起動ループ検証（Radio Stuck Check）
# ---------------------------------------------------------------------------


class LoopCreate(BaseModel):
    site_id: str
    max_hours: Optional[int] = None
    max_cycles: Optional[int] = None
    #: 未計測（通信エラー）の周回がこの回数続いたら止める（省略 = 3）
    max_unmeasured: Optional[int] = None
    #: 画面の確認ダイアログでチェックを入れたか（全台を繰り返し再起動するため、サーバでも確かめる）
    confirm: bool = False


def _resent_items(c) -> list[dict[str, Any]]:
    detail = {d.get("ap_mac"): d for d in store.loads(c.resent_detail, []) if isinstance(d, dict)}
    out = []
    for m in store.loads(c.resent_ap_macs, []):
        d = detail.get(m) or {}
        out.append({"ap_mac": m, "at_seconds": d.get("at_seconds"), "evidence": d.get("evidence"),
                    "post_unknown": bool(d.get("post_unknown"))})
    return out


def _loop_summary(row) -> dict[str, Any]:
    return {
        "loop_id": row.id,
        "site_id": row.site_id,
        "status": row.status,
        "stop_code": row.stop_code,
        "stop_detail": store.loads(row.stop_detail, {}),
        "phase": row.phase,
        "phase_started_at": fmt_dt(row.phase_started_at) if row.phase_started_at else None,
        "max_hours": row.max_hours,
        "max_cycles": row.max_cycles,
        "max_unmeasured": row.max_unmeasured or rloop.MAX_UNMEASURED_DEFAULT,
        "cycles_done": row.cycles_done or 0,
        "current_cycle": row.current_cycle or 0,
        "ap_count": row.ap_count or 0,
        "detected": store.loads(row.detected_json, []),
        "token_source": row.token_source,
        "created_at": fmt_dt(row.created_at) if row.created_at else None,
        "started_at": fmt_dt(row.started_at) if row.started_at else None,
        "deadline_at": fmt_dt(row.deadline_at) if row.deadline_at else None,
        "finished_at": fmt_dt(row.finished_at) if row.finished_at else None,
    }


#: GET /loops/{loop_id} に証拠を入れる直近の周回数
EVIDENCE_EMBED_CYCLES = 3


def _evidence_item(e: dict[str, Any]) -> dict[str, Any]:
    """証拠 1 件を API の形にする。時刻は UTC の ISO（マイクロ秒つき）。MAC は値（src_mac / dst_mac / bssid）で返す。"""
    out = dict(e)
    us = out.get("ts_us")
    out["ts"] = (datetime.fromtimestamp(us // 1_000_000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
                 + f".{us % 1_000_000:06d}Z") if isinstance(us, int) else None
    return out


def _loop_thread_main(runner: "rloop.LoopRunner", site_id: str) -> None:
    try:
        runner.run()
    except Exception:  # noqa: BLE001
        logger.exception("radio-check: loop crashed")
        rloop.update_loop(runner.loop_id, status=rloop.STATUS_FAILED, stop_code=rloop.STOP_UNEXPECTED,
                          phase=None, finished_at=store.now_utc())
    finally:
        with _LOCK:
            _LOOPS.pop(runner.loop_id, None)
            if _SITE_ACTIVE.get(site_id) == LOOP_PREFIX + runner.loop_id:
                _SITE_ACTIVE.pop(site_id, None)
        try:
            store.rotate()
        except Exception:  # noqa: BLE001
            logger.exception("pcap: rotate failed")


@router.post("/loops", status_code=202, dependencies=[Depends(require_admin)])
def create_loop(body: LoopCreate) -> dict[str, Any]:
    from models import PcapLoop

    site_id = (body.site_id or "").strip()
    if not _SITE_RE.match(site_id):
        raise HTTPException(status_code=400, detail="site_id が正しくありません")
    hours = rloop.HOURS_DEFAULT if body.max_hours is None else int(body.max_hours)
    if not (rloop.HOURS_MIN <= hours <= rloop.HOURS_MAX):
        raise HTTPException(status_code=400,
                            detail=f"上限時間は {rloop.HOURS_MIN}〜{rloop.HOURS_MAX} 時間で指定してください")
    cycles = body.max_cycles
    if cycles is not None and not (1 <= int(cycles) <= 100000):
        raise HTTPException(status_code=400, detail="最大周回数は 1 以上で指定してください（空欄なら無制限）")
    unmeasured = rloop.MAX_UNMEASURED_DEFAULT if body.max_unmeasured is None else int(body.max_unmeasured)
    if not (rloop.MAX_UNMEASURED_MIN <= unmeasured <= rloop.MAX_UNMEASURED_MAX):
        raise HTTPException(status_code=400, detail=(
            f"通信エラーの連続上限は {rloop.MAX_UNMEASURED_MIN}〜{rloop.MAX_UNMEASURED_MAX} 回で指定してください"))
    if not body.confirm:
        raise HTTPException(status_code=400, detail="確認のチェックが必要です")

    db = store.session()
    try:
        cred = _active_credential(db)
        cred_id = cred.id if cred else None
        token_source = _token_source(cred)
    finally:
        db.close()
    api = loop_api_factory(cred_id)
    if api is None:
        raise HTTPException(status_code=400,
                            detail="Mist のトークンが未設定です。環境設定でトークンを登録してください")

    with _LOCK:
        _ensure_enabled_locked()
        # 開始の途中（"loop:pending"。_LOOPS に入る前）も実行中として数える。数えないと、別サイトへの並行した開始が
        # 2 本とも通り、2 サイトの再起動が同時に回る
        if _LOOPS or any(v.startswith(LOOP_PREFIX) for v in _SITE_ACTIVE.values()):
            raise HTTPException(status_code=409, detail={
                "code": "loop_running", "message": "再起動ループ検証は同時に 1 サイトだけ実行できます",
                "loop_id": next(iter(_LOOPS), None)})
        if site_id in _SITE_ACTIVE:
            raise HTTPException(status_code=409, detail={
                "code": "run_running", "message": "このサイトでキャプチャを実行中です。終わってから開始してください"})
        _SITE_ACTIVE[site_id] = LOOP_PREFIX + "pending"
    loop_id = uuid.uuid4().hex
    try:
        db = store.session()
        try:
            db.add(PcapLoop(id=loop_id, site_id=site_id, credential_id=cred_id, token_source=token_source,
                            status="queued", max_hours=hours, max_cycles=cycles, max_unmeasured=unmeasured,
                            cycles_done=0,
                            current_cycle=0, created_at=store.now_utc()))
            db.commit()
        finally:
            db.close()
        runner = rloop.LoopRunner(api, loop_id, site_id, hours, cycles, credential_id=cred_id,
                                  token_source=token_source, max_unmeasured=unmeasured, **loop_runner_kwargs)
        with _LOCK:
            _LOOPS[loop_id] = runner
            _SITE_ACTIVE[site_id] = LOOP_PREFIX + loop_id
        threading.Thread(target=_loop_thread_main, args=(runner, site_id), daemon=True,
                         name=f"radio-check-{loop_id[:8]}").start()
    except BaseException:
        # どこで失敗しても、サイトのロックと実行中の登録を外し、作った行は失敗にする（残すと再起動まで開始できない）
        with _LOCK:
            _LOOPS.pop(loop_id, None)
            if _SITE_ACTIVE.get(site_id) in (LOOP_PREFIX + "pending", LOOP_PREFIX + loop_id):
                _SITE_ACTIVE.pop(site_id, None)
        try:
            rloop.update_loop(loop_id, status=rloop.STATUS_FAILED, stop_code=rloop.STOP_UNEXPECTED,
                              finished_at=store.now_utc())
        except Exception:  # noqa: BLE001
            logger.exception("radio-check: could not mark the loop failed")
        raise
    return {"loop_id": loop_id, "status": "queued", "max_hours": hours, "max_cycles": cycles,
            "max_unmeasured": unmeasured}


@router.get("/loops")
def list_loops(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    from models import PcapLoop
    db = store.session()
    try:
        rows = db.query(PcapLoop).order_by(PcapLoop.created_at.desc()).limit(limit).all()
        return {"items": [_loop_summary(r) for r in rows]}
    finally:
        db.close()


@router.get("/loops/status")
def loops_status() -> dict[str, Any]:
    """左ナビの印: 実行中のループと、最後に終わったループ（検出で止まったか）。"""
    from models import PcapLoop
    db = store.session()
    try:
        running = (db.query(PcapLoop).filter(PcapLoop.status.in_(rloop.ACTIVE_STATUSES))
                   .order_by(PcapLoop.created_at.desc()).first())
        last = (db.query(PcapLoop).filter(~PcapLoop.status.in_(rloop.ACTIVE_STATUSES))
                .order_by(PcapLoop.finished_at.desc(), PcapLoop.created_at.desc()).first())
        return {
            "running": ({"loop_id": running.id, "site_id": running.site_id, "phase": running.phase,
                         "current_cycle": running.current_cycle or 0} if running else None),
            "last": ({"loop_id": last.id, "status": last.status, "stop_code": last.stop_code,
                      "finished_at": fmt_dt(last.finished_at) if last.finished_at else None} if last else None),
        }
    finally:
        db.close()


def _get_loop(db, loop_id: str):
    from models import PcapLoop
    row = db.query(PcapLoop).filter(PcapLoop.id == loop_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="ループが見つかりません")
    return row


@router.get("/loops/{loop_id}")
def get_loop(loop_id: str) -> dict[str, Any]:
    from models import PcapGroup, PcapLoopCycle, PcapLoopEvidence
    db = store.session()
    try:
        row = _get_loop(db, loop_id)
        cycles = (db.query(PcapLoopCycle).filter(PcapLoopCycle.loop_id == loop_id)
                  .order_by(PcapLoopCycle.cycle_no.asc()).all())
        out = _loop_summary(row)
        # 証拠（52番）は周回 × AP で増える。この応答には直近の周回の分だけ入れ、古い周回は
        # GET /loops/{loop_id}/cycles/{n}/evidence で、行を開いたときに取る（画面を開いている間の定期取得を軽くする）
        embed = {c.cycle_no for c in cycles[-EVIDENCE_EMBED_CYCLES:]} | {c.cycle_no for c in cycles if c.latest_pass_kept}
        evidence_by_cycle: dict[int, list[dict[str, Any]]] = {}
        for r in (db.query(PcapLoopEvidence).filter(PcapLoopEvidence.loop_id == loop_id,
                                                    PcapLoopEvidence.cycle_no.in_(embed))
                  .order_by(PcapLoopEvidence.id.asc()).all()):
            evidence_by_cycle.setdefault(r.cycle_no, []).append(_evidence_item(pcap_evidence.row_to_dict(r)))
        items = []
        for c in cycles:
            recaps = store.loads(c.recaptures_json, [])
            counts = store.loads(c.counts_json, {})
            # ビーコン確認（48番）の run。ファイルは「ビーコン確認」として区別して出す
            beacon_runs = {str((v.get("beacon") or {}).get("run_id")) for v in counts.values()
                           if isinstance(v, dict) and (v.get("beacon") or {}).get("run_id")}
            run_ids = [r for r in [c.pcap_run_id] + [x.get("run_id") for x in recaps] + sorted(beacon_runs) if r]
            files = []
            if run_ids:
                for g in (db.query(PcapGroup).filter(PcapGroup.run_id.in_(run_ids), PcapGroup.file_name.isnot(None))
                          .order_by(PcapGroup.id.asc()).all()):
                    files.append({"run_id": g.run_id, "capture_id": g.capture_id, "group": g.group_index,
                                  "ap_macs": store.loads(g.ap_macs, []), "file_bytes": g.file_bytes,
                                  "kind": "beacon" if g.run_id in beacon_runs else "capture"})
            items.append({
                "cycle": c.cycle_no, "status": c.status, "error": c.error,
                "restart_sent_at": fmt_dt(c.restart_sent_at) if c.restart_sent_at else None,
                "all_up_at": fmt_dt(c.all_up_at) if c.all_up_at else None,
                "capture_started_at": fmt_dt(c.capture_started_at) if c.capture_started_at else None,
                "capture_ended_at": fmt_dt(c.capture_ended_at) if c.capture_ended_at else None,
                "finished_at": fmt_dt(c.finished_at) if c.finished_at else None,
                # 画面のマスク（lib/mask.ts）はキー名で置き換え、辞書のキーは置き換えない。MAC は値として返す
                # 再送した AP と、再送を判断した根拠（evidence: 再起動の証拠が得られたか。すべて false = 証拠なし）
                "resent": _resent_items(c),
                "retries": c.retries or 0,
                "capture_redone": bool(c.capture_redone),
                "counts": [{"ap_mac": m, **v} for m, v in sorted(counts.items())],
                "recaptures": recaps,
                "pcap_run_id": c.pcap_run_id,
                "files": files,
                # 合格した判定の証拠（52番）: AP ごとにパケット 1 件の中身。最新の合格周回は pcapng が残っている
                # null = この応答には含めていない（個別の API で取る）。[] = 記録なし
                "evidence": evidence_by_cycle.get(c.cycle_no, []) if c.cycle_no in embed else None,
                "latest_pass": bool(c.latest_pass_kept),
            })
        out["cycles"] = items
        return out
    finally:
        db.close()


@router.get("/loops/{loop_id}/cycles/{cycle_no}/evidence")
def get_cycle_evidence(loop_id: str, cycle_no: int) -> dict[str, Any]:
    """1 周回の証拠（AP ごとにパケット 1 件）。GET /loops/{loop_id} に入れていない古い周回の分を、行を開いたときに取る。"""
    from models import PcapLoopCycle, PcapLoopEvidence
    db = store.session()
    try:
        _get_loop(db, loop_id)
        if not db.query(PcapLoopCycle).filter(PcapLoopCycle.loop_id == loop_id, PcapLoopCycle.cycle_no == cycle_no).first():
            raise HTTPException(status_code=404, detail="周回が見つかりません")
        rows = (db.query(PcapLoopEvidence).filter(PcapLoopEvidence.loop_id == loop_id,
                                                  PcapLoopEvidence.cycle_no == cycle_no)
                .order_by(PcapLoopEvidence.id.asc()).all())
        return {"cycle": cycle_no, "evidence": [_evidence_item(pcap_evidence.row_to_dict(r)) for r in rows]}
    finally:
        db.close()


@router.get("/loops/{loop_id}/latest-pass", dependencies=[Depends(require_admin)])
def download_latest_pass(loop_id: str):
    """最新の合格周回の pcapng（本キャプチャ・取り直し・ビーコン確認）を 1 つの zip にして返す。

    個別のファイルのダウンロード（/runs/{run_id}/files/{capture_id}）と同じ扱い（管理パスワード・ファイルの場所の検査）。
    """
    from models import PcapGroup, PcapLoopCycle, PcapRun
    db = store.session()
    try:
        _get_loop(db, loop_id)
        cyc = (db.query(PcapLoopCycle).filter(PcapLoopCycle.loop_id == loop_id, PcapLoopCycle.latest_pass_kept == 1)
               .order_by(PcapLoopCycle.cycle_no.desc()).first())
        if cyc is None:
            raise HTTPException(status_code=404, detail="最新の合格周回の pcapng がありません")
        cycle_no = cyc.cycle_no
        entries: list[tuple[str, str]] = []  # (zip 内の名前, 実ファイルのパス)
        base = os.path.realpath(store.PCAP_DIR)
        for run_id in store.cycle_run_ids(cyc):
            run = db.query(PcapRun).filter(PcapRun.id == run_id, PcapRun.loop_id == loop_id).first()
            if run is None:
                continue
            for g in (db.query(PcapGroup).filter(PcapGroup.run_id == run_id, PcapGroup.file_name.isnot(None))
                      .order_by(PcapGroup.id.asc()).all()):
                try:
                    path = os.path.realpath(store.capture_path(run.site_id, run.id, g.capture_id or ""))
                except ValueError:
                    continue
                if path.startswith(base + os.sep) and os.path.isfile(path):
                    entries.append((f"cycle{cycle_no:03d}_{run.id[:8]}_{os.path.basename(path)}", path))
    finally:
        db.close()
    if not entries:
        raise HTTPException(status_code=404, detail="最新の合格周回の pcapng がありません")
    buf = io.BytesIO()
    added = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for name, path in entries:
            try:
                z.write(path, name)
                added += 1
            except FileNotFoundError:  # 取得の途中で次の合格周回が上書きして消した
                continue
    if not added:
        raise HTTPException(status_code=404, detail="最新の合格周回の pcapng がありません")
    return Response(buf.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="loop_{loop_id[:8]}_cycle{cycle_no:03d}_pcapng.zip"'})


@router.post("/loops/{loop_id}/cancel", dependencies=[Depends(require_admin)])
def cancel_loop(loop_id: str) -> dict[str, Any]:
    with _LOCK:
        runner = _LOOPS.get(loop_id)
    if runner is None:
        raise HTTPException(status_code=409, detail="実行中ではありません")
    runner.cancel()
    return {"loop_id": loop_id, "cancelling": True, "phase": runner.phase}


@router.delete("/loops/{loop_id}", dependencies=[Depends(require_admin)])
def delete_loop(loop_id: str) -> dict[str, Any]:
    with _LOCK:
        if loop_id in _LOOPS:
            raise HTTPException(status_code=409, detail="実行中のループは削除できません。先に停止してください")
    db = store.session()
    try:
        row = _get_loop(db, loop_id)
        if row.status in rloop.ACTIVE_STATUSES:
            raise HTTPException(status_code=409, detail="実行中のループは削除できません")
    finally:
        db.close()
    store.delete_loop_data(loop_id)
    return {"loop_id": loop_id, "deleted": True}


# ---------------------------------------------------------------------------
# 起動時・定期処理
# ---------------------------------------------------------------------------


def busy_reason() -> Optional[dict]:
    """Radio Stuck Check を無効にできない理由（キャプチャ・再起動ループ・候補の判定が実行中）。無ければ None。"""
    from models import PcapLoop, PcapRun
    with _LOCK:
        site_active = dict(_SITE_ACTIVE)
        cand_active = set(_CAND_ACTIVE)
    db = store.session()
    try:
        runs = db.query(PcapRun).filter(PcapRun.status.in_(store.ACTIVE_STATUSES)).count()
        db_loops = db.query(PcapLoop).filter(PcapLoop.status.in_(rloop.ACTIVE_STATUSES)).count()
    finally:
        db.close()
    if any(v.startswith(LOOP_PREFIX) for v in site_active.values()) or db_loops:
        return {"code": "loop_running", "message": "再起動ループ検証を実行中のため、Radio Stuck Check は無効にできません。"
                "終わるか中止してから無効にしてください"}
    if site_active or runs:
        return {"code": "run_running", "message": "キャプチャを実行中のため、Radio Stuck Check は無効にできません。"
                "終わるか中止してから無効にしてください"}
    if cand_active:
        return {"code": "candidates_running", "message": "候補を判定中のため、Radio Stuck Check は無効にできません。"
                "終わってから無効にしてください"}
    return None


def startup_cleanup() -> None:
    """前回のプロセスで残った run の後始末（自分の capture id だけ止める）とローテート。"""
    try:
        n = cleanup_interrupted(api_factory)
        if n:
            logger.info(f"pcap: stopped {n} leftover capture(s) started by this app")
    except Exception:  # noqa: BLE001
        logger.exception("pcap: startup cleanup failed")
    try:
        with _LOCK:
            mine = set(_LOOPS)
        n = rloop.cleanup_interrupted_loops(exclude=mine)
        if n:
            logger.info(f"radio-check: marked {n} loop(s) interrupted by application restart")
    except Exception:  # noqa: BLE001
        logger.exception("radio-check: startup cleanup failed")
    try:
        store.rotate()
    except Exception:  # noqa: BLE001
        logger.exception("pcap: rotate failed")
