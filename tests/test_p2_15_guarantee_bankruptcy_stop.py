"""P2-15 主债务人破产受理后担保债务停息（内部办案参考）测试。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from docx import Document
from openpyxl import load_workbook

from app.core.distribution import DistributionRequest
from app.core.interest import LprTable
from app.core.models import Claim
from app.core.settlement import compute_claim
from app.rules.engine import STATUS_APPLICABLE, RuleSet, build_facts
from app.service import run_workflow, write_reports

from helpers import case, seg


def test_p2_15_guarantee_claim_stops_on_principal_debtor_bankruptcy_date():
    """担保债务填写主债务人破产受理日后，自该日起停止计算一般与加倍利息（不含当日）。"""
    c = case(effective="2015-06-30", perform_days=3)
    cutoff = date(2015, 9, 1)
    # 2015-07-04 ~ 2015-07-31 = 28 天
    cl_g = Claim(
        id="CL-G1",
        creditor="债权人",
        principal=Decimal("10000"),
        interest_start=date(2015, 7, 4),
        rate_segments=[seg("2015-07-04", None, "0.06")],
        is_guarantee_claim=True,
        principal_debtor_bankruptcy_date=date(2015, 8, 1),
    )
    r_g = compute_claim(c, cl_g, cutoff, LprTable([]))
    assert r_g.double_interest == Decimal("49.00")
    assert r_g.general_interest == Decimal("46.03")
    assert any("内部办案参考" in w for w in r_g.warnings)

    # 非担保债务即使填了主债务人破产受理日也不触发该停息规则
    cl_non = Claim(
        id="CL-N1",
        creditor="债权人",
        principal=Decimal("10000"),
        interest_start=date(2015, 7, 4),
        rate_segments=[seg("2015-07-04", None, "0.06")],
        is_guarantee_claim=False,
        principal_debtor_bankruptcy_date=date(2015, 8, 1),
    )
    r_non = compute_claim(c, cl_non, cutoff, LprTable([]))
    assert r_non.double_interest == Decimal("105.00")

    # 旧 JSON 兼容性
    old = Claim.from_dict({"id": "OLD", "creditor": "甲", "principal": "100"})
    assert old.is_guarantee_claim is False
    assert old.principal_debtor_bankruptcy_date is None


def test_p2_15_r11_is_internal_reference_only_and_excluded_from_plan_legal_basis(tmp_path):
    """R-11 必须标为内部办案参考，不得作为法律依据写入分配方案或 Excel 法律依据列。"""
    cl = Claim(
        id="CL-G2",
        creditor="银行",
        principal=Decimal("10000"),
        is_guarantee_claim=True,
        principal_debtor_bankruptcy_date=date(2025, 6, 1),
    )
    c = case(effective="2025-01-01", perform_days=10, claims=[cl])
    facts = build_facts([c])
    assert facts["has_guarantee_bankruptcy_stop"] is True

    rs = RuleSet.load()
    r11 = rs.rule("R-11")
    assert r11 is not None
    assert r11.authority == "internal_reference"
    assert r11.legal_basis == []
    assert r11.reference_basis
    evals = {e.rule.id: e for e in rs.evaluate(facts)}
    assert evals["R-11"].status == STATUS_APPLICABLE

    wf = run_workflow(
        cases=[c],
        cutoff=date(2025, 12, 31),
        lpr=LprTable([]),
        rule_set=rs,
        request=DistributionRequest(amount=Decimal("5000")),
    )
    paths = write_reports(wf.snapshot, tmp_path, debtor="李四", prefix="p215")
    doc_text = "\n".join(p.text for p in Document(str(paths["word"])).paragraphs)
    assert "法〔执〕明传" not in doc_text

    wb = load_workbook(str(paths["excel"]))
    ws = wb["规则适用"]
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[0] == "R-11":
            assert "内部办案参考" in str(row[5])
            assert "法〔执〕明传" not in str(row[5])
            break
    else:
        raise AssertionError("Excel 规则适用表中未找到 R-11")
