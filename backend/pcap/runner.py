"""グループごとのキャプチャ実行。

1 回のキャプチャ: GET で空を確認 → POST（aps=グループ, duration=60）→ 指定秒数待つ
→ finally で DELETE → GET で停止を確認 → （別スレッドで）一覧で pcap_url を待ってダウンロード・解析。

- 前のグループのダウンロード・解析は、次のグループのキャプチャ中に行う
- 他の人のキャプチャ（事前の GET で動いている／400 Recording already in progress）は止めない
- 起動した capture id は DB に保存し、アプリ再起動時に自分の id だけを止める（cleanup_interrupted）
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from . import analysis, store
from .grouping import Group
from .mist_api import NETWORK_ERROR, DownloadError, MistCaptureApi, is_running, is_transient_code
from .parser import ParseStats, parse_file
from .radios import norm_mac, radios_from_ap_stats

logger = logging.getLogger(__name__)

#: Mist は 60 未満の duration を 600 に置き換える。60 を送り、指定秒数で DELETE する
CAPTURE_DURATION = 60
URL_WAIT_SECONDS = 90
URL_POLL_SECONDS = 5
#: POST の結果が分からない（通信エラー）とき、状態の timestamp がこの秒数以内なら自分のものとみなす
OWNERSHIP_WINDOW_SECONDS = 30

#: ダウンロードの一時的な失敗のやり直しの間隔（秒）。やり直すたびに一覧から pcap_url を取り直す
DOWNLOAD_RETRY_DELAYS = (5.0, 15.0, 30.0, 30.0)

ABORT_BUSY = "another capture is already running on this site (not stopped)"
#: 中止理由のコード。画面はこのコードと run の token_source から ja/en の文を作る
ABORT_FORBIDDEN = "forbidden"
#: コード化する前に保存した中止理由（読み取り時の照合用）
ABORT_FORBIDDEN_LEGACY = "capture token is not permitted (HTTP 403)"
ABORT_CODES = frozenset({ABORT_FORBIDDEN})
CANCEL_AFTER_CAPTURE = "cancel requested after all captures had stopped; results kept"


class Abort(Exception):
    def __init__(self, message: str = "", transient: bool = False):
        super().__init__(message)
        #: 通信エラー・5xx・429 による中止（打ち直せば通るかもしれない）。権限・他人のキャプチャ中は False
        self.transient = transient


@dataclass
class GroupState:
    group: Group
    capture_id: Optional[str] = None
    invalid_count: int = 0
    counts: Optional[analysis.GroupCounts] = None
    accepted: set[str] = field(default_factory=set)
    changed: set[str] = field(default_factory=set)
    error: Optional[str] = None
    #: キャンセルで待ちを打ち切った（計測窓が短いので集計しない）
    truncated: bool = False
    #: num_packets の上限に全 AP が達し、Mist 側でキャプチャが自然に終わった（早期終了）
    ended_naturally: bool = False
    #: 起動から停止（または自然終了）を確かめるまでの秒数
    capture_seconds: Optional[float] = None
    #: error が通信エラー（やり直しても取れなかった一時的な失敗）によるもの
    error_transient: bool = False


def capture_body(group: Group, num_packets: int = 0) -> dict[str, Any]:
    """num_packets は AP ごとの上限（0 = 上限なし）。全 AP が上限に達すると Mist 側で自然に終わる。"""
    return {
        "type": "radiotap", "band": "5", "num_packets": int(num_packets),
        "duration": CAPTURE_DURATION, "format": "pcap",
        "aps": {mac: {"band": "5"} for mac in group.ap_macs},
    }


class CaptureRunner:
    def __init__(
        self,
        api: MistCaptureApi,
        run_id: str,
        site_id: str,
        groups: list[Group],
        seconds: int,
        pcap_dir: Optional[str] = None,
        sleep: Callable[[float], None] = time.sleep,
        url_wait_seconds: float = URL_WAIT_SECONDS,
        url_poll_seconds: float = URL_POLL_SECONDS,
        num_packets: int = 0,
        early_end_poll_seconds: Optional[float] = None,
        wait: Optional[Callable[[float], bool]] = None,
        clock: Callable[[], float] = time.monotonic,
        empty_is_zero: bool = False,
        download_retry_delays: Optional[tuple[float, ...]] = None,
        on_retry: Optional[Callable[[str, int, str], None]] = None,
    ):
        self.api = api
        self.run_id = run_id
        self.site_id = site_id
        self.groups = groups
        self.seconds = seconds
        self.pcap_dir = pcap_dir or store.PCAP_DIR
        self.sleep = sleep
        self.url_wait_seconds = url_wait_seconds
        self.url_poll_seconds = url_poll_seconds
        self.cancel_event = threading.Event()
        self.num_packets = num_packets
        #: 指定すると、この間隔で GET して自然終了を待つ（seconds が上限）。None なら seconds 待つだけ
        self.early_end_poll_seconds = early_end_poll_seconds
        #: 待ち（キャンセルされたら True）。テストで時間を進めるために差し替える
        self._wait = wait
        self.clock = clock
        #: 0 件のキャプチャ（空のファイル、または一覧の num_packets が 0 で URL が出ない）を「0 件」として数える。
        #: 再起動ループの再キャプチャ（1 台だけ）では、5GHz が止まった AP がまさにこの形になる
        self.empty_is_zero = empty_is_zero
        self.download_retry_delays = DOWNLOAD_RETRY_DELAYS if download_retry_delays is None else download_retry_delays
        #: やり直しのたびに呼ぶ (対象, 何回目, 理由)
        self.on_retry = on_retry
        #: run 全体が通信エラーで中止した（Abort の transient）
        self.abort_transient = False
        self.states = [GroupState(g) for g in groups]
        self._done_lock = threading.Lock()
        self._done = 0

    # ------------------------------------------------------------------
    def wait(self, seconds: float) -> bool:
        return (self._wait or self.cancel_event.wait)(seconds)

    def cancel(self) -> None:
        self.cancel_event.set()

    def _mark_done(self) -> None:
        with self._done_lock:
            self._done += 1
            store.update_run(self.run_id, groups_done=self._done)

    # ------------------------------------------------------------------
    def _looks_ours(self, body: Any, group: Group, post_wall: float) -> bool:
        if not is_running(body):
            return False
        aps = sorted(norm_mac(str(m)) for m in (body.get("aps") or []))
        if aps != sorted(group.ap_macs):
            return False
        try:
            ts = float(body.get("timestamp"))
        except (TypeError, ValueError):
            return True  # timestamp が無い: 同じ AP 集合で動いていれば自分のものとみなす
        if ts > 1e12:
            ts /= 1000.0  # ミリ秒
        return ts >= post_wall - OWNERSHIP_WINDOW_SECONDS

    def body_for(self, group: Group) -> dict[str, Any]:
        """起動の本文。ビーコン確認（pcap/beacon.py）は scan の本文に差し替える。"""
        return capture_body(group, self.num_packets)

    def capture_group(self, st: GroupState) -> None:
        """1 グループのキャプチャ。Abort を投げたら run 全体を中止する。"""
        g = st.group
        pre = self.api.capture_status(self.site_id)
        if pre.code == 403:
            raise Abort(ABORT_FORBIDDEN)
        if pre.code != 200:
            raise Abort(f"capture status check failed (HTTP {pre.code} {pre.error})".strip(),
                        transient=is_transient_code(pre.code))
        if is_running(pre.body):
            raise Abort(ABORT_BUSY)

        store.update_group(self.run_id, g.index, status="capturing")
        started = False
        uncertain = False
        post_wall = time.time()
        try:
            r = self.api.capture_start(self.site_id, self.body_for(g))
            if r.code == 200 and isinstance(r.body, dict) and r.body.get("id"):
                started = True
                st.capture_id = str(r.body.get("id") or "") or None
                inv = r.body.get("invalid_aps") or {}
                st.invalid_count = sum(int(v) for v in inv.values() if isinstance(v, (int, float))) \
                    if isinstance(inv, dict) else 0
                store.update_run(self.run_id, active_capture_id=st.capture_id)
                store.update_group(self.run_id, g.index, capture_id=st.capture_id,
                                   invalid_aps=store.dumps(inv))
                t0 = self.clock()
                st.truncated = self._wait_capture(st)
                st.capture_seconds = round(self.clock() - t0, 1)
            elif r.code == 400 and "already in progress" in str(r.body).lower():
                raise Abort(ABORT_BUSY)
            elif r.code == 403:
                raise Abort(ABORT_FORBIDDEN)
            elif r.code == NETWORK_ERROR or r.code >= 500 or r.code == 200:
                # 起動したかどうか分からない（通信エラー・5xx・200 だが id が無い）。所有を確かめてから止める
                uncertain = True
                raise Abort(f"capture start failed (HTTP {r.code} {r.error or ''})".strip(),
                            transient=r.code != 200)
            else:
                raise Abort(f"capture start failed (HTTP {r.code})", transient=r.code == 429)
        except Abort:
            raise
        except BaseException:
            uncertain = uncertain or not started
            raise
        finally:
            self._stop_if_ours(st, started, uncertain, post_wall)

    def _wait_capture(self, st: GroupState) -> bool:
        """キャプチャ中の待ち。キャンセルされたら True。

        early_end_poll_seconds があれば GET で状態を見て、自分のキャプチャが止まっていたら（全 AP が
        num_packets に達した自然終了）待たずに返す。上限は seconds。
        """
        poll = self.early_end_poll_seconds
        if not poll:
            return self.wait(self.seconds)
        start = self.clock()
        while True:
            left = self.seconds - (self.clock() - start)
            if left <= 0:
                return False
            if self.wait(min(poll, left)):
                return True
            s = self.api.capture_status(self.site_id)
            if s.code == 200 and (not is_running(s.body) or str(s.body.get("id") or "") != (st.capture_id or "")):
                st.ended_naturally = True
                return False

    def _stop_if_ours(self, st: GroupState, started: bool, uncertain: bool, post_wall: float) -> None:
        """自分のキャプチャを止め、GET で停止を確かめる。

        停止を確かめられなかったときは active_capture_id を残す（アプリ起動時の cleanup で再試行する）。
        """
        g = st.group
        confirmed = not started and not uncertain
        try:
            if not started and uncertain:
                s = self.api.capture_status(self.site_id)
                for _ in range(2):
                    if s.code == 200:
                        break
                    self.sleep(2)
                    s = self.api.capture_status(self.site_id)
                if s.code == 200:
                    started = self._looks_ours(s.body, g, post_wall)
                    confirmed = not started
                    if started and isinstance(s.body, dict) and s.body.get("id"):
                        st.capture_id = str(s.body["id"])
                        store.update_run(self.run_id, active_capture_id=st.capture_id)
            if started:
                # DELETE はサイト単位で ID を指定できない。毎回 GET で「動いているのが自分の id」と
                # 確かめてから送る（他人のキャプチャを止めない）
                for attempt in range(4):
                    cur = self.api.capture_status(self.site_id)
                    if cur.code != 200:
                        logger.warning(f"pcap: stop check failed (GET {cur.code}); not sending DELETE")
                        break
                    if not is_running(cur.body):
                        confirmed = True
                        break
                    if not st.capture_id or str(cur.body.get("id") or "") != st.capture_id:
                        # 自分のは止まり、別のキャプチャが動いている（または自分の id が分からない）
                        confirmed = bool(st.capture_id)
                        break
                    if attempt == 3:
                        break
                    if time.time() - post_wall > CAPTURE_DURATION - 5:
                        # まもなく Mist 側で自動停止する。GET と DELETE の間に他人が起動する競合を避けて送らない
                        # （停止は確かめていないので id は残し、起動時の cleanup に任せる）
                        break
                    d = self.api.capture_stop(self.site_id)
                    if d.code != 200:
                        logger.warning(f"pcap: stop attempt {attempt + 1} failed (DELETE {d.code})")
                        self.sleep(1)
        finally:
            if confirmed:
                store.update_run(self.run_id, active_capture_id=None)
            elif not st.capture_id:
                logger.warning("pcap: capture start result unknown and ownership could not be checked; "
                               "Mist stops it after the 60 s duration")
            else:
                logger.warning("pcap: capture stop could not be confirmed; keeping capture id for cleanup at next start")

    # ------------------------------------------------------------------
    def fetch_and_count(self, st: GroupState) -> None:
        """一覧で pcap_url を待ち、ダウンロードして集計する。失敗したらそのグループを未計測にする。"""
        g = st.group
        store.update_group(self.run_id, g.index, status="fetching")
        try:
            url, entry, seen, list_failed = self._wait_listed(st.capture_id)
            if not url:
                if self.empty_is_zero and seen is not None and _is_zero(seen.get("num_packets")):
                    self._record_zero(st, seen)
                    return
                if seen is None and list_failed:
                    # 一覧を取れなかった（やり直しても通信エラー）。キャプチャのファイルが無いのではない
                    raise DownloadError("pcap list unavailable (network error)", transient=True)
                raise RuntimeError("pcap_url did not appear in time")
            listed = {norm_mac(str(m)) for m in (entry.get("aps") or [])}
            st.accepted = (listed & set(g.ap_macs)) if st.invalid_count else set(g.ap_macs)
            path = store.capture_path(self.site_id, self.run_id, st.capture_id or "", self.pcap_dir)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            size = self.download_with_retry(url, path, st.capture_id)
            pstats = ParseStats()
            counts = analysis.count_group(parse_file(path, pstats), g.radios)
            if pstats.errors:
                raise RuntimeError(f"pcapng parse error: {pstats.errors[0]}")
            if pstats.packets == 0 and not self.empty_is_zero:
                # 空のファイルを計測済みにすると、聞き手として他グループの dead 判定を誤らせる
                raise RuntimeError("capture file contains no packets")
            st.counts = counts
            st.changed = self._changed_radios(g)
            store.update_group(
                self.run_id, g.index, status="done", num_packets=st.counts.packets,
                file_name=os.path.basename(path), file_bytes=size,
                accepted_ap_macs=store.dumps(sorted(st.accepted)),
                unattributed=store.dumps({**dict(st.counts.unattributed), "parse_errors": pstats.errors[:5]}),
            )
        except Exception as e:  # noqa: BLE001 - 失敗はグループの未計測として記録する
            st.counts = None
            st.error = str(e) if isinstance(e, (RuntimeError, ValueError)) else type(e).__name__
            st.error_transient = isinstance(e, DownloadError) and e.transient
            logger.warning(f"pcap: group {g.index} not measured: {st.error}")
            store.update_group(self.run_id, g.index, status="not_measured", error=st.error)
        finally:
            self._mark_done()

    def download_with_retry(self, url: str, path: str, capture_id: Optional[str]) -> int:
        """ダウンロード。一時的なエラー（接続・DNS・タイムアウト・5xx・429）は間隔を空けてやり直す。

        やり直すたびに一覧から pcap_url を取り直す（S3 の署名・jwt の期限切れに備える）。
        取り直せなければ前の URL を使う。キャンセルされたら打ち切る。ログに URL を出さない。
        """
        delays = self.download_retry_delays
        for i in range(len(delays) + 1):
            try:
                return self.api.download(url, path)
            except DownloadError as e:
                if not e.transient or i >= len(delays):
                    raise
                self._note_retry("download", i + 1, len(delays), str(e))
                if self.wait(delays[i]):
                    raise DownloadError("download cancelled") from None
                fresh, _entry, _seen, _lf = self._wait_listed(capture_id, max_wait=0)
                if fresh:
                    url = fresh
        raise DownloadError("download failed")  # 到達しない

    def _note_retry(self, what: str, attempt: int, total: int, reason: str) -> None:
        logger.warning(f"pcap: retry {what} {attempt}/{total} ({reason})")
        if self.on_retry is not None:
            try:
                self.on_retry(what, attempt, reason)
            except Exception:  # noqa: BLE001
                logger.exception("pcap: retry hook failed")

    def wait_listed(self, capture_id: Optional[str]
                    ) -> tuple[Optional[str], dict[str, Any], Optional[dict[str, Any]]]:
        """一覧に pcap_url が出るまで待つ。(url, url の出た項目, 最後に見えた項目) を返す。"""
        url, entry, seen, _failed = self._wait_listed(capture_id)
        return url, entry, seen

    def _wait_listed(self, capture_id: Optional[str], max_wait: Optional[float] = None
                     ) -> tuple[Optional[str], dict[str, Any], Optional[dict[str, Any]], bool]:
        """wait_listed と同じ。4 つ目は「一覧を 1 度も取れず、最後も通信エラーだった」。"""
        limit = self.url_wait_seconds if max_wait is None else max_wait
        url = None
        entry: dict[str, Any] = {}
        seen: Optional[dict[str, Any]] = None
        ever_ok = False
        last_transient = False
        waited = 0.0
        while waited <= limit:
            r = self.api.list_pcaps(self.site_id)
            last_transient = is_transient_code(r.code)
            if r.code == 200 and isinstance(r.body, dict):
                ever_ok = True
                for e in r.body.get("results") or []:
                    if e.get("id") == capture_id:
                        seen = e
                        if e.get("pcap_url"):
                            url, entry = e["pcap_url"], e
                        break
            if url or limit <= 0:
                break
            self.sleep(self.url_poll_seconds)
            waited += self.url_poll_seconds
        return url, entry, seen, (not ever_ok and last_transient)

    def _record_zero(self, st: GroupState, entry: dict[str, Any]) -> None:
        """一覧に num_packets=0 で載り、ファイルが出ないキャプチャを 0 件として記録する（empty_is_zero のとき）。"""
        g = st.group
        listed = {norm_mac(str(m)) for m in (entry.get("aps") or [])}
        st.accepted = (listed & set(g.ap_macs)) if st.invalid_count else set(g.ap_macs)
        st.counts = analysis.count_group([], g.radios)
        st.changed = self._changed_radios(g)
        store.update_group(self.run_id, g.index, status="done", num_packets=0,
                           accepted_ap_macs=store.dumps(sorted(st.accepted)), unattributed=store.dumps({}))

    def _changed_radios(self, g: Group) -> set[str]:
        r = self.api.ap_stats(self.site_id)
        if r.code != 200 or not isinstance(r.body, list):
            # チャネルを確かめられない。変わっていないとは言えないので判定不可にする
            logger.warning(f"pcap: channel re-check failed (HTTP {r.code}); radios of group {g.index} set to unknown")
            return {rad.key for rad in g.radios}
        now = {x.key: x for x in radios_from_ap_stats(r.body, set(g.ap_macs))}
        changed = set()
        for rad in g.radios:
            cur = now.get(rad.key)
            if cur is None or cur.channel != rad.channel or cur.bandwidth != rad.bandwidth:
                changed.add(rad.key)
        return changed

    # ------------------------------------------------------------------
    def run(self) -> list[dict[str, Any]]:
        store.update_run(self.run_id, status="running", started_at=store.now_utc())
        fetchers: list[threading.Thread] = []
        status, reason = "completed", None
        try:
            for st in self.states:
                if self.cancel_event.is_set():
                    status, reason = "cancelled", "cancelled by user"
                    break
                self.capture_group(st)
                if st.truncated:
                    st.error = "capture cut short by cancel (not counted)"
                    store.update_group(self.run_id, st.group.index, status="skipped", error=st.error)
                    self._mark_done()
                elif st.capture_id:
                    t = threading.Thread(target=self.fetch_and_count, args=(st,), daemon=True,
                                         name=f"pcap-fetch-{self.run_id[:8]}-{st.group.index}")
                    t.start()
                    fetchers.append(t)
                else:
                    st.error = "no capture id returned"
                    store.update_group(self.run_id, st.group.index, status="not_measured", error=st.error)
                    self._mark_done()
                if self.cancel_event.is_set():
                    status, reason = "cancelled", "cancelled by user"
                    break
        except Abort as e:
            status, reason = "failed", str(e)
            self.abort_transient = e.transient
        except Exception as e:  # noqa: BLE001
            status, reason = "failed", f"unexpected error: {type(e).__name__}"
            logger.exception("pcap: run failed")
        finally:
            for t in fetchers:
                t.join()
        if status == "completed" and self.cancel_event.is_set():
            # キャプチャはすべて止め終わり、取得・解析の途中でキャンセルが届いた。結果は有効なので残す
            reason = CANCEL_AFTER_CAPTURE
        fetched = {int(t.name.rsplit("-", 1)[1]) for t in fetchers}
        for st in self.states:
            # fetch を起動していないグループ（中止・未着手）を未計測／スキップにする
            if st.group.index not in fetched and st.counts is None and st.error is None:
                store.update_group(self.run_id, st.group.index,
                                   status="skipped" if status == "cancelled" else "not_measured",
                                   error=reason)
        rows = analysis.judge(
            [analysis.GroupInput(st.group.index, st.group.radios, st.counts, st.accepted) for st in self.states],
            set().union(*(st.changed for st in self.states)) if self.states else set(),
        )
        store.save_rows(self.run_id, rows)
        # active_capture_id は _stop_if_ours が停止を確かめたときだけ消す（ここでは触らない）
        store.update_run(self.run_id, status=status, abort_reason=reason, finished_at=store.now_utc())
        return rows


def _is_zero(v: Any) -> bool:
    try:
        return float(v) == 0
    except (TypeError, ValueError):
        return False


def cleanup_interrupted(api_factory: Callable[[Any], Optional[MistCaptureApi]]) -> int:
    """アプリ起動時: 前回のプロセスで実行中のまま残った run を片付ける。

    保存された capture id が Mist 上でまだ動いていれば DELETE する（他人の id は止めない）。
    """
    from models import PcapRun
    db = store.session()
    try:
        rows = db.query(PcapRun).filter(
            PcapRun.status.in_(store.ACTIVE_STATUSES) | PcapRun.active_capture_id.isnot(None)
        ).all()
        items = [(r.id, r.site_id, r.active_capture_id, r.credential_id) for r in rows]
    finally:
        db.close()
    stopped = 0
    db = store.session()
    try:
        active = {r.id for r in db.query(PcapRun).filter(PcapRun.status.in_(store.ACTIVE_STATUSES)).all()}
    finally:
        db.close()
    for run_id, site_id, cap_id, cred_id in items:
        reason = "interrupted by application restart"
        keep_id = None
        if cap_id:
            try:
                api = api_factory(cred_id)
            except Exception:  # noqa: BLE001
                api = None
            if api is None:
                keep_id = cap_id  # トークンを再設定した後の起動で再試行する
                reason += "; capture token unavailable, could not verify the Mist capture"
            else:
                s = api.capture_status(site_id)
                if s.code != 200:
                    keep_id = cap_id  # 状態を確かめられない。次回起動で再試行する
                    reason += f"; could not check the Mist capture (HTTP {s.code})"
                elif is_running(s.body) and str(s.body.get("id")) == cap_id:
                    d = api.capture_stop(site_id)
                    if d.code == 200:
                        stopped += 1
                        reason += "; stopped own capture"
                    else:
                        keep_id = cap_id
                        reason += f"; stop of own capture failed (HTTP {d.code})"
        if run_id in active:
            store.update_run(run_id, status="interrupted", abort_reason=reason,
                             finished_at=store.now_utc(), active_capture_id=keep_id)
        else:
            store.update_run(run_id, active_capture_id=keep_id)
    return stopped
