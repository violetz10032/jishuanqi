"""P1-2 分段舍入验收与回归测试。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.interest import LprEntry, LprTable
from app.core.money import D
from app.core.settlement import compute_claim

from helpers import case, claim, pay, seg


def test_p1_2_double_interest_invariant_across_lpr_and_rate_splits():
    """验收：本金 10001，生效日 2015-06-30，履行期 3 日，截止 2015-09-01。

    加倍利息恒为 105.01，不因 LPR 或利率分段切点而改变；明细各行之和严格等于合计。
    """
    c = case(effective="2015-06-30", perform_days=3)
    cutoff = date(2015, 9, 1)

    # 1) 无任何切点
    cl_plain = claim(principal="10001")
    r_plain = compute_claim(c, cl_plain, cutoff, LprTable([]))
    assert r_plain.double_interest == Decimal("105.01")
    assert sum((i.double_interest for i in r_plain.intervals), Decimal("0")) == r_plain.double_interest

    # 2) 大量 LPR 变动切点 + 多段利率切点
    lpr_many = LprTable(
        [LprEntry(date(2015, 7, d), D("0.04")) for d in (5, 9, 13, 17, 21, 25, 29)]
        + [LprEntry(date(2015, 8, d), D("0.039")) for d in (3, 7, 11, 15, 19, 23, 27)]
    )
    cl_split = claim(
        principal="10001",
        interest_start="2015-07-04",
        segments=[
            seg("2015-07-04", "2015-07-15", "0.06"),
            seg("2015-07-16", "2015-08-05", "0.05"),
            seg("2015-08-06", "2015-09-01", "0.045"),
        ],
    )
    r_split = compute_claim(c, cl_split, cutoff, lpr_many)
    assert len(r_split.intervals) > 10
    assert r_split.double_interest == Decimal("105.01")
    assert sum((i.double_interest for i in r_split.intervals), Decimal("0")) == r_split.double_interest
    assert sum((i.general_interest for i in r_split.intervals), Decimal("0")) == r_split.general_interest

    # 3) 中途出现 0 元清偿不触发舍入
    cl_zero_pay = claim(principal="10001", payments=[pay("2015-07-20", "0"), pay("2015-08-10", "0")])
    r_zero = compute_claim(c, cl_zero_pay, cutoff, lpr_many)
    assert r_zero.double_interest == Decimal("105.01")
    assert sum((i.double_interest for i in r_zero.intervals), Decimal("0")) == r_zero.double_interest


def test_p1_2_positive_payment_settles_batch_before_continuing():
    """发生正金额清偿时，在该清偿日统一舍入，且明细行之和严格等于合计。"""
    c = case(effective="2015-06-30", perform_days=3)
    cl = claim(
        principal="10001",
        payments=[pay("2015-08-01", "5000", "seizure")],
    )
    lpr = LprTable([LprEntry(date(2015, 7, 15), D("0.04")), LprEntry(date(2015, 8, 15), D("0.039"))])
    r = compute_claim(c, cl, date(2015, 9, 1), lpr)
    assert sum((i.double_interest for i in r.intervals), Decimal("0")) == r.double_interest
    assert sum((i.general_interest for i in r.intervals), Decimal("0")) == r.general_interest
    assert r.outstanding_double_interest + r.applications[0].to_double_interest == r.double_interest
