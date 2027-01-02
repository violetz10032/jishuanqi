"""第七轮专项回归测试：修正分配方式法律提示、精简快速计算与四要素结构化风险提醒。

验证要求：
1. 删除「先查封的先拿钱」等绝对化或与法定规则倒置的表述；
2. 先识别案件类型、主体类型、参与分配条件与相关权利，再提供适用选项，缺少条件判断时禁止用户随意自选法定清偿顺序；
3. 精简快速计算默认界面：单笔普通债权自动处理、分配基数/截止日期等收进「更多设置」，不确定事项绝不静默用默认值替代法律判断；
4. 复杂情形风险提醒完整包含四要素：发现了什么问题、为什么不能直接计算、用户需要核实什么、下一步应进入哪个操作；
5. 快速与完整计算继续共用同一核心引擎，原有计算结果不发生未经授权的变化。
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.models import (
    DEBTOR_LEGAL_PERSON,
    DEBTOR_NATURAL,
    AssetExpense,
    Claim,
    Priority,
    RateSegment,
)
from app.mobile.controller import open_session

MOBILE_DIR = Path(__file__).resolve().parents[1] / "app" / "mobile"
CUTOFF = date(2026, 1, 31)


# ---------------------------------------------------------------- 1. 静态文案防误导检查


def test_no_absolute_or_inverted_legal_wording_in_mobile_ui():
    """手机端界面及引导文案中不得再出现绝对化或倒置法定规则的表述。"""
    forbidden = (
        "先查封的先拿钱",
        "自然人多为顺序受偿",
        "自然人一般是顺序受偿",
        "企业法人适用参与分配",
        "公平分摊（最常见）",
    )
    for path in sorted(MOBILE_DIR.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for phrase in forbidden:
            assert phrase not in text, f"{path.name} 仍包含易误导表述：{phrase}"


# ---------------------------------------------------------------- 2. 规则驱动的适用条件识别与四要素复杂风险


def test_assess_distribution_options_identifies_case_type_and_blocks_arbitrary_order(tmp_path):
    """先识别主体类型、债权数量、参与分配条件与相关权利，无法确定时不自动下法律结论。"""
    session = open_session(tmp_path / "r7_assess.db", "R7Pass-123")
    try:
        mc = session.controller

        # 1) 单笔普通债权：自动确定，无需用户选顺序
        c_single = mc.new_case("（2026）执701号", "单某", debtor_type=DEBTOR_NATURAL)
        c_single.claims.append(Claim(id="cl-s1", creditor="银行A", principal=Decimal("50000")))
        mc.save_case(c_single)
        a_single = mc.assess_distribution_options(cases=[c_single])
        assert a_single["status"] == "single_claim"
        assert a_single["auto_determined"] is True
        assert a_single["needs_participation_check"] is False
        assert a_single["recommended_mode"] == "proportional"

        # 2) 企业法人多笔普通债权（未核实全部 5 项条件）→ 无法确定，禁止自动锁定或自选顺序
        c_corp1 = mc.new_case("（2026）执702号", "甲公司", debtor_type=DEBTOR_LEGAL_PERSON)
        c_corp1.judgment_no = "（2025）民初702号"
        c_corp1.claims.append(Claim(id="cl-c1", creditor="供货商1", principal=Decimal("80000")))
        mc.save_case(c_corp1)
        c_corp2 = mc.new_case("（2026）执703号", "甲公司", debtor_type=DEBTOR_LEGAL_PERSON)
        c_corp2.judgment_no = "（2025）民初703号"
        c_corp2.claims.append(Claim(id="cl-c2", creditor="供货商2", principal=Decimal("60000")))
        mc.save_case(c_corp2)
        a_corp_missing = mc.assess_distribution_options(cases=[c_corp1, c_corp2])
        assert a_corp_missing["status"] == "undetermined"
        assert a_corp_missing["allowed_modes"] == []
        assert a_corp_missing["recommended_mode"] is None
        assert "执行措施日期" in a_corp_missing["verify_hint"]

        # 补齐执行措施日期但未核实担保物权/破产移送/同一主体/日期准确 → 仍拦截自动确定
        c_corp1.measure_date = date(2025, 2, 1)
        c_corp2.measure_date = date(2025, 5, 1)
        mc.save_case(c_corp1)
        mc.save_case(c_corp2)
        a_corp_unverified = mc.assess_distribution_options(cases=[c_corp1, c_corp2])
        assert a_corp_unverified["status"] == "undetermined"
        assert a_corp_unverified["auto_determined"] is False

        # 全部法定条件核实齐全后 → 依据 R-02 确定按执行措施先后顺序，不提供按比例误选
        a_corp_ready = mc.assess_distribution_options(
            cases=[c_corp1, c_corp2],
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            bankruptcy_transfer_status="parties_refused",
            measure_dates_verified=True,
            facts={"bankruptcy_accepted": "no", "cross_criminal": "no"},
        )
        assert a_corp_ready["status"] == "guided_sequential"
        assert a_corp_ready["auto_determined"] is True
        assert a_corp_ready["recommended_mode"] == "sequential"
        assert a_corp_ready["allowed_modes"] == ["sequential"]
        assert "R-02" in a_corp_ready["rule_ref"]

        # 3) 自然人多笔普通债权：未核实参与分配条件（unknown）→ 不自动下法律结论
        c_nat1 = mc.new_case("（2026）执704号", "张某", debtor_type=DEBTOR_NATURAL)
        c_nat1.judgment_no = "（2025）民初704号"
        c_nat1.measure_date = date(2025, 3, 1)
        c_nat1.claims.append(Claim(id="cl-n1", creditor="债权人1", principal=Decimal("100000")))
        mc.save_case(c_nat1)
        c_nat2 = mc.new_case("（2026）执705号", "张某", debtor_type=DEBTOR_NATURAL)
        c_nat2.judgment_no = "（2025）民初705号"
        c_nat2.measure_date = date(2025, 4, 1)
        c_nat2.claims.append(Claim(id="cl-n2", creditor="债权人2", principal=Decimal("50000")))
        mc.save_case(c_nat2)

        a_nat_unk = mc.assess_distribution_options(cases=[c_nat1, c_nat2], participation_status="unknown")
        assert a_nat_unk["status"] == "undetermined"
        assert a_nat_unk["needs_participation_check"] is True
        assert a_nat_unk["allowed_modes"] == []
        assert a_nat_unk["recommended_mode"] is None

        # 明确符合参与分配 + 核实执行依据效力、参与分配条件、同一主体与无担保物权 → R-01 比例试算
        a_nat_yes = mc.assess_distribution_options(
            cases=[c_nat1, c_nat2],
            participation_status="yes",
            participation_conditions_verified=True,
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
        )
        assert a_nat_yes["status"] == "guided_proportional"
        assert a_nat_yes["recommended_mode"] == "proportional"
        assert a_nat_yes["allowed_modes"] == ["proportional"]
        assert "R-01" in a_nat_yes["rule_ref"]

        # 仅选「未进入参与分配」不自动认定顺序受偿；全部前置条件核实后才按顺序试算
        a_nat_no_raw = mc.assess_distribution_options(cases=[c_nat1, c_nat2], participation_status="no")
        assert a_nat_no_raw["status"] == "undetermined"
        assert a_nat_no_raw["auto_determined"] is False
        a_nat_no = mc.assess_distribution_options(
            cases=[c_nat1, c_nat2],
            participation_status="no",
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            no_participation_verified=True,
            measure_dates_verified=True,
        )
        assert a_nat_no["status"] == "guided_sequential"
        assert a_nat_no["recommended_mode"] == "sequential"
        assert a_nat_no["allowed_modes"] == ["sequential"]

        # 4) 混合主体类型（自然人 + 企业法人）→ 无法确定，禁止自选顺序
        a_mixed = mc.assess_distribution_options(cases=[c_nat1, c_corp1])
        assert a_mixed["status"] == "undetermined"
        assert a_mixed["allowed_modes"] == []
    finally:
        session.store.close()


def test_complex_cases_return_four_part_structured_risk_issues(tmp_path):
    """复杂情况必须具体说明：发现问题、为何不能直接计算、需要核实什么、下一步操作。"""
    session = open_session(tmp_path / "r7_issues.db", "R7Pass-456")
    try:
        mc = session.controller
        c_nat = mc.new_case("（2026）执711号", "王某", debtor_type=DEBTOR_NATURAL)
        c_nat.claims.append(
            Claim(
                id="cl-p1",
                creditor="抵押银行",
                principal=Decimal("200000"),
                priority=Priority(type="mortgage", secured_amount=Decimal("150000"), rank=1, registered=True),
            )
        )
        mc.save_case(c_nat)

        c_corp = mc.new_case("（2026）执712号", "乙公司", debtor_type=DEBTOR_LEGAL_PERSON)
        c_corp.claims.append(Claim(id="cl-c9", creditor="供货商", principal=Decimal("90000")))
        mc.save_case(c_corp)

        mc.new_task(name="复杂任务", debtor="王某", cutoff=CUTOFF, amount="50000")
        mc.attach_cases([c_nat.id, c_corp.id])
        mc.new_asset(
            "抵押住宅",
            asset_type="real_estate",
            debtor="王某",
            status="received",
            actual_received_amount=Decimal("300000"),
            expense_items=[AssetExpense("拍卖费", Decimal("3000")).to_dict()],
            remainder_to_common=True,
        )

        check = mc.quick_mode_check(cases=[c_nat, c_corp], assets=mc.task_assets())
        assert check["eligible"] is False
        issues = check["issues"]
        codes = {item["code"] for item in issues}
        assert {"MULTI_DEBTOR", "MIXED_DEBTOR_TYPES", "HAS_ASSETS", "HAS_PRIORITY"}.issubset(codes)
        for item in issues:
            assert item["problem"].strip()
            assert item["why"].strip()
            assert item["verify"].strip()
            assert item["next_step"].strip()
    finally:
        session.store.close()


# ---------------------------------------------------------------- 3. 无头 Kivy 端到端验证


def test_round7_kivy_simplified_quick_calc_corporate_lock_and_four_part_alerts(tmp_path):
    """验证普通单债权精简操作、企业法人全部条件核实后按 R-02 锁定顺序并与完整计算一致、复杂案件展示四要素提醒。"""
    pytest.importorskip("kivy")
    from kivy.clock import Clock
    from kivy.core.window import Window

    from app.mobile.app import ExecFundApp

    def tick(n: int = 6) -> None:
        for _ in range(n):
            Clock.tick()

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    os.environ["EXECFUND_MOBILE_DB"] = str(tmp_path / "ui_r7.db")
    try:
        Window.size = (412, 860)
        app = ExecFundApp()
        root = app.build()
        Window.add_widget(root)
        tick()

        app.on_unlock("R7UiPass-789", "R7UiPass-789")
        app._dismiss_open_popups()
        tick()
        mc = app.controller

        # 场景 A：最常见单笔普通债权 → 默认只填金额，不展开参与分配判断也不展开更多设置
        c_one = mc.new_case("（2026）执721号", "单债权人张某", debtor_type=DEBTOR_NATURAL)
        c_one.claims.append(Claim(id="cl-r7-one", creditor="出借人A", principal=Decimal("80000")))
        mc.save_case(c_one)

        app.goto_quick_calc()
        app.refresh_quick_cases(preferred_debtor="单债权人张某")
        tick()
        s_quick = app.sm.get_screen("quick_calc")
        assert s_quick.adv_open is False
        assert s_quick.part_open is False
        assert s_quick.special_open is False
        assert "无需选择多债权分配顺序" in s_quick.ids.quick_mode_guide.text
        s_quick.ids.quick_cutoff.text = CUTOFF.isoformat()
        s_quick.ids.quick_amount.text = "50000"
        app.run_quick_calc()
        tick()
        assert "50,000.00" in s_quick.ids.quick_result_head.text

        # 场景 B：企业法人多份文书多笔普通债权 → 未核实 5 项条件前拦截自动锁定，核实齐全后按 R-02 锁定顺序并与完整一致
        cc1 = mc.new_case("（2026）执722号", "宏达公司", debtor_type=DEBTOR_LEGAL_PERSON)
        cc1.judgment_no = "（2025）民初722号"
        cc1.measure_date = date(2025, 2, 10)
        cc1.claims.append(
            Claim(
                id="cl-r7-c1",
                creditor="首封债权人",
                principal=Decimal("40000"),
                interest_start=date(2025, 1, 1),
                rate_segments=[RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.06"))],
            )
        )
        mc.save_case(cc1)
        cc2 = mc.new_case("（2026）执723号", "宏达公司", debtor_type=DEBTOR_LEGAL_PERSON)
        cc2.judgment_no = "（2025）民初723号"
        cc2.measure_date = date(2025, 6, 10)
        cc2.claims.append(
            Claim(
                id="cl-r7-c2",
                creditor="轮候债权人",
                principal=Decimal("60000"),
                interest_start=date(2025, 1, 1),
                rate_segments=[RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.06"))],
            )
        )
        mc.save_case(cc2)

        app._quick_custom_case_ids = None
        app.refresh_quick_cases(preferred_debtor="宏达公司")
        tick()
        assert s_quick.part_open is False
        # 未核实 5 项前提前必须拦截自动确定
        assert app._quick_assessment["auto_determined"] is False
        assert s_quick.ids.quick_mode.disabled is True
        # 先运行生成草稿以创建任务，再核实 5 项 R-02 前提
        s_quick.ids.quick_amount.text = "50000"
        app.run_quick_calc()
        tick()
        assert "未自动确定分配方式" in s_quick.ids.quick_result_head.text
        app.set_rule_prerequisites(
            "quick",
            enforcement_basis_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            bankruptcy_transfer_status="parties_refused",
            bankruptcy_accepted="no",
            measure_dates_verified=True,
        )
        tick()
        assert s_quick.ids.quick_mode.text == "按执行措施先后顺序受偿"
        assert s_quick.ids.quick_mode.disabled is True
        app.run_quick_calc()
        tick()
        quick_lines = [(r.case_no, r.creditor, r.total, r.remaining_after) for r in mc.distribution_rows()]
        assert "按执行措施先后顺序受偿" in s_quick.ids.quick_review_hint.text

        # 转入完整计算，同引擎产出完全一致结果
        app.escalate_quick_to_full()
        tick()
        app._fund_cache = app._fund_values()
        app._do_compute()
        tick()
        full_lines = [(r.case_no, r.creditor, r.total, r.remaining_after) for r in mc.distribution_rows()]
        assert full_lines == quick_lines

        # 场景 C：含优先权的复杂案件 → quick_alert 展示完整四要素提醒
        c_prio = mc.new_case("（2026）执724号", "抵押人赵某", debtor_type=DEBTOR_NATURAL)
        c_prio.claims.append(
            Claim(
                id="cl-r7-p",
                creditor="抵押银行",
                principal=Decimal("150000"),
                priority=Priority(type="mortgage", secured_amount=Decimal("120000"), rank=1, registered=True),
            )
        )
        mc.save_case(c_prio)

        app.goto_quick_calc()
        app.refresh_quick_cases(preferred_debtor="抵押人赵某")
        tick()
        alert_text = s_quick.ids.quick_alert.text
        for section in ("【发现问题】", "【为何不能直接计算】", "【需要核实】", "【下一步操作】"):
            assert section in alert_text, f"复杂风险提醒缺少 {section}：\n{alert_text}"
        assert "完整计算" in alert_text

        app.on_stop()
        Window.remove_widget(root)
    finally:
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db
