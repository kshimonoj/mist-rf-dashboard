"""キャプチャ用の Mist API 呼び出し（同期 HTTP）。

- 起動・停止・状態（POST/DELETE/GET /sites/{id}/pcaps/capture）はキャプチャ用トークン（未設定なら標準のトークン）
- 一覧・AP 統計は読み取り専用トークン。ダウンロードは pcap_url の jwt だけで行い、トークンは送らない
- 例外メッセージ・ログに URL（jwt）やトークンを出さない。失敗は種別だけを返す
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = 30.0
#: 1 ファイルのダウンロード上限（防御）
MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
NETWORK_ERROR = -1
#: GET のやり直しの間隔（秒）。一時的なエラー（接続・タイムアウト・5xx・429）だけをやり直す。
#: POST（キャプチャ起動・再起動）と DELETE は、結果が分からないまま再送しない（呼び出し側が GET で確かめる）
GET_RETRY_DELAYS = (2.0, 5.0, 10.0)


def is_transient_code(code: int) -> bool:
    """一時的なエラーか: 通信エラー（-1。DNS の失敗・タイムアウトを含む）、HTTP 5xx、429。401/403/400 などは含めない。"""
    return code == NETWORK_ERROR or code == 429 or 500 <= code <= 599


class DownloadError(RuntimeError):
    """ダウンロードの失敗。transient が True なら、やり直す価値がある（メッセージに URL を含めない）。"""

    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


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
        self.get_retry_delays: tuple[float, ...] = GET_RETRY_DELAYS
        #: やり直しの待ち（キャンセルされたら True を返して打ち切る）。既定は time.sleep 相当
        self.retry_wait: Callable[[float], bool] = lambda sec: (time.sleep(sec), False)[1]
        #: やり直しのたびに呼ぶ (対象, 何回目, 理由)。ループの記録用
        self.retry_hook: Optional[Callable[[str, int, str], None]] = None

    def note_retry(self, what: str, attempt: int, total: int, reason: str) -> None:
        """やり直しを 1 行ログに残し、フックに知らせる（URL・トークンは含めない）。"""
        logger.warning(f"mist-api: retry {what} {attempt}/{total} ({reason})")
        hook = self.retry_hook
        if hook is not None:
            try:
                hook(what, attempt, reason)
            except Exception:  # noqa: BLE001 - 記録の失敗で呼び出しを止めない
                logger.exception("mist-api: retry hook failed")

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

    def _get(self, what: str, path: str, headers: dict) -> Resp:
        """GET。一時的なエラーは間隔を空けて数回やり直す（GET は何度送っても状態を変えない）。"""
        delays = self.get_retry_delays
        r = self._call("GET", path, headers)
        for i, d in enumerate(delays):
            if not is_transient_code(r.code):
                break
            self.note_retry(what, i + 1, len(delays), f"HTTP {r.code} {r.error}".strip())
            if self.retry_wait(d):
                break  # キャンセルされた
            r = self._call("GET", path, headers)
        return r

    # -- キャプチャ（キャプチャ用トークン） -----------------------------------
    def capture_status(self, site_id: str) -> Resp:
        return self._get("capture status", f"/sites/{site_id}/pcaps/capture", self._cap)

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
        return self._get("ap stats", f"/sites/{site_id}/stats/devices?type=ap", self._cap)

    def device_models(self) -> Resp:
        """機種の一覧（GET /const/device_models）。スキャン無線の有無（has_scanning_radio）を見る。"""
        return self._get("device models", "/const/device_models", self._cap)

    # -- 読み取り（読み取り専用トークン） -------------------------------------
    def list_pcaps(self, site_id: str) -> Resp:
        return self._get("pcap list", f"/sites/{site_id}/pcaps", self._read)

    def ap_stats(self, site_id: str) -> Resp:
        return self._get("ap stats", f"/sites/{site_id}/stats/devices?type=ap", self._read)

    def client_stats(self, site_id: str) -> Resp:
        """今つながっている端末の一覧（候補の判定で、まだセッションになっていない接続を補う）。"""
        return self._get("client stats", f"/sites/{site_id}/stats/clients", self._read)

    def client_sessions(self, site_id: str, start_ts: float, end_ts: float,
                        search_after: Optional[str] = None) -> Resp:
        """5GHz のクライアントセッションの 1 ページ（切断の時刻が start〜end のもの）。"""
        from pcap.candidates import session_search_path
        return self._get("client sessions", session_search_path(site_id, start_ts, end_ts, search_after),
                         self._read)

    # -- ダウンロード（jwt のみ） ---------------------------------------------
    def download(self, url: str, dest: str) -> int:
        """pcap_url を dest に保存し、バイト数を返す。失敗は DownloadError（RuntimeError の一種。URL を含めない）。
        通信エラー・5xx・429 は transient=True（やり直せる）。それ以外の HTTP エラーは False。

        pcap_url（Mist、jwt 付き）は S3 の署名付き URL へ 302 で転送される。転送は自前で追い、
        転送先を https の Mist / *.amazonaws.com に限る。どちらにもトークンは送らない。
        """
        parsed = urlparse(url or "")
        if parsed.scheme != "https" or not _allowed_host(parsed.hostname or ""):
            raise DownloadError("pcap_url host is not allowed")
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
                                raise DownloadError("download redirect target is not allowed")
                            cur = loc
                            continue
                        if r.status_code != 200:
                            raise DownloadError(f"download failed: HTTP {r.status_code}",
                                                transient=is_transient_code(r.status_code))
                        with open(tmp, "wb") as f:
                            for chunk in r.iter_bytes():
                                size += len(chunk)
                                if size > MAX_DOWNLOAD_BYTES:
                                    raise DownloadError("download exceeds size limit")
                                f.write(chunk)
                        break
                else:
                    raise DownloadError("download failed: too many redirects")
            os.replace(tmp, dest)
            return size
        except httpx.HTTPError as e:
            # 接続エラー（DNS の失敗を含む）・タイムアウト・転送の途中切れ。URL を含めないよう型名だけにする
            raise DownloadError(f"download failed: {type(e).__name__}", transient=True) from None
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass


def is_running(body: Any) -> bool:
    """GET capture の本文から、キャプチャが動いているかを判定する（空本文・{} は停止中）。"""
    return isinstance(body, dict) and bool(body)
