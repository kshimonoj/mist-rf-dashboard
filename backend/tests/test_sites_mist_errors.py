"""サイト一覧の API: Mist の失敗（429 など）を「サイト 0 件」の成功として返さない（46 番）。

再現: Mist の /orgs/{org}/sites が 429 を返し続けると、MistClient は再試行のあと [] を返し、
/api/sites は 200 [] になっていた。画面のサイト選択は中身が空の枠だけになり、サイトを選べなかった。
"""
from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import mist.client as mc
from mist.client import MistApiError, MistClient
from routers import floor_map as floor_map_router
from routers import sites as sites_router

SITE_A = {"id": "00000000-0000-4000-8000-00000000000a", "name": "Site A"}
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _client_with(monkeypatch, handler) -> MistClient:
    """MistClient の HTTP を MockTransport に差し替える（再試行の待ちは 0 秒）。"""
    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return _REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr(mc.httpx, "AsyncClient", factory)

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(mc.asyncio, "sleep", no_sleep)
    c = MistClient.__new__(MistClient)
    c.base_url = "https://api.example.test/api/v1"
    c.org_id = "test-org-id"
    c.headers = {"Authorization": "Token test-token"}
    return c


@pytest.mark.parametrize("status", [429, 401, 403, 404, 500])
def test_strict_request_raises_instead_of_empty_list(monkeypatch, status):
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(status, json={"detail": "x"})

    c = _client_with(monkeypatch, handler)
    with pytest.raises(MistApiError) as ei:
        asyncio.run(c.get_sites("test-org-id", strict=True))
    assert ei.value.status == status
    assert ei.value.path == "/api/v1/orgs/test-org-id/sites"
    # 既定（ポーリング）は従来どおり [] を返す
    assert asyncio.run(c.get_sites("test-org-id")) == []
    if status == 429:
        assert len(calls) == 6  # 3 回ずつ再試行している


def test_strict_request_network_error(monkeypatch):
    def handler(req):
        raise httpx.ConnectError("boom", request=req)

    c = _client_with(monkeypatch, handler)
    with pytest.raises(MistApiError) as ei:
        asyncio.run(c.get_sites("test-org-id", strict=True))
    assert ei.value.status is None


def test_strict_request_success_and_empty_are_not_errors(monkeypatch):
    c = _client_with(monkeypatch, lambda req: httpx.Response(200, json=[SITE_A]))
    assert asyncio.run(c.get_sites("test-org-id", strict=True)) == [SITE_A]
    c = _client_with(monkeypatch, lambda req: httpx.Response(200, json=[]))
    assert asyncio.run(c.get_sites("test-org-id", strict=True)) == []


class FakeClient:
    """routers が使う MistClient の差し替え。"""

    def __init__(self, sites=None, sites_error=None, stats_error=None):
        self.org_id = "test-org-id"
        self._sites = sites or []
        self._sites_error = sites_error
        self._stats_error = stats_error
        self.strict_seen: list[bool] = []

    async def get_sites(self, org_id, strict=False):
        self.strict_seen.append(strict)
        if self._sites_error is not None and strict:
            raise self._sites_error
        return [] if self._sites_error is not None else self._sites

    async def get_site_devices_stats(self, site_id, strict=False):
        if self._stats_error is not None and strict:
            raise self._stats_error
        return [] if self._stats_error is not None else [{"status": "connected"}, {"status": "disconnected"}]


@pytest.fixture
def api(monkeypatch):
    holder = {}

    def use(fake):
        holder["fake"] = fake
        monkeypatch.setattr(sites_router, "MistClient", lambda: fake)
        monkeypatch.setattr(floor_map_router, "MistClient", lambda: fake)
        monkeypatch.setattr(sites_router.sched_module, "_monitored_site_ids", [])
        return fake

    app = FastAPI()
    app.include_router(sites_router.router)
    app.include_router(floor_map_router.router)
    with TestClient(app) as c:
        yield c, use


@pytest.mark.parametrize("path", ["/api/sites", "/api/sites/all", "/api/floor-map/sites"])
def test_rate_limited_site_list_is_503_not_empty(api, path):
    c, use = api
    use(FakeClient(sites_error=MistApiError(429, "/api/v1/orgs/test-org-id/sites")))
    r = c.get(path)
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "mist_rate_limited"


@pytest.mark.parametrize("status,code", [(401, "mist_auth"), (403, "mist_auth"), (500, "mist_unavailable"),
                                         (None, "mist_unavailable")])
def test_other_mist_failures_are_502(api, status, code):
    c, use = api
    use(FakeClient(sites_error=MistApiError(status, "/api/v1/orgs/test-org-id/sites")))
    r = c.get("/api/sites")
    assert r.status_code == 502 and r.json()["detail"]["code"] == code


def test_ap_count_failure_is_not_reported_as_zero_aps(api):
    c, use = api
    use(FakeClient(sites=[SITE_A], stats_error=MistApiError(429, "/api/v1/sites/x/stats/devices")))
    r = c.get("/api/sites")
    assert r.status_code == 503


def test_success_and_really_empty(api):
    c, use = api
    fake = use(FakeClient(sites=[SITE_A]))
    r = c.get("/api/sites")
    assert r.status_code == 200
    assert r.json()[0]["name"] == "Site A" and r.json()[0]["ap_count"] == 2 and r.json()[0]["online_count"] == 1
    assert fake.strict_seen == [True]
    use(FakeClient(sites=[]))
    assert c.get("/api/sites").json() == []
    assert c.get("/api/floor-map/sites").json() == []
