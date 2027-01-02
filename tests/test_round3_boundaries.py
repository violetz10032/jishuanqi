"""第三轮修复回归测试：执行款分配业务边界与资金核算。

覆盖任务书 P1 回归测试全部 8 项必测场景：
1. 只有标的物处置款、普通到账为零；
2. 普通到账为零，但标的物处置款足以支付费用；
3. 普通到账、标的物处置款、来源不明款同时存在（无重复计入）；
4. 多个被执行人分别提供不同资金（逐笔记录金额/来源/被执行人/标的物/核实状态，不自动混合）；
5. 优先权开关与实际算法一致（含资产模式下手机端禁用并说明原因）；
6. 不同被执行人的财产和债权错误关联时阻断（含共同财产、第三人提供担保、主体不一致）；
7. 资金总额、费用、分配额和余额闭合；
8. 三种导出文件（Word / Excel / PDF）使用同一快照且金额完全一致。
"""

from __future__ import annotations

import copy
from datetime import date
from decimal import Decimal
from zipfile import ZipFile

import pytest

from app.core.distribution import DistributionRequest, distribute
from app.core.interest import LprTable
from app.core.models import (
    ASSET_OWNER_CO_OWNED,
    ASSET_OWNER_THIRD_PARTY,
    ASSET_OWNER_UNKNOWN,
    FUND_SOURCE_ASSET,
    FUND_SOURCE_COMMON,
    FUND_SOURCE_UNKNOWN,
    FUND_VERIFY_UNKNOWN,
    FUND_VERIFY_UNVERIFIED,
    FUND_VERIFY_VERIFIED,
    AssetExpense,
    Case,
    Claim,
    EnforcementAsset,
    FundSource,
    LiabilityRelation,
    Priority,
)
from app.core.money import fmt
from app.core.settlement import compute_cases
from app.export.snapshot import compute_payload_hash, validate_consistency
from app.mobile.controller import open_session
from app.rules.engine import RuleSet
from app.service import run_workflow

from helpers import confirm_all_rules

CUTOFF = date(2026, 1, 31)


@pytest.fixture()
def session(tmp_path):
    s = open_session(tmp_path / "round3.db", "Round3-Pass-123")
    yield s
    s.store.close()


def _complete_review_all(c, *, actor: str = "复核法官甲"):
    c.set_key_fact("bankruptcy_accepted", "no")
    c.set_key_fact("cross_criminal", "no")
    for a in c.task_assets():
        if not a.verified:
            c.verify_asset(a.asset_id, actor, "已核对权属与到账凭证")
    for src in c.task_fund_sources():
        if src.source_type != FUND_SOURCE_UNKNOWN and not src.verified:
            c.verify_fund_source(src.source_id, actor, "已核对银行到账流水")
    if c.needs_common_fund_verification():
        c.verify_common_fund(actor, "已核对普通到账银行回单")
    for rel in c.liabilities():
        if not rel.verified:
            c.verify_liability(rel.id, actor, "已核对生效执行依据")
    for case in c.task_cases():
        for idx, claim in enumerate(case.claims):
            if not claim.priority.is_none and not claim.priority.verified:
                c.verify_priority(case.id, idx, actor, "已核对登记簿与顺位")
    confirm_all_rules(c, actor=actor)
    return c.confirm_review(actor, "第三轮回归复核通过")


def _assert_full_closure(dist, snapshot=None):
    rec = dist.reconciliation
    gross = Decimal(rec["gross_funds"])
    common_gross = Decimal(rec["common_gross"])
    asset_gross = Decimal(rec["asset_gross"])
    unknown_amt = Decimal(rec["unknown_source_amount"])
    asset_exp = Decimal(rec["asset_expenses"])
    fee_ded = Decimal(rec["fee_deducted"])
    prio_paid = Decimal(rec["priority_paid"])
    ord_alloc = Decimal(rec["ordinary_allocated"])
    distributable = Decimal(rec["distributable"])
    allocated = Decimal(rec["allocated_total"])
    unallocated = Decimal(rec["unallocated"])
    held = Decimal(rec["held_remainder"])
    unattributed = Decimal(rec["unattributed_total"])
    delta = Decimal(rec["delta"])

    assert delta == Decimal("0.00"), rec
    assert gross == common_gross + asset_gross + unknown_amt, rec
    assert distributable == allocated + unallocated, rec
    assert allocated == prio_paid + ord_alloc, rec
    assert allocated == sum((l.total for l in dist.lines), Decimal("0.00"))
    assert gross == asset_exp + fee_ded + allocated + unallocated + held + unknown_amt + unattributed, rec
    sum_before = sum((l.remaining_before for l in dist.lines), Decimal("0.00"))
    sum_offset = sum((l.fee_offset for l in dist.lines), Decimal("0.00"))
    sum_after = sum((l.remaining_after for l in dist.lines), Decimal("0.00"))
    assert sum_before == sum_offset + allocated + sum_after
    if snapshot is not None:
        assert validate_consistency(snapshot) == []


# ---------------------------------------------------------------- 1. 只有标的物处置款、普通到账为零


