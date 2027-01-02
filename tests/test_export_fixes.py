"""手机端导出回归：可选 PDF 失败、控制字符、Excel 明细可加总。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.distribution import DistributionRequest
from app.core.interest import LprTable
from app.core.models import Case, Claim, Payment
from app.rules.engine import RuleSet
from app.service import run_workflow, write_reports


def _snapshot(creditor="张三"):
    claim = Claim(id="c1", creditor=creditor, principal="10000", court_costs="200", fixed_penalty="300",
                  payments=[Payment(date=date(2025, 6, 1), amount="100")])
    case = Case(id="k1", case_no="(2025)执1号", debtor="甲", expiry_date=date(2025, 1, 1), claims=[claim])
    return run_workflow(cases=[case], cutoff=date(2026, 6, 30), lpr=LprTable(), rule_set=RuleSet.load(),
                        request=DistributionRequest(amount=Decimal("500"))).snapshot


def test_pdf_failure_keeps_word_and_excel(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise ImportError("未找到可嵌入的中文字体")

    try:
        import app.export.pdf_export as pdf
        monkeypatch.setattr(pdf, "export_pdf", boom)
    except ImportError:
        import app.export.pdf_lite as pdf
        monkeypatch.setattr(pdf, "export_pdf_lite", boom)
    paths = write_reports(_snapshot(), tmp_path)
    assert set(paths) == {"word", "receipt", "minutes", "excel"}
    assert "PDF 未生成" in paths.warnings[0]


def test_control_characters_and_excel_sums(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    paths = write_reports(_snapshot("张三\x0b"), tmp_path)
    wb = openpyxl.load_workbook(paths["excel"])
    ws = wb["债权核算明细"]
    row = dict(zip([c.value for c in ws[1]], [c.value for c in ws[2]]))
    assert row["债权人"] == "张三"
    parts = ("判决本金", "诉讼费等费用", "一般债务利息", "加倍部分利息", "固定违约金", "连续违约金")
    assert round(sum(row[k] for k in parts), 2) == row["债权总额"]
    left = ("剩余本金", "剩余费用", "剩余一般利息", "剩余加倍利息", "剩余固定违约金", "剩余连续违约金")
    assert round(sum(row[k] for k in left), 2) == row["剩余债权合计"]
