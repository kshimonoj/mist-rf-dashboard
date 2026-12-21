"""ビーコン確認（48番）: 0 件の AP が本当に電波を出していないかを、他の AP のスキャン無線で確かめる。

再起動の直後は端末がいない。AP は自分のビーコンを自分のキャプチャに入れない（41番）。同じチャネルに
他の AP がいなければ、正常な無線でも radiotap のキャプチャは 0 件になる。そこで、同じサイトの他の AP の
専用スキャン無線（端末に影響しない）を対象 AP の 5GHz のチャネルに合わせて type "scan" でキャプチャし、
対象の BSSID のビーコンが聞こえるかを見る。

実測（48番 §1）:
- aps の AP ごとの channel / width / tcpdump_expression が効く（応答と一覧の pcap_aps に反映される）。
  トップレベルの channel は応答で "7" になることがあるので、AP ごとに必ず明示し、pcap_aps で確かめる
- tcpdump_expression "type mgt subtype beacon" でビーコンだけになる
- 聞き手を別のチャネルに合わせると、他のビーコンは入るが対象のビーコンは 0 件になる（否定側も成り立つ）
- scan は num_packets に達しても自然には終わらない。決まった秒数で止める
- 送信カウンタ（radio_stat.band_5.tx_pkts）は AP45 で常に 0、AP47 でもビーコンを数えない。使わない

判定:
- 対象のビーコンが 1 件以上 → heard（静か。電波は出ている）
- 対象のチャネルに合わせた聞き手が受け付けられ、他のビーコンは入ったのに対象は 0 件 → not_heard（検出）
- 聞き手がいない・チャネルが反映されない・何も受信しない・キャプチャの失敗 → unverifiable（確認不可）
"""
from __future__ import annotations

import logging
import math
import os
import uuid
from typing import Any, Callable, Iterable, Optional

from . import store
from .grouping import Group
from .mist_api import MistCaptureApi
from .evidence import first_target_beacon
from .parser import Packet, ParseStats, parse_file
from .radios import norm_mac
from .runner import ABORT_BUSY, ABORT_FORBIDDEN, Abort, CaptureRunner, GroupState, _is_zero

logger = logging.getLogger(__name__)

#: キャプチャの秒数（AP45 のスキャン無線は 1 秒に数十件のビーコンを拾う。巡回する AP47 でも 15 秒で 25〜32 件）
BEACON_CHECK_SECONDS = 10
#: 聞き手 1 台あたりの上限（ファイルの大きさを抑える。scan はこの上限で自然には終わらない）
BEACON_NUM_PACKETS = 200
#: 聞き手の最大数（近い順）
MAX_LISTENERS = 6
BEACON_FILTER = "type mgt subtype beacon"

HEARD = "heard"
NOT_HEARD = "not_heard"
UNVERIFIABLE = "unverifiable"
RESULTS = frozenset({HEARD, NOT_HEARD, UNVERIFIABLE})

R_NO_LISTENERS = "no_listeners"
R_MODELS_UNAVAILABLE = "models_unavailable"
R_STATS_FAILED = "stats_failed"
R_TARGET_NO_RADIO = "target_no_radio"
R_CHANNEL_NOT_APPLIED = "channel_not_applied"
R_LISTENERS_REJECTED = "listeners_rejected"
R_NOTHING_RECEIVED = "nothing_received"
R_CAPTURE_FAILED = "capture_failed"
REASONS = frozenset({
    R_NO_LISTENERS, R_MODELS_UNAVAILABLE, R_STATS_FAILED, R_TARGET_NO_RADIO, R_CHANNEL_NOT_APPLIED,
    R_LISTENERS_REJECTED, R_NOTHING_RECEIVED, R_CAPTURE_FAILED,
})


