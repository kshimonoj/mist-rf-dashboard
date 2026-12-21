"""/api/pcap: 実行・結果・キャンセル・削除・トークン（値が出ないこと）。Mist はモック。"""
from __future__ import annotations

import logging
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import _pcapsynth as S
from conftest import FAKE_JWT, SITE, FakeApi, ap_stat
from routers import pcap as api_mod

SETTINGS_KEY = "fake-settings-secret"

A, B = "020000000001", "020000000002"
STATS = [ap_stat(A, "A", 36, "020000a00010"), ap_stat(B, "B", 36, "020000b00010")]
TOKEN = "CAPTURE-TOKEN-SECRET-abcdef0123456789"


@pytest.fixture
def client(pcap_db, tmp_path, monkeypatch):
    from models import Credentials
    db = pcap_db()
    db.add(Credentials(name="Test", mist_api_token="READ-TOKEN-SECRET-999", mist_org_id="test-org-id",
                       mist_base_url="https://api.mist.com/api/v1", is_active=1))
    db.commit()
    db.close()
    monkeypatch.setattr(api_mod.store, "PCAP_DIR", str(tmp_path / "pcaps"))
    fake = FakeApi(STATS, lambda aps: [S.frame(5180, *S.BEACON, S.BCAST, "020000990011")])
    holder = {"api": fake}

    def factory(cred_id):
        real = api_mod._default_api_factory(cred_id)  # トークン未設定なら None
        return holder["api"] if real is not None else None
    monkeypatch.setattr(api_mod, "api_factory", factory)
    monkeypatch.setattr("pcap.runner.URL_POLL_SECONDS", 0)
    # 管理パスワードを有効（SETTINGS_SECRET_ENABLED=true）にし、テスト用の値を設定して送る
    import admin_auth as cred
    monkeypatch.setattr(cred, "_settings_secret", SETTINGS_KEY)
    monkeypatch.setattr(cred, "_enabled", True)  # SETTINGS_SECRET_ENABLED=true
    app = FastAPI()
    app.include_router(api_mod.router)
    with TestClient(app, headers={"X-Settings-Key": SETTINGS_KEY}) as c:
        yield c, fake
    api_mod._RUNNERS.clear()
    api_mod._SITE_ACTIVE.clear()


