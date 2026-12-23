"""核算引擎测试。

每个用例的期望值都可以用"本金 × 年利率 ÷ 365 × 天数"手工复算，
测试文件里同时写明算式，便于人工复核（对应开发纪律第 5 条"可追溯"）。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.interest import LprEntry, LprTable
from app.core.money import D
from app.core.settlement import (
    START_EXPIRY_DAY,
    EngineParams,
    compute_claim,
)

from helpers import case, claim, pay, seg

LPR = LprTable(
    [
        LprEntry(date(2019, 8, 20), D("0.0425")),
        LprEntry(date(2020, 4, 20), D("0.0385")),
        LprEntry(date(2023, 6, 20), D("0.0355")),
    ]
)


def test_fixed_rate_full_year():
    """10 万，年 6%，2024-01-01 至 2024-12-31（闰年 366 天）。

    100000 × 6% ÷ 365 × 366 = 6016.4383… → 6016.44
    """
    c = case(expiry=None)
    cl = claim(principal="100000", segments=[seg("2024-01-01", None, "0.06")], interest_start="2024-01-01")
    r = compute_claim(c, cl, date(2024, 12, 31), LPR)
    assert r.general_interest == Decimal("6016.44")
    assert r.double_interest == Decimal("0")
    assert r.total_claim == Decimal("106016.44")


def test_segmented_rates():
    """分段利率：上半年 6%，下半年 4%。

    6000 ÷ 365 × 182 = 2991.78
    4000 ÷ 365 × 184 = 2016.44
    合计 5008.22
    """
    c = case()
    cl = claim(
        principal="100000",
        segments=[seg("2024-01-01", "2024-06-30", "0.06"), seg("2024-07-01", "2024-12-31", "0.04")],
        interest_start="2024-01-01",
    )
    r = compute_claim(c, cl, date(2024, 12, 31), LPR)
    assert r.general_interest == Decimal("5008.22")
    assert len(r.intervals) == 2
    assert r.intervals[0].days == 182
    assert r.intervals[1].days == 184


def test_lpr_multiple():
    """一年期 LPR 3.85% 的 1.5 倍，计息 31 天。

    100000 × (3.85% × 1.5) ÷ 365 × 31 = 5775 ÷ 365 × 31 = 490.48
    """
    c = case()
    cl = claim(principal="100000", segments=[seg("2020-05-01", None, lpr_mult="1.5")], interest_start="2020-05-01")
    r = compute_claim(c, cl, date(2020, 5, 31), LPR)
    assert r.general_interest == Decimal("490.48")
    assert r.intervals[0].annual_rate == D("0.05775")


def test_lpr_change_splits_interval():
    """LPR 在计息期内变动，应自动切分为两段。"""
    c = case()
    cl = claim(principal="100000", segments=[seg("2023-06-01", None, lpr_mult="1")], interest_start="2023-06-01")
    r = compute_claim(c, cl, date(2023, 6, 30), LPR)
    # 6/1-6/19 用 3.85%，6/20-6/30 用 3.55%
    assert len(r.intervals) == 2
    assert r.intervals[0].annual_rate == D("0.0385")
    assert r.intervals[1].annual_rate == D("0.0355")


def test_double_interest_next_day():
    """加倍部分债务利息：本金 10 万，届满 2024-01-10，次日 01-11 起算，至 01-20（10 天）。

    100000 × 0.000175 × 10 = 175.00
    """
    c = case(expiry="2024-01-10")
    cl = claim(principal="100000")
    r = compute_claim(c, cl, date(2024, 1, 20), LPR)
    assert r.double_interest == Decimal("175.00")
    assert r.general_interest == Decimal("0")


def test_double_interest_expiry_day_rule():
    """起算口径改为"届满之日"后，多算 1 天。

    100000 × 0.000175 × 11 = 192.50
    """
    c = case(expiry="2024-01-10")
    cl = claim(principal="100000")
    params = EngineParams(double_start_rule=START_EXPIRY_DAY)
    r = compute_claim(c, cl, date(2024, 1, 20), LPR, params)
    assert r.double_interest == Decimal("192.50")


def test_double_interest_base_excludes_general_interest():
    """加倍部分基数只是本金，不含一般债务利息（法释〔2014〕8 号第 1 条）。"""
    c = case(expiry="2024-01-01")
    cl = claim(principal="100000", segments=[seg("2024-01-01", None, "0.06")], interest_start="2024-01-01")
    r = compute_claim(c, cl, date(2024, 12, 31), LPR)
    for interval in r.intervals:
        if interval.double_interest > 0:
            assert interval.double_base == Decimal("100000.00")


def test_payment_allocation_and_reaccrual():
    """清偿 1000 元后按费用→一般利息→本金抵充，并按新本金重新计息。

    1/1-3/1（61 天）：10000 × 6% ÷ 365 × 61 = 100.27
    抵充：一般利息 100.27，本金 899.73 → 剩余本金 9100.27
    3/2-3/31（30 天）：9100.27 × 6% ÷ 365 × 30 = 44.88
    一般利息合计 145.15，剩余债权 9100.27 + 44.88 = 9145.15
    """
    c = case()
    cl = claim(
        principal="10000",
        segments=[seg("2024-01-01", None, "0.06")],
        interest_start="2024-01-01",
        payments=[pay("2024-03-01", "1000", "seizure")],
    )
    r = compute_claim(c, cl, date(2024, 3, 31), LPR)
    assert r.general_interest == Decimal("145.15")
    assert r.total_paid == Decimal("1000.00")
    assert r.outstanding_principal == Decimal("9100.27")
    assert r.outstanding_general_interest == Decimal("44.88")
    assert r.total_outstanding == Decimal("9145.15")
    app = r.applications[0]
    assert app.to_general_interest == Decimal("100.27")
    assert app.to_principal == Decimal("899.73")


def test_multiple_payments_with_double_interest():
    """分次扣划：每次扣划后，加倍部分基数随剩余本金下降。"""
    c = case(expiry="2024-01-10")
    cl = claim(principal="100000", payments=[pay("2024-01-20", "20000", "seizure")])
    r = compute_claim(c, cl, date(2024, 1, 31), LPR)
    # 1/11-1/20：10 天 × 100000 × 0.000175 = 175.00
    # 1/21-1/31：11 天 × 80000 × 0.000175 = 154.00
    assert r.double_interest == Decimal("329.00")
    assert r.outstanding_principal == Decimal("80000.00")


def test_payment_after_cutoff_ignored():
    c = case()
    cl = claim(principal="1000", payments=[pay("2024-12-31", "500")])
    r = compute_claim(c, cl, date(2024, 6, 30), LPR)
    assert r.total_paid == Decimal("0")
    assert any("截止日之后" in w for w in r.warnings)


def test_missing_rate_warns():
    c = case()
    cl = claim(principal="1000", segments=[seg("2024-01-01", "2024-03-31", "0.06")], interest_start="2024-01-01")
    r = compute_claim(c, cl, date(2024, 6, 30), LPR)
    assert any("未配置适用利率分段" in w for w in r.warnings)


def test_float_amount_rejected():
    from app.core.money import D

    with pytest.raises(TypeError):
        D(0.1)


def test_intervals_cover_period_without_overlap():
    c = case(expiry="2024-02-01")
    cl = claim(principal="50000", segments=[seg("2024-01-01", None, "0.05")], interest_start="2024-01-01")
    r = compute_claim(c, cl, date(2024, 3, 31), LPR)
    days = sum(i.days for i in r.intervals)
    assert days == (date(2024, 3, 31) - date(2024, 1, 1)).days + 1
    for prev, nxt in zip(r.intervals, r.intervals[1:]):
        assert (nxt.start - prev.end).days == 1


def test_interest_base_fixed_option():
    """约定以原始本金为计息基数时，清偿不降低计息基数。"""
    c = case()
    cl = claim(
        principal="10000",
        segments=[seg("2024-01-01", None, "0.06")],
        interest_start="2024-01-01",
        payments=[pay("2024-03-01", "5000")],
        interest_base_fixed=True,
    )
    r = compute_claim(c, cl, date(2024, 3, 31), LPR)
    # 全程 91 天均以 10000 为基数：10000 × 6% ÷ 365 × 91 = 149.59
    assert r.general_interest == Decimal("149.59")


def test_double_base_fixed_interest_excludes_new_general_interest():
    """开启加倍基数含固定利息时，只包含判决固定利息余额，绝不把新增一般利息滚入产生复利。"""
    c = case(expiry="2024-01-01")
    cl = claim(
        principal="100000",
        fixed_interest="5000",
        segments=[seg("2024-01-01", "2024-06-30", "0.06"), seg("2024-07-01", None, "0.06")],
        interest_start="2024-01-01",
    )
    params = EngineParams(double_base_includes_fixed_interest=True)
    r = compute_claim(c, cl, date(2024, 12, 31), LPR, params)
    for iv in r.intervals:
        if iv.double_interest > 0:
            # 基数应恒为 100000 + 5000 = 105000，不能混入上半年新产生的一般利息
            assert iv.double_base == Decimal("105000.00")


def test_five_year_lpr_term():
    """支持按五年期以上 LPR 计息。"""
    from app.core.models import RateSegment

    lpr_5y = LprTable([LprEntry(date(2024, 2, 20), D("0.0345"), D("0.0395"))])
    c = case()
    cl = claim(
        principal="100000",
        segments=[RateSegment(start=date(2024, 3, 1), lpr_multiple=D("1"), lpr_term="5y")],
        interest_start="2024-03-01",
    )
    r = compute_claim(c, cl, date(2024, 3, 31), lpr_5y)
    # 100000 × 3.95% ÷ 365 × 31 = 335.48
    assert r.intervals[0].annual_rate == D("0.0395")
    assert r.general_interest == Decimal("335.48")


def test_open_ended_segment_transitions_to_newer_segment():
    """前一段截止日留空时，到达下一分段起算日应自动切换至新分段利率。"""
    c = case()
    cl = claim(
        principal="100000",
        segments=[seg("2024-01-01", None, "0.06"), seg("2024-07-01", None, "0.04")],
        interest_start="2024-01-01",
    )
    r = compute_claim(c, cl, date(2024, 12, 31), LPR)
    assert len(r.intervals) == 2
    assert r.intervals[0].annual_rate == D("0.06")
    assert r.intervals[1].annual_rate == D("0.04")
    assert not any("重叠" in w for w in r.warnings)


def test_explicit_overlapping_segments_warn():
    """两段均填写了截止日且发生重叠时应给出告警。"""
    c = case()
    cl = claim(
        principal="100000",
        segments=[seg("2024-01-01", "2024-08-31", "0.06"), seg("2024-07-01", "2024-12-31", "0.04")],
        interest_start="2024-01-01",
    )
    r = compute_claim(c, cl, date(2024, 12, 31), LPR)
    assert any("重叠" in w for w in r.warnings)
