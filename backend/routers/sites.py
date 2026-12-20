import asyncio
import os
from typing import Any

from fastapi import APIRouter, HTTPException
from mist.client import MistApiError, MistClient
import scheduler as sched_module

router = APIRouter()


def mist_http_error(e: MistApiError) -> HTTPException:
    """Mist の失敗を画面に伝える。空の一覧（200 []）にすると「サイトが無い」と区別できない。

    429（呼び出し回数の上限）は 503、それ以外は 502。detail.code で画面が文を選ぶ。
    """
    if e.status == 429:
        return HTTPException(status_code=503, detail={
            "code": "mist_rate_limited",
            "message": "Mist API の呼び出し回数の上限に達しました（HTTP 429）。しばらく待ってから再読み込みしてください",
        })
    if e.status in (401, 403):
        return HTTPException(status_code=502, detail={
            "code": "mist_auth",
            "message": f"Mist API のトークンが拒否されました（HTTP {e.status}）。環境設定のトークンを確認してください",
        })
    where = f"HTTP {e.status}" if e.status is not None else "通信エラー"
    return HTTPException(status_code=502, detail={
        "code": "mist_unavailable",
        "message": f"Mist API から一覧を取得できませんでした（{where}）",
    })


@router.get("/api/sites/all")
async def get_all_sites() -> list[dict[str, Any]]:
    """全サイト一覧（設定用・軽量版。monitored_site_ids フィルタ非適用）"""
    client = MistClient()
    org_id = client.org_id
    try:
        sites = await client.get_sites(org_id, strict=True)
    except MistApiError as e:
        raise mist_http_error(e) from None
    return [{"id": s.get("id", ""), "name": s.get("name", "")} for s in (sites or [])]


@router.get("/api/sites")
async def get_sites() -> list[dict[str, Any]]:
    client = MistClient()
    org_id = client.org_id

    try:
        sites = await client.get_sites(org_id, strict=True)
    except MistApiError as e:
        raise mist_http_error(e) from None
    if not sites:
        return []

    if sched_module._monitored_site_ids:
        sites = [s for s in sites if s.get("id") in sched_module._monitored_site_ids]

    semaphore = asyncio.Semaphore(5)

    async def enrich_site(site: dict) -> dict:
        async with semaphore:
            site_id = site.get("id", "")
            devices = await client.get_site_devices_stats(site_id, strict=True)
            total = len(devices)
            online = sum(1 for d in devices if d.get("status") == "connected")
            return {
                "id": site_id,
                "name": site.get("name", ""),
                "address": site.get("address", ""),
                "country_code": site.get("country_code", ""),
                "ap_count": total,
                "online_count": online,
                "offline_count": total - online,
            }

    try:
        return await asyncio.gather(*[enrich_site(s) for s in sites])
    except MistApiError as e:
        # AP 数を取れないサイトを「0 台」と出さない（キャプチャの対象台数などに使うため）
        raise mist_http_error(e) from None


@router.get("/api/sites/{site_id}")
async def get_site(site_id: str) -> dict[str, Any]:
    client = MistClient()
    org_id = client.org_id
    sites = await client.get_sites(org_id)
    site = next((s for s in sites if s.get("id") == site_id), None)
    if not site:
        raise HTTPException(status_code=404, detail="Site not found")
    return {
        "id": site_id,
        "name": site.get("name", ""),
        "address": site.get("address", ""),
        "country_code": site.get("country_code", ""),
    }


@router.get("/api/sites/{site_id}/clients")
async def get_site_clients(site_id: str) -> list[dict[str, Any]]:
    """現在の無線クライアント一覧をリアルタイムで返す。
    Mist API のレスポンスをそのまま返しつつ ap_name を補完する。"""
    client = MistClient()
    devices, clients = await asyncio.gather(
        client.get_site_devices_stats(site_id),
        client.get_site_clients(site_id),
    )
    ap_by_mac = {
        (d.get("mac") or "").lower(): {"id": d.get("id", ""), "name": d.get("name", "")}
        for d in devices
    }
    for c in clients:
        ap_info = ap_by_mac.get((c.get("ap_mac") or "").lower(), {})
        c["ap_name"] = ap_info.get("name", "")
        if not c.get("ap_id"):
            c["ap_id"] = ap_info.get("id", "")
    return clients


@router.get("/api/sites/{site_id}/aps")
async def get_site_aps(site_id: str) -> list[dict[str, Any]]:
    client = MistClient()
    devices = await client.get_site_devices_stats(site_id)

    result = []
    for d in devices:
        radio_stat = d.get("radio_stat", {}) or {}
        b24 = radio_stat.get("band_24", {}) or {}
        b5 = radio_stat.get("band_5", {}) or {}
        b6 = radio_stat.get("band_6", {}) or {}
        result.append({
            "id": d.get("id", ""),
            "name": d.get("name", ""),
            "mac": d.get("mac", ""),
            "model": d.get("model", ""),
            "ip": d.get("ip", ""),
            "status": d.get("status", "disconnected"),
            "uptime": d.get("uptime"),
            "num_clients": d.get("num_clients", 0),
            "radio_24": {
                "channel": b24.get("channel"),
                "utilization": b24.get("util_all"),
                "noise_floor": b24.get("noise_floor"),
                "tx_power": b24.get("power"),
            },
            "radio_5": {
                "channel": b5.get("channel"),
                "utilization": b5.get("util_all"),
                "noise_floor": b5.get("noise_floor"),
                "tx_power": b5.get("power"),
            },
            "radio_6": {
                "channel": b6.get("channel"),
                "utilization": b6.get("util_all"),
                "noise_floor": b6.get("noise_floor"),
                "tx_power": b6.get("power"),
            },
        })
    return result