def test_only_asset_proceeds_zero_common_amount(session):
    c = session.controller
    task = c.new_task(name="纯房产处置分配", debtor="张三", cutoff=CUTOFF, amount="0")
    assert task.amount == "0"
    c1 = c.new_case("（2026）执101号", "张三")
    c1.claims.append(Claim(id="cl1", creditor="银行甲", principal=Decimal("300000")))
    c2 = c.new_case("（2026）执102号", "张三")
    c2.claims.append(Claim(id="cl2", creditor="公司乙", principal=Decimal("200000")))
    c.save_case(c1)
    c.save_case(c2)
    c.attach_cases([c1.id, c2.id])

    # 未录入标的物且普通到账为 0 → 必须阻断（实际可分配资金总额必须大于 0）
    assert c.compute(CUTOFF) is not None
    assert c.distribute("0", "0") is None
    assert "必须大于 0" in c.last_error

    # 仅有来源不明款项时，实际可分配资金仍为 0 → 仍应拒绝
    c.save_task(unknown_fund_amount="50000")
    assert c.distribute("0", "0") is None
    assert "必须大于 0" in c.last_error
    c.save_task(unknown_fund_amount="0")

    # 录入房产与车辆标的物处置款，普通到账保持为 0 → 正常建立核算并分配
    c.new_asset(
        "朝阳区住宅",
        asset_type="real_estate",
        debtor="张三",
        status="received",
        disposal_amount=Decimal("260000"),
        actual_received_amount=Decimal("255000"),
        expense_items=[AssetExpense("评估与拍卖辅助费", Decimal("5000")).to_dict()],
        remainder_to_common=True,
    )
    c.new_asset(
        "京A车辆",
        asset_type="vehicle",
        debtor="张三",
        status="received",
        disposal_amount=Decimal("52000"),
        actual_received_amount=Decimal("50000"),
        remainder_to_common=True,
    )
    assert c.compute(CUTOFF) is not None
    dist = c.distribute("0", "0")
    assert dist is not None, c.last_error
    assert dist.asset_mode is True
    assert dist.request.amount == Decimal("305000.00")
    assert dist.reconciliation["common_gross"] == "0.00"
    assert dist.reconciliation["asset_gross"] == "305000.00"
    assert dist.reconciliation["asset_expenses"] == "5000.00"
    assert dist.distributable == Decimal("300000.00")
    assert dist.allocated_total == Decimal("300000.00")
    paid = {l.creditor: l.total for l in dist.lines}
    assert paid == {"银行甲": Decimal("180000.00"), "公司乙": Decimal("120000.00")}
    _assert_full_closure(dist, c.workflow.snapshot)


# ---------------------------------------------------------------- 2. 普通到账为零，但标的物处置款足以支付费用


def test_zero_common_amount_with_asset_covering_fees(session):
    c = session.controller
    c.new_task(name="纯标的物支付执行费", debtor="张三", cutoff=CUTOFF, amount="0")
    c1 = c.new_case("（2026）执201号", "张三")
    c1.claims.append(Claim(id="cl1", creditor="债权人甲", principal=Decimal("400000")))
    c.save_case(c1)
    c.attach_cases([c1.id])
    c.new_asset(
        "商业门面",
        asset_type="real_estate",
        debtor="张三",
        status="received",
        actual_received_amount=Decimal("205000"),
        expense_items=[AssetExpense("评估费", Decimal("5000")).to_dict()],
        remainder_to_common=True,
    )
    assert c.compute(CUTOFF) is not None

    # 费用 6000 > 普通到账 0，但 <= 标的物净处置款 200000 → 校验应通过并全额扣费
    dist = c.distribute("0", "4000", court_costs="2000")
    assert dist is not None, c.last_error
    assert dist.reconciliation["fee_deducted"] == "6000.00"
    assert dist.distributable == Decimal("194000.00")
    assert dist.allocated_total == Decimal("194000.00")
    assert dist.lines[0].total == Decimal("194000.00")
    _assert_full_closure(dist, c.workflow.snapshot)

    # 若费用超过全部已确认资金来源净额（200000），则应拒绝
    assert c.distribute("0", "150000", court_costs="60000") is None
    assert "不能超过" in c.last_error


def test_fee_over_pool_reported_even_when_common_pool_is_zero():
    """标的物净额全部被优先权受偿后资金池为 0，若另设执行费，必须记录 FEE_OVER_POOL 阻断而非静默忽略。"""
    asset = EnforcementAsset(
        asset_id="A1", asset_name="抵押房产", debtor="张三",
        actual_received_amount=Decimal("100000"), remainder_to_common=True, verified=True, status="received",
    )
    case = Case(id="c1", case_no="（2026）执202号", debtor="张三")
    case.claims.append(
        Claim(
            id="cl1", creditor="抵押银行", principal=Decimal("120000"),
            priority=Priority(
                type="mortgage", asset_id="A1", secured_amount=Decimal("100000"),
                rank=1, registered=True, scope="全部本息", verified=True,
            ),
        )
    )
    results = compute_cases([case], CUTOFF, LprTable([]))
    out = distribute(results, DistributionRequest(amount=Decimal("100000"), execution_fee=Decimal("3000")), assets=[asset])
    assert out.reconciliation["fee_deducted"] == "0.00"
    assert any(r.startswith("FEE_OVER_POOL") for r in out.blocked_reasons)
    _assert_full_closure(out)


