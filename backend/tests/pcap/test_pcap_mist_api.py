"""pcap.mist_api: トークンの使い分け、ダウンロードのリダイレクト制限、エラーに URL を出さないこと。"""
from __future__ import annotations

import httpx
import pytest

from pcap.mist_api import MistCaptureApi, is_running, redact_url

BASE = "https://api.ac2.mist.com/api/v1"
URL = "https://api.ac2.mist.com/api/v1/forward/download?jwt=FAKEJWT-secret"
S3 = "https://bucket-example.s3.us-east-1.amazonaws.com/pcaps/x.pcapng?X-Amz-Signature=FAKESIG"


def make(handler):
    return MistCaptureApi(BASE, "READ-TOK", "CAP-TOK", transport=httpx.MockTransport(handler))


def test_tokens_are_used_per_operation():
    seen = []

    def h(req):
        seen.append((req.method, req.url.path, req.headers.get("authorization")))
        return httpx.Response(200, json={})
    api = make(h)
    api.capture_status("s"); api.capture_start("s", {}); api.capture_stop("s")
    api.list_pcaps("s"); api.ap_stats("s")
    assert [x[2] for x in seen] == ["Token CAP-TOK"] * 3 + ["Token READ-TOK"] * 2


def test_download_follows_redirect_to_s3_without_token(tmp_path):
    seen = []

    def h(req):
        seen.append((req.url.host, req.headers.get("authorization")))
        if req.url.host == "api.ac2.mist.com":
            return httpx.Response(302, headers={"location": S3})
        return httpx.Response(200, content=b"PCAPDATA")
    dest = tmp_path / "x.pcapng"
    assert make(h).download(URL, str(dest)) == 8
    assert dest.read_bytes() == b"PCAPDATA"
    assert [a for _h, a in seen] == [None, None]


@pytest.mark.parametrize("loc", ["https://evil.example.com/x", "http://bucket.s3.amazonaws.com/x", "/relative"])
def test_download_rejects_other_redirect_targets(tmp_path, loc):
    api = make(lambda req: httpx.Response(302, headers={"location": loc}))
    with pytest.raises(RuntimeError) as e:
        api.download(URL, str(tmp_path / "x"))
    assert "FAKEJWT" not in str(e.value) and not (tmp_path / "x").exists()


def test_download_rejects_non_mist_url_and_hides_url_in_errors(tmp_path):
    with pytest.raises(RuntimeError):
        make(lambda r: httpx.Response(200)).download("https://evil.example.com/?jwt=FAKEJWT", str(tmp_path / "a"))

    def boom(req):
        raise httpx.ConnectError(f"cannot connect to {req.url}")
    with pytest.raises(RuntimeError) as e:
        make(boom).download(URL, str(tmp_path / "b"))
    assert "FAKEJWT" not in str(e.value)
    r = make(boom).capture_status("s")
    assert r.code == -1 and "CAP-TOK" not in r.error and "mist.com" not in r.error


def test_base_url_must_be_mist():
    with pytest.raises(ValueError):
        MistCaptureApi("https://evil.example.com/api/v1", "a", "b")


def test_helpers():
    assert redact_url(URL).endswith("jwt=...")
    assert is_running({"id": "x"}) and not is_running({}) and not is_running(None)


def test_httpx_log_lines_do_not_contain_jwt_or_s3_signature(tmp_path, caplog):
    import logging

    def h(req):
        if req.url.host == "api.ac2.mist.com":
            return httpx.Response(302, headers={"location": S3})
        return httpx.Response(200, content=b"X")
    caplog.set_level(logging.DEBUG)
    make(h).download(URL, str(tmp_path / "x"))
    assert "HTTP Request" in caplog.text  # httpx のログ自体は出ている
    assert "FAKEJWT" not in caplog.text and "FAKESIG" not in caplog.text and "X-Amz" not in caplog.text


def test_redact_secret_urls():
    from pcap.mist_api import redact_secret_urls
    line = f'HTTP Request: GET {S3} "HTTP/1.1 200 OK" and {URL}'
    out = redact_secret_urls(line)
    assert "FAKESIG" not in out and "FAKEJWT" not in out and out.count("?<redacted>") == 2
    # 署名の形式によらずクエリは全部伏せる（SigV2 / CloudFront 形式も漏らさない）
    sig2 = "GET https://b.s3.amazonaws.com/k?AWSAccessKeyId=AKFAKE&Signature=FAKESIG2&Expires=1"
    assert "FAKESIG2" not in redact_secret_urls(sig2)
    nq = "GET https://api.ac2.mist.com/api/v1/sites/x/pcaps"
    assert redact_secret_urls(nq) == nq


