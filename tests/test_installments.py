"""分期履行与加倍部分债务利息不计息期间测试。

依据：
- 法释〔2014〕8 号第 2 条：分期履行的，加倍部分债务利息自每次履行期间届满之日起计算；
- 第 3 条：计算至履行完毕/划拨之日；
- 不计息期间须经核实后方可扣除，未核实的一律披露而不自动少算。
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from app.core.interest import LprTable
from app.core.models import Case
from app.core.settlement import compute_claim

from helpers import case, claim, exclusion, installment, pay

CUTOFF = date(2024, 3, 31)


def _run(cl, cutoff: date = CUTOFF):
    c = case(cid="c1", claims=[cl])
    return compute_claim(c, cl, cutoff, LprTable([]))


def test_installments_accrue_from_each_due_date():
    """两期各 5 万，分别自 2024-02-01、2024-03-01 起算，共 91 天。"""
    cl = claim(
        principal="100000",
        installments=[installment("2024-01-31", "50000"), installment("2024-02-29", "50000")],
    )
    r = _run(cl)
    # 50000 × 0.000175 × (60 + 31) = 796.25
    assert r.double_interest == Decimal("796.25")


def test_installments_are_not_uniform_expiry():
    """统一届满日会把未到期部分提前计息，按期起算的结果必须不同且可追溯。"""
    cl_installments = claim(
        principal="100000",
        installments=[installment("2024-01-31", "50000"), installment("2024-02-29", "50000")],
    )
    cl_single = claim(principal="100000")
    c_single = case(cid="c2", expiry="2024-01-31", claims=[cl_single])
    single = compute_claim(c_single, cl_single, CUTOFF, LprTable([]))
    per_installment = _run(cl_installments)
    # 分期：第二期 3/1 才起算，不能按整案 2/1 起算
    assert per_installment.double_interest == Decimal("796.25")
    assert single.double_interest == Decimal("1050.00")
    assert per_installment.double_interest != single.double_interest


def test_payment_reduces_earliest_installment_first():
    cl = claim(
        principal="100000",
        installments=[installment("2024-01-31", "50000"), installment("2024-02-29", "50000")],
        payments=[pay("2024-03-01", "30000", "seizure")],
    )
    r = _run(cl)
    assert r.outstanding_principal == Decimal("70000")
    # 2/1-2/29：50000×0.000175×29 = 253.75
    # 3/1：100000×0.000175×1 = 17.50
    # 3/2-3/31：70000×0.000175×30 = 367.50
    assert r.double_interest == Decimal("638.75")


def test_installment_total_mismatch_warns():
    cl = claim(principal="100000", installments=[installment("2024-01-31", "60000")])
    r = _run(cl)
    assert any("少于本金" in w for w in r.warnings)
    # 未覆盖的 4 万没有整案届满日，不计加倍利息（不臆造起算日）
    assert r.double_interest == Decimal("630.00")  # 60000×0.000175×60


def test_exclusion_period_deducted_when_confirmed():
    cl = claim(principal="100000", exclusions=[exclusion("2024-03-01", "2024-03-10", "suspension")])
    c = case(cid="c1", expiry="2024-01-31", claims=[cl])
    r = compute_claim(c, cl, CUTOFF, LprTable([]))
    # 60 天 - 10 天 = 50 天：100000×0.000175×50 = 875.00
    assert r.double_interest == Decimal("875.00")
    assert sum(i.excluded_days for i in r.intervals) == 10


def test_exclusion_open_ended_counts_to_cutoff():
    cl = claim(principal="100000", exclusions=[exclusion("2024-03-01", None, "bankruptcy")])
    c = case(cid="c1", expiry="2024-01-31", claims=[cl])
    r = compute_claim(c, cl, CUTOFF, LprTable([]))
    # 2 月 29 天：100000×0.000175×29 = 507.50
    assert r.double_interest == Decimal("507.50")
    assert sum(i.excluded_days for i in r.intervals) == 31


def test_unconfirmed_exclusion_is_disclosed_not_deducted():
    cl = claim(
        principal="100000",
        exclusions=[exclusion("2024-03-01", "2024-03-10", "settlement", review="pending")],
    )
    c = case(cid="c1", expiry="2024-01-31", claims=[cl])
    r = compute_claim(c, cl, CUTOFF, LprTable([]))
    assert r.double_interest == Decimal("1050.00")
    assert any("未予扣除" in w for w in r.warnings)


def test_rejected_exclusion_is_not_deducted():
    cl = claim(
        principal="100000",
        exclusions=[exclusion("2024-03-01", "2024-03-10", "other", review="rejected")],
    )
    c = case(cid="c1", expiry="2024-01-31", claims=[cl])
    r = compute_claim(c, cl, CUTOFF, LprTable([]))
    assert r.double_interest == Decimal("1050.00")


def test_installments_and_exclusion_together():
    """两期分期 + 3 月全月不计息：仅第一期在 2 月计 29 天。"""
    cl = claim(
        principal="100000",
        installments=[installment("2024-01-31", "50000"), installment("2024-02-29", "50000")],
        exclusions=[exclusion("2024-03-01", "2024-03-31", "bankruptcy")],
    )
    r = _run(cl)
    assert r.double_interest == Decimal("253.75")  # 50000×0.000175×29
    assert sum(i.excluded_days for i in r.intervals) == 31


def test_installments_and_exclusions_roundtrip():
    cl = claim(
        principal="100000",
        installments=[installment("2024-01-31", "50000")],
        exclusions=[exclusion("2024-03-01", "2024-03-10", "suspension")],
    )
    c = case(cid="c1", claims=[cl])
    restored = Case.from_dict(json.loads(json.dumps(c.to_dict(), ensure_ascii=False)))
    assert restored.claims[0].installments[0].amount == Decimal("50000")
    assert restored.claims[0].installments[0].due_date == date(2024, 1, 31)
    assert restored.claims[0].double_exclusions[0].exclusion_type == "suspension"
    assert restored.claims[0].double_exclusions[0].review_status == "confirmed"