# ---------------------------------------------------------------- 3. 普通到账、标的物处置款、来源不明款同时存在


def test_mixed_common_asset_and_unknown_funds_no_double_count(session, tmp_path):
    c = session.controller
    c.new_task(name="混合资金核算", debtor="张三", cutoff=CUTOFF, amount="40000")
    c.save_task(unknown_fund_amount="30000")
    c1 = c.new_case("（2026）执301号", "张三")
    c1.claims.append(
        Claim(
            id="cl1", creditor="抵押银行", principal=Decimal("150000"),
            priority=Priority(
                type="mortgage", secured_amount=Decimal("100000"),
                rank=1, registered=True, scope="主债权及利息",
            ),
        )
    )
    c2 = c.new_case("（2026）执302号", "张三")
    c2.claims.append(Claim(id="cl2", creditor="普通债权人", principal=Decimal("200000")))
    c.save_case(c1)
    c.save_case(c2)
    c.attach_cases([c1.id, c2.id])

    asset = c.new_asset(
        "写字楼",
        asset_type="real_estate",
        debtor="张三",
        status="received",
        disposal_amount=Decimal("210000"),
        actual_received_amount=Decimal("200000"),
        expense_items=[AssetExpense("拍卖辅助费", Decimal("5000")).to_dict()],
        remainder_to_common=True,
    )
    c1 = c.case(c1.id)
    c1.claims[0].priority.asset_id = asset.asset_id
    c.save_case(c1)

    assert c.compute(CUTOFF) is not None
    dist = c.distribute("40000", "2000")
    assert dist is not None, c.last_error

    # 核心校验：普通 40000 + 标的物 200000 + 不明 30000 = 270000（绝对不能重复计入普通 40000 变成 310000）
    assert dist.request.amount == Decimal("270000.00")
    rec = dist.reconciliation
    assert rec["gross_funds"] == "270000.00"
    assert rec["common_gross"] == "40000.00"
    assert rec["asset_gross"] == "200000.00"
    assert rec["unknown_source_amount"] == "30000.00"
    assert rec["asset_expenses"] == "5000.00"
    assert rec["fee_deducted"] == "2000.00"
    assert rec["priority_paid"] == "100000.00"
    # 可分配 = 优先受偿 100000 + (标的物剩余 95000 + 普通 40000 - 执行费 2000) = 233000
    assert dist.distributable == Decimal("233000.00")
    assert dist.allocated_total == Decimal("233000.00")
    assert dist.unallocated == Decimal("0.00")
    assert any(i.code == "FUND_SOURCE_UNKNOWN" and i.level == "blocker" for i in c.workflow.review.items)
    _assert_full_closure(dist, c.workflow.snapshot)

    # 来源不明款项阻断正式导出，允许草稿导出且快照一致
    with pytest.raises(RuntimeError, match="阻断"):
        c.export(tmp_path / "formal")
    draft_paths = c.export(tmp_path / "draft", draft=True)
    assert set(draft_paths) == {"word", "receipt", "minutes", "excel", "pdf"}


# ---------------------------------------------------------------- 4. 多个被执行人分别提供不同资金


