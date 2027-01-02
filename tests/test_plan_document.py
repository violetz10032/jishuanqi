"""以真实《执行财产分配方案》参考文稿为基准的回归测试。

参考数据（承办人提供的分配方案）：
- 到位款项 13,352 元（扣划自 1933 号案件）
- 优先收取执行费 1,151.39 元、案件受理费 567.50 元
- 可分配 11,633.11 元
- 未清偿本金：1933 号 83,426 元、490 号 170,000 元，合计 253,426 元
- 清偿率 11,633.11 ÷ 253,426 ≈ 4.59%
- 分配：3,829.54 元 / 7,803.57 元
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from docx import Document
from openpyxl import load_workbook

from app.core.distribution import MODE_PROPORTIONAL, TIE_ROUND_HALF_UP, DistributionRequest
from app.core.interest import LprTable
from app.rules.engine import RuleSet
from app.service import run_workflow, write_reports

from helpers import case, claim

CASE_A = "（2026）某地08**执1933号"
CASE_B = "(2019)某地08**执490号"


def build_document_workflow():
    cases = [
        case(cid="ca", case_no=CASE_A, claims=[claim(cid="qa", creditor="Q", principal="83426")]),
        case(cid="cb", case_no=CASE_B, claims=[claim(cid="lb", creditor="L", principal="170000")]),
    ]
    request = DistributionRequest(
        amount=Decimal("13352"),
        execution_fee=Decimal("1151.39"),
        court_costs=Decimal("567.5"),
        mode=MODE_PROPORTIONAL,
        tie_break=TIE_ROUND_HALF_UP,
        fee_case_no=CASE_A,
    )
    return run_workflow(
        cases=cases,
        cutoff=date(2026, 11, 30),
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=request,
    )


def test_distribution_matches_reference_document():
    wf = build_document_workflow()
    dist = wf.distribution
    assert dist.distributable == Decimal("11633.11")
    assert dist.basis_total == Decimal("253426.00")
    assert dist.settle_ratio_percent == "4.59%"
    paid = {line.creditor: line.total for line in dist.lines}
    assert paid["Q"] == Decimal("3829.54")
    assert paid["L"] == Decimal("7803.57")
    assert dist.allocated_total == Decimal("11633.11")
    assert dist.unallocated == Decimal("0.00")


def test_principal_basis_differs_from_total_basis():
    """默认基数为判决确定的金钱债务（分段清偿加倍利息），口径必须可追溯。"""
    wf = build_document_workflow()
    req = wf.distribution.request
    assert req.basis == "money_debt"
    assert req.to_dict()["basis_label"] == "按判决确定的金钱债务（分段清偿加倍利息）"
    assert req.fee_total == Decimal("1718.89")


def test_word_plan_contains_document_sections(tmp_path):
    wf = build_document_workflow()
    paths = write_reports(wf.snapshot, tmp_path, debtor="w", prefix="plan")
    doc = Document(str(paths["word"]))
    text = "\n".join(p.text for p in doc.paragraphs)
    for expected in [
        "执行财产分配方案",
        "一、涉及w的案件情况及财产执行情况",
        "二、分配原则",
        "三、可分配金额及清偿比例",
        "四、涉被执行人w执行款分配明细表",
        "五、分配法律依据",
        "第五百零八条",
        "第五百零九条",
        "第五百一十条",
        "如无异议，请签名",
    ]:
        assert expected in text, expected
    # 金额与清偿率必须与快照一致
    assert "11,633.11" in text
    assert "4.59%" in text
    assert "1,151.39" in text
    assert "567.50" in text

    table = doc.tables[0]
    rows = [[c.text for c in row.cells] for row in table.rows]
    assert rows[0][0] == "序号"
    assert rows[0][4] == "尚未清偿本金（元）"
    assert rows[0][7] == "分配金额（元）"
    assert rows[1][2] == "Q"
    assert rows[1][7] == "3,829.54"
    assert rows[2][7] == "7,803.57"
    assert rows[3][0] == "合计"
    assert rows[3][7] == "11,633.11"


def test_minutes_document_generated(tmp_path):
    wf = build_document_workflow()
    paths = write_reports(wf.snapshot, tmp_path, debtor="w", prefix="plan")
    assert paths["minutes"].exists()
    doc = Document(str(paths["minutes"]))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "合议庭评议笔录" in text
    assert "评议记录如下" in text
    assert "经合议庭评议，形成一致意见" in text
    assert "合议庭成员签名" in text
    assert "记录人签名" in text


def test_excel_distribution_sheet_matches_document(tmp_path):
    wf = build_document_workflow()
    paths = write_reports(wf.snapshot, tmp_path, debtor="w", prefix="plan")
    wb = load_workbook(str(paths["excel"]))
    assert "分配结果" in wb.sheetnames
    ws = wb["分配结果"]
    headers = [c.value for c in ws[1]]
    assert headers[:4] == ["序号", "案号", "申请执行人", "被执行人"]
    assert headers[5] == "诉讼费（元）"
    assert headers[7] == "分配金额（元）"
    assert ws.cell(row=2, column=8).value == 3829.54
    assert ws.cell(row=3, column=8).value == 7803.57
    assert ws.cell(row=4, column=8).value == 11633.11

    info = {row[0].value: row[1].value for row in wb["基本信息"].iter_rows()}
    assert info["清偿率"] == "4.59%"
    assert info["可分配金额"] == 11633.11


def test_sequential_mode_document_uses_sequential_text_and_fixed_typo(tmp_path):
    """企业法人顺序受偿应输出顺序受偿表述与对应法条，且第五百一十条无漏字。"""
    from app.core.distribution import MODE_SEQUENTIAL
    from app.core.models import DEBTOR_LEGAL_PERSON

    cases = [
        case(cid="c1", case_no="（2025）执1号", debtor_type=DEBTOR_LEGAL_PERSON, measure="2025-01-01",
             claims=[claim(cid="q1", creditor="甲公司", principal="50000")]),
        case(cid="c2", case_no="（2025）执2号", debtor_type=DEBTOR_LEGAL_PERSON, measure="2025-02-01",
             claims=[claim(cid="q2", creditor="乙公司", principal="50000")]),
    ]
    req = DistributionRequest(amount=Decimal("60000"), mode=MODE_SEQUENTIAL)
    wf = run_workflow(cases=cases, cutoff=date(2025, 12, 31), lpr=LprTable([]), rule_set=RuleSet.load(), request=req)
    paths = write_reports(wf.snapshot, tmp_path, debtor="某公司", prefix="seq")
    text = "\n".join(p.text for p in Document(str(paths["word"])).paragraphs)
    assert "查封、扣押、冻结等执行措施的先后顺序依次受偿" in text
    assert "第五百一十四条" in text
    assert "十五日内未提出反对意见" in text
    assert "十五内" not in text


def test_multi_claim_same_case_no_fee_duplication(tmp_path):
    """同一案件下多名债权人时，诉讼费与执行费在分配明细表合计行不得重复累加。"""
    cases = [
        case(
            cid="c1",
            case_no="（2025）执88号",
            execution_fee="1000",
            claims=[
                claim(cid="cl1", creditor="债权人A", principal="30000", costs="500"),
                claim(cid="cl2", creditor="债权人B", principal="70000", costs="300"),
            ],
        )
    ]
    req = DistributionRequest(amount=Decimal("21000"), execution_fee=Decimal("1000"), fee_case_no="（2025）执88号")
    wf = run_workflow(cases=cases, cutoff=date(2025, 12, 31), lpr=LprTable([]), rule_set=RuleSet.load(), request=req)
    paths = write_reports(wf.snapshot, tmp_path, debtor="李四", prefix="multi")
    doc = Document(str(paths["word"]))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "案件共1件（涉及债权2笔）" in text
    rows = [[c.text for c in row.cells] for row in doc.tables[0].rows]
    # 合计行：诉讼费应为 500 + 300 = 800.00，执行费应为 1,000.00（不能翻倍为 2,000.00）
    assert rows[-1][5] == "800.00"
    assert rows[-1][6] == "1,000.00"


def test_excel_formats_integers_rates_and_blocks_formula_injection(tmp_path):
    """Excel 序号/天数应为整数格式，年利率 4 位小数，且 = 开头文本不作为公式写入。"""
    from helpers import seg

    cases = [
        case(
            cid="c1",
            case_no="（2025）执99号",
            claims=[
                claim(
                    cid="cl1",
                    creditor="=CMD|' /C calc'!A0",
                    principal="10000",
                    segments=[seg("2025-01-01", None, "0.05175")],
                    interest_start="2025-01-01",
                )
            ],
        )
    ]
    req = DistributionRequest(amount=Decimal("5000"))
    wf = run_workflow(cases=cases, cutoff=date(2025, 1, 31), lpr=LprTable([]), rule_set=RuleSet.load(), request=req)
    paths = write_reports(wf.snapshot, tmp_path, debtor="测试", prefix="safe")
    wb = load_workbook(str(paths["excel"]))

    ws_dist = wb["分配结果"]
    assert ws_dist.cell(row=2, column=1).number_format == "#,##0"
    creditor_cell = ws_dist.cell(row=2, column=3)
    assert creditor_cell.data_type == "s"
    assert creditor_cell.quotePrefix is True

    ws_int = wb["利息分段明细"]
    assert ws_int.cell(row=2, column=5).number_format == "#,##0"
    assert ws_int.cell(row=2, column=7).number_format == "0.0000"
