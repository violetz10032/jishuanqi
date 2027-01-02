"""快速计算单页入口的交互逻辑。

所有金额核算、复核阻断、规则识别与边界判断全部委托 MobileController（与完整计算共用同一引擎），
界面负责：
1. 精简默认页面：单笔普通债权自动识别并确定计算方式，无需手动选方式、基数或截止日期；
2. 先识别案件主体类型、参与分配条件与相关权利，再提供适用计算选项；缺少适用前提时禁止随意自选法定清偿顺序；
3. 发现复杂情形时，按「发现问题 / 为何不能直接计算 / 需要核实 / 下一步操作」四要素明确提示并支持一键带入完整计算；
4. 自动读取已有案件余额，修改金额或费用后实时预览净额并自动触发同源引擎重算。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from kivy.clock import Clock

from . import accessibility
from .actions_pickers import basis_key_from_label
from .ui_base import InfoRow, RowButton
from .ui_util import format_money, parse_date, parse_money

EMPTY_DEBTOR_LABEL = "暂无已有案件（请先添加案件）"

_MODE_TO_LABEL = {
    "proportional": "按债权比例分配",
    "sequential": "按执行措施先后顺序受偿",
}


class QuickMixin:
    """快速计算相关页面逻辑（由 ExecFundApp 组装）。"""

    def goto_quick_calc(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        self._quick_debtor_map: dict[str, str] = {}
        self._quick_custom_case_ids: list[str] | None = None
        self._quick_active_case_ids: list[str] = []
        self._quick_special_state: str = "unknown"
        self._quick_part_status: str = "unknown"
        self._reset_rule_prereqs("quick")
        self._quick_assessment: dict = {}
        self._quick_syncing = True
        restored_draft = False
        try:
            screen = self.sm.get_screen("quick_calc")
            screen.adv_open = False
            screen.special_open = False
            screen.part_open = False
            draft = self.controller.repo.get_draft("__quick_calc__") or {}
            if draft and not screen.ids.quick_amount.text.strip():
                if draft.get("amount"):
                    screen.ids.quick_amount.text = str(draft["amount"])
                    restored_draft = True
                if draft.get("fee"):
                    screen.ids.quick_fee.text = str(draft["fee"])
                if draft.get("other"):
                    screen.ids.quick_other.text = str(draft["other"])
                if draft.get("cutoff"):
                    screen.ids.quick_cutoff.text = str(draft["cutoff"])
            if not screen.ids.quick_cutoff.text.strip():
                cutoff_text = (
                    self.controller.task.cutoff
                    if self.controller.task is not None and self.controller.task.cutoff
                    else date.today().isoformat()
                )
                screen.ids.quick_cutoff.text = cutoff_text
            if not screen.ids.quick_fee.text.strip():
                screen.ids.quick_fee.text = "0"
            if not screen.ids.quick_other.text.strip():
                screen.ids.quick_other.text = "0"
            screen.ids.quick_amount_err.text = ""
            screen.ids.quick_fee_err.text = ""
            screen.ids.quick_cutoff_err.text = ""
            self._apply_quick_special_ui("unknown")
            self.refresh_quick_cases()
            self._update_quick_net_preview()
        finally:
            self._quick_syncing = False
        self.sm.current = "quick_calc"
        if restored_draft:
            self.toast("已自动恢复上次未完成的快速计算金额")
        # 若已有金额且案件符合边界，进入页面即自动算一次草稿结果
        self._schedule_quick_auto_calc(delay=0.08)

    def _quick_cutoff_date(self) -> date:
        if self.sm is None or not self.sm.has_screen("quick_calc"):
            return date.today()
        raw = self.sm.get_screen("quick_calc").ids.quick_cutoff.text.strip()
        try:
            return parse_date(raw, "核算截止日") or date.today()
        except ValueError:
            return date.today()

    def _quick_selected_debtor(self) -> str:
        if self.sm is None or not self.sm.has_screen("quick_calc"):
            return ""
        label = self.sm.get_screen("quick_calc").ids.quick_debtor.text
        mapping = getattr(self, "_quick_debtor_map", {}) or {}
        if label in mapping:
            return mapping[label]
        if label in ("", EMPTY_DEBTOR_LABEL, "请选择被执行人"):
            return ""
        return label

    # ---------- 先识别案件类型、文书份数、参与分配条件、担保物权与破产移送 ----------
    def _sync_quick_mode_guidance(self, cases: list) -> dict:
        if self.sm is None or self.controller is None or not self.sm.has_screen("quick_calc"):
            return {}
        screen = self.sm.get_screen("quick_calc")
        prereqs = self._current_rule_prereqs("quick")
        part_status = prereqs["participation_status"]
        assess = self.controller.assess_distribution_options(cases=cases, **prereqs)
        self._quick_assessment = assess
        screen.ids.quick_mode_guide.text = assess["summary"]

        # 仅在自然人/其他组织多份文书多笔普通债权时展开「是否符合参与分配条件」三态选择
        needs_part = bool(assess.get("needs_participation_check"))
        screen.part_open = needs_part
        screen.ids.quick_part_yes.active = part_status == "yes"
        screen.ids.quick_part_no.active = part_status == "no"
        screen.ids.quick_part_unknown.active = part_status == "unknown"
        if needs_part and assess.get("status") == "undetermined":
            screen.ids.quick_part_banner.level = "warn"
            screen.ids.quick_part_banner.text = (
                "【程序条件待核实 · 已拦截自动确定】\n"
                f"{assess.get('verify_hint', '')}"
            )
        elif needs_part and assess.get("verify_hint"):
            screen.ids.quick_part_banner.level = "info"
            screen.ids.quick_part_banner.text = f"核实提醒：{assess['verify_hint']}"
        else:
            screen.ids.quick_part_banner.text = ""

        # 根据已识别规则自动同步「更多设置」内的分配方式，条件不全时禁止自动确定或自行切换
        allowed_labels = tuple(_MODE_TO_LABEL[m] for m in assess["allowed_modes"] if m in _MODE_TO_LABEL)
        prev_sync = getattr(self, "_quick_syncing", False)
        self._quick_syncing = True
        try:
            if assess.get("auto_determined") and assess.get("recommended_mode") in _MODE_TO_LABEL:
                rec_label = _MODE_TO_LABEL[assess["recommended_mode"]]
                screen.ids.quick_mode.values = allowed_labels or (rec_label,)
                screen.ids.quick_mode.text = rec_label
                screen.ids.quick_mode.disabled = len(screen.ids.quick_mode.values) <= 1
            else:
                screen.ids.quick_mode.values = allowed_labels or ("待核实适用条件",)
                if assess.get("debtor_types") == ["legal_person"]:
                    screen.ids.quick_mode.text = "按执行措施先后顺序受偿"
                elif screen.ids.quick_mode.text not in ("按债权比例分配", "按执行措施先后顺序受偿"):
                    screen.ids.quick_mode.text = "按债权比例分配"
                screen.ids.quick_mode.disabled = True
        finally:
            self._quick_syncing = prev_sync

        hint_parts = [assess.get("lock_reason") or "法定清偿顺序由主体类型、文书份数、担保物权、破产移送与参与分配条件决定。"]
        if assess.get("rule_ref"):
            hint_parts.insert(0, f"参考规则：{assess['rule_ref']}")
        screen.ids.quick_mode_hint.text = " ".join(hint_parts)
        return assess

    def set_quick_participation_status(self, status: str) -> None:
        """设置自然人/其他组织多笔普通债权的参与分配条件判断（yes / no / unknown）。"""
        self._quick_part_status = status if status in ("yes", "no", "unknown") else "unknown"
        if self.controller is None or self.sm is None:
            return
        active_ids = set(getattr(self, "_quick_active_case_ids", []) or [])
        cases = [c for c in self.controller.cases if c.id in active_ids]
        assess = self._sync_quick_mode_guidance(cases)
        if assess.get("status") == "undetermined":
            self.toast("适用条件尚未核实齐全，已拦截自动确定（可先生成草稿参考）")
        else:
            self.toast(f"已按核实条件同步：{assess.get('rule_ref', '')}")
            self._schedule_quick_auto_calc(delay=0.05)

    # ---------- 渐进式特殊情况判断（「没有 / 有 / 不清楚」） ----------
    def _apply_quick_special_ui(self, state: str) -> None:
        if self.sm is None or not self.sm.has_screen("quick_calc"):
            return
        screen = self.sm.get_screen("quick_calc")
        self._quick_special_state = state if state in ("no", "yes", "unknown") else "unknown"
        screen.ids.quick_sp_no.active = self._quick_special_state == "no"
        screen.ids.quick_sp_yes.active = self._quick_special_state == "yes"
        screen.ids.quick_sp_unknown.active = self._quick_special_state == "unknown"
        screen.special_open = self._quick_special_state == "yes"
        if self._quick_special_state == "no":
            screen.ids.quick_special_hint.text = (
                "已选「没有」：按单笔普通到账继续快速计算（正式导出前仍须核实资金来源与人工复核）。"
            )
        elif self._quick_special_state == "yes":
            screen.ids.quick_special_hint.text = (
                "已选「有特殊情况」：已暂停快速模式直接定案，请查看下方说明并转入「完整计算」。"
            )
        else:
            screen.ids.quick_special_hint.text = (
                "当前选「不清楚」：系统不会自动当作“没有”，仅可试算草稿，请核实后再确定分配方案。"
            )

    def _special_case_issue_text(self) -> str:
        return self.format_complex_issues(
            [
                {
                    "problem": "您已标记存在特殊情况（房产/车辆等标的物处置款、多被执行人、优先权、来源不明款或破产/刑事涉案）。",
                    "why": "特殊情形涉及特定财产优先受偿、多主体责任隔离或程序移送，不能按单一普通到账款直接简单计算。",
                    "verify": "请核对标的物权属与处置费用、优先权顺位与限额、各被执行人责任关系或破产/刑事裁定。",
                    "next_step": "点击「带入当前数据，转入完整计算 →」进入完整流程第 3 步逐项登记核实。",
                }
            ],
            header="已暂停快速计算，请转入「完整计算」：",
        )

    def set_quick_special_state(self, state: str) -> None:
        self._apply_quick_special_ui(state)
        if self.sm is None or not self.sm.has_screen("quick_calc"):
            return
        screen = self.sm.get_screen("quick_calc")
        if state == "yes":
            screen.ids.quick_alert.text = self._special_case_issue_text()
            screen.ids.quick_alert.level = "warn"
            self.toast("已展开特殊情况四要素提示，请转入完整计算")
            return
        debtor = self._quick_selected_debtor()
        custom_ids = getattr(self, "_quick_custom_case_ids", None)
        if debtor or custom_ids:
            self._render_quick_case_preview(debtor, self._quick_cutoff_date(), case_ids=custom_ids)
        self._schedule_quick_auto_calc(delay=0.05)

    # ---------- 案件读取与多选应用 ----------
    def refresh_quick_cases(self, preferred_debtor: str = "") -> None:
        if self.sm is None or self.controller is None or not self.sm.has_screen("quick_calc"):
            return
        screen = self.sm.get_screen("quick_calc")
        cutoff = self._quick_cutoff_date()
        options = self.controller.quick_debtor_options(cutoff=cutoff)
        self._quick_debtor_map = {}
        if not options:
            self._quick_active_case_ids = []
            screen.ids.quick_debtor.values = (EMPTY_DEBTOR_LABEL,)
            screen.ids.quick_debtor.text = EMPTY_DEBTOR_LABEL
            screen.ids.quick_cases_summary.text = (
                "本机还没有已录入的案件与债权。请先点「新增 / 管理案件」或「完整计算」录入案件。"
            )
            screen.ids.quick_alert.text = ""
            self._sync_quick_mode_guidance([])
            return

        labels: list[str] = []
        chosen_label = ""
        target = (preferred_debtor or "").strip() or (
            self.controller.task.debtor.strip()
            if self.controller.task is not None and self.controller.task.debtor
            else ""
        )
        for opt in options:
            tag = "（含优先权）" if opt["has_priority"] else ""
            label = f"{opt['debtor']}（{opt['case_count']}案/{opt['claim_count']}债权，余额约 {opt['balance']} 元）{tag}"
            labels.append(label)
            self._quick_debtor_map[label] = opt["debtor"]
            if target and opt["debtor"] == target and not chosen_label:
                chosen_label = label
        screen.ids.quick_debtor.values = tuple(labels)
        if not chosen_label:
            current = screen.ids.quick_debtor.text
            chosen_label = current if current in self._quick_debtor_map else labels[0]
        self._quick_syncing = True
        try:
            screen.ids.quick_debtor.text = chosen_label
        finally:
            self._quick_syncing = False
        self._render_quick_case_preview(
            self._quick_debtor_map.get(chosen_label, ""),
            cutoff,
            case_ids=getattr(self, "_quick_custom_case_ids", None),
        )

    def apply_quick_selected_cases(self, case_ids: list[str]) -> None:
        """应用弹窗多选勾选的案件并立即刷新预览、规则识别与自动重算。"""
        if self.sm is None or self.controller is None:
            return
        self._quick_custom_case_ids = list(case_ids)
        self._quick_part_status = "unknown"
        self._reset_rule_prereqs("quick")
        cutoff = self._quick_cutoff_date()
        self._render_quick_case_preview("", cutoff, case_ids=self._quick_custom_case_ids)
        self.toast(f"已选定 {len(case_ids)} 个案件参与本次核算")
        self._schedule_quick_auto_calc(delay=0.05)

    def _render_quick_case_preview(
        self, debtor: str, cutoff: date, *, case_ids: list[str] | None = None
    ) -> None:
        screen = self.sm.get_screen("quick_calc")
        loaded = self.controller.quick_read_cases(debtor=debtor, case_ids=case_ids, cutoff=cutoff)
        self._quick_active_case_ids = list(loaded["case_ids"])
        self._sync_quick_mode_guidance(loaded["cases"])
        if not loaded["cases"]:
            screen.ids.quick_cases_summary.text = "当前暂无带债权的案件，请先勾选或新增案件。"
            issues = loaded["eligibility"].get("issues") or []
            screen.ids.quick_alert.text = (
                self.format_complex_issues(issues, header="无法开始计算：")
                if issues
                else "；".join(loaded["eligibility"]["reasons"])
            )
            screen.ids.quick_alert.level = "danger"
            return
        scope_note = "（已按您勾选的案件）" if case_ids is not None else "（已自动读取，可点下方「勾选案件」调整）"
        preview_lines = [
            f"被执行人「{loaded['debtor'] or '未填'}」共 {loaded['case_count']} 案、"
            f"{loaded['claim_count']} 笔债权{scope_note}，估算剩余债权合计 {format_money(loaded['total_outstanding'])} 元："
        ]
        for item in loaded["items"][:6]:
            prio = " [优先权]" if item["is_priority"] else ""
            preview_lines.append(
                f"· {item['case_no']} / {item['creditor']}：剩余 {item['outstanding']} 元（本金 {item['principal']}）{prio}"
            )
        if len(loaded["items"]) > 6:
            preview_lines.append(f"… 共 {len(loaded['items'])} 笔债权（点「勾选案件 / 看详情」查看全部）")
        same_warn = self.controller.same_name_warning(loaded["case_ids"])
        if same_warn and loaded["case_count"] > 1:
            preview_lines.append("提醒：多案同名不等于当然可合并分配，请确认主体与依据一致后再定案。")
        screen.ids.quick_cases_summary.text = "\n".join(preview_lines)
        elig = loaded["eligibility"]
        if not elig["eligible"]:
            issues = elig.get("issues") or []
            screen.ids.quick_alert.text = (
                self.format_complex_issues(issues, header="检测到复杂情形，需转入「完整计算」：")
                if issues
                else "检测到超出快速计算边界，请转入「完整计算」：\n" + "\n".join(f"· {r}" for r in elig["reasons"])
            )
            screen.ids.quick_alert.level = "danger"
        elif getattr(self, "_quick_special_state", "unknown") == "yes":
            screen.ids.quick_alert.text = self._special_case_issue_text()
            screen.ids.quick_alert.level = "warn"
        else:
            screen.ids.quick_alert.text = ""

    def on_quick_debtor_change(self, _label: str) -> None:
        if getattr(self, "_quick_syncing", False) or self.controller is None or self.sm is None:
            return
        self._quick_custom_case_ids = None
        self._quick_part_status = "unknown"
        self._reset_rule_prereqs("quick")
        debtor = self._quick_selected_debtor()
        if not debtor:
            return
        self._render_quick_case_preview(debtor, self._quick_cutoff_date())
        self._schedule_quick_auto_calc(delay=0.05)

    # ---------- 实时净额预览、就地纠错与自动重算 ----------
    def _update_quick_net_preview(self) -> bool:
        """实时校验并提示本次可分配净额（金额 - 执行费用 - 其他扣除）；合法且 > 0 返回 True。"""
        if self.sm is None or not self.sm.has_screen("quick_calc"):
            return False
        screen = self.sm.get_screen("quick_calc")
        raw_amount = screen.ids.quick_amount.text.strip()
        raw_fee = screen.ids.quick_fee.text.strip()
        raw_other = screen.ids.quick_other.text.strip()
        raw_cutoff = screen.ids.quick_cutoff.text.strip()

        screen.ids.quick_amount_err.text = ""
        screen.ids.quick_fee_err.text = ""
        screen.ids.quick_cutoff_err.text = ""

        ok_cut, err_cut = accessibility.validate_date_field(raw_cutoff, "核算截止日期", required=False)
        if not ok_cut:
            screen.ids.quick_cutoff_err.text = err_cut

        if not raw_amount:
            screen.ids.quick_net_preview.text = "没有要扣除的费用保持 0 即可；填好到账金额后会自动保存并试算。"
            return False

        ok_amt, err_amt = accessibility.validate_money_field(
            raw_amount, "本次实际到账金额", allow_empty=False, allow_zero=False
        )
        if not ok_amt:
            screen.ids.quick_amount_err.text = err_amt
            screen.ids.quick_net_preview.text = "请先按上方红色提示修改到账金额。"
            return False

        ok_fee, err_fee = accessibility.validate_money_field(raw_fee or "0", "执行费用", allow_empty=True, allow_zero=True)
        ok_oth, err_oth = accessibility.validate_money_field(raw_other or "0", "其他扣除费用", allow_empty=True, allow_zero=True)
        if not ok_fee or not ok_oth:
            screen.ids.quick_fee_err.text = err_fee or err_oth
            screen.ids.quick_net_preview.text = "请先按上方红色提示修改扣除费用。"
            return False

        amount = parse_money(raw_amount, "到账金额")
        fee = parse_money(raw_fee or "0", "执行费用")
        other = parse_money(raw_other or "0", "其他扣除")
        net = amount - fee - other
        if net < Decimal("0"):
            screen.ids.quick_fee_err.text = (
                f"原因：执行费用与其他扣除合计（{format_money(fee + other)} 元）超过了到账金额（{format_money(amount)} 元）。"
                "修改方法：请核对扣除金额或补正实际到账金额。"
            )
            screen.ids.quick_net_preview.text = (
                f"注意：扣除合计 {format_money(fee + other)} 元已超过到账金额 {format_money(amount)} 元，请检查！"
            )
            return False
        screen.ids.quick_net_preview.text = (
            f"本次可分配净额预估：{format_money(net)} 元"
            + (f"（到账 {format_money(amount)} - 扣除 {format_money(fee + other)}）" if (fee + other) > 0 else "（无扣除费用）")
        )
        return ok_cut

    def _persist_quick_draft(self, *_args) -> None:
        if self.controller is None or self.sm is None or not self.sm.has_screen("quick_calc"):
            return
        screen = self.sm.get_screen("quick_calc")
        try:
            self.controller.repo.save_draft(
                "__quick_calc__",
                {
                    "amount": screen.ids.quick_amount.text.strip(),
                    "fee": screen.ids.quick_fee.text.strip(),
                    "other": screen.ids.quick_other.text.strip(),
                    "cutoff": screen.ids.quick_cutoff.text.strip(),
                },
            )
        except Exception:
            pass

    def on_quick_input_change(self) -> None:
        """金额、费用、基数或截止日变化时：就地校验、自动保存草稿并防抖重算。"""
        if getattr(self, "_quick_syncing", False) or self.controller is None or self.sm is None:
            return
        Clock.unschedule(self._persist_quick_draft)
        Clock.schedule_once(self._persist_quick_draft, 0.35)
        valid = self._update_quick_net_preview()
        if valid:
            self._schedule_quick_auto_calc(delay=0.35)

    def _schedule_quick_auto_calc(self, *, delay: float = 0.35) -> None:
        Clock.unschedule(self._auto_quick_recalc)
        Clock.schedule_once(self._auto_quick_recalc, delay)

    def _auto_quick_recalc(self, *_args) -> None:
        if self.controller is None or self.sm is None or self.sm.current != "quick_calc":
            return
        if getattr(self, "_quick_special_state", "unknown") == "yes":
            return
        if not self._update_quick_net_preview():
            return
        if not getattr(self, "_quick_active_case_ids", []):
            return
        self.run_quick_calc(silent=True)

    def quick_manage_cases(self) -> None:
        """在快速计算中无案件或需补录案件时，进入完整流程第 1/2 步。"""
        if not self.require_login():
            return
        if self.controller.task is not None:
            self.goto_task_cases()
        else:
            self.goto_task_new()

    def escalate_quick_to_full(self) -> None:
        """一键转入完整计算，保留已选案件、金额与费用设置，不要求重复录入。"""
        if not self.require_login() or self.sm is None:
            return
        screen = self.sm.get_screen("quick_calc")
        debtor = self._quick_selected_debtor()
        cutoff = self._quick_cutoff_date()
        amount_text = screen.ids.quick_amount.text.strip() or "0"
        fee_text = screen.ids.quick_fee.text.strip() or "0"
        other_text = screen.ids.quick_other.text.strip() or "0"
        mode = "sequential" if "顺序" in screen.ids.quick_mode.text else "proportional"
        basis = basis_key_from_label(screen.ids.quick_basis.text)
        custom_ids = getattr(self, "_quick_custom_case_ids", None)
        self._fund_part_status = getattr(self, "_quick_part_status", "unknown")
        self._fund_rule_prereqs = dict(getattr(self, "_quick_rule_prereqs", self._default_rule_prereqs()))

        if self.controller.task is None and (debtor or custom_ids):
            loaded = self.controller.quick_read_cases(debtor=debtor, case_ids=custom_ids, cutoff=cutoff)
            if loaded["case_ids"]:
                self.controller.new_task(
                    name=f"核算-{loaded['debtor'] or debtor or '未命名'}-{cutoff.isoformat()}",
                    debtor=loaded["debtor"] or debtor,
                    cutoff=cutoff,
                    amount=amount_text,
                    entry_mode="full",
                )
                self.controller.attach_cases(loaded["case_ids"])
        elif self.controller.task is not None and custom_ids:
            self.controller.attach_cases(custom_ids)
        if self.controller.task is None:
            self.goto_task_new()
            return
        self.controller.save_task(
            amount=amount_text,
            execution_fee=fee_text,
            other_fees=other_text,
            mode=mode,
            basis=basis,
            cutoff=cutoff.isoformat(),
            entry_mode="full",
        )
        self.controller.switch_to_full_mode()
        self.sync_task_form()
        self.sync_fund_form()
        if getattr(self, "_quick_special_state", "unknown") == "yes" and self.sm.has_screen("task_fund"):
            self.set_fund_special_state("yes")
        if self.controller.task.case_ids:
            self.goto_task_fund()
        else:
            self.goto_task_cases()
        self.toast("已转入完整计算，原有案件与金额参数已保留")

    def confirm_and_run_quick_calc(self):
        """点击「核对金额并计算」时，先集中汇总展示本次重要金额请用户确认，防止少输或错输。"""
        if not self.require_login() or self.sm is None:
            return None
        screen = self.sm.get_screen("quick_calc")
        if getattr(self, "_quick_special_state", "unknown") == "yes":
            screen.ids.quick_alert.text = self._special_case_issue_text()
            screen.ids.quick_alert.level = "warn"
            self.toast("存在特殊情况，请按提示转入完整计算")
            return None
        if not self._update_quick_net_preview():
            if not screen.ids.quick_amount.text.strip():
                screen.ids.quick_amount_err.text = (
                    "原因：本次实际到账金额尚未填写。修改方法：请输入大于 0 的数字金额（例如 60000）。"
                )
            self.toast("请先按输入框下方的红色提示修正金额或日期")
            return None
        amount = parse_money(screen.ids.quick_amount.text.strip(), "本次实际到账金额")
        fee = parse_money(screen.ids.quick_fee.text.strip() or "0", "执行费用")
        other = parse_money(screen.ids.quick_other.text.strip() or "0", "其他扣除费用")
        net = amount - fee - other
        cutoff = self._quick_cutoff_date()
        debtor = self._quick_selected_debtor()
        custom_ids = list(getattr(self, "_quick_custom_case_ids", None) or []) or None
        active_ids = list(getattr(self, "_quick_active_case_ids", []) or [])
        cases = [c for c in self.controller.cases if c.id in set(active_ids)]
        claim_cnt = sum(len(c.claims) for c in cases)
        confirmed_params = {
            "amount": amount,
            "fee": fee,
            "other": other,
            "cutoff": cutoff,
            "debtor": debtor,
            "custom_ids": custom_ids,
        }
        summary = (
            "请核对本次参与计算的关键金额：\n\n"
            f"· 被执行人：{debtor or '（未选）'}\n"
            f"· 参与案件：{len(cases)} 个案件，共 {claim_cnt} 笔债权\n"
            f"· 本次实际到账金额：{format_money(amount)} 元\n"
            f"· 执行费用扣除：{format_money(fee)} 元\n"
            f"· 其他扣除费用：{format_money(other)} 元\n"
            f"· 预计本次可分配净额：{format_money(net)} 元\n"
            f"· 核算截止日期：{cutoff.isoformat()}\n\n"
            "提醒：确认后将调用统一核算引擎生成草稿；正式导出前仍须人工核实资金来源与法律事实。"
        )
        self._dismiss_open_popups()
        return self.confirm(
            "计算前金额汇总确认",
            summary,
            lambda params=confirmed_params: self.run_quick_calc(silent=False, confirmed_params=params),
            confirm_text="确认金额并计算",
            cancel_text="返回修改",
            primary=True,
        )

    def run_quick_calc(self, *, silent: bool = False, confirmed_params: dict | None = None) -> None:
        """一页内直接执行核算与分配，展示草稿结果；改金额后自动或点击即可重算。"""
        if not self.require_login() or self.sm is None:
            return
        if not self._begin_op("quick_calc"):
            return
        try:
            screen = self.sm.get_screen("quick_calc")
            if getattr(self, "_quick_special_state", "unknown") == "yes":
                screen.ids.quick_alert.text = self._special_case_issue_text()
                screen.ids.quick_alert.level = "warn"
                if not silent:
                    self.toast("存在特殊情况，请按提示转入完整计算")
                return

            if confirmed_params is not None:
                debtor = confirmed_params["debtor"]
                custom_ids = confirmed_params["custom_ids"]
                amount = confirmed_params["amount"]
                fee = confirmed_params["fee"]
                other = confirmed_params["other"]
                cutoff = confirmed_params["cutoff"]
            else:
                debtor = self._quick_selected_debtor()
                custom_ids = getattr(self, "_quick_custom_case_ids", None)
                try:
                    amount = parse_money(screen.ids.quick_amount.text or "0", "本次执行到位金额")
                    if amount <= Decimal("0"):
                        raise ValueError("本次执行到位金额必须大于 0（若仅有标的物处置款，请转入完整计算）")
                    fee = parse_money(screen.ids.quick_fee.text or "0", "执行费用")
                    other = parse_money(screen.ids.quick_other.text or "0", "其他扣除费用")
                    if fee < Decimal("0") or other < Decimal("0"):
                        raise ValueError("执行费用与其他扣除不能为负数")
                    if fee + other > amount:
                        raise ValueError(f"执行费用与其他扣除合计（{fee + other} 元）不能超过到位金额（{amount} 元）")
                    cutoff = parse_date(screen.ids.quick_cutoff.text.strip(), "核算截止日") or date.today()
                except ValueError as exc:
                    screen.ids.quick_alert.text = str(exc)
                    screen.ids.quick_alert.level = "danger"
                    if not silent:
                        self.toast(str(exc))
                    return

            # 仅在全部前置条件已核实时才按识别规则自动确定分配方式；条件不全时拦截自动确定，仅生成明确标记的草稿
            active_ids = set(getattr(self, "_quick_active_case_ids", []) or [])
            cases = [c for c in self.controller.cases if c.id in active_ids]
            assess = self._sync_quick_mode_guidance(cases) if cases else {}
            if assess.get("auto_determined") and assess.get("recommended_mode"):
                mode = assess["recommended_mode"]
            else:
                mode = "sequential" if "顺序" in screen.ids.quick_mode.text else "proportional"
            basis = basis_key_from_label(screen.ids.quick_basis.text)

            outcome = self.controller.quick_calculate(
                amount,
                fee,
                other_fees=other,
                mode=mode,
                basis=basis,
                cutoff=cutoff,
                debtor="" if custom_ids else debtor,
                case_ids=custom_ids,
            )
            if not outcome["ok"]:
                issues = outcome.get("issues") or []
                if issues:
                    header = "已拦截并建议转入「完整计算」：" if outcome["escalate_to_full"] else "无法完成计算："
                    screen.ids.quick_alert.text = self.format_complex_issues(issues, header=header)
                else:
                    prefix = "已拦截并建议转入「完整计算」：\n" if outcome["escalate_to_full"] else ""
                    screen.ids.quick_alert.text = prefix + "\n".join(f"· {r}" for r in outcome["reasons"])
                screen.ids.quick_alert.level = "danger"
                screen.ids.quick_result_head.text = "未生成分配结果"
                screen.ids.quick_risk_banner.text = ""
                screen.ids.quick_result_list.clear_widgets()
                if not silent:
                    self.toast("请查看提示，复杂案件请转入完整计算" if outcome["escalate_to_full"] else outcome["reasons"][0])
                return

            screen.ids.quick_alert.text = ""
            self._update_quick_net_preview()
            self._render_quick_results(outcome, assess=assess)
            if not silent:
                if assess.get("status") == "undetermined":
                    self.toast("适用条件尚未核实齐全：已拦截自动确定，当前仅生成参考草稿")
                else:
                    self.toast("快速计算完成（草稿），请核对并复核后正式导出")
        finally:
            self._end_op("quick_calc")

    def _render_quick_results(self, outcome: dict, *, assess: dict | None = None) -> None:
        screen = self.sm.get_screen("quick_calc")
        dist = outcome["distribution"]
        wf = outcome["workflow"]
        assess_info = assess if assess is not None else getattr(self, "_quick_assessment", {})
        closed_tag = "资金闭合通过" if outcome["closure_ok"] else "资金闭合异常"
        if assess_info.get("status") == "undetermined":
            draft_tag = "【草稿／适用条件待核实·未自动确定分配方式】"
        elif outcome["draft"]:
            draft_tag = "【草稿／待核实】"
        else:
            draft_tag = "【已复核】"
        screen.ids.quick_result_head.text = (
            f"{draft_tag}本次可分配 {format_money(dist.distributable)} 元\n"
            f"已分配 {format_money(dist.allocated_total)} 元 · 未分配 {format_money(dist.unallocated)} 元"
        )
        total_out = wf.snapshot.get("total_outstanding", "0") if wf is not None else "0"
        basis_desc = self._plain_distribution_basis()
        screen.ids.quick_review_hint.text = (
            f"分配依据：{basis_desc}\n"
            f"整体清偿比例：{dist.settle_ratio_percent or '—'} · 分配前剩余债权合计 {format_money(total_out)} 元 · {closed_tag}"
        )
        risk_level, risk_text = self._build_result_risk_summary()
        screen.ids.quick_risk_banner.level = risk_level or "warn"
        screen.ids.quick_risk_banner.text = risk_text

        grid = screen.ids.quick_result_list
        grid.clear_widgets()
        rows = self.controller.result_rows()
        d_rows = self.controller.distribution_rows()
        if not rows:
            grid.add_widget(InfoRow(text="暂无债权分配明细。"))
            return
        for idx, row in enumerate(rows):
            d = d_rows[idx] if idx < len(d_rows) else None
            prio_tag = f" [{row.priority}]" if row.priority and "普通" not in row.priority else ""
            if d is not None:
                try:
                    out_val = Decimal(str(row.outstanding).replace(",", ""))
                    alloc_val = Decimal(str(d.total).replace(",", ""))
                    pct = f"{(alloc_val * Decimal('100') / out_val):.2f}%" if out_val > 0 else "—"
                except Exception:
                    pct = "—"
                body = (
                    f"{row.case_no} / {row.creditor}{prio_tag}\n"
                    f"本次分配：{d.total} 元（本笔清偿 {pct}）\n"
                    f"分配前余额 {row.outstanding} 元 → 分配后剩余 {d.remaining_after} 元"
                )
            else:
                body = f"{row.case_no} / {row.creditor}{prio_tag}\n当前剩余债权：{row.outstanding} 元"
            btn = RowButton(text=body + "\n点一下查看本笔详细计算过程 →")
            btn.bind(on_release=lambda _b, i=idx: self.show_claim_detail(i))
            grid.add_widget(btn)

    def quick_draft_export(self) -> None:
        if not self.require_login():
            return
        if self.controller.workflow is None or self.controller.workflow.distribution is None:
            self.toast("请先输入金额并生成分配结果")
            return
        self._generate_materials(draft=True)
        self.goto_task_export()

    def quick_goto_review(self) -> None:
        if not self.require_login():
            return
        if self.controller.workflow is None or self.controller.workflow.distribution is None:
            self.toast("请先输入金额并生成分配结果")
            return
        self.goto_task_review()
