"""高トラフィック時の短縮閾値と ``検知理由`` 列のテスト。

既存ルール（連続ゼロ >= min_zero_samples）を満たさない区間でも、連続ゼロ >= 3 かつ
直前clients または 直後clients >= 5 なら採用する。直後clients が無い区間（継続中・打ち切り）は
``高トラフィック(暫定)`` として採用する。

合成データのみを使う（5 分間隔。実データ由来の値は書かない）。
"""
from __future__ import annotations

from datetime import timedelta

import pandas as pd
import pytest

from hangap.detector import (
    REASON_COLUMN,
    REASON_HIGH_AFTER,
    REASON_HIGH_BEFORE,
    REASON_HIGH_PROVISIONAL,
    REASON_LONG_ZERO,
    REASON_ORDER,
    RESULT_COLUMNS,
    STATUS_CUT_AP_DOWN,
    STATUS_CUT_GAP,
    STATUS_ONGOING,
    STATUS_RECOVERED,
)
from test_detector_scenarios import ap_rows, run


def _only(df):
    assert len(df) == 1, f"区間数 {len(df)}"
    return df.iloc[0]


def test_reason_column_is_the_last_result_column():
    assert RESULT_COLUMNS[-1] == REASON_COLUMN == "検知理由"
    assert REASON_ORDER == (
        "連続ゼロ5回以上", "高トラフィック(直前)", "高トラフィック(直後)", "高トラフィック(暫定)",
    )


# ---------------------------------------------------------------------------
# 各分岐
# ---------------------------------------------------------------------------


def test_high_before_only(tmp_path):
    """直前だけ閾値以上 → 高トラフィック(直前)。"""
    row = _only(run(tmp_path, ap_rows(1, [8] + [0] * 3 + [2] * 3)))
    assert row[REASON_COLUMN] == REASON_HIGH_BEFORE
    assert row["連続ゼロ回数"] == 3
    assert row["回復状況"] == STATUS_RECOVERED
    assert row["直前clients"] == 8
    assert row["直後clients（回復時）"] == 2


def test_high_after_only(tmp_path):
    """直後だけ閾値以上 → 高トラフィック(直後)。"""
    row = _only(run(tmp_path, ap_rows(1, [2] + [0] * 3 + [8] * 3)))
    assert row[REASON_COLUMN] == REASON_HIGH_AFTER
    assert row["直後clients（回復時）"] == 8


def test_high_both_prefers_before(tmp_path):
    """直前・直後の両方が閾値以上 → 直前を優先する。"""
    row = _only(run(tmp_path, ap_rows(1, [8] + [0] * 3 + [9] * 3)))
    assert row[REASON_COLUMN] == REASON_HIGH_BEFORE


def test_threshold_is_inclusive(tmp_path):
    """ちょうど閾値（5）は高トラフィックに含める。4 は含めない。"""
    assert _only(run(tmp_path, ap_rows(1, [5] + [0] * 3 + [1])))[REASON_COLUMN] == REASON_HIGH_BEFORE
    assert run(tmp_path, ap_rows(1, [4] + [0] * 3 + [4])).empty


def test_neither_side_reaches_threshold_is_not_adopted(tmp_path):
    """直前も直後も閾値未満で回復した短い区間は採用しない。"""
    assert run(tmp_path, ap_rows(1, [2] + [0] * 3 + [2] * 3)).empty


def test_too_few_zero_samples_is_not_adopted(tmp_path):
    """連続ゼロが 2 サンプルでは、直前・直後が多くても採用しない。"""
    assert run(tmp_path, ap_rows(1, [20] + [0] * 2 + [20] * 3)).empty


@pytest.mark.parametrize(
    "counts, kwargs, status",
    [
        # データ終端でまだゼロ → 継続中
        ([2] + [0] * 3, {}, STATUS_ONGOING),
        # 1 サンプル欠測（600 秒の間隔）→ 打ち切り(欠測)。欠測の向こうで端末が戻っていても回復ではない
        ([2] + [0] * 3 + [9] + [8] * 3, {"skip": (4,)}, STATUS_CUT_GAP),
        # 次のサンプルが connected でない → 打ち切り(AP停止)
        (
            [2] + [0] * 3 + [0] * 3,
            {"statuses": ["connected"] * 4 + ["disconnected"] * 3},
            STATUS_CUT_AP_DOWN,
        ),
    ],
    ids=["ongoing", "cut-gap", "cut-ap-down"],
)
def test_provisional_when_after_is_unknown(tmp_path, counts, kwargs, status):
    """直後clients が無い区間は、直前が閾値未満でも 高トラフィック(暫定) として採用する。

    打ち切りの 2 種は窓を広げても直後clients が確定しない（永久に暫定）。
    """
    row = _only(run(tmp_path, ap_rows(1, counts, **kwargs)))
    assert row["回復状況"] == status
    assert row[REASON_COLUMN] == REASON_HIGH_PROVISIONAL
    assert row["直前clients"] == 2
    assert pd.isna(row["直後clients（回復時）"])


def test_provisional_is_not_used_when_before_is_high(tmp_path):
    """継続中でも直前が閾値以上なら 高トラフィック(直前)（暫定より優先）。"""
    row = _only(run(tmp_path, ap_rows(1, [8] + [0] * 3)))
    assert row["回復状況"] == STATUS_ONGOING
    assert row[REASON_COLUMN] == REASON_HIGH_BEFORE


