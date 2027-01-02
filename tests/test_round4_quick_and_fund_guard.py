"""第四轮修复回归测试：防资金重复计算、资金核实与归属分离、快速计算与完整计算双入口。

覆盖第四轮任务书全部验收要求：
1. 普通到账金额与逐笔资金来源互斥，不会重复计入（同额去重、异额阻断、来源不明互斥、重复 source_id 去重）；
2. 资金核实与归属分离：单一被执行人不代表资金已核实，未经必要核实的资金阻断正式分配与正式导出，修改金额后核实失效；
3. 快速计算（默认入口）：自动读取已有案件/债权/余额，费用默认 0，支持修改金额快速重算，默认草稿并经复核后正式导出；
4. 快速模式边界：多被执行人、多笔/不明资金来源、标的物、优先权、责任关系均提示转入完整计算，且转入后保留数据；
5. 快速模式与完整模式共用同一引擎，相同输入（按比例/按顺序、按本金/按总额）计算结果与三件导出完全一致；
6. 无头 Kivy 手机端 UI 集成验证（QuickCalcScreen、Step 3 防重禁用、Step 5 资金核实按钮）。
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

import pytest

from app.core.distribution import (
    BASIS_PRINCIPAL,
    BASIS_TOTAL,
    MODE_PROPORTIONAL,
    MODE_SEQUENTIAL,
    DistributionRequest,
    distribute,
)
from app.core.interest import LprTable
from app.core.models import (
    FUND_SOURCE_COMMON,
    FUND_SOURCE_UNKNOWN,
    AssetExpense,
    Case,
    Claim,
    FundSource,
    Payment,
    Priority,
    RateSegment,
)
from app.core.money import fmt
from app.core.settlement import compute_cases
from app.export.snapshot import validate_consistency
from app.mobile.controller import open_session
from app.rules.engine import RuleSet
from app.service import run_workflow

from helpers import confirm_all_rules

CUTOFF = date(2026, 1, 31)


@pytest.fixture()
def session(tmp_path):
    s = open_session(tmp_path / "round4.db", "Round4-Pass-123")
    yield s
    s.store.close()


def _seed_single_debtor_cases(c, debtor: str = "张三"):
    c1 = c.new_case("（2026）执401号", debtor)
    c1.measure_date = date(2025, 1, 10)
    c1.claims.append(
        Claim(
            id="cl-r4-1",
            creditor="债权人甲",
            principal=Decimal("100000"),
            court_costs=Decimal("1200"),
            rate_segments=[RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.06"))],
            interest_start=date(2025, 1, 1),
            payments=[Payment(date=date(2025, 6, 1), amount=Decimal("10000"), kind="voluntary")],
        )
    )
    c2 = c.new_case("（2026）执402号", debtor)
    c2.measure_date = date(2025, 3, 15)
    c2.claims.append(
        Claim(
            id="cl-r4-2",
            creditor="债权人乙",
            principal=Decimal("50000"),
            rate_segments=[RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.05"))],
            interest_start=date(2025, 1, 1),
        )
    )
    c.save_case(c1)
    c.save_case(c2)
    return c1, c2


# ---------------------------------------------------------------- 1. 防止资金重复计算


def test_duplicate_common_and_itemized_same_amount_never_double_counted(session):
    """普通到账金额与逐笔普通资金来源填写相同总额时，必须按逐笔明细口径单次计入，绝不翻倍。"""
    c = session.controller
    c1, c2 = _seed_single_debtor_cases(c, "张三")
    c.new_task(name="防重复同额测试", debtor="张三", cutoff=CUTOFF, amount="90000")
    c.attach_cases([c1.id, c2.id])

    # 在任务已有普通到账 90000 的前提下，又在逐笔资金来源中录入了合计 90000 的两笔普通资金
    f1 = c.add_fund_source("60000", source_type=FUND_SOURCE_COMMON, debtor="张三", source_name="工行扣划")
    f2 = c.add_fund_source("30000", source_type=FUND_SOURCE_COMMON, debtor="张三", source_name="主动履行")
    assert c.common_fund_mode() == "itemized"
    assert c.itemized_common_total() == Decimal("90000.00")

    # 汇总口径不能叠加为 180000
    totals = c.fund_totals_summary("90000")
    assert totals["common_gross"] == Decimal("90000.00")
    assert totals["gross_funds"] == Decimal("90000.00")

    assert c.compute(CUTOFF) is not None
    dist = c.distribute("90000", "0")
    assert dist is not None, c.last_error
    assert dist.reconciliation["common_gross"] == "90000.00"
    assert dist.reconciliation["gross_funds"] == "90000.00"
    assert dist.distributable == Decimal("90000.00")
    assert dist.allocated_total == Decimal("90000.00")
    assert validate_consistency(c.workflow.snapshot) == []
    # 两条逐笔明细都未核实 → 必须阻断正式导出
    assert "FUND_SOURCE_UNVERIFIED" in c.review_blockers()
    assert f1 is not None and f2 is not None


def test_conflicting_common_and_itemized_amount_rejected_and_not_summed(session):
    """普通到账金额与逐笔普通资金来源合计不一致时，拒绝叠加并明确提示两种方式互斥。"""
    c = session.controller
    c1, c2 = _seed_single_debtor_cases(c, "张三")
    c.new_task(name="防重复冲突测试", debtor="张三", cutoff=CUTOFF, amount="80000")
    c.attach_cases([c1.id, c2.id])
    c.add_fund_source("50000", source_type=FUND_SOURCE_COMMON, debtor="张三", source_name="银行扣划")

    # 即使调用方传入 80000，totals 也绝不叠加为 130000
    assert c.fund_totals_summary("80000")["common_gross"] == Decimal("50000.00")
    assert c.compute(CUTOFF) is not None
    assert c.distribute("80000", "0") is None
    assert "互斥" in c.last_error or "不一致" in c.last_error

    # 清零快捷普通到账后以逐笔明细为准正常计算（仅 50000）
    dist = c.distribute("0", "0")
    assert dist is not None, c.last_error
    assert dist.reconciliation["common_gross"] == "50000.00"
    assert dist.distributable == Decimal("50000.00")
    assert validate_consistency(c.workflow.snapshot) == []


def test_duplicate_unknown_and_engine_source_id_deduped(session):
    """来源不明快捷框与逐笔来源不明明细互斥；引擎层重复 source_id 去重；同金额同来源重复录入触发复核警告。"""
    c = session.controller
    c1, _ = _seed_single_debtor_cases(c, "张三")
    c.new_task(name="不明款与同单防重", debtor="张三", cutoff=CUTOFF, amount="50000")
    c.attach_cases([c1.id])
    c.save_task(unknown_fund_amount="10000")
    c.add_fund_source("10000", source_type=FUND_SOURCE_UNKNOWN, source_name="待核对入账")
    # 相同金额不翻倍（仍为 10000，不是 20000）
    assert c.fund_totals_summary("50000")["unknown_gross"] == Decimal("10000.00")
    assert c.compute(CUTOFF) is not None
    dist = c.distribute("50000", "0")
    assert dist is not None, c.last_error
    assert dist.reconciliation["unknown_source_amount"] == "10000.00"

    # 不一致的来源不明金额直接拦截
    c.save_task(unknown_fund_amount="25000")
    assert c.distribute("50000", "0") is None
    assert "来源不明" in c.last_error

    # 引擎层重复 source_id 去重 + 复核层疑似重复录入警告
    case = Case(id="ce1", case_no="（2026）执499号", debtor="张三")
    case.claims.append(Claim(id="cle1", creditor="甲", principal=Decimal("100000")))
    results = compute_cases([case], CUTOFF, LprTable([]))
    dup_id_a = FundSource(source_id="DUP-1", source_type=FUND_SOURCE_COMMON, amount=Decimal("30000"), debtor="张三", verified=True)
    dup_id_b = FundSource(source_id="DUP-1", source_type=FUND_SOURCE_COMMON, amount=Decimal("30000"), debtor="张三", verified=True)
    out = distribute(results, DistributionRequest(amount=Decimal("30000")), pool_sources=[dup_id_a, dup_id_b])
    assert out.reconciliation["common_gross"] == "30000.00"
    assert any("重复出现" in w for w in out.warnings)

    # 两个不同 source_id 但完全同金额同来源的明细触发 DUPLICATE_FUND_SOURCE 复核提示
    s1 = FundSource(source_id="F1", source_type=FUND_SOURCE_COMMON, amount=Decimal("20000"), debtor="张三", source_name="工行扣划", verified=True)
    s2 = FundSource(source_id="F2", source_type=FUND_SOURCE_COMMON, amount=Decimal("20000"), debtor="张三", source_name="工行扣划", verified=True)
    wf = run_workflow(
        cases=[case], cutoff=CUTOFF, lpr=LprTable([]), rule_set=RuleSet.load(),
        request=DistributionRequest(amount=Decimal("40000")), funds=[s1, s2],
    )
    assert any(i.code == "DUPLICATE_FUND_SOURCE" for i in wf.review.warnings)


# ---------------------------------------------------------------- 2. 资金核实与归属分离


def test_single_debtor_common_fund_not_auto_verified_and_blocks_formal(session, tmp_path):
    """单一被执行人仅明确归属，不得自动标记资金已核实；未经核实阻断正式分配与正式导出；改金额后核实失效。"""
    c = session.controller
    c1, c2 = _seed_single_debtor_cases(c, "张三")
    c.new_task(name="单被执行人核实隔离", debtor="张三", cutoff=CUTOFF, amount="60000")
    c.attach_cases([c1.id, c2.id])

    assert c.compute(CUTOFF) is not None
    dist = c.distribute("60000", "500")
    assert dist is not None, c.last_error
    # 归属已填为张三，但核实状态必须为 False
    snap_funds = c.workflow.snapshot.get("funds") or []
    assert len(snap_funds) == 1
    assert snap_funds[0]["debtor"] == "张三"
    assert snap_funds[0]["verified"] is False
    assert c.needs_common_fund_verification() is True
    assert "FUND_SOURCE_UNVERIFIED" in c.review_blockers()

    # 即使完成关键事实和全部适用规则确认，只要资金未核实，仍阻断正式复核与正式导出
    c.set_key_fact("bankruptcy_accepted", "no")
    c.set_key_fact("cross_criminal", "no")
    confirm_all_rules(c, actor="承办法官")
    assert "FUND_SOURCE_UNVERIFIED" in c.review_blockers()
    assert c.workflow.review.formal_ready is False
    assert c.formal_ready() is False
    with pytest.raises(RuntimeError, match="阻断"):
        c.confirm_review("承办法官", "尝试跳过资金核实")
    with pytest.raises(RuntimeError, match="阻断"):
        c.export(tmp_path / "blocked_formal")

    # 允许导出草稿
    draft_paths = c.export(tmp_path / "draft_only", draft=True)
    assert all(p.name.startswith("草稿-待复核-") for p in draft_paths.values())

    # 显式人工核实资金后，阻断立即解除并允许正式复核与正式导出
    verified = c.verify_common_fund("承办法官", note="已核对工行扣划回单", source_name="工行扣划")
    assert verified.verified is True
    assert "FUND_SOURCE_UNVERIFIED" not in c.review_blockers()
    assert c.workflow.review.formal_ready is True
    c.confirm_review("承办法官", "资金与债权均已核实")
    assert c.formal_ready() is True
    formal_paths = c.export(tmp_path / "formal_ok")
    assert all(not p.name.startswith("草稿") for p in formal_paths.values())

    # 修改普通到账金额后，原资金核实状态与复核签署必须立即失效
    c.save_task(amount="70000")
    assert c.task.common_fund_verified is False
    assert c.formal_ready() is False
    assert c.distribute("70000", "500") is not None
    assert "FUND_SOURCE_UNVERIFIED" in c.review_blockers()


def test_single_debtor_asset_mode_common_fund_also_requires_verification(session):
    """资产模式下单一被执行人同时有普通到账款时，普通到账款同样不得自动标为已核实。"""
    c = session.controller
    c1, _ = _seed_single_debtor_cases(c, "张三")
    c.new_task(name="单被执行人资产+普通", debtor="张三", cutoff=CUTOFF, amount="10000")
    c.attach_cases([c1.id])
    asset = c.new_asset(
        "测试车辆", asset_type="vehicle", debtor="张三", status="received",
        actual_received_amount=Decimal("50000"), remainder_to_common=True,
    )
    c.verify_asset(asset.asset_id, "核对法官", "核对拍卖到账")
    assert c.compute(CUTOFF) is not None
    assert c.distribute("10000", "0") is not None
    c.set_key_fact("bankruptcy_accepted", "no")
    c.set_key_fact("cross_criminal", "no")
    confirm_all_rules(c, actor="核对法官")
    assert "FUND_SOURCE_UNVERIFIED" in c.review_blockers()
    c.verify_common_fund("核对法官", "已核对普通扣划到账")
    assert "FUND_SOURCE_UNVERIFIED" not in c.review_blockers()


# ---------------------------------------------------------------- 3. 快速计算常见案件


def test_quick_calculate_common_case_recalculate_and_formal_export(session, tmp_path):
    """快速计算：自动读取已有案件与余额、费用默认 0、改金额快速重算、结果先标草稿、复核后可正式导出。"""
    c = session.controller
    _seed_single_debtor_cases(c, "张三")

    # 自动读取本机已有案件与余额（不要求重复录入）
    options = c.quick_debtor_options(cutoff=CUTOFF)
    assert len(options) == 1 and options[0]["debtor"] == "张三"
    assert options[0]["case_count"] == 2 and options[0]["claim_count"] == 2
    assert Decimal(options[0]["balance_raw"]) > Decimal("140000")

    # 一键快速计算（费用默认 0）
    out1 = c.quick_calculate("60000", cutoff=CUTOFF)
    assert out1["ok"] is True
    assert out1["escalate_to_full"] is False
    assert out1["draft"] is True
    assert out1["closure_ok"] is True
    assert out1["consistency_errors"] == []
    assert out1["distribution"].distributable == Decimal("60000.00")
    assert out1["distribution"].allocated_total == Decimal("60000.00")
    # 不得跳过资金核实与未知法律事实检查
    blockers = set(c.review_blockers())
    assert {"FUND_SOURCE_UNVERIFIED", "KEY_FACT_UNKNOWN", "RULE_UNCONFIRMED"} <= blockers
    assert c.formal_ready() is False

    task_id_first = c.task.id
    # 修改金额与费用后快速重新计算（复用同一任务，不堆积重复任务）
    out2 = c.quick_calculate("85000", "500", other_fees="300", cutoff=CUTOFF, debtor="张三")
    assert out2["ok"] is True
    assert c.task.id == task_id_first
    assert out2["distribution"].distributable == Decimal("84200.00")
    assert out2["distribution"].allocated_total == Decimal("84200.00")
    assert out2["draft"] is True

    # 完成必要核实与复核后方可正式导出 Word / Excel / PDF
    c.set_key_fact("bankruptcy_accepted", "no")
    c.set_key_fact("cross_criminal", "no")
    c.verify_common_fund("复核法官", "已核对案款专户流水", source_name="案款专户扣划")
    confirm_all_rules(c, actor="复核法官")
    c.confirm_review("复核法官", "快速计算复核通过")
    assert c.formal_ready() is True
    paths = c.export(tmp_path / "quick_formal")
    assert set(paths) == {"word", "receipt", "minutes", "excel", "pdf"}
    assert all(not p.name.startswith("草稿") and p.stat().st_size > 1000 for p in paths.values())


# ---------------------------------------------------------------- 4. 快速模式边界与转入完整模式


def test_quick_mode_escalates_all_complex_scenarios_to_full(session):
    """遇到多被执行人、优先权、标的物、多笔/不明资金来源、责任关系时，一律拦截并提示转入完整计算。"""
    c = session.controller
    c1, _ = _seed_single_debtor_cases(c, "张三")
    c_other = c.new_case("（2026）执403号", "李四")
    c_other.claims.append(Claim(id="cl-r4-ls", creditor="债权人丙", principal=Decimal("80000")))
    c.save_case(c_other)

    # 4a. 多被执行人
    res_multi = c.quick_calculate("50000", cutoff=CUTOFF, case_ids=[c1.id, c_other.id])
    assert res_multi["ok"] is False and res_multi["escalate_to_full"] is True
    assert any("多个被执行人" in r for r in res_multi["reasons"])

    # 4b. 存在优先权债权
    c_prio = c.new_case("（2026）执404号", "王五")
    c_prio.claims.append(
        Claim(
            id="cl-r4-p", creditor="抵押银行", principal=Decimal("200000"),
            priority=Priority(type="mortgage", secured_amount=Decimal("150000"), rank=1, registered=True),
        )
    )
    c.save_case(c_prio)
    res_prio = c.quick_calculate("50000", cutoff=CUTOFF, debtor="王五")
    assert res_prio["ok"] is False and res_prio["escalate_to_full"] is True
    assert any("优先权" in r for r in res_prio["reasons"])
    # 一键转入完整计算保留案件与金额
    switched = c.switch_to_full_mode()
    assert switched is not None and switched.entry_mode == "full"
    assert c_prio.id in switched.case_ids
    assert switched.amount == "50000"

    # 4c. 已录入标的物
    c.new_task(name="带标的物任务", debtor="张三", cutoff=CUTOFF, amount="50000")
    c.attach_cases([c1.id])
    c.new_asset(
        "抵押房产", asset_type="real_estate", debtor="张三", status="received",
        actual_received_amount=Decimal("200000"), expense_items=[AssetExpense("评估费", Decimal("2000")).to_dict()],
        remainder_to_common=True,
    )
    res_asset = c.quick_calculate("50000", cutoff=CUTOFF, case_ids=[c1.id])
    assert res_asset["ok"] is False and res_asset["escalate_to_full"] is True
    assert any("标的物" in r for r in res_asset["reasons"])

    # 4d. 多个资金来源 / 来源不明款项
    c.new_task(name="多资金任务", debtor="张三", cutoff=CUTOFF, amount="0")
    c.attach_cases([c1.id])
    c.add_fund_source("30000", source_type=FUND_SOURCE_COMMON, debtor="张三", source_name="笔1")
    c.add_fund_source("20000", source_type=FUND_SOURCE_COMMON, debtor="张三", source_name="笔2")
    res_src = c.quick_calculate("0", cutoff=CUTOFF, case_ids=[c1.id])
    assert res_src["ok"] is False and res_src["escalate_to_full"] is True
    assert any("资金来源" in r for r in res_src["reasons"])

    # 4e. 已录入责任关系
    c.new_task(name="责任关系任务", debtor="张三", cutoff=CUTOFF, amount="50000")
    c.attach_cases([c1.id])
    c.add_liability("sole", ["张三"], basis="（2026）执401号")
    res_lia = c.quick_calculate("50000", cutoff=CUTOFF, case_ids=[c1.id])
    assert res_lia["ok"] is False and res_lia["escalate_to_full"] is True
    assert any("责任关系" in r for r in res_lia["reasons"])


# ---------------------------------------------------------------- 5. 两种模式计算结果完全一致


@pytest.mark.parametrize(
    ("mode", "basis"),
    [
        (MODE_PROPORTIONAL, BASIS_PRINCIPAL),
        (MODE_PROPORTIONAL, BASIS_TOTAL),
        (MODE_SEQUENTIAL, BASIS_PRINCIPAL),
    ],
)
def test_quick_and_full_modes_produce_identical_results(tmp_path, mode, basis):
    """快速计算与完整计算共用同一引擎：相同输入在各分配方式/基数下必须产出完全一致的金额与明细。"""
    s_quick = open_session(tmp_path / f"q_{mode}_{basis}.db", "Same-Pass-123")
    s_full = open_session(tmp_path / f"f_{mode}_{basis}.db", "Same-Pass-123")
    try:
        cq = s_quick.controller
        cf = s_full.controller
        _seed_single_debtor_cases(cq, "张三")
        f1, f2 = _seed_single_debtor_cases(cf, "张三")

        # 入口 1：快速计算
        q_out = cq.quick_calculate(
            "75000", "1200", other_fees="800", mode=mode, basis=basis, cutoff=CUTOFF, debtor="张三"
        )
        assert q_out["ok"] is True
        dq = q_out["distribution"]

        # 入口 2：完整计算（6步流程控制器接口）
        cf.new_task(name="完整核算", debtor="张三", cutoff=CUTOFF, amount="75000", entry_mode="full")
        cf.attach_cases([f1.id, f2.id])
        assert cf.compute(CUTOFF) is not None
        df = cf.distribute("75000", "1200", mode=mode, priority_first=True, court_costs="800", basis=basis)
        assert df is not None

        assert dq.distributable == df.distributable
        assert dq.allocated_total == df.allocated_total
        assert dq.unallocated == df.unallocated
        assert dq.settle_ratio == df.settle_ratio
        assert dq.basis_total == df.basis_total
        assert [(l.case_no, l.creditor, l.priority_amount, l.ordinary_amount, l.total, l.remaining_after) for l in dq.lines] == [
            (l.case_no, l.creditor, l.priority_amount, l.ordinary_amount, l.total, l.remaining_after) for l in df.lines
        ]
        assert cq.review_blockers() == cf.review_blockers()
        assert validate_consistency(cq.workflow.snapshot) == []
        assert validate_consistency(cf.workflow.snapshot) == []
    finally:
        s_quick.store.close()
        s_full.store.close()


# ---------------------------------------------------------------- 6. 无头 Kivy 手机端 UI 集成测试


def test_mobile_ui_quick_calc_dedup_and_review_fund_verify(tmp_path):
    """手机端 UI（若安装 Kivy）：快速计算单页重算、复杂案件转完整计算、第 3 步防重停用、第 5 步资金核实。"""
    pytest.importorskip("kivy")
    from app.mobile.app import ExecFundApp

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    os.environ["EXECFUND_MOBILE_DB"] = str(tmp_path / "ui_round4.db")
    try:
        app = ExecFundApp()
        app.build()
        app.on_unlock("UiPass-456", "UiPass-456")
        mc = app.controller
        mc.set_setting("operator", "测试法官")
        _seed_single_debtor_cases(mc, "张三")

        # 1) 打开快速计算页，自动读取已有案件
        app.goto_quick_calc()
        s_quick = app.sm.get_screen("quick_calc")
        assert app.sm.current == "quick_calc"
        assert "张三" in s_quick.ids.quick_cases_summary.text
        assert s_quick.ids.quick_alert.text == ""

        # 2) 输入到位金额并计算，直接展示草稿结果
        s_quick.ids.quick_amount.text = "60000"
        s_quick.ids.quick_fee.text = "0"
        s_quick.ids.quick_other.text = "0"
        s_quick.ids.quick_cutoff.text = CUTOFF.isoformat()
        app.run_quick_calc()
        assert "草稿" in s_quick.ids.quick_result_head.text
        assert fmt("60000") in s_quick.ids.quick_result_head.text
        assert "FUND_SOURCE_UNVERIFIED" in mc.review_blockers()

        # 3) 修改金额后同页快速重算
        s_quick.ids.quick_amount.text = "80000"
        app.run_quick_calc()
        assert fmt("80000") in s_quick.ids.quick_result_head.text

        # 4) 进入复核页并点击「确认普通到账资金已核实」解除资金阻断
        app.quick_goto_review()
        assert app.sm.current == "task_review"
        s_rev = app.sm.get_screen("task_review")
        assert "待核实" in s_rev.ids.fund_verify_status.text
        s_rev.ids.review_actor.text = "测试法官"
        s_rev.ids.fund_source_desc.text = "工行扣划"
        app.verify_common_fund_now()
        assert "已核实" in s_rev.ids.fund_verify_status.text
        assert "FUND_SOURCE_UNVERIFIED" not in mc.review_blockers()

        # 5) 完整计算第 3 步：录入逐笔普通资金来源后，快捷普通到账自动清零并停用以防重复计算
        app.goto_task_fund()
        mc.add_fund_source("80000", source_type=FUND_SOURCE_COMMON, debtor="张三", source_name="逐笔工行扣划")
        app.refresh_assets()
        s_fund = app.sm.get_screen("task_fund")
        assert s_fund.ids.fund_amount.disabled is True
        assert s_fund.ids.fund_amount.text == "0"
        assert "不会重复计算" in s_fund.ids.fund_amount_hint.text

        # 6) 含优先权案件在快速计算页显示转入完整计算提示并支持一键转入
        c_prio = mc.new_case("（2026）执490号", "赵六")
        c_prio.claims.append(
            Claim(
                id="cl-r4-ui-p", creditor="抵押权人", principal=Decimal("100000"),
                priority=Priority(type="mortgage", secured_amount=Decimal("80000"), rank=1, registered=True),
            )
        )
        mc.save_case(c_prio)
        app.goto_quick_calc()
        app.refresh_quick_cases(preferred_debtor="赵六")
        assert "完整计算" in s_quick.ids.quick_alert.text
        app.escalate_quick_to_full()
        assert app.sm.current in ("task_fund", "task_cases")
        app.on_stop()
    finally:
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db
