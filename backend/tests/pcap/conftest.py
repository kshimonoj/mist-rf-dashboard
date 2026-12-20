"""tests/pcap 共通: 隔離した DB と、Mist API のモック。"""
from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import _pcapsynth as S
from pcap import store
from pcap.mist_api import Resp

SITE = "00000000-0000-4000-8000-000000000001"
FAKE_JWT = "FAKEJWT-do-not-leak-0123456789"


@pytest.fixture
def pcap_db(tmp_path):
    from database import Base
    import models  # noqa: F401  テーブル定義を登録する

    eng = create_engine(f"sqlite:///{tmp_path / 'pcap_test.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng)
    store.set_session_factory(factory)
    yield factory
    store.set_session_factory(None)
    eng.dispose()


def ap_stat(mac: str, name: str, ch5: int, radio_mac: str, dual5: tuple[int, int, str] | None = None,
            model: str = "APX") -> dict:
    rs = {"band_5": {"channel": ch5, "bandwidth": 20, "mac": radio_mac, "usage": "5"}}
    if dual5:
        rs["band_24"] = {"channel": dual5[0], "bandwidth": dual5[1], "mac": dual5[2], "usage": "5"}
    return {"mac": mac, "name": name, "model": model, "radio_stat": rs}


class FakeApi:
    """Mist のキャプチャ API のモック。1 サイトで同時 1 本の制約を再現する。"""

    def __init__(self, ap_stats: list[dict], frames_for=None):
        self.calls: list[tuple] = []
        self.running: dict | None = None
        self.listed: dict[str, dict] = {}
        self.ap_stats_body = ap_stats
        self.frames_for = frames_for or (lambda aps: [])
        self.start_script: list[Resp] = []
        self.status_script: list[Resp] = []
        self.list_hook = None
        self.start_hook = None
        self.list_visible = True
        self.download_fail = False
        #: ダウンロードで先に投げる例外（1 回ごとに 1 つ使う）と、呼ぶたびに例外を返す関数
        self.download_errors: list[Exception] = []
        self.download_error_fn = None
        self.invalid: dict = {}
        self.drop_from_listing: set[str] = set()
        self.n = 0

    def capture_status(self, site_id):
        self.calls.append(("GET",))
        if self.status_script:
            return self.status_script.pop(0)
        return Resp(200, dict(self.running) if self.running else {})

    def capture_start(self, site_id, body):
        aps = sorted(body.get("aps") or {})
        self.calls.append(("POST", tuple(aps), body.get("duration")))
        if self.start_hook:
            self.start_hook(aps)
        if self.start_script:
            r = self.start_script.pop(0)
            if r.code == -1 and getattr(r, "_side_effect_running", None):
                self.running = r._side_effect_running
            return r
        if self.running:
            return Resp(400, {"detail": "Recording already in progress"})
        self.n += 1
        cid = f"11111111-0000-4000-8000-{self.n:012d}"
        self.running = {"id": cid, "aps": aps, "timestamp": time.time()}
        listed_aps = [a for a in aps if a not in self.drop_from_listing]
        self.listed[cid] = {"id": cid, "aps": listed_aps,
                            "pcap_url": f"https://api.ac2.mist.com/api/v1/forward/download?jwt={FAKE_JWT}&c={cid}"}
        return Resp(200, {"id": cid, "aps": aps, "duration": body.get("duration"), "invalid_aps": dict(self.invalid),
                          "ap_count": len(listed_aps)})

    def capture_stop(self, site_id):
        self.calls.append(("DELETE",))
        if self.running:
            self.running = None
            return Resp(200, {})
        return Resp(400, {"detail": "No pcap currently running"})

    def list_pcaps(self, site_id):
        self.calls.append(("LIST",))
        if self.list_hook:
            self.list_hook()
        if not self.list_visible:
            return Resp(200, {"results": []})
        return Resp(200, {"results": list(self.listed.values())})

    def ap_stats(self, site_id):
        self.calls.append(("STATS",))
        return Resp(200, self.ap_stats_body)

    def download(self, url, dest):
        self.calls.append(("DOWNLOAD",))
        if self.download_errors:
            raise self.download_errors.pop(0)
        if self.download_error_fn is not None:
            err = self.download_error_fn()
            if err is not None:
                raise err
        if self.download_fail:
            raise RuntimeError("download failed: HTTP 500")
        cid = url.split("c=")[-1]
        data = S.pcapng(self.frames_for(self.listed[cid]["aps"]))
        with open(dest, "wb") as f:
            f.write(data)
        return len(data)

    def count(self, name):
        return sum(1 for c in self.calls if c[0] == name)


def new_run(factory, groups, seconds=5, status="queued", site=SITE, created_at=None, run_id=None):
    from models import PcapGroup, PcapRun
    rid = run_id or uuid.uuid4().hex
    db = factory()
    db.add(PcapRun(id=rid, site_id=site, seconds=seconds, status=status, groups_total=len(groups),
                   groups_done=0, created_at=created_at or store.now_utc()))
    for g in groups:
        db.add(PcapGroup(run_id=rid, group_index=g.index, ap_macs=store.dumps(g.ap_macs), status="pending"))
    db.commit()
    db.close()
    return rid