def test_multi_debtor_distinct_fund_sources_and_isolation(session, tmp_path):
    c = session.controller
    c.new_task(name="多被执行人分源资金", debtor="张三", cutoff=CUTOFF, amount="0")
    c_a = c.new_case("（2026）执401号", "张三")
    c_a.claims.append(Claim(id="cl-a", creditor="债权人甲", principal=Decimal("100000")))
    c_b = c.new_case("（2026）执402号", "李四")
    c_b.claims.append(Claim(id="cl-b", creditor="债权人乙", principal=Decimal("100000")))
    c.save_case(c_a)
    c.save_case(c_b)
    c.attach_cases([c_a.id, c_b.id])

    # 逐笔记录资金：金额、来源、对应被执行人、对应标的物（如有）、核实状态
    f1 = c.add_fund_source("60000", source_type=FUND_SOURCE_COMMON, debtor="张三", source_name="工行扣划", note="张三账户")
    f2 = c.add_fund_source("30000", source_type=FUND_SOURCE_COMMON, debtor="李四", source_name="主动履行", note="李四转入")
    assert f1 is not None and f2 is not None
    assert f1.verify_status == FUND_VERIFY_UNVERIFIED
    assert f2.verify_status == FUND_VERIFY_UNVERIFIED
    f1_dict = f1.to_dict()
    for required_key in ("amount", "source_type", "source_name", "debtor", "asset_id", "verified", "verify_status"):
        assert required_key in f1_dict

    # 情形 A：未录入责任关系 → 不得自动混合分配，资金全部滞留并阻断
    assert c.compute(CUTOFF) is not None
    dist_blocked = c.distribute("0", "0")
    assert dist_blocked is not None
    assert dist_blocked.allocated_total == Decimal("0.00")
    assert dist_blocked.unattributed_total == Decimal("90000.00")
    assert any(i.code == "MIXED_DEBTORS" for i in c.workflow.review.blockers)
    assert any(i.code == "FUND_SOURCE_UNVERIFIED" for i in c.workflow.review.blockers)
    _assert_full_closure(dist_blocked, c.workflow.snapshot)

    # 情形 B：录入并核对「单独承担责任」→ 各自资金仅清偿各自债务，互不混同
    rel = c.add_liability("sole", ["张三", "李四"], basis="（2026）执401号、402号")
    c.verify_liability(rel.id, "核对法官", "分别独立承担债务")
    assert c.compute(CUTOFF) is not None
    dist_sole = c.distribute("0", "0")
    assert dist_sole is not None
    paid = {l.creditor: l.total for l in dist_sole.lines}
    assert paid == {"债权人甲": Decimal("60000.00"), "债权人乙": Decimal("30000.00")}
    # 资金来源尚未逐笔人工核实 → 仍阻断正式方案
    assert any(i.code == "FUND_SOURCE_UNVERIFIED" for i in c.workflow.review.blockers)
    _assert_full_closure(dist_sole, c.workflow.snapshot)

    # 核实两笔资金来源、核实事实与规则、完成复核签署 → 可导出正式方案
    v1 = c.verify_fund_source(f1.source_id, "核对法官", "核对银行回单")
    v2 = c.verify_fund_source(f2.source_id, "核对法官", "核对缴款回单")
    assert v1.verify_status == FUND_VERIFY_VERIFIED
    assert v2.verify_status == FUND_VERIFY_VERIFIED
    _complete_review_all(c, actor="核对法官")
    assert c.formal_ready() is True
    assert "FUND_SOURCE_UNVERIFIED" not in c.review_blockers()
    paths = c.export(tmp_path / "multi_debtor_formal", debtor="张三、李四")
    assert all(not p.name.startswith("草稿") for p in paths.values())

    # 未知来源资金绝不允许标记为已核实
    f_unk = c.add_fund_source("5000", source_type=FUND_SOURCE_UNKNOWN, source_name="不明来款")
    assert f_unk.verify_status == FUND_VERIFY_UNKNOWN
    with pytest.raises(ValueError, match="不得标记为已核实"):
        c.verify_fund_source(f_unk.source_id, "核对法官")


# ---------------------------------------------------------------- 5. 优先权开关与实际算法一致


def test_priority_toggle_matches_algorithm():
    # 5a. 引擎层（资产模式）：settle_priority_first=True 与 False 实际结果严格受开关控制
    asset = EnforcementAsset(
        asset_id="A1", asset_name="抵押厂房", debtor="张三",
        actual_received_amount=Decimal("100000"), remainder_to_common=True, verified=True, status="received",
    )
    c1 = Case(id="c1", case_no="（2026）执501号", debtor="张三")
    c1.claims.append(
        Claim(
            id="cl1", creditor="抵押银行", principal=Decimal("100000"),
            priority=Priority(
                type="mortgage", asset_id="A1", secured_amount=Decimal("80000"),
                rank=1, registered=True, scope="主债权及利息", verified=True,
            ),
        )
    )
    c2 = Case(id="c2", case_no="（2026）执502号", debtor="张三")
    c2.claims.append(Claim(id="cl2", creditor="普通债权人", principal=Decimal("100000")))

    wf_on = run_workflow(
        cases=[c1, c2], cutoff=CUTOFF, lpr=LprTable([]), rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("100000"), settle_priority_first=True),
        assets=[asset],
    )
    lines_on = {l.creditor: l for l in wf_on.distribution.lines}
    assert lines_on["抵押银行"].priority_amount == Decimal("80000.00")
    assert lines_on["抵押银行"].ordinary_amount > Decimal("0.00")
    assert not any(i.code == "PRIORITY_NOT_SETTLED" for i in wf_on.review.errors)

    wf_off = run_workflow(
        cases=[c1, c2], cutoff=CUTOFF, lpr=LprTable([]), rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("100000"), settle_priority_first=False),
        assets=[asset],
    )
    lines_off = {l.creditor: l for l in wf_off.distribution.lines}
    assert lines_off["抵押银行"].priority_amount == Decimal("0.00"), "关闭开关时算法不得偷偷优先受偿"
    assert lines_off["抵押银行"].ordinary_amount == Decimal("50000.00")
    assert lines_off["普通债权人"].ordinary_amount == Decimal("50000.00")
    assert any(i.code == "PRIORITY_NOT_SETTLED" for i in wf_off.review.errors)
    assert wf_off.review.passed is False
    _assert_full_closure(wf_on.distribution, wf_on.snapshot)
    _assert_full_closure(wf_off.distribution, wf_off.snapshot)


