"""首页、历史核算、设置页的交互逻辑。

界面只做展示，所有数据来自 MobileController；这里负责把任务、快照、设置
渲染成手机端可直接点击的卡片，并处理搜索、复制、删除二次确认等交互。
"""

from __future__ import annotations

from datetime import date

from kivy.clock import Clock
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.checkbox import CheckBox
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView

from .tasks import KEY_FACTS
from .ui_base import AppPopup as Popup, DangerButton, GhostButton, InfoRow, PrimaryButton, RowButton
from .ui_util import format_money, parse_date


class HomeMixin:
    """首页与历史核算相关方法（由 ExecFundApp 组装）。"""

    # ---------- 导航 ----------
    def goto_home(self) -> None:
        if self.sm is None:
            return
        self.refresh_home()
        self.sm.current = "home"

    def goto_history(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        self.sm.current = "history"
        self.refresh_history()

    def goto_backup(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        self.sm.current = "backup"
        self.refresh_backup_list()

    def goto_settings(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        screen = self.sm.get_screen("settings")
        if "settings_msg" in screen.ids:
            screen.ids.settings_msg.text = ""
        self.sm.current = "settings"
        self.sync_settings_ui()

    # ---------- 首页 ----------
    def refresh_home(self) -> None:
        if self.sm is None or not self.sm.has_screen("home"):
            return
        screen = self.sm.get_screen("home")
        if self.controller is None:
            screen.ids.recent_text.text = "尚未解锁"
            return
        c = self.controller
        recent = c.recent_task()
        if recent is None:
            screen.ids.recent_text.text = "还没有核算记录"
            screen.ids.recent_sub.text = "常见案件点「快速计算」一页算完；复杂案件点「新建核算（完整计算）」"
        else:
            screen.ids.recent_text.text = f"最近一次：{recent.display_name}（{recent.status_label}）"
            screen.ids.recent_sub.text = (
                f"截止 {recent.cutoff} · 到位 {format_money(recent.amount)} 元 · "
                f"更新于 {recent.updated_at.replace('T', ' ')}"
            )
        screen.ids.open_count.text = str(len(c.open_tasks()))
        screen.ids.review_count.text = str(c.pending_review_total())
        grid = screen.ids.open_tasks
        grid.clear_widgets()
        open_tasks = c.open_tasks()
        if not open_tasks:
            grid.add_widget(InfoRow(text="没有未完成的任务。点「新建核算」开始一次新的核算。"))
            return
        for task in open_tasks[:5]:
            btn = RowButton(
                text=f"{task.display_name} · {task.step_label}\n"
                f"被执行人 {task.debtor or '未填'} · 截止 {task.cutoff} · 待复核 {task.review_open} 项"
            )
            btn.bind(on_release=lambda _b, tid=task.id: self.open_task_ui(tid))
            grid.add_widget(btn)

    def resume_last_task(self) -> None:
        if not self.require_login():
            return
        tasks = self.controller.open_tasks()
        if not tasks:
            recent = self.controller.recent_task()
            if recent is not None:
                self.open_task_ui(recent.id)
                return
            self.toast("没有可继续的任务，请先新建核算")
            self.goto_task_new()
            return
        self.open_task_ui(tasks[0].id)

    # ---------- 打开/删除任务 ----------
    def open_task_ui(self, task_id: str) -> None:
        if not self.require_login():
            return
        task = self.controller.open_task(task_id)
        if task is None:
            self.toast(self.controller.last_error or "任务不存在")
            self.refresh_home()
            return
        self._editing_new = False
        self._last_export_paths = {}
        self._last_export_uris = {}
        self._fund_cache = None
        self.sync_task_form()
        self.sync_fund_form()
        step = min(max(int(task.step or 1), 1), 6)
        # 已复核/已导出的任务直接从复核、导出页继续查看
        if task.status in ("reviewed", "exported"):
            step = 6 if task.status == "exported" else 5
        # 进程回收/重启恢复：若任务停留在第 4/5/6 步而内存中尚无 workflow，自动用已保存参数重建核算状态
        if step >= 4 and self.controller.workflow is None:
            cases = self.controller.task_cases()
            if cases and any(c.claims for c in cases):
                from decimal import Decimal
                from .ui_util import parse_money

                try:
                    cutoff = parse_date(task.cutoff, "核算截止日") or date.today()
                    wf = self.controller.compute(cutoff)
                    if wf is not None:
                        amt = (
                            Decimal("0")
                            if self.controller.common_fund_mode() == "itemized"
                            else parse_money(task.amount or "0", "普通到账执行款")
                        )
                        fee = parse_money(task.execution_fee or "0", "执行费用")
                        other = parse_money(task.other_fees or "0", "其他扣除费用")
                        avail = self.controller.confirmed_available_funds(amt)
                        if avail > Decimal("0") and fee + other <= avail:
                            self.controller.distribute(
                                amt,
                                fee,
                                mode=task.mode,
                                priority_first=True if self.controller.is_asset_mode() else task.priority_first,
                                court_costs=other,
                                basis=task.basis,
                                fee_case_no=task.fee_case_no,
                                fee_offsets_claim=task.fee_offsets,
                            )
                except Exception:
                    pass
            if self.controller.workflow is None:
                step = 3 if (cases and any(c.claims for c in cases)) else 2
        if step == 1:
            self.back_to_task_new()
        elif step == 2:
            self.goto_task_cases()
        elif step == 3:
            self.goto_task_fund()
        elif step == 4:
            self.goto_task_compute()
        elif step == 5:
            self.goto_task_review()
        else:
            self.goto_task_export()
        self.toast(f"已打开：{task.display_name}")

    def delete_task_ui(self, task_id: str) -> None:
        task = self.controller.repo.get_task(task_id) if self.controller else None
        if task is None:
            return
        from .tasks import Task

        snapshot_dict = task.to_dict()
        display_name = task.display_name

        def _do() -> None:
            self.controller.delete_task(task_id)

            def _undo() -> None:
                if self.controller is None:
                    return
                self.controller.repo.save_task(Task.from_dict(snapshot_dict))
                self.refresh_history()
                self.refresh_home()

            self.record_undo(f"删除任务「{display_name}」", _undo)
            self.refresh_history()
            self.refresh_home()
            self.toast("任务已删除（可点上方「撤销」立即恢复）")

        self.confirm(
            "删除核算任务",
            f"确定删除「{display_name}」吗？\n删除只移除任务进度，已保存的案件与快照不会丢失；删除后支持撤销。",
            _do,
        )

    # ---------- 历史 ----------
    def on_history_search(self, text: str) -> None:
        self._history_keyword = (text or "").strip()
        Clock.unschedule(self._apply_history_search)
        Clock.schedule_once(self._apply_history_search, 0.35)

    def _apply_history_search(self, *_args) -> None:
        self.refresh_history()

    def clear_history_search(self) -> None:
        if self.sm is None:
            return
        screen = self.sm.get_screen("history")
        prev = screen.ids.search_input.text.strip() or getattr(self, "_history_keyword", "")
        if not prev:
            return
        screen.ids.search_input.text = ""
        self._history_keyword = ""
        self.refresh_history()

        def _undo() -> None:
            if self.sm is None:
                return
            self.sm.get_screen("history").ids.search_input.text = prev
            self._history_keyword = prev
            self.refresh_history()

        self.record_undo(f"清空历史筛选（{prev}）", _undo)
        self.toast("已清空搜索条件（可点「撤销」恢复）")

    def refresh_history(self) -> None:
        if self.sm is None or self.controller is None or not self.sm.has_screen("history"):
            return
        screen = self.sm.get_screen("history")
        tasks = self.controller.search_tasks(getattr(self, "_history_keyword", ""))
        screen.ids.history_summary.text = f"共 {len(tasks)} 条核算记录（点卡片继续或查看）"
        grid = screen.ids.history_list
        grid.clear_widgets()
        if not tasks:
            grid.add_widget(InfoRow(text="没有匹配的核算记录。换个关键词，或回首页新建核算。"))
        btn_h = max(dp(40), self.btn_sm_h)
        del_w = dp(96) if self.elder_mode else dp(84)
        for task in tasks[:40]:
            card = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
            card.bind(minimum_height=card.setter("height"))
            btn = RowButton(
                text=f"{task.display_name}　{task.status_label}\n"
                f"被执行人 {task.debtor or '未填'} · 截止 {task.cutoff}\n"
                f"到位 {format_money(task.amount)} 元 · 更新 {task.updated_at.replace('T', ' ')}"
            )
            btn.bind(on_release=lambda _b, tid=task.id: self.open_task_ui(tid))
            ops = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
            copy_btn = GhostButton(text="复制为新任务", height=btn_h)
            copy_btn.bind(on_release=lambda _b, tid=task.id: self.choose_copy_options(tid))
            del_btn = DangerButton(text="删除", height=btn_h, size_hint_x=None, width=del_w)
            del_btn.bind(on_release=lambda _b, tid=task.id: self.delete_task_ui(tid))
            ops.add_widget(copy_btn)
            ops.add_widget(del_btn)
            card.add_widget(btn)
            card.add_widget(ops)
            grid.add_widget(card)
        self.refresh_snapshots()

    def choose_copy_options(self, task_id: str) -> None:
        """从历史任务复制：专业项目必须由用户明确选择是否复制。"""
        if not self.require_login():
            return
        task = self.controller.repo.get_task(task_id)
        if task is None:
            self.toast("任务不存在")
            return
        btn_h = max(dp(44), self.btn_sm_h)
        row_h = max(dp(48), self.btn_sm_h)
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=self.gap_sm)
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
        content = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        content.bind(minimum_height=content.setter("height"))
        scroll.add_widget(content)
        hint = Label(
            text=(
                f"从「{task.display_name}」复制案件到新任务。\n"
                "默认只复制案件与债权本金等基本信息；以下专业项目请确认是否需要带过来："
            ),
            font_name=self.font_name,
            font_size=self.fs_label,
            color=self.c_text,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        hint.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(10), dp(80)), None)))
        hint.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(24), ts[1] + dp(8))))
        content.add_widget(hint)
        rows: dict[str, CheckBox] = {}
        for key, text in (
            ("payments", "复制历史清偿记录（请核对是否已实际发生）"),
            ("rates", "复制利率分段（请核对判决主文与起算日）"),
            ("priority", "复制优先权（须重新关联标的物并重新核对）"),
            ("assets", "复制执行标的物（须重新核对到账金额与剩余款项归属）"),
            ("liabilities", "复制多被执行人责任关系（须重新核对确认）"),
        ):
            line = BoxLayout(size_hint_y=None, height=row_h, spacing=self.gap_sm)
            cb = CheckBox(active=False, size_hint_x=None, width=dp(42) if self.elder_mode else dp(36), color=self.a_main)
            lbl = Label(
                text=text,
                font_name=self.font_name,
                font_size=self.fs_label,
                color=self.c_text,
                halign="left",
                valign="middle",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(6), dp(80)), None)))
            lbl.bind(texture_size=lambda w, ts, ln=line, rh=row_h: setattr(ln, "height", max(rh, ts[1] + dp(12))))
            line.add_widget(cb)
            line.add_widget(lbl)
            rows[key] = cb
            content.add_widget(line)
        warn = Label(
            text="复制后请重新核对截止日期与已发生的清偿记录，旧核算结果不会带入。",
            font_name=self.font_name,
            font_size=self.fs_hint,
            color=self.c_warn,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        warn.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(10), dp(80)), None)))
        warn.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(20), ts[1] + dp(6))))
        content.add_widget(warn)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        ok = PrimaryButton(text="开始复制", height=btn_h)
        cancel = GhostButton(text="取消", height=btn_h)
        btns.add_widget(ok)
        btns.add_widget(cancel)
        box.add_widget(scroll)
        box.add_widget(btns)
        popup = Popup(title="复制历史案件", content=box, size_hint=(0.95, 0.86), title_size=self.fs_title)

        def _do(*_args) -> None:
            if not self._begin_op("copy_task"):
                return
            try:
                new_cases, new_claims, warnings = self.controller.copy_cases_from_task(
                    task_id,
                    with_payments=rows["payments"].active,
                    with_rates=rows["rates"].active,
                    with_priority=rows["priority"].active,
                    with_assets=rows["assets"].active,
                    with_liabilities=rows["liabilities"].active,
                )
                popup.dismiss()
                if new_cases == 0:
                    self.toast(self.controller.last_error or "没有可复制的案件")
                    return
                self.refresh_task_cases()
                self.goto_task_cases()
                self.toast(f"已复制 {new_cases} 个案件、{new_claims} 条债权")
                self._text_popup("复制结果与核对提示", "\n".join(f"· {w}" for w in warnings))
            finally:
                self._end_op("copy_task")

        ok.bind(on_release=_do)
        cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    # ---------- 快照 ----------
    def refresh_snapshots(self) -> None:
        if self.sm is None or self.controller is None or not self.sm.has_screen("history"):
            return
        grid = self.sm.get_screen("history").ids.snapshot_list
        grid.clear_widgets()
        snaps = self.controller.repo.list_snapshots()[:20]
        if not snaps:
            grid.add_widget(InfoRow(text="还没有快照。复核通过或导出材料时会自动保存一份。"))
            return
        for snap in snaps:
            btn = RowButton(
                text=(
                    f"{snap['id']}　截止 {snap['cutoff']}\n"
                    f"剩余合计 {format_money(snap['total_outstanding'])}　指纹 {snap['sha256'][:12]}\n"
                    "点一下校验是否被篡改"
                )
            )
            btn.bind(on_release=lambda _b, sid=snap["id"]: self.verify_snapshot_popup(sid))
            grid.add_widget(btn)

    def verify_snapshot_popup(self, snapshot_id: str) -> None:
        ok = self.controller.verify_snapshot(snapshot_id)
        self.toast("校验通过：快照完整未篡改" if ok else "校验失败：快照内容与指纹不一致")
        self._text_popup(
            "快照校验",
            f"快照 {snapshot_id}\n\n"
            + ("校验通过：内容与指纹一致，可用于回溯。" if ok else "校验失败：内容被改动或文件损坏，请勿作为依据。"),
        )

    def open_snapshot_compare(self) -> None:
        if not self.require_login():
            return
        snaps = self.controller.repo.list_snapshots()[:20]
        if len(snaps) < 2:
            self.toast("至少要有两份快照才能对比")
            return
        ids = [snap["id"] for snap in snaps]
        btn_h = max(dp(44), self.btn_sm_h)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        caption = Label(
            text="选两份快照：上面当旧快照，下面当新快照",
            font_name=self.font_name,
            font_size=self.fs_label,
            color=self.c_muted,
            size_hint_y=None,
            halign="left",
            valign="middle",
        )
        caption.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
        caption.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(24), ts[1] + dp(4))))
        from .ui_base import FormSpinner

        old_sp = FormSpinner(text=ids[1], values=ids)
        new_sp = FormSpinner(text=ids[0], values=ids)
        result = Label(
            text="",
            font_name=self.font_name,
            font_size=self.fs_body,
            color=self.c_text,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        result.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
        result.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(24), ts[1] + dp(8))))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(result)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        b_ok = PrimaryButton(text="开始对比", height=btn_h)
        b_close = GhostButton(text="关闭", height=btn_h)
        btns.add_widget(b_ok)
        btns.add_widget(b_close)
        box.add_widget(caption)
        box.add_widget(old_sp)
        box.add_widget(new_sp)
        box.add_widget(scroll)
        box.add_widget(btns)
        popup = Popup(title="快照对比", content=box, size_hint=(0.95, 0.9), title_size=self.fs_title)

        def _run(*_args) -> None:
            diff = self.controller.compare_snapshots(old_sp.text, new_sp.text)
            result.text = self._format_snapshot_diff(diff) if diff else self.controller.last_error

        b_ok.bind(on_release=_run)
        b_close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()
        _run()

    def _format_snapshot_diff(self, diff: dict) -> str:
        old, new = diff["left"], diff["right"]
        same_cutoff = old["cutoff"] == new["cutoff"]
        lines = [
            f"旧：截止 {old['cutoff']}　清偿率 {old.get('settle_ratio') or '—'}",
            f"新：截止 {new['cutoff']}　清偿率 {new.get('settle_ratio') or '—'}"
            + ("" if same_cutoff else "　（截止日不同）"),
            "指纹：" + ("两份完全一致（同一份数据）" if diff["hash_same"] else "两份不同（有数据变化）"),
            "",
            "【合计：旧 → 新（差额）】",
        ]
        for row in diff["totals"]:
            if row["delta"] == "0.00":
                lines.append(f"{row['label']}：{row['right']}（无变化）")
            else:
                lines.append(f"{row['label']}：{row['left']} → {row['right']}（{row['delta']}）")
        lines.append("")
        lines.append("【逐债权人本次分配：旧 → 新（差额）】")
        if not diff["creditors"]:
            lines.append("两份快照都没有分配结果，只做过核算。")
        for row in diff["creditors"]:
            lines.append(
                f"{row['case_no']} {row['creditor']}：{row['left_total']} → {row['right_total']}"
                f"（{row['delta']}）　余 {row['left_remaining']} → {row['right_remaining']}"
            )
        return "\n".join(lines)

    # ---------- 设置 ----------
    def sync_settings_ui(self) -> None:
        if not self.controller or self.sm is None:
            return
        from ..core.settlement import ALLOCATION_ORDER_OPTIONS
        from . import theme

        s = self.sm.get_screen("settings")
        cfg = self.controller.settings()
        s.ids.operator.text = cfg.get("operator", "")
        s.ids.lpr_verified.active = cfg.get("lpr_verified") == "1"
        s.ids.day_basis.text = "360天制" if cfg.get("day_basis") == "360" else "365天制"
        s.ids.double_start.text = "届满当日起算" if cfg.get("double_start_rule") == "expiry_date" else "届满次日起算"
        order_val = cfg.get("allocation_order") or ALLOCATION_ORDER_OPTIONS[0][0]
        order_map = dict(ALLOCATION_ORDER_OPTIONS)
        s.ids.alloc_order.text = order_map.get(order_val, ALLOCATION_ORDER_OPTIONS[0][1])
        s.ids.accent_spinner.text = self.accent_label(cfg.get("ui_accent"))
        if "a11y_status_hint" in s.ids:
            mode_txt = "长辈友好模式" if self.elder_mode else "标准模式"
            tier_txt = theme.font_tier_label(self.font_tier)
            hc_txt = "高对比度已开启" if self.high_contrast else "默认对比度"
            voice_txt = "离线语音已开启" if self.voice_help_enabled else "离线语音已关闭"
            sys_pct = int(round(float(self.system_font_scale or 1.0) * 100))
            s.ids.a11y_status_hint.text = (
                f"当前：{mode_txt} · {tier_txt}字体 · {hc_txt} · {voice_txt}（已适配系统缩放 {sys_pct}% 与 TalkBack；全程纯离线）。"
            )

    def save_settings(self) -> None:
        if not self.controller or self.sm is None:
            return
        from ..core.settlement import ALLOCATION_ORDER_OPTIONS

        s = self.sm.get_screen("settings")
        self.controller.set_setting("lpr_verified", "1" if s.ids.lpr_verified.active else "0")
        self.controller.set_setting("day_basis", "360" if "360" in s.ids.day_basis.text else "365")
        self.controller.set_setting(
            "double_start_rule", "expiry_date" if "当日" in s.ids.double_start.text else "next_day"
        )
        label_to_val = {label: val for val, label in ALLOCATION_ORDER_OPTIONS}
        self.controller.set_setting(
            "allocation_order",
            label_to_val.get(s.ids.alloc_order.text.strip(), ALLOCATION_ORDER_OPTIONS[0][0]),
        )
        self.controller.set_setting("operator", s.ids.operator.text.strip())
        s.ids.settings_msg.text = "计算口径、操作人与核对状态已保存，下次核算生效。"
        self.toast("设置已保存")

    def open_change_passphrase(self) -> None:
        if not self.require_login():
            return
        from .ui_base import FormInput

        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=self.gap_md)
        old_pw = FormInput(hint_text="原口令", password=True)
        new_pw1 = FormInput(hint_text="新口令（至少 6 位）", password=True)
        new_pw2 = FormInput(hint_text="确认新口令", password=True)
        old_pw.next_focus_widget = new_pw1
        new_pw1.next_focus_widget = new_pw2
        msg_lbl = Label(
            text="",
            font_name=self.font_name,
            font_size=self.fs_hint,
            color=self.c_danger,
            size_hint_y=None,
            height=dp(30),
        )
        for widget in (old_pw, new_pw1, new_pw2, msg_lbl):
            box.add_widget(widget)
        btns = BoxLayout(size_hint_y=None, height=self.btn_sm_h, spacing=self.gap_sm)
        ok = PrimaryButton(text="确认修改", height=self.btn_sm_h)
        cancel = GhostButton(text="取消", height=self.btn_sm_h)
        btns.add_widget(ok)
        btns.add_widget(cancel)
        box.add_widget(btns)
        popup = Popup(title="修改存储口令", content=box, size_hint=(0.95, 0.68), title_size=self.fs_title)

        def _submit(*_args) -> None:
            if new_pw1.text != new_pw2.text:
                msg_lbl.text = "两次输入的新口令不一致"
                return
            try:
                self.controller.change_passphrase(old_pw.text, new_pw1.text)
            except Exception as exc:
                msg_lbl.text = str(exc)
                return
            popup.dismiss()
            self.toast("存储口令已修改并完成全库重加密")

        ok.bind(on_release=_submit)
        cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def open_lpr_manager(self) -> None:
        if not self.require_login():
            return
        from .ui_base import FormInput, FormSpinner, MoneyInput  # noqa: F401

        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        sv = ScrollView(do_scroll_x=False)
        grid = GridLayout(cols=1, spacing=self.gap_sm, size_hint_y=None)
        grid.bind(minimum_height=grid.setter("height"))
        sv.add_widget(grid)

        def _reload() -> None:
            grid.clear_widgets()
            entries = list(reversed(self.controller.lpr_entries()))
            if not entries:
                grid.add_widget(InfoRow(text="LPR 表为空，请至少录入一条（如 2026-01-20 / 2.95）。"))
            row_h = max(dp(42), self.btn_sm_h)
            for entry in entries:
                row = BoxLayout(size_hint_y=None, height=row_h, spacing=self.gap_sm)
                five = f" / 5Y:{float(entry.five_year) * 100:.2f}%" if entry.five_year else ""
                lbl = Label(
                    text=f"{entry.effective_date}　1Y:{float(entry.one_year) * 100:.2f}%{five}",
                    font_name=self.font_name,
                    font_size=self.fs_label,
                    color=self.c_text,
                    halign="left",
                    valign="middle",
                )
                lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
                del_btn = DangerButton(text="删除", size_hint_x=None, width=dp(72) if self.elder_mode else dp(58), height=row_h)

                def _ask_del(_b, ent=entry) -> None:
                    d_str = ent.effective_date
                    one_pct = f"{float(ent.one_year) * 100:.4f}".rstrip("0").rstrip(".")
                    five_pct = (
                        f"{float(ent.five_year) * 100:.4f}".rstrip("0").rstrip(".")
                        if ent.five_year is not None
                        else None
                    )

                    def _do_del() -> None:
                        self.controller.delete_lpr_entry(d_str)
                        _reload()

                        def _undo() -> None:
                            if self.controller is None:
                                return
                            d_obj = parse_date(d_str, "生效日")
                            if d_obj is not None:
                                self.controller.upsert_lpr_entry(d_obj, one_pct, five_pct)

                        self.record_undo(f"删除 LPR（{d_str}）", _undo)
                        self.toast(f"已删除 {d_str} 的 LPR 记录（可撤销）")

                    self.confirm("删除 LPR 记录", f"确定删除生效日为 {d_str} 的 LPR 参数吗？", _do_del)

                del_btn.bind(on_release=_ask_del)
                row.add_widget(lbl)
                row.add_widget(del_btn)
                grid.add_widget(row)

        _reload()
        box.add_widget(sv)
        date_row = BoxLayout(size_hint_y=None, height=max(self.input_h, self.btn_sm_h), spacing=self.gap_sm)
        ed_date = FormInput(hint_text="生效日 YYYY-MM-DD")
        pick_d = GhostButton(text="选日期", size_hint_x=None, width=dp(90) if self.elder_mode else dp(72), height=max(self.input_h, self.btn_sm_h))
        pick_d.bind(on_release=lambda *_: self.open_date_picker(ed_date))
        date_row.add_widget(ed_date)
        date_row.add_widget(pick_d)

        add_row = BoxLayout(size_hint_y=None, height=self.input_h, spacing=self.gap_sm)
        ed_1y = MoneyInput(hint_text="1年期%，如 3.0", max_decimals=4)
        ed_5y = MoneyInput(hint_text="5年期%(可空)", max_decimals=4)
        ed_1y.next_focus_widget = ed_5y
        add_row.add_widget(ed_1y)
        add_row.add_widget(ed_5y)
        msg_lbl = Label(text="", font_name=self.font_name, font_size=self.fs_hint, color=self.c_danger, size_hint_y=None, height=dp(28))
        box.add_widget(date_row)
        box.add_widget(add_row)
        box.add_widget(msg_lbl)
        btn_row = BoxLayout(size_hint_y=None, height=self.btn_sm_h, spacing=self.gap_sm)
        b_add = PrimaryButton(text="新增/更新", height=self.btn_sm_h)
        b_close = GhostButton(text="关闭", height=self.btn_sm_h)
        btn_row.add_widget(b_add)
        btn_row.add_widget(b_close)
        box.add_widget(btn_row)

        def _on_add(*_args) -> None:
            try:
                d = parse_date(ed_date.text, "生效日")
                if d is None:
                    raise ValueError("请填写或选择生效日")
                self.controller.upsert_lpr_entry(d, ed_1y.text.strip(), ed_5y.text.strip() or None)
                ed_date.text = ""
                ed_1y.text = ""
                ed_5y.text = ""
                msg_lbl.text = "已保存"
                _reload()
            except Exception as exc:
                msg_lbl.text = str(exc)

        popup = Popup(title="LPR 参数维护（单位：%）", content=box, size_hint=(0.95, 0.92), title_size=self.fs_title)
        b_add.bind(on_release=_on_add)
        b_close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def show_audit(self) -> None:
        if not self.require_login():
            return
        rows = self.controller.audit(120)
        text = "\n".join(
            f"{r['ts']}　{r.get('actor') or '未填操作人'}　{r['action']}　{r['target']}" for r in rows
        ) or "（暂无日志）"
        self._text_popup("操作日志（不含案件敏感信息）", text)

    # ---------- 备注 ----------
    def login_date(self) -> date:
        return date.today()
