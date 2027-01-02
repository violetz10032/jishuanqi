"""导出与端到端流程测试：三份文件必须来自同一快照。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from docx import Document
from openpyxl import load_workbook

from app.core.distribution import MODE_PROPORTIONAL, DistributionRequest
from app.core.interest import LprEntry, LprTable
from app.rules.engine import RuleSet
from app.service import run_workflow, write_reports

from helpers import case, claim, pay, seg

LPR = LprTable([LprEntry(date(2019, 8, 20), Decimal("0.0425"))])


def build_workflow():
    cases = [
        case(
            cid="c1",
            case_no="（2024）执101号",
            judgment_no="（2023）民初55号",
            expiry="2023-12-31",
            measure="2024-01-05",
            claims=[
                claim(
                    cid="cl1",
                    creditor="甲银行",
                    principal="100000",
                    costs="2300",
                    segments=[seg("2023-01-01", None, "0.06")],
                    interest_start="2023-01-01",
                    payments=[pay("2024-03-01", "20000", "seizure")],
                )
            ],
        ),
        case(
            cid="c2",
            case_no="（2024）执102号",
            judgment_no="（2023）民初56号",
            expiry="2024-01-31",
            measure="2024-02-10",
            claims=[
                claim(
                    cid="cl2",
                    creditor="乙公司",
                    principal="50000",
                    segments=[seg("2023-06-01", None, "0.04")],
                    interest_start="2023-06-01",
                )
            ],
        ),
    ]
    req = DistributionRequest(amount=Decimal("60000"), execution_fee=Decimal("500"), mode=MODE_PROPORTIONAL)
    return run_workflow(
        cases=cases,
        cutoff=date(2024, 12, 31),
        lpr=LPR,
        rule_set=RuleSet.load(),
        request=req,
    )


def test_workflow_produces_consistent_snapshot():
    wf = build_workflow()
    snap = wf.snapshot
    assert snap["results"]
    assert Decimal(snap["total_outstanding"]) == sum(
        (Decimal(r["total_outstanding"]) for r in snap["results"]), Decimal("0")
    )
    assert len(snap["payload_hash"]) == 64


def test_three_exports_share_snapshot(tmp_path):
    wf = build_workflow()
    paths = write_reports(wf.snapshot, tmp_path, debtor="李四")

    for key in ("word", "receipt", "excel", "pdf", "minutes"):
        assert paths[key].exists()
        assert paths[key].stat().st_size > 2000

    # 当事人版 Word 不出现内部快照编号；内部存档笔录保留快照编号
    doc = Document(str(paths["word"]))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "执行财产分配方案" in text
    assert wf.snapshot["snapshot_id"] not in text

    minutes_doc = Document(str(paths["minutes"]))
    minutes_text = "\n".join(p.text for p in minutes_doc.paragraphs)
    assert wf.snapshot["snapshot_id"] in minutes_text

    # Excel 中应出现同一快照编号
    wb = load_workbook(str(paths["excel"]))
    assert "债权核算明细" in wb.sheetnames
    assert "分配结果" in wb.sheetnames
    values = [c.value for row in wb["基本信息"].iter_rows() for c in row]
    assert wf.snapshot["snapshot_id"] in values

    # PDF 文件头
    head = paths["pdf"].read_bytes()[:5]
    assert head == b"%PDF-"


def test_snapshot_hash_reproducible():
    from app.export.snapshot import compute_payload_hash

    wf = build_workflow()
    snap = wf.snapshot
    body = {k: v for k, v in snap.items() if k != "payload_hash"}
    assert compute_payload_hash(body) == snap["payload_hash"]


def test_distribution_math_closes():
    wf = build_workflow()
    dist = wf.distribution
    assert dist is not None
    assert dist.distributable == Decimal("59500.00")
    assert dist.allocated_total == dist.distributable
    assert dist.unallocated == Decimal("0.00")
