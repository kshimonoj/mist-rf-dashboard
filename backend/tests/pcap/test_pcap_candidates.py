"""要件2の候補出し（pcap/candidates.py と GET /api/pcap/candidates）。データは合成（MAC は 02: 始まり）。"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import SITE
from pcap import candidates as cand
from pcap.candidates import ApSample, ClientSample, judge_candidates

T0 = datetime(2030, 1, 1, 10, 0, 0)
T1 = T0 + timedelta(hours=2)  # 12 バケット

ALWAYS_ZERO = "020000000001"
HAS_CLIENT = "020000000002"
MISSING = "020000000003"
BECOMES_ZERO = "020000000004"
OFFLINE = "020000000005"
NO_ROWS = "020000000006"
ONLY_24 = "020000000007"


def polls(mac, name, every=5, start=T0, end=T1, status="connected", skip=lambda i: False):
    out, t, i = [], start, 0
    while t < end:
        if not skip(i):
            out.append(ApSample(mac, name, t + timedelta(seconds=30), status))
        t += timedelta(minutes=every)
        i += 1
    return out


def clients(mac, band="5", start=T0, end=T1, every=10, n=1):
    out, t = [], start
    while t < end:
        for k in range(n):
            out.append(ClientSample(mac, t + timedelta(seconds=40), band, f"02aa000000{k:02d}"))
        t += timedelta(minutes=every)
    return out


OTHER = "020000000009"  # サイト内の別の AP（端末の収集が動いていた証拠として 2.4GHz の端末を置く）


def site_rows(start=T0, end=T1):
    """サイト全体で端末の収集が動いていたことを示す行（判定対象とは別の AP、2.4GHz）。"""
    return clients(OTHER, band="24", start=start, end=end)


def by_mac(items):
    return {x["ap_mac"]: x for x in items}


def test_cases_from_spec():
    aps = (polls(ALWAYS_ZERO, "AP-zero")
           + polls(HAS_CLIENT, "AP-busy")
           # 欠測: 12 バケット中 5 バケットだけ収集（半分未満）
           + polls(MISSING, "AP-gappy", every=10, skip=lambda i: i >= 5)
           + polls(BECOMES_ZERO, "AP-later-zero")
           + polls(OFFLINE, "AP-offline", status="disconnected")
           + polls(ONLY_24, "AP-24only"))
    cls = (clients(HAS_CLIENT, n=3)
           # 途中からゼロ: 前半 1 時間だけ端末がいた
           + clients(BECOMES_ZERO, end=T0 + timedelta(hours=1), n=2)
           + clients(ONLY_24, band="24", n=4))
    items = by_mac(judge_candidates(T0, T1, aps, cls, known_aps={NO_ROWS: "AP-silent"}))

    assert items[ALWAYS_ZERO]["verdict"] == "candidate"
    assert items[ALWAYS_ZERO]["collected_buckets"] == 12 and items[ALWAYS_ZERO]["max_clients_5g"] == 0
    assert items[HAS_CLIENT]["verdict"] == "not_candidate" and items[HAS_CLIENT]["max_clients_5g"] == 3
    assert items[MISSING]["verdict"] == "unknown" and items[MISSING]["collected_buckets"] == 5
    assert items[BECOMES_ZERO]["verdict"] == "not_candidate" and items[BECOMES_ZERO]["max_clients_5g"] == 2
    assert items[OFFLINE]["verdict"] == "unknown" and items[OFFLINE]["collected_buckets"] == 0
    assert items[NO_ROWS]["verdict"] == "unknown" and items[NO_ROWS]["max_clients_5g"] is None
    # 2.4GHz の端末しかいない AP は、5GHz では「ずっとゼロ」
    assert items[ONLY_24]["verdict"] == "candidate"
    assert all(x["total_buckets"] == 12 for x in items.values())
    # 候補 → 判定不可 → 候補でない の順
    order = [x["verdict"] for x in judge_candidates(T0, T1, aps, cls, known_aps={NO_ROWS: "AP-silent"})]
    assert order == sorted(order, key=["candidate", "unknown", "not_candidate"].index)


def test_exactly_half_collected_is_judged():
    aps = polls(MISSING, "AP-half", every=10, skip=lambda i: i % 2 == 1)  # 6/12
    items = by_mac(judge_candidates(T0, T1, aps, site_rows()))
    assert items[MISSING]["collected_buckets"] == 6 and items[MISSING]["verdict"] == "candidate"


def test_client_rows_in_uncollected_buckets_are_ignored_and_window_is_half_open():
    # 後半 1 時間は ap_metrics が無い。そこにある端末の行は判定に使わない
    aps = polls(ALWAYS_ZERO, "AP", end=T0 + timedelta(hours=1)) + polls(ALWAYS_ZERO, "AP", end=T0 + timedelta(hours=1))
    cls = clients(ALWAYS_ZERO, start=T0 + timedelta(hours=1)) + [ClientSample(ALWAYS_ZERO, T1, "5", "02aa00000099")]
    items = by_mac(judge_candidates(T0, T1, aps, cls + site_rows()))
    assert items[ALWAYS_ZERO]["collected_buckets"] == 6 and items[ALWAYS_ZERO]["verdict"] == "candidate"


def test_window_limits():
    lower, upper = cand.window_limits(datetime(2030, 1, 2, 9, 15))
    assert upper == datetime(2030, 1, 2, 10, 0) and lower == datetime(2030, 1, 1, 10, 0)
    lower, upper = cand.window_limits(datetime(2030, 1, 2, 9, 0))
    assert upper == datetime(2030, 1, 2, 9, 0)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

NOW = datetime(2030, 1, 2, 12, 20)  # 選べる範囲: 2030-01-01 13:00 〜 2030-01-02 13:00（UTC）


@pytest.fixture
def client(pcap_db, monkeypatch):
    from models import ApMetrics, ClientMetrics
    from routers import pcap as api_mod
    db = pcap_db()
    t = datetime(2030, 1, 2, 9, 0)
    while t < datetime(2030, 1, 2, 12, 0):
        for mac, name in ((ALWAYS_ZERO, "AP-zero"), (HAS_CLIENT, "AP-busy")):
            db.add(ApMetrics(site_id=SITE, ap_id=f"id-{mac}", ap_name=name, mac=mac, timestamp=t,
                             status="connected"))
        db.add(ApMetrics(site_id="99999999-0000-0000-0000-000000000000", ap_id="x", ap_name="other-site",
                         mac="020000000099", timestamp=t, status="connected"))
        db.add(ClientMetrics(site_id=SITE, ap_mac=HAS_CLIENT, mac="02aa00000001", band="5", timestamp=t))
        db.add(ClientMetrics(site_id=SITE, ap_mac=ALWAYS_ZERO, mac="02aa00000002", band="24", timestamp=t))
        t += timedelta(minutes=5)
    db.commit()
    db.close()
    monkeypatch.setattr(api_mod, "_utcnow", lambda: NOW)
    app = FastAPI()
    app.include_router(api_mod.router)
    with TestClient(app) as c:
        yield c


def q(c, frm, to, site=SITE):
    return c.get("/api/pcap/candidates", params={"site_id": site, "from": frm, "to": to})


def test_api_returns_verdicts_for_site_only(client):
    r = q(client, "2030-01-02T09:00:00Z", "2030-01-02T12:00:00Z")
    assert r.status_code == 200
    body = r.json()
    assert body["total_buckets"] == 18 and body["bucket_minutes"] == 10
    items = by_mac(body["items"])
    assert set(items) == {ALWAYS_ZERO, HAS_CLIENT}
    assert items[ALWAYS_ZERO]["verdict"] == "candidate"
    assert items[HAS_CLIENT]["verdict"] == "not_candidate"
    # タイムゾーン付きの入力も UTC に直して扱う（18:00+09:00 = 09:00Z）
    r2 = q(client, "2030-01-02T18:00:00+09:00", "2030-01-02T21:00:00+09:00")
    assert r2.status_code == 200 and r2.json()["from"] == "2030-01-02T09:00:00Z"


@pytest.mark.parametrize("frm,to,word", [
    ("2030-01-01T12:00:00Z", "2030-01-01T14:00:00Z", "24"),        # 24 時間より前
    ("2030-01-02T12:00:00Z", "2030-01-02T14:00:00Z", "未来"),       # 未来
    ("2030-01-02T09:30:00Z", "2030-01-02T11:00:00Z", "1 時間単位"),  # 1 時間単位でない
    ("2030-01-02T11:00:00Z", "2030-01-02T11:00:00Z", "前"),         # from >= to
    ("not-a-date", "2030-01-02T11:00:00Z", "形式"),
])
def test_api_rejects_bad_ranges(client, frm, to, word):
    r = q(client, frm, to)
    assert r.status_code == 400 and word in r.json()["detail"]


def test_api_rejects_bad_site(client):
    assert q(client, "2030-01-02T09:00:00Z", "2030-01-02T10:00:00Z", site="../x").status_code == 400


def test_future_buckets_are_not_counted_in_current_hour():
    """現在の時間を含む範囲では、まだ来ていないバケットを分母に入れない（全 AP が判定不可にならない）。"""
    now = T0 + timedelta(minutes=25)           # 10:25 → 始まっているバケットは 3 つ
    aps = polls(ALWAYS_ZERO, "AP-now", end=now)
    items = by_mac(judge_candidates(T0, T0 + timedelta(hours=1), aps, site_rows(end=now), now=now))
    assert items[ALWAYS_ZERO]["total_buckets"] == 3
    assert items[ALWAYS_ZERO]["verdict"] == "candidate"
    assert cand.elapsed_bucket_count(T0, T1, T0) == 0
    assert cand.elapsed_bucket_count(T0, T1, T1 + timedelta(hours=1)) == 12


def test_buckets_without_any_client_rows_in_the_site_are_not_collected():
    """サイト全体で端末の行が無いバケットは、端末の収集が止まっていた可能性があるので使わない。"""
    aps = polls(ALWAYS_ZERO, "AP-zero")
    # 行がまったく無い → 全バケットが収集なし → 判定不可（0 台の候補にしない）
    items = by_mac(judge_candidates(T0, T1, aps, []))
    assert items[ALWAYS_ZERO]["collected_buckets"] == 0 and items[ALWAYS_ZERO]["verdict"] == "unknown"
    # 前半 1 時間だけサイトに行がある → 6/12 で判定する
    items = by_mac(judge_candidates(T0, T1, aps, site_rows(end=T0 + timedelta(hours=1))))
    assert items[ALWAYS_ZERO]["collected_buckets"] == 6 and items[ALWAYS_ZERO]["verdict"] == "candidate"
    # 前半 50 分だけ → 5/12 で判定不可
    items = by_mac(judge_candidates(T0, T1, aps, site_rows(end=T0 + timedelta(minutes=50))))
    assert items[ALWAYS_ZERO]["collected_buckets"] == 5 and items[ALWAYS_ZERO]["verdict"] == "unknown"


def test_rows_of_some_aps_count_for_the_whole_site():
    """一部の AP にだけ行があるバケットは、サイト全体で収集が動いていたので、他の AP は 0 台とみなす。"""
    aps = polls(ALWAYS_ZERO, "AP-zero") + polls(HAS_CLIENT, "AP-busy")
    items = by_mac(judge_candidates(T0, T1, aps, clients(HAS_CLIENT, n=2)))
    assert items[ALWAYS_ZERO]["collected_buckets"] == 12 and items[ALWAYS_ZERO]["verdict"] == "candidate"
    assert items[HAS_CLIENT]["verdict"] == "not_candidate" and items[HAS_CLIENT]["max_clients_5g"] == 2
