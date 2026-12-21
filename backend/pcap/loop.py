"""再起動ループ検証（Radio Stuck Check）。

5GHz の無線が止まる故障（AP はオンラインだが 5GHz のキャプチャが 0 件。再起動で直るが再発する）を、
対象サイトの AP の再起動を繰り返して再現させる。

1 周:
1. AP 統計（キャプチャ用トークン）で AP を確かめ、他の人のキャプチャが動いていないことを確かめる
2. 全台に restart を送る（全台同時）
3. 起動待ち（20 秒ごと）: 全台が connected・uptime が再起動後の値・5GHz の無線にチャネルが付く まで
   - 再起動した証拠（切断を観測した・uptime が送信からの経過より小さい・last_seen の途切れ）を AP ごとに集め、
     送信から 6 分たっても証拠が 1 つも無く、切断も一度も観測していない（接続中のまま）AP にだけ
     restart を 1 回だけ再送する（根拠を周回に残す）。POST の結果が不明（通信エラー）でもすぐには再送しない
   - 15 分で揃わなければ停止（起動しない AP）
4. 120 秒待つ（DFS の待ち時間の見込み）
5. キャプチャ（既存のグループ分け、num_packets=10、最大 10 秒。全 AP が 10 件で自然終了したら次へ）
6. 0 件の AP は、その AP だけで 30 秒（num_packets=10）再キャプチャ
7. それでも 0 件なら、ビーコン確認（pcap/beacon.py。他の AP のスキャン無線を対象のチャネルに合わせ、
   対象のビーコンが聞こえるかを見る）
   - 聞こえた → 「静か（電波は出ている）」として記録し、続ける
   - 聞き手がいて、他のビーコンは入ったのに対象は聞こえない → 停止（検出）
   - 聞き手がいない・確認できない → 「確認不可」として記録し、続ける（止めない）
8. 検出が無ければ、pcapng を消して次の周回へ

通信エラー（49番）: 接続・DNS・タイムアウト・5xx・429 は一時的とみなし、GET とダウンロードは間隔を空けて
やり直す（ダウンロードは pcap_url を取り直す）。POST（キャプチャ起動・再起動）は結果が不明なまま再送しない。
それでも結果を取れなかった周回は、キャプチャを 1 回だけ打ち直し、それでも取れなければ「未計測（通信エラー）」
として記録して次の周回へ進む（検出とは判断しない）。未計測が連続して上限（既定 3）に達したら停止する。

停止: 検出、起動しない AP、restart の失敗（403 など）、キャプチャの失敗、通信エラーの連続、上限時間・最大周回数、
強制停止、アプリの再起動（起動時に interrupted にする。自動で再開しない）。
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import timedelta
from dataclasses import dataclass
from typing import Any, Callable, Optional

from . import beacon, evidence as pev, store
from .grouping import Group, make_groups
from .mist_api import DEVICE_ID_RE, MistCaptureApi, is_running, is_transient_code, redact_secret_urls
from .radios import ROLE_TARGET, Radio, norm_mac, radios_from_ap_stats
from .runner import ABORT_BUSY, ABORT_FORBIDDEN, CaptureRunner

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 定数（B-03〜B-06 と早期終了の決定事項）
# ---------------------------------------------------------------------------

BOOT_POLL_SECONDS = 20
#: 再起動の送信からこの秒数たっても再起動した証拠が無い AP にだけ、再起動を 1 回再送する
RESEND_AFTER_SECONDS = 360
#: last_seen の連続した値の差がこの秒数を超えたら、統計が途切れていた（AP が落ちていた）とみなす
#: （Mist の統計は約 60 秒ごと。接続中の AP は再起動しなくても last_seen が進むので、進んだだけでは証拠にならない）
LAST_SEEN_GAP_SECONDS = 150
#: 結果を取れなかった周回のキャプチャを打ち直す前の待ち
REDO_DELAY_SECONDS = 10
#: 未計測（通信エラー）の周回が連続したら止める回数
MAX_UNMEASURED_DEFAULT = 3
MAX_UNMEASURED_MIN = 1
MAX_UNMEASURED_MAX = 10
BOOT_TIMEOUT_SECONDS = 900
SETTLE_SECONDS = 120
LOOP_NUM_PACKETS = 10
CAPTURE_MAX_SECONDS = 10
RECAPTURE_SECONDS = 30
EARLY_END_POLL_SECONDS = 2
#: uptime が「再起動からの経過秒 + この秒数」未満なら再起動済みとみなす（統計の遅れの分）
UPTIME_SLACK_SECONDS = 60

HOURS_DEFAULT = 24
HOURS_MIN = 1
HOURS_MAX = 24 * 7

PHASE_RESTARTING = "restarting"
PHASE_BOOTING = "booting"
PHASE_SETTLING = "settling"
PHASE_CAPTURING = "capturing"
PHASE_RECAPTURING = "recapturing"
PHASE_BEACON_CHECK = "beacon_check"
#: この段階で強制停止したら「再起動は進行中のまま停止した」と表示する
PHASES_REBOOT_IN_PROGRESS = frozenset({PHASE_RESTARTING, PHASE_BOOTING})

CYCLE_UNMEASURED = "unmeasured"  # 周回の状態: 通信エラーで結果を取れなかった（ループは続ける）
STATUS_COMPLETED = "completed"  # 上限に到達（検出なし）
STATUS_DETECTED = "detected"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
STATUS_INTERRUPTED = "interrupted"
ACTIVE_STATUSES = ("queued", "running")

STOP_DETECTED = "detected"
STOP_BOOT_TIMEOUT = "boot_timeout"
STOP_RESTART_FORBIDDEN = "restart_forbidden"
STOP_RESTART_FAILED = "restart_failed"
STOP_CAPTURE_BUSY = "capture_busy"
STOP_CAPTURE_FORBIDDEN = "capture_forbidden"
STOP_CAPTURE_FAILED = "capture_failed"
STOP_STATS_FAILED = "stats_failed"
STOP_COMM_ERRORS = "comm_errors"
STOP_NO_APS = "no_aps"
STOP_APS_NOT_READY = "aps_not_ready"
STOP_TIME_LIMIT = "time_limit"
STOP_MAX_CYCLES = "max_cycles"
STOP_CANCELLED = "cancelled"
STOP_INTERRUPTED = "interrupted"
STOP_UNEXPECTED = "unexpected"
STOP_CODES = frozenset({
    STOP_DETECTED, STOP_BOOT_TIMEOUT, STOP_RESTART_FORBIDDEN, STOP_RESTART_FAILED, STOP_CAPTURE_BUSY,
    STOP_CAPTURE_FORBIDDEN, STOP_CAPTURE_FAILED, STOP_STATS_FAILED, STOP_COMM_ERRORS, STOP_NO_APS,
    STOP_APS_NOT_READY,
    STOP_TIME_LIMIT,
    STOP_MAX_CYCLES, STOP_CANCELLED, STOP_INTERRUPTED, STOP_UNEXPECTED,
})


class Stop(Exception):
    def __init__(self, status: str, code: str, detail: Optional[dict[str, Any]] = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = detail or {}


# ---------------------------------------------------------------------------
# 起動の判定（§0-2: status / uptime / radio_stat.band_5.channel）
# ---------------------------------------------------------------------------


def ap_boot_state(a: dict[str, Any], elapsed: float, pre_uptime: Optional[float]) -> dict[str, bool]:
    """1 台の AP 統計から、接続済み・再起動済み・5GHz にチャネルが付いた かを返す。

    - 接続済み: status == "connected"
    - 再起動済み: uptime < 再起動からの経過秒 + 余裕、かつ 再起動前の uptime より小さい
    - 5GHz: radio_stat.band_5 が無効でなく channel が付いている
    """
    connected = a.get("status") == "connected"
    try:
        up = float(a.get("uptime"))
    except (TypeError, ValueError):
        up = None
    rebooted = (up is not None and up < elapsed + UPTIME_SLACK_SECONDS
                and (pre_uptime is None or up < pre_uptime))
    b5 = (a.get("radio_stat") or {}).get("band_5") or {}
    channel = bool(b5) and not b5.get("disabled") and bool(b5.get("channel"))
    return {"connected": connected, "rebooted": rebooted, "channel": channel}


def _not_ready(aps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """再起動の前に揃っていない AP（接続していない・5GHz のチャネルが無い・id が UUID でない）。"""
    out = []
    for a in aps:
        st = ap_boot_state(a, 0.0, None)
        if not DEVICE_ID_RE.match(str(a.get("id") or "")):
            reason = "invalid_id"  # 再起動の URL に入れられない（一部だけ再起動して止まらないよう、先に止める）
        elif not st["connected"]:
            reason = "not_connected"
        elif not st["channel"]:
            reason = "no_channel"
        else:
            continue
        out.append({"ap_mac": norm_mac(a.get("mac")), "ap_name": a.get("name") or "", "reason": reason})
    return out


def _uptime(a: dict[str, Any]) -> Optional[float]:
    try:
        return float(a.get("uptime"))
    except (TypeError, ValueError):
        return None


@dataclass
class RebootEvidence:
    """1 台の AP について、再起動の送信後に集めた「再起動した」証拠（周回の間は累積する）。

    - disconnect: 送信後に「切断」状態を一度でも観測した
    - uptime: uptime が「送信からの経過秒」より小さく、再起動前の uptime より小さい
    - last_seen_gap: last_seen の連続した値が LAST_SEEN_GAP_SECONDS 以上離れた（統計が途切れた）
    last_seen は接続中なら再起動しなくても約 60 秒ごとに進むため、「更新された」だけでは証拠にしない。
    """
    pre_uptime: Optional[float] = None
    last_seen: Optional[float] = None
    disconnect: bool = False
    uptime: bool = False
    last_seen_gap: bool = False

    def observe(self, a: dict[str, Any], elapsed: float) -> None:
        if not a:
            return
        if a.get("status") not in (None, "connected"):
            self.disconnect = True  # status が無い統計は切断とみなさない（再送を不当に止めない）
        up = _uptime(a)
        if up is not None and up < elapsed and (self.pre_uptime is None or up < self.pre_uptime):
            self.uptime = True
        try:
            ls = float(a.get("last_seen"))
        except (TypeError, ValueError):
            ls = None
        if ls is not None:
            if self.last_seen is not None and ls - self.last_seen >= LAST_SEEN_GAP_SECONDS:
                self.last_seen_gap = True
            if self.last_seen is None or ls > self.last_seen:
                self.last_seen = ls

    @property
    def any(self) -> bool:
        return self.disconnect or self.uptime or self.last_seen_gap

    def as_dict(self) -> dict[str, bool]:
        return {"disconnect": self.disconnect, "uptime": self.uptime, "last_seen_gap": self.last_seen_gap}


# ---------------------------------------------------------------------------
# 実行
# ---------------------------------------------------------------------------


def update_loop(loop_id: str, **fields: Any) -> None:
    from models import PcapLoop
    db = store.session()
    try:
        row = db.query(PcapLoop).filter(PcapLoop.id == loop_id).first()
        if row is None:
            return
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()
    finally:
        db.close()


def update_cycle(cycle_id: int, **fields: Any) -> None:
    from models import PcapLoopCycle
    db = store.session()
    try:
        row = db.query(PcapLoopCycle).filter(PcapLoopCycle.id == cycle_id).first()
        if row is None:
            return
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()
    finally:
        db.close()


class LoopRunner:
    def __init__(
        self,
        api: MistCaptureApi,
        loop_id: str,
        site_id: str,
        max_hours: int,
        max_cycles: Optional[int] = None,
        credential_id: Optional[int] = None,
        token_source: Optional[str] = None,
        pcap_dir: Optional[str] = None,
        wait: Optional[Callable[[float], bool]] = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        url_wait_seconds: Optional[float] = None,
        url_poll_seconds: Optional[float] = None,
        max_unmeasured: int = MAX_UNMEASURED_DEFAULT,
        download_retry_delays: Optional[tuple[float, ...]] = None,
    ):
        self.api = api
        self.loop_id = loop_id
        self.site_id = site_id
        self.max_hours = max_hours
        self.max_cycles = max_cycles
        self.credential_id = credential_id
        self.token_source = token_source
        self.pcap_dir = pcap_dir or store.PCAP_DIR
        self.cancel_event = threading.Event()
        self._wait = wait
        self.sleep = sleep
        self.clock = clock
        self.url_wait_seconds = url_wait_seconds
        self.url_poll_seconds = url_poll_seconds
        self.max_unmeasured = max(MAX_UNMEASURED_MIN, int(max_unmeasured or MAX_UNMEASURED_DEFAULT))
        self.download_retry_delays = download_retry_delays
        self._retry_lock = threading.Lock()
        self._cycle_id: Optional[int] = None
        self._cycle_retries = 0
        self.unmeasured_streak = 0
        self._child_lock = threading.Lock()
        self._child: Optional[CaptureRunner] = None
        self.phase: Optional[str] = None
        self.cycles_done = 0
        #: スキャン無線のある機種（GET /const/device_models。取れるまで周回ごとに取り直す）
        self._scan_models: Optional[set[str]] = None
        # GET のやり直しの待ちを強制停止に反応させ、やり直しの回数を周回に記録する
        try:
            api.retry_wait = self.wait
            api.retry_hook = self._note_retry
        except AttributeError:
            pass

    # ------------------------------------------------------------------
    def _note_retry(self, what: str, attempt: int, reason: str) -> None:
        """通信エラーのやり直し 1 回を、実行中の周回に数える（ダウンロードの別スレッドからも呼ばれる）。"""
        with self._retry_lock:
            self._cycle_retries += 1
            n, cid = self._cycle_retries, self._cycle_id
        if cid is not None:
            try:
                update_cycle(cid, retries=n)
            except Exception:  # noqa: BLE001 - 記録の失敗で本処理を止めない
                logger.exception("radio-check: could not record retry count")

    def _runner_kwargs(self) -> dict[str, Any]:
        kw: dict[str, Any] = {"on_retry": self._note_retry}
        if self.url_wait_seconds is not None:
            kw["url_wait_seconds"] = self.url_wait_seconds
        if self.url_poll_seconds is not None:
            kw["url_poll_seconds"] = self.url_poll_seconds
        if self.download_retry_delays is not None:
            kw["download_retry_delays"] = self.download_retry_delays
        return kw

    def wait(self, seconds: float) -> bool:
        """待つ。強制停止されたら True。"""
        return (self._wait or self.cancel_event.wait)(seconds)

    def cancel(self) -> None:
        self.cancel_event.set()
        with self._child_lock:
            child = self._child
        if child is not None:
            child.cancel()

    def _set_phase(self, phase: Optional[str]) -> None:
        self.phase = phase
        update_loop(self.loop_id, phase=phase, phase_started_at=store.now_utc() if phase else None)

    def _check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise Stop(STATUS_CANCELLED, STOP_CANCELLED, {"phase": self.phase})

    # ------------------------------------------------------------------
    def _stats(self) -> list[dict[str, Any]]:
        r = self.api.ap_stats_capture_token(self.site_id)
        if r.code == 200 and isinstance(r.body, list):
            return r.body
        if r.code in (401, 403):
            raise Stop(STATUS_FAILED, STOP_STATS_FAILED, {"http": r.code})
        raise _TransientStats(r.code)

    def _precheck_capture(self) -> None:
        """再起動の前に、キャプチャを起動できる状態か確かめる（他の人のキャプチャ中なら再起動しない）。"""
        s = self.api.capture_status(self.site_id)
        if s.code == 403:
            raise Stop(STATUS_FAILED, STOP_CAPTURE_FORBIDDEN, {"http": 403})
        if s.code != 200:
            raise Stop(STATUS_FAILED, STOP_CAPTURE_FAILED, {"http": s.code, "step": "precheck"})
        if is_running(s.body):
            raise Stop(STATUS_FAILED, STOP_CAPTURE_BUSY, {"step": "precheck"})

    def _restart_all(self, aps: list[dict[str, Any]]) -> set[str]:
        """全台に restart を送る。POST の結果が不明（通信エラー・5xx・429）の AP の MAC を返す。

        結果が不明でもすぐには再送せず、起動待ちの証拠で確かめる。403 など確定した失敗は止める。
        """
        unknown: set[str] = set()
        for i, a in enumerate(aps):
            self._check_cancel()
            r = self.api.restart_device(self.site_id, str(a["id"]))
            if r.code == 403:
                raise Stop(STATUS_FAILED, STOP_RESTART_FORBIDDEN, {"http": 403, "sent": i})
            if is_transient_code(r.code):
                logger.warning(f"radio-check: restart POST result unknown (HTTP {r.code}); will verify by AP stats")
                unknown.add(norm_mac(a.get("mac")))
                continue
            if r.code != 200:
                raise Stop(STATUS_FAILED, STOP_RESTART_FAILED,
                           {"http": r.code, "sent": i, "ap_mac": norm_mac(a.get("mac")),
                            "ap_name": a.get("name") or ""})
        return unknown

    def _wait_boot(self, aps: list[dict[str, Any]], pre_uptime: dict[str, Optional[float]],
                   t_restart: float, cycle_id: int, post_unknown: Optional[set[str]] = None
                   ) -> list[dict[str, Any]]:
        """全台の起動を待つ。揃ったときの AP 統計を返す。

        再送は、送信から RESEND_AFTER_SECONDS 以上たち、再起動の証拠（切断の観測・uptime・last_seen の途切れ）が
        1 つも無く、接続中の AP にだけ 1 回行う。根拠（どの証拠が無かったか）は周回に残す。
        """
        post_unknown = post_unknown or set()
        macs = [norm_mac(a.get("mac")) for a in aps]
        ids = {norm_mac(a.get("mac")): str(a["id"]) for a in aps}
        names = {norm_mac(a.get("mac")): a.get("name") or "" for a in aps}
        evidence = {}
        for a in aps:
            m = norm_mac(a.get("mac"))
            try:
                ls = float(a.get("last_seen"))
            except (TypeError, ValueError):
                ls = None
            evidence[m] = RebootEvidence(pre_uptime=pre_uptime.get(m), last_seen=ls)
        resent: list[str] = []
        resent_detail: list[dict[str, Any]] = []
        last: dict[str, dict[str, Any]] = {}
        while True:
            if self.wait(BOOT_POLL_SECONDS):
                self._check_cancel()
            elapsed = self.clock() - t_restart
            try:
                body = self._stats()
                last = {norm_mac(a.get("mac")): a for a in body}
                for m in macs:
                    evidence[m].observe(last.get(m) or {}, elapsed)
            except _TransientStats as e:
                logger.warning(f"radio-check: AP stats failed during boot wait (HTTP {e.code}); retrying")
            states = {m: ap_boot_state(last.get(m) or {}, elapsed, pre_uptime.get(m)) for m in macs}
            if last and all(all(s.values()) for s in states.values()):
                return [last[m] for m in macs]
            if elapsed >= RESEND_AFTER_SECONDS:
                for m in macs:
                    ev = evidence[m]
                    # 証拠が無く、接続中のまま一度も切断を観測していない AP = 再起動の命令が効いていない疑い
                    if m in resent or ev.any or not states[m]["connected"]:
                        continue
                    self._check_cancel()
                    r = self.api.restart_device(self.site_id, ids[m])
                    resent.append(m)
                    resent_detail.append({"ap_mac": m, "at_seconds": int(elapsed), "evidence": ev.as_dict(),
                                          "post_unknown": m in post_unknown, "http": r.code})
                    if r.code != 200:
                        logger.warning(f"radio-check: restart resend failed (HTTP {r.code}); not resending again")
                    update_cycle(cycle_id, resent_ap_macs=store.dumps(resent),
                                 resent_detail=store.dumps(resent_detail))
            if elapsed >= BOOT_TIMEOUT_SECONDS:
                bad = []
                for m in macs:
                    s = states[m]
                    if all(s.values()):
                        continue
                    reason = ("not_connected" if not s["connected"] else
                              "not_rebooted" if not s["rebooted"] else "no_channel")
                    bad.append({"ap_mac": m, "ap_name": names[m], "reason": reason, "resent": m in resent})
                raise Stop(STATUS_FAILED, STOP_BOOT_TIMEOUT, {"aps": bad})

    # ------------------------------------------------------------------
    def _new_child_run(self, radios: list[Radio], groups: list[Group], seconds: int) -> str:
        from models import PcapGroup, PcapRun
        from .analysis import CRITERIA
        rid = uuid.uuid4().hex
        db = store.session()
        try:
            db.add(PcapRun(
                id=rid, site_id=self.site_id, credential_id=self.credential_id,
                requested_ap_macs=store.dumps(sorted({r.ap_mac for r in radios})),
                seconds=seconds, status="queued", groups_total=len(groups), groups_done=0,
                radios_json=store.dumps([x.to_dict() for x in radios]), criteria_json=store.dumps(CRITERIA),
                created_at=store.now_utc(), token_source=self.token_source, loop_id=self.loop_id,
            ))
            for g in groups:
                db.add(PcapGroup(run_id=rid, group_index=g.index, ap_macs=store.dumps(g.ap_macs), status="pending"))
            db.commit()
        finally:
            db.close()
        return rid

    def _capture(self, radios: list[Radio], seconds: int,
                 on_created: Optional[Callable[[str], None]] = None,
                 ) -> tuple[str, dict[str, Optional[int]], CaptureRunner]:
        """キャプチャを 1 回（グループごと）行い、AP ごとの 5GHz の件数を返す（未計測は None）。

        on_created は run を作った直後に呼ぶ（途中で止まっても、取れた pcapng を周回にひも付けて残すため）。
        """
        groups = make_groups(radios)
        rid = self._new_child_run(radios, groups, seconds)
        if on_created is not None:
            on_created(rid)
        kw = self._runner_kwargs()
        child = CaptureRunner(self.api, rid, self.site_id, groups, seconds, pcap_dir=self.pcap_dir,
                              sleep=self.sleep, num_packets=LOOP_NUM_PACKETS,
                              early_end_poll_seconds=EARLY_END_POLL_SECONDS, wait=self._child_wait,
                              clock=self.clock, empty_is_zero=True, **kw)
        with self._child_lock:
            self._child = child
        try:
            if self.cancel_event.is_set():
                child.cancel()
            rows = child.run()
        finally:
            with self._child_lock:
                self._child = None
        run = _run_row(rid)
        status, reason = run.get("status"), run.get("abort_reason")
        if status == "cancelled" or self.cancel_event.is_set():
            raise Stop(STATUS_CANCELLED, STOP_CANCELLED, {"phase": self.phase})
        if status == "failed":
            if reason == ABORT_BUSY:
                raise Stop(STATUS_FAILED, STOP_CAPTURE_BUSY, {"run_id": rid})
            if reason == ABORT_FORBIDDEN:
                raise Stop(STATUS_FAILED, STOP_CAPTURE_FORBIDDEN, {"http": 403, "run_id": rid})
            if child.abort_transient:
                raise _CommFailure(rid, reason)
            raise Stop(STATUS_FAILED, STOP_CAPTURE_FAILED, {"run_id": rid, "reason": reason})
        unmeasured = [st for st in child.states if st.counts is None]
        if unmeasured and all(st.error_transient for st in unmeasured):
            # 取れなかった理由がすべて通信エラー（やり直しても取れなかった）。打ち直せば取れるかもしれない
            raise _CommFailure(rid, unmeasured[0].error)
        counts: dict[str, Optional[int]] = {}
        for r in rows:
            if r["role"] != ROLE_TARGET:
                continue
            m = r["ap_mac"]
            if r["verdict"] == "not_measured":
                counts[m] = None
            elif counts.get(m, 0) is not None:
                counts[m] = (counts.get(m) or 0) + int(r["total"] or 0)
        return rid, counts, child

    def _capture_with_redo(self, radios: list[Radio], seconds: int,
                           on_created: Optional[Callable[[str], None]] = None,
                           ) -> tuple[str, dict[str, Optional[int]], CaptureRunner]:
        """_capture。通信エラーで結果を取れなかったら、1 回だけ打ち直す。打ち直しでも取れなければ _Unmeasured。

        打ち直しの前に、前のキャプチャは停止を確かめ終わっている（runner の finally）。POST を盲目的に再送しない。
        """
        try:
            return self._capture(radios, seconds, on_created=on_created)
        except _CommFailure as e:
            logger.warning(f"radio-check: capture result not obtained (network error: {redact_secret_urls(e.reason)}); redoing once")
        self._note_retry("capture redo", 1, "network error")
        if self._cycle_id is not None:
            update_cycle(self._cycle_id, capture_redone=1)
        if self.wait(REDO_DELAY_SECONDS):
            self._check_cancel()
        try:
            return self._capture(radios, seconds, on_created=on_created)
        except _CommFailure as e:
            logger.warning(f"radio-check: capture redo also failed (network error: {redact_secret_urls(e.reason)}); cycle unmeasured")
            raise _Unmeasured(e.reason) from None

    def _child_wait(self, seconds: float) -> bool:
        return self.wait(seconds)

    @staticmethod
    def _radio_count(child: CaptureRunner, m: str):
        """キャプチャの集計から、AP の 5GHz の無線（対象）の RadioCount を返す（未計測なら None）。"""
        for st in child.states:
            if st.counts is not None and f"{m}/band_5" in st.counts.counts:
                return st.counts.counts[f"{m}/band_5"]
        return None

    def _save_evidence(self, n: int, items: dict[str, dict[str, Any]]) -> None:
        """周回の証拠を保存する。記録の失敗で本処理（判定・停止）を止めない。"""
        try:
            pev.save(self.loop_id, n, [items[m] for m in sorted(items)])
        except Exception:  # noqa: BLE001
            logger.exception("radio-check: could not save evidence")

    def _supersede_latest_pass(self, keep_cycle_id: int) -> None:
        """前の「最新の合格周回」の pcapng を消す（次の合格周回で上書きする）。確認不可で残した周回は消さない。"""
        from models import PcapLoopCycle
        db = store.session()
        try:
            olds = [(c.id, c.files_kept, store.cycle_run_ids(c)) for c in db.query(PcapLoopCycle).filter(
                PcapLoopCycle.loop_id == self.loop_id, PcapLoopCycle.latest_pass_kept == 1,
                PcapLoopCycle.id != keep_cycle_id).all()]
        finally:
            db.close()
        for cid, kept, rids in olds:
            if not kept:
                for r in rids:
                    store.delete_run_files(r, self.pcap_dir)
            update_cycle(cid, latest_pass_kept=0)

    def _set_child(self, child: Optional[CaptureRunner]) -> None:
        with self._child_lock:
            self._child = child
        if child is not None and self.cancel_event.is_set():
            child.cancel()

    def _scanning_models(self) -> Optional[set[str]]:
        if self._scan_models is None:
            r = self.api.device_models()
            self._scan_models = beacon.scanning_models(r.body) if r.code == 200 else None
            if self._scan_models is None:
                logger.warning(f"radio-check: device models unavailable (HTTP {r.code})")
        return self._scan_models

    def _beacon_check(self, m: str, on_created: Callable[[str], None]) -> dict[str, Any]:
        """0 件が続いた AP のビーコン確認。直前の AP 統計で対象のチャネルと聞き手を決める。"""
        try:
            aps = self._stats()
        except _TransientStats as e:
            logger.warning(f"radio-check: AP stats failed before beacon check (HTTP {e.code})")
            return beacon.result_unverifiable(beacon.R_STATS_FAILED)
        kw: dict[str, Any] = {"sleep": self.sleep, "wait": self._child_wait, "clock": self.clock,
                              **self._runner_kwargs()}
        try:
            res = beacon.check_target(
                self.api, self.site_id, m, aps, self._scanning_models(), loop_id=self.loop_id,
                credential_id=self.credential_id, token_source=self.token_source, pcap_dir=self.pcap_dir,
                set_child=self._set_child, on_created=on_created, runner_kwargs=kw)
        except beacon.BeaconAbort as e:
            if e.reason == ABORT_BUSY:
                raise Stop(STATUS_FAILED, STOP_CAPTURE_BUSY, {"step": "beacon_check"})
            raise Stop(STATUS_FAILED, STOP_CAPTURE_FORBIDDEN, {"http": 403, "step": "beacon_check"})
        if res.get("cancelled") or self.cancel_event.is_set():
            raise Stop(STATUS_CANCELLED, STOP_CANCELLED, {"phase": self.phase})
        return res

    # ------------------------------------------------------------------
    def cycle(self, n: int) -> str:
        """1 周する。"passed" か、通信エラーで結果を取れなかった "unmeasured"（ループは続ける）を返す。"""
        from models import PcapLoopCycle
        db = store.session()
        try:
            row = PcapLoopCycle(loop_id=self.loop_id, cycle_no=n, status="running")
            db.add(row)
            db.commit()
            cycle_id = row.id
        finally:
            db.close()
        update_loop(self.loop_id, current_cycle=n)
        with self._retry_lock:
            self._cycle_id, self._cycle_retries = cycle_id, 0
        run_ids: list[str] = []
        evid: dict[str, dict[str, Any]] = {}  # AP ごとの証拠（52番）。周回の終わり・停止のときに保存する
        had_zero = False  # 本キャプチャで 0 件の AP があった（再キャプチャが未計測になっても、この証拠は残す）
        try:
            self._check_cancel()
            try:
                pre = self._stats()
            except _TransientStats as e:
                raise Stop(STATUS_FAILED, STOP_STATS_FAILED, {"http": e.code})
            aps = [a for a in pre if a.get("id") and norm_mac(a.get("mac"))]
            aps.sort(key=lambda a: norm_mac(a.get("mac")))
            if not aps:
                raise Stop(STATUS_FAILED, STOP_NO_APS, {})
            update_loop(self.loop_id, ap_count=len(aps))
            # 再起動の前に全台が揃っているか確かめる。オフラインや 5GHz が無効の AP があると、起動待ちは
            # 必ず時間切れになる（全台を再起動するだけで 1 周も進まない）ので、再起動せずに止める
            # DFS のチャネル変更などで一瞬チャネルが空になることがあるので、揃わなければ 1 回だけ取り直す
            not_ready = _not_ready(aps)
            if not_ready:
                if self.wait(BOOT_POLL_SECONDS):
                    self._check_cancel()
                try:
                    pre = self._stats()
                except _TransientStats as e:
                    raise Stop(STATUS_FAILED, STOP_STATS_FAILED, {"http": e.code})
                aps = [a for a in pre if a.get("id") and norm_mac(a.get("mac"))]
                aps.sort(key=lambda a: norm_mac(a.get("mac")))
                if not aps:
                    raise Stop(STATUS_FAILED, STOP_NO_APS, {})
                update_loop(self.loop_id, ap_count=len(aps))
                not_ready = _not_ready(aps)
            if not_ready:
                raise Stop(STATUS_FAILED, STOP_APS_NOT_READY, {"aps": not_ready})
            self._precheck_capture()
            pre_uptime = {norm_mac(a.get("mac")): _uptime(a) for a in aps}

            self._set_phase(PHASE_RESTARTING)
            t_restart = self.clock()
            update_cycle(cycle_id, restart_sent_at=store.now_utc())
            post_unknown = self._restart_all(aps)

            self._set_phase(PHASE_BOOTING)
            up = self._wait_boot(aps, pre_uptime, t_restart, cycle_id, post_unknown)
            update_cycle(cycle_id, all_up_at=store.now_utc())

            self._set_phase(PHASE_SETTLING)
            if self.wait(SETTLE_SECONDS):
                self._check_cancel()

            self._set_phase(PHASE_CAPTURING)
            update_cycle(cycle_id, capture_started_at=store.now_utc())
            macs = {norm_mac(a.get("mac")) for a in aps}
            radios = radios_from_ap_stats(up, macs)
            names = {r.ap_mac: r.ap_name for r in radios}
            channels = {r.ap_mac: r.channel for r in radios if r.role == ROLE_TARGET}
            def _main_created(r: str) -> None:
                run_ids.append(r)
                update_cycle(cycle_id, pcap_run_id=r)
            rid, counts, _child = self._capture_with_redo(radios, CAPTURE_MAX_SECONDS, on_created=_main_created)
            target_macs = sorted(channels)
            for m in target_macs:
                if counts.get(m):
                    evid[m] = pev.from_count(m, names.get(m, ""), pev.KIND_CAPTURE, self._radio_count(_child, m), rid)
            missing = [m for m in target_macs if counts.get(m, None) is None]
            result = {m: {"ap_name": names.get(m, ""), "channel": channels.get(m),
                          "count": counts.get(m), "recaptured": False, "recapture_count": None}
                      for m in target_macs}
            update_cycle(cycle_id, counts_json=store.dumps(result))
            if missing:
                raise Stop(STATUS_FAILED, STOP_CAPTURE_FAILED, {"run_id": rid, "ap_macs": missing})

            zero = [m for m in target_macs if counts.get(m) == 0]
            had_zero = bool(zero)
            recaps: list[dict[str, Any]] = []
            detected: list[dict[str, Any]] = []
            still_zero: list[str] = []
            if zero:
                self._set_phase(PHASE_RECAPTURING)
            for m in zero:
                self._check_cancel()
                ap_radios = [r for r in radios if r.ap_mac == m]
                def _re_created(r: str, m: str = m) -> None:
                    run_ids.append(r)
                    recaps.append({"ap_mac": m, "run_id": r, "count": None})
                    update_cycle(cycle_id, recaptures_json=store.dumps(recaps))
                rrid, rcounts, _c = self._capture_with_redo(ap_radios, RECAPTURE_SECONDS, on_created=_re_created)
                rc = rcounts.get(m)
                if rc:
                    evid[m] = pev.from_count(m, names.get(m, ""), pev.KIND_RECAPTURE, self._radio_count(_c, m), rrid)
                recaps[-1]["count"] = rc
                result[m]["recaptured"] = True
                result[m]["recapture_count"] = rc
                update_cycle(cycle_id, counts_json=store.dumps(result), recaptures_json=store.dumps(recaps))
                if rc is None:
                    raise Stop(STATUS_FAILED, STOP_CAPTURE_FAILED, {"run_id": rrid, "ap_macs": [m]})
                if rc == 0:
                    still_zero.append(m)
            if still_zero:
                self._set_phase(PHASE_BEACON_CHECK)
            unverifiable = False
            for m in still_zero:
                def _bc_created(r: str) -> None:
                    run_ids.append(r)
                try:
                    self._check_cancel()
                    res = self._beacon_check(m, _bc_created)
                except Stop as e:
                    if detected:
                        # 先に検出した AP がある。後の AP の確認が止まっても、検出を捨てない
                        update_loop(self.loop_id, detected_json=store.dumps(detected))
                        raise Stop(STATUS_DETECTED, STOP_DETECTED,
                                   {"aps": detected, "cycle": n, "interrupted_by": e.code}) from None
                    raise
                bpkt = res.pop("evidence_packet", None)
                if res["result"] == beacon.HEARD:
                    evid[m] = pev.from_beacon(m, names.get(m, ""), bpkt, res.get("run_id"), res.get("listeners") or [])
                result[m]["beacon"] = res
                update_cycle(cycle_id, counts_json=store.dumps(result))
                if res["result"] == beacon.NOT_HEARD:
                    detected.append({"ap_mac": m, "ap_name": names.get(m, ""), "channel": channels.get(m),
                                     "cycle": n, "at": store.now_utc().isoformat() + "Z",
                                     "listeners": len(res.get("listeners") or []),
                                     "other_beacons": res.get("other_beacons")})
                    update_loop(self.loop_id, detected_json=store.dumps(detected))
                elif res["result"] == beacon.UNVERIFIABLE:
                    unverifiable = True
            for m in target_macs:
                if m not in evid:  # 0 件のまま（検出・確認不可）: 「パケットなし」と記録する
                    evid[m] = pev.make_item(m, names.get(m, ""), pev.KIND_NONE)
            self._save_evidence(n, evid)
            update_cycle(cycle_id, capture_ended_at=store.now_utc())
            if detected:
                update_loop(self.loop_id, detected_json=store.dumps(detected))
                raise Stop(STATUS_DETECTED, STOP_DETECTED, {"aps": detected, "cycle": n})

            # 合格: 件数と証拠は記録した。pcapng は「最新の合格周回」の 1 組だけ残し、前の合格周回の分は消す
            # （52番）。確認不可の AP がある周回は、あとで確かめられるよう（上書きせず）残す
            update_cycle(cycle_id, status="passed", finished_at=store.now_utc(),
                         files_kept=1 if unverifiable and run_ids else 0,
                         latest_pass_kept=1 if run_ids else 0)
            try:
                if run_ids:  # 残すファイルが無い周回では、前の最新の合格周回を消さない
                    self._supersede_latest_pass(cycle_id)
            except Exception:  # noqa: BLE001 - 前の周回のファイルを消せなくても、この周回の合格は変えない
                logger.exception("radio-check: could not remove the previous passed cycle's files")
            self.cycles_done += 1
            update_loop(self.loop_id, cycles_done=self.cycles_done)
            return "passed"
        except _Unmeasured as e:
            # 通信エラーで結果を取れなかった。検出とは判断せず、記録して次の周回へ進む。
            # 取れたファイルは使えないので消す。ただし本キャプチャで 0 件の AP があった周回は、確かめ直せるよう残す
            if evid:
                self._save_evidence(n, evid)
            if not had_zero:
                for r in run_ids:
                    store.delete_run_files(r, self.pcap_dir)
            update_cycle(cycle_id, status=CYCLE_UNMEASURED, finished_at=store.now_utc(), error="comm_error",
                         capture_ended_at=store.now_utc(), files_kept=1 if had_zero and run_ids else 0)
            return CYCLE_UNMEASURED
        except Stop as e:
            if evid:
                self._save_evidence(n, evid)  # 止まるまでに分かった AP の証拠は残す
            cyc_status = {STATUS_DETECTED: "detected", STATUS_CANCELLED: "cancelled"}.get(e.status, "failed")
            update_cycle(cycle_id, status=cyc_status, finished_at=store.now_utc(), error=e.code,
                         files_kept=1 if run_ids else 0)
            raise
        except BaseException:
            if evid:
                self._save_evidence(n, evid)
            update_cycle(cycle_id, status="failed", finished_at=store.now_utc(), error=STOP_UNEXPECTED,
                         files_kept=1 if run_ids else 0)
            raise
        finally:
            # 周回の外（停止後の確認など）のやり直しが、終わった周回の記録に加算されないようにする
            with self._retry_lock:
                self._cycle_id = None

    # ------------------------------------------------------------------
    def run(self) -> None:
        now = store.now_utc()
        deadline = self.clock() + self.max_hours * 3600
        update_loop(self.loop_id, status="running", started_at=now,
                    deadline_at=now + timedelta(hours=self.max_hours))
        status, code, detail = STATUS_COMPLETED, None, {}
        try:
            n = 0
            while True:
                self._check_cancel()
                if self.max_cycles and self.cycles_done >= self.max_cycles:
                    code = STOP_MAX_CYCLES
                    break
                if self.clock() >= deadline:
                    code = STOP_TIME_LIMIT
                    break
                n += 1
                if self.cycle(n) == CYCLE_UNMEASURED:
                    self.unmeasured_streak += 1
                    if self.unmeasured_streak >= self.max_unmeasured:
                        raise Stop(STATUS_FAILED, STOP_COMM_ERRORS,
                                   {"consecutive": self.unmeasured_streak, "limit": self.max_unmeasured})
                else:
                    self.unmeasured_streak = 0
        except Stop as e:
            status, code, detail = e.status, e.code, e.detail
        except Exception:  # noqa: BLE001
            logger.exception("radio-check: loop failed")
            status, code, detail = STATUS_FAILED, STOP_UNEXPECTED, {"phase": self.phase}
        finally:
            detail = dict(detail or {})
            detail["own_capture_running"] = self._own_capture_running()
            update_loop(self.loop_id, status=status, stop_code=code, stop_detail=store.dumps(detail),
                        phase=None, finished_at=store.now_utc(), cycles_done=self.cycles_done)

    def _own_capture_running(self) -> Optional[bool]:
        """停止後に、自分の起動したキャプチャが動いていないかを確かめる（動いていれば止めるのは runner）。"""
        from models import PcapRun
        db = store.session()
        try:
            ids = [r.active_capture_id for r in db.query(PcapRun).filter(
                PcapRun.loop_id == self.loop_id, PcapRun.active_capture_id.isnot(None)).all()]
        finally:
            db.close()
        s = self.api.capture_status(self.site_id)
        if s.code != 200:
            return None
        if not is_running(s.body):
            return False
        return str(s.body.get("id") or "") in ids


class _CommFailure(Exception):
    """キャプチャの結果を、通信エラーのために取れなかった（打ち直しの対象）。"""

    def __init__(self, run_id: str, reason: Optional[str]):
        super().__init__(reason or "")
        self.run_id = run_id
        self.reason = reason or ""


class _Unmeasured(Exception):
    """打ち直しでも結果を取れなかった周回。ループは止めず、未計測として記録する。"""


class _TransientStats(Exception):
    def __init__(self, code: int):
        super().__init__(str(code))
        self.code = code


def _run_row(run_id: str) -> dict[str, Any]:
    from models import PcapRun
    db = store.session()
    try:
        r = db.query(PcapRun).filter(PcapRun.id == run_id).first()
        return {"status": r.status, "abort_reason": r.abort_reason} if r else {}
    finally:
        db.close()


def cleanup_interrupted_loops(exclude: Optional[set[str]] = None) -> int:
    """アプリ起動時: 実行中のまま残ったループを中断にする（自動で再開しない）。

    exclude: このプロセスで動いているループ（起動直後に開始されたもの）は触らない。
    """
    from models import PcapLoop, PcapLoopCycle
    db = store.session()
    try:
        rows = db.query(PcapLoop).filter(PcapLoop.status.in_(ACTIVE_STATUSES)).all()
        n = 0
        for r in rows:
            if exclude and r.id in exclude:
                continue
            detail = {"phase": r.phase}
            r.status = STATUS_INTERRUPTED
            r.stop_code = STOP_INTERRUPTED
            r.stop_detail = store.dumps(detail)
            r.phase = None
            r.finished_at = store.now_utc()
            for c in db.query(PcapLoopCycle).filter(PcapLoopCycle.loop_id == r.id,
                                                    PcapLoopCycle.status == "running").all():
                c.status = "interrupted"
                c.finished_at = store.now_utc()
                c.files_kept = 1
            n += 1
        db.commit()
        return n
    finally:
        db.close()


#: ビーコン確認 1 回の API 呼び出し数: AP 統計 1 + GET 1 + POST 1 + 停止（GET/DELETE/GET）3 + 一覧 10
#: （待ちの間は状態を見に行かない。機種の一覧はループで 1 回だけなので数えない）
PER_BEACON_CHECK_CALLS = 1 + 1 + 1 + 3 + 10


def estimate_api_calls_per_hour(n_aps: int, n_groups: int, cycle_seconds: float,
                                zero_aps_per_cycle: float = 0.0,
                                beacon_checks_per_cycle: Optional[float] = None) -> dict[str, float]:
    """1 時間あたりの Mist API 呼び出し数の見込み（キャプチャ用トークン）。

    beacon_checks_per_cycle を省くと、取り直した AP がすべて 0 件のまま（全部ビーコン確認に進む）とみなす。
    """
    boot_polls = 15  # 起動待ち 5 分（20 秒ごと）
    per_capture = (1 + 1 + CAPTURE_MAX_SECONDS / EARLY_END_POLL_SECONDS + 3 + 10 + 1)  # GET/POST/状態/停止/一覧/チャネル
    per_recapture = (1 + 1 + RECAPTURE_SECONDS / EARLY_END_POLL_SECONDS + 3 + 10 + 1)
    checks = zero_aps_per_cycle if beacon_checks_per_cycle is None else beacon_checks_per_cycle
    per_cycle = (1 + 1 + n_aps + boot_polls + n_groups * per_capture + zero_aps_per_cycle * per_recapture
                 + checks * PER_BEACON_CHECK_CALLS + 1)
    cycles = 3600 / max(cycle_seconds, 1)
    return {"per_cycle": per_cycle, "cycles_per_hour": cycles, "per_hour": per_cycle * cycles}
