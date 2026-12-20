"""キャプチャ用の Mist API 呼び出し（同期 HTTP）。

- 起動・停止・状態（POST/DELETE/GET /sites/{id}/pcaps/capture）はキャプチャ用トークン（未設定なら標準のトークン）
- 一覧・AP 統計は読み取り専用トークン。ダウンロードは pcap_url の jwt だけで行い、トークンは送らない
- 例外メッセージ・ログに URL（jwt）やトークンを出さない。失敗は種別だけを返す
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = 30.0
#: 1 ファイルのダウンロード上限（防御）
MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
NETWORK_ERROR = -1


def redact_url(url: Optional[str]) -> str:
    return re.sub(r"(jwt=)[^&]+", r"\1...", url or "")


#: クエリに秘匿値（Mist の jwt、S3 署名付き URL）を含む URL
#: 署名付き URL の形式（jwt / SigV4 / SigV2 / CloudFront）によらず、クエリ文字列を全部伏せる
_SECRET_URL_RE = re.compile(r"(https?://[^\s\"'?]+)\?[^\s\"']*", re.IGNORECASE)


def redact_secret_urls(text: str) -> str:
    """jwt / X-Amz-* を含む URL のクエリ文字列を丸ごと伏せる。"""
    return _SECRET_URL_RE.sub(r"\1?<redacted>", text or "")


class _SecretUrlFilter(logging.Filter):
    """httpx / httpcore が INFO で出すリクエスト URL から、jwt と S3 署名を伏せる。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        red = redact_secret_urls(msg)
        if red != msg:
            record.msg, record.args = red, ()
        return True


_FILTER = _SecretUrlFilter()
for _name in ("httpx", "httpcore"):
    _lg = logging.getLogger(_name)
    if not any(isinstance(f, _SecretUrlFilter) for f in _lg.filters):
        _lg.addFilter(_FILTER)


def _allowed_host(host: str) -> bool:
    host = (host or "").lower()
    return host == "mist.com" or host.endswith(".mist.com")


def _allowed_redirect_host(host: str) -> bool:
    """pcap_url は S3 の署名付き URL へ 302 で転送される（42番の実測）。転送先は Mist か AWS S3 に限る。"""
    host = (host or "").lower()
    return _allowed_host(host) or host.endswith(".amazonaws.com")


#: ダウンロードで追うリダイレクトの最大回数
MAX_REDIRECTS = 3


# Mist の device id（00000000-0000-0000-1000-xxxxxxxxxxxx の形の UUID）
DEVICE_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


@dataclass
class Resp:
    code: int
    body: Any
    error: str = ""


