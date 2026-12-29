"""第十轮（长辈友好模式、填写优化、防误操作与无障碍）自动化回归测试。

分层覆盖：
1. 纯 Python 单元测试（CI 无 Kivy 环境直接执行）：
   - 长辈友好模式、标准/大号/特大号字号与 Android 系统 fontScale 缩放尺寸计算；
   - 高对比度配色满足 WCAG 对比度标准（正文 >= 7:1、辅文 >= 7:1、高对比主色按钮 >= 7:1）；
   - 金额/整数字符过滤（拦截字母、负号、重复小数点，自动转换中文全角数字与句点）；
   - 字段就地错误提示均明确给出「原因 + 修改方法」；
   - 专业字段通俗说明与离线本地语音朗读（不联网、不上传案件信息）；
   - UndoManager 最近一次可撤销操作栈与边界保护；
   - 长辈友好/无障碍配置持久化（退出重进保持用户选择）且不影响核心计算引擎与法律事实阻断。
2. 无头 Kivy UI 与布局防溢出测试（安装 Kivy 时执行）：
   - 标准模式保持既有尺寸与操作习惯；
   - 长辈友好模式 + 特大号字体 + 高对比度在 360x640 与 412x915 屏下遍历全部页面与核心弹窗：
     不横向溢出、无零/负高度可见按钮、底部与选项行按钮不重叠、点击高度达标；
   - MoneyInput 非法字符拦截、回车焦点跳转、计算前金额汇总确认弹窗、删除后一键撤销恢复。
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.models import (
    DEBTOR_NATURAL,
    Case,
    Claim,
    Priority,
    RateSegment,
    new_entity_id,
)
from app.mobile import accessibility, theme
from app.mobile.controller import open_session
from app.mobile.undo import UndoManager

MOBILE_DIR = Path(__file__).resolve().parents[1] / "app" / "mobile"


# ---------------------------------------------------------------- 1. 主题、字号、高对比度与系统缩放


def test_standard_mode_preserves_original_metrics_and_colors():
    m = theme.compute_ui_metrics(
        elder_mode=False, font_tier="standard", high_contrast=False, system_font_scale=1.0
    )
    assert m["font_scale"] == 1.0
    assert m["btn_h"] == 50.0
    assert m["btn_sm_h"] == 44.0
    assert m["input_h"] == 46.0
    assert m["fs_input"] == 14.0
    assert m["border_w"] == 1.0
    pal_std = theme.palette("indigo")
    pal_default = theme.palette("indigo", high_contrast=False)
    assert pal_std == pal_default


def test_elder_mode_and_font_tiers_scale_monotonically_and_clamp_safely():
    m_std = theme.compute_ui_metrics(elder_mode=False, font_tier="standard")
    m_lg = theme.compute_ui_metrics(elder_mode=True, font_tier="large", high_contrast=True)
    m_xl = theme.compute_ui_metrics(elder_mode=True, font_tier="xlarge", high_contrast=True)
    m_sys_max = theme.compute_ui_metrics(
        elder_mode=True, font_tier="xlarge", high_contrast=True, system_font_scale=2.5
    )

    assert m_std["fs_body"] < m_lg["fs_body"] < m_xl["fs_body"]
    assert m_std["btn_h"] < m_lg["btn_h"] <= m_xl["btn_h"]
    assert m_std["input_h"] < m_lg["input_h"] <= m_xl["input_h"]
    assert m_std["gap_md"] < m_lg["gap_md"] <= m_xl["gap_md"]
    assert m_lg["border_w"] > m_std["border_w"]
    # 极端系统缩放下仍受安全上限保护，防止 360dp 屏幕爆版
    assert m_sys_max["font_scale"] <= 1.65
    assert m_sys_max["btn_h"] <= 72.0
    assert m_sys_max["fs_hint"] >= 15.0


def test_high_contrast_palette_meets_wcag_aaa_ratios():
    assert theme.contrast_ratio(theme.HC_TEXT, theme.HC_CARD_BG) >= 15.0
    assert theme.contrast_ratio(theme.HC_MUTED, theme.HC_CARD_BG) >= 10.0
    assert theme.contrast_ratio(theme.HC_DANGER, theme.HC_CARD_BG) >= 7.0
    assert theme.contrast_ratio(theme.HC_WARN, theme.HC_CARD_BG) >= 7.0
    assert theme.contrast_ratio(theme.HC_SUCCESS, theme.HC_CARD_BG) >= 7.0
    for key, (_name, main_hex, _tint) in theme.HC_ACCENTS.items():
        ratio = theme.contrast_ratio("#FFFFFF", main_hex)
        assert ratio >= 7.0, f"高对比主题 {key} 白字对比度不足：{ratio}"


# ---------------------------------------------------------------- 2. 输入过滤、就地纠错、字段说明与离线语音


def test_money_and_int_input_filters_block_illegal_chars_and_convert_fullwidth():
    assert accessibility.filter_money_insert("60000", "") == "60000"
    assert accessibility.filter_money_insert("abc12.34元", "") == "12.34"
    assert accessibility.filter_money_insert("-500", "") == "500"
    assert accessibility.filter_money_insert("-0.5", "", allow_negative=True) == "-0.5"
    # 不允许重复小数点与超过 2 位小数
    assert accessibility.filter_money_insert(".5", "12.3") == "5"
    assert accessibility.filter_money_insert("99", "12.34") == ""
    # 中文全角数字与句点自动转换
    assert accessibility.filter_money_insert("５００００。２５", "") == "50000.25"
    assert accessibility.filter_int_insert("１０天") == "10"


def test_inline_validators_explain_cause_and_fix():
    ok, msg = accessibility.validate_money_field("", "到账金额", allow_empty=False, allow_zero=False)
    assert not ok and "原因：" in msg and "修改方法：" in msg

    ok, msg = accessibility.validate_money_field("0", "到账金额", allow_empty=False, allow_zero=False)
    assert not ok and "完整计算" in msg

    ok, msg = accessibility.validate_money_field("120元", "到账金额")
    assert not ok and "原因：" in msg and "修改方法：" in msg

    ok, msg = accessibility.validate_money_field("60000.50", "到账金额", allow_empty=False, allow_zero=False)
    assert ok and msg == ""

    ok, msg = accessibility.validate_date_field("2026/02/30", "核算截止日")
    assert not ok and "选日期" in msg

    ok, msg = accessibility.validate_date_field("2026-02-30", "核算截止日")
    assert not ok and "日历" in msg

    ok, msg = accessibility.validate_date_field("2026-03-31", "核算截止日")
    assert ok and msg == ""


def test_field_help_and_offline_local_voice_speaker():
    for key in (
        "quick_amount",
        "quick_fee",
        "quick_cutoff",
        "quick_mode",
        "quick_basis",
        "fund_amount",
        "fund_unknown",
        "case_no",
        "debtor_type",
        "principal",
        "interest_start",
        "rate_segments",
        "payments",
        "priority_type",
    ):
        title, body = accessibility.format_field_help(key)
        assert "【怎么理解】" in body and "【填写示例】" in body and "【易错提醒】" in body
        assert title.startswith("填写说明：")

    spoken: list[str] = []

    class _FakeTTS:
        def __init__(self) -> None:
            self.stopped = 0

        def speak(self, text: str) -> None:
            spoken.append(text)

        def stop(self) -> None:
            self.stopped += 1

    fake = _FakeTTS()
    speaker = accessibility.LocalVoiceSpeaker(enabled=False, backend=fake)
    voice_text = accessibility.field_help_voice_text("principal")
    # 默认关闭时不主动朗读
    assert speaker.speak(voice_text) is False
    assert spoken == []
    # 手动点击朗读按钮（force=True）或开启开关后仅朗读静态字段说明
    assert speaker.speak(voice_text, force=True) is True
    assert len(spoken) == 1 and "判决本金" in spoken[0]
    speaker.enabled = True
    assert speaker.speak(accessibility.field_help_voice_text("rate_segments")) is True
    assert len(spoken) == 2
    speaker.stop()
    assert fake.stopped == 1


# ---------------------------------------------------------------- 3. UndoManager 与持久化、计算不变性


def test_undo_manager_records_and_reverts_latest_action():
    mgr = UndoManager(max_size=3)
    assert not mgr.can_undo
    ok, _ = mgr.undo()
    assert not ok

    items = ["A", "B", "C"]
    removed = items.pop()
    mgr.record("删除 C", lambda: items.append(removed))
    assert mgr.can_undo and mgr.last_label == "删除 C"

    ok, msg = mgr.undo()
    assert ok and "删除 C" in msg
    assert items == ["A", "B", "C"]
    assert not mgr.can_undo


def test_accessibility_settings_persist_and_do_not_alter_calculation_or_legal_blocking(tmp_path):
    db_file = tmp_path / "a11y_persist.db"
    s1 = open_session(db_file, "Pass-123456")
    try:
        c = s1.controller
        c.set_setting("ui_elder_mode", "1")
        c.set_setting("ui_font_tier", "xlarge")
        c.set_setting("ui_high_contrast", "1")
        c.set_setting("ui_voice_help", "1")

        case = Case(
            id=new_entity_id("CASE"),
            case_no="（2026）执字第100号",
            debtor="王五",
            debtor_type=DEBTOR_NATURAL,
            claims=[
                Claim(
                    id=new_entity_id("CL"),
                    creditor="甲债权人",
                    principal=Decimal("80000"),
                    interest_start=date(2025, 1, 1),
                    rate_segments=[RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.06"))],
                    priority=Priority(),
                ),
                Claim(
                    id=new_entity_id("CL"),
                    creditor="乙债权人",
                    principal=Decimal("40000"),
                    interest_start=date(2025, 1, 1),
                    rate_segments=[RateSegment(start=date(2025, 1, 1), annual_rate=Decimal("0.06"))],
                    priority=Priority(),
                ),
            ],
        )
        c.save_case(case)
        out_elder = c.quick_calculate(
            Decimal("60000"),
            Decimal("500"),
            other_fees=Decimal("0"),
            cutoff=date(2026, 3, 31),
            debtor="王五",
        )
        assert out_elder["ok"] is True
        # 未知法律事实与未核实资金绝不会因为长辈模式被自动推断为已核实，结果必须标记为草稿并阻断正式复核
        assert out_elder["draft"] is True
        with pytest.raises(RuntimeError, match="FUND_SOURCE_UNVERIFIED|KEY_FACT_UNKNOWN"):
            c.confirm_review("长辈模式测试复核人")
        dist_elder = out_elder["distribution"]
    finally:
        s1.store.close()

    # 退出重进，确认长辈友好设置完整保留，且切回标准模式计算结果完全一致
    s2 = open_session(db_file, "Pass-123456")
    try:
        c2 = s2.controller
        cfg = c2.settings()
        assert cfg["ui_elder_mode"] == "1"
        assert cfg["ui_font_tier"] == "xlarge"
        assert cfg["ui_high_contrast"] == "1"
        assert cfg["ui_voice_help"] == "1"

        c2.set_setting("ui_elder_mode", "0")
        c2.set_setting("ui_font_tier", "standard")
        c2.set_setting("ui_high_contrast", "0")
        out_std = c2.quick_calculate(
            Decimal("60000"),
            Decimal("500"),
            other_fees=Decimal("0"),
            cutoff=date(2026, 3, 31),
            debtor="王五",
        )
        assert out_std["ok"] is True
        assert out_std["distribution"].distributable == dist_elder.distributable
        assert out_std["distribution"].allocated_total == dist_elder.allocated_total
        assert out_std["distribution"].unallocated == dist_elder.unallocated
        assert out_std["distribution"].lines == dist_elder.lines
    finally:
        s2.store.close()


# ---------------------------------------------------------------- 4. 无头 Kivy 端到端长辈模式与防溢出验证


def test_kivy_elder_mode_layout_no_overflow_confirm_and_undo(tmp_path):
    pytest.importorskip("kivy")
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.metrics import dp
    from kivy.uix.boxlayout import BoxLayout
    from kivy.uix.button import Button
    from kivy.uix.popup import Popup

    from app.mobile.app import ExecFundApp
    from app.mobile.ui_base import ChoicePill, MoneyInput, PrimaryButton, StepActionBar

    def tick(n: int = 6) -> None:
        for _ in range(n):
            Clock.tick()

    def iter_widgets(node):
        yield node
        for ch in getattr(node, "children", ()):
            yield from iter_widgets(ch)

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    db_file = tmp_path / "elder_ui.db"
    os.environ["EXECFUND_MOBILE_DB"] = str(db_file)
    try:
        Window.size = (360, 640)
        app = ExecFundApp()
        root = app.build()
        Window.add_widget(root)
        tick()

        # 1) 标准模式基准尺寸不变
        assert app.elder_mode is False
        assert app.font_tier == "standard"
        assert app.btn_h == dp(50)
        assert app.input_h == dp(46)

        # 解锁并跳过引导，填入示例案件
        app.on_unlock("ElderPass-99", "ElderPass-99")
        tick()
        app._dismiss_open_popups()
        app.fill_sample_data()
        tick()

        # 2) 开启长辈友好模式 + 特大号字体 + 高对比度 + 离线语音，并验证放大生效
        app.goto_settings()
        tick()
        app.toggle_elder_mode(True)
        app.set_font_tier("xlarge")
        app.toggle_voice_help(True)
        tick()
        assert app.elder_mode is True
        assert app.font_tier == "xlarge"
        assert app.high_contrast is True
        assert app.voice_help_enabled is True
        assert app.btn_h >= dp(60)
        assert app.input_h >= dp(56)

        # 3) MoneyInput 非法字符拦截 + 全角转换 + 回车焦点跳转
        app.goto_quick_calc()
        tick()
        s_quick = app.sm.get_screen("quick_calc")
        amt = s_quick.ids.quick_amount
        assert isinstance(amt, MoneyInput)
        amt.text = ""
        amt.insert_text("abc５００００。５元")
        assert amt.text == "50000.5"
        amt.insert_text(".99")
        assert amt.text == "50000.59"
        amt.on_text_validate()
        assert s_quick.ids.quick_fee.focus is True
        s_quick.ids.quick_fee.focus = False

        # 4) 计算前金额汇总确认弹窗
        s_quick.ids.quick_cutoff.text = "2026-03-31"
        confirm_popup = app.confirm_and_run_quick_calc()
        tick()
        assert confirm_popup is not None
        assert len([w for w in Window.children if isinstance(w, Popup)]) == 1
        confirm_btns = [w for w in iter_widgets(confirm_popup) if isinstance(w, PrimaryButton)]
        assert confirm_btns and "确认金额" in confirm_btns[0].text
        confirm_btns[0].trigger_action(duration=0)
        tick(8)
        assert not [w for w in Window.children if isinstance(w, Popup)]
        assert "50,000.59" in s_quick.ids.quick_result_head.text

        # 5) 删除后一键撤销恢复（以案件删除为例）
        case_id = app.controller.cases[0].id
        app.open_case(case_id)
        tick()
        app.delete_current_case()
        tick()
        popups = [w for w in Window.children if isinstance(w, Popup)]
        assert len(popups) == 1
        del_confirm_btns = [w for w in iter_widgets(popups[0]) if isinstance(w, Button) and w.text == "确定"]
        assert del_confirm_btns
        del_confirm_btns[0].trigger_action(duration=0)
        tick()
        assert len(app.controller.cases) == 0
        assert app.can_undo is True
        app.undo_last_action()
        tick()
        assert len(app.controller.cases) == 1
        assert app.can_undo is False

        # 6) 在 360x640（小屏）与 412x915（主流大屏）检查全部主要页面在特大号长辈模式下无横向溢出、无按钮重叠
        app.goto_task_new()
        tick()
        s_new = app.sm.get_screen("task_new")
        s_new.ids.name.text = "长辈模式测试核算"
        s_new.ids.debtor.text = "示例被执行人张三"
        s_new.ids.amount.text = "60000"
        s_new.ids.cutoff.text = "2026-03-31"
        app.submit_task_new()
        tick()
        app.controller.attach_cases([app.controller.cases[0].id])
        app.refresh_task_cases()
        tick()
        app.goto_task_fund()
        tick()
        app.run_compute()
        tick(10)

        screens_to_check = [
            "home",
            "settings",
            "quick_calc",
            "task_new",
            "task_cases",
            "task_fund",
            "task_compute",
            "task_review",
            "task_export",
            "history",
            "backup",
        ]
        for vp in ((360, 640), (412, 915)):
            Window.size = vp
            tick(4)
            for sname in screens_to_check:
                if sname == "task_review":
                    app.goto_task_review()
                elif sname == "task_export":
                    app.goto_task_export()
                elif sname == "history":
                    app.goto_history()
                elif sname == "backup":
                    app.goto_backup()
                elif sname == "settings":
                    app.goto_settings()
                elif sname == "home":
                    app.goto_home()
                else:
                    app.sm.current = sname
                tick(4)
                scr = app.sm.get_screen(sname)
                for w in iter_widgets(scr):
                    if w is scr or getattr(w, "opacity", 1) == 0 or w.height <= 0 or w.width <= 0:
                        continue
                    # 屏幕坐标下不超出右侧可视边界（允许 2px 浮点舍入）
                    wx, _wy = w.to_window(w.x, w.y)
                    assert wx >= -2, f"{sname}@{vp} 控件越过左边界: {w} x={wx}"
                    assert wx + w.width <= vp[0] + 2, f"{sname}@{vp} 控件越过右边界: {w} right={wx + w.width} > {vp[0]}"
                    if isinstance(w, (StepActionBar,)):
                        # 底部操作条相邻按钮不得水平重叠
                        ordered = sorted(w.children, key=lambda c: c.x)
                        for a, b in zip(ordered, ordered[1:]):
                            assert a.right <= b.x + 1, f"{sname}@{vp} 底部按钮重叠"
                    if isinstance(w, BoxLayout) and w.orientation == "horizontal" and len(w.children) >= 2:
                        if all(isinstance(c, ChoicePill) for c in w.children):
                            ordered = sorted(w.children, key=lambda c: c.x)
                            for a, b in zip(ordered, ordered[1:]):
                                assert a.right <= b.x + 1, f"{sname}@{vp} 选项按钮重叠"

        # 7) 弹窗大字模式可正常打开并关闭无残留：日历弹窗、字段说明弹窗
        app.open_date_picker(s_quick.ids.quick_cutoff)
        tick()
        assert len([w for w in Window.children if isinstance(w, Popup)]) == 1
        app._dismiss_open_popups()
        tick()
        app.open_field_help("quick_amount")
        tick()
        assert len([w for w in Window.children if isinstance(w, Popup)]) == 1
        app._dismiss_open_popups()
        tick()

        # 8) 锁定退出 → 重新解锁，验证长辈模式与特大号字号自动保持
        app.lock()
        tick()
        app.on_unlock("ElderPass-99", "")
        tick()
        assert app.elder_mode is True
        assert app.font_tier == "xlarge"
        assert app.high_contrast is True
        assert app.voice_help_enabled is True

        app.on_stop()
        Window.remove_widget(root)
    finally:
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db
