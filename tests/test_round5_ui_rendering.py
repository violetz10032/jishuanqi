"""第五轮 UI 渲染与交互 Bug 修复回归测试。

覆盖任务书全部排查项与回归重点：
1. 静态检查（CI 无 Kivy 环境也可执行）：
   - 手机端全部弹窗统一使用浅色 AppPopup，杜绝 Kivy 默认深黑底 + 深色字黑块；
   - HomeScreen 待办卡片 TinyHint 不再写 text_size: self.size，杜绝布局死循环；
   - FormInput / FormTextArea 在 canvas.before 末尾恢复文字前景色，避免输入文字变成浅灰不可见；
   - 折叠高级设置统一使用 CollapsibleBox，杜绝零高度容器子控件拦截点击或越界绘制；
2. 无头 Kivy 端到端回归（安装 Kivy 时执行）：
   - 首次启动与新手引导 5 页完整流程（浅色卡片底、每页正文按段渲染非空可见、翻页回到顶部、关闭无残留弹窗）；
   - 首页待办卡片数字与说明正高度显示、无重叠错位；
   - 新建、保存、锁定退出、重新解锁恢复、继续核算；
   - 快速计算与完整计算入口切换、折叠区收起时不拦截点击且展开正常；
   - 历史记录、数据备份、文件导出、页面切换、Android 返回键与弹窗开关无残影/残留。
"""

from __future__ import annotations

import os
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

MOBILE_DIR = Path(__file__).resolve().parents[1] / "app" / "mobile"


# ---------------------------------------------------------------- 1. 静态防回归检查（无 Kivy 也可跑）


def test_no_raw_dark_popup_instantiation_in_mobile_ui():
    """手机端全部业务弹窗必须使用浅色 AppPopup，不得直接实例化 Kivy 默认深黑 Popup。"""
    for path in sorted(MOBILE_DIR.glob("*.py")):
        if path.name == "ui_base.py":
            continue
        text = path.read_text(encoding="utf-8")
        has_raw_import = "from kivy.uix.popup import Popup" in text
        has_raw_call = bool(re.search(r"(?<!App)\bPopup\(", text))
        if has_raw_import and has_raw_call:
            raise AssertionError(f"{path.name} 直接使用了 Kivy 默认深黑 Popup，请改用 ui_base.AppPopup")


def test_home_tiny_hint_has_no_infinite_layout_loop():
    """HomeScreen 的 TinyHint 不得覆写 text_size: self.size（与 height: texture_size[1]+dp(2) 构成死循环）。"""
    lines = (MOBILE_DIR / "ui_home.py").read_text(encoding="utf-8").splitlines()
    for idx, line in enumerate(lines):
        if line.strip() != "TinyHint:":
            continue
        base_indent = len(line) - len(line.lstrip())
        block_lines = [line]
        for sub in lines[idx + 1 :]:
            if not sub.strip():
                continue
            sub_indent = len(sub) - len(sub.lstrip())
            if sub_indent <= base_indent:
                break
            block_lines.append(sub)
        block = "\n".join(block_lines)
        assert "text_size: self.size" not in block, f"检测到 TinyHint 布局死循环写法：\n{block}"


def test_form_input_restores_foreground_color_after_border():
    """FormInput / FormTextArea 的 canvas.before 末尾必须恢复文字前景色，不能停留在边框色。"""
    kv = (MOBILE_DIR / "ui_base.py").read_text(encoding="utf-8")
    for rule_name in ("\n<-FormInput>:\n", "\n<-FormTextArea>:\n"):
        start = kv.index(rule_name)
        end = kv.find("\n<", start + len(rule_name))
        block = kv[start:end]
        border_pos = block.rfind("rounded_rectangle:")
        fg_pos = block.rfind("self.foreground_color")
        assert border_pos != -1 and fg_pos > border_pos, f"{rule_name.strip()} 未在绘制边框后恢复 foreground_color"


def test_collapsible_sections_use_collapsible_box():
    """task_fund / case_edit / claim_edit 的折叠区均使用 CollapsibleBox，避免零高度容器点击穿透。"""
    for filename in ("ui_task.py", "ui_edit.py"):
        text = (MOBILE_DIR / filename).read_text(encoding="utf-8")
        assert "height: self.minimum_height if root.adv_open else 0" not in text, filename
        assert "CollapsibleBox:" in text, filename


# ---------------------------------------------------------------- 2. 无头 Kivy 端到端视觉与交互回归


