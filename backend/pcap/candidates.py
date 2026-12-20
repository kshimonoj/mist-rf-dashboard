"""要件2の候補出し: 指定した時間帯に 5GHz の端末が 1 台もつながらなかった AP（50番で Mist の記録に切り替え）。

元データは Mist のクラウドの記録（ダッシュボードが保存した client_metrics / ap_metrics は使わない）:
- AP の一覧: GET /sites/{id}/stats/devices?type=ap
- 切断済みの接続: GET /sites/{id}/clients/sessions/search?band=5（1 件 = 接続から切断まで）
- 今つながっている端末: GET /sites/{id}/stats/clients

50番の実測（実環境、読み取りのみ）で分かった性質と、それに合わせた判定:
- セッションは切断時に作られ、timestamp は切断の時刻。search の start/end は timestamp（切断）だけで絞り込む。
  時間帯の前に接続して後に切断したセッションは、その時間帯の search に出ない
  → search を「時間帯の開始〜今」で取り、connect < 終了 かつ disconnect > 開始 のものを重なりとして自前で判定する
- 今つながっている端末のセッションは search に出ない。現在の端末一覧（stats/clients）は limit を付けても
  全件を返す（limit=2 で 4 件返った）ので、ページングはしない
  → 現在の端末一覧の 5GHz の端末を、assoc_time < 終了 なら重なりとして数える（assoc_time が無ければ数える側に倒す）
- 切断から search に出るまで数分の遅れがある → 時間帯の終わりが今に近いときは画面で注記する

重なる 5GHz の接続が 1 件も無い AP を candidate、1 件以上なら not_candidate とする。判定不可は無い。
取得に失敗したとき・ページが多すぎるときは、途中までのデータで判定せず CandidateSourceError を投げる
（端末がいたのに候補と出す取りこぼしを避けるため）。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit

from pcap.radios import norm_mac
from utils import fmt_dt

#: Mist の client session の band の 5GHz の値
BAND_5 = "5"
#: 選べる範囲（さかのぼれる日数）。50番の実測で 60 日前まで取れたので 7 日は収まる
LOOKBACK_DAYS = 7
#: search の 1 ページの件数（Mist の上限）とページ数の上限。超えたら判定せずに理由を返す
SESSION_PAGE_LIMIT = 1000
MAX_SESSION_PAGES = 30
#: 時間帯の終わりが「今」からこの秒数以内なら、反映の遅れを注記する
LAG_NOTE_SECONDS = 15 * 60
#: search の start/end に足す余裕（秒）。境界は自前で判定するので、広めに取ってよい
SEARCH_MARGIN_SECONDS = 60

VERDICT_CANDIDATE = "candidate"
VERDICT_NOT_CANDIDATE = "not_candidate"


class CandidateSourceError(RuntimeError):
    """Mist から判定に必要な記録を取れなかった。status は HTTP ステータス（通信エラーは -1、上限超えは None）。"""

    def __init__(self, what: str, status: Optional[int], code: str = "mist_unavailable"):
        self.what = what
        self.status = status
        self.code = code
        super().__init__(f"{what}: {status}")


@dataclass(frozen=True)
class ApInfo:
    mac: str
    name: Optional[str]
    status: Optional[str] = None
    uptime: Optional[float] = None
    last_seen: Optional[float] = None


@dataclass(frozen=True)
class Session:
    """切断済みの 1 接続（epoch 秒）。connect が分からなければ None（重なりの判定では最も古いとみなす）。"""
    ap_mac: str
    connect: Optional[float]
    disconnect: float


@dataclass(frozen=True)
class CurrentClient:
    """今つながっている 5GHz の端末。assoc_time が分からなければ None（どの時間帯とも重なるとみなす）。"""
    ap_mac: str
    assoc_time: Optional[float]


# ---------------------------------------------------------------------------
# 判定（純関数）
# ---------------------------------------------------------------------------


def overlaps(s: Session, start_ts: float, end_ts: float) -> bool:
    """[connect, disconnect] と [start, end) が重なるか。開始ちょうどに切断したものは含めない。"""
    return s.disconnect > start_ts and (s.connect is None or s.connect < end_ts)


def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return fmt_dt(datetime.fromtimestamp(ts, timezone.utc).replace(tzinfo=None, microsecond=0))


def offline_note(ap: ApInfo, start_ts: float, end_ts: float, now_ts: float) -> Optional[dict[str, Any]]:
    """時間帯中にオフラインだったと分かる AP の注記。分からなければ None。

    - 今オフラインで、最後に見えたのが時間帯の終わりより前 → offline（since = 最後に見えた時刻）
    - 今オンラインで、起動（今 − uptime）が時間帯の中 → rebooted（起動の前はオフラインだった）
    """
    if ap.status and ap.status != "connected":
        if ap.last_seen is None or ap.last_seen < end_ts:
            return {"kind": "offline", "at": _iso(ap.last_seen)}
        return None
    if ap.uptime:
        booted = now_ts - ap.uptime
        if start_ts < booted < end_ts:
            return {"kind": "rebooted", "at": _iso(booted)}
    return None


def judge_candidates(
    start_ts: float,
    end_ts: float,
    now_ts: float,
    aps: Iterable[ApInfo],
    sessions: Iterable[Session],
    current: Iterable[CurrentClient],
) -> list[dict[str, Any]]:
    """AP ごとに、時間帯と重なる 5GHz の接続の件数で判定する。AP の一覧に無い AP の接続は数えない。"""
    ap_list = list(aps)
    ended: dict[str, int] = {a.mac: 0 for a in ap_list}
    connected: dict[str, int] = {a.mac: 0 for a in ap_list}
    for s in sessions:
        if s.ap_mac in ended and overlaps(s, start_ts, end_ts):
            ended[s.ap_mac] += 1
    for c in current:
        if c.ap_mac in connected and (c.assoc_time is None or c.assoc_time < end_ts):
            connected[c.ap_mac] += 1
    items = []
    for a in ap_list:
        total = ended[a.mac] + connected[a.mac]
        items.append({
            "ap_mac": a.mac,
            "ap_name": a.name,
            "verdict": VERDICT_CANDIDATE if total == 0 else VERDICT_NOT_CANDIDATE,
            "sessions_5g": total,
            "connected_5g": connected[a.mac],
            "offline": offline_note(a, start_ts, end_ts, now_ts),
        })
    order = {VERDICT_CANDIDATE: 0, VERDICT_NOT_CANDIDATE: 1}
    items.sort(key=lambda x: (order[x["verdict"]], x["ap_name"] or "", x["ap_mac"]))
    return items


# ---------------------------------------------------------------------------
# Mist の応答の読み取り（純関数）
# ---------------------------------------------------------------------------


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def parse_aps(body: Any) -> list[ApInfo]:
    out: dict[str, ApInfo] = {}
    for d in body if isinstance(body, list) else []:
        if not isinstance(d, dict):
            continue
        mac = norm_mac(d.get("mac"))
        if not mac:
            continue
        out[mac] = ApInfo(mac, d.get("name") or None, d.get("status"), _num(d.get("uptime")),
                          _num(d.get("last_seen")))
    return list(out.values())


def parse_current(body: Any) -> list[CurrentClient]:
    out = []
    for c in body if isinstance(body, list) else []:
        if not isinstance(c, dict) or str(c.get("band") or "") != BAND_5:
            continue
        ap = norm_mac(c.get("ap_mac"))
        if ap:
            out.append(CurrentClient(ap, _num(c.get("assoc_time"))))
    return out


def parse_sessions(results: Any) -> list[Session]:
    out = []
    for r in results if isinstance(results, list) else []:
        if not isinstance(r, dict) or str(r.get("band") or BAND_5) != BAND_5:
            continue
        ap = norm_mac(r.get("ap"))
        disc = _num(r.get("disconnect"))
        if disc is None:
            disc = _num(r.get("timestamp"))
        if not ap or disc is None:
            continue
        out.append(Session(ap, _num(r.get("connect")), disc))
    return out


#: next はあるのに続きの位置（search_after）を読めなかった（途中のデータで判定しないため区別する）
UNREADABLE_NEXT = "<unreadable>"


def next_search_after(body: Any) -> Optional[str]:
    """search の応答の next から search_after だけを取り出す（next の URL そのものは辿らない）。

    next が無ければ None（最後のページ）。next があるのに読めなければ UNREADABLE_NEXT。"""
    nxt = body.get("next") if isinstance(body, dict) else None
    if nxt is None or nxt == "":
        return None
    if not isinstance(nxt, str):
        return UNREADABLE_NEXT
    val = dict(parse_qsl(urlsplit(nxt).query)).get("search_after")
    if not val or len(val) > 256:
        return UNREADABLE_NEXT
    return val


# ---------------------------------------------------------------------------
# Mist からの取得
# ---------------------------------------------------------------------------


def session_search_path(site_id: str, start_ts: float, end_ts: float,
                        search_after: Optional[str] = None) -> str:
    q = {"band": BAND_5, "start": str(int(start_ts)), "end": str(int(end_ts)),
         "limit": str(SESSION_PAGE_LIMIT)}
    if search_after:
        q["search_after"] = search_after
    return f"/sites/{site_id}/clients/sessions/search?{urlencode(q)}"


def fetch_sessions(api, site_id: str, start_ts: float, now_ts: float,
                   max_pages: int = MAX_SESSION_PAGES) -> tuple[list[Session], int]:
    """切断が「開始〜今」のセッションを全ページ取る。戻り値は (セッション, 呼び出し回数)。"""
    sessions: list[Session] = []
    after: Optional[str] = None
    for page in range(1, max_pages + 1):
        r = api.client_sessions(site_id, start_ts - SEARCH_MARGIN_SECONDS, now_ts + SEARCH_MARGIN_SECONDS,
                                search_after=after)
        if r.code != 200 or not isinstance(r.body, dict) or not isinstance(r.body.get("results"), list):
            raise CandidateSourceError("client sessions", r.code)
        sessions.extend(parse_sessions(r.body["results"]))
        after = next_search_after(r.body)
        if after is None:
            return sessions, page
        if after == UNREADABLE_NEXT:
            raise CandidateSourceError("client sessions", None, code="mist_unreadable_next")
    raise CandidateSourceError("client sessions", None, code="mist_too_many_sessions")


def load_candidates(api, site_id: str, start: datetime, end: datetime, now: datetime) -> dict[str, Any]:
    """Mist から記録を集めて判定する。start/end/now は UTC の naive datetime。"""
    start_ts, end_ts, now_ts = (d.replace(tzinfo=timezone.utc).timestamp() for d in (start, end, now))
    r = api.ap_stats(site_id)
    if r.code != 200 or not isinstance(r.body, list):
        raise CandidateSourceError("ap stats", r.code)
    aps = parse_aps(r.body)
    r = api.client_stats(site_id)
    if r.code != 200 or not isinstance(r.body, list):
        raise CandidateSourceError("client stats", r.code)
    current = parse_current(r.body)
    sessions, pages = fetch_sessions(api, site_id, start_ts, now_ts)
    return {
        "items": judge_candidates(start_ts, end_ts, now_ts, aps, sessions, current),
        "api_calls": 2 + pages,
        "lag_note": end_ts > now_ts - LAG_NOTE_SECONDS,
    }


def range_limits(now: datetime) -> tuple[datetime, datetime]:
    """API で受け付ける範囲（UTC naive）。画面は「現在の時間の終わり（表示のタイムゾーンで切り上げ）から
    7 日前まで」に絞る。30 分・45 分ずれたタイムゾーンでも画面の値が収まるよう、ここは前後に 1 時間の余裕を持つ。"""
    return now - timedelta(days=LOOKBACK_DAYS, hours=1), now + timedelta(hours=1)