class MistCaptureApi:
    def __init__(self, base_url: str, read_token: str, capture_token: str,
                 transport: Optional[httpx.BaseTransport] = None):
        parsed = urlparse(base_url or "")
        if parsed.scheme != "https" or not _allowed_host(parsed.hostname or ""):
            raise ValueError("base_url must be https://*.mist.com")
        self.base_url = base_url.rstrip("/")
        self._read = {"Authorization": f"Token {read_token}"}
        self._cap = {"Authorization": f"Token {capture_token}"}
        self._transport = transport  # テスト用

    def _client(self, timeout: float) -> httpx.Client:
        return httpx.Client(timeout=timeout, follow_redirects=False, transport=self._transport)

    # -- 低レベル -----------------------------------------------------------
    def _call(self, method: str, path: str, headers: dict, json_body: Any = None) -> Resp:
        url = f"{self.base_url}{path}"
        try:
            with self._client(HTTP_TIMEOUT) as c:
                r = c.request(method, url, headers={**headers, "Content-Type": "application/json"},
                              json=json_body)
        except httpx.HTTPError as e:
            # str(e) は URL を含むことがあるので型名だけ返す
            return Resp(NETWORK_ERROR, None, type(e).__name__)
        text = r.text or ""
        body: Any
        try:
            body = r.json() if text.strip() else None
        except ValueError:
            body = text[:500]
        return Resp(r.status_code, body)

    # -- キャプチャ（キャプチャ用トークン） -----------------------------------
    def capture_status(self, site_id: str) -> Resp:
        return self._call("GET", f"/sites/{site_id}/pcaps/capture", self._cap)

    def capture_start(self, site_id: str, body: dict) -> Resp:
        return self._call("POST", f"/sites/{site_id}/pcaps/capture", self._cap, body)

    def capture_stop(self, site_id: str) -> Resp:
        return self._call("DELETE", f"/sites/{site_id}/pcaps/capture", self._cap)

    # -- 再起動ループ検証（キャプチャ用トークン。定期収集と API の上限を取り合わない） --------
    def restart_device(self, site_id: str, device_id: str) -> Resp:
        """AP を再起動する（Helpdesk 以上。読み取り専用のトークンは 403）。

        device_id は Mist の応答の値を URL に埋め込むので、UUID の形でなければ送らない（別のパスに POST しないため）。
        """
        if not DEVICE_ID_RE.match(device_id or ""):
            logger.warning("radio-check: restart skipped (device id is not a UUID)")
            return Resp(400, {"detail": "invalid device id"})
        return self._call("POST", f"/sites/{site_id}/devices/{device_id}/restart", self._cap, {})

    def ap_stats_capture_token(self, site_id: str) -> Resp:
        """起動待ちの AP 統計（キャプチャ用トークンで取る）。"""
        return self._call("GET", f"/sites/{site_id}/stats/devices?type=ap", self._cap)

    def device_models(self) -> Resp:
        """機種の一覧（GET /const/device_models）。スキャン無線の有無（has_scanning_radio）を見る。"""
        return self._call("GET", "/const/device_models", self._cap)

    # -- 読み取り（読み取り専用トークン） -------------------------------------
    def list_pcaps(self, site_id: str) -> Resp:
        return self._call("GET", f"/sites/{site_id}/pcaps", self._read)

    def ap_stats(self, site_id: str) -> Resp:
        return self._call("GET", f"/sites/{site_id}/stats/devices?type=ap", self._read)

    # -- ダウンロード（jwt のみ） ---------------------------------------------
    def download(self, url: str, dest: str) -> int:
        """pcap_url を dest に保存し、バイト数を返す。失敗は RuntimeError（URL を含めない）。

        pcap_url（Mist、jwt 付き）は S3 の署名付き URL へ 302 で転送される。転送は自前で追い、
        転送先を https の Mist / *.amazonaws.com に限る。どちらにもトークンは送らない。
        """
        parsed = urlparse(url or "")
        if parsed.scheme != "https" or not _allowed_host(parsed.hostname or ""):
            raise RuntimeError("pcap_url host is not allowed")
        tmp = dest + ".part"
        size = 0
        try:
            with self._client(120.0) as c:
                cur = url
                for _hop in range(MAX_REDIRECTS + 1):
                    with c.stream("GET", cur) as r:
                        if r.status_code in (301, 302, 303, 307, 308):
                            loc = r.headers.get("location", "")
                            nxt = urlparse(loc)
                            if nxt.scheme != "https" or not _allowed_redirect_host(nxt.hostname or ""):
                                raise RuntimeError("download redirect target is not allowed")
                            cur = loc
                            continue
                        if r.status_code != 200:
                            raise RuntimeError(f"download failed: HTTP {r.status_code}")
                        with open(tmp, "wb") as f:
                            for chunk in r.iter_bytes():
                                size += len(chunk)
                                if size > MAX_DOWNLOAD_BYTES:
                                    raise RuntimeError("download exceeds size limit")
                                f.write(chunk)
                        break
                else:
                    raise RuntimeError("download failed: too many redirects")
            os.replace(tmp, dest)
            return size
        except httpx.HTTPError as e:
            raise RuntimeError(f"download failed: {type(e).__name__}") from None
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass


def is_running(body: Any) -> bool:
    """GET capture の本文から、キャプチャが動いているかを判定する（空本文・{} は停止中）。"""
    return isinstance(body, dict) and bool(body)
