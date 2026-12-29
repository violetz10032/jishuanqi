"""六步核算流程的交互逻辑：新建 → 案件 → 执行款 → 核算 → 复核 → 导出。

所有金额计算都调用 MobileController（与桌面端共用同一套引擎），
界面层只负责收集输入、展示结果与提示，不自行计算任何金额。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from kivy.clock import Clock
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView

from . import accessibility
from .actions_pickers import basis_key_from_label, basis_label_from_key
from .tasks import FACT_NO, FACT_OPTIONS, FACT_UNKNOWN, FACT_YES
from .ui_base import (
    AppPopup as Popup,
    ChoicePill,
    DangerButton,
    FormSpinner,
    FormTextArea,
    GhostButton,
    InfoRow,
    PrimaryButton,
    RowButton,
)
from .ui_util import format_money, parse_date, parse_money

STEP_SCREENS = ("task_new", "task_cases", "task_fund", "task_compute", "task_review", "task_export")
FACT_LABELS = {value: label for value, label in FACT_OPTIONS}
FACT_VALUES = {
    **{label: value for value, label in FACT_OPTIONS},
    "没有": FACT_NO,
    "有": FACT_YES,
    "不清楚": FACT_UNKNOWN,
    "不清楚（待核实）": FACT_UNKNOWN,
}


class TaskMixin:
    """六步流程相关方法（由 ExecFundApp 组装）。"""

    # ---------- 步骤导航 ----------
    def _goto_step(self, step: int) -> None:
        if self.sm is None:
            return
        step = min(max(int(step), 1), len(STEP_SCREENS))
        if self.controller is not None and self.controller.task is not None:
            self.controller.save_task(step=step)
        self.sm.current = STEP_SCREENS[step - 1]

    def goto_task_new(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        self._editing_new = True
        draft = self.controller.repo.get_draft("__new_task__") or {}
        self._new_task_draft = {k: str(v) for k, v in draft.items() if isinstance(v, (str, int, float))}
        screen = self.sm.get_screen("task_new")
        screen.ids.name.text = self._new_task_draft.get("name", "")
        screen.ids.debtor.text = self._new_task_draft.get("debtor", "")
        screen.ids.amount.text = self._new_task_draft.get("amount", "")
        screen.ids.cutoff.text = self._new_task_draft.get("cutoff", date.today().isoformat())
        screen.ids.note.text = self._new_task_draft.get("note", "")
        for err_id in ("task_name_err", "task_debtor_err", "task_amount_err", "task_cutoff_err"):
            if err_id in screen.ids:
                screen.ids[err_id].text = ""
        self.sm.current = "task_new"

    def back_to_task_new(self) -> None:
        """从第 2 步返回第 1 步时保留当前正在编辑的任务，不重置为空白新建草稿，避免重复建任务。"""
        if not self.require_login() or self.sm is None:
            return
        if self.controller.task is None:
            self.goto_task_new()
            return
        self._editing_new = False
        self.sync_task_form()
        screen = self.sm.get_screen("task_new")
        for err_id in ("task_name_err", "task_debtor_err", "task_amount_err", "task_cutoff_err"):
            if err_id in screen.ids:
                screen.ids[err_id].text = ""
        screen.ids.status.text = ""
        self.sm.current = "task_new"

    def goto_task_cases(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        self.refresh_task_cases()
        self.sm.current = "task_cases"

    def goto_task_fund(self) -> None:
        if not self.require_login() or self.sm is None or self.controller.task is None:
            self.toast("请先新建核算")
            return
        self.sync_fund_form()
        self.refresh_assets()
        self.sm.current = "task_fund"

    def goto_task_compute(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if self.controller.workflow is not None:
            self.refresh_results()
        self.sm.current = "task_compute"

    def goto_task_review(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if self.controller.workflow is None:
            self.toast("请先完成核算")
            self._goto_step(4)
            return
        self.refresh_review()
        self._goto_step(5)

    def goto_task_export(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if self.controller.workflow is None:
            self.toast("请先完成核算")
            self._goto_step(4)
            return
        self.refresh_export()
        self._goto_step(6)

    def back_to_task_cases(self) -> None:
        self.refresh_task_cases()
        if self.sm is not None:
            self.sm.current = "task_cases"

    # ---------- 第 1 步 / 第 3 步：就地校验与输入即保存 ----------
    def _validate_task_field_inline(self, field: str, text: str) -> None:
        if self.sm is None:
            return
        cur = self.sm.current
        if cur == "task_new" and self.sm.has_screen("task_new"):
            s = self.sm.get_screen("task_new")
            if field == "name" and "task_name_err" in s.ids:
                s.ids.task_name_err.text = ""
            elif field == "debtor" and "task_debtor_err" in s.ids:
                s.ids.task_debtor_err.text = ""
            elif field == "amount" and "task_amount_err" in s.ids:
                ok, err = accessibility.validate_money_field(text, "本次到位执行款", allow_empty=True, allow_zero=True)
                s.ids.task_amount_err.text = "" if ok else err
            elif field == "cutoff" and "task_cutoff_err" in s.ids:
                ok, err = accessibility.validate_date_field(text, "核算截止日期", required=False)
                s.ids.task_cutoff_err.text = "" if ok else err
        if cur == "task_fund" and self.sm.has_screen("task_fund"):
            s = self.sm.get_screen("task_fund")
            err_map = {
                "amount": ("fund_amount_err", "本次普通到账执行款"),
                "execution_fee": ("fund_fee_err", "执行费用"),
                "other_fees": ("fund_other_err", "其他扣除费用"),
                "unknown_fund_amount": ("fund_unknown_err", "来源不明款项"),
            }
            if field in err_map and err_map[field][0] in s.ids:
                err_id, label = err_map[field]
                ok, err = accessibility.validate_money_field(text, label, allow_empty=True, allow_zero=True)
                s.ids[err_id].text = "" if ok else err

    def on_task_field(self, field: str, text: str) -> None:
        """输入即保存并就地提示格式错误：新建阶段存草稿，已有任务直接写入任务记录。"""
        self._validate_task_field_inline(field, text)
        if self.controller is None:
            return
        if getattr(self, "_editing_new", False):
            self._new_task_draft[field] = text
            Clock.unschedule(self._persist_new_task_draft)
            Clock.schedule_once(self._persist_new_task_draft, 0.5)
            return
        if self.controller.task is None:
            return
        allowed = {
            "name",
            "debtor",
            "amount",
            "unknown_fund_amount",
            "execution_fee",
            "other_fees",
            "cutoff",
            "note",
            "fee_case_no",
        }
        if field not in allowed:
            return
        try:
            self.controller.save_task(**{field: text})
        except Exception:
            return
        Clock.unschedule(self._refresh_home_later)
        Clock.schedule_once(self._refresh_home_later, 1.0)

    def _persist_new_task_draft(self, *_args) -> None:
        if self.controller is None:
            return
        try:
            self.controller.repo.save_draft("__new_task__", dict(self._new_task_draft))
        except Exception:
            pass

    def _refresh_home_later(self, *_args) -> None:
        if self.sm is not None and self.sm.current == "home":
            self.refresh_home()

    def sync_task_form(self) -> None:
        if self.sm is None or self.controller is None or self.controller.task is None:
            return
        task = self.controller.task
        screen = self.sm.get_screen("task_new")
        screen.ids.name.text = task.name
        screen.ids.debtor.text = task.debtor
        screen.ids.amount.text = task.amount
        screen.ids.cutoff.text = task.cutoff
        screen.ids.note.text = task.note

    def submit_task_new(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if not self._begin_op("submit_task"):
            return
        try:
            screen = self.sm.get_screen("task_new")
            name = screen.ids.name.text.strip()
            debtor = screen.ids.debtor.text.strip()
            amount_text = screen.ids.amount.text.strip()
            cutoff_text = screen.ids.cutoff.text.strip()
            for err_id in ("task_name_err", "task_debtor_err", "task_amount_err", "task_cutoff_err"):
                if err_id in screen.ids:
                    screen.ids[err_id].text = ""
            try:
                if not name:
                    if "task_name_err" in screen.ids:
                        screen.ids.task_name_err.text = "原因：未填写本次核算名称。修改方法：请输入便于辨认的名称，如「张三执行款分配」。"
                    raise ValueError("请填写本次核算名称")
                if not debtor:
                    if "task_debtor_err" in screen.ids:
                        screen.ids.task_debtor_err.text = "原因：未填写被执行人。修改方法：输入姓名或单位全称，或点右侧「选已有」。"
                    raise ValueError("请填写被执行人")
                ok_amt, err_amt = accessibility.validate_money_field(amount_text or "0", "到位执行款", allow_empty=True, allow_zero=True)
                if not ok_amt:
                    if "task_amount_err" in screen.ids:
                        screen.ids.task_amount_err.text = err_amt
                    raise ValueError(err_amt)
                ok_cut, err_cut = accessibility.validate_date_field(cutoff_text, "核算截止日期", required=False)
                if not ok_cut:
                    if "task_cutoff_err" in screen.ids:
                        screen.ids.task_cutoff_err.text = err_cut
                    raise ValueError(err_cut)
                amount = parse_money(amount_text or "0", "到位执行款")
                if amount < 0:
                    raise ValueError("到位执行款不能为负数")
                cutoff = parse_date(cutoff_text, "核算截止日") or date.today()
            except ValueError as exc:
                self.toast(str(exc))
                screen.ids.status.text = str(exc)
                return
            if not getattr(self, "_editing_new", True) and self.controller.task is not None:
                self.controller.save_task(
                    name=name,
                    debtor=debtor,
                    amount=str(amount),
                    cutoff=cutoff.isoformat(),
                    note=screen.ids.note.text,
                    step=2,
                )
                msg = "已更新核算任务信息，继续编辑案件"
            else:
                self.controller.new_task(
                    name=name, debtor=debtor, cutoff=cutoff, amount=str(amount), note=screen.ids.note.text
                )
                self.controller.save_task(step=2, amount=str(amount), cutoff=cutoff.isoformat())
                self.controller.repo.clear_draft("__new_task__")
                self._editing_new = False
                self._new_task_draft = {}
                msg = "已创建核算任务，接着添加案件"
            self.refresh_task_cases()
            self.sm.current = "task_cases"
            self.toast(msg)
        finally:
            self._end_op("submit_task")

    # ---------- 第 2 步：案件与债权 ----------
    def refresh_task_cases(self) -> None:
        if self.sm is None or self.controller is None:
            return
        screen = self.sm.get_screen("task_cases")
        task = self.controller.task
        cases = self.controller.task_cases()
        assets = self.controller.task_assets() if task is not None else []
        total_claims = sum(len(c.claims) for c in cases)
        screen.ids.case_summary.text = (
            f"任务：{task.display_name if task else '—'}　被执行人 {task.debtor if task else '—'}\n"
            f"已纳入 {len(cases)} 个案件、{total_claims} 条债权、{len(assets)} 项执行标的物"
        )
        grid = screen.ids.case_list
        grid.clear_widgets()
        if not cases:
            grid.add_widget(
                InfoRow(
                    text="还没有纳入案件。用「从候选案件勾选」检索同一被执行人的已有案件并逐一勾选，"
                    "或「手动添加」「批量粘贴」「从历史复制」；系统不会自动把同名案件全部纳入。"
                )
            )
            return
        row_h = max(dp(42), self.btn_sm_h)
        rm_w = dp(104) if self.elder_mode else dp(88)
        for case in cases:
            card = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
            card.bind(minimum_height=card.setter("height"))
            head = RowButton(text=f"{case.case_no}\n{case.debtor or '（未填被执行人）'} · {len(case.claims)} 条债权")
            head.bind(on_release=lambda _b, cid=case.id: self.open_case(cid))
            card.add_widget(head)
            for index, claim in enumerate(case.claims):
                text = f"　{claim.creditor}　本金 {format_money(claim.principal)}"
                if claim.interest_start:
                    text += f"　起算 {claim.interest_start.isoformat()}"
                row = GhostButton(text=text + "　▶", height=row_h)
                row.bind(on_release=lambda _b, cid=case.id, i=index: self.edit_claim_of(cid, i))
                card.add_widget(row)
            ops = BoxLayout(size_hint_y=None, height=row_h, spacing=self.gap_sm)
            add_claim = GhostButton(text="＋ 加一条债权", height=row_h)
            add_claim.bind(on_release=lambda _b, cid=case.id: self.add_claim_to(cid))
            remove = DangerButton(text="移出本次", height=row_h, size_hint_x=None, width=rm_w)
            remove.bind(on_release=lambda _b, cid=case.id: self.remove_case_from_task(cid))
            ops.add_widget(add_claim)
            ops.add_widget(remove)
            card.add_widget(ops)
            grid.add_widget(card)

    def manual_add_case(self) -> None:
        if not self.require_login():
            return
        if self.controller.task is None:
            self.toast("请先新建核算")
            return
        case = self.controller.new_case("新案件", self.controller.task.debtor)
        self.controller.attach_cases([case.id])
        self.open_case(case.id)
        self.toast("已新建案件，请填写案号与债权")

    def remove_case_from_task(self, case_id: str) -> None:
        case = self.controller.case(case_id)
        if case is None:
            return
        case_no = case.case_no

        def _do() -> None:
            self.controller.detach_case(case_id)

            def _undo() -> None:
                if self.controller is None:
                    return
                self.controller.attach_cases([case_id])
                self.refresh_task_cases()

            self.record_undo(f"移出案件「{case_no}」", _undo)
            self.refresh_task_cases()
            self.toast("已移出本次核算（可点上方「撤销」立即恢复）")

        self.confirm("移出本次核算", f"把「{case_no}」移出本次核算？\n案件本身不会被删除，移出后支持撤销。", _do)

    def submit_task_cases(self) -> None:
        if not self.require_login():
            return
        cases = self.controller.task_cases()
        if not cases:
            self.toast("请至少添加一个案件")
            return
        if not any(c.claims for c in cases):
            self.toast("案件还没有债权，请点「＋ 加一条债权」")
            return
        self.controller.save_task(step=3)
        self.goto_task_fund()

    # ---------- 批量粘贴导入 ----------
    def open_batch_import(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if self.controller.task is None:
            self.toast("请先新建核算")
            return
        from .importer import SAMPLE_TEXT, parse_rows

        btn_h = max(dp(44), self.btn_sm_h)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        hint = Label(
            text="每行一条债权：案号,被执行人,债权人,本金,起算日,年利率[,止算日]\n"
            "空列要保留逗号；表头行会自动跳过；年利率可写 6 或 LPR1.5。",
            font_name=self.font_name,
            font_size=self.fs_hint,
            color=self.c_muted,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        hint.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
        hint.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(36), ts[1] + dp(6))))
        area = FormTextArea(hint_text=SAMPLE_TEXT, size_hint_y=None, height=dp(130) if self.elder_mode else dp(120))
        preview = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(3))
        preview.bind(minimum_height=preview.setter("height"))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(preview)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        b_check = GhostButton(text="解析预览", height=btn_h)
        b_ok = PrimaryButton(text="确认导入", height=btn_h)
        b_close = GhostButton(text="关闭", height=btn_h)
        for b in (b_check, b_ok, b_close):
            btns.add_widget(b)
        box.add_widget(hint)
        box.add_widget(area)
        box.add_widget(scroll)
        box.add_widget(btns)
        popup = Popup(title="批量粘贴导入", content=box, size_hint=(0.95, 0.92), title_size=self.fs_title)
        state: dict[str, object] = {"rows": []}

        def _render(*_args) -> None:
            result = parse_rows(area.text)
            state["rows"] = result.rows
            preview.clear_widgets()
            head = Label(
                text=f"可导入 {len(result.ok_rows)} 行，有问题 {len(result.bad_rows)} 行"
                if result.rows
                else "没有可解析的内容：请每行填一条债权。",
                font_name=self.font_name,
                font_size=self.fs_label,
                color=self.c_danger if result.bad_rows else self.c_text,
                size_hint_y=None,
                halign="left",
                valign="middle",
            )
            head.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
            head.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(22), ts[1] + dp(4))))
            preview.add_widget(head)
            for row in result.rows[:40]:
                lbl = Label(
                    text=("✔ " if row.ok else "✘ ") + row.summary(),
                    font_name=self.font_name,
                    font_size=self.fs_hint,
                    color=self.c_text if row.ok else self.c_danger,
                    size_hint_y=None,
                    halign="left",
                    valign="top",
                )
                lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
                lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(18), ts[1] + dp(4))))
                preview.add_widget(lbl)
            if len(result.rows) > 40:
                preview.add_widget(InfoRow(text=f"还有 {len(result.rows) - 40} 行未显示"))

        def _apply(*_args) -> None:
            if not self._begin_op("batch_import"):
                return
            try:
                rows = state["rows"] or parse_rows(area.text).rows
                ok_rows = [r for r in rows if r.ok]
                if not ok_rows:
                    _render()
                    return
                try:
                    new_cases, new_claims = self.controller.import_rows_atomic(ok_rows)
                except Exception as exc:
                    self.toast(f"导入失败已回滚：{exc}")
                    popup.dismiss()
                    self.refresh_task_cases()
                    return
                popup.dismiss()
                self.refresh_task_cases()
                self.toast(f"导入完成：新增 {new_cases} 个案件、{new_claims} 条债权")
            finally:
                self._end_op("batch_import")

        b_check.bind(on_release=_render)
        b_ok.bind(on_release=_apply)
        b_close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def open_copy_from_history(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if self.controller.task is None:
            self.toast("请先新建核算")
            return
        current_id = self.controller.task.id
        tasks = [t for t in self.controller.tasks() if t.id != current_id]
        if not tasks:
            self.toast("还没有其他历史任务可复制")
            return
        btn_h = max(dp(44), self.btn_sm_h)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        scroll = ScrollView(do_scroll_x=False)
        grid = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        grid.bind(minimum_height=grid.setter("height"))
        scroll.add_widget(grid)
        box.add_widget(scroll)
        close = GhostButton(text="关闭", height=btn_h)
        box.add_widget(close)
        popup = Popup(title="从历史任务复制", content=box, size_hint=(0.95, 0.88), title_size=self.fs_title)
        for task in tasks[:30]:
            btn = RowButton(
                text=f"{task.display_name}　{task.status_label}\n"
                f"被执行人 {task.debtor or '未填'} · 截止 {task.cutoff}"
            )

            def _pick(_b, tid=task.id) -> None:
                popup.dismiss()
                self.choose_copy_options(tid)

            btn.bind(on_release=_pick)
            grid.add_widget(btn)
        close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    # ---------- 第 3 步：执行款 ----------
    def _sync_priority_toggle(self) -> None:
        """同步「优先债权先行受偿」开关：资产/标的物模式下依法不可关闭，禁用并说明原因。"""
        if self.sm is None or self.controller is None or self.controller.task is None:
            return
        if not self.sm.has_screen("task_fund"):
            return
        screen = self.sm.get_screen("task_fund")
        in_asset_mode = self.controller.is_asset_mode()
        if in_asset_mode:
            screen.ids.priority_first.active = True
            screen.ids.priority_first.disabled = True
            screen.ids.priority_first_hint.text = (
                "当前为标的物/多主体分配模式：依法须就对应标的物优先清偿有效优先权，该选项已锁定开启，不可关闭。"
            )
        else:
            screen.ids.priority_first.disabled = False
            screen.ids.priority_first.active = self.controller.task.priority_first
            screen.ids.priority_first_hint.text = (
                "单池分配模式下可按法律依据控制是否优先清偿；若存在优先债权却关闭，复核将报错阻断。"
            )

    def _sync_fund_input_mode(self) -> None:
        """同步普通到账快捷框与逐笔资金来源的互斥状态，防止重复计入。"""
        if self.sm is None or self.controller is None or self.controller.task is None:
            return
        if not self.sm.has_screen("task_fund"):
            return
        screen = self.sm.get_screen("task_fund")
        if self.controller.common_fund_mode() == "itemized":
            itemized = self.controller.itemized_common_total()
            screen.ids.fund_amount.text = "0"
            screen.ids.fund_amount.disabled = True
            screen.ids.fund_amount_hint.text = (
                f"已启用逐笔普通资金来源明细（合计 {format_money(itemized)} 元），"
                "此处快捷输入框已自动清零并停用，不会重复计算；如需改回单笔输入，请先删除普通类逐笔明细。"
            )
        else:
            screen.ids.fund_amount.disabled = False
            screen.ids.fund_amount_hint.text = (
                "填除标的物处置款以外的普通到账/扣划款（可填 0）；与下方逐笔普通资金来源互斥、不会叠加，且须人工核实后方可正式导出。"
            )

    def set_fund_special_state(self, state: str) -> None:
        """第 3 步渐进式特殊资金/复杂情形三态（没有 / 有 / 不清楚）。"""
        if self.sm is None or not self.sm.has_screen("task_fund"):
            return
        screen = self.sm.get_screen("task_fund")
        st = state if state in ("no", "yes", "unknown") else "unknown"
        self._fund_special_state = st
        screen.ids.fund_sp_no.active = st == "no"
        screen.ids.fund_sp_yes.active = st == "yes"
        screen.ids.fund_sp_unknown.active = st == "unknown"
        screen.special_open = st == "yes"
        if st == "no":
            screen.ids.fund_special_hint.text = (
                "已选「没有」：仅录入普通到账执行款即可（如后续发现标的物处置款或多被执行人，随时可切回「有」）。"
            )
        elif st == "yes":
            screen.ids.fund_special_hint.text = (
                "已展开特殊资金与复杂情形区：请逐项录入标的物、来源不明款、多被执行人责任关系或逐笔资金来源。"
            )
        else:
            screen.ids.fund_special_hint.text = (
                "不确定时系统不会自动当作“没有”；请核实是否存在房产/车辆处置款、来源不明款或多被执行人后再正式定案。"
            )

    def _sync_fund_special_state(self) -> None:
        if self.controller is None or self.controller.task is None:
            return
        task = self.controller.task
        try:
            unknown_amt = parse_money(task.unknown_fund_amount or "0", "来源不明款项")
        except ValueError:
            unknown_amt = Decimal("0")
        has_special = bool(
            self.controller.task_assets()
            or self.controller.liabilities()
            or self.controller.task_fund_sources()
            or unknown_amt > Decimal("0")
        )
        if has_special:
            self.set_fund_special_state("yes")
        else:
            self.set_fund_special_state(getattr(self, "_fund_special_state", "unknown"))

    def set_fund_participation_status(self, status: str) -> None:
        """第 3 步自然人/其他组织多笔普通债权的参与分配条件三态判断（yes / no / unknown）。"""
        self._fund_part_status = status if status in ("yes", "no", "unknown") else "unknown"
        assess = self._sync_fund_mode_guide()
        if assess.get("auto_determined") and assess.get("recommended_mode") and self.controller and self.controller.task:
            self.controller.save_task(mode=assess["recommended_mode"])
            self.toast(f"已按识别规则同步：{assess.get('rule_ref', '')}")
        else:
            self.toast("适用条件待核实，系统不自动下法律结论")

    def _sync_fund_mode_guide(self) -> dict:
        if self.sm is None or self.controller is None or not self.sm.has_screen("task_fund"):
            return {}
        screen = self.sm.get_screen("task_fund")
        prereqs = self._current_rule_prereqs("full")
        part_status = prereqs["participation_status"]
        assess = self.controller.assess_distribution_options(
            cases=self.controller.task_cases(),
            **prereqs,
        )
        screen.ids.fund_mode_guide.text = assess["summary"]
        screen.part_open = bool(assess.get("needs_participation_check"))
        screen.ids.fund_part_yes.active = part_status == "yes"
        screen.ids.fund_part_no.active = part_status == "no"
        screen.ids.fund_part_unknown.active = part_status == "unknown"

        mode_map = {"proportional": "按债权比例分配", "sequential": "按执行措施先后顺序受偿"}
        allowed_labels = tuple(mode_map[m] for m in assess["allowed_modes"] if m in mode_map)
        if assess.get("auto_determined") and assess.get("recommended_mode") in mode_map:
            rec_label = mode_map[assess["recommended_mode"]]
            screen.ids.fund_mode.values = allowed_labels or (rec_label,)
            screen.ids.fund_mode.text = rec_label
            screen.ids.fund_mode.disabled = len(screen.ids.fund_mode.values) <= 1
        else:
            # 复杂标的物/多主体模式或条件待核实：禁止随意切换法定顺序，提示按复核/规则核实
            screen.ids.fund_mode.values = allowed_labels or ("按债权比例分配", "按执行措施先后顺序受偿")
            if assess.get("debtor_types") == ["legal_person"] and not allowed_labels:
                screen.ids.fund_mode.text = "按执行措施先后顺序受偿"
            screen.ids.fund_mode.disabled = not bool(allowed_labels)

        parts = []
        if assess.get("rule_ref"):
            parts.append(f"参考规则：{assess['rule_ref']}")
        if assess.get("verify_hint"):
            parts.append(assess["verify_hint"])
        elif assess.get("lock_reason"):
            parts.append(assess["lock_reason"])
        screen.ids.fund_mode_hint.text = "；".join(parts) or "法定清偿顺序须依据主体类型、参与分配条件与相关权利核实。"
        return assess

    def sync_fund_form(self) -> None:
        if self.sm is None or self.controller is None or self.controller.task is None:
            return
        task = self.controller.task
        screen = self.sm.get_screen("task_fund")
        screen.ids.fund_amount.text = "0" if self.controller.common_fund_mode() == "itemized" else task.amount
        screen.ids.fund_unknown.text = task.unknown_fund_amount or "0"
        screen.ids.fund_fee.text = task.execution_fee
        screen.ids.fund_other.text = task.other_fees
        screen.ids.fund_mode.text = "按执行措施先后顺序受偿" if task.mode == "sequential" else "按债权比例分配"
        screen.ids.fund_basis.text = basis_label_from_key(task.basis)
        screen.ids.fee_offsets.active = task.fee_offsets
        screen.ids.fee_case_no.text = task.fee_case_no
        screen.ids.fund_msg.text = ""
        self._sync_fund_input_mode()
        self._sync_priority_toggle()
        self._sync_fund_special_state()
        self._sync_fund_mode_guide()

    def on_mode_change(self, label: str) -> None:
        if self.controller is None or self.controller.task is None:
            return
        mode = "sequential" if "顺序" in (label or "") else "proportional"
        if self.controller.task.mode == mode:
            return
        self.controller.save_task(mode=mode)

    def _fund_values(self) -> dict:
        screen = self.sm.get_screen("task_fund")
        if self.controller.common_fund_mode() == "itemized" and screen.ids.fund_amount.disabled:
            amount = Decimal("0")
        else:
            amount = parse_money(screen.ids.fund_amount.text or "0", "普通到账执行款")
        if amount < 0:
            raise ValueError("普通到账执行款不能为负数")
        unknown_raw = screen.ids.fund_unknown.text.strip()
        unknown = parse_money(unknown_raw, "来源不明款项") if unknown_raw else Decimal("0")
        conflict = self.controller.common_fund_conflict(amount, unknown)
        if conflict:
            raise ValueError(conflict)
        fee = parse_money(screen.ids.fund_fee.text or "0", "执行费用")
        other = parse_money(screen.ids.fund_other.text or "0", "其他扣除费用")
        confirmed_available = self.controller.confirmed_available_funds(amount)
        if confirmed_available <= 0:
            raise ValueError(
                "本次实际可分配资金总额必须大于 0（普通到账款、明确来源资金或标的物净处置款合计需大于 0；来源不明款项不计入可分配资金）"
            )
        if fee + other > confirmed_available:
            raise ValueError(
                f"执行费用与其他扣除合计（{fee + other} 元）不能超过本次已确认资金来源净额（{confirmed_available} 元）"
            )
        priority_first = True if self.controller.is_asset_mode() else screen.ids.priority_first.active
        return {
            "amount": amount,
            "unknown_fund_amount": unknown,
            "execution_fee": fee,
            "court_costs": other,
            "mode": "sequential" if "顺序" in screen.ids.fund_mode.text else "proportional",
            "basis": basis_key_from_label(screen.ids.fund_basis.text),
            "priority_first": priority_first,
            "fee_offsets": screen.ids.fee_offsets.active,
            "fee_case_no": screen.ids.fee_case_no.text.strip(),
        }

    # ---------- 第 4 步：计算前金额汇总确认与自动核算 ----------
    def confirm_and_run_compute(self):
        """点击「核对金额并核算」时集中汇总关键资金与扣除金额，请用户确认后再执行核算。"""
        if not self.require_login() or self.sm is None:
            return None
        if self.controller.task is None:
            self.toast("请先新建核算")
            return None
        try:
            values = self._fund_values()
        except ValueError as exc:
            self.sm.get_screen("task_fund").ids.fund_msg.text = str(exc)
            self.toast(str(exc))
            return None
        self.sm.get_screen("task_fund").ids.fund_msg.text = ""
        cases = self.controller.task_cases()
        claim_cnt = sum(len(c.claims) for c in cases)
        assets = self.controller.task_assets()
        asset_net = sum((a.net_proceeds for a in assets), Decimal("0"))
        itemized_common = self.controller.itemized_common_total()
        confirmed_total = self.controller.confirmed_available_funds(values["amount"])
        fee = values["execution_fee"]
        other = values["court_costs"]
        distributable_est = confirmed_total - fee - other
        lines = [
            "请核对本次核算的关键金额汇总：",
            "",
            f"· 参与案件：{len(cases)} 个案件，共 {claim_cnt} 笔债权",
        ]
        if self.controller.common_fund_mode() == "itemized":
            lines.append(f"· 普通类逐笔资金来源合计：{format_money(itemized_common)} 元")
        else:
            lines.append(f"· 普通到账执行款：{format_money(values['amount'])} 元")
        if assets:
            lines.append(f"· 执行标的物处置净额（{len(assets)} 项）：{format_money(asset_net)} 元")
        if values["unknown_fund_amount"] > Decimal("0"):
            lines.append(f"· 来源不明款项（不计入分配）：{format_money(values['unknown_fund_amount'])} 元")
        lines.extend(
            [
                f"· 已确认资金来源净额合计：{format_money(confirmed_total)} 元",
                f"· 执行费用扣除：{format_money(fee)} 元",
                f"· 其他扣除费用：{format_money(other)} 元",
                f"· 预计可供分配总额：{format_money(distributable_est)} 元",
                f"· 核算截止日期：{self.controller.task.cutoff or date.today().isoformat()}",
                "",
                "提醒：确认后将调用统一核算引擎；正式导出前仍须完成资金核实、法律事实确认与人工复核。",
            ]
        )
        pinned = dict(values)
        self._dismiss_open_popups()
        return self.confirm(
            "计算前金额汇总确认",
            "\n".join(lines),
            lambda v=pinned: self.run_compute(confirmed_values=v),
            confirm_text="确认金额并核算",
            cancel_text="返回修改",
            primary=True,
        )

    def run_compute(self, confirmed_values: dict | None = None) -> None:
        if not self.require_login() or self.sm is None:
            return
        if self.controller.task is None:
            self.toast("请先新建核算")
            return
        if not self._begin_op("compute"):
            return
        try:
            values = dict(confirmed_values) if confirmed_values is not None else self._fund_values()
        except ValueError as exc:
            self._end_op("compute")
            self.sm.get_screen("task_fund").ids.fund_msg.text = str(exc)
            return
        self._compute_seq += 1
        seq = self._compute_seq
        self._fund_cache = values
        self.controller.save_task(
            amount=str(values["amount"]),
            unknown_fund_amount=str(values["unknown_fund_amount"]),
            execution_fee=str(values["execution_fee"]),
            other_fees=str(values["court_costs"]),
            mode=values["mode"],
            basis=values["basis"],
            priority_first=values["priority_first"],
            fee_offsets=values["fee_offsets"],
            fee_case_no=values["fee_case_no"],
            step=4,
        )
        self.sm.current = "task_compute"
        screen = self.sm.get_screen("task_compute")
        screen.ids.result_list.clear_widgets()
        screen.ids.progress.text = "正在读取案件与债权信息…"
        screen.ids.total_text.text = "正在核算…"
        Clock.schedule_once(lambda _dt, s=seq: self._compute_progress(1, s), 0.12)

    def _compute_progress(self, stage: int, seq: int | None = None) -> None:
        if self.sm is None or self.controller is None or self.controller.task is None:
            self._end_op("compute")
            return
        if seq is not None and seq != self._compute_seq:
            return
        screen = self.sm.get_screen("task_compute")
        texts = {
            1: "正在计算一般债务利息与利率分段…",
            2: "正在计算加倍部分债务利息与清偿抵充…",
            3: "正在按规则分配并复核金额平衡…",
        }
        if stage in texts:
            screen.ids.progress.text = texts[stage]
            Clock.schedule_once(lambda _dt, st=stage + 1, s=seq: self._compute_progress(st, s), 0.12)
            return
        self._do_compute(seq)

    def _do_compute(self, seq: int | None = None) -> None:
        if seq is not None and seq != self._compute_seq:
            return
        if self.sm is None or self.controller is None or self.controller.task is None:
            self._end_op("compute")
            return
        try:
            screen = self.sm.get_screen("task_compute")
            try:
                cutoff = parse_date(self.controller.task.cutoff, "核算截止日") or date.today()
            except ValueError as exc:
                screen.ids.progress.text = str(exc)
                return
            wf = self.controller.compute(cutoff)
            if wf is None:
                screen.ids.progress.text = self.controller.last_error
                screen.ids.total_text.text = "核算失败"
                return
            values = getattr(self, "_fund_cache", None) or self._fund_values()
            dist = self.controller.distribute(
                values["amount"],
                values["execution_fee"],
                mode=values["mode"],
                priority_first=values["priority_first"],
                court_costs=values["court_costs"],
                basis=values["basis"],
                fee_case_no=values["fee_case_no"],
                fee_offsets_claim=values["fee_offsets"],
            )
            if dist is None:
                screen.ids.progress.text = f"分配未完成：{self.controller.last_error}"
            self.refresh_results()
            self.controller.save_task(step=4)
            self.toast("核算完成，请核对金额后进入复核")
        finally:
            self._end_op("compute")

    def refresh_results(self) -> None:
        if self.sm is None or self.controller is None:
            return
        screen = self.sm.get_screen("task_compute")
        wf = self.controller.workflow
        grid = screen.ids.result_list
        grid.clear_widgets()
        if wf is None:
            screen.ids.total_text.text = "尚未核算"
            screen.ids.progress.text = "点上一步「开始核算」，系统自动算出可分配总额、各案件分配额、清偿比例与剩余余额。"
            screen.ids.compute_risk_banner.text = ""
            return
        dist = wf.distribution
        rows = self.controller.result_rows()
        d_rows = self.controller.distribution_rows()
        total_outstanding = wf.snapshot.get("total_outstanding", "0")
        if dist is None:
            screen.ids.total_text.text = f"剩余债权合计 {format_money(total_outstanding)} 元"
            screen.ids.progress.text = f"共 {len(rows)} 条债权，尚未生成分配结果。"
        else:
            closed = self._is_distribution_closed(dist)
            # 1) 首行突出显示本次可分配总额
            screen.ids.total_text.text = (
                f"本次可分配 {format_money(dist.distributable)} 元\n"
                f"已分配 {format_money(dist.allocated_total)} 元 · 未分配 {format_money(dist.unallocated)} 元"
            )
            # 2) 通俗汇总：分配依据、整体清偿比例、分配前债权总额、资金闭合
            screen.ids.progress.text = (
                f"分配依据：{self._plain_distribution_basis()}\n"
                f"整体清偿比例：{dist.settle_ratio_percent or '—'} · 共 {len(rows)} 笔债权（分配前剩余合计 {format_money(total_outstanding)} 元）"
                f" · 资金闭合{'通过' if closed else '异常'}"
            )
        # 3) 仅在存在未核实事实/资金、特殊优先权、未确定规则或计算异常时突出显示风险提示
        risk_level, risk_text = self._build_result_risk_summary()
        screen.ids.compute_risk_banner.level = risk_level or "warn"
        screen.ids.compute_risk_banner.text = risk_text

        # 4) 默认各案件结果卡片清晰直观，不堆砌过多专业细节；点选任意条或下方按钮看详细计算过程
        for idx, row in enumerate(rows):
            prio_tag = f" [{row.priority}]" if row.priority and "普通" not in row.priority else ""
            if dist is not None and idx < len(d_rows):
                d = d_rows[idx]
                try:
                    out_val = Decimal(str(row.outstanding).replace(",", ""))
                    alloc_val = Decimal(str(d.total).replace(",", ""))
                    pct = f"{(alloc_val * Decimal('100') / out_val):.2f}%" if out_val > 0 else "—"
                except Exception:
                    pct = "—"
                text = (
                    f"{row.case_no} / {row.creditor}{prio_tag}\n"
                    f"本次分配：{d.total} 元（本笔清偿 {pct}）\n"
                    f"分配前余额 {row.outstanding} 元 → 分配后剩余 {d.remaining_after} 元"
                )
            else:
                text = (
                    f"{row.case_no} / {row.creditor}{prio_tag}\n"
                    f"当前剩余债权：{row.outstanding} 元（本金 {row.principal}）"
                )
            btn = RowButton(text=text + "\n点一下查看详细计算过程 →")
            btn.bind(on_release=lambda _b, i=idx: self.show_claim_detail(i))
            grid.add_widget(btn)

    def show_claim_detail(self, index: int) -> None:
        detail = self.controller.claim_detail_text(index)
        if detail:
            self._text_popup("逐段计息与清偿明细", detail)

    # ---------- 第 5 步：人工复核 ----------
    def _review_group(self, key: str) -> dict:
        groups = {g["key"]: g for g in self.controller.review_sections()}
        return groups.get(key, {"items": []})

    def refresh_review(self) -> None:
        if self.sm is None or self.controller is None:
            return
        screen = self.sm.get_screen("task_review")
        wf = self.controller.workflow
        if wf is None:
            return
        review = wf.review
        screen.ids.review_summary.text = (
            f"复核结果：{review.summary()}\n"
            + ("可以生成正式文书。" if review.formal_ready else "尚未满足正式文书条件，只能生成草稿／待复核材料。")
        )
        facts_grid = screen.ids.fact_list
        facts_grid.clear_widgets()
        pill_h = max(dp(42), self.pill_h)
        for item in self.controller.facts_rows():
            row = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
            row.bind(minimum_height=row.setter("height"))
            label = Label(
                text=item["label"],
                font_name=self.font_name,
                font_size=self.fs_label,
                bold=True,
                color=self.c_text,
                size_hint_y=None,
                height=dp(24),
                halign="left",
                valign="middle",
            )
            label.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(4), dp(100)), None)))
            label.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(22), ts[1] + dp(4))))
            why = Label(
                text=f"为什么：{item['why']}\n怎么办：{item['how']}",
                font_name=self.font_name,
                font_size=self.fs_hint,
                color=self.c_muted,
                size_hint_y=None,
                halign="left",
                valign="top",
            )
            why.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(4), dp(100)), None)))
            why.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(18), ts[1] + dp(4))))
            # 三态直选按钮：「没有 / 有 / 不清楚（待核实）」，默认不清楚绝不自动当作没有
            pills = BoxLayout(size_hint_y=None, height=pill_h, spacing=self.gap_sm)
            for val, caption in ((FACT_NO, "没有"), (FACT_YES, "有"), (FACT_UNKNOWN, "不清楚（待核实）")):
                pill = ChoicePill(text=caption, active=(item["value"] == val), height=pill_h)
                pill.bind(on_release=lambda _b, field=item["field"], lbl=caption: self.on_fact_change(field, lbl))
                pills.add_widget(pill)
            row.add_widget(label)
            row.add_widget(why)
            row.add_widget(pills)
            facts_grid.add_widget(row)

        for key, list_id, head_id in (
            ("must", "must_list", "must_head"),
            ("facts", "facts_list", "facts_head"),
            ("money", "money_list", "money_head"),
            ("warn", "warn_list", "warn_head"),
            ("passed", "passed_list", "passed_head"),
        ):
            group = self._review_group(key)
            screen.ids[head_id].text = f"{group.get('title', '')}（{len(group.get('items', []))}）"
            grid = screen.ids[list_id]
            grid.clear_widgets()
            items = group.get("items", [])
            if not items:
                grid.add_widget(InfoRow(text="没有需要处理的事项。" if key != "passed" else "暂无已通过的检查项。"))
                continue
            for item in items:
                subject = f"涉及：{item['subject']}\n" if item.get("subject") else ""
                grid.add_widget(
                    InfoRow(
                        text=f"[{item['level_label']}] {item['title']}\n"
                        f"{subject}哪里有问题：{item['why']}\n应该做什么：{item['how']}"
                    )
                )
        # ---- 适用规则逐项确认（未确认阻断正式导出，确认带确认人/时间/事项留痕）----
        rule_grid = screen.ids.rule_list
        rule_grid.clear_widgets()
        rule_tasks = self.controller.rule_tasks()
        pending_total = sum(int(t.get("pending") or 0) for t in rule_tasks if t.get("status") == "applicable")
        undetermined = [t for t in rule_tasks if t.get("status") == "undetermined"]
        if not rule_tasks:
            screen.ids.rule_head.text = "适用规则逐项确认（已全部确认）"
            rule_grid.add_widget(InfoRow(text="当前适用规则的必要事项已全部确认，或无适用规则。"))
        else:
            screen.ids.rule_head.text = (
                f"适用规则逐项确认（待确认 {pending_total} 项"
                + (f"，无法判断 {len(undetermined)} 条" if undetermined else "")
                + "；未确认阻断正式文书）"
            )
            for task in rule_tasks:
                if task.get("status") == "undetermined":
                    rule_grid.add_widget(
                        InfoRow(
                            text=f"【无法判断】{task['rule_id']} {task['title']}\n"
                            f"依据：{task.get('basis', '')}\n{task.get('note', '')}"
                        )
                    )
                    continue
                rule_grid.add_widget(
                    InfoRow(text=f"{task['rule_id']} {task['title']}（待确认 {task['pending']} 项）\n依据：{task.get('basis', '')}")
                )
                for item in task["items"]:
                    mark = "☑" if item["confirmed"] else "☐"
                    btn = RowButton(text=f"{mark} {item['item']}")
                    if item["confirmed"]:
                        btn.bind(on_release=lambda _b, rid=task["rule_id"], it=item["item"]: self.toggle_rule_item(rid, it, False))
                    else:
                        btn.bind(on_release=lambda _b, rid=task["rule_id"], it=item["item"]: self.toggle_rule_item(rid, it, True))
                    rule_grid.add_widget(btn)
        if not screen.ids.rule_actor.text:
            screen.ids.rule_actor.text = self.controller.repo.get_setting("operator", "")
        if not screen.ids.review_actor.text:
            screen.ids.review_actor.text = self.controller.repo.get_setting("operator", "")
        self._refresh_fund_verify_card()

    def _refresh_fund_verify_card(self) -> None:
        if self.sm is None or self.controller is None or not self.sm.has_screen("task_review"):
            return
        screen = self.sm.get_screen("task_review")
        st = self.controller.common_fund_status()
        if st["mode"] == "itemized":
            screen.ids.fund_verify_status.text = (
                f"已采用逐笔资金来源明细（共 {st['itemized_count']} 笔，待核实 {st['itemized_unverified']} 笔）。"
                "请点下方按钮打开资金来源明细逐笔核实。"
            )
            screen.ids.fund_verify_btn.text = "打开资金来源明细逐笔核实"
            screen.ids.fund_verify_btn.disabled = False
        elif st["amount"] <= Decimal("0"):
            screen.ids.fund_verify_status.text = "本次普通到账金额为 0（资金来源于标的物处置款，请在标的物台账核对）。"
            screen.ids.fund_verify_btn.text = "无需核实单笔普通到账"
            screen.ids.fund_verify_btn.disabled = True
        elif st["verified"]:
            ver = st["verification"]
            screen.ids.fund_verify_status.text = (
                f"已核实：普通到账 {format_money(st['amount'])} 元 · 归属被执行人 {st['debtor'] or '未填'}\n"
                f"来源：{st['source_name'] or '普通到账执行款'} · 核对人 {ver.get('actor', '')}（{ver.get('at', '')}）"
            )
            screen.ids.fund_verify_btn.text = "已核实（可更新来源说明）"
            screen.ids.fund_verify_btn.disabled = False
        else:
            screen.ids.fund_verify_status.text = (
                f"待核实（阻断正式文书）：普通到账 {format_money(st['amount'])} 元 · 归属被执行人 {st['debtor'] or '未填'}\n"
                "单一被执行人不代表资金已核实，请核对银行回单/案款专户流水后点击下方按钮确认。"
            )
            screen.ids.fund_verify_btn.text = "确认普通到账资金已核实"
            screen.ids.fund_verify_btn.disabled = False

    def verify_common_fund_now(self) -> None:
        """在复核页直接人工核实普通到账资金（若为逐笔明细模式则打开逐笔明细弹窗）。"""
        if not self.require_login() or self.sm is None:
            return
        st = self.controller.common_fund_status()
        if st["mode"] == "itemized":
            self.open_fund_source_form()
            return
        screen = self.sm.get_screen("task_review")
        actor = (
            screen.ids.review_actor.text.strip()
            or screen.ids.rule_actor.text.strip()
            or self.controller.repo.get_setting("operator", "")
        )
        if not actor:
            screen.ids.review_msg.text = "请先填写复核人或确认人，再确认资金来源已核实"
            self.toast("请先填写复核人/确认人")
            return
        desc = screen.ids.fund_source_desc.text.strip()
        try:
            self.controller.verify_common_fund(actor, note="复核页人工核实资金到账与来源", source_name=desc)
        except Exception as exc:
            screen.ids.review_msg.text = str(exc)
            self.toast(str(exc))
            return
        screen.ids.review_msg.text = ""
        self.refresh_review()
        self.toast("资金来源已核实确认")

    def toggle_rule_item(self, rule_id: str, item: str, confirmed: bool) -> None:
        """逐项确认/取消规则事项：记录确认人、时间、事项与说明，并即时刷新复核结论。"""
        if self.controller is None or self.controller.workflow is None or self.sm is None:
            return
        screen = self.sm.get_screen("task_review")
        actor = screen.ids.rule_actor.text.strip() or self.controller.repo.get_setting("operator", "")
        if confirmed and not actor:
            self.toast("请先填写确认人，再逐项确认规则事项")
            return
        try:
            self.controller.confirm(rule_id, item, confirmed, actor=actor, note="手机端逐项确认")
        except Exception as exc:
            screen.ids.review_msg.text = str(exc)
            self.toast(str(exc))
            return
        screen.ids.review_msg.text = ""
        self.refresh_review()
        self.toast("已记录本次确认（确认人、时间、事项）")

    def on_fact_change(self, field: str, label: str) -> None:
        if self.controller is None or self.controller.task is None:
            return
        value = FACT_VALUES.get((label or "").strip(), FACT_UNKNOWN)
        if self.controller.task.fact_value(field) == value:
            return
        self.controller.set_key_fact(field, value)
        self.refresh_review()

    def confirm_review_now(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if not self._begin_op("review"):
            return
        try:
            screen = self.sm.get_screen("task_review")
            try:
                snapshot_id = self.controller.confirm_review(
                    screen.ids.review_actor.text.strip(), screen.ids.review_note.text
                )
            except Exception as exc:
                screen.ids.review_msg.text = str(exc)
                self.toast("复核未通过，请看提示")
                return
            screen.ids.review_msg.text = f"复核通过，已保存不可变快照：{snapshot_id}"
            self.controller.save_task(step=6)
            self.toast("复核通过，可以导出材料了")
            self.goto_task_export()
        finally:
            self._end_op("review")

    def draft_export_now(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        self._generate_materials(draft=True)
        self.goto_task_export()

    # ---------- 第 6 步：导出 ----------
    def refresh_export(self) -> None:
        if self.sm is None or self.controller is None:
            return
        screen = self.sm.get_screen("task_export")
        preview = self.controller.export_preview()
        if not preview:
            screen.ids.export_total.text = "尚未核算"
            return
        screen.ids.export_total.text = f"可分配 {preview['可分配']} 元 / 已分 {preview['已分配']} 元"
        ready = self.controller.formal_ready()
        screen.ids.export_status.text = (
            f"债权 {preview['债权条数']} 条 · 剩余合计 {preview['未清偿合计']} 元 · 快照 {preview['快照']}\n"
            + (
                "复核已通过（无错误、无阻断项，已记录复核人/时间/说明）：点击按钮生成正式当事人送达材料（Word 方案、送达及意见确认书、Excel 明细、PDF）及内部存档笔录。"
                if ready
                else f"尚未满足正式导出条件（{preview.get('复核', '待复核')}，阻断 {preview.get('阻断项', '0')} 项）："
                "禁止输出正式材料，仅可生成带「草稿／待复核」显著标记的材料。"
            )
        )
        screen.ids.export_btn.text = "生成正式分配材料" if ready else "生成草稿材料（待复核）"
        grid = screen.ids.file_list
        grid.clear_widgets()
        paths = getattr(self, "_last_export_paths", {})
        if not paths:
            grid.add_widget(
                InfoRow(
                    text="生成后将在此按文件分别列出，每份 Word / Excel / PDF 均支持应用内离线预览、用 WPS 打开、分享及另存。"
                )
            )
            return

        from .actions_export import format_file_size
        from .ui_base import Card

        uris = getattr(self, "_last_export_uris", {}) or {}
        pub_errors = getattr(self, "_last_publish_errors", {}) or {}
        order = ("word", "receipt", "excel", "pdf", "minutes")
        ordered_keys = [k for k in order if k in paths] + [k for k in paths if k not in order]
        btn_h = max(dp(42), self.btn_sm_h)

        for key in ordered_keys:
            path = Path(paths[key])
            card = Card(spacing=self.gap_sm)
            badge = self._export_key_badge(key)
            loc_text = (
                "已同步至手机「下载 / ExecFund」（可直接用 WPS 打开）"
                if uris.get(key) is not None
                else (
                    f"同步到公共下载失败（{pub_errors[key]}），可点「应用内预览」或「另存」"
                    if key in pub_errors
                    else f"本地路径：{path.parent}"
                )
            )
            title_lbl = Label(
                text=f"{self._export_key_label(key)}  [{badge}]",
                font_name=self.font_name,
                font_size=self.fs_label,
                bold=True,
                color=self.a_main if badge.startswith("当事人") else self.c_text,
                size_hint_y=None,
                halign="left",
                valign="top",
            )
            title_lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(4), dp(120)), None)))
            title_lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(22), ts[1] + dp(4))))

            detail_lbl = Label(
                text=f"{path.name}\n大小：{format_file_size(path)} · {loc_text}",
                font_name=self.font_name,
                font_size=self.fs_hint,
                color=self.c_muted,
                size_hint_y=None,
                halign="left",
                valign="top",
            )
            detail_lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(4), dp(120)), None)))
            detail_lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(20), ts[1] + dp(4))))

            row1 = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
            btn_preview = PrimaryButton(text="应用内预览", height=btn_h)
            btn_open = GhostButton(text="WPS/应用打开", height=btn_h)
            btn_preview.bind(on_release=lambda _b, k=key: self.preview_export_file(k))
            btn_open.bind(on_release=lambda _b, k=key: self.open_export_file(k))
            row1.add_widget(btn_preview)
            row1.add_widget(btn_open)

            row2 = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
            btn_share = GhostButton(text="分享", height=btn_h)
            btn_save = GhostButton(text="另存", height=btn_h)
            btn_share.bind(on_release=lambda _b, k=key: self.share_export_file(k))
            btn_save.bind(on_release=lambda _b, k=key: self.save_export_file(k))
            row2.add_widget(btn_share)
            row2.add_widget(btn_save)

            card.add_widget(title_lbl)
            card.add_widget(detail_lbl)
            card.add_widget(row1)
            card.add_widget(row2)
            grid.add_widget(card)

    @staticmethod
    def _export_key_label(key: str) -> str:
        return {
            "word": "《执行财产分配方案》Word",
            "receipt": "《分配方案送达及意见确认书》Word",
            "excel": "《执行款核算明细表》Excel",
            "pdf": "《执行财产分配方案》PDF",
            "minutes": "《合议庭评议笔录》Word",
        }.get(key, key)

    @staticmethod
    def _export_key_badge(key: str) -> str:
        return {
            "word": "当事人送达版",
            "receipt": "当事人签字版·按人分页",
            "pdf": "当事人送达版",
            "excel": "核算明细表",
            "minutes": "内部存档·含复核留痕",
        }.get(key, "导出文件")

    def generate_materials(self) -> None:
        if not self.require_login():
            return
        self._generate_materials(draft=not self.controller.formal_ready())

    def _generate_materials(self, *, draft: bool) -> None:
        if self.controller is None or self.controller.workflow is None:
            self.toast("请先完成核算与复核")
            return
        if not self._begin_op("export"):
            return
        try:
            out = self.export_dir()
            try:
                paths = self.controller.export(out, draft=draft)
            except Exception as exc:
                if self.sm is not None:
                    self.sm.get_screen("task_export").ids.export_status.text = f"导出失败：{exc}\n（已有案件与核算数据均完好未受影响）"
                self.toast("导出失败，已有核算数据不受影响")
                return
            self._last_export_paths = paths
            # 绑定本次导出对应的实际快照，用于应用内离线预览保持完全一致
            snap_id = self.controller.task.snapshot_id if self.controller.task else ""
            saved_snap = self.controller.repo.get_snapshot(snap_id) if snap_id else None
            self._last_export_snapshot = saved_snap or self.controller.workflow.snapshot
            self._last_export_uris = self._publish_to_android_downloads(paths)
            self.refresh_export()
            if self.sm is not None:
                screen = self.sm.get_screen("task_export")
                kind_tag = "草稿／待复核材料" if draft else "正式当事人送达材料与内部存档"
                screen.ids.export_status.text = (
                    f"已按同一核算快照生成 {len(paths)} 份文件（{kind_tag}）：\n"
                    + (
                        "已同步保存至手机「下载 / ExecFund」，可在下方直接「应用内预览」或点「WPS/应用打开」。"
                        if self._last_export_uris
                        else f"保存目录：{out}（可在下方直接「应用内预览」或「另存」）。"
                    )
                )
                notes = getattr(paths, "warnings", None)
                if notes:
                    screen.ids.export_status.text += "\n注意：" + "\n".join(notes)
            self.toast("草稿材料已生成" if draft else "正式分配材料已生成")
        finally:
            self._end_op("export")

    def finish_task(self) -> None:
        if self.controller is not None and self.controller.task is not None:
            self.controller.save_task(step=6)
        self.goto_home()
        self.toast("已返回首页，进度已自动保存")