def test_provisional_ongoing_is_confirmed_by_a_wider_window(tmp_path):
    """窓の右端で継続中だった区間は、窓を広げると直後clients が判明して確定する。"""
    rows = ap_rows(1, [2] + [0] * 3 + [8] * 3)
    # 最後のゼロの次（index 4）のサンプルを窓から外す
    narrow_end = pd.Timestamp(rows[4]["timestamp"])
    narrow = _only(run(tmp_path, rows, window_end=narrow_end))
    assert narrow["回復状況"] == STATUS_ONGOING
    assert narrow[REASON_COLUMN] == REASON_HIGH_PROVISIONAL

    wide = _only(run(tmp_path, rows))
    assert wide["回復状況"] == STATUS_RECOVERED
    assert wide[REASON_COLUMN] == REASON_HIGH_AFTER


# ---------------------------------------------------------------------------
# 既存ルールとの関係
# ---------------------------------------------------------------------------


def test_long_zero_takes_precedence_over_high_traffic(tmp_path):
    """既存ルールを満たす区間は、直前が多くても 連続ゼロ5回以上。"""
    row = _only(run(tmp_path, ap_rows(1, [8] + [0] * 5 + [8])))
    assert row[REASON_COLUMN] == REASON_LONG_ZERO


def test_long_zero_ongoing_is_not_provisional(tmp_path):
    """既存ルールを満たす継続中の区間は 暫定 にしない（暫定は短縮閾値でだけ使う）。"""
    row = _only(run(tmp_path, ap_rows(1, [2] + [0] * 6)))
    assert row["回復状況"] == STATUS_ONGOING
    assert row[REASON_COLUMN] == REASON_LONG_ZERO


def test_disabled_rule_restores_the_previous_behaviour(tmp_path):
    """無効化すると短い区間はすべて落ち、残る区間の検知理由は 連続ゼロ5回以上 だけ。"""
    rows = (
        ap_rows(1, [8] + [0] * 3 + [2] * 3)       # 直前
        + ap_rows(2, [2] + [0] * 3 + [8] * 3)     # 直後
        + ap_rows(3, [2] + [0] * 3)               # 暫定
        + ap_rows(4, [8] + [0] * 5 + [8])         # 既存ルール
    )
    on = run(tmp_path, rows)
    assert sorted(on[REASON_COLUMN]) == sorted(
        [REASON_HIGH_BEFORE, REASON_HIGH_AFTER, REASON_HIGH_PROVISIONAL, REASON_LONG_ZERO]
    )

    off = run(tmp_path, rows, high_traffic_rule=False)
    assert list(off["ap_name"]) == ["TEST-AP-04"]
    assert list(off[REASON_COLUMN]) == [REASON_LONG_ZERO]


def test_thresholds_are_configurable(tmp_path):
    rows = ap_rows(1, [8] + [0] * 2 + [8])
    assert run(tmp_path, rows).empty
    assert _only(run(tmp_path, rows, min_zero_samples_high_traffic=2))[REASON_COLUMN] == REASON_HIGH_BEFORE

    rows = ap_rows(1, [8] + [0] * 3 + [8])
    assert run(tmp_path, rows, high_traffic_clients=10).empty


def test_added_intervals_are_numbered_together_with_existing_ones(tmp_path):
    """区間番号 / AP内区間数 は採用した区間全体で振る（短縮閾値で拾った区間も数える）。"""
    rows = ap_rows(1, [8] + [0] * 3 + [8] * 2 + [0] * 6 + [8])
    out = run(tmp_path, rows)
    assert list(out["区間番号"]) == [1, 2]
    assert list(out["AP内区間数"]) == [2, 2]
    assert list(out[REASON_COLUMN]) == [REASON_HIGH_BEFORE, REASON_LONG_ZERO]


def test_min_zero_duration_mode_still_applies_the_sample_based_rule(tmp_path):
    """min_zero_duration を指定しても、短縮閾値はサンプル数のまま適用する。"""
    rows = ap_rows(1, [8] + [0] * 3 + [8])  # ゼロは端から端まで 10 分
    row = _only(run(tmp_path, rows, min_zero_duration=timedelta(minutes=30)))
    assert row[REASON_COLUMN] == REASON_HIGH_BEFORE
    assert run(tmp_path, rows, min_zero_duration=timedelta(minutes=30), high_traffic_rule=False).empty


# ---------------------------------------------------------------------------
# 開始条件・打ち切り・ギャップ処理は変えない
# ---------------------------------------------------------------------------


def test_start_condition_is_unchanged(tmp_path):
    """先頭からゼロ（直前サンプルが >= 1 でない）は、短縮閾値でも区間にしない。"""
    assert run(tmp_path, ap_rows(1, [0] * 4 + [8] * 3)).empty


def test_no_new_interval_resumes_after_a_gap(tmp_path):
    """欠測の向こう側で続くゼロからは区間を開始しない（ギャップ手前の打ち切り区間だけ）。"""
    rows = ap_rows(1, [2] + [0] * 3 + [0] + [0] * 3 + [8], skip=(4,))
    out = run(tmp_path, rows)
    row = _only(out)
    assert row["回復状況"] == STATUS_CUT_GAP
    assert row["連続ゼロ回数"] == 3
    assert row[REASON_COLUMN] == REASON_HIGH_PROVISIONAL
