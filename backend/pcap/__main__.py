"""CLI: python -m pcap analyze <pcapng> --radios <radios.json> [--json]

radios.json は無線の一覧（list か {"radios": [...]}）。各要素:
  {"ap_mac", "ap_name", "model", "radio": "band_5"|"band_24", "radio_mac", "channel", "bandwidth",
   "role": "target"|"collision_only"}
1 ファイル = 1 グループとして、API と同じ関数（count_group / judge）で集計する。
"""
from __future__ import annotations

import argparse
import json
import sys

from .analysis import GroupInput, count_group, judge
from .parser import ParseStats, parse_file
from .radios import Radio


def load_radios(path: str) -> list[Radio]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    items = data.get("radios", []) if isinstance(data, dict) else data
    return [Radio.from_dict(d) for d in items]


def analyze_file(pcap_path: str, radios: list[Radio]) -> tuple[list[dict], dict]:
    stats = ParseStats()
    gc = count_group(parse_file(pcap_path, stats), radios)
    rows = judge([GroupInput(0, radios, gc, {r.ap_mac for r in radios})])
    meta = {"packets": gc.packets, "unattributed": dict(gc.unattributed), "parse_errors": stats.errors}
    return rows, meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pcap")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="保存済みの pcapng を解析して無線ごとの表を出す")
    a.add_argument("pcapng")
    a.add_argument("--radios", required=True)
    a.add_argument("--json", action="store_true")
    a.add_argument("--include-excluded", action="store_true", help="dual-5GHz の無線も出す")
    args = ap.parse_args(argv)
    rows, meta = analyze_file(args.pcapng, load_radios(args.radios))
    if not args.include_excluded:
        rows = [r for r in rows if r["role"] == "target"]
    if args.json:
        json.dump({"meta": meta, "items": rows}, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    print(f"packets={meta['packets']} unattributed={meta['unattributed']}")
    print(f"{'ap_name':20s} {'radio':8s} {'ch':>4s} {'bw':>4s} {'total':>6s} {'tx':>5s} {'rx':>6s} "
          f"{'retry%':>6s} verdict")
    for r in rows:
        print(f"{r['ap_name'][:20]:20s} {r['radio']:8s} {r['channel']:4d} {r['bandwidth']:4d} {r['total']:6d} "
              f"{r['tx']:5d} {r['rx']:6d} {100 * r['retry_rate']:6.1f} {r['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