class BeaconAbort(Exception):
    """他の人のキャプチャ中・権限不足。ループの停止理由にする（確認不可にはしない）。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------------------
# 純関数
# ---------------------------------------------------------------------------


def scanning_models(body: Any) -> Optional[set[str]]:
    """GET /const/device_models の応答から、スキャン無線のある機種を集める。読めなければ None。"""
    if not isinstance(body, list):
        return None
    return {str(d.get("model")) for d in body if isinstance(d, dict) and d.get("model") and d.get("has_scanning_radio")}


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def target_radio(a: dict[str, Any]) -> Optional[dict[str, Any]]:
    """AP 統計から 5GHz（band_5）の無線を返す。無効・チャネル無し・MAC 無しなら None。"""
    b5 = (a.get("radio_stat") or {}).get("band_5") or {}
    if not b5 or b5.get("disabled") or not b5.get("channel") or not b5.get("mac"):
        return None
    try:
        ch = int(b5["channel"])
    except (TypeError, ValueError):
        return None
    if ch < 32:
        return None
    bw = b5.get("bandwidth")
    return {"channel": ch, "bandwidth": int(bw) if bw in (20, 40, 80, 160) else 20, "mac": norm_mac(b5["mac"])}


def pick_listeners(aps: Iterable[dict[str, Any]], target_mac: str, scan_models: set[str],
                   max_n: int = MAX_LISTENERS) -> list[dict[str, Any]]:
    """聞き手を選ぶ: 対象以外の、接続中でスキャン無線のある機種の AP。同じフロアで近い順、次に MAC の順。"""
    aps = list(aps or [])
    target = next((a for a in aps if norm_mac(a.get("mac")) == target_mac), {})
    tmap, tx, ty = target.get("map_id"), _num(target.get("x")), _num(target.get("y"))
    cands = []
    for a in aps:
        mac = norm_mac(a.get("mac"))
        if not mac or mac == target_mac or a.get("status") != "connected":
            continue
        if str(a.get("model") or "") not in scan_models:
            continue
        same = bool(tmap) and a.get("map_id") == tmap
        ax, ay = _num(a.get("x")), _num(a.get("y"))
        dist = math.hypot(ax - tx, ay - ty) if same and None not in (ax, ay, tx, ty) else math.inf
        cands.append(((0 if same else 1, dist, mac), a))
    cands.sort(key=lambda kv: kv[0])
    return [a for _k, a in cands[:max_n]]


def plan_channels(listeners: list[dict[str, Any]], channel: int) -> tuple[dict[str, int], Optional[str]]:
    """聞き手ごとのチャネルを決める。(mac → チャネル, 対照の聞き手の MAC) を返す。

    聞き手が 2 台以上なら、最も遠い 1 台を「対照」にし、最も近い聞き手の 5GHz のチャネル（対象と違う場合）に
    合わせる。対照が他のビーコンを拾うことで「聞き手は受信できていた」ことを確かめる
    （対象のチャネルに他の AP が 1 台もいないと、対象が止まっていても何も入らず、聞き手の故障と区別できない）。
    """
    plan = {norm_mac(a.get("mac")): channel for a in listeners}
    control = None
    if len(listeners) >= 2:
        near = target_radio(listeners[0])
        if near and near["channel"] != channel:
            control = norm_mac(listeners[-1].get("mac"))
            plan[control] = near["channel"]
    return plan, control


def beacon_body(plan: dict[str, int], channel: int, bandwidth: int,
                num_packets: int = BEACON_NUM_PACKETS) -> dict[str, Any]:
    """scan の起動本文。チャネル・帯域は AP ごとに明示する（トップレベルにも入れる）。"""
    width = str(bandwidth)
    return {
        "type": "scan", "band": "5", "channel": int(channel), "bandwidth": int(bandwidth),
        "num_packets": int(num_packets), "duration": 60, "format": "pcap",
        "aps": {mac: {"band": "5", "channel": str(ch), "width": width if ch == channel else "20",
                      "tcpdump_expression": BEACON_FILTER}
                for mac, ch in sorted(plan.items())},
    }


def count_beacons(packets: Iterable[Packet], target_radio_mac: str) -> tuple[int, int]:
    """(対象の BSSID のビーコン数, それ以外のビーコン数)。Mist の BSSID は無線 MAC の最後の 1 桁だけが違う。"""
    pfx = (target_radio_mac or "")[:11]
    mine = other = 0
    for p in packets:
        if p.fc_type != 0 or p.fc_subtype != 8 or not p.addr2:
            continue
        if pfx and p.addr2[:11] == pfx:
            mine += 1
        else:
            other += 1
    return mine, other


def applied_listeners(entry: Optional[dict[str, Any]], plan: dict[str, int]) -> set[str]:
    """一覧（または応答）の pcap_aps で、計画どおりのチャネルになった聞き手。"""
    pa = (entry or {}).get("pcap_aps")
    if not isinstance(pa, dict):
        return set()
    out = set()
    for k, v in pa.items():
        m = norm_mac(str(k))
        if m not in plan or not isinstance(v, dict):
            continue
        try:
            if int(v.get("channel")) == plan[m]:
                out.add(m)
        except (TypeError, ValueError):
            continue
    return out


def judge(target_beacons: Optional[int], other_beacons: Optional[int], on_target: set[str],
          accepted: set[str], applied: set[str], received_nothing: bool) -> tuple[str, Optional[str]]:
    """結果と理由のコードを返す。

    target_beacons が None はファイルを読めなかった（受信が 0 件で一覧にファイルが出ないときは received_nothing）。
    """
    if target_beacons:
        return HEARD, None
    if target_beacons is None and not received_nothing:
        return UNVERIFIABLE, R_CAPTURE_FAILED
    ok = on_target & accepted
    if not ok:
        return UNVERIFIABLE, R_LISTENERS_REJECTED
    if not (ok & applied):
        return UNVERIFIABLE, R_CHANNEL_NOT_APPLIED
    if other_beacons:
        return NOT_HEARD, None
    return UNVERIFIABLE, R_NOTHING_RECEIVED


# ---------------------------------------------------------------------------
# 実行
# ---------------------------------------------------------------------------


class BeaconCapture(CaptureRunner):
    """scan の本文で 1 回だけキャプチャする（起動・停止・停止の確認・後始末は CaptureRunner と同じ）。"""

    def __init__(self, api: MistCaptureApi, run_id: str, site_id: str, group: Group, body: dict[str, Any],
                 **kw: Any):
        super().__init__(api, run_id, site_id, [group], BEACON_CHECK_SECONDS,
                         num_packets=int(body.get("num_packets") or 0), **kw)
        self._body = body

    def body_for(self, group: Group) -> dict[str, Any]:
        return self._body


def result_unverifiable(reason: str, **extra: Any) -> dict[str, Any]:
    return {"result": UNVERIFIABLE, "reason": reason, "target_beacons": None, "other_beacons": None,
            "listeners": [], "control": None, "run_id": None, **extra}


def check_target(
    api: MistCaptureApi,
    site_id: str,
    target_mac: str,
    aps: list[dict[str, Any]],
    scan_models: Optional[set[str]],
    *,
    loop_id: Optional[str] = None,
    credential_id: Optional[int] = None,
    token_source: Optional[str] = None,
    pcap_dir: Optional[str] = None,
    set_child: Optional[Callable[[Optional[CaptureRunner]], None]] = None,
    on_created: Optional[Callable[[str], None]] = None,
    runner_kwargs: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """1 台の AP のビーコン確認。結果の辞書を返す（BeaconAbort は他の人のキャプチャ中・権限不足）。

    aps は直前の AP 統計（対象のチャネル・帯域・無線 MAC と、聞き手の候補に使う）。
    """
    target = next((a for a in aps if norm_mac(a.get("mac")) == target_mac), None)
    radio = target_radio(target) if target else None
    if radio is None:
        return result_unverifiable(R_TARGET_NO_RADIO)
    base = {"channel": radio["channel"], "bandwidth": radio["bandwidth"]}
    if scan_models is None:
        return result_unverifiable(R_MODELS_UNAVAILABLE, **base)
    listeners = pick_listeners(aps, target_mac, scan_models)
    if not listeners:
        return result_unverifiable(R_NO_LISTENERS, **base)
    plan, control = plan_channels(listeners, radio["channel"])
    names = {norm_mac(a.get("mac")): a.get("name") or "" for a in listeners}
    on_target = {m for m, ch in plan.items() if ch == radio["channel"]}
    body = beacon_body(plan, radio["channel"], radio["bandwidth"])
    group = Group(index=0, ap_macs=sorted(plan), radios=[])
    out: dict[str, Any] = {
        **base,
        "listeners": [{"ap_mac": m, "ap_name": names.get(m, "")} for m in sorted(on_target)],
        "control": ({"ap_mac": control, "ap_name": names.get(control, ""), "channel": plan[control]}
                    if control else None),
    }

    from models import PcapGroup, PcapRun
    rid = uuid.uuid4().hex
    db = store.session()
    try:
        db.add(PcapRun(
            id=rid, site_id=site_id, credential_id=credential_id,
            requested_ap_macs=store.dumps(sorted(plan)), seconds=BEACON_CHECK_SECONDS, status="queued",
            groups_total=1, groups_done=0, radios_json=store.dumps([]),
            criteria_json=store.dumps({"kind": "beacon_check", "channel": radio["channel"],
                                       "bandwidth": radio["bandwidth"], "filter": BEACON_FILTER}),
            created_at=store.now_utc(), token_source=token_source, loop_id=loop_id,
        ))
        db.add(PcapGroup(run_id=rid, group_index=0, ap_macs=store.dumps(group.ap_macs), status="pending"))
        db.commit()
    finally:
        db.close()
    out["run_id"] = rid
    if on_created is not None:
        on_created(rid)

    status, reason = "completed", None
    try:
        child = BeaconCapture(api, rid, site_id, group, body, pcap_dir=pcap_dir, **(runner_kwargs or {}))
        if set_child is not None:
            set_child(child)
        st: GroupState = child.states[0]
        store.update_run(rid, status="running", started_at=store.now_utc())
        try:
            child.capture_group(st)
        except Abort as e:
            msg = str(e)
            status, reason = "failed", msg
            if msg in (ABORT_BUSY, ABORT_FORBIDDEN):
                raise BeaconAbort(msg) from None
            logger.warning(f"radio-check: beacon check capture failed: {msg}")
            out.update(result="unverifiable", reason=R_CAPTURE_FAILED, target_beacons=None, other_beacons=None)
            store.update_group(rid, 0, status="not_measured", error=msg)
            return out
        if st.truncated or child.cancel_event.is_set():
            status, reason = "cancelled", "cancelled by user"
            store.update_group(rid, 0, status="skipped", error=reason)
            out.update(result=UNVERIFIABLE, reason=R_CAPTURE_FAILED, target_beacons=None, other_beacons=None,
                       cancelled=True)
            return out
        if not st.capture_id:
            status, reason = "failed", "no capture id returned"
            store.update_group(rid, 0, status="not_measured", error=reason)
            out.update(result=UNVERIFIABLE, reason=R_CAPTURE_FAILED, target_beacons=None, other_beacons=None)
            return out
        out.update(_evaluate(child, st, rid, site_id, radio, plan, on_target, pcap_dir))
        return out
    except BaseException as e:
        if not isinstance(e, BeaconAbort):
            status, reason = "failed", f"unexpected error: {type(e).__name__}"
        raise
    finally:
        if set_child is not None:
            set_child(None)
        store.update_run(rid, status=status, abort_reason=reason, finished_at=store.now_utc(), groups_done=1)


def _evaluate(child: BeaconCapture, st: GroupState, rid: str, site_id: str, radio: dict[str, Any],
              plan: dict[str, int], on_target: set[str], pcap_dir: Optional[str]) -> dict[str, Any]:
    """一覧で pcap_url を待ち、ダウンロードしてビーコンを数え、判定する。"""
    store.update_group(rid, 0, status="fetching", capture_id=st.capture_id)
    url, entry, seen = child.wait_listed(st.capture_id)
    listed = entry or seen or {}
    listed_aps = {norm_mac(str(m)) for m in (listed.get("aps") or [])}
    accepted = (listed_aps & set(plan)) if st.invalid_count else set(plan)
    applied = applied_listeners(listed, plan)
    mine: Optional[int] = None
    other: Optional[int] = None
    first_beacon: Optional[Packet] = None
    received_nothing = False
    error = None
    if url:
        path = store.capture_path(site_id, rid, st.capture_id or "", pcap_dir or store.PCAP_DIR)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            size = child.download_with_retry(url, path, st.capture_id)
            pstats = ParseStats()
            pkts = list(parse_file(path, pstats))
            mine, other = count_beacons(pkts, radio["mac"])
            first_beacon = first_target_beacon(pkts, radio["mac"])
            if pstats.errors:
                raise RuntimeError(f"pcapng parse error: {pstats.errors[0]}")
            store.update_group(rid, 0, status="done", num_packets=pstats.packets,
                               file_name=os.path.basename(path), file_bytes=size,
                               accepted_ap_macs=store.dumps(sorted(accepted)))
        except Exception as e:  # noqa: BLE001 - 失敗は確認不可として記録する
            mine = other = None
            first_beacon = None
            error = str(e) if isinstance(e, (RuntimeError, ValueError)) else type(e).__name__
    elif seen is not None and _is_zero(seen.get("num_packets")):
        # 何も受信しなかった（Mist は 0 件のキャプチャのファイルを出さない）
        received_nothing = True
        mine, other = 0, 0
        store.update_group(rid, 0, status="done", num_packets=0, accepted_ap_macs=store.dumps(sorted(accepted)))
    else:
        error = "pcap_url did not appear in time"
    if error:
        logger.warning(f"radio-check: beacon check not measured: {error}")
        store.update_group(rid, 0, status="not_measured", error=error)
    result, reason = judge(mine, other, on_target, accepted, applied, received_nothing)
    out = {"result": result, "reason": reason, "target_beacons": mine, "other_beacons": other}
    if first_beacon is not None:
        # 証拠（52番）用。呼び出し側（loop.py）が取り出す。DB の JSON には入れない
        out["evidence_packet"] = first_beacon
    return out
