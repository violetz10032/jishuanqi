"""P2-16：民间借贷 / 金融借款利率上限截断（内部办案参考）回归测试。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from docx import Document

from app.core.distribution import MODE_PROPORTIONAL, DistributionRequest
from app.core.interest import LprTable
from app.core.models import (
    LENDING_FINANCIAL,
    LENDING_NONE,
    LENDING_PRIVATE,
    Claim,
)
from app.core.settlement import EngineParams, compute_claim
from app.rules.engine import RuleSet, build_facts
from app.service import run_workflow, write_reports

from helpers import case, seg


def test_partial_truncation_preserves_general_interest():
    """本金 100000，一般年利率 20%，上限 24%（365日基数），计息 100 天：
    一般利息 = 5479.45 不调减；加倍利息由 1750.00 截断为 1095.89，合计 = 6575.34。
    """
    c = case(expiry="2025-01-01")
    cl = Claim(
        id="cl1",
        creditor="甲",
        principal=Decimal("100000"),
        interest_start=date(2025, 1, 2),
        rate_segments=[seg("2025-01-02", None, "0.20")],
        lending_type=LENDING_PRIVATE,
        interest_cap_annual_rate=Decimal("0.24"),
        interest_cap_day_basis=365,
    )
    res = compute_claim(c, cl, date(2025, 4, 11), LprTable([]), EngineParams(day_basis=365))
    assert res.general_interest == Decimal("5479.45")
    assert res.double_interest == Decimal("1095.89")
    assert res.general_interest + res.double_interest == Decimal("6575.34")
    assert any("内部办案参考" in w and "截断" in w for w in res.warnings)


def test_cap_hit_or_exceeded_sets_double_to_zero_even_with_costs():
    """一般利息年利率达到或超过上限时，加倍利息截断为 0，且一般利息不调减；
    即使 double_base_includes_costs=True，诉讼费也不得抬高借贷利率上限基数。
    """
    c = case(expiry="2025-01-01")
    for rate in ("0.24", "0.26"):
        cl = Claim(
            id="cl1",
            creditor="甲",
            principal=Decimal("100000"),
            court_costs=Decimal("50000"),
            interest_start=date(2025, 1, 2),
            rate_segments=[seg("2025-01-02", None, rate)],
            lending_type=LENDING_FINANCIAL,
            interest_cap_annual_rate=Decimal("0.24"),
            interest_cap_day_basis=365,
        )
        res = compute_claim(
            c,
            cl,
            date(2025, 4, 11),
            LprTable([]),
            EngineParams(day_basis=365, double_base_includes_costs=True),
        )
        expected_gen = (Decimal("100000") * Decimal(rate) / Decimal("365") * Decimal("100")).quantize(
            Decimal("0.01")
        )
        assert res.general_interest == expected_gen
        assert res.double_interest == Decimal("0.00")


def test_day_basis_360_vs_365_produces_distinct_caps():
    """360 日基数折算的上限高于 365 日基数，截断后的加倍利息应有明确差异。"""
    c = case(expiry="2025-01-01")
    cl_365 = Claim(
        id="cl365",
        creditor="甲",
        principal=Decimal("100000"),
        interest_start=date(2025, 1, 2),
        rate_segments=[seg("2025-01-02", None, "0.20")],
        lending_type=LENDING_PRIVATE,
        interest_cap_annual_rate=Decimal("0.24"),
        interest_cap_day_basis=365,
    )
    cl_360 = Claim(
        id="cl360",
        creditor="甲",
        principal=Decimal("100000"),
        interest_start=date(2025, 1, 2),
        rate_segments=[seg("2025-01-02", None, "0.20")],
        lending_type=LENDING_PRIVATE,
        interest_cap_annual_rate=Decimal("0.24"),
        interest_cap_day_basis=360,
    )
    r365 = compute_claim(c, cl_365, date(2025, 4, 11), LprTable([]), EngineParams(day_basis=365))
    r360 = compute_claim(c, cl_360, date(2025, 4, 11), LprTable([]), EngineParams(day_basis=365))
    assert r360.double_interest > r365.double_interest
    # 100000*0.24/360*100 - 100000*0.20/365*100 = 6666.666... - 5479.452... = 1187.214...
    assert r360.double_interest == Decimal("1187.21")
    assert r365.double_interest == Decimal("1095.89")


def test_claim_serialization_and_backward_compat():
    """序列化/反序列化往返一致，旧数据无新字段时正常兼容，非法取值报错。"""
    cl = Claim(
        id="cl1",
        creditor="甲",
        principal=Decimal("10000"),
        lending_type=LENDING_PRIVATE,
        interest_cap_annual_rate=Decimal("0.148"),
        interest_cap_day_basis=360,
    )
    data = cl.to_dict()
    reloaded = Claim.from_dict(data)
    assert reloaded.lending_type == LENDING_PRIVATE
    assert reloaded.interest_cap_annual_rate == Decimal("0.148")
    assert reloaded.interest_cap_day_basis == 360

    legacy = {k: v for k, v in data.items() if k not in ("lending_type", "interest_cap_annual_rate", "interest_cap_day_basis")}
    legacy_claim = Claim.from_dict(legacy)
    assert legacy_claim.lending_type == LENDING_NONE
    assert legacy_claim.interest_cap_annual_rate is None
    assert legacy_claim.interest_cap_day_basis is None

    with pytest.raises(ValueError):
        Claim(id="e1", creditor="甲", lending_type="invalid_type")
    with pytest.raises(ValueError):
        Claim(id="e2", creditor="甲", interest_cap_day_basis=366)
    with pytest.raises(ValueError):
        Claim(id="e3", creditor="甲", interest_cap_annual_rate=Decimal("-0.1"))


def test_r12_internal_reference_excluded_from_plan_legal_basis(tmp_path):
    """R-12 命中时须标记为 internal_reference、legal_basis 为空，且不写入正式分配方案。"""
    cl = Claim(
        id="cl1",
        creditor="甲",
        principal=Decimal("100000"),
        interest_start=date(2025, 1, 2),
        rate_segments=[seg("2025-01-02", None, "0.20")],
        lending_type=LENDING_PRIVATE,
        interest_cap_annual_rate=Decimal("0.24"),
    )
    c = case(expiry="2025-01-01", claims=[cl])
    rs = RuleSet.load()
    facts = build_facts([c])
    assert facts["has_lending_interest_cap"] is True
    r12 = next(r for r in rs.rules if r.id == "R-12")
    assert r12.authority == "internal_reference"
    assert r12.legal_basis == []
    assert any("第16条" in b.article for b in r12.reference_basis)

    wf = run_workflow(
        cases=[c],
        cutoff=date(2025, 4, 11),
        lpr=LprTable([]),
        rule_set=rs,
        request=DistributionRequest(amount=Decimal("50000"), mode=MODE_PROPORTIONAL),
    )
    ev12 = next(e for e in wf.evaluations if e.rule.id == "R-12")
    assert ev12.status == "applicable"

    paths = write_reports(wf.snapshot, tmp_path, debtor="李四", prefix="p216")
    doc_text = "\n".join(p.text for p in Document(str(paths["word"])).paragraphs)
    assert "法〔执〕明传〔2026〕3号" not in doc_text
    assert "第16条" not in doc_text
    pdf_bytes = paths["pdf"].read_bytes()
    assert "法〔执〕明传〔2026〕3号".encode("utf-8") not in pdf_bytes
