"""P0-1 普通债权分配基数（BASIS_MONEY_DEBT）验收与回归测试。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from docx import Document
from openpyxl import load_workbook

from app.core.distribution import (
    BASIS_LABELS,
    BASIS_MONEY_DEBT,
    BASIS_PRINCIPAL,
    BASIS_TOTAL,
    MODE_PROPORTIONAL,
    DistributionRequest,
    distribute,
)
from app.core.interest import LprTable
from app.core.models import (
    ASSET_OWNER_DEBTOR,
    ASSET_STATUS_RECEIVED,
    FUND_SOURCE_COMMON,
    EnforcementAsset,
    FundSource,
    Priority,
)
from app.core.review import LEVEL_INFO, run_review
from app.mobile.actions_pickers import (
    BASIS_KEY_TO_LABEL,
    basis_key_from_label,
    basis_label_from_key,
)
from app.mobile.tasks import MobileTask
from app.rules.engine import RuleSet
from app.service import run_workflow, write_reports

from helpers import case, claim

CUTOFF = date(2026, 1, 1)


def test_p0_1_case1_fixed_interest_fully_distributed():
    """验收 1：A 本金 100000 + 固定利息 50000，到款 150000 → 分出 150000，未分配 0。"""
    cases = [
        case(
            cid="c1",
            case_no="（2026）执1号",
            expiry=None,
            claims=[claim(cid="a", creditor="A", principal="100000", fixed_interest="50000")],
        )
    ]
    req = DistributionRequest(amount=Decimal("150000"), mode=MODE_PROPORTIONAL)
    assert req.basis == BASIS_MONEY_DEBT
    wf = run_workflow(cases=cases, cutoff=CUTOFF, lpr=LprTable([]), rule_set=RuleSet.load(), request=req)
    dist = wf.distribution
    assert dist.allocated_total == Decimal("150000.00")
    assert dist.unallocated == Decimal("0.00")
    line = dist.lines[0]
    assert line.money_debt_before == Decimal("150000.00")
    assert line.ordinary_money_debt_amount == Decimal("150000.00")
    assert line.ordinary_double_interest_amount == Decimal("0.00")
    assert line.total == Decimal("150000.00")


def test_p0_1_case2_two_stage_money_debt_then_double_interest():
    """验收 2：A、B 本金各 100000，届满日 2016-01-01 / 2025-12-01（加倍 63927.50 / 542.50）。

    - 到款 100000 → 各 50000.00；
    - 到款 250000 → A 149579.26，B 100420.74。
    """
    cases = [
        case(
            cid="ca",
            case_no="（2026）执A号",
            expiry="2016-01-01",
            claims=[claim(cid="a", creditor="A", principal="100000")],
        ),
        case(
            cid="cb",
            case_no="（2026）执B号",
            expiry="2025-12-01",
            claims=[claim(cid="b", creditor="B", principal="100000")],
        ),
    ]
    # 1) 到款 100000：第一段按金钱债务均分
    wf1 = run_workflow(
        cases=cases,
        cutoff=CUTOFF,
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("100000"), mode=MODE_PROPORTIONAL),
    )
    assert wf1.results[0].double_interest == Decimal("63927.50")
    assert wf1.results[1].double_interest == Decimal("542.50")
    paid1 = {l.creditor: l.total for l in wf1.distribution.lines}
    assert paid1 == {"A": Decimal("50000.00"), "B": Decimal("50000.00")}
    assert wf1.distribution.ordinary_double_allocated == Decimal("0.00")
    assert wf1.distribution.stage1_settle_ratio_percent == "50.00%"

    # 2) 到款 250000：先各清偿金钱债务 100000，余 50000 按加倍利息 63927.50 : 542.50 分
    wf2 = run_workflow(
        cases=cases,
        cutoff=CUTOFF,
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("250000"), mode=MODE_PROPORTIONAL),
    )
    d2 = wf2.distribution
    paid2 = {l.creditor: l.total for l in d2.lines}
    assert paid2 == {"A": Decimal("149579.26"), "B": Decimal("100420.74")}
    assert d2.ordinary_money_debt_basis == Decimal("200000.00")
    assert d2.ordinary_money_debt_allocated == Decimal("200000.00")
    assert d2.ordinary_double_basis == Decimal("64470.00")
    assert d2.ordinary_double_allocated == Decimal("50000.00")
    assert d2.allocated_total == Decimal("250000.00")
    assert d2.unallocated == Decimal("0.00")
    assert d2.stage1_settle_ratio_percent == "100.00%"
    assert d2.stage2_settle_ratio_percent == "77.56%"


def test_p0_1_priority_offsets_money_debt_first_legacy_and_asset_mode():
    """优先受偿款先冲金钱债务，超出部分再冲加倍利息（单池与资产模式一致）。"""
    cases = [
        case(
            cid="ca",
            case_no="（2026）执1号",
            expiry="2016-01-01",
            claims=[
                claim(
                    cid="a",
                    creditor="抵押权人A",
                    principal="100000",
                    priority=Priority(
                        type="mortgage",
                        secured_amount=Decimal("120000"),
                        asset_id="AST-1",
                        rank=1,
                        registered=True,
                        scope="本息",
                        verified=True,
                    ),
                )
            ],
        ),
        case(
            cid="cb",
            case_no="（2026）执2号",
            expiry="2025-12-01",
            claims=[claim(cid="b", creditor="普通债权人B", principal="100000")],
        ),
    ]
    req_legacy = DistributionRequest(amount=Decimal("150000"), mode=MODE_PROPORTIONAL, basis=BASIS_MONEY_DEBT)
    wf_legacy = run_workflow(cases=cases, cutoff=CUTOFF, lpr=LprTable([]), rule_set=RuleSet.load(), request=req_legacy)

    asset = EnforcementAsset(
        asset_id="AST-1",
        asset_name="抵押房产",
        debtor="李四",
        actual_received_amount=Decimal("120000"),
        status=ASSET_STATUS_RECEIVED,
        remainder_to_common=True,
        ownership_type=ASSET_OWNER_DEBTOR,
        verified=True,
    )
    fund = FundSource(
        source_id="FND-1",
        source_type=FUND_SOURCE_COMMON,
        amount=Decimal("30000"),
        debtor="李四",
        verified=True,
    )
    req_asset = DistributionRequest(amount=Decimal("0"), mode=MODE_PROPORTIONAL, basis=BASIS_MONEY_DEBT)
    wf_asset = run_workflow(
        cases=cases,
        cutoff=CUTOFF,
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=req_asset,
        assets=[asset],
        funds=[fund],
    )

    for wf in (wf_legacy, wf_asset):
        by_id = {l.claim_id: l for l in wf.distribution.lines}
        # A 优先受偿 120000：先冲金钱债务 100000，再冲加倍利息 20000，剩余金钱债务 0，剩余加倍 43927.50
        # 剩余普通池 30000 全部分给 B 的金钱债务（100000）
        assert by_id["a"].priority_amount == Decimal("120000.00")
        assert by_id["a"].ordinary_money_debt_amount == Decimal("0.00")
        assert by_id["a"].ordinary_double_interest_amount == Decimal("0.00")
        assert by_id["b"].ordinary_money_debt_amount == Decimal("30000.00")
        assert wf.distribution.allocated_total == Decimal("150000.00")
        assert wf.distribution.unallocated == Decimal("0.00")


def test_p0_1_legacy_bases_trigger_non_default_basis_review_info():
    """选用旧基数（按本金 / 按总额）时复核应给出提示。"""
    cases = [case(cid="ca", claims=[claim(cid="a", creditor="A", principal="10000")])]
    for legacy_basis in (BASIS_PRINCIPAL, BASIS_TOTAL):
        wf = run_workflow(
            cases=cases,
            cutoff=CUTOFF,
            lpr=LprTable([]),
            rule_set=RuleSet.load(),
            request=DistributionRequest(amount=Decimal("5000"), basis=legacy_basis),
        )
        hits = [i for i in wf.review.items if i.code == "NON_DEFAULT_BASIS"]
        assert hits and hits[0].level == LEVEL_INFO

    wf_default = run_workflow(
        cases=cases,
        cutoff=CUTOFF,
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("5000")),
    )
    assert not any(i.code == "NON_DEFAULT_BASIS" for i in wf_default.review.items)


def test_p0_1_exports_show_money_debt_and_double_interest(tmp_path):
    """Word、Excel、PDF 导出均展示金钱债务与加倍利息分段信息且一致。"""
    cases = [
        case(
            cid="ca",
            case_no="（2026）执A号",
            expiry="2016-01-01",
            claims=[claim(cid="a", creditor="A", principal="100000")],
        ),
        case(
            cid="cb",
            case_no="（2026）执B号",
            expiry="2025-12-01",
            claims=[claim(cid="b", creditor="B", principal="100000")],
        ),
    ]
    wf = run_workflow(
        cases=cases,
        cutoff=CUTOFF,
        lpr=LprTable([]),
        rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("250000"), mode=MODE_PROPORTIONAL),
    )
    paths = write_reports(wf.snapshot, tmp_path, debtor="甲", prefix="p01")
    doc_text = "\n".join(p.text for p in Document(str(paths["word"])).paragraphs)
    assert "金钱债务" in doc_text
    assert "加倍部分债务利息" in doc_text
    assert "第一段金钱债务基数合计200,000.00元" in doc_text
    assert "第二段加倍部分债务利息基数合计64,470.00元" in doc_text

    wb = load_workbook(str(paths["excel"]))
    ws = wb["分配结果"]
    headers = [c.value for c in ws[1]]
    assert headers[8:12] == [
        "剩余金钱债务（元）",
        "剩余加倍利息（元）",
        "普通分配·金钱债务（元）",
        "普通分配·加倍利息（元）",
    ]
    assert ws.cell(row=2, column=8).value == 149579.26
    assert ws.cell(row=2, column=9).value == 100000.0
    assert ws.cell(row=2, column=10).value == 63927.5
    assert ws.cell(row=2, column=11).value == 100000.0
    assert ws.cell(row=2, column=12).value == 49579.26
    assert ws.cell(row=3, column=8).value == 100420.74
    assert ws.cell(row=3, column=12).value == 420.74
    assert ws.cell(row=4, column=12).value == 50000.0
    assert paths["pdf"].exists() and paths["pdf"].stat().st_size > 1000


def test_p0_1_mobile_explicit_basis_mapping_and_defaults():
    """手机端使用显式标签映射，不误判，且默认基数为 money_debt。"""
    assert basis_key_from_label("按判决确定的金钱债务（分段清偿加倍利息）") == BASIS_MONEY_DEBT
    assert basis_key_from_label("按尚未清偿本金") == BASIS_PRINCIPAL
    assert basis_key_from_label("按剩余债权总额（本金+利息+费用）") == BASIS_TOTAL
    assert basis_key_from_label("按剩余债权总额") == BASIS_TOTAL
    # 若未来文案同时含「本金」「总额」也不得按子串误判
    assert basis_key_from_label("未知标签含本金和总额") == BASIS_MONEY_DEBT
    for key, label in BASIS_LABELS.items():
        assert BASIS_KEY_TO_LABEL[key] == label
        assert basis_label_from_key(key) == label
        assert basis_key_from_label(label) == key
    task = MobileTask(id="TASK-TEST")
    assert task.basis == BASIS_MONEY_DEBT
    old_task = MobileTask.from_dict({"id": "TASK-OLD", "basis": "principal"})
    assert old_task.basis == BASIS_PRINCIPAL
    missing_task = MobileTask.from_dict({"id": "TASK-NEW"})
    assert missing_task.basis == BASIS_MONEY_DEBT
