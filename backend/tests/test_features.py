"""機能ごとの有効・無効（51番）と、管理パスワードの統一のテスト。

- 依存の定義: 各機能を有効にしたときに動く収集ジョブ / 止まるジョブ
- 初回の判定: 空の DB → 全部無効、既存のデータがある DB → 全部有効、2 回目以降は判定しない
- 無効な機能の API の拒否、設定系の API は通る、すべての /api ルートが分類されている
- 管理パスワード: フラグ無し・false・true（値あり）・true（値なし）× 書き込み操作
- Radio Stuck Check の実行中は無効にできない
"""
from __future__ import annotations

import asyncio

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import admin_auth
import features
import scheduler as sched_module

KEY = "test-settings-key-0123456789"


@pytest.fixture
def db_factory(tmp_path):
    from database import Base
    import models  # noqa: F401

    eng = create_engine(f"sqlite:///{tmp_path / 'features.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng)
    yield factory, eng
    eng.dispose()


@pytest.fixture
def fake_scheduler(monkeypatch):
    """起動していないスケジューラ（ジョブは pending のまま持つ）。"""
    sch = BackgroundScheduler()
    monkeypatch.setattr(sched_module, "scheduler", sch)
    monkeypatch.setattr(sched_module, "_last_active_collections", None)
    monkeypatch.setattr(sched_module, "_persist_last_log_saved_at", lambda dt: None)
    return sch


@pytest.fixture
def app_client(db_factory, monkeypatch, fake_scheduler):
    """main.app をライフスパン無しで使う（/app/data に触らない）。DB は一時ファイル。"""
    import main
    from database import get_db
    from pcap import store
    from routers import features as features_router
    from routers import pcap as pcap_router

    factory, _ = db_factory
    monkeypatch.setattr(admin_auth, "_enabled", False)
    monkeypatch.setattr(admin_auth, "_settings_secret", "")
    monkeypatch.setattr(features_router, "session_factory", factory)
    monkeypatch.setattr(pcap_router, "gate_by_feature", True)
    store.set_session_factory(factory)

    def _get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = _get_db
    features._reset_for_tests({})
    with TestClient(main.app) as c:  # noqa: SIM117  ライフスパンは走らせない（下で無効化）
        yield c
    main.app.dependency_overrides.clear()
    store.set_session_factory(None)
    pcap_router._SITE_ACTIVE.clear()
    pcap_router._CAND_ACTIVE.clear()
    features._reset_for_tests({})


@pytest.fixture(autouse=True)
def _no_mist(monkeypatch):
    """このテストから実際の Mist には一切送らない。"""
    from mist.client import MistClient

    async def _refuse(self, *a, **k):
        raise AssertionError("Mist API must not be called from tests")

    monkeypatch.setattr(MistClient, "_request", _refuse)


@pytest.fixture(autouse=True)
def _no_lifespan(monkeypatch):
    """TestClient を with で使ってもライフスパン（/app/data・スケジューラの起動）を走らせない。"""
    import contextlib

    import main

    @contextlib.asynccontextmanager
    async def _noop(app):
        yield

    monkeypatch.setattr(main.app.router, "lifespan_context", _noop)


# ---------------------------------------------------------------------------
# 依存の定義
# ---------------------------------------------------------------------------

EXPECTED_JOBS = {
    "overview": {"poll_mist", "poll_clients", "hourly_csv_log"},
    "floormap": set(),
    "insights": {"poll_mist", "poll_clients", "insights_analysis"},
    "history": {"poll_mist", "poll_clients", "hourly_csv_log", "rf_neighbors_daily"},
    "hangap": {"poll_mist", "hourly_csv_log", "rf_neighbors_daily"},
    "floorpeak": {"poll_mist", "hourly_csv_log"},
    "rrm": {"poll_mist", "hourly_csv_log"},
    "radiocheck": set(),
    "report": set(),
}


def test_every_feature_has_a_definition():
    assert set(features.FEATURE_COLLECTIONS) == set(features.FEATURES)
    assert len(features.FEATURES) == 9
    for f, cols in features.FEATURE_COLLECTIONS.items():
        for c in cols:
            assert c in features.COLLECTIONS, (f, c)


@pytest.mark.parametrize("feature", features.FEATURES)
def test_jobs_needed_by_each_feature(feature):
    assert features.needed_jobs([feature]) == EXPECTED_JOBS[feature]


def test_no_feature_needs_no_jobs():
    assert features.needed_jobs([]) == set()
    assert features.active_collections([]) == set()


def test_requires_pulls_in_source_collection():
    # CSV は DB から書き出すので、元の収集も動かす
    assert "ap_stats" in features.active_collections(["floorpeak"])
    assert "client_stats" in features.active_collections(["history"])


def test_sync_jobs_starts_and_stops(fake_scheduler):
    features._reset_for_tests({"radiocheck": True})
    assert sched_module.sync_jobs()["added"] == []
    assert {j.id for j in fake_scheduler.get_jobs()} == set()

    features._reset_for_tests({"radiocheck": True, "floorpeak": True})
    res = sched_module.sync_jobs()
    assert set(res["added"]) == {"poll_mist", "hourly_csv_log"}
    assert {j.id for j in fake_scheduler.get_jobs()} == {"poll_mist", "hourly_csv_log"}

    features._reset_for_tests({"radiocheck": True, "floorpeak": True, "insights": True})
    res = sched_module.sync_jobs()
    assert set(res["added"]) == {"poll_clients", "insights_analysis"}

    features._reset_for_tests({"radiocheck": True})
    res = sched_module.sync_jobs()
    assert set(res["removed"]) == {"poll_mist", "poll_clients", "hourly_csv_log", "insights_analysis"}
    assert {j.id for j in fake_scheduler.get_jobs()} == set()
    features._reset_for_tests({})


def test_resuming_csv_log_starts_from_now(fake_scheduler, monkeypatch):
    """止まっていた CSV ログを再開しても、止まっていた期間の行を一度に書き出さない。"""
    from datetime import datetime, timedelta, timezone

    old = datetime.now(timezone.utc) - timedelta(days=5)
    monkeypatch.setattr(sched_module, "last_log_saved_at", old)
    monkeypatch.setattr(sched_module, "last_client_log_saved_at", old)
    # 起動時の最初の同期では起点を変えない（既存の環境は続きから書く）
    features._reset_for_tests({"overview": True})
    sched_module.sync_jobs()
    assert sched_module.last_log_saved_at == old
    # overview だけ（ap_stats は動くがログは止まっている）→ floorpeak を有効にすると AP のログだけ起点が今になる
    features._reset_for_tests({"overview": True, "floorpeak": True})
    sched_module.sync_jobs()
    assert sched_module.last_log_saved_at > old + timedelta(days=4)
    assert sched_module.last_client_log_saved_at == old
    # history で client_log も再開
    features._reset_for_tests({"overview": True, "floorpeak": True, "history": True})
    sched_module.sync_jobs()
    assert sched_module.last_client_log_saved_at > old + timedelta(days=4)
    features._reset_for_tests({})


def test_housekeeping_jobs_do_not_depend_on_features(fake_scheduler):
    features._reset_for_tests({})
    sched_module.add_housekeeping_jobs()
    sched_module.sync_jobs()
    assert {j.id for j in fake_scheduler.get_jobs()} == set(features.HOUSEKEEPING_JOBS)


def test_reschedule_while_stopped_only_stores_value(fake_scheduler):
    features._reset_for_tests({})
    sched_module.sync_jobs()
    assert sched_module.reschedule_if_running("poll_mist", "interval", seconds=60) is False


def test_hourly_job_runs_only_needed_steps(monkeypatch):
    calls = []

    def rec(name):
        async def _f(*a, **k):
            calls.append(name)
        return _f

    monkeypatch.setattr(sched_module, "save_ap_metrics_log", rec("ap_metrics_log"))
    monkeypatch.setattr(sched_module, "save_floormap_log", rec("floormap_log"))
    monkeypatch.setattr(sched_module, "save_sle_log", rec("sle_log"))
    monkeypatch.setattr(sched_module, "save_client_log", rec("client_log"))
    monkeypatch.setattr(sched_module, "save_ap_events_log", rec("ap_events"))

    features._reset_for_tests({"floorpeak": True})
    asyncio.run(sched_module.save_hourly_logs())
    assert calls == ["ap_metrics_log", "floormap_log"]

    calls.clear()
    features._reset_for_tests({"overview": True})
    asyncio.run(sched_module.save_hourly_logs())
    assert calls == ["ap_events"]

    calls.clear()
    features._reset_for_tests({"history": True})
    asyncio.run(sched_module.save_hourly_logs())
    assert calls == ["ap_metrics_log", "floormap_log", "sle_log", "client_log", "ap_events"]

    calls.clear()
    features._reset_for_tests({"radiocheck": True, "report": True, "floormap": True})
    asyncio.run(sched_module.save_hourly_logs())
    assert calls == []
    features._reset_for_tests({})


# ---------------------------------------------------------------------------
# 初回の判定
# ---------------------------------------------------------------------------


def test_initialize_empty_db_is_new_all_disabled(db_factory):
    factory, eng = db_factory
    assert features.initialize(factory, eng) == "new"
    assert features.enabled_features() == []


def test_initialize_existing_db_all_enabled(db_factory):
    from models import Credentials

    factory, eng = db_factory
    db = factory()
    db.add(Credentials(name="Default", mist_api_token="", mist_org_id="test-org-id", is_active=1))
    db.commit()
    db.close()
    assert features.initialize(factory, eng) == "existing"
    assert features.enabled_features() == list(features.FEATURES)


def test_initialize_decides_only_once(db_factory):
    from models import AppSettings, FeatureInit

    factory, eng = db_factory
    assert features.initialize(factory, eng) == "new"
    features.set_enabled(factory, "rrm", True)
    # 2 回目: データが増えても判定し直さない（記録と保存した状態をそのまま使う）
    db = factory()
    db.add(AppSettings(id=1, timezone="Asia/Tokyo"))
    db.commit()
    db.close()
    features._reset_for_tests({})
    assert features.initialize(factory, eng) == "new"
    assert features.enabled_features() == ["rrm"]
    db = factory()
    assert db.query(FeatureInit).count() == 1
    db.close()


# ---------------------------------------------------------------------------
# API の分類と拒否
# ---------------------------------------------------------------------------


def _api_routes():
    import main
    from fastapi.routing import APIRoute

    out = []
    for r in main.app.routes:
        if isinstance(r, APIRoute) and r.path.startswith("/api/"):
            for m in r.methods:
                # パスのパラメータは実際の値の形に置き換える
                path = r.path
                for name in r.param_convertors:
                    path = path.replace("{" + name + "}", "x1")
                out.append((m, path, r.path))
    return out


def test_every_api_route_is_classified():
    routes = _api_routes()
    assert len(routes) > 100
    missing = [(m, p) for m, p, _ in routes if features.classify(m, p) is None]
    assert missing == []


def test_settings_routes_are_always_allowed():
    for m, p in (("GET", "/api/settings"), ("POST", "/api/settings"), ("GET", "/api/credentials"),
                 ("POST", "/api/credentials/1/activate"), ("GET", "/api/features"),
                 ("PUT", "/api/features/rrm"), ("GET", "/api/sites/all")):
        assert features.classify(m, p) == features.SETTINGS, (m, p)


def test_route_classification_examples():
    c = features.classify
    assert c("GET", "/api/sites") == {"overview", "history", "radiocheck"}
    assert c("GET", "/api/sites/abc") == {"overview"}
    assert c("GET", "/api/sites/abc/aps") == {"overview", "history", "hangap", "floorpeak", "rrm"}
    assert c("GET", "/api/hangap/results") == {"hangap", "report"}
    assert c("DELETE", "/api/hangap/results/x") == {"hangap"}
    assert c("GET", "/api/pcap/loops/status") == {"radiocheck"}
    assert c("POST", "/api/poll-now") == features.features_using("ap_stats")
    assert c("POST", "/api/snapshots") == features.features_using("ap_metrics_log")
    assert c("GET", "/api/snapshots") == {"history"}


def test_all_disabled_rejects_feature_apis_and_allows_settings(app_client):
    c = app_client
    features._reset_for_tests({})
    for path in ("/api/insights", "/api/sites", "/api/pcap/runs", "/api/hangap/results", "/api/report/jobs/x",
                 "/api/floor-map/sites", "/api/logs", "/api/tags"):
        r = c.get(path)
        assert r.status_code == 403, path
        assert r.json()["detail"]["code"] == "feature_disabled"
        assert r.json()["detail"]["features"]
    assert c.post("/api/poll-now").status_code == 403
    assert c.get("/api/settings").status_code == 200
    assert c.get("/api/features").status_code == 200
    assert c.get("/api/credentials").status_code == 200
    assert c.get("/health").status_code == 200


def test_enabling_one_feature_opens_only_its_apis(app_client):
    c = app_client
    features._reset_for_tests({"report": True})
    assert c.get("/api/report/jobs/x").status_code == 404  # 通る（ジョブが無いだけ）
    assert c.get("/api/hangap/results").status_code != 403  # Report が保存済み結果の一覧を読む
    assert c.post("/api/hangap/analyze", json={}).status_code == 403
    assert c.get("/api/insights").status_code == 403
    assert c.post("/api/poll-now").status_code == 403  # Report は AP の統計を使わない


def test_toggle_api_persists_and_syncs_jobs(app_client, fake_scheduler, db_factory):
    from models import FeatureState

    c = app_client
    factory, _ = db_factory
    features._reset_for_tests({})
    r = c.put("/api/features/rrm", json={"enabled": True})
    assert r.status_code == 200 and r.json()["changed"] is True
    assert set(r.json()["jobs"]["added"]) == {"poll_mist", "hourly_csv_log"}
    assert {j.id for j in fake_scheduler.get_jobs()} == {"poll_mist", "hourly_csv_log"}
    db = factory()
    assert db.get(FeatureState, "rrm").enabled == 1
    db.close()
    assert c.get("/api/rrm/results").status_code != 403
    listed = {f["id"]: f["enabled"] for f in c.get("/api/features").json()["features"]}
    assert listed["rrm"] is True and listed["insights"] is False

    r = c.put("/api/features/rrm", json={"enabled": False})
    assert set(r.json()["jobs"]["removed"]) == {"poll_mist", "hourly_csv_log"}
    assert c.get("/api/rrm/results").status_code == 403
    assert c.put("/api/features/nope", json={"enabled": True}).status_code == 404


# ---------------------------------------------------------------------------
# Radio Stuck Check の実行中は無効にできない
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("state,code", [
    ({"site_active": {"s1": "run-1"}}, "run_running"),
    ({"site_active": {"s1": "loop:abc"}}, "loop_running"),
    ({"cand": {"s1"}}, "candidates_running"),
])
def test_radiocheck_cannot_be_disabled_while_running(app_client, state, code):
    from routers import pcap

    c = app_client
    features._reset_for_tests({"radiocheck": True})
    pcap._SITE_ACTIVE.update(state.get("site_active", {}))
    pcap._CAND_ACTIVE.update(state.get("cand", set()))
    r = c.put("/api/features/radiocheck", json={"enabled": False})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "feature_busy"
    assert r.json()["detail"]["reason"] == code
    assert features.is_enabled("radiocheck")
    pcap._SITE_ACTIVE.clear()
    pcap._CAND_ACTIVE.clear()
    assert c.put("/api/features/radiocheck", json={"enabled": False}).status_code == 200
    assert not features.is_enabled("radiocheck")


def test_radiocheck_db_run_blocks_disable(app_client, db_factory):
    from models import PcapRun

    c = app_client
    factory, _ = db_factory
    features._reset_for_tests({"radiocheck": True})
    db = factory()
    db.add(PcapRun(id="r" * 32, site_id="00000000-0000-4000-8000-000000000001", status="running"))
    db.commit()
    db.close()
    r = c.put("/api/features/radiocheck", json={"enabled": False})
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "run_running"


def test_pcap_start_refused_after_disable_inside_lock():
    from fastapi import HTTPException

    from routers import pcap

    features._reset_for_tests({})
    old = pcap.gate_by_feature
    pcap.gate_by_feature = True
    try:
        with pytest.raises(HTTPException) as ei:
            with pcap._LOCK:
                pcap._ensure_enabled_locked()
        assert ei.value.status_code == 403
    finally:
        pcap.gate_by_feature = old


# ---------------------------------------------------------------------------
# 管理パスワード（4 通り × 書き込み操作）
# ---------------------------------------------------------------------------


def _writes(c, headers):
    return {
        "toggle": c.put("/api/features/report", json={"enabled": True}, headers=headers),
        "settings": c.post("/api/settings", json={}, headers=headers),
        "credentials": c.post("/api/credentials", json={
            "name": "t", "mist_api_token": "x", "mist_org_id": "test-org-id",
            "mist_base_url": "https://api.mist.com/api/v1"}, headers=headers),
        "capture_token": c.put("/api/pcap/capture-token", json={"token": "CAPTURE-FAKE-1234567890"},
                               headers=headers),
        "pcap_run": c.post("/api/pcap/runs", json={}, headers=headers),
        "loop": c.post("/api/pcap/loops", json={}, headers=headers),
        "tags": c.delete("/api/tags/aps/x1", headers=headers),
    }


@pytest.mark.parametrize("flag,secret,header,expect", [
    (None, "", None, "open"),               # フラグ無し（値があっても無効）
    (None, KEY, None, "open"),
    ("false", KEY, None, "open"),
    ("true", KEY, None, 401),               # 有効・値あり・キー無し
    ("true", KEY, "wrong", 401),
    ("true", KEY, KEY, "open"),
    ("true", "", KEY, 403),                 # 有効・値なし（fail-closed）
    ("true", "   ", "   ", 403),
])
def test_admin_password_modes(app_client, monkeypatch, flag, secret, header, expect):
    c = app_client
    monkeypatch.setattr(admin_auth, "_enabled", admin_auth.parse_enabled(flag))
    monkeypatch.setattr(admin_auth, "_settings_secret", secret)
    features._reset_for_tests({f: True for f in features.FEATURES})
    hdr = {"X-Settings-Key": header} if header is not None else {}
    res = _writes(c, hdr)
    for name, r in res.items():
        if expect == "open":
            assert r.status_code not in (401, 403), (name, r.status_code, r.text)
        else:
            assert r.status_code == expect, (name, r.status_code, r.text)
            if expect == 403:
                assert "SETTINGS_SECRET" in r.text
    # 読み取りはどの場合もキー不要
    assert c.get("/api/features").status_code == 200
    assert c.get("/api/settings").status_code == 200


@pytest.mark.parametrize("host", ["x#", "a/b", "x?y"])
def test_host_header_cannot_bypass_gates(app_client, monkeypatch, host):
    """request.url は Host ヘッダから組み立て直すので、パスの判定は scope["path"] で行う。"""
    c = app_client
    features._reset_for_tests({})
    assert c.get("/api/insights", headers={"host": host}).status_code == 403
    monkeypatch.setattr(admin_auth, "_enabled", True)
    monkeypatch.setattr(admin_auth, "_settings_secret", KEY)
    features._reset_for_tests({f: True for f in features.FEATURES})
    assert c.delete("/api/tags/aps/x1", headers={"host": host}).status_code == 401
    assert c.post("/api/poll-now", headers={"host": host}).status_code == 401


def test_parse_enabled_values():
    assert admin_auth.parse_enabled(None) is False
    assert admin_auth.parse_enabled("") is False
    assert admin_auth.parse_enabled("false") is False
    assert admin_auth.parse_enabled("no") is False
    assert admin_auth.parse_enabled("TRUE") is True
    assert admin_auth.parse_enabled(" true ") is True
    assert admin_auth.parse_enabled("1") is False  # .env.example どおり true だけ


def test_features_payload_reports_admin_status(app_client, monkeypatch):
    c = app_client
    monkeypatch.setattr(admin_auth, "_enabled", True)
    monkeypatch.setattr(admin_auth, "_settings_secret", KEY)
    body = c.get("/api/features").json()
    assert body["admin"] == {"enabled": True, "configured": True}
    assert KEY not in str(body)
    assert body["collections"]["ap_stats"]["schedule"]["kind"] == "interval"