def test_kivy_full_ui_rendering_guide_home_navigation_and_popups(tmp_path):
    pytest.importorskip("kivy")
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.uix.label import Label
    from kivy.uix.popup import Popup
    from kivy.uix.scrollview import ScrollView

    from app.core.models import Claim, RateSegment
    from app.mobile.app import ExecFundApp
    from app.mobile.ui_base import AppPopup, CollapsibleBox

    def tick(n: int = 6) -> None:
        for _ in range(n):
            Clock.tick()

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    db_file = tmp_path / "ui_r5.db"
    os.environ["EXECFUND_MOBILE_DB"] = str(db_file)
    try:
        Window.size = (412, 860)
        app = ExecFundApp()
        root = app.build()
        Window.add_widget(root)
        app.export_dir = lambda: (tmp_path / "out").mkdir(parents=True, exist_ok=True) or (tmp_path / "out")
        tick()

        # 1) 首次解锁自动弹出浅色新手引导，并完整翻完 5 页
        app.on_unlock("UiPass-789", "UiPass-789")
        tick(8)
        popups = [w for w in Window.children if isinstance(w, Popup)]
        assert len(popups) == 1 and isinstance(popups[0], AppPopup)
        guide_popup = popups[0]
        # 弹窗底色必须为浅白卡片，而非 Kivy 默认深黑底
        assert all(c > 0.9 for c in guide_popup.background_color[:3])
        assert guide_popup.background == ""

        # 找到 ScrollView 与「下一步」按钮，验证第 1~5 页正文均可见且每段高度 > 0
        def _find_all(widget, cls):
            found = []
            if isinstance(widget, cls):
                found.append(widget)
            for ch in widget.children:
                found.extend(_find_all(ch, cls))
            return found

        svs = _find_all(guide_popup, ScrollView)
        assert svs, "新手引导缺少滚动区域"
        sv = svs[0]
        for page_idx in range(5):
            tick(4)
            para_labels = [w for w in _find_all(sv, Label) if (w.text or "").strip()]
            assert para_labels, f"新手引导第 {page_idx + 1} 页正文为空"
            assert all(lbl.height > 10 for lbl in para_labels)
            assert abs(sv.scroll_y - 1.0) < 0.05
            if page_idx == 4:
                # 第 5 页速查表按段拆分，杜绝单张纹理超过安卓 GL_MAX_TEXTURE_SIZE(4096px)
                assert len(para_labels) >= 10
            # 点击「下一步」进入下一页（最后一页写入示例数据并关闭）
            from app.mobile.ui_base import PrimaryButton

            next_btns = _find_all(guide_popup, PrimaryButton)
            assert next_btns
            next_btns[0].trigger_action(duration=0)
            tick(4)

        # 关闭后 Window 不应残留任何弹窗
        assert not [w for w in Window.children if isinstance(w, Popup)]

        # 2) 首页卡片、待办数字与按钮几何正常，无重叠错位
        s_home = app.sm.get_screen("home")
        assert app.sm.current == "home"
        assert s_home.ids.open_count.height > 20
        assert s_home.ids.review_count.height > 20
        assert s_home.ids.recent_text.height > 10

        # 3) 快速计算入口（使用引导填入的示例案件）→ 修改金额重算 → 返回首页
        app.goto_quick_calc()
        tick()
        assert app.sm.current == "quick_calc"
        s_quick = app.sm.get_screen("quick_calc")
        s_quick.ids.quick_amount.text = "50000"
        s_quick.ids.quick_cutoff.text = "2026-01-31"
        app.run_quick_calc()
        tick()
        assert "草稿" in s_quick.ids.quick_result_head.text
        s_quick.ids.quick_amount.text = "60000"
        app.run_quick_calc()
        tick()
        assert "60,000.00" in s_quick.ids.quick_result_head.text

        # Android 返回键从快速计算返回首页
        assert app._on_keyboard(Window, 27) is True
        tick()
        assert app.sm.current == "home"
        assert s_home.ids.open_count.text == "1"

        # 4) 完整计算入口：折叠区 CollapsibleBox 收起时不绘制子节点也不拦截点击，且 ids 仍可用
        app.goto_task_fund()
        tick()
        s_fund = app.sm.get_screen("task_fund")
        assert s_fund.adv_open is False
        cboxes = _find_all(s_fund, CollapsibleBox)
        assert len(cboxes) == 1
        cbox = cboxes[0]
        assert cbox.height == 0 and cbox.children == [] and cbox.disabled is True
        assert s_fund.ids.priority_first is not None
        s_fund.toggle_adv()
        tick()
        assert cbox.open is True and len(cbox.children) > 0 and cbox.disabled is False
        s_fund.toggle_adv()
        tick()
        assert cbox.open is False and cbox.children == []

        # 5) 历史记录、数据备份、设置页面切换 + 返回键关闭弹窗 + 锁定退出与重新解锁恢复
        app.goto_history()
        tick()
        assert app.sm.current == "history"
        app.goto_backup()
        tick()
        assert app.sm.current == "backup"
        app.goto_settings()
        tick()
        assert app.sm.current == "settings"
        app.open_guide()
        tick()
        assert len([w for w in Window.children if isinstance(w, Popup)]) == 1
        # Android 返回键优先关闭弹窗而不退出页面
        assert app._on_keyboard(Window, 27) is True
        tick()
        assert not [w for w in Window.children if isinstance(w, Popup)]
        assert app.sm.current == "settings"

        # 导出草稿材料
        app.goto_task_export()
        tick()
        app.generate_materials()
        tick()
        assert app._last_export_paths and all(p.exists() for p in app._last_export_paths.values())

        # 锁定退出 → 重新解锁 → 继续上次核算恢复
        app.lock()
        tick()
        assert app.sm.current == "login"
        assert not [w for w in Window.children if isinstance(w, Popup)]
        app.on_unlock("UiPass-789", "")
        tick()
        assert app.sm.current == "home"
        # 已看过引导，不再重复弹出
        assert not [w for w in Window.children if isinstance(w, Popup)]
        app.resume_last_task()
        tick()
        assert app.controller.task is not None

        app.on_stop()
        Window.remove_widget(root)
    finally:
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db
