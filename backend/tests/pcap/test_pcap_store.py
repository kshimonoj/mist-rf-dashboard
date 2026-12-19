"""pcap.store: ローテート（日数と容量）と、rotate_logs から独立していること。"""
from __future__ import annotations

import os
from datetime import timedelta

import pytest

from conftest import SITE, new_run
from pcap import store


def _put_file(base, rid, size):
    d = store.run_dir(SITE, rid, str(base / "pcaps"))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "11111111-0000-4000-8000-000000000001.pcapng"), "wb") as f:
        f.write(b"\0" * size)
    return d


def _run_ids(factory):
    from models import PcapRun
    db = factory()
    try:
        return {r.id for r in db.query(PcapRun).all()}
    finally:
        db.close()


def test_rotate_by_age_keeps_recent_and_running(pcap_db, tmp_path):
    now = store.now_utc()
    old = new_run(pcap_db, [], status="completed", created_at=now - timedelta(days=8))
    recent = new_run(pcap_db, [], status="completed", created_at=now - timedelta(days=1))
    running = new_run(pcap_db, [], status="running", created_at=now - timedelta(days=30))
    d_old = _put_file(tmp_path, old, 10)
    _put_file(tmp_path, recent, 10)
    deleted = store.rotate(str(tmp_path / "pcaps"), retention_days=7, max_total_bytes=10 ** 9, now=now)
    assert deleted == [old]
    assert not os.path.exists(d_old)
    assert _run_ids(pcap_db) == {recent, running}


def test_rotate_by_total_size_deletes_oldest_first(pcap_db, tmp_path):
    now = store.now_utc()
    rids = [new_run(pcap_db, [], status="completed", created_at=now - timedelta(hours=10 - i)) for i in range(4)]
    for rid in rids:
        _put_file(tmp_path, rid, 1000)
    deleted = store.rotate(str(tmp_path / "pcaps"), retention_days=7, max_total_bytes=2500, now=now)
    assert deleted == rids[:2]
    assert _run_ids(pcap_db) == set(rids[2:])


def test_delete_run_data_removes_rows_and_files(pcap_db, tmp_path):
    from models import PcapRadioCount
    rid = new_run(pcap_db, [], status="completed")
    d = _put_file(tmp_path, rid, 5)
    store.save_rows(rid, [{"group": 0, "ap_mac": "020000000001", "ap_name": "A", "model": "APX",
                           "radio": "band_5", "role": "target", "channel": 36, "bandwidth": 20, "total": 0,
                           "tx": 0, "rx": 0, "breakdown": {}, "retry": 0, "retry_rate": 0.0,
                           "attribution": {}, "heard_by": [], "listeners": [], "verdict": "suspect",
                           "verdict_reason": "x"}])
    assert store.delete_run_data(rid, str(tmp_path / "pcaps")) is True
    assert not os.path.exists(d)
    db = pcap_db()
    assert db.query(PcapRadioCount).count() == 0
    db.close()


def test_safe_id_rejects_traversal():
    with pytest.raises(ValueError):
        store.capture_path("../etc", "0" * 32, "11111111-0000-4000-8000-000000000001")
    with pytest.raises(ValueError):
        store.capture_path(SITE, "../x", "11111111-0000-4000-8000-000000000001")
    with pytest.raises(ValueError):
        store.capture_path(SITE, "0" * 32, "../../x")


def test_pcap_dir_is_outside_rotate_logs_target():
    import scheduler
    logs = os.path.realpath(scheduler.LOGS_DIR)
    pcaps = os.path.realpath(store.PCAP_DIR)
    assert os.path.commonpath([logs, pcaps]) != logs  # data/pcaps は data/logs の配下ではない
