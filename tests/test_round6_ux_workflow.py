"""第六轮移动端交互体验与渐进式操作回归测试。

覆盖核心验收项：
1. 弹窗选择优先：被执行人、案件（搜索/多选/详情）、分配方式、费用所属案号可通过简洁浅色弹窗选择并自动回填，无需重复确认；
2. 就地提醒：金额、费用、分配方式、优先权等关键输入旁具备简短通俗说明，仅异常或法律风险才展示醒目 AlertBanner；
3. 渐进式操作：默认仅展示必要项，提供「没有 / 有 / 不清楚」三态选择，选「有」才展开特殊区，选「不清楚」提示核实绝不自动当作「没有」；
4. 自动读取与实时重算：自动读取已有案件与余额，改金额即时预览净额并自动重算；不因同案库同时录入就盲目合并分配；
5. 结果展示与一致引擎：首行展示可分配总额、分配依据、清偿比例、余额与风险提醒，详细计算过程收在弹窗入口；快速计算与完整计算结果完全一致。
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.models import Claim, Priority, RateSegment
from app.mobile.tasks import FACT_NO, FACT_UNKNOWN, FACT_YES

MOBILE_DIR = Path(__file__).resolve().parents[1] / "app" / "mobile"


# ---------------------------------------------------------------- 1. 静态检查（CI 无 Kivy 也可执行）


def test_round6_popup_pickers_and_in_place_hints_present():
    """快速计算、完整流程与编辑页均具备弹窗选择入口、三态控件与就地通俗说明。"""
    quick_kv = (MOBILE_DIR / "ui_quick.py").read_text(encoding="utf-8")
    task_kv = (MOBILE_DIR / "ui_task.py").read_text(encoding="utf-8")
    edit_kv = (MOBILE_DIR / "ui_edit.py").read_text(encoding="utf-8")

    # 1) 弹窗选择入口
    for handler in (
        "app.open_quick_debtor_picker()",
        "app.open_quick_case_picker()",
        "app.open_quick_mode_picker()",
        "app.open_quick_basis_picker()",
        "app.open_calc_process_popup()",
    ):
        assert handler in quick_kv, f"ui_quick.py 缺少弹窗选择入口 {handler}"

    for handler in (
        "app.open_task_debtor_picker()",
        "app.open_fund_mode_picker()",
        "app.open_fund_basis_picker()",
        "app.open_fee_case_picker()",
        "app.open_calc_process_popup()",
    ):
        assert handler in task_kv, f"ui_task.py 缺少弹窗选择入口 {handler}"

    for handler in (
        "app.open_debtor_type_picker()",
        "app.open_priority_type_picker()",
        "app.open_priority_asset_picker()",
    ):
        assert handler in edit_kv, f"ui_edit.py 缺少弹窗选择入口 {handler}"

    # 2) 渐进式三态（「没有 / 有 / 不清楚」）与醒目风险提醒条
    assert quick_kv.count("ChoicePill:") >= 3
    assert task_kv.count("ChoicePill:") >= 3
    assert "AlertBanner:" in quick_kv
    assert "AlertBanner:" in task_kv
    assert "FieldHint:" in quick_kv


# ---------------------------------------------------------------- 2. 无头 Kivy 端到端交互与一致引擎回归


def _find_all(widget, cls):
    found = []
    if isinstance(widget, cls):
        found.append(widget)
    for ch in widget.children:
        found.extend(_find_all(ch, cls))
    return found


def test_round6_kivy_popups_progressive_auto_recalc_and_engine_consistency(tmp_path):
    pytest.importorskip("kivy")
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.uix.popup import Popup

    from app.mobile.app import ExecFundApp
    from app.mobile.ui_base import AppPopup, ChoicePill, PrimaryButton, RowButton

    def tick(n: int = 6) -> None:
        for _ in range(n):
            Clock.tick()

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    os.environ["EXECFUND_MOBILE_DB"] = str(tmp_path / "ui_r6.db")
    try:
        Window.size = (412, 860)
        app = ExecFundApp()
        root = app.build()
        Window.add_widget(root)
        app.export_dir = lambda: (tmp_path / "out").mkdir(parents=True, exist_ok=True) or (tmp_path / "out")
        tick()

        app.on_unlock("UxPass-666", "UxPass-666")
        app._dismiss_open_popups()
        tick()
        mc = app.controller
        mc.set_setting("operator", "验收法官")

        # 造同一被执行人两案（不同生效文书、均普通债权），用于验证弹窗单/多选、自动重算与快速/完整一致
        c1 = mc.new_case("（2026）执601号", "李四")
        c1.judgment_no = "（2025）民初601号"
        c1.measure_date = date(2025, 3, 1)
        c1.claims.append(
            Claim(
                id="cl-r6-1",
                creditor="债权人甲",
                principal=Decimal("100000"),
                interest_start=date(2025, 1, 1),
                rate_segments=[RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.06"))],
            )
        )
        mc.save_case(c1)

        c2 = mc.new_case("（2026）执602号", "李四")
        c2.judgment_no = "（2025）民初602号"
        c2.measure_date = date(2025, 6, 1)
        c2.claims.append(
            Claim(
                id="cl-r6-2",
                creditor="债权人乙",
                principal=Decimal("50000"),
                interest_start=date(2025, 1, 1),
                rate_segments=[RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.06"))],
            )
        )
        mc.save_case(c2)

        # ---- 1) 进入快速计算：默认渐进态（不清楚、特殊区折叠、更多条件折叠）----
        app.goto_quick_calc()
        tick()
        s_quick = app.sm.get_screen("quick_calc")
        assert app.sm.current == "quick_calc"
        assert s_quick.special_open is False
        assert s_quick.adv_open is False
        assert s_quick.ids.quick_sp_unknown.active is True
        assert "不会自动当作" in s_quick.ids.quick_special_hint.text
        assert "李四" in s_quick.ids.quick_cases_summary.text

        # ---- 2) 输入金额实时预览净额，修改金额自动重算（无需手点按钮）----
        s_quick.ids.quick_cutoff.text = "2026-01-31"
        s_quick.ids.quick_amount.text = "60000"
        s_quick.ids.quick_fee.text = "1000"
        s_quick.ids.quick_other.text = "0"
        tick()
        assert "59,000.00" in s_quick.ids.quick_net_preview.text
        # 主动触发防抖回调模拟 0.35s 到期自动重算
        app._auto_quick_recalc()
        tick()
        assert "59,000.00" in s_quick.ids.quick_result_head.text
        assert "分配依据" in s_quick.ids.quick_review_hint.text
        assert "清偿比例" in s_quick.ids.quick_review_hint.text
        # 未核实资金与法律事实必须在醒目风险条中提示
        assert "资金未核实" in s_quick.ids.quick_risk_banner.text
        assert "待核实事实" in s_quick.ids.quick_risk_banner.text

        # 记录快速计算结果（用于和完整计算逐项比对）
        quick_dist = mc.workflow.distribution
        quick_allocs = [(r.case_no, r.creditor, r.total, r.remaining_after) for r in mc.distribution_rows()]
        quick_summary = (quick_dist.distributable, quick_dist.allocated_total, quick_dist.unallocated)

        # ---- 3) 分配方式受适用条件约束：条件未核实时禁止随意自选，全部核实前提后才按规则切换 ----
        app.open_quick_mode_picker()
        tick()
        popups = [w for w in Window.children if isinstance(w, AppPopup)]
        assert len(popups) == 1
        assert "待核实" in popups[0].title
        app._dismiss_open_popups()
        tick()
        # 仅选「未进入参与分配」不自动认定顺序受偿，须全部核实前置条件
        app.set_quick_participation_status("no")
        assert app._quick_assessment["auto_determined"] is False
        app.set_rule_prerequisites(
            "quick",
            enforcement_basis_verified=True,
            participation_conditions_verified=True,
            same_debtor_verified=True,
            security_interest_status="no",
            no_participation_verified=True,
            measure_dates_verified=True,
        )
        app._auto_quick_recalc()
        tick()
        assert s_quick.ids.quick_mode.text == "按执行措施先后顺序受偿"
        assert "按执行措施先后顺序受偿" in s_quick.ids.quick_review_hint.text
        # 标记「符合参与分配」（已核实执行依据效力、参与分配条件、同一主体与无担保物权）→ 按 R-01 比例试算
        app.set_quick_participation_status("yes")
        app._auto_quick_recalc()
        tick()
        assert s_quick.ids.quick_mode.text == "按债权比例分配"

        # ---- 4) 案件多选弹窗 + 详情查看：显式仅勾选 1 个案件，证明不强制盲目合并 ----
        app.open_quick_case_picker()
        tick()
        popups = [w for w in Window.children if isinstance(w, AppPopup)]
        assert len(popups) == 1
        # 打开详情弹窗查看债权余额
        app.open_case_detail_popup(c1.id)
        tick()
        assert len([w for w in Window.children if isinstance(w, AppPopup)]) == 2
        app._dismiss_open_popups()
        tick()
        app.apply_quick_selected_cases([c1.id])
        app._auto_quick_recalc()
        tick()
        assert len(mc.result_rows()) == 1
        assert mc.result_rows()[0].case_no == "（2026）执601号"

        # ---- 5) 查看详细计算过程弹窗 ----
        app.open_calc_process_popup()
        tick()
        popups = [w for w in Window.children if isinstance(w, AppPopup)]
        assert len(popups) == 1
        assert popups[0].title == "详细计算过程"
        app._dismiss_open_popups()
        tick()

        # ---- 6) 选择「有特殊情况」→ 展开引导并暂停快速自动定案 → 一键带入完整计算 ----
        app.set_quick_special_state("yes")
        tick()
        assert s_quick.special_open is True
        assert "暂停" in s_quick.ids.quick_alert.text
        # 切回全部两案再转完整计算，核对完整计算与快速计算同输入结果完全一致
        app._quick_custom_case_ids = [c1.id, c2.id]
        app.escalate_quick_to_full()
        tick()
        assert app.sm.current == "task_fund"
        s_fund = app.sm.get_screen("task_fund")
        assert s_fund.special_open is True  # 从「有特殊情况」转入自动展开
        assert s_fund.ids.fund_amount.text == "60000"
        assert s_fund.ids.fund_fee.text == "1000"

        # Step 3 弹窗选择费用所属案号 → 自动回填
        app.open_fee_case_picker()
        tick()
        popups = [w for w in Window.children if isinstance(w, AppPopup)]
        assert len(popups) == 1
        case_btns = [b for b in _find_all(popups[0], RowButton) if "不指定" in b.text]
        assert case_btns
        case_btns[0].trigger_action(duration=0)
        tick()
        assert s_fund.ids.fee_case_no.text == ""

        # Step 4 完整计算执行并比对结果与快速计算完全一致
        app._fund_cache = app._fund_values()
        app._do_compute()
        tick()
        full_dist = mc.workflow.distribution
        full_allocs = [(r.case_no, r.creditor, r.total, r.remaining_after) for r in mc.distribution_rows()]
        full_summary = (full_dist.distributable, full_dist.allocated_total, full_dist.unallocated)
        assert full_summary == quick_summary
        assert full_allocs == quick_allocs

        s_comp = app.sm.get_screen("task_compute")
        assert "59,000.00" in s_comp.ids.total_text.text
        assert "分配依据" in s_comp.ids.progress.text
        assert "资金未核实" in s_comp.ids.compute_risk_banner.text

        # ---- 7) Step 5 复核页法律事实三态直选按钮（「没有 / 有 / 不清楚（待核实）」）----
        app.goto_task_review()
        tick()
        s_rev = app.sm.get_screen("task_review")
        fact_pills = _find_all(s_rev.ids.fact_list, ChoicePill)
        assert len(fact_pills) >= 6  # 2 个关键事实 × 3 个状态按钮
        # 默认必须为「不清楚（待核实）」，绝不默认「没有」
        for item in mc.facts_rows():
            assert item["value"] == FACT_UNKNOWN
        # 点击第一项的「没有」，验证立即更新且第二项仍为「不清楚」
        app.on_fact_change("bankruptcy_accepted", "没有")
        tick()
        assert mc.task.fact_value("bankruptcy_accepted") == FACT_NO
        assert mc.task.fact_value("cross_criminal") == FACT_UNKNOWN
        # 选回「不清楚（待核实）」，不会变成「没有」
        app.on_fact_change("bankruptcy_accepted", "不清楚（待核实）")
        tick()
        assert mc.task.fact_value("bankruptcy_accepted") == FACT_UNKNOWN

        # ---- 8) Step 1 选已有被执行人弹窗自动回填，免重复输入 ----
        app.goto_task_new()
        tick()
        app.open_task_debtor_picker()
        tick()
        popups = [w for w in Window.children if isinstance(w, AppPopup)]
        assert len(popups) == 1
        debtor_btns = [b for b in _find_all(popups[0], RowButton) if "李四" in b.text]
        assert debtor_btns
        debtor_btns[0].trigger_action(duration=0)
        tick()
        s_new = app.sm.get_screen("task_new")
        assert s_new.ids.debtor.text == "李四"
        assert "李四" in s_new.ids.name.text

        app.on_stop()
        Window.remove_widget(root)
    finally:
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db