# ---------------------------------------------------------------------------
# 49番: 一時的なエラーのやり直し（GET だけ。POST・DELETE は盲目的に再送しない）
# ---------------------------------------------------------------------------

from pcap.mist_api import DownloadError, is_transient_code  # noqa: E402


def _api(handler, waits=None):
    api = make(handler)
    api.retry_wait = lambda sec: (waits.append(sec) if waits is not None else None) or False
    return api


def test_transient_code_classification():
    for c in (-1, 429, 500, 502, 503, 599):
        assert is_transient_code(c), c
    for c in (200, 302, 400, 401, 403, 404, 409):
        assert not is_transient_code(c), c


def test_get_retries_transient_errors_with_spaced_waits_and_succeeds(caplog):
    n = {"i": 0}
    waits: list[float] = []
    hooks = []

    def h(req):
        n["i"] += 1
        if n["i"] == 1:
            raise httpx.ConnectError("name resolution failed", request=req)
        if n["i"] == 2:
            return httpx.Response(503, json={})
        return httpx.Response(200, json={"results": []})
    api = _api(h, waits)
    api.retry_hook = lambda what, attempt, reason: hooks.append((what, attempt))
    with caplog.at_level("WARNING"):
        r = api.list_pcaps("s")
    assert r.code == 200 and n["i"] == 3
    assert waits == [2.0, 5.0] and hooks == [("pcap list", 1), ("pcap list", 2)]
    assert "retry pcap list 1/3" in caplog.text and "ConnectError" in caplog.text
    assert "READ-TOK" not in caplog.text and "name resolution" not in caplog.text


def test_get_gives_up_after_the_retry_limit():
    n = {"i": 0}

    def h(req):
        n["i"] += 1
        return httpx.Response(500, json={})
    r = _api(h).capture_status("s")
    assert r.code == 500 and n["i"] == 1 + 3


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_get_does_not_retry_non_transient_errors(code):
    n = {"i": 0}

    def h(req):
        n["i"] += 1
        return httpx.Response(code, json={})
    assert _api(h).ap_stats("s").code == code and n["i"] == 1


def test_get_retry_stops_when_cancelled():
    n = {"i": 0}

    def h(req):
        n["i"] += 1
        return httpx.Response(503, json={})
    api = make(h)
    api.retry_wait = lambda sec: True  # 強制停止
    assert api.capture_status("s").code == 503 and n["i"] == 1


def test_post_and_delete_are_never_resent_automatically():
    seen = []

    def h(req):
        seen.append(req.method)
        if req.method == "POST":
            raise httpx.ReadTimeout("t", request=req)
        return httpx.Response(503, json={})
    api = _api(h)
    assert api.capture_start("s", {}).code == -1
    assert api.restart_device("s", "00000000-0000-0000-1000-020000000001").code == -1
    assert api.capture_stop("s").code == 503
    assert seen == ["POST", "POST", "DELETE"]


@pytest.mark.parametrize("fail,transient", [
    (httpx.ConnectError("dns", request=None), True),
    (httpx.ReadTimeout("t", request=None), True),
    (httpx.Response(503), True),
    (httpx.Response(429), True),
    (httpx.Response(403), False),
    (httpx.Response(404), False),
])
def test_download_error_marks_transient_and_hides_url(tmp_path, fail, transient):
    def h(req):
        if isinstance(fail, Exception):
            raise fail
        return fail
    with pytest.raises(DownloadError) as e:
        make(h).download(URL, str(tmp_path / "x"))
    assert e.value.transient is transient
    assert "FAKEJWT" not in str(e.value)
    assert isinstance(e.value, RuntimeError) and not (tmp_path / "x").exists()


def test_download_s3_connect_error_after_redirect_is_transient(tmp_path):
    def h(req):
        if req.url.host == "api.ac2.mist.com":
            return httpx.Response(302, headers={"location": S3})
        raise httpx.ConnectError("No address associated with hostname", request=req)
    with pytest.raises(DownloadError) as e:
        make(h).download(URL, str(tmp_path / "x"))
    assert e.value.transient and str(e.value) == "download failed: ConnectError"
