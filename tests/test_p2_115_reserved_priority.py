"""P2-115：已知优先权人逾期未申请份额标记为「预留」不列为发放（内部办案参考）回归测试。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from docx import Document
from openpyxl import load_workbook

from app.core.distribution import MODE_PROPORTIONAL, DistributionRequest, distribute
from app.core.interest import LprTable
from app.core.models import (
    PRIORITY_MORTGAGE,
    Claim,
    EnforcementAsset,
    Priority,
)
from app.core.review import run_review
from app.core.settlement import compute_cases
from app.export.snapshot import validate_consistency
from app.rules.engine import RuleSet, build_facts
from app.service import run_workflow, write_reports

from helpers import case


def _sample_cases():
    c1 = case(
        cid="c1",
        case_no="（2025）执1号",
        claims=[
            Claim(
                id="m1",
                creditor="抵押权人甲",
                principal=Decimal("80000"),
                priority=Priority(
                    type=PRIORITY_MORTGAGE,
                    secured_amount=Decimal("60000"),
                    rank=1,
                    registered=True,
                    registration_date=date(2024, 1, 1),
                    scope="主债权本息及费用",
                    asset_id="A1",
                    verified=True,
                    overdue_unclaimed=True,
                ),
            )
        ],
    )
    c2 = case(
        cid="c2",
        case_no="（2025）执2号",
        claims=[Claim(id="o1", creditor="普通债权人乙", principal=Decimal("100000"))],
    )
    return [c1, c2]


def test_legacy_mode_reserves_overdue_priority_and_blocks_ordinary_capture():
    """单池模式：抵押权人逾期未申请，其 60000 优先份额被预留且不列为发放，普通债权仅分 40000。"""
    cases = _sample_cases()
    results = compute_cases(cases, date(2025, 1, 1), LprTable([]))
    dist = distribute(results, DistributionRequest(amount=Decimal("100000"), mode=MODE_PROPORTIONAL))

    line_m = next(l for l in dist.lines if l.claim_id == "m1")
    line_o = next(l for l in dist.lines if l.claim_id == "o1")
    assert line_m.priority_amount == Decimal("60000.00")
    assert line_m.ordinary_amount == Decimal("0.00")
    assert line_m.reserved_amount == Decimal("60000.00")
    assert line_m.disbursed_amount == Decimal("0.00")
    assert line_m.payout_status == "reserved"

    assert line_o.ordinary_amount == Decimal("40000.00")
    assert line_o.reserved_amount == Decimal("0.00")
    assert line_o.disbursed_amount == Decimal("40000.00")
    assert line_o.payout_status == "payout"

    assert dist.allocated_total == Decimal("100000.00")
    assert dist.reserved_total == Decimal("60000.00")
    assert dist.disbursed_total == Decimal("40000.00")
    assert dist.unallocated == Decimal("0.00")

    rep = run_review(results, distribution=dist, cases=cases)
    assert any(i.code == "PRIORITY_OVERDUE_RESERVED" for i in rep.items)


def test_asset_mode_reserves_priority_and_exports_match(tmp_path):
    """标的物模式：预留份额闭合通过 snapshot 校验，Word/PDF/Excel 均区分预留与发放且排除内部参考文号。"""
    cases = _sample_cases()
    asset = EnforcementAsset(
        asset_id="A1",
        asset_name="一号房产",
        debtor="李四",
        actual_received_amount=Decimal("100000"),
        remainder_to_common=True,
        verified=True,
        share_confirmed=True,
    )
    rs = RuleSet.load()
    assert build_facts(cases)["has_reserved_priority"] is True
    r14 = next(r for r in rs.rules if r.id == "R-14")
    assert r14.authority == "internal_reference"
    assert r14.legal_basis == []
    assert any("第115条" in b.article for b in r14.reference_basis)

    wf = run_workflow(
        cases=cases,
        cutoff=date(2025, 1, 1),
        lpr=LprTable([]),
        rule_set=rs,
        request=DistributionRequest(amount=Decimal("0"), mode=MODE_PROPORTIONAL),
        assets=[asset],
    )
    assert validate_consistency(wf.snapshot) == []
    dist = wf.distribution
    assert dist.allocated_total == Decimal("100000.00")
    assert dist.reserved_total == Decimal("60000.00")
    assert dist.disbursed_total == Decimal("40000.00")
    assert dist.unallocated == Decimal("0.00")
    assert dist.asset_results[0].priorities[0].reserved is True
    assert next(e for e in wf.evaluations if e.rule.id == "R-14").status == "applicable"

    paths = write_reports(wf.snapshot, tmp_path, debtor="李四", prefix="p2115")
    doc = Document(str(paths["word"]))
    doc_text = "\n".join(p.text for p in doc.paragraphs)
    assert "预留" in doc_text
    assert "不列为本次发放" in doc_text
    assert "法〔执〕明传〔2026〕3号" not in doc_text
    assert "第115条" not in doc_text

    # Word 明细表应为含预留说明的 9 列，抵押权人本次发放为 0.00，合计本次发放 40,000.00
    detail_table = next(t for t in doc.tables if t.rows[0].cells[0].text == "序号" and "本次发放金额（元）" in [c.text for c in t.rows[0].cells])
    t_rows = [[c.text for c in row.cells] for row in detail_table.rows]
    assert t_rows[1][2] == "抵押权人甲"
    assert t_rows[1][7] == "0.00"
    assert "预留" in t_rows[1][8] and "不列为发放" in t_rows[1][8]
    assert t_rows[2][7] == "40,000.00"
    assert t_rows[3][7] == "40,000.00"
    assert "60,000.00" in t_rows[3][8]

    pdf_bytes = paths["pdf"].read_bytes()
    assert "法〔执〕明传〔2026〕3号".encode("utf-8") not in pdf_bytes

    wb = load_workbook(str(paths["excel"]))
    ws_dist = wb["分配结果"]
    headers = [c.value for c in ws_dist[1]]
    assert headers[12:15] == ["本次发放金额（元）", "预留金额（元）", "发放状态"]
    assert ws_dist.cell(row=2, column=13).value == 0.0
    assert ws_dist.cell(row=2, column=14).value == 60000.0
    assert "预留" in str(ws_dist.cell(row=2, column=15).value)
    assert ws_dist.cell(row=4, column=13).value == 40000.0
    assert ws_dist.cell(row=4, column=14).value == 60000.0

    ws_prio = wb["优先权明细"]
    assert ws_prio.cell(row=1, column=8).value == "发放状态"
    assert "预留" in str(ws_prio.cell(row=2, column=8).value)

    sum_map = {r[0]: r[1] for r in wb["执行款总表"].iter_rows(min_row=4, values_only=True) if r and r[0]}
    assert sum_map["本次发放合计"] == 40000.0
    assert sum_map["预留份额合计（逾期未申请，不列为发放）"] == 60000.0

    checks = {r[0]: r[4] for r in wb["余额校验"].iter_rows(min_row=2, values_only=True) if r and r[0]}
    assert checks["发放与预留闭合"] == "一致"


def test_priority_overdue_backward_compat():
    """旧 Priority 数据缺少 overdue_unclaimed 时默认 False。"""
    p = Priority(type=PRIORITY_MORTGAGE, secured_amount=Decimal("1000"), overdue_unclaimed=True)
    d = p.to_dict()
    assert Priority.from_dict(d).overdue_unclaimed is True
    d.pop("overdue_unclaimed")
    assert Priority.from_dict(d).overdue_unclaimed is False