def test_mobile_ui_priority_toggle_locked_and_fund_source_popup(tmp_path):
    # 5b. 手机端 UI（若安装 Kivy）：单池模式可用，资产模式禁用并说明原因，支持 0 普通到账与资金来源明细弹窗
    pytest.importorskip("kivy")
    import os
    from app.mobile.app import ExecFundApp

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    os.environ["EXECFUND_MOBILE_DB"] = str(tmp_path / "ui_toggle.db")
    try:
        app = ExecFundApp()
        app.build()
        app.on_unlock("UiPass-123", "UiPass-123")
        mc = app.controller

        # 第 1 步允许填 0（仅有标的物处置款场景）
        app.goto_task_new()
        s_new = app.sm.get_screen("task_new")
        s_new.ids.name.text = "UI校验任务"
        s_new.ids.debtor.text = "张三"
        s_new.ids.amount.text = "0"
        s_new.ids.cutoff.text = "2026-01-31"
        app.submit_task_new()
        assert mc.task is not None and mc.task.amount == "0"

        case = mc.new_case("（2026）执503号", "张三")
        case.claims.append(Claim(id="cl-ui", creditor="甲", principal=Decimal("50000")))
        mc.save_case(case)
        mc.attach_cases([case.id])

        # 无标的物/无优先权（单池模式）：开关可操作
        app.goto_task_fund()
        s_fund = app.sm.get_screen("task_fund")
        assert s_fund.ids.priority_first.disabled is False
        s_fund.ids.fund_amount.text = "10000"
        s_fund.ids.priority_first.active = False
        assert app._fund_values()["priority_first"] is False

        # 添加标的物进入资产模式：开关被锁定为开启且禁用，并给出原因说明
        mc.new_asset(
            "测试车辆", asset_type="vehicle", debtor="张三", status="received",
            actual_received_amount=Decimal("80000"), remainder_to_common=True,
        )
        app.refresh_assets()
        assert s_fund.ids.priority_first.disabled is True
        assert s_fund.ids.priority_first.active is True
        assert "不可关闭" in s_fund.ids.priority_first_hint.text

        # 普通到账为 0 + 执行费 2000（<= 标的物净额 80000）：_fund_values 校验通过
        s_fund.ids.fund_amount.text = "0"
        s_fund.ids.fund_fee.text = "2000"
        s_fund.ids.fund_other.text = "0"
        vals = app._fund_values()
        assert vals["amount"] == Decimal("0")
        assert vals["execution_fee"] == Decimal("2000")
        assert vals["priority_first"] is True

        # 资金来源明细弹窗能够正常打开并关闭
        app.open_fund_source_form()
        app.on_stop()
    finally:
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db


# ---------------------------------------------------------------- 6. 不同被执行人的财产和债权错误关联时阻断


def test_cross_debtor_asset_claim_mismatch_and_special_ownership_blocked(session):
    c = session.controller
    c.new_task(name="跨主体与特殊权属核验", debtor="张三", cutoff=CUTOFF, amount="0")
    case_zs = c.new_case("（2026）执601号", "张三")
    case_zs.claims.append(
        Claim(
            id="cl-zs",
            creditor="误关联银行",
            principal=Decimal("200000"),
            priority=Priority(
                type="mortgage",
                secured_amount=Decimal("150000"),
                rank=1,
                registered=True,
                scope="全部本息",
            ),
        )
    )
    case_ls = c.new_case("（2026）执602号", "李四")
    case_ls.claims.append(Claim(id="cl-ls", creditor="李四债权人", principal=Decimal("200000")))
    c.save_case(case_zs)
    c.save_case(case_ls)
    c.attach_cases([case_zs.id, case_ls.id])

    # 李四名下的房产被误挂到张三的抵押债权，且关联了张三的案号
    asset_ls = c.new_asset(
        "李四房产",
        asset_type="real_estate",
        debtor="李四",
        status="received",
        actual_received_amount=Decimal("300000"),
        remainder_to_common=True,
        execution_case_ids=[case_zs.id],
    )
    case_zs = c.case(case_zs.id)
    case_zs.claims[0].priority.asset_id = asset_ls.asset_id
    c.save_case(case_zs)

    # 即使两人为单独责任，也不得允许张三的抵押权从李四的房产优先受偿
    rel = c.add_liability("sole", ["张三", "李四"], basis="分别执行")
    c.verify_liability(rel.id, "核对法官")

    assert c.compute(CUTOFF) is not None
    dist = c.distribute("0", "0")
    assert dist is not None
    lines = {l.creditor: l for l in dist.lines}
    assert lines["误关联银行"].priority_amount == Decimal("0.00"), "跨被执行人错误关联不得优先受偿"
    blocker_codes = {i.code for i in c.workflow.review.blockers}
    assert "PRIORITY_DEBTOR_MISMATCH" in blocker_codes
    assert "ASSET_CASE_DEBTOR_MISMATCH" in blocker_codes
    _assert_full_closure(dist, c.workflow.snapshot)

    # 人工核对优先权时也必须拒绝确认
    with pytest.raises(ValueError, match="不一致"):
        c.verify_priority(case_zs.id, 0, "核对法官")


