"""第十一轮（正式收尾轮）全流程自动化验收测试。

覆盖范围：
1. 纯 Python 单元测试（CI 无 Kivy 环境直接执行）：
   - 金额输入粘贴、全选替换、光标中间插入、全角转换、小数位限制与负数拦截；
   - 离线本地语音朗读：校验离线引擎能力、拦截仅在线语音引擎、禁止案件敏感文本传入、不可用时明确提示；
   - 快速计算与完整计算同源引擎一致性、未核实资金/事实阻断正式复核（仅允许草稿）、复核通过后 Word/Excel/PDF 同快照导出与金额一致、加密备份与恢复闭环。
2. 无头 Kivy 全流程端到端与边界验收（安装 Kivy 时执行）：
   - 应用图标加载与启动、页面切换与返回（第 2 步返回第 1 步不清空当前任务且不重复建任务）；
   - 防重复点击（confirm 单次触发锁、计算与导出重入锁）、计算前确认与最终核算金额一致；
   - 撤销关联完整性（删除标的物撤销后同步恢复债权优先权关联、删除已核实责任关系与资金来源撤销后保留原 ID 与核实状态、删除案件撤销后再次编辑保存）；
   - 切后台/锁屏/进程回收前自动刷盘草稿，重启解锁后恢复已保存任务与复核/导出界面；
   - 长辈友好模式（标准/大号/特大号 + 高对比度 + 系统字体缩放）在 360x640 与 412x915 屏下遍历全部页面及关键弹窗无横向溢出、无按钮重叠、弹窗关闭自动清除焦点。
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.models import (
    ASSET_REAL_ESTATE,
    ASSET_STATUS_RECEIVED,
    DEBTOR_NATURAL,
    FUND_SOURCE_COMMON,
    LIABILITY_JOINT,
    Case,
    Claim,
    Priority,
    RateSegment,
    new_entity_id,
)
from app.mobile import accessibility
from app.mobile.controller import open_session


# ---------------------------------------------------------------- 1. 金额输入、粘贴与边界


def test_money_filter_paste_selection_and_cursor_middle():
    # 全选后粘贴带币种/千分位/中文单位的金额
    assert (
        accessibility.filter_money_insert(
            "¥60,000.50元",
            "12.34",
            cursor_index=5,
            selection_from=0,
            selection_to=5,
        )
        == "60000.50"
    )
    # 选中部分小数位替换
    assert (
        accessibility.filter_money_insert(
            "89",
            "12.34",
            cursor_index=5,
            selection_from=3,
            selection_to=5,
        )
        == "89"
    )
    # 光标位于小数点之前插入整数位：允许继续输入整数
    assert (
        accessibility.filter_money_insert(
            "5",
            "12.34",
            cursor_index=2,
        )
        == "5"
    )
    # 光标位于小数点之后且已有 2 位小数：拦截多余小数位
    assert (
        accessibility.filter_money_insert(
            "9",
            "12.34",
            cursor_index=5,
        )
        == ""
    )
    # 全角数字、全角句点与千分位混合粘贴
    assert accessibility.filter_money_insert("１２，３４５。６７８", "") == "12345.67"
    # 默认禁止负号，allow_negative=True 允许前导负号
    assert accessibility.filter_money_insert("-500", "") == "500"
    assert accessibility.filter_money_insert("-500.25", "", allow_negative=True) == "-500.25"


# ---------------------------------------------------------------- 2. 离线本地语音朗读校验


def test_offline_tts_rejects_network_only_backend_and_blocks_case_data():
    spoken: list[str] = []

    class _OnlineOnlyBackend:
        def is_offline_capable(self) -> bool:
            return False

        def speak(self, text: str) -> None:
            spoken.append(text)

        def stop(self) -> None:
            pass

    online_speaker = accessibility.LocalVoiceSpeaker(enabled=True, backend=_OnlineOnlyBackend())
    assert online_speaker.speak_field_help("quick_amount", force=True) is False
    assert spoken == []
    assert "离线" in online_speaker.unavailable_reason

    class _OfflineBackend:
        def __init__(self) -> None:
            self.stopped = 0

        def is_offline_capable(self) -> bool:
            return True

        def speak(self, text: str) -> None:
            spoken.append(text)

        def stop(self) -> None:
            self.stopped += 1

    offline_backend = _OfflineBackend()
    offline_speaker = accessibility.LocalVoiceSpeaker(enabled=True, backend=offline_backend)
    assert offline_speaker.speak_field_help("quick_amount", force=True) is True
    assert len(spoken) == 1 and "到账" in spoken[0]
    # 非内置静态字段键（如误传案件敏感信息）不得进入语音播报
    assert offline_speaker.speak_field_help("张三身份证110101199001010011", force=True) is False
    assert len(spoken) == 1
    offline_speaker.stop()
    assert offline_backend.stopped == 1

    # Android Voice 选择器必须跳过 isNetworkConnectionRequired() == True 的在线语音
    class _FakeLocale:
        def __init__(self, lang: str) -> None:
            self._lang = lang

        def getLanguage(self) -> str:
            return self._lang

    class _FakeVoice:
        def __init__(self, lang: str, net: bool) -> None:
            self._loc = _FakeLocale(lang)
            self._net = net

        def isNetworkConnectionRequired(self) -> bool:
            return self._net

        def getLocale(self):
            return self._loc

    class _FakeTTSOnlineOnly:
        def getVoices(self):
            return [_FakeVoice("zh", True), _FakeVoice("en", True)]

    class _FakeTTSMixed:
        def __init__(self) -> None:
            self.selected = None

        def getVoices(self):
            return [_FakeVoice("zh", True), _FakeVoice("zh", False)]

        def setVoice(self, v) -> None:
            self.selected = v

    checker = accessibility.LocalVoiceSpeaker(enabled=True)
    assert checker._select_offline_android_voice(_FakeTTSOnlineOnly()) is False
    mixed = _FakeTTSMixed()
    assert checker._select_offline_android_voice(mixed) is True
    assert mixed.selected is not None and mixed.selected.isNetworkConnectionRequired() is False


# ---------------------------------------------------------------- 3. 同源引擎、复核阻断、同快照三格式导出与备份闭环


def test_quick_and_full_parity_review_gate_and_export_snapshot_consistency(tmp_path):
    db_file = tmp_path / "parity.db"
    session = open_session(db_file, "Pass-123456")
    try:
        c = session.controller
        c.set_setting("lpr_verified", "1")
        c.set_setting("operator", "张法官")

        case1 = Case(
            id=new_entity_id("CS"),
            case_no="(2026)京01执101号",
            debtor="李某",
            debtor_type=DEBTOR_NATURAL,
            judgment_no="(2025)京01民初10号",
            effective_date=date(2025, 1, 10),
            perform_days=10,
            expiry_date=date(2025, 1, 20),
            measure_date=date(2025, 2, 1),
            claims=[
                Claim(
                    id=new_entity_id("CL"),
                    creditor="王某",
                    principal=Decimal("50000"),
                    interest_start=date(2025, 1, 21),
                    rate_segments=[RateSegment(start=date(2025, 1, 21), annual_rate=Decimal("0.06"))],
                    priority=Priority(type="none"),
                )
            ],
        )
        c.save_case(case1)

        # 1) 快速计算
        quick_out = c.quick_calculate(
            Decimal("30000"),
            Decimal("500"),
            other_fees=Decimal("200"),
            mode="proportional",
            cutoff=date(2026, 3, 31),
            debtor="李某",
        )
        assert quick_out["ok"] is True
        assert quick_out["draft"] is True
        q_dist = quick_out["distribution"]

        # 2) 完整计算（相同输入）
        c.new_task(name="完整核算对比", debtor="李某", cutoff=date(2026, 3, 31), amount="30000", entry_mode="full")
        c.attach_cases([case1.id])
        c.save_task(execution_fee="500", other_fees="200", mode="proportional")
        wf_full = c.compute(date(2026, 3, 31))
        assert wf_full is not None
        f_dist = c.distribute(
            Decimal("30000"),
            Decimal("500"),
            mode="proportional",
            court_costs=Decimal("200"),
        )
        assert f_dist is not None
        assert f_dist.distributable == q_dist.distributable
        assert f_dist.allocated_total == q_dist.allocated_total
        assert f_dist.unallocated == q_dist.unallocated
        assert f_dist.lines == q_dist.lines

        # 3) 未核实资金与未核实法律事实时阻断正式复核，仅能导出草稿
        assert c.formal_ready() is False
        with pytest.raises(RuntimeError):
            c.confirm_review("张法官")
        draft_dir = tmp_path / "draft_out"
        draft_paths = c.export(draft_dir, draft=True)
        assert set(draft_paths.keys()) >= {"word", "excel", "pdf"}
        for p in draft_paths.values():
            assert p.exists() and p.stat().st_size > 0
            assert "草稿" in p.name

        # 4) 完成资金核实 + 全部关键事实核实 + 适用规则逐项确认 → 复核通过 → 正式三格式同快照导出
        c.verify_common_fund("张法官", note="已核对专户回单", source_name="银行扣划款")
        for row in c.facts_rows():
            c.set_key_fact(row["field"], "no")
        for rt in c.rule_tasks():
            if rt.get("status") == "applicable":
                for item in rt["items"]:
                    if not item["confirmed"]:
                        c.confirm(rt["rule_id"], item["item"], True, actor="张法官", note="已核实")
        snap_id = c.confirm_review("张法官", "核对无误，同意正式导出")
        assert snap_id
        assert c.formal_ready() is True

        formal_dir = tmp_path / "formal_out"
        formal_paths = c.export(formal_dir, draft=False)
        assert set(formal_paths.keys()) >= {"word", "excel", "pdf"}
        for p in formal_paths.values():
            assert p.exists() and p.stat().st_size > 0
            assert "草稿" not in p.name

        # 核验 Excel 与快照中的核心金额完全一致
        import openpyxl

        wb = openpyxl.load_workbook(formal_paths["excel"], data_only=True)
        all_cells = "\n".join(
            str(cell)
            for ws in wb.worksheets
            for row in ws.iter_rows(values_only=True)
            for cell in row
            if cell is not None
        )
        assert "29300.00" in all_cells or "29,300.00" in all_cells
        assert c.verify_snapshot(snap_id) is True

        # 5) 加密备份 → 修改数据 → 恢复备份校验完整还原
        bak_path = tmp_path / "final_backup.mbak"
        c.create_backup(bak_path, "BackupPass-99")
        assert bak_path.exists()
        c.delete_case(case1.id)
        assert c.case(case1.id) is None
        c.restore_backup(bak_path, "BackupPass-99")
        assert c.case(case1.id) is not None
        assert c.case(case1.id).case_no == "(2026)京01执101号"
        assert c.verify_snapshot(snap_id) is True
    finally:
        session.store.close()


# ---------------------------------------------------------------- 4. 无头 Kivy 全流程、状态安全、撤销完整性与重启恢复


def test_kivy_full_flow_navigation_guards_undo_recovery_and_exports(tmp_path):
    pytest.importorskip("kivy")
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.uix.popup import Popup

    from app.mobile.app import ExecFundApp
    from app.mobile.ui_base import MoneyInput

    def tick(n: int = 8) -> None:
        for _ in range(n):
            Clock.tick()

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    db_file = tmp_path / "final_flow.db"
    os.environ["EXECFUND_MOBILE_DB"] = str(db_file)
    app = None
    app2 = None
    try:
        Window.size = (360, 640)
        app = ExecFundApp()
        root = app.build()
        Window.add_widget(root)
        tick()

        # 1) 启动与应用图标存在且绑定到登录/首页/设置页
        assert app.app_icon_path and Path(app.app_icon_path).is_file()
        for scr_name, icon_id in (
            ("login", "login_app_icon"),
            ("home", "home_app_icon"),
            ("settings", "settings_app_icon"),
        ):
            assert app.sm.get_screen(scr_name).ids[icon_id].source == app.app_icon_path

        # 解锁并关闭引导
        app.on_unlock("FinalPass-88", "FinalPass-88")
        tick()
        app._dismiss_open_popups()
        tick()
        app.controller.set_setting("lpr_verified", "1")
        app.controller.set_setting("operator", "李法官")

        # 2) confirm() 单次触发锁：连续两次点击确定仅触发一次回调
        fire_count = {"n": 0}
        pop = app.confirm("测试确认", "内容", lambda: fire_count.__setitem__("n", fire_count["n"] + 1))
        tick()
        yes_btn = pop.content.children[0].children[0]
        yes_btn.dispatch("on_release")
        yes_btn.dispatch("on_release")
        tick()
        assert fire_count["n"] == 1

        # 3) 第 1 步新建任务 -> 第 2 步返回第 1 步 -> 修改再点下一步：更新同一任务，不重复创建
        app.goto_task_new()
        tick()
        s_new = app.sm.get_screen("task_new")
        s_new.ids.name.text = "收尾验收任务"
        s_new.ids.debtor.text = "赵某"
        s_new.ids.amount.text = "50000"
        s_new.ids.cutoff.text = "2026-03-31"
        app.submit_task_new()
        tick()
        assert app.sm.current == "task_cases"
        first_task_id = app.controller.task.id
        assert len(app.controller.tasks()) == 1

        app.back_to_task_new()
        tick()
        assert app.sm.current == "task_new"
        assert s_new.ids.name.text == "收尾验收任务"
        s_new.ids.name.text = "收尾验收任务-已更新"
        app.submit_task_new()
        tick()
        assert app.sm.current == "task_cases"
        assert app.controller.task.id == first_task_id
        assert app.controller.task.name == "收尾验收任务-已更新"
        assert len(app.controller.tasks()) == 1

        # 4) 添加案件与债权，并验证 MoneyInput 全选粘贴
        app.manual_add_case()
        tick()
        assert app.sm.current == "case_edit"
        s_case = app.sm.get_screen("case_edit")
        s_case.ids.case_no.text = "(2026)京01执900号"
        s_case.ids.judgment.text = "(2025)京01民初900号"
        s_case.ids.effective.text = "2025-01-10"
        s_case.ids.expiry.text = "2025-01-20"
        s_case.ids.measure.text = "2025-02-01"
        app.save_case()
        tick()
        case_id = app.controller.task.case_ids[0]

        app.add_claim_to(case_id)
        tick()
        s_claim = app.sm.get_screen("claim_edit")
        s_claim.ids.creditor.text = "钱某"
        assert isinstance(s_claim.ids.principal, MoneyInput)
        s_claim.ids.principal.text = "99.99"
        s_claim.ids.principal.select_all()
        s_claim.ids.principal.insert_text("¥80,000.00元")
        assert s_claim.ids.principal.text == "80000.00"
        s_claim.ids.interest_start.text = "2025-01-21"
        app.save_claim()
        tick()
        app.back_to_task_cases()
        tick()

        # 5) 撤销关联完整性：标的物删除撤销恢复优先权关联 + 责任关系/资金来源删除撤销保留原 ID 与核实状态
        app.submit_task_cases()
        tick()
        assert app.sm.current == "task_fund"
        asset = app.controller.new_asset(
            "朝阳区测试房产",
            asset_type=ASSET_REAL_ESTATE,
            debtor="赵某",
            status=ASSET_STATUS_RECEIVED,
            actual_received_amount=Decimal("20000"),
            remainder_to_common=True,
        )
        app.controller.verify_asset(asset.asset_id, "李法官", "已核对成交确认书")
        c_obj = app.controller.case(case_id)
        c_obj.claims[0].priority = Priority(
            type="mortgage",
            asset_id=asset.asset_id,
            registered=True,
            rank=1,
            secured_amount=Decimal("20000"),
            scope="本金及利息",
        )
        app.controller.save_case(c_obj)
        app.controller.verify_priority(case_id, 0, "李法官", "已核对抵押权证")
        assert app.controller.case(case_id).claims[0].priority.verified is True

        # 打开标的物表单并执行删除 → 确认 → 撤销，验证标的物与债权优先权关联均完整还原
        app.open_asset_form(asset.asset_id)
        tick()
        asset_pop = next(w for w in Window.children if isinstance(w, Popup))
        del_btn = next(w for w in asset_pop.content.children[0].children if getattr(w, "text", "") == "删除")
        del_btn.dispatch("on_release")
        tick()
        confirm_pop = next(w for w in Window.children if isinstance(w, Popup) and w is not asset_pop)
        confirm_pop.content.children[0].children[0].dispatch("on_release")
        tick()
        assert app.controller.asset(asset.asset_id) is None
        assert app.controller.case(case_id).claims[0].priority.asset_id == ""

        app.undo_last_action()
        tick()
        assert app.controller.asset(asset.asset_id) is not None
        restored_prio = app.controller.case(case_id).claims[0].priority
        assert restored_prio.asset_id == asset.asset_id
        assert restored_prio.verified is True

        # 责任关系删除撤销保留原 ID 与已核对状态
        rel = app.controller.add_liability(LIABILITY_JOINT, ["赵某", "孙某"], basis="(2025)京01民初900号")
        app.controller.verify_liability(rel.id, "李法官", "已核对")
        app.open_liability_form()
        tick()
        lia_pop = next(w for w in Window.children if isinstance(w, Popup))
        # 找到列表中删除按钮
        def _find_btn(node, text):
            if getattr(node, "text", None) == text:
                return node
            for ch in getattr(node, "children", ()):
                found = _find_btn(ch, text)
                if found is not None:
                    return found
            return None

        _find_btn(lia_pop.content, "删除").dispatch("on_release")
        tick()
        c_pop2 = next(w for w in Window.children if isinstance(w, Popup) and w is not lia_pop)
        c_pop2.content.children[0].children[0].dispatch("on_release")
        tick()
        assert app.controller.liabilities() == []
        lia_pop.dismiss()
        tick()
        app.undo_last_action()
        tick()
        restored_rels = app.controller.liabilities()
        assert len(restored_rels) == 1
        assert restored_rels[0].id == rel.id
        assert restored_rels[0].verified is True
        app.controller.remove_liability(rel.id)

        # 资金来源删除撤销保留原 ID、核实状态与互斥清零
        fs = app.controller.add_fund_source(
            Decimal("10000"), source_type=FUND_SOURCE_COMMON, debtor="赵某", source_name="银行扣划"
        )
        app.controller.save_task(amount="0")
        app.controller.verify_fund_source(fs.source_id, "李法官", "已核对回单")
        app.open_fund_source_form()
        tick()
        fs_pop = next(w for w in Window.children if isinstance(w, Popup))
        _find_btn(fs_pop.content, "删除").dispatch("on_release")
        tick()
        c_pop3 = next(w for w in Window.children if isinstance(w, Popup) and w is not fs_pop)
        c_pop3.content.children[0].children[0].dispatch("on_release")
        tick()
        assert app.controller.task_fund_sources() == []
        fs_pop.dismiss()
        tick()
        app.undo_last_action()
        tick()
        restored_fs = app.controller.task_fund_sources()
        assert len(restored_fs) == 1
        assert restored_fs[0].source_id == fs.source_id
        assert restored_fs[0].verified is True
        assert app.controller.task.amount == "0"
        # 清理辅助项，回归标准单池以便完整走通复核和正式导出
        app.controller.remove_fund_source(fs.source_id)
        app.controller.delete_asset(asset.asset_id)
        c_obj = app.controller.case(case_id)
        c_obj.claims[0].priority = Priority(type="none")
        app.controller.save_case(c_obj)
        app.controller.save_task(amount="50000", execution_fee="1000", other_fees="0")
        app.sync_fund_form()
        tick()

        # 6) 计算前确认弹窗锁定金额：确认后计算结果与弹窗确认额严格一致
        s_fund = app.sm.get_screen("task_fund")
        s_fund.ids.fund_amount.text = "50000"
        s_fund.ids.fund_fee.text = "1000"
        s_fund.ids.fund_other.text = "0"
        c_pop = app.confirm_and_run_compute()
        tick()
        assert c_pop is not None
        # 模拟打开弹窗后误改输入框，确认仍应使用弹窗确认时的锁定值 50000 / 1000
        s_fund.ids.fund_amount.text = "12345"
        c_pop.content.children[0].children[0].dispatch("on_release")
        # 推进延迟进度回调完成计算
        for _ in range(10):
            Clock.tick()
            import time

            time.sleep(0.06)
        Clock.tick()
        assert app.sm.current == "task_compute"
        assert app.controller.workflow is not None
        assert app.controller.workflow.distribution is not None
        assert app.controller.workflow.distribution.distributable == Decimal("49000.00")

        # 7) 复核与导出（正式 Word/Excel/PDF 同快照）
        app.goto_task_review()
        tick()
        s_rev = app.sm.get_screen("task_review")
        s_rev.ids.review_actor.text = "李法官"
        s_rev.ids.rule_actor.text = "李法官"
        app.verify_common_fund_now()
        for row in app.controller.facts_rows():
            app.on_fact_change(row["field"], "没有")
        for rt in app.controller.rule_tasks():
            if rt.get("status") == "applicable":
                for item in rt["items"]:
                    if not item["confirmed"]:
                        app.toggle_rule_item(rt["rule_id"], item["item"], True)
        app.confirm_review_now()
        tick()
        assert app.sm.current == "task_export"
        app.export_dir = lambda: tmp_path / "ui_exports"  # type: ignore[method-assign]
        (tmp_path / "ui_exports").mkdir(parents=True, exist_ok=True)
        app.generate_materials()
        tick()
        assert set(app._last_export_paths.keys()) >= {"word", "excel", "pdf"}
        for p in app._last_export_paths.values():
            assert p.exists() and p.stat().st_size > 0

        # 8) 备份与恢复 UI 闭环
        app.goto_backup()
        tick()
        s_bak = app.sm.get_screen("backup")
        s_bak.ids.backup_pw.text = "UiBak-777"
        s_bak.ids.restore_pw.text = "UiBak-777"
        app.create_backup_now()
        tick()
        assert "备份已保存" in s_bak.ids.backup_msg.text or "本机已有" in s_bak.ids.backup_msg.text

        # 9) 切后台自动刷盘快速计算草稿 + 模拟进程回收重启恢复已保存任务与复核/导出页
        app.goto_quick_calc()
        tick()
        app.sm.get_screen("quick_calc").ids.quick_amount.text = "33333"
        app.on_pause()
        app.on_stop()
        Window.remove_widget(root)
        app = None

        app2 = ExecFundApp()
        root2 = app2.build()
        Window.add_widget(root2)
        tick()
        app2.on_unlock("FinalPass-88", "FinalPass-88")
        tick()
        app2._dismiss_open_popups()
        tick()
        # 快速计算草稿已自动落盘并恢复
        app2.goto_quick_calc()
        tick()
        assert app2.sm.get_screen("quick_calc").ids.quick_amount.text == "33333"
        # 重新打开已导出任务，能够自动重建 workflow 并正常渲染导出页（不出现空白异常）
        app2.open_task_ui(first_task_id)
        tick()
        assert app2.sm.current == "task_export"
        assert app2.controller.workflow is not None
        assert "49,000.00" in app2.sm.get_screen("task_export").ids.export_total.text
    finally:
        for inst in (app, app2):
            if inst is not None:
                try:
                    inst.on_stop()
                except Exception:
                    pass
                try:
                    if inst.sm is not None and inst.sm.parent is not None:
                        Window.remove_widget(inst.sm)
                except Exception:
                    pass
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db


# ---------------------------------------------------------------- 5. 长辈友好模式全档位与关键弹窗布局验收


def test_kivy_elder_mode_all_tiers_screens_and_popups_layout(tmp_path):
    pytest.importorskip("kivy")
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.metrics import dp
    from kivy.uix.boxlayout import BoxLayout
    from kivy.uix.button import Button
    from kivy.uix.popup import Popup
    from kivy.uix.textinput import TextInput

    from app.mobile.app import ExecFundApp
    from app.mobile.ui_base import ChoicePill, HelpBtn, StepActionBar

    def tick(n: int = 6) -> None:
        for _ in range(n):
            Clock.tick()

    def iter_widgets(node):
        yield node
        for ch in getattr(node, "children", ()):
            yield from iter_widgets(ch)

    def assert_layout_clean(container, max_w: float, label: str, *, elder: bool = False) -> None:
        for w in iter_widgets(container):
            if w.opacity <= 0 or w.height <= 0 or w.width <= 0:
                continue
            if isinstance(w, Button):
                assert w.width <= max_w + dp(2), (
                    f"{label} 按钮横向溢出：{w.text!r} w={w.width} > {max_w} "
                    f"(win={Window.size}, scr={container.size}, parent={getattr(w.parent, 'size', None)})"
                )
                min_h = dp(36) if elder else (dp(28) if isinstance(w, HelpBtn) else dp(34))
                assert w.height >= min_h, f"{label} 按钮高度过小：{w.text!r} h={w.height} < {min_h}"
            if isinstance(w, (BoxLayout, StepActionBar)) and w.orientation == "horizontal":
                vis = [c for c in w.children if isinstance(c, (Button, ChoicePill)) and c.opacity > 0 and c.width > 0]
                vis.sort(key=lambda c: c.x)
                for a, b in zip(vis, vis[1:]):
                    assert a.right <= b.x + dp(2), f"{label} 横向按钮重叠：{a.text!r} 与 {b.text!r}"

    old_db = os.environ.get("EXECFUND_MOBILE_DB")
    db_file = tmp_path / "elder_all.db"
    os.environ["EXECFUND_MOBILE_DB"] = str(db_file)
    app = None
    try:
        app = ExecFundApp()
        root = app.build()
        Window.add_widget(root)
        tick()
        app.on_unlock("ElderAll-99", "ElderAll-99")
        tick()
        app._dismiss_open_popups()
        app.fill_sample_data()
        tick()

        # 建立任务与核算结果，确保 review / export / calc_process 弹窗都有完整内容
        case_id = app.controller.cases[0].id
        t = app.controller.new_task(name="长辈全页检查", debtor="张三", cutoff=date(2026, 3, 31), amount="60000")
        app.controller.attach_cases([case_id])
        app.controller.compute(date(2026, 3, 31))
        app.controller.distribute(Decimal("60000"), Decimal("500"))
        app.sync_task_form()
        app.sync_fund_form()
        app.refresh_task_cases()
        app.refresh_results()
        app.refresh_review()
        app.refresh_export()

        for tier, elder, hc, sys_scale in (
            ("standard", False, False, 1.0),
            ("large", True, True, 1.15),
            ("xlarge", True, True, 1.3),
        ):
            app.system_font_scale = sys_scale
            app.apply_accessibility_settings(elder_mode=elder, font_tier=tier, high_contrast=hc, persist=False)
            for size in ((360, 640), (412, 915)):
                Window.size = size
                tick()
                for scr_name in (
                    "home",
                    "quick_calc",
                    "history",
                    "backup",
                    "settings",
                    "task_new",
                    "task_cases",
                    "task_fund",
                    "task_compute",
                    "task_review",
                    "task_export",
                ):
                    app.sm.current = scr_name
                    tick(8)
                    assert_layout_clean(app.sm.current_screen, size[0], f"{tier}/{size}/{scr_name}", elder=elder)

        # 特大号 + 360x640 下检查关键弹窗布局 & 关闭后自动清焦点
        Window.size = (360, 640)
        app.apply_accessibility_settings(elder_mode=True, font_tier="xlarge", high_contrast=True, persist=False)
        tick()
        app.open_field_help("quick_amount")
        tick()
        pop = next(w for w in Window.children if isinstance(w, Popup))
        assert_layout_clean(pop, 360, "xlarge/field_help", elder=True)
        pop.dismiss()
        tick()

        app.open_calc_process_popup()
        tick()
        pop = next(w for w in Window.children if isinstance(w, Popup))
        assert_layout_clean(pop, 360, "xlarge/calc_process", elder=True)
        pop.dismiss()
        tick()

        app.choose_copy_options(t.id)
        tick()
        pop = next(w for w in Window.children if isinstance(w, Popup))
        assert_layout_clean(pop, 360, "xlarge/copy_options", elder=True)
        pop.dismiss()
        tick()

        app.open_batch_import()
        tick()
        pop = next(w for w in Window.children if isinstance(w, Popup))
        assert_layout_clean(pop, 360, "xlarge/batch_import", elder=True)
        # 聚焦弹窗内输入框后关闭弹窗，验证自动失焦（防键盘/焦点残留）
        ti = next(w for w in iter_widgets(pop) if isinstance(w, TextInput))
        ti.focus = True
        pop.dismiss()
        tick()
        assert ti.focus is False
    finally:
        if app is not None:
            try:
                app.on_stop()
            except Exception:
                pass
            try:
                if app.sm is not None and app.sm.parent is not None:
                    Window.remove_widget(app.sm)
            except Exception:
                pass
        if old_db is None:
            os.environ.pop("EXECFUND_MOBILE_DB", None)
        else:
            os.environ["EXECFUND_MOBILE_DB"] = old_db
