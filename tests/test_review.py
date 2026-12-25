"""复核模块测试。"""

from __future__ import annotations

from app.core.distribution import DistributionRequest, distribute
from app.core.review import run_review

from helpers import claim_result


def test_clean_result_passes():
    results = [claim_result("a", "甲", "1000")]
    report = run_review(results, None, None, {})
    assert report.passed
    assert any(i.code == "ALL_PASS" for i in report.items)


def test_claim_total_mismatch_detected():
    r = claim_result("a", "甲", "1000")
    r.general_interest = r.general_interest + 100  # 人为制造勾稽差异
    report = run_review([r], None, None, {})
    assert not report.passed
    assert any(i.code == "CLAIM_TOTAL_MISMATCH" for i in report.errors)


def test_duplicate_claim_detected():
    results = [claim_result("a", "甲", "100"), claim_result("a", "甲", "100")]
    report = run_review(results, None, None, {})
    assert any(i.code == "DUPLICATE_CLAIM" for i in report.errors)


def test_priority_not_settled_is_error():
    results = [claim_result("m", "银行", "1000", priority="mortgage", secured="1000")]
    req = DistributionRequest(amount=1000, settle_priority_first=False)
    out = distribute(results, req, rank_of=lambda t: 40 if t == "mortgage" else 100)
    report = run_review(results, out, None, {})
    assert any(i.code == "PRIORITY_NOT_SETTLED" for i in report.errors)


def test_fee_overflow_is_error():
    results = [claim_result("a", "甲", "1000")]
    req = DistributionRequest(amount=100, execution_fee=200)
    out = distribute(results, req)
    report = run_review(results, out, None, {})
    assert any(i.code == "FEE_OVER_AMOUNT" for i in report.errors)


def test_unallocated_warns():
    results = [claim_result("a", "甲", "100")]
    out = distribute(results, DistributionRequest(amount=1000))
    report = run_review(results, out, None, {})
    assert any(i.code == "UNALLOCATED" and i.level == "warning" for i in report.items)


def test_claim_missing_from_distribution():
    results = [claim_result("a", "甲", "100"), claim_result("b", "乙", "100")]
    out = distribute(results, DistributionRequest(amount=100))
    req = out.request
    # 人为删掉一条，模拟遗漏
    out.lines = [l for l in out.lines if l.claim_id == "a"]
    report = run_review(results, out, None, {})
    assert any(i.code == "CLAIM_NOT_IN_DISTRIBUTION" for i in report.errors)


def test_zero_principal_priority_or_sequential_not_flagged_as_basis_zero():
    """本金已清偿、仅剩利息时，优先受偿或顺序受偿不应被误报 BASIS_ZERO 错误。"""
    from decimal import Decimal
    from app.core.distribution import MODE_SEQUENTIAL

    r = claim_result("a", "甲", "0", priority="mortgage", secured="500")
    r.general_interest = Decimal("500")
    r.total_claim = Decimal("500")
    r.outstanding_general_interest = Decimal("500")
    out = distribute([r], DistributionRequest(amount=500, mode=MODE_SEQUENTIAL), rank_of=lambda t: 40)
    report = run_review([r], out, None, {})
    assert report.passed
    assert not any(i.code == "BASIS_ZERO" for i in report.items)


def test_mixed_debtors_blocks_formal_export():
    """同批次存在多个不同被执行人且未录入经确认的责任关系时，必须阻断正式导出（P0 第二阶段）。"""
    results = [claim_result("a", "甲", "100")]
    report = run_review(results, None, None, {"debtors": ["张三", "李四"]})
    assert any(i.code == "MIXED_DEBTORS" and i.level == "blocker" for i in report.items)
    assert not report.formal_ready
    assert report.passed, "多被执行人未确认属于阻断，不是计算错误"


def test_mixed_debtors_with_confirmed_sole_relations_not_blocked():
    """经人工确认的「单独承担责任」关系覆盖全部被执行人后，不再报 MIXED_DEBTORS。"""
    from app.core.models import LiabilityRelation

    results = [claim_result("a", "甲", "100"), claim_result("b", "乙", "100")]
    rel = LiabilityRelation(
        id="L1",
        liability_type="sole",
        debtors=["张三", "李四"],
        basis="（2025）执1号、执2号",
        verified=True,
    )
    report = run_review(results, None, None, {"debtors": ["张三", "李四"]}, liabilities=[rel])
    assert not any(i.code in ("MIXED_DEBTORS", "LIABILITY_UNCOVERED", "LIABILITY_UNVERIFIED") for i in report.items)