def test_co_owned_and_third_party_security_require_manual_confirmation(session):
    c = session.controller
    c.new_task(name="共同财产与第三人担保", debtor="张三", cutoff=CUTOFF, amount="0")
    case_zs = c.new_case("（2026）执603号", "张三")
    case_zs.claims.append(
        Claim(
            id="cl-tp",
            creditor="担保债权银行",
            principal=Decimal("100000"),
            priority=Priority(
                type="mortgage",
                secured_amount=Decimal("80000"),
                rank=1,
                registered=True,
                scope="8万元本息范围",
                third_party_security=True,
            ),
        )
    )
    case_zs.claims.append(Claim(id="cl-ord", creditor="普通债权人", principal=Decimal("100000")))
    c.save_case(case_zs)
    c.attach_cases([case_zs.id])

    # 共同财产未核实共有份额 → 净额整体滞留，不得自动分配，且拒绝核对确认
    co_asset = c.new_asset(
        "夫妻共有房产",
        asset_type="real_estate",
        debtor="张三",
        status="received",
        actual_received_amount=Decimal("200000"),
        remainder_to_common=True,
        ownership_type=ASSET_OWNER_CO_OWNED,
        owner_name="王某（配偶）",
        share_confirmed=False,
    )
    # 第三人提供担保财产未核实担保关系 → 不得自动优先受偿，且剩余款项不得并入被执行人普通分配
    tp_asset = c.new_asset(
        "第三人抵押商铺",
        asset_type="real_estate",
        debtor="第三人物保人丙",
        status="received",
        actual_received_amount=Decimal("120000"),
        remainder_to_common=True,
        ownership_type=ASSET_OWNER_THIRD_PARTY,
        owner_name="第三人物保人丙",
        share_confirmed=False,
    )
    case_zs = c.case(case_zs.id)
    case_zs.claims[0].priority.asset_id = tp_asset.asset_id
    c.save_case(case_zs)

    assert c.compute(CUTOFF) is not None
    dist = c.distribute("0", "0")
    assert dist is not None
    assert dist.allocated_total == Decimal("0.00")
    codes = {i.code for i in c.workflow.review.blockers}
    assert {"ASSET_CO_OWNED_UNCONFIRMED", "THIRD_PARTY_SECURITY_UNVERIFIED", "THIRD_PARTY_REMAINDER_FORBIDDEN"} <= codes
    _assert_full_closure(dist, c.workflow.snapshot)

    # 未核实份额 / 未核实第三人担保时，verify_asset 拒绝通过
    with pytest.raises(ValueError, match="共有份额"):
        c.verify_asset(co_asset.asset_id, "核对法官")
    with pytest.raises(ValueError, match="第三人"):
        c.verify_asset(tp_asset.asset_id, "核对法官")

    # 人工核实第三人担保并将剩余款项改为不并入，核实共同财产份额后，第三人担保受偿 8 万、余款 4 万归物保人（不进普通池）
    tp_asset = c.asset(tp_asset.asset_id)
    tp_asset.share_confirmed = True
    tp_asset.remainder_to_common = False
    c.save_asset(tp_asset)
    c.verify_asset(tp_asset.asset_id, "核对法官", "已核对抵押合同与登记")
    c.verify_priority(case_zs.id, 0, "核对法官", "已核对第三人物保顺位")

    co_asset = c.asset(co_asset.asset_id)
    co_asset.share_confirmed = True
    c.save_asset(co_asset)
    c.verify_asset(co_asset.asset_id, "核对法官", "已按生效分割裁定核实被执行人份额")

    assert c.compute(CUTOFF) is not None
    dist2 = c.distribute("0", "0")
    assert dist2 is not None
    lines2 = {l.creditor: l for l in dist2.lines}
    assert lines2["担保债权银行"].priority_amount == Decimal("80000.00")
    assert dist2.held_remainder == Decimal("40000.00"), "第三人担保剩余 4 万元归物保人，不得并入被执行人普通分配池"
    assert dist2.unattributed_total == Decimal("0.00")
    _assert_full_closure(dist2, c.workflow.snapshot)


def test_priority_holder_mismatch_and_unknown_asset_ownership_blocked():
    asset = EnforcementAsset(
        asset_id="A-unk", asset_name="权属不明房产", debtor="张三",
        actual_received_amount=Decimal("100000"), ownership_type=ASSET_OWNER_UNKNOWN,
        remainder_to_common=True, status="received",
    )
    asset2 = EnforcementAsset(
        asset_id="A-ok", asset_name="正常房产", debtor="张三",
        actual_received_amount=Decimal("100000"), remainder_to_common=True, verified=True, status="received",
    )
    case = Case(id="c1", case_no="（2026）执604号", debtor="张三")
    case.claims.append(
        Claim(
            id="cl1", creditor="申请执行人甲", principal=Decimal("100000"),
            priority=Priority(
                type="mortgage", asset_id="A-ok", secured_amount=Decimal("80000"),
                rank=1, registered=True, scope="本息", holder="案外人丁", verified=False,
            ),
        )
    )
    wf = run_workflow(
        cases=[case], cutoff=CUTOFF, lpr=LprTable([]), rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("200000")),
        assets=[asset, asset2],
    )
    assert wf.distribution.lines[0].priority_amount == Decimal("0.00")
    codes = {i.code for i in wf.review.blockers}
    assert {"ASSET_OWNERSHIP_UNKNOWN", "PRIORITY_HOLDER_MISMATCH"} <= codes
    _assert_full_closure(wf.distribution, wf.snapshot)