def _wait(c, rid, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        r = c.get(f"/api/pcap/runs/{rid}").json()
        if r["status"] not in ("queued", "running"):
            return r
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_without_capture_token_the_standard_token_is_used(client):
    """キャプチャ用トークンは任意。未設定なら標準のトークンで起動し、設定すればキャプチャ用を使う。"""
    from types import SimpleNamespace
    c, _ = client
    st = c.get("/api/pcap/capture-token").json()
    assert st["configured"] is False and st["token_source"] == "standard"
    r = c.post("/api/pcap/runs", json={"site_id": SITE})
    assert r.status_code == 202
    _wait(c, r.json()["run_id"])
    assert c.put("/api/pcap/capture-token", json={"token": TOKEN}).json()["token_source"] == "capture"
    assert c.get("/api/pcap/capture-token").json()["token_source"] == "capture"
    assert c.delete("/api/pcap/capture-token").json()["token_source"] == "standard"

    std = SimpleNamespace(mist_api_token="READ-TOKEN-SECRET-999", capture_api_token=None,
                          mist_base_url="https://api.mist.com/api/v1")
    api = api_mod._api_for_credential(std)
    assert api._cap == api._read == {"Authorization": "Token READ-TOKEN-SECRET-999"}
    cap = SimpleNamespace(**{**vars(std), "capture_api_token": TOKEN})
    assert api_mod._api_for_credential(cap)._cap == {"Authorization": f"Token {TOKEN}"}
    assert api_mod._api_for_credential(cap)._read == {"Authorization": "Token READ-TOKEN-SECRET-999"}
    assert api_mod._api_for_credential(SimpleNamespace(**{**vars(std), "mist_api_token": None})) is None


def test_token_value_never_returned_or_logged(client, caplog):
    c, fake = client
    caplog.set_level(logging.DEBUG)
    bodies = []
    r = c.put("/api/pcap/capture-token", json={"token": TOKEN}); bodies.append(r.text)
    assert r.status_code == 200 and r.json()["configured"] is True
    r = c.get("/api/pcap/capture-token"); bodies.append(r.text)
    assert r.json() == {"configured": True, "token_source": "capture", "environment": "Test"}
    r = c.post("/api/pcap/runs", json={"site_id": SITE, "seconds": 3}); bodies.append(r.text)
    rid = r.json()["run_id"]
    bodies.append(str(_wait(c, rid)))
    bodies.append(c.get(f"/api/pcap/runs/{rid}/result?include_excluded=true").text)
    bodies.append(c.get("/api/pcap/runs").text)
    r = c.delete("/api/pcap/capture-token"); bodies.append(r.text)
    assert r.json()["configured"] is False
    text = "\n".join(bodies) + "\n" + caplog.text
    for secret in (TOKEN, TOKEN[:8], "READ-TOKEN-SECRET", FAKE_JWT):
        assert secret not in text


def test_invalid_token_and_seconds_and_macs(client):
    c, _ = client
    assert c.put("/api/pcap/capture-token", json={"token": "has space"}).status_code == 400
    c.put("/api/pcap/capture-token", json={"token": TOKEN})
    assert c.post("/api/pcap/runs", json={"site_id": SITE, "seconds": 2}).status_code == 400
    assert c.post("/api/pcap/runs", json={"site_id": SITE, "seconds": 31}).status_code == 400
    assert c.post("/api/pcap/runs", json={"site_id": "../x"}).status_code == 400
    assert c.post("/api/pcap/runs", json={"site_id": SITE, "ap_macs": ["zz"]}).status_code == 400
    r = c.post("/api/pcap/runs", json={"site_id": SITE, "ap_macs": ["02:00:00:00:0f:ff"]})
    assert r.status_code == 400 and r.json()["detail"]["ap_macs"] == ["020000000fff"]


def test_full_flow_result_cancel_delete_and_file(client):
    c, fake = client
    c.put("/api/pcap/capture-token", json={"token": TOKEN})
    r = c.post("/api/pcap/runs", json={"site_id": SITE, "seconds": 3, "ap_macs": ["02:00:00:00:00:01", B]})
    assert r.status_code == 202
    body = r.json()
    assert body["groups_total"] == 2 and body["estimate_seconds"] > 0
    rid = body["run_id"]
    # 実行中の同じサイトは 409
    assert c.post("/api/pcap/runs", json={"site_id": SITE, "seconds": 3}).status_code == 409
    st = _wait(c, rid)
    assert st["status"] == "completed" and st["groups_done"] == 2
    assert fake.count("DELETE") == 2 and fake.running is None
    res = c.get(f"/api/pcap/runs/{rid}/result").json()
    assert {x["ap_mac"] for x in res["items"]} == {A, B} and res["criteria"]["listener_rule"]
    cap_id = st["groups"][0]["capture_id"]
    f = c.get(f"/api/pcap/runs/{rid}/files/{cap_id}")
    assert f.status_code == 200 and f.content[:4] == b"\x0a\x0d\x0d\x0a"
    assert c.get(f"/api/pcap/runs/{rid}/files/..%2F..%2Fetc").status_code == 404
    assert c.post(f"/api/pcap/runs/{rid}/cancel").status_code == 409
    assert c.delete(f"/api/pcap/runs/{rid}").json()["deleted"] is True
    assert c.get(f"/api/pcap/runs/{rid}").status_code == 404


def test_cancel_via_api(client, monkeypatch):
    c, fake = client
    c.put("/api/pcap/capture-token", json={"token": TOKEN})
    rid = c.post("/api/pcap/runs", json={"site_id": SITE, "seconds": 30}).json()["run_id"]
    for _ in range(1000):
        if fake.running:
            break
        time.sleep(0.01)
    assert c.delete(f"/api/pcap/runs/{rid}").status_code == 409  # 実行中は削除できない
    assert c.post(f"/api/pcap/runs/{rid}/cancel").json()["cancelling"] is True
    st = _wait(c, rid)
    assert st["status"] == "cancelled" and fake.running is None and fake.count("DELETE") == 1


def test_write_and_file_endpoints_require_settings_key_when_configured(client):
    c, _ = client
    rid = "0" * 32
    bad = {"X-Settings-Key": "wrong"}
    assert c.post("/api/pcap/runs", json={"site_id": SITE}, headers=bad).status_code == 401
    assert c.post(f"/api/pcap/runs/{rid}/cancel", headers=bad).status_code == 401
    assert c.delete(f"/api/pcap/runs/{rid}", headers=bad).status_code == 401
    assert c.put("/api/pcap/capture-token", json={"token": "x" * 20}, headers=bad).status_code == 401
    assert c.delete("/api/pcap/capture-token", headers=bad).status_code == 401
    assert c.get(f"/api/pcap/runs/{rid}/files/22222222-0000-4000-8000-000000000001",
                 headers=bad).status_code == 401
    r = c.post("/api/pcap/runs", json={"site_id": SITE})
    assert r.status_code != 401
    if r.status_code == 202:  # 標準のトークンで起動する。後片付けのため終了を待つ
        _wait(c, r.json()["run_id"])


def test_write_endpoints_fail_closed_without_settings_secret(client, monkeypatch):
    """管理パスワードが有効で SETTINGS_SECRET が未設定なら、ヘッダの有無によらず pcap の書き込み操作を 403 で拒否する。"""
    import admin_auth as cred
    c, fake = client
    rid = "0" * 32
    for secret, hdr in (("", {}), ("", {"X-Settings-Key": ""}), ("", {"X-Settings-Key": SETTINGS_KEY}),
                        ("   ", {"X-Settings-Key": "   "})):
        monkeypatch.setattr(cred, "_settings_secret", secret)
        resps = [
            c.post("/api/pcap/runs", json={"site_id": SITE}, headers=hdr),
            c.post(f"/api/pcap/runs/{rid}/cancel", headers=hdr),
            c.delete(f"/api/pcap/runs/{rid}", headers=hdr),
            c.put("/api/pcap/capture-token", json={"token": "x" * 20}, headers=hdr),
            c.delete("/api/pcap/capture-token", headers=hdr),
        ]
        for r in resps:
            assert r.status_code == 403
            assert "SETTINGS_SECRET" in r.json()["detail"]
    monkeypatch.setattr(cred, "_settings_secret", "")
    assert not [x for x in fake.calls if x[0] in ("POST", "DELETE")]  # Mist には何も送っていない
    # 読み取り系はキー不要。ファイル取得は有効なら fail-closed
    assert c.get("/api/pcap/runs").status_code == 200
    assert c.get("/api/pcap/capture-token").status_code == 200
    assert c.get(f"/api/pcap/runs/{rid}/files/22222222-0000-4000-8000-000000000001").status_code == 403
    # 管理パスワードが無効（フラグ無し）なら、ファイル取得もキー不要
    monkeypatch.setattr(cred, "_enabled", False)
    assert c.get(f"/api/pcap/runs/{rid}/files/22222222-0000-4000-8000-000000000001").status_code == 404


def test_default_seconds_is_10_and_estimate_follows(client):
    from pcap.grouping import GROUP_OVERHEAD_SECONDS
    c, _ = client
    assert api_mod.SECONDS_DEFAULT == 10 and (api_mod.SECONDS_MIN, api_mod.SECONDS_MAX) == (3, 30)
    c.put("/api/pcap/capture-token", json={"token": "CAPTURE-TOKEN-FAKE-123"})
    body = c.post("/api/pcap/runs", json={"site_id": SITE}).json()
    assert c.get(f"/api/pcap/runs/{body['run_id']}").json()["seconds"] == 10
    assert body["estimate_seconds"] == body["groups_total"] * (10 + GROUP_OVERHEAD_SECONDS)
    runner = api_mod._RUNNERS.get(body["run_id"])
    if runner is not None:
        runner.cancel()
    _wait(c, body["run_id"])
    c.post(f"/api/pcap/runs/{body['run_id']}/cancel")
    _wait(c, body["run_id"])


def test_capture_token_rejects_settings_key(client):
    """設定キーをキャプチャ用トークン欄に取り違えて入れても登録しない（Mist へ送られないように）。"""
    c, _ = client
    for value in (SETTINGS_KEY, f"  {SETTINGS_KEY}  "):
        r = c.put("/api/pcap/capture-token", json={"token": value})
        assert r.status_code == 400
        assert "SETTINGS_SECRET" in r.json()["detail"]
        assert SETTINGS_KEY not in r.text
    assert c.get("/api/pcap/capture-token").json()["configured"] is False
    assert c.put("/api/pcap/capture-token", json={"token": TOKEN}).status_code == 200


def test_settings_key_surrounding_spaces_are_ignored(client, monkeypatch):
    """SETTINGS_SECRET の前後の空白で、正しいキーが常に 401 にならない（strip して比べる）。"""
    import admin_auth as cred
    c, _ = client
    monkeypatch.setattr(cred, "_settings_secret", f" {SETTINGS_KEY} ")
    assert c.put("/api/pcap/capture-token", json={"token": TOKEN},
                 headers={"X-Settings-Key": SETTINGS_KEY}).status_code == 200
    assert c.put("/api/pcap/capture-token", json={"token": TOKEN},
                 headers={"X-Settings-Key": "wrong"}).status_code == 401


def test_forbidden_abort_reports_code_and_token_source(client, pcap_db):
    """403 で中止した run は理由コードと起動時のトークンの種類を返す。以前の英語の理由はコード無し。"""
    from pcap.mist_api import Resp
    from models import PcapRun
    c, fake = client
    fake.status_script = [Resp(403, {"detail": "forbidden"})] * 4
    r = _wait(c, c.post("/api/pcap/runs", json={"site_id": SITE, "seconds": 3}).json()["run_id"])
    assert r["status"] == "failed" and r["abort_code"] == "forbidden" and r["token_source"] == "standard"
    assert {g["error_code"] for g in r["groups"]} == {"forbidden"}
    assert fake.count("DELETE") == 0

    assert c.put("/api/pcap/capture-token", json={"token": TOKEN}).status_code == 200
    fake.status_script = [Resp(403, {"detail": "forbidden"})] * 4
    r2 = _wait(c, c.post("/api/pcap/runs", json={"site_id": SITE, "seconds": 3}).json()["run_id"])
    assert r2["abort_code"] == "forbidden" and r2["token_source"] == "capture"

    db = pcap_db()
    db.add(PcapRun(id="legacy0001", site_id=SITE, seconds=5, status="failed", groups_total=0,
                   abort_reason="capture token is not permitted (HTTP 403)"))
    db.commit()
    db.close()
    old = c.get("/api/pcap/runs/legacy0001").json()
    assert old["abort_code"] is None and old["token_source"] is None
    assert old["abort_reason"] == "capture token is not permitted (HTTP 403)"
