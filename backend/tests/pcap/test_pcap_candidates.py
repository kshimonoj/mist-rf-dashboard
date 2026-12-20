"""要件2の候補出し（50番: Mist のクライアントセッションで判定）。データは合成（MAC は 02 始まり、架空の値）。

pcap/candidates.py の純関数、Mist の応答の読み取り、ページング、GET /api/pcap/candidates を確かめる。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import SITE
from pcap import candidates as cand
from pcap.candidates import ApInfo, CurrentClient, Session, judge_candidates, overlaps
from pcap.mist_api import MistCaptureApi, Resp

BASE = "https://api.mist.com/api/v1"

AP_ZERO = "020000000001"
AP_BUSY = "020000000002"
AP_SPAN = "020000000003"
AP_NOW = "020000000004"
AP_NOSESS = "020000000005"


def ts(dt: datetime) -> float:
    return dt.replace(tzinfo=timezone.utc).timestamp()


# 時間帯 10:00〜11:00（UTC）。今は 12:20
T0 = datetime(2030, 1, 2, 10, 0)
T1 = datetime(2030, 1, 2, 11, 0)
NOW = datetime(2030, 1, 2, 12, 20)
S, E, N = ts(T0), ts(T1), ts(NOW)


def by_mac(items):
    return {x["ap_mac"]: x for x in items}


def aps(*macs):
    return [ApInfo(m, f"AP-{m[-2:]}", "connected", 86400.0, N) for m in macs]


# ---------------------------------------------------------------------------
# 判定（純関数）
# ---------------------------------------------------------------------------


def test_zero_sessions_is_candidate_and_any_session_is_not():
    items = by_mac(judge_candidates(S, E, N, aps(AP_ZERO, AP_BUSY),
                                    [Session(AP_BUSY, S + 600, S + 900)], []))
    assert items[AP_ZERO]["verdict"] == "candidate" and items[AP_ZERO]["sessions_5g"] == 0
    assert items[AP_BUSY]["verdict"] == "not_candidate" and items[AP_BUSY]["sessions_5g"] == 1
    assert "unknown" not in {x["verdict"] for x in items.values()}


def test_session_spanning_the_whole_window_counts():
    """時間帯の前に接続し、後に切断したセッション（Mist の search の start/end では漏れるもの）も数える。"""
    long = Session(AP_SPAN, S - 3 * 86400, N - 600)
    items = by_mac(judge_candidates(S, E, N, aps(AP_SPAN), [long], []))
    assert items[AP_SPAN]["verdict"] == "not_candidate" and items[AP_SPAN]["sessions_5g"] == 1


@pytest.mark.parametrize("connect,disconnect,expected", [
    (S - 600, S + 1, True),       # 開始の直後に切断
    (E - 1, E + 600, True),       # 終了の直前に接続
    (S - 600, S, False),          # 開始ちょうどに切断（時間帯は [開始, 終了)）
    (E, E + 600, False),          # 終了ちょうどに接続
    (S - 900, S - 600, False),    # 前に終わった
    (E + 60, E + 600, False),     # 後に始まった
    (None, S + 1, True),          # 接続時刻が不明なら古いとみなす
])
def test_overlap_boundaries(connect, disconnect, expected):
    assert overlaps(Session(AP_BUSY, connect, disconnect), S, E) is expected


def test_currently_connected_clients_count_when_associated_before_the_end():
    cur = [CurrentClient(AP_NOW, S - 86400)]  # 昨日からつながったまま（セッションはまだ無い）
    items = by_mac(judge_candidates(S, E, N, aps(AP_NOW, AP_ZERO), [], cur))
    assert items[AP_NOW]["verdict"] == "not_candidate"
    assert items[AP_NOW]["sessions_5g"] == 1 and items[AP_NOW]["connected_5g"] == 1
    # 時間帯の後に接続した端末は数えない
    items = by_mac(judge_candidates(S, E, N, aps(AP_NOW), [], [CurrentClient(AP_NOW, E + 60)]))
    assert items[AP_NOW]["verdict"] == "candidate"
    # 接続時刻が分からなければ数える（取りこぼしを避ける側）
    items = by_mac(judge_candidates(S, E, N, aps(AP_NOW), [], [CurrentClient(AP_NOW, None)]))
    assert items[AP_NOW]["verdict"] == "not_candidate"


def test_ap_in_list_without_sessions_is_candidate_and_unknown_aps_are_ignored():
    items = by_mac(judge_candidates(S, E, N, aps(AP_NOSESS),
                                    [Session("02000000ffff", S, S + 60)], [CurrentClient("02000000fffe", S)]))
    assert set(items) == {AP_NOSESS} and items[AP_NOSESS]["verdict"] == "candidate"


def test_candidates_come_first():
    order = [x["verdict"] for x in judge_candidates(S, E, N, aps(AP_BUSY, AP_ZERO),
                                                   [Session(AP_BUSY, S, S + 60)], [])]
    assert order == ["candidate", "not_candidate"]


def test_offline_note():
    a = ApInfo(AP_ZERO, "x", "disconnected", None, S + 600)
    assert cand.offline_note(a, S, E, N) == {"kind": "offline", "at": "2030-01-02T10:10:00Z"}
    # 時間帯の後にオフラインになった AP は注記しない
    assert cand.offline_note(ApInfo(AP_ZERO, "x", "disconnected", None, E + 60), S, E, N) is None
    # 時間帯の中で起動した（起動の前はオフライン）
    a = ApInfo(AP_ZERO, "x", "connected", N - (S + 1200), N)
    assert cand.offline_note(a, S, E, N) == {"kind": "rebooted", "at": "2030-01-02T10:20:00Z"}
    assert cand.offline_note(ApInfo(AP_ZERO, "x", "connected", 86400.0, N), S, E, N) is None


# ---------------------------------------------------------------------------
# Mist の応答の読み取り
# ---------------------------------------------------------------------------


def test_parsers_normalize_macs_and_keep_only_5ghz():
    got = cand.parse_aps([{"mac": "02:00:00:00:00:01", "name": "A", "status": "connected", "uptime": 5,
                           "last_seen": 1.5}, {"name": "no-mac"}, "junk"])
    assert got == [ApInfo(AP_ZERO, "A", "connected", 5.0, 1.5)]
    cur = cand.parse_current([{"band": "5", "ap_mac": "02-00-00-00-00-04", "assoc_time": 10},
                              {"band": "24", "ap_mac": AP_ZERO, "assoc_time": 10},
                              {"band": "6", "ap_mac": AP_ZERO}])
    assert cur == [CurrentClient(AP_NOW, 10.0)]
    ss = cand.parse_sessions([{"band": "5", "ap": AP_BUSY, "connect": 1, "disconnect": 2, "timestamp": 2},
                              {"band": "24", "ap": AP_BUSY, "connect": 1, "disconnect": 2},
                              {"band": "5", "ap": AP_BUSY, "timestamp": 9}])
    assert ss == [Session(AP_BUSY, 1.0, 2.0), Session(AP_BUSY, None, 9.0)]


def test_next_search_after_reads_only_the_cursor():
    nxt = f"/api/v1/sites/{SITE}/clients/sessions/search?band=5&limit=1000&search_after=%5B123%5D&start=1"
    assert cand.next_search_after({"next": nxt}) == "[123]"
    assert cand.next_search_after({"results": []}) is None  # 最後のページ
    # next はあるのに続きの位置を読めない → 最後のページとは区別する（途中のデータで判定しない）
    assert cand.next_search_after({"next": "https://evil.example/x?other=1"}) == cand.UNREADABLE_NEXT
    assert cand.next_search_after({"next": "/x?search_after=" + "9" * 300}) == cand.UNREADABLE_NEXT
    assert cand.next_search_after({"next": 123}) == cand.UNREADABLE_NEXT


def test_range_limits():
    lower, upper = cand.range_limits(NOW)
    assert upper == NOW + timedelta(hours=1)
    assert lower == NOW - timedelta(days=7, hours=1)


# ---------------------------------------------------------------------------
# Mist の呼び出し（httpx のモック）: ページング・やり直し・失敗
# ---------------------------------------------------------------------------


def session_row(ap, connect, disconnect):
    return {"ap": ap, "band": "5", "connect": connect, "disconnect": disconnect, "timestamp": disconnect,
            "mac": "02aa00000001", "ssid": "test-ssid"}


class MistMock:
    """AP 一覧・端末一覧・セッション検索（ページング付き）を返す。scripts[path_kind] に先に返す応答を積める。"""

    def __init__(self, ap_list, clients, pages):
        self.ap_list, self.clients, self.pages = ap_list, clients, pages
        self.scripts: dict[str, list[int]] = {}
        self.calls: list[str] = []
        self.session_queries: list[dict] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        kind = ("sessions" if path.endswith("/clients/sessions/search") else
                "clients" if path.endswith("/stats/clients") else
                "aps" if path.endswith("/stats/devices") else "other")
        self.calls.append(kind)
        assert req.headers["Authorization"] == "Token READ-TOK"  # 読み取り専用トークンだけを使う
        if self.scripts.get(kind):
            return httpx.Response(self.scripts[kind].pop(0), json={"detail": "x"})
        if kind == "aps":
            return httpx.Response(200, json=self.ap_list)
        if kind == "clients":
            return httpx.Response(200, json=self.clients)
        if kind == "sessions":
            q = dict(parse_qsl(urlsplit(str(req.url)).query))
            self.session_queries.append(q)
            i = int(json.loads(q.get("search_after", "[0]"))[0])
            body = {"results": self.pages[i], "limit": 1000, "total": sum(len(p) for p in self.pages)}
            if i + 1 < len(self.pages):
                body["next"] = (f"/api/v1/sites/{SITE}/clients/sessions/search?band=5&limit=1000"
                                f"&search_after=%5B{i + 1}%5D")
            return httpx.Response(200, json=body)
        return httpx.Response(404, json={})


def make_api(mock, waits=None):
    api = MistCaptureApi(BASE, "READ-TOK", "CAP-TOK", transport=httpx.MockTransport(mock))
    api.retry_wait = lambda sec: (waits.append(sec) if waits is not None else None) or False
    return api


AP_LIST = [{"mac": AP_ZERO, "name": "AP-zero", "status": "connected", "uptime": 864000, "last_seen": N},
           {"mac": AP_BUSY, "name": "AP-busy", "status": "connected", "uptime": 864000, "last_seen": N},
           {"mac": AP_SPAN, "name": "AP-span", "status": "connected", "uptime": 864000, "last_seen": N},
           {"mac": AP_NOW, "name": "AP-now", "status": "connected", "uptime": 864000, "last_seen": N}]


def test_load_candidates_pages_through_sessions_and_adds_current_clients():
    pages = [[session_row(AP_SPAN, S - 7200, N - 300)],         # 新しい順: 時間帯をまたぐ長いセッション
             [session_row(AP_BUSY, S + 60, S + 120),
              session_row(AP_ZERO, S - 7200, S - 3600)]]        # AP_ZERO は時間帯の前に終わった
    mock = MistMock(AP_LIST, [{"band": "5", "ap_mac": AP_NOW, "assoc_time": S - 60},
                              {"band": "24", "ap_mac": AP_ZERO, "assoc_time": S}], pages)
    out = cand.load_candidates(make_api(mock), SITE, T0, T1, NOW)
    items = by_mac(out["items"])
    assert items[AP_ZERO]["verdict"] == "candidate"
    assert {m for m, x in items.items() if x["verdict"] == "not_candidate"} == {AP_BUSY, AP_SPAN, AP_NOW}
    assert out["api_calls"] == 4 and mock.calls == ["aps", "clients", "sessions", "sessions"]
    assert out["lag_note"] is False
    # search は「開始〜今」の切断で取る（終了で切らない）
    q = mock.session_queries[0]
    assert q["band"] == "5" and int(q["start"]) <= S and int(q["end"]) >= N


def test_lag_note_when_end_is_near_now():
    mock = MistMock(AP_LIST, [], [[]])
    out = cand.load_candidates(make_api(mock), SITE, NOW.replace(minute=0), NOW.replace(minute=0) + timedelta(hours=1),
                               NOW)
    assert out["lag_note"] is True and out["api_calls"] == 3


def test_transient_errors_are_retried():
    mock = MistMock(AP_LIST, [], [[session_row(AP_BUSY, S, S + 60)]])
    mock.scripts = {"sessions": [503, 429]}
    waits: list[float] = []
    out = cand.load_candidates(make_api(mock, waits), SITE, T0, T1, NOW)
    assert by_mac(out["items"])[AP_BUSY]["verdict"] == "not_candidate"
    assert waits == [2.0, 5.0] and mock.calls.count("sessions") == 3


@pytest.mark.parametrize("kind,code", [("aps", 403), ("clients", 401), ("sessions", 400)])
def test_failures_raise_instead_of_returning_empty(kind, code):
    mock = MistMock(AP_LIST, [], [[]])
    mock.scripts = {kind: [code]}
    with pytest.raises(cand.CandidateSourceError) as ei:
        cand.load_candidates(make_api(mock), SITE, T0, T1, NOW)
    assert ei.value.status == code


def test_failure_on_a_later_page_does_not_give_a_partial_result():
    pages = [[session_row(AP_BUSY, S, S + 60)], [session_row(AP_ZERO, S, S + 60)]]
    mock = MistMock(AP_LIST, [], pages)
    calls = {"n": 0}
    orig = mock.__call__

    def handler(req):
        if req.url.path.endswith("/sessions/search"):
            calls["n"] += 1
            if calls["n"] >= 2:
                return httpx.Response(500, json={})
        return orig(req)

    with pytest.raises(cand.CandidateSourceError):
        cand.load_candidates(make_api(handler), SITE, T0, T1, NOW)


def test_unreadable_next_is_an_error_not_the_last_page():
    class Api:
        def client_sessions(self, *a, **k):
            return Resp(200, {"results": [session_row(AP_BUSY, S, S + 60)], "next": "/x?limit=1000"})
    with pytest.raises(cand.CandidateSourceError) as ei:
        cand.fetch_sessions(Api(), SITE, S, N)
    assert ei.value.code == "mist_unreadable_next"


def test_client_list_is_requested_without_paging():
    """stats/clients は limit を付けても全件を返す（50番の実測）ので、1 回だけ呼ぶ。"""
    seen = []

    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(200, json=[])
    make_api(handler).client_stats(SITE)
    assert len(seen) == 1 and seen[0].endswith("/stats/clients")


def test_too_many_pages_is_an_error(monkeypatch):
    monkeypatch.setattr(cand, "MAX_SESSION_PAGES", 2)
    mock = MistMock(AP_LIST, [], [[], [], []])
    with pytest.raises(cand.CandidateSourceError) as ei:
        cand.fetch_sessions(make_api(mock), SITE, S, N, max_pages=2)
    assert ei.value.code == "mist_too_many_sessions"


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


class FakeCandApi:
    def __init__(self, ap_list, clients, sessions, fail: dict | None = None):
        self.ap_list, self.clients, self.sessions = ap_list, clients, sessions
        self.fail = fail or {}
        self.session_args: list[tuple] = []

    def ap_stats(self, site_id):
        return Resp(self.fail.get("aps", 200), self.ap_list)

    def client_stats(self, site_id):
        return Resp(self.fail.get("clients", 200), self.clients)

    def client_sessions(self, site_id, start_ts, end_ts, search_after=None):
        self.session_args.append((site_id, start_ts, end_ts, search_after))
        return Resp(self.fail.get("sessions", 200), {"results": self.sessions})


@pytest.fixture
def api_box(pcap_db, monkeypatch):
    from routers import pcap as api_mod
    box = {"api": FakeCandApi(AP_LIST, [], [session_row(AP_BUSY, S + 60, S + 120)])}
    monkeypatch.setattr(api_mod, "api_factory", lambda cred_id: box["api"])
    monkeypatch.setattr(api_mod, "_utcnow", lambda: NOW)
    app = FastAPI()
    app.include_router(api_mod.router)
    with TestClient(app) as c:
        box["client"] = c
        yield box


def q(c, frm, to, site=SITE):
    return c.get("/api/pcap/candidates", params={"site_id": site, "from": frm, "to": to})


def test_api_returns_verdicts_from_mist_records(api_box):
    r = q(api_box["client"], "2030-01-02T10:00:00Z", "2030-01-02T11:00:00Z")
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "mist_sessions" and body["lookback_days"] == 7
    assert "total_buckets" not in body and "bucket_minutes" not in body
    items = by_mac(body["items"])
    assert items[AP_BUSY]["verdict"] == "not_candidate" and items[AP_BUSY]["sessions_5g"] == 1
    assert items[AP_ZERO]["verdict"] == "candidate"
    assert {x["verdict"] for x in body["items"]} <= {"candidate", "not_candidate"}
    assert body["api_calls"] == 3 and body["lag_note"] is False
    # タイムゾーン付きの入力も UTC に直して扱う（19:00+09:00 = 10:00Z）
    r2 = q(api_box["client"], "2030-01-02T19:00:00+09:00", "2030-01-02T20:00:00+09:00")
    assert r2.status_code == 200 and r2.json()["from"] == "2030-01-02T10:00:00Z"


def test_api_accepts_seven_days(api_box):
    r = q(api_box["client"], "2029-12-26T13:00:00Z", "2030-01-02T13:00:00Z")
    assert r.status_code == 200, r.text
    # search は時間帯の開始から今まで
    _site, st, en, _after = api_box["api"].session_args[-1]
    assert st <= ts(datetime(2029, 12, 26, 13)) and en >= N


def test_api_accepts_half_hour_offsets(api_box):
    """30 分ずれたタイムゾーン（例: +05:30）の正時も受け付ける。"""
    r = q(api_box["client"], "2030-01-02T15:00:00+05:30", "2030-01-02T16:00:00+05:30")
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("frm,to,word", [
    ("2029-12-26T10:00:00Z", "2030-01-02T10:00:00Z", "7 日"),        # 7 日より前
    ("2030-01-02T12:00:00Z", "2030-01-02T14:00:00Z", "未来"),        # 未来
    ("2030-01-02T09:10:00Z", "2030-01-02T11:00:00Z", "1 時間単位"),   # 正時でない
    ("2030-01-02T11:00:00Z", "2030-01-02T11:00:00Z", "前"),          # from >= to
    ("2030-01-02T11:00:00Z", "2030-01-02T10:00:00Z", "前"),          # 逆順
    ("not-a-date", "2030-01-02T11:00:00Z", "形式"),
])
def test_api_rejects_bad_ranges(api_box, frm, to, word):
    r = q(api_box["client"], frm, to)
    assert r.status_code == 400 and word in r.json()["detail"]


def test_api_rejects_bad_site(api_box):
    assert q(api_box["client"], "2030-01-02T10:00:00Z", "2030-01-02T11:00:00Z", site="../x").status_code == 400


@pytest.mark.parametrize("fail,status,code", [
    ({"sessions": 429}, 503, "mist_rate_limited"),
    ({"aps": 403}, 502, "mist_auth"),
    ({"clients": 500}, 502, "mist_unavailable"),
    ({"sessions": -1}, 502, "mist_unavailable"),
])
def test_api_reports_mist_failures_with_a_reason(api_box, fail, status, code):
    api_box["api"] = FakeCandApi(AP_LIST, [], [], fail=fail)
    r = q(api_box["client"], "2030-01-02T10:00:00Z", "2030-01-02T11:00:00Z")
    assert r.status_code == status
    d = r.json()["detail"]
    assert d["code"] == code and d["message"]


def test_api_runs_one_judgement_per_site_at_a_time(api_box):
    from routers import pcap as api_mod
    api_mod._CAND_ACTIVE.add(SITE)
    try:
        r = q(api_box["client"], "2030-01-02T10:00:00Z", "2030-01-02T11:00:00Z")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "candidates_running"
    finally:
        api_mod._CAND_ACTIVE.discard(SITE)
    # 終われば（失敗でも）次を受け付ける
    api_box["api"] = FakeCandApi(AP_LIST, [], [], fail={"sessions": 500})
    assert q(api_box["client"], "2030-01-02T10:00:00Z", "2030-01-02T11:00:00Z").status_code == 502
    assert SITE not in api_mod._CAND_ACTIVE
    api_box["api"] = FakeCandApi(AP_LIST, [], [])
    assert q(api_box["client"], "2030-01-02T10:00:00Z", "2030-01-02T11:00:00Z").status_code == 200


def test_api_without_token_is_400(api_box):
    api_box["api"] = None
    r = q(api_box["client"], "2030-01-02T10:00:00Z", "2030-01-02T11:00:00Z")
    assert r.status_code == 400


def test_old_db_based_judgement_is_gone():
    """44番の client_metrics による判定（バケット・収集率・判定不可）は使わない。"""
    for name in ("ApSample", "ClientSample", "BUCKET_MINUTES", "VERDICT_UNKNOWN", "window_limits",
                 "elapsed_bucket_count"):
        assert not hasattr(cand, name), name
