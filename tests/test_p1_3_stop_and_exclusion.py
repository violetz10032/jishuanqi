"""P1-3 停止计息区间与全部利息停止日验收及回归测试。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.interest import LprTable
from app.core.models import Claim, ExclusionPeriod
from app.core.settlement import compute_claim

from helpers import case, claim, seg


def test_p1_3_double_exclusion_matches_acceptance_value():
    """验收：本金 10000，生效日 2015-06-30，履行期 3 日，截止 2015-09-01。

    无排除 → 105.00；排除 2015-08-01 至 2015-08-10（闭区间 10 天）→ 87.50。
    """
    c = case(effective="2015-06-30", perform_days=3)
    cutoff = date(2015, 9, 1)

    r_no_ex = compute_claim(c, claim(principal="10000"), cutoff, LprTable([]))
    assert r_no_ex.double_interest == Decimal("105.00")

    cl_ex = Claim(
        id="CL-EX",
        creditor="甲",
        principal=Decimal("10000"),
        double_exclusions=[ExclusionPeriod(start=date(2015, 8, 1), end=date(2015, 8, 10), reason="中止执行")],
    )
    r_ex = compute_claim(c, cl_ex, cutoff, LprTable([]))
    assert r_ex.double_interest == Decimal("87.50")


def test_p1_3_exclusion_does_not_affect_general_interest():
    """加倍利息排除期间，一般债务利息正常计息。"""
    c = case(effective="2015-06-30", perform_days=3)
    cutoff = date(2015, 9, 1)
    cl_plain = claim(
        principal="10000",
        interest_start="2015-07-04",
        segments=[seg("2015-07-04", None, "0.06")],
    )
    cl_ex = Claim(
        id="CL-EX2",
        creditor="甲",
        principal=Decimal("10000"),
        interest_start=date(2015, 7, 4),
        rate_segments=[seg("2015-07-04", None, "0.06")],
        double_exclusions=[ExclusionPeriod(start=date(2015, 8, 1), end=date(2015, 8, 10), reason="暂缓执行")],
    )
    r_plain = compute_claim(c, cl_plain, cutoff, LprTable([]))
    r_ex = compute_claim(c, cl_ex, cutoff, LprTable([]))
    assert r_ex.general_interest == r_plain.general_interest
    assert r_ex.double_interest == Decimal("87.50")


def test_p1_3_interest_stop_date_is_exclusive_per_a1():
    """口径 A1：全部利息停止日不含当日，自停止日起同时停止一般利息与加倍利息。"""
    c = case(effective="2015-06-30", perform_days=3)
    cutoff = date(2015, 9, 1)
    # 2015-07-04 至 2015-07-31 共 28 天；停止日 2015-08-01 当日不计息
    cl_stop = Claim(
        id="CL-STOP",
        creditor="甲",
        principal=Decimal("10000"),
        interest_start=date(2015, 7, 4),
        rate_segments=[seg("2015-07-04", None, "0.06")],
        interest_stop_date=date(2015, 8, 1),
    )
    r = compute_claim(c, cl_stop, cutoff, LprTable([]))
    assert r.double_interest == Decimal("49.00")  # 28 * 1.75
    assert r.general_interest == Decimal("46.03")  # 10000 * 0.06 / 365 * 28 = 46.0273... -> 46.03


def test_p1_3_old_claim_json_backward_compatible_and_validation():
    old = Claim.from_dict({"id": "OLD-1", "creditor": "旧债权", "principal": "1000"})
    assert old.double_exclusions == []
    assert old.interest_stop_date is None

    roundtrip = Claim.from_dict(
        Claim(
            id="NEW-1",
            creditor="新债权",
            principal=Decimal("1000"),
            double_exclusions=[ExclusionPeriod(start=date(2025, 1, 1), end=date(2025, 1, 5), reason="中止")],
            interest_stop_date=date(2025, 6, 1),
        ).to_dict()
    )
    assert len(roundtrip.double_exclusions) == 1
    assert roundtrip.double_exclusions[0].reason == "中止"
    assert roundtrip.interest_stop_date == date(2025, 6, 1)

    with pytest.raises(ValueError):
        ExclusionPeriod(start=date(2025, 5, 10), end=date(2025, 5, 1))