# ---------------------------------------------------------------- 7. 资金总额、费用、分配额和余额闭合


def test_full_fund_fee_allocation_and_balance_closure(session):
    c = session.controller
    c.new_task(name="全口径资金闭合测试", debtor="张三", cutoff=CUTOFF, amount="25000")
    c.save_task(unknown_fund_amount="15000")
    c1 = c.new_case("（2026）执701号", "张三")
    c1.claims.append(
        Claim(
            id="cl1", creditor="一顺位银行", principal=Decimal("80000"),
            priority=Priority(
                type="mortgage", secured_amount=Decimal("60000"),
                rank=1, registered=True, scope="本息",
            ),
        )
    )
    c2 = c.new_case("（2026）执702号", "张三")
    c2.claims.append(Claim(id="cl2", creditor="普通债权人", principal=Decimal("50000")))
    c.save_case(c1)
    c.save_case(c2)
    c.attach_cases([c1.id, c2.id])

    a1 = c.new_asset(
        "房产A", asset_type="real_estate", debtor="张三", status="received",
        disposal_amount=Decimal("125000"), actual_received_amount=Decimal("120000"),
        expense_items=[AssetExpense("评估费", Decimal("4000")).to_dict()],
        remainder_to_common=True,
    )
    c.new_asset(
        "房产B", asset_type="real_estate", debtor="张三", status="received",
        actual_received_amount=Decimal("50000"),
        remainder_to_common=False,
    )
    c1 = c.case(c1.id)
    c1.claims[0].priority.asset_id = a1.asset_id
    c.save_case(c1)

    # 显式登记一条标的物资金来源，验证不会重复计入资产总额
    c.add_fund_source(
        "120000", source_type=FUND_SOURCE_ASSET, debtor="张三",
        asset_id=a1.asset_id, source_name="房产A拍卖款",
    )

    assert c.compute(CUTOFF) is not None
    dist = c.distribute("25000", "3000", court_costs="2000")
    assert dist is not None, c.last_error

    # 总额 = 普通 25000 + 标的物(120000+50000) + 不明 15000 = 210000（绝不重复计入 120000）
    rec = dist.reconciliation
    assert rec["gross_funds"] == "210000.00"
    assert rec["common_gross"] == "25000.00"
    assert rec["asset_gross"] == "170000.00"
    assert rec["unknown_source_amount"] == "15000.00"
    assert rec["asset_expenses"] == "4000.00"
    assert rec["fee_deducted"] == "5000.00"
    assert rec["priority_paid"] == "60000.00"
    assert rec["held_remainder"] == "50000.00"
    # 普通池 = 房产A剩余(120000-4000-60000=56000) + 普通25000 - 费用5000 = 76000
    # 剩余债权 = (80000-60000=20000) + 50000 = 70000 → 已分配普通 70000，未分配余额 6000
    assert dist.distributable == Decimal("136000.00")
    assert dist.allocated_total == Decimal("130000.00")
    assert dist.unallocated == Decimal("6000.00")
    _assert_full_closure(dist, c.workflow.snapshot)

    # 篡改快照任意关键金额必须被 validate_consistency 拦截
    tampered = copy.deepcopy(c.workflow.snapshot)
    tampered["distribution"]["reconciliation"]["gross_funds"] = "999999.00"
    tampered["payload_hash"] = compute_payload_hash({k: v for k, v in tampered.items() if k != "payload_hash"})
    errs = validate_consistency(tampered)
    assert errs and any("资金" in e for e in errs)


# ---------------------------------------------------------------- 8. 三种导出文件金额一致


