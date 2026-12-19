"""外部素材テスト: 41番の実キャプチャを CLI と同じ関数で解析する。

- C5: 41番の無線別件数と一致すること
- C4: AP47 だけのキャプチャを 1 グループ目、AP02 を別グループとした run で、AP02 の heard_by に AP47 が入ること

実ファイルと期待値は **リポジトリ外**（実 MAC を含むため）。既定の場所に無ければ skip する
（golden と同じ扱い）。場所は環境変数 PCAP_TRIALS_DIR で変えられる。
期待値はすべて外部ファイル（logs/c5_radios.json の expected）から読み、このファイルに書かない。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

BASE = os.path.expanduser(os.getenv("PCAP_TRIALS_DIR", "~/work/pcap-trials"))
SPEC = os.path.join(BASE, "logs", "c5_radios.json")
SPEC_C4 = os.path.join(BASE, "logs", "c4_heard.json")


def _spec(spec_path=SPEC):
    if not os.path.isfile(spec_path):
        pytest.skip("external pcap material not found")
    with open(spec_path, encoding="utf-8") as f:
        spec = json.load(f)
    path = os.path.join(BASE, "pcaps", spec["capture_file"])
    if not os.path.isfile(path):
        pytest.skip("external pcap file not found")
    return spec, path


def test_c5_counts_match_investigation():
    from pcap.__main__ import analyze_file, load_radios
    spec, path = _spec()
    rows, meta = analyze_file(path, load_radios(SPEC))
    exp = spec["expected"]
    assert meta["packets"] == exp["packets"] and meta["parse_errors"] == []
    got = {f"{r['ap_mac']}/{r['radio']}": r["total"] for r in rows}
    mismatched = [k for k in exp if k != "packets" and got.get(k) != exp[k]]
    assert mismatched == [], f"{len(mismatched)} radio(s) mismatched"
    assert sum(got.values()) == exp["packets"]


def test_cli_runs_on_c5():
    spec, path = _spec()
    backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    out = subprocess.run([sys.executable, "-m", "pcap", "analyze", path, "--radios", SPEC, "--json"],
                         cwd=backend, capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    assert data["meta"]["packets"] == spec["expected"]["packets"]
    assert all(r["role"] == "target" for r in data["items"])


def test_c4_heard_by_across_groups():
    """C5 の代替: 別グループの AP47（ch36）が AP02 の ch36 のビーコンを受信し、heard_by に入る。"""
    from pcap.analysis import GroupInput, count_group, judge
    from pcap.parser import ParseStats, parse_file
    from pcap.radios import Radio
    spec, path = _spec(SPEC_C4)
    exp = spec["expected"]
    groups, stats = [], ParseStats()
    for g in spec["groups"]:
        radios = [Radio.from_dict(d) for d in g["radios"]]
        counts = count_group(parse_file(path, stats), radios) if g["capture"] else None
        groups.append(GroupInput(g["index"], radios, counts, {r.ap_mac for r in radios} if counts else set()))
    assert stats.packets == exp["packets"] and stats.errors == []

    # 受信したビーコンの件数（41番の実測 527 件）
    src = next(r for r in groups[1].radios if r.radio == exp["beacons_from"]["radio"])
    n = sum(1 for p in parse_file(path, ParseStats())
            if p.fc_type == 0 and p.fc_subtype == 8 and p.addr2 and src.owns_bssid(p.addr2))
    assert n == exp["beacons_from"]["count"]

    rows = {(r["ap_mac"], r["radio"]): r for r in judge(groups)}
    tgt = rows[(exp["heard_by_target"]["ap_mac"], exp["heard_by_target"]["radio"])]
    lis = exp["listener"]
    assert any(h["ap_mac"] == lis["ap_mac"] and h["radio"] == lis["radio"] and h["group"] == 0
               for h in tgt["heard_by"])
    assert any(x["ap_mac"] == lis["ap_mac"] and x["group"] == 0 for x in tgt["listeners"])
    # 同じグループの AP47 自身の行には heard_by が入らない（他グループの受信だけを数える）
    assert rows[(lis["ap_mac"], lis["radio"])]["heard_by"] == []
