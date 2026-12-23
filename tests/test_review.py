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