def test_word_excel_pdf_identical_snapshot_and_amounts(session, tmp_path):
    c = session.controller
    c.new_task(name="三件同源导出一致", debtor="张三", cutoff=CUTOFF, amount="30000")
    c1 = c.new_case("（2026）执801号", "张三")
    c1.claims.append(
        Claim(
            id="cl1", creditor="抵押银行", principal=Decimal("200000"),
            priority=Priority(
                type="mortgage", secured_amount=Decimal("150000"),
                rank=1, registered=True, registration_date=date(2024, 3, 1),
                scope="本金及利息",
            ),
        )
    )
    c2 = c.new_case("（2026）执802号", "张三")
    c2.claims.append(Claim(id="cl2", creditor="普通供应商", principal=Decimal("150000")))
    c.save_case(c1)
    c.save_case(c2)
    c.attach_cases([c1.id, c2.id])

    asset = c.new_asset(
        "工业厂房",
        asset_type="real_estate",
        debtor="张三",
        status="received",
        disposal_amount=Decimal("235000"),
        actual_received_amount=Decimal("225000"),
        expense_items=[AssetExpense("评估费", Decimal("5000")).to_dict()],
        remainder_to_common=True,
    )
    c1 = c.case(c1.id)
    c1.claims[0].priority.asset_id = asset.asset_id
    c.save_case(c1)

    assert c.compute(CUTOFF) is not None
    dist = c.distribute("30000", "3000", court_costs="2000")
    assert dist is not None, c.last_error
    snapshot_id = _complete_review_all(c, actor="导出复核法官")
    assert c.formal_ready() is True

    snap = c.workflow.snapshot
    rec = snap["distribution"]["reconciliation"]
    # 核对无重复计算：普通 30000 + 标的物 225000 = 255000
    assert rec["gross_funds"] == "255000.00"
    assert snap["distribution"]["request"]["amount"] == "255000.00"
    _assert_full_closure(c.workflow.distribution, snap)

    paths = c.export(tmp_path / "out", debtor="张三")
    assert set(paths) == {"word", "receipt", "minutes", "excel", "pdf"}

    # ---- 读取 Word（正式方案 + 内部评议笔录） ----
    from docx import Document

    doc = Document(str(paths["word"]))
    word_chunks = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            word_chunks.extend(cell.text for cell in row.cells)
    word_text = "\n".join(word_chunks)

    minutes_doc = Document(str(paths["minutes"]))
    minutes_text = "\n".join(p.text for p in minutes_doc.paragraphs)

    # ---- 读取 PDF ----
    pypdf = pytest.importorskip("pypdf")
    reader = pypdf.PdfReader(str(paths["pdf"]))
    pdf_text = "".join(page.extract_text() or "" for page in reader.pages)

    # ---- 读取 Excel ----
    from openpyxl import load_workbook

    wb = load_workbook(paths["excel"])
    info_map = {row[0]: row[1] for row in wb["基本信息"].iter_rows(values_only=True) if row and row[0]}
    sum_map = {row[0]: row[1] for row in wb["执行款总表"].iter_rows(min_row=4, values_only=True) if row and row[0]}
    dist_meta = {row[0]: row[1] for row in wb["分配结果"].iter_rows(values_only=True) if row and row[0]}
    asset_sheet_rows = list(wb["执行标的物明细"].iter_rows(min_row=2, values_only=True))
    checks = list(wb["余额校验"].iter_rows(min_row=2, values_only=True))

    # 1) 同一核算快照标识与指纹：内部存档（Excel、评议笔录）完整保留；当事人正式版（Word、PDF）不出现内部技术字样
    assert info_map["快照编号"] == snapshot_id
    assert info_map["快照指纹"] == snap["payload_hash"]
    assert snapshot_id in minutes_text and snap["payload_hash"] in minutes_text
    assert snapshot_id not in word_text and snap["payload_hash"] not in word_text
    assert snapshot_id not in pdf_text and snap["payload_hash"] not in pdf_text

    # 2) Excel 三张汇总表的到位资金完全一致（不再出现重复计算）
    assert abs(float(info_map["到位款项"]) - 255000.00) < 0.005
    assert abs(float(dist_meta["到位款项"]) - 255000.00) < 0.005
    assert abs(float(sum_map["到位资金合计"]) - 255000.00) < 0.005
    assert abs(float(sum_map["普通到账款合计"]) - 30000.00) < 0.005
    assert abs(float(sum_map["标的物处置到账合计"]) - 225000.00) < 0.005
    assert abs(float(sum_map["标的物处置费用"]) - 5000.00) < 0.005
    assert abs(float(sum_map["执行费、诉讼费（实际扣除）"]) - 5000.00) < 0.005
    assert abs(float(sum_map["可分配合计"]) - float(Decimal(rec["distributable"]))) < 0.005
    assert abs(float(sum_map["已分配合计"]) - float(Decimal(rec["allocated_total"]))) < 0.005
    assert abs(float(sum_map["未分配余额"]) - float(Decimal(rec["unallocated"]))) < 0.005
    assert abs(float(asset_sheet_rows[0][5]) - 235000.00) < 0.005  # 成交金额
    assert abs(float(asset_sheet_rows[0][6]) - 225000.00) < 0.005  # 实际到账
    assert "资金来源明细" in wb.sheetnames
    assert checks and all(row[4] == "一致" for row in checks if row and row[0])

    # 3) Word 与 PDF 均与 Excel / 快照逐项金额一致（含成交金额、总到位、费用、可分配、已分配、各债权人分配额与剩余额）
    expected_strings = [
        fmt(rec["gross_funds"]),
        fmt(rec["common_gross"]),
        fmt(rec["asset_gross"]),
        fmt(rec["asset_expenses"]),
        fmt(rec["fee_deducted"]),
        fmt(rec["priority_paid"]),
        fmt(rec["distributable"]),
        fmt(rec["allocated_total"]),
        fmt("235000"),  # 成交金额在 Word/PDF 标的物表中与 Excel 一致
    ]
    for line in snap["distribution"]["lines"]:
        expected_strings.append(fmt(line["total"]))
        expected_strings.append(fmt(line["remaining_after"]))

    for expected in expected_strings:
        assert expected in word_text, f"Word 缺少金额 {expected}"
        assert expected in pdf_text, f"PDF 缺少金额 {expected}"
