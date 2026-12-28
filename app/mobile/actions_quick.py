"""快速计算单页入口的交互逻辑。

所有金额核算、复核阻断与边界判断全部委托 MobileController（与完整计算共用同一引擎），
界面只负责自动读取已有案件展示、采集到位金额/费用/分配方式、即时重算与一键转入完整计算。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from .ui_base import InfoRow, RowButton
from .ui_util import format_money, parse_date, parse_money

EMPTY_DEBTOR_LABEL = "暂无已有案件（请先添加案件）"


class QuickMixin:
    """快速计算相关页面逻辑（由 ExecFundApp 组装）。"""

    def goto_quick_calc(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        self._quick_debtor_map: dict[str, str] = {}
        self._quick_syncing = True
        try:
            screen = self.sm.get_screen("quick_calc")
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
            self.refresh_quick_cases()
        finally:
            self._quick_syncing = False
        self.sm.current = "quick_calc"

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

    def refresh_quick_cases(self, preferred_debtor: str = "") -> None:
        if self.sm is None or self.controller is None or not self.sm.has_screen("quick_calc"):
            return
        screen = self.sm.get_screen("quick_calc")
        cutoff = self._quick_cutoff_date()
        options = self.controller.quick_debtor_options(cutoff=cutoff)
        self._quick_debtor_map = {}
        if not options:
            screen.ids.quick_debtor.values = (EMPTY_DEBTOR_LABEL,)
            screen.ids.quick_debtor.text = EMPTY_DEBTOR_LABEL
            screen.ids.quick_cases_summary.text = (
                "本机还没有已录入的案件与债权。请先点「新增 / 管理案件」或「转入完整计算」录入案件。"
            )
            screen.ids.quick_alert.text = ""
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
        self._render_quick_case_preview(self._quick_debtor_map.get(chosen_label, ""), cutoff)

    def _render_quick_case_preview(self, debtor: str, cutoff: date) -> None:
        screen = self.sm.get_screen("quick_calc")
        loaded = self.controller.quick_read_cases(debtor=debtor, cutoff=cutoff)
        if not loaded["cases"]:
            screen.ids.quick_cases_summary.text = "当前被执行人下暂无带债权的案件。"
            screen.ids.quick_alert.text = "；".join(loaded["eligibility"]["reasons"])
            return
        preview_lines = [
            f"已自动读取被执行人「{loaded['debtor'] or '未填'}」共 {loaded['case_count']} 案、"
            f"{loaded['claim_count']} 笔债权，估算剩余债权合计 {format_money(loaded['total_outstanding'])} 元："
        ]
        for item in loaded["items"][:6]:
            prio = " [优先权]" if item["is_priority"] else ""
            preview_lines.append(
                f"· {item['case_no']} / {item['creditor']}：剩余 {item['outstanding']} 元（本金 {item['principal']}）{prio}"
            )
        if len(loaded["items"]) > 6:
            preview_lines.append(f"… 共 {len(loaded['items'])} 笔债权")
        screen.ids.quick_cases_summary.text = "\n".join(preview_lines)
        elig = loaded["eligibility"]
        if not elig["eligible"]:
            screen.ids.quick_alert.text = "检测到超出快速计算边界，请转入「完整计算」：\n" + "\n".join(
                f"· {r}" for r in elig["reasons"]
            )
        else:
            screen.ids.quick_alert.text = ""

    def on_quick_debtor_change(self, _label: str) -> None:
        if getattr(self, "_quick_syncing", False) or self.controller is None or self.sm is None:
            return
        debtor = self._quick_selected_debtor()
        if not debtor:
            return
        self._render_quick_case_preview(debtor, self._quick_cutoff_date())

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
        basis = "total" if "总额" in screen.ids.quick_basis.text else "principal"

        if self.controller.task is None and debtor:
            loaded = self.controller.quick_read_cases(debtor=debtor, cutoff=cutoff)
            if loaded["case_ids"]:
                self.controller.new_task(
                    name=f"核算-{debtor}-{cutoff.isoformat()}",
                    debtor=debtor,
                    cutoff=cutoff,
                    amount=amount_text,
                    entry_mode="full",
                )
                self.controller.attach_cases(loaded["case_ids"])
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
        if self.controller.task.case_ids:
            self.goto_task_fund()
        else:
            self.goto_task_cases()
        self.toast("已转入完整计算，原有案件与金额参数已保留")

    def run_quick_calc(self) -> None:
        """一页内直接执行核算与分配，展示草稿结果；改金额后再次点击即可重算。"""
        if not self.require_login() or self.sm is None:
            return
        screen = self.sm.get_screen("quick_calc")
        debtor = self._quick_selected_debtor()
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
            self.toast(str(exc))
            return

        mode = "sequential" if "顺序" in screen.ids.quick_mode.text else "proportional"
        basis = "total" if "总额" in screen.ids.quick_basis.text else "principal"
        outcome = self.controller.quick_calculate(
            amount,
            fee,
            other_fees=other,
            mode=mode,
            basis=basis,
            cutoff=cutoff,
            debtor=debtor,
        )
        if not outcome["ok"]:
            prefix = "已拦截并建议转入「完整计算」：\n" if outcome["escalate_to_full"] else ""
            screen.ids.quick_alert.text = prefix + "\n".join(f"· {r}" for r in outcome["reasons"])
            screen.ids.quick_result_head.text = "未生成分配结果"
            screen.ids.quick_result_list.clear_widgets()
            self.toast("请查看提示，复杂案件请转入完整计算" if outcome["escalate_to_full"] else outcome["reasons"][0])
            return

        screen.ids.quick_alert.text = ""
        self._render_quick_results(outcome)
        self.toast("快速计算完成（草稿），请核对并复核后正式导出")

    def _render_quick_results(self, outcome: dict) -> None:
        screen = self.sm.get_screen("quick_calc")
        dist = outcome["distribution"]
        wf = outcome["workflow"]
        closed_tag = "金额闭合通过" if outcome["closure_ok"] else "金额闭合异常"
        draft_tag = "【草稿／待复核】" if outcome["draft"] else "【已复核】"
        screen.ids.quick_result_head.text = (
            f"{draft_tag}可分配 {format_money(dist.distributable)} 元 · "
            f"已分 {format_money(dist.allocated_total)} 元 · 未分 {format_money(dist.unallocated)} 元"
        )
        blockers = self.controller.review_blockers()
        screen.ids.quick_review_hint.text = (
            f"{closed_tag} · 清偿率 {dist.settle_ratio_percent or '—'} · "
            f"待处理复核阻断 {len(blockers)} 项（含资金来源核实、法律事实与适用规则确认）。\n"
            "修改上方金额或费用后点「计算 / 重新计算」可即时重算；正式导出前请点下方「去复核并正式导出」。"
        )
        grid = screen.ids.quick_result_list
        grid.clear_widgets()
        rows = self.controller.result_rows()
        d_rows = self.controller.distribution_rows()
        if not rows:
            grid.add_widget(InfoRow(text="暂无债权分配明细。"))
            return
        for idx, row in enumerate(rows):
            d = d_rows[idx] if idx < len(d_rows) else None
            alloc_text = f"本次分配 {d.total} 元 · 分配后剩余 {d.remaining_after} 元" if d else ""
            btn = RowButton(
                text=(
                    f"{row.case_no} / {row.creditor}\n"
                    f"剩余债权 {row.outstanding} 元（本金 {row.principal} · 利息 {row.general_interest}）\n"
                    f"{alloc_text}"
                )
            )
            btn.bind(on_release=lambda _b, i=idx: self.show_claim_detail(i))
            grid.add_widget(btn)

    def quick_draft_export(self) -> None:
        if not self.require_login():
            return
        if self.controller.workflow is None or self.controller.workflow.distribution is None:
            self.toast("请先点击「计算 / 重新计算」生成分配结果")
            return
        self._generate_materials(draft=True)
        self.goto_task_export()

    def quick_goto_review(self) -> None:
        if not self.require_login():
            return
        if self.controller.workflow is None or self.controller.workflow.distribution is None:
            self.toast("请先点击「计算 / 重新计算」生成分配结果")
            return
        self.goto_task_review()
