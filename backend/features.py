"""機能ごとの有効・無効（51番）。**依存の定義はこのファイルの定数 1 か所だけ。**

画面の一覧・収集ジョブの開始／停止・API の拒否は、すべてここの定義から決める。

- ``FEATURES``: 左ナビの 9 機能。設定（環境・トークン・機能の切り替え・収集間隔など）は機能ではなく常に使える
- ``COLLECTIONS``: 裏で動くデータ収集・定期分析。スケジューラのジョブ（または毎時ジョブの中の手順）
- ``FEATURE_COLLECTIONS``: 機能 → その機能が使う収集。**どの有効な機能も使わない収集は止まる**
- ``ROUTE_RULES``: ``/api/*`` → どの機能のものか（どれか 1 つでも有効なら通す）。
  ``SETTINGS`` は常に通す。収集を指定した規則は「その収集を使う機能」のどれかが有効なら通す

状態は DB（``feature_states``）に保存し、プロセス内にキャッシュする（毎リクエスト DB を読まない）。
切り替えは ``set_enabled`` を通し、呼び出し側がスケジューラのジョブを付け直す（再起動不要）。
"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import inspect, text

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 定義
# ---------------------------------------------------------------------------

#: 左ナビの順。フロントの lib/nav.ts の NavId と同じ ID を使う
FEATURES: tuple[str, ...] = (
    "overview", "floormap", "insights", "history", "hangap", "floorpeak", "rrm", "radiocheck", "report",
)


@dataclass(frozen=True)
class Collection:
    #: スケジューラのジョブ ID（毎時ジョブの中の手順は "hourly_csv_log"）
    job_id: str
    #: 呼ぶ Mist API（説明・棚卸し用）
    mist_api: tuple[str, ...]
    #: 作るデータ
    produces: tuple[str, ...]
    #: 先に動いている必要がある収集（DB から CSV に書き出すものなど）
    requires: tuple[str, ...] = ()


#: 毎時ジョブ（hourly_csv_log）の中の手順。どれか 1 つでも必要なら毎時ジョブが動く
HOURLY_JOB_ID = "hourly_csv_log"

COLLECTIONS: dict[str, Collection] = {
    "ap_stats": Collection(
        job_id="poll_mist",
        mist_api=("GET /orgs/{org}/sites", "GET /orgs/{org}/deviceprofiles", "GET /orgs/{org}/rftemplates",
                  "GET /sites/{site}/stats/devices", "GET /sites/{site}/devices"),
        produces=("ap_metrics", "radio_config_current", "radio_config_changes"),
    ),
    "client_stats": Collection(
        job_id="poll_clients",
        mist_api=("GET /orgs/{org}/sites", "GET /sites/{site}/stats/devices", "GET /sites/{site}/stats/clients"),
        produces=("client_metrics",),
    ),
    "ap_metrics_log": Collection(
        job_id=HOURLY_JOB_ID,
        mist_api=("GET /orgs/{org}/sites",),
        produces=("logs/ap_metrics_*.csv", "snapshots"),
        requires=("ap_stats",),
    ),
    "client_log": Collection(
        job_id=HOURLY_JOB_ID,
        mist_api=(),
        produces=("logs/client_metrics_*.csv",),
        requires=("client_stats",),
    ),
    "floormap_log": Collection(
        job_id=HOURLY_JOB_ID,
        mist_api=("GET /orgs/{org}/sites", "GET /sites/{site}/maps", "GET /sites/{site}/stats/devices"),
        produces=("logs/floormap_*_summary.csv",),
    ),
    "sle_log": Collection(
        job_id=HOURLY_JOB_ID,
        mist_api=("GET /orgs/{org}/sites", "GET /sites/{site}/stats/devices",
                  "GET /sites/{site}/sle/ap/{ap}/metric/{metric}/summary"),
        produces=("logs/sle_*.csv",),
    ),
    "ap_events": Collection(
        job_id=HOURLY_JOB_ID,
        mist_api=("GET /orgs/{org}/sites", "GET /sites/{site}/devices/events/search",
                  "GET /sites/{site}/stats/devices"),
        produces=("ap_events", "logs/ap_events_*.csv"),
    ),
    "rf_neighbors": Collection(
        job_id="rf_neighbors_daily",
        mist_api=("GET /orgs/{org}/sites", "GET /sites/{site}/stats/devices",
                  "GET /sites/{site}/rrm/neighbors/band/{band}"),
        produces=("logs/rf_neighbors_*.csv",),
    ),
    "insights_analysis": Collection(
        job_id="insights_analysis",
        mist_api=(),
        produces=("insights",),
        requires=("ap_stats", "client_stats"),
    ),
}

#: 毎時ジョブの手順の順（従来と同じ順で書き出す）
HOURLY_STEPS: tuple[str, ...] = ("ap_metrics_log", "floormap_log", "sle_log", "client_log", "ap_events")

FEATURE_COLLECTIONS: dict[str, tuple[str, ...]] = {
    # AP 詳細の統計グラフ・無線設定（ap_metrics / radio_config_*）、クライアント詳細（client_metrics）、
    # AP 詳細のイベント（ap_events）。一覧・SLE・接続中クライアントはその場で Mist から取る
    "overview": ("ap_stats", "client_stats", "ap_events"),
    # 表示はすべてその場で Mist から取る（マップ・画像・AP 位置）
    "floormap": (),
    # 定期分析は ap_metrics / client_metrics / radio_config_* を読む
    "insights": ("ap_stats", "client_stats", "insights_analysis"),
    # data/logs の全種類のログを一覧・ダウンロードする画面
    "history": ("ap_metrics_log", "client_log", "floormap_log", "sle_log", "ap_events", "rf_neighbors"),
    # hangap の入力: ap_metrics・ap_events・rf_neighbors の CSV
    "hangap": ("ap_metrics_log", "ap_events", "rf_neighbors"),
    # floorpeak の入力: ap_metrics の CSV、フロア名は floormap_*_summary.csv
    "floorpeak": ("ap_metrics_log", "floormap_log"),
    # rrm の入力: ap_metrics・ap_events の CSV
    "rrm": ("ap_metrics_log", "ap_events"),
    # キャプチャ・候補・再起動ループはすべて操作したときにだけ Mist を呼ぶ
    "radiocheck": (),
    # 元データは hangap / floorpeak / rrm の保存済み結果だけ（新しい分析も収集もしない）
    "report": (),
}

#: 機能に関係なく常に動く後片付け（Mist API を呼ばない。保持日数の設定に従ってローカルのデータを消す）
HOUSEKEEPING_JOBS: tuple[str, ...] = ("prune_metrics", "log_rotate", "pcap_rotate")

SETTINGS = "settings"

# (メソッド or None, パスの正規表現, 機能の集合 or SETTINGS)。上から順に最初に一致したものを使う。
# 値に "collection:<id>" を書くと「その収集を使う機能」に展開する。
_RAW_ROUTE_RULES: tuple[tuple[Optional[str], str, object], ...] = (
    # ── 設定（常に使える）
    (None, r"/api/settings", SETTINGS),
    (None, r"/api/credentials(/.*)?", SETTINGS),
    (None, r"/api/features(/.*)?", SETTINGS),
    # 監視対象サイトの選択（設定画面）に使う全サイト一覧
    (None, r"/api/sites/all", SETTINGS),
    # ── 手動実行（その収集を使う機能のどれかが有効なときだけ）
    ("POST", r"/api/poll-now", "collection:ap_stats"),
    ("POST", r"/api/ap-events/backfill", "collection:ap_events"),
    ("POST", r"/api/snapshots", "collection:ap_metrics_log"),
    ("POST", r"/api/logs/floormap/save", "collection:floormap_log"),
    # ── Site Overview
    (None, r"/api/sites/[^/]+/(radio-config-summary|sle|clients)", {"overview"}),
    (None, r"/api/sites/[^/]+/aps", {"overview", "history", "hangap", "floorpeak", "rrm"}),
    (None, r"/api/sites", {"overview", "history", "radiocheck"}),
    (None, r"/api/sites/[^/]+", {"overview"}),
    (None, r"/api/aps/.*", {"overview"}),
    (None, r"/api/clients/list", {"history"}),
    (None, r"/api/clients/.*", {"overview"}),
    # タグは Site Overview の AP・クライアントに付ける注記（タグ一覧の画面もその場で Mist から AP を引く）
    (None, r"/api/tags(/.*)?", {"overview"}),
    # スナップショット DB（/snapshot/[slot] は Site Overview と Floor Map の過去の表示）
    ("GET", r"/api/snapshot-db", {"overview", "floormap", "history"}),
    (None, r"/api/snapshot-db", {"overview", "floormap"}),
    (None, r"/api/snapshot-db/upload", {"overview", "floormap"}),
    (None, r"/api/snapshot-db/[^/]+/floor-map/.*", {"floormap"}),
    (None, r"/api/snapshot-db/[^/]+/download", {"overview", "floormap", "history"}),
    (None, r"/api/snapshot-db/.*", {"overview"}),
    # ── Floor Map
    (None, r"/api/floor-map/.*", {"floormap"}),
    # ── Insights
    (None, r"/api/insights(/.*)?", {"insights"}),
    # ── History（ログ・CSV スナップショット）
    (None, r"/api/logs(/.*)?", {"history"}),
    (None, r"/api/snapshots(/.*)?", {"history"}),
    # 仮名化ダウンロード・復元は、ログや分析結果をダウンロードする画面で使う
    (None, r"/api/pseudonymize(/.*)?", {"history", "hangap", "floorpeak", "rrm"}),
    # ── 分析（保存済み結果の一覧は Report も読む）
    ("GET", r"/api/hangap/results", {"hangap", "report"}),
    (None, r"/api/hangap(/.*)?", {"hangap"}),
    ("GET", r"/api/floorpeak/results", {"floorpeak", "report"}),
    (None, r"/api/floorpeak(/.*)?", {"floorpeak"}),
    ("GET", r"/api/rrm/results", {"rrm", "report"}),
    (None, r"/api/rrm(/.*)?", {"rrm"}),
    (None, r"/api/report(/.*)?", {"report"}),
    # ── Radio Stuck Check
    (None, r"/api/pcap(/.*)?", {"radiocheck"}),
)


def features_using(collection: str) -> frozenset[str]:
    """その収集を（requires を辿って）使う機能。"""
    out = set()
    for f in FEATURES:
        if collection in _expand_collections(FEATURE_COLLECTIONS.get(f, ())):
            out.add(f)
    return frozenset(out)


def _expand_collections(names: Iterable[str]) -> set[str]:
    out: set[str] = set()
    stack = list(names)
    while stack:
        c = stack.pop()
        if c in out:
            continue
        out.add(c)
        stack.extend(COLLECTIONS[c].requires)
    return out


def _compile_rules():
    rules = []
    for method, pattern, target in _RAW_ROUTE_RULES:
        if isinstance(target, str) and target.startswith("collection:"):
            target = features_using(target.split(":", 1)[1])
        elif isinstance(target, set):
            target = frozenset(target)
        rules.append((method, re.compile(rf"^{pattern}$"), target))
    return tuple(rules)


ROUTE_RULES = _compile_rules()


def classify(method: str, path: str):
    """``/api/*`` のパスがどの機能のものか。SETTINGS、機能の集合、または分類なし（None）。"""
    m = (method or "").upper()
    for rule_method, regex, target in ROUTE_RULES:
        if rule_method is not None and rule_method != m:
            continue
        if regex.match(path):
            return target
    return None


# ---------------------------------------------------------------------------
# 状態（DB + キャッシュ）
# ---------------------------------------------------------------------------

_LOCK = threading.RLock()
_STATE: dict[str, bool] = {}
_UPDATED: dict[str, Optional[datetime]] = {}
_INIT: dict[str, object] = {"mode": None, "decided_at": None}


def is_enabled(feature: str) -> bool:
    with _LOCK:
        return bool(_STATE.get(feature, False))


def enabled_features() -> list[str]:
    with _LOCK:
        return [f for f in FEATURES if _STATE.get(f, False)]


def active_collections(enabled: Optional[Iterable[str]] = None) -> set[str]:
    """有効な機能が使う収集（requires を含む）。"""
    feats = list(enabled) if enabled is not None else enabled_features()
    names: list[str] = []
    for f in feats:
        names.extend(FEATURE_COLLECTIONS.get(f, ()))
    return _expand_collections(names)


def collection_active(name: str) -> bool:
    return name in active_collections()


def needed_jobs(enabled: Optional[Iterable[str]] = None) -> set[str]:
    """動いているべきスケジューラのジョブ ID（後片付けのジョブは含めない。常に動く）。"""
    return {COLLECTIONS[c].job_id for c in active_collections(enabled)}


def denied_by(method: str, path: str) -> Optional[dict]:
    """そのリクエストを機能の無効で拒否するなら理由（dict）、通すなら None。"""
    if not path.startswith("/api/"):
        return None
    target = classify(method, path)
    if target == SETTINGS:
        return None
    if target is None:
        # 分類の漏れは拒否する（tests/test_features.py が全ルートの分類を確かめる）
        return {"code": "feature_unclassified", "features": [],
                "message": "この API はどの機能にも分類されていません"}
    feats = sorted(target, key=FEATURES.index)
    if any(is_enabled(f) for f in feats):
        return None
    return {"code": "feature_disabled", "features": feats,
            "message": f"この機能は無効です（{', '.join(feats)}）。設定の「機能」で有効にしてください"}


def _row_counts(conn, tables: Iterable[str]) -> int:
    insp = inspect(conn)
    existing = set(insp.get_table_names())
    total = 0
    for t in tables:
        if t in existing:
            total += conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar() or 0
    return total


#: これらのどれかに行がある DB は「既存の環境」（更新前から使っている）
EXISTING_MARKER_TABLES: tuple[str, ...] = (
    "credentials", "app_settings", "ap_metrics", "client_metrics", "snapshots", "pcap_runs",
)


def initialize(session_factory, engine) -> str:
    """初回起動時の判定（C-03）と、状態の読み込み。

    **資格情報のシード（_init_credentials）や AppSettings の作成より前に呼ぶ。**
    判定は 1 回だけ行い ``feature_init`` に記録する。2 回目以降は記録をそのまま使う。
    戻り値は判定の結果（"new" / "existing"）。
    """
    from models import FeatureInit, FeatureState

    db = session_factory()
    try:
        init = db.query(FeatureInit).first()
        if init is None:
            with engine.connect() as conn:
                existing = _row_counts(conn, EXISTING_MARKER_TABLES) > 0
            mode = "existing" if existing else "new"
            now = datetime.now(timezone.utc)
            db.add(FeatureInit(id=1, mode=mode, decided_at=now))
            for f in FEATURES:
                if db.get(FeatureState, f) is None:
                    db.add(FeatureState(feature=f, enabled=1 if existing else 0, updated_at=now))
            db.commit()
            init = db.query(FeatureInit).first()
            logger.info(f"[FEATURES] First start: {mode} environment -> all features "
                        f"{'enabled' if existing else 'disabled'}")
        # 後から増えた機能は無効で足す
        for f in FEATURES:
            if db.get(FeatureState, f) is None:
                db.add(FeatureState(feature=f, enabled=0, updated_at=datetime.now(timezone.utc)))
        db.commit()
        rows = {r.feature: r for r in db.query(FeatureState).all()}
        with _LOCK:
            _STATE.clear()
            _UPDATED.clear()
            for f in FEATURES:
                r = rows.get(f)
                _STATE[f] = bool(r.enabled) if r else False
                _UPDATED[f] = r.updated_at if r else None
            _INIT["mode"] = init.mode
            _INIT["decided_at"] = init.decided_at
        logger.info(f"[FEATURES] Enabled: {enabled_features() or 'none'}")
        return init.mode
    finally:
        db.close()


def set_enabled(session_factory, feature: str, enabled: bool) -> None:
    from models import FeatureState

    if feature not in FEATURES:
        raise KeyError(feature)
    now = datetime.now(timezone.utc)
    db = session_factory()
    try:
        row = db.get(FeatureState, feature)
        if row is None:
            row = FeatureState(feature=feature)
            db.add(row)
        row.enabled = 1 if enabled else 0
        row.updated_at = now
        db.commit()
    finally:
        db.close()
    with _LOCK:
        _STATE[feature] = bool(enabled)
        _UPDATED[feature] = now
    logger.info(f"[FEATURES] {feature} -> {'enabled' if enabled else 'disabled'}")


def snapshot() -> dict:
    """画面用の状態一覧。"""
    with _LOCK:
        state = dict(_STATE)
        updated = dict(_UPDATED)
        init = dict(_INIT)
    active = active_collections([f for f in FEATURES if state.get(f)])
    return {
        "features": [
            {"id": f, "enabled": bool(state.get(f)), "updated_at": updated.get(f),
             "collections": sorted(_expand_collections(FEATURE_COLLECTIONS[f]))}
            for f in FEATURES
        ],
        "collections": {c: {"active": c in active, "job_id": COLLECTIONS[c].job_id} for c in COLLECTIONS},
        "initial_mode": init.get("mode"),
        "decided_at": init.get("decided_at"),
    }


def _reset_for_tests(state: Optional[dict[str, bool]] = None) -> None:
    with _LOCK:
        _STATE.clear()
        _UPDATED.clear()
        for f in FEATURES:
            _STATE[f] = bool((state or {}).get(f, False))
            _UPDATED[f] = None
