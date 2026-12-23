"""分配引擎测试。"""

from __future__ import annotations

from decimal import Decimal

from app.core.distribution import (
    MODE_CUSTOM,
    MODE_PROPORTIONAL,
    MODE_SEQUENTIAL,
    DistributionRequest,
    distribute,
)
from app.core.money import D

from helpers import claim_result


def test_proportional_splits_evenly_with_remainder():
    """100 元在三个 1000 元债权间均分：33.34 / 33.33 / 33.33。"""
    results = [claim_result("a", "甲", "1000"), claim_result("b", "乙", "1000"), claim_result("c", "丙", "1000")]
    req = DistributionRequest(amount=D("100"), mode=MODE_PROPORTIONAL)
    out = distribute(results, req)
    amounts = [l.total for l in out.lines]
    assert amounts == [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")]
    assert out.allocated_total == Decimal("100.00")
    assert out.unallocated == Decimal("0.00")


def test_proportional_never_exceeds_claim():
    results = [claim_result("a", "甲", "50"), claim_result("b", "乙", "1000")]
    req = DistributionRequest(amount=D("100"), mode=MODE_PROPORTIONAL)
    out = distribute(results, req)
    for line in out.lines:
        assert line.total <= line.remaining_before
    assert out.allocated_total == Decimal("100.00")


def test_execution_fee_deducted_first():
    results = [claim_result("a", "甲", "1000")]
    req = DistributionRequest(amount=D("1000"), execution_fee=D("50"), mode=MODE_PROPORTIONAL)
    out = distribute(results, req)
    assert out.distributable == Decimal("950.00")
    assert out.lines[0].total == Decimal("950.00")


def test_sequential_by_measure_date():
    """按执行措施先后受偿：先查封的优先，剩余不足时后者不得。"""
    results = [
        claim_result("c", "丙", "1000", measure="2024-03-01"),
        claim_result("a", "甲", "600", measure="2024-01-01"),
        claim_result("b", "乙", "1000", measure="2024-02-01"),
    ]
    req = DistributionRequest(amount=D("800"), mode=MODE_SEQUENTIAL)
    out = distribute(results, req)
    paid = {l.claim_id: l.total for l in out.lines}
    assert paid["a"] == Decimal("600.00")
    assert paid["b"] == Decimal("200.00")
    assert paid["c"] == Decimal("0.00")


def test_priority_tiers_order():
    """顺位 20 的建设工程价款先于顺位 40 的抵押权受偿。"""
    results = [
        claim_result("m", "银行", "80000", priority="mortgage", secured="50000"),
        claim_result("k", "施工单位", "30000", priority="construction", secured="30000"),
        claim_result("o", "普通债权人", "100000"),
    ]
    ranks = {"construction": 20, "mortgage": 40, "none": 100}
    req = DistributionRequest(amount=D("60000"), rank_map=ranks)
    out = distribute(results, req, rank_of=lambda t: ranks.get(t, 100))
    paid = {l.claim_id: l.total for l in out.lines}
    assert paid["k"] == Decimal("30000.00")
    assert paid["m"] == Decimal("30000.00")
    assert paid["o"] == Decimal("0.00")
    assert out.allocated_total == Decimal("60000.00")


def test_priority_same_tier_prorated():
    """同一顺位多个抵押权人，款项不足时按比例。"""
    results = [
        claim_result("m1", "银行A", "60000", priority="mortgage", secured="60000"),
        claim_result("m2", "银行B", "40000", priority="mortgage", secured="40000"),
    ]
    ranks = {"mortgage": 40, "none": 100}
    req = DistributionRequest(amount=D("50000"), rank_map=ranks)
    out = distribute(results, req, rank_of=lambda t: ranks.get(t, 100))
    paid = {l.claim_id: l.total for l in out.lines}
    assert paid["m1"] == Decimal("30000.00")
    assert paid["m2"] == Decimal("20000.00")


def test_custom_percentage():
    results = [claim_result("a", "甲", "1000"), claim_result("b", "乙", "1000")]
    req = DistributionRequest(
        amount=D("1000"),
        mode=MODE_CUSTOM,
        custom_weights={"a": D("70"), "b": D("30")},
        custom_is_percentage=True,
    )
    out = distribute(results, req)
    paid = {l.claim_id: l.total for l in out.lines}
    assert paid["a"] == Decimal("700.00")
    assert paid["b"] == Decimal("300.00")


def test_unallocated_when_funds_exceed_debt():
    results = [claim_result("a", "甲", "100")]
    req = DistributionRequest(amount=D("100000"))
    out = distribute(results, req)
    assert out.lines[0].total == Decimal("100.00")
    assert out.unallocated == Decimal("99900.00")


def test_fee_exceeds_amount_flagged():
    results = [claim_result("a", "甲", "1000")]
    req = DistributionRequest(amount=D("100"), execution_fee=D("200"))
    out = distribute(results, req)
    assert out.distributable == Decimal("0.00")
    assert out.execution_fee_overflow is True


def test_remaining_after_computed():
    results = [claim_result("a", "甲", "1000")]
    req = DistributionRequest(amount=D("300"))
    out = distribute(results, req)
    assert out.lines[0].remaining_after == Decimal("700.00")


def test_all_locations_sum_to_distributable():
    results = [
        claim_result("a", "甲", "3333.33"),
        claim_result("b", "乙", "1111.11"),
        claim_result("c", "丙", "777.77"),
    ]
    req = DistributionRequest(amount=D("1234.56"), execution_fee=D("34.56"))
    out = distribute(results, req)
    assert out.allocated_total == out.distributable == Decimal("1200.00")
    assert sum((l.total for l in out.lines), Decimal("0")) == Decimal("1200.00")


def test_custom_priority_rank_overrides_type_rank():
    """同为抵押权时，人工指定顺位（如第一顺位 38、第二顺位 39）应分梯次受偿。"""
    m1 = claim_result("m1", "一顺位银行", "50000", priority="mortgage", secured="50000")
    m1.priority_rank = 38
    m2 = claim_result("m2", "二顺位银行", "50000", priority="mortgage", secured="50000")
    m2.priority_rank = 39
    req = DistributionRequest(amount=D("60000"), rank_map={"mortgage": 40, "none": 100})
    out = distribute([m2, m1], req)
    paid = {l.claim_id: l.total for l in out.lines}
    assert paid["m1"] == Decimal("50000.00")
    assert paid["m2"] == Decimal("10000.00")


def test_custom_distribution_under_allocated_warns():
    """自定义金额合计小于可分配金额（如 80 < 100）时应正确触发未分配警告。"""
    results = [claim_result("a", "甲", "100"), claim_result("b", "乙", "100")]
    req = DistributionRequest(
        amount=D("100"),
        mode=MODE_CUSTOM,
        custom_weights={"a": D("50"), "b": D("30")},
        custom_is_percentage=False,
    )
    out = distribute(results, req)
    assert out.allocated_total == Decimal("80.00")
    assert out.unallocated == Decimal("20.00")
    assert any("自定义分配金额合计小于可分配金额" in w for w in out.warnings)


def test_tie_sequence_distributes_all_cents_when_some_capped():
    """按案件顺序补尾差时，即使部分债权触顶且余分较多也应多轮补齐至严格闭合。"""
    from app.core.distribution import TIE_SEQUENCE, _apply_tie_break

    # 3 笔债权权重相同，pool=10.00，但第 1 笔 cap 仅为 3.33，第 2 笔 cap 为 3.33，第 3 笔 cap 为 10.00
    parts = _apply_tie_break(
        D("10.00"),
        [D("100"), D("100"), D("100")],
        TIE_SEQUENCE,
        caps=[D("3.33"), D("3.33"), D("10.00")],
    )
    assert sum(parts, Decimal("0")) == Decimal("10.00")
    assert parts == [Decimal("3.33"), Decimal("3.33"), Decimal("3.34")]
