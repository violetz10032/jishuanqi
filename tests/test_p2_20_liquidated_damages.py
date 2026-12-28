"""P2-20：违约金计入加倍部分债务利息基数区分（内部办案参考）回归测试。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from docx import Document

from app.core.distribution import BASIS_MONEY_DEBT, MODE_PROPORTIONAL, DistributionRequest, distribute
from app.core.interest import LprTable
from app.core.models import Claim, Payment, RateSegment
from app.core.review import run_review
from app.core.settlement import ClaimResult, EngineParams, compute_claim
from app.rules.engine import RuleSet, build_facts
from app.service import run_workflow, write_reports

from helpers import case


def test_fixed_penalty_included_in_double_base_and_payment_reduces_it():
    """固定数额违约金计入加倍利息基数；清偿冲抵后加倍基数随之下降且账目严格闭合。"""
    c = case(expiry="2025-01-01")
    cl = Claim(
        id="cl1",
        creditor="甲",
        principal=Decimal("100000"),
        fixed_penalty=Decimal("20000"),
    )
    res = compute_claim(c, cl, date(2025, 4, 11), LprTable([]))
    assert res.intervals[-1].double_base == Decimal("120000.00")
    assert res.double_interest == Decimal("2100.00")  # 120000 * 0.000175 * 100
    assert res.fixed_penalty_in == Decimal("20000.00")
    assert res.total_claim == Decimal("122100.00")
    assert res.total_outstanding == Decimal("122100.00")
    assert any("内部办案参考" in w for w in res.warnings)

    # 先还 110000（默认顺序：费用→一般利息→本金100000→固定违约金10000→加倍利息）
    cl_paid = Claim(
        id="cl2",
        creditor="甲",
        principal=Decimal("100000"),
        fixed_penalty=Decimal("20000"),
        payments=[Payment(date=date(2025, 1, 11), amount=Decimal("110000"))],
    )
    r_paid = compute_claim(c, cl_paid, date(2025, 4, 11), LprTable([]))
    assert r_paid.intervals[0].double_base == Decimal("120000.00")
    assert r_paid.intervals[1].double_base == Decimal("10000.00")
    assert r_paid.outstanding_principal == Decimal("0.00")
    assert r_paid.outstanding_fixed_penalty == Decimal("10000.00")
    assert r_paid.total_claim - r_paid.total_paid == r_paid.total_outstanding

    rep = run_review([r_paid], cases=[c])
    codes = {i.code for i in rep.items}
    assert "CLAIM_TOTAL_MISMATCH" not in codes
    assert "CLAIM_BALANCE_MISMATCH" not in codes


def test_continuous_penalty_excluded_from_double_base_even_with_fixed_interest_flag():
    """静态连续违约金及 RateSegment(is_continuous_penalty=True) 动态违约金均不计入加倍基数，
    但计入债权总额、剩余余额及第一段金钱债务基数。
    """
    c = case(expiry="2025-01-01")
    cl = Claim(
        id="cl1",
        creditor="乙",
        principal=Decimal("100000"),
        continuous_penalty=Decimal("20000"),
        interest_start=date(2025, 1, 2),
        rate_segments=[
            RateSegment(
                start=date(2025, 1, 2),
                annual_rate=Decimal("0.0365"),
                label="连续违约金",
                is_continuous_penalty=True,
            )
        ],
    )
    res = compute_claim(
        c,
        cl,
        date(2025, 4, 11),
        LprTable([]),
        EngineParams(day_basis=365, double_base_includes_fixed_interest=True),
    )
    assert res.intervals[-1].double_base == Decimal("100000.00")
    assert res.double_interest == Decimal("1750.00")
    assert res.general_interest == Decimal("0.00")
    # 动态连续违约金：100000 * 0.0365 / 365 * 100 = 1000.00
    assert res.continuous_penalty == Decimal("21000.00")
    assert res.outstanding_continuous_penalty == Decimal("21000.00")
    assert res.total_claim == Decimal("122750.00")
    assert res.total_outstanding == Decimal("122750.00")

    dist = distribute([res], DistributionRequest(amount=Decimal("50000"), basis=BASIS_MONEY_DEBT))
    assert dist.lines[0].money_debt_before == Decimal("121000.00")
    assert dist.lines[0].double_interest_before == Decimal("1750.00")


def test_r13_internal_reference_and_serialization_compat(tmp_path):
    """R-13 为内部办案参考且不进入正式方案法律依据；旧序列化数据向后兼容。"""
    cl = Claim(id="cl1", creditor="甲", principal=Decimal("50000"), fixed_penalty=Decimal("10000"))
    c = case(expiry="2025-01-01", claims=[cl])
    rs = RuleSet.load()
    assert build_facts([c])["has_liquidated_damages"] is True
    r13 = next(r for r in rs.rules if r.id == "R-13")
    assert r13.authority == "internal_reference"
    assert r13.legal_basis == []
    assert any("第20条" in b.article for b in r13.reference_basis)

    wf = run_workflow(
        cases=[c],
        cutoff=date(2025, 4, 11),
        lpr=LprTable([]),
        rule_set=rs,
        request=DistributionRequest(amount=Decimal("20000"), mode=MODE_PROPORTIONAL),
    )
    assert next(e for e in wf.evaluations if e.rule.id == "R-13").status == "applicable"
    paths = write_reports(wf.snapshot, tmp_path, debtor="李四", prefix="p220")
    doc_text = "\n".join(p.text for p in Document(str(paths["word"])).paragraphs)
    assert "法〔执〕明传〔2026〕3号" not in doc_text
    assert "第20条" not in doc_text
    assert "法〔执〕明传〔2026〕3号".encode("utf-8") not in paths["pdf"].read_bytes()

    # 往返与旧数据兼容
    d = cl.to_dict()
    assert Claim.from_dict(d).fixed_penalty == Decimal("10000")
    legacy_claim = {k: v for k, v in d.items() if k not in ("fixed_penalty", "continuous_penalty")}
    assert Claim.from_dict(legacy_claim).fixed_penalty == Decimal("0")
    assert Claim.from_dict(legacy_claim).continuous_penalty == Decimal("0")

    seg_dict = RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.05")).to_dict()
    seg_dict.pop("is_continuous_penalty")
    assert RateSegment.from_dict(seg_dict).is_continuous_penalty is False

    res_dict = wf.results[0].to_dict()
    reloaded_res = ClaimResult.from_dict(res_dict)
    assert reloaded_res.fixed_penalty_in == Decimal("10000.00")
    assert reloaded_res.total_outstanding == wf.results[0].total_outstanding
    for key in ("fixed_penalty_in", "continuous_penalty_in", "continuous_penalty", "outstanding_fixed_penalty", "outstanding_continuous_penalty"):
        res_dict.pop(key)
    assert ClaimResult.from_dict(res_dict).outstanding_fixed_penalty == Decimal("0")

    with pytest.raises(ValueError):
        Claim(id="bad1", creditor="甲", fixed_penalty=Decimal("-1"))
    with pytest.raises(ValueError):
        Claim(id="bad2", creditor="甲", continuous_penalty=Decimal("-1"))
