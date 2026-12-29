"""通用弹窗选择器与计算过程详情弹窗（移动端弹窗选择优先）。

设计目标：
1. 案件、被执行人、分配方式、分配基数、主体类型、优先权类型、标的物与费用所属案号，
   均可通过简洁浅色弹窗选择并自动回填，无需手动敲字或重复确认；
2. 支持关键词搜索、单选、多选与就地查看案件/债权详情；
3. 提供「查看详细计算过程」弹窗入口，默认主页面仅展示清晰结论，避免专业术语堆砌。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Callable

from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView

from ..core.models import DEBTOR_TYPE_LABELS, PRIORITY_LABELS
from .tasks import (
    BASIS_KEY_TO_LABEL,
    BASIS_LABEL_TO_KEY,
    basis_key_from_label,
    basis_label_from_key,
)
from .ui_base import AppPopup as Popup, FormInput, GhostButton, InfoRow, PrimaryButton, RowButton
from .ui_util import format_money

MODE_OPTIONS: tuple[dict[str, str], ...] = (
    {
        "value": "按债权比例分配",
        "title": "按债权比例分配（参与分配情形）",
        "desc": "适用于自然人/其他组织财产不足且符合参与分配程序条件时，在扣除执行费用并清偿优先权后对普通债权按比例试算（是否准许参与分配须人工核实）。",
        "badge": "参与分配",
    },
    {
        "value": "按执行措施先后顺序受偿",
        "title": "按执行措施先后顺序受偿（特定法定情形）",
        "desc": "适用于企业法人不进入破产程序或依法不适用参与分配时，在扣除执行费用并清偿优先权后按查封、扣押、冻结措施先后顺序试算（须核对措施日期，不替代法定优先权或破产程序）。",
        "badge": "按措施顺位",
    },
)

BASIS_OPTIONS: tuple[dict[str, str], ...] = (
    {
        "value": BASIS_KEY_TO_LABEL["money_debt"],
        "title": BASIS_KEY_TO_LABEL["money_debt"],
        "desc": "默认口径：先按未清偿金钱债务（本金+一般利息+费用-已冲抵费用）比例分配；仍有剩余时再按剩余加倍利息比例分段清偿。",
        "badge": "默认",
    },
    {
        "value": BASIS_KEY_TO_LABEL["principal"],
        "title": BASIS_KEY_TO_LABEL["principal"],
        "desc": "旧口径：仅按尚未清偿本金计算比例基数，仅在当事人另有约定时选用（复核会给出提示）。",
        "badge": "另行约定",
    },
    {
        "value": BASIS_KEY_TO_LABEL["total"],
        "title": BASIS_KEY_TO_LABEL["total"],
        "desc": "旧口径：把本金、一般利息、加倍利息等剩余总额合计作为比例基数，仅在当事人另有约定时选用（复核会给出提示）。",
        "badge": "另行约定",
    },
)

DEBTOR_TYPE_DESCRIPTIONS: dict[str, str] = {
    "自然人": "个人被执行人：财产不足清偿全部债务且符合法定条件时，可审查适用参与分配（R-01）；未进入参与分配等情形须结合程序审查核实。",
    "其他组织": "个体工商户、合伙企业等非法人组织：财产不足且符合法定条件时，可审查适用参与分配（R-01），具体须人工核实。",
    "企业法人": "公司等企业法人：原则上不适用参与分配（R-02）；如不移送破产或法院不受理破产，普通债权须核对查封/扣押/冻结先后顺序并人工核实。",
}

PRIORITY_DESCRIPTIONS: dict[str, str] = {
    "无优先权（普通债权）": "普通民事债权，没有抵押、质押等法定优先受偿权。",
    "抵押权": "对房产、车辆等特定抵押物享有优先受偿权（须关联具体标的物）。",
    "质押权": "对股权、存单、动产等质押物享有优先受偿权（须关联标的物）。",
    "留置权": "合法占有动产的留置权人就该动产优先受偿。",
    "建设工程价款优先权": "承包人就折价或拍卖工程价款享有优先受偿权。",
    "商品房消费者优先权": "符合法定条件的商品房消费者对房屋变价款的优先权利。",
    "税收优先权": "符合税收征管法规定的欠缴税款优先权。",
    "劳动报酬优先权": "职工工资等劳动报酬债权（须核对具体法律依据）。",
    "其他法定优先权": "其他法律明确规定的优先权，须在复核时说明依据。",
}


class PickerMixin:
    """通用弹窗选择与计算明细弹窗（由 ExecFundApp 组装）。"""

    def _picker_label(self, text: str = "", *, color=None, size: float = 11.5, bold: bool = False) -> Label:
        scale = max(1.0, float(getattr(self, "ui_scale", 1.0) or 1.0))
        scaled_size = min(size * scale, 19.5)
        lbl = Label(
            text=text,
            font_name=self.font_name,
            font_size=dp(scaled_size),
            bold=bold,
            color=color or self.c_text,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(6), dp(80)), None)))
        lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(20), ts[1] + dp(6))))
        return lbl

    # ---------- 通用单选弹窗（点选即自动回填，无需二次确认） ----------
    def open_option_picker(
        self,
        title: str,
        options: list[dict[str, Any]],
        *,
        current: str = "",
        subtitle: str = "",
        searchable: bool = False,
        on_pick: Callable[[str], None] | None = None,
    ) -> Popup:
        gap = getattr(self, "gap_sm", dp(6))
        in_h = getattr(self, "input_h", dp(46))
        btn_h = getattr(self, "btn_sm_h", dp(44))
        t_size = getattr(self, "fs_title", dp(16))
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=gap)
        if subtitle:
            box.add_widget(self._picker_label(subtitle, color=self.c_muted, size=11.5))
        use_search = searchable or len(options) >= 6
        search = FormInput(hint_text="输入关键词筛选…", size_hint_y=None, height=in_h) if use_search else None
        if search is not None:
            box.add_widget(search)
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
        grid = BoxLayout(orientation="vertical", size_hint_y=None, spacing=gap)
        grid.bind(minimum_height=grid.setter("height"))
        scroll.add_widget(grid)
        box.add_widget(scroll)
        close_btn = GhostButton(text="取消", height=btn_h)
        box.add_widget(close_btn)

        popup = Popup(title=title, content=box, size_hint=(0.96, 0.88), title_size=t_size)

        def _render(*_args) -> None:
            grid.clear_widgets()
            kw = (search.text.strip().lower() if search is not None else "")
            matched = []
            for opt in options:
                hay = f"{opt.get('title', '')} {opt.get('desc', '')} {opt.get('badge', '')} {opt.get('value', '')}".lower()
                if not kw or kw in hay:
                    matched.append(opt)
            if not matched:
                grid.add_widget(InfoRow(text="没有找到匹配项，请换个关键词试试。"))
                return
            for opt in matched:
                val = str(opt.get("value", ""))
                is_cur = val == current
                mark = "● " if is_cur else "○ "
                badge = f"  [{opt['badge']}]" if opt.get("badge") else ""
                desc = f"\n{opt['desc']}" if opt.get("desc") else ""
                btn = RowButton(text=f"{mark}{opt.get('title', val)}{badge}{desc}")
                if is_cur:
                    btn.fill_color = list(self.a_tint)

                def _choose(_b, chosen=val) -> None:
                    popup.dismiss()
                    if on_pick is not None:
                        on_pick(chosen)

                btn.bind(on_release=_choose)
                grid.add_widget(btn)

        if search is not None:
            search.bind(text=_render)
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        _render()
        popup.open()
        return popup

    # ---------- 案件与债权详情弹窗（无需跳页即可查看全部债权与余额） ----------
    def open_case_detail_popup(self, case_id: str) -> None:
        if self.controller is None:
            return
        case = self.controller.case(case_id)
        if case is None:
            self.toast("未找到该案件")
            return
        cutoff = self._quick_cutoff_date() if self.sm and self.sm.current == "quick_calc" else (self.controller.cutoff or date.today())
        lines = [
            f"执行案号：{case.case_no}",
            f"被执行人：{case.debtor or '（未填）'}（{DEBTOR_TYPE_LABELS.get(case.debtor_type, case.debtor_type)}）",
            f"执行法院：{case.court or '（未填）'}",
            f"执行依据：{case.judgment_no or '（未填）'}",
            f"查封/措施日：{case.measure_date.isoformat() if case.measure_date else '未填'}　更新时间：{case.updated_at or '—'}",
            "",
            f"包含债权（共 {len(case.claims)} 条）：",
        ]
        try:
            from ..core.settlement import compute_cases

            lpr = self.controller.repo.load_lpr()
            computed = compute_cases([case], cutoff, lpr)
        except Exception:
            computed = []
        if not case.claims:
            lines.append("  （尚未录入债权）")
        for idx, cl in enumerate(case.claims):
            prio = PRIORITY_LABELS.get(cl.priority.type, cl.priority.type)
            bal_text = ""
            if idx < len(computed):
                r = computed[idx]
                bal_text = (
                    f"\n    截至 {cutoff.isoformat()} 估算剩余：{format_money(r.total_outstanding)} 元"
                    f"（未还本金 {format_money(r.outstanding_principal)} · 利息 {format_money(r.general_interest + r.double_interest)}）"
                )
            lines.append(
                f"  {idx + 1}. {cl.creditor or '（未填债权人）'}｜本金 {format_money(cl.principal)} 元｜{prio}"
                + (f"（限额 {format_money(cl.priority.secured_amount)} 元）" if cl.priority.secured_amount else "")
                + (f"｜起算 {cl.interest_start.isoformat()}" if cl.interest_start else "")
                + (f"｜已录入清偿 {len(cl.payments)} 笔" if cl.payments else "")
                + bal_text
            )
        self._text_popup("案件与债权详情", "\n".join(lines))

    # ---------- 快速计算：被执行人弹窗选择 ----------
    def open_quick_debtor_picker(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        cutoff = self._quick_cutoff_date()
        options_data = self.controller.quick_debtor_options(cutoff=cutoff)
        if not options_data:
            self.toast("本机暂无已有案件，请先添加案件")
            return
        cur_debtor = self._quick_selected_debtor()
        opts = []
        for item in options_data:
            opts.append(
                {
                    "value": item["debtor"],
                    "title": item["debtor"],
                    "desc": f"{item['case_count']} 个案件 / {item['claim_count']} 笔债权 · 剩余约 {item['balance']} 元",
                    "badge": "含优先权" if item["has_priority"] else "可快速算",
                }
            )

        def _picked(debtor: str) -> None:
            self._quick_custom_case_ids = None
            self.refresh_quick_cases(preferred_debtor=debtor)
            self._schedule_quick_auto_calc(delay=0.05)

        self.open_option_picker(
            "选择被执行人（自动读取案件）",
            opts,
            current=cur_debtor,
            subtitle="点选后自动读取该被执行人的已有案件与余额；也可再点「选择案件」单独勾选。",
            searchable=True,
            on_pick=_picked,
        )

    # ---------- 快速计算：案件多选弹窗（支持搜索 + 看详情 + 明确勾选不盲目合并） ----------
    def open_quick_case_picker(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        cutoff = self._quick_cutoff_date()
        cur_debtor = self._quick_selected_debtor()
        all_rows = self.controller.candidate_cases(debtor="", keyword="")
        if not all_rows:
            self.toast("本机暂无已有案件，请先点「新增 / 管理案件」添加")
            return

        current_ids = set(getattr(self, "_quick_active_case_ids", []) or [])
        state: dict[str, Any] = {"selected": set(current_ids), "only_current_debtor": bool(cur_debtor)}

        gap = getattr(self, "gap_sm", dp(6))
        in_h = getattr(self, "input_h", dp(46))
        btn_h = getattr(self, "btn_sm_h", dp(44))
        t_size = getattr(self, "fs_title", dp(16))
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=gap)
        box.add_widget(
            self._picker_label(
                "勾选本次要参与分配的案件（不会因同时录入就自动合并，不同被执行人不能直接混算）。点右侧「详情」可看每笔债权与余额。",
                color=self.c_muted,
                size=11.5,
            )
        )
        search = FormInput(hint_text="搜索案号 / 申请执行人 / 被执行人", size_hint_y=None, height=in_h)
        scope_btn = GhostButton(
            text=f"当前筛选：仅看「{cur_debtor}」（点此看全部案件）" if cur_debtor else "当前显示：全部已有案件",
            height=btn_h,
        )
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
        grid = BoxLayout(orientation="vertical", size_hint_y=None, spacing=gap)
        grid.bind(minimum_height=grid.setter("height"))
        scroll.add_widget(grid)
        msg = self._picker_label("", color=self.c_warn, size=11.5)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=gap)
        ok_btn = PrimaryButton(text="应用已选案件", height=btn_h)
        close_btn = GhostButton(text="取消", height=btn_h, size_hint_x=None, width=dp(96) if getattr(self, "elder_mode", False) else dp(84))
        btns.add_widget(ok_btn)
        btns.add_widget(close_btn)

        box.add_widget(search)
        if cur_debtor:
            box.add_widget(scope_btn)
        box.add_widget(scroll)
        box.add_widget(msg)
        box.add_widget(btns)
        popup = Popup(title="选择参与本次核算的案件", content=box, size_hint=(0.96, 0.92), title_size=t_size)

        def _update_msg() -> None:
            ids = sorted(state["selected"])
            ok_btn.text = f"应用已选（{len(ids)} 案）" if ids else "请至少勾选 1 个案件"
            debtors = sorted(
                {
                    (self.controller.case(cid).debtor or "").strip()
                    for cid in ids
                    if self.controller.case(cid) is not None and (self.controller.case(cid).debtor or "").strip()
                }
            )
            notes: list[str] = []
            if len(debtors) > 1:
                notes.append(f"已选案件涉及多个被执行人（{'、'.join(debtors)}），不能直接混合分配，应用后将提示转入完整计算。")
            warn = self.controller.same_name_warning(ids)
            if warn:
                notes.append(warn)
            msg.text = "\n".join(notes)

        def _render(*_args) -> None:
            grid.clear_widgets()
            kw = search.text.strip()
            debtor_filter = cur_debtor if (state["only_current_debtor"] and not kw) else ""
            rows = self.controller.candidate_cases(debtor=debtor_filter, keyword=kw)
            if not rows:
                grid.add_widget(InfoRow(text="没有符合条件的案件，可清空搜索词或切换查看全部案件。"))
                _update_msg()
                return
            det_w = dp(76) if getattr(self, "elder_mode", False) else dp(60)
            for row in rows:
                cid = row["id"]
                case_obj = self.controller.case(cid)
                has_prio = bool(case_obj and any(not cl.priority.is_none for cl in case_obj.claims))
                mark = "☑" if cid in state["selected"] else "☐"
                prio_tag = " [优先权]" if has_prio else ""
                line = BoxLayout(size_hint_y=None, spacing=gap)
                pick_btn = RowButton(
                    text=(
                        f"{mark} {row['case_no']} · {row['debtor'] or '未填被执行人'}{prio_tag}\n"
                        f"债权人：{row['creditors']}｜余额约 {row['balance']} 元"
                    )
                )
                detail_btn = GhostButton(text="详情", size_hint_x=None, width=det_w, height=btn_h)
                line.height = max(dp(58), btn_h, pick_btn.height)
                pick_btn.bind(height=lambda w, h, ln=line, bh=btn_h: setattr(ln, "height", max(dp(56), bh, h)))

                def _toggle(_b, target_id=cid) -> None:
                    if target_id in state["selected"]:
                        state["selected"].discard(target_id)
                    else:
                        state["selected"].add(target_id)
                    _render()

                pick_btn.bind(on_release=_toggle)
                detail_btn.bind(on_release=lambda _b, target_id=cid: self.open_case_detail_popup(target_id))
                line.add_widget(pick_btn)
                line.add_widget(detail_btn)
                grid.add_widget(line)
            _update_msg()

        def _toggle_scope(*_args) -> None:
            state["only_current_debtor"] = not state["only_current_debtor"]
            scope_btn.text = (
                f"当前筛选：仅看「{cur_debtor}」（点此看全部案件）"
                if state["only_current_debtor"]
                else "当前显示：全部已有案件（点此仅看当前被执行人）"
            )
            _render()

        def _apply(*_args) -> None:
            ids = sorted(state["selected"])
            if not ids:
                msg.text = "请至少勾选 1 个案件。"
                return
            popup.dismiss()
            self.apply_quick_selected_cases(ids)

        search.bind(text=_render)
        scope_btn.bind(on_release=_toggle_scope)
        ok_btn.bind(on_release=_apply)
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        _render()
        popup.open()

    # ---------- 结构化复杂风险四要素格式化 ----------
    @staticmethod
    def format_complex_issues(issues: list[dict[str, str]], *, header: str = "") -> str:
        """按「发现问题 / 为何不能直接计算 / 需要核实 / 下一步操作」四要素清晰呈现复杂风险。"""
        if not issues:
            return ""
        blocks: list[str] = []
        if header:
            blocks.append(header)
        for idx, item in enumerate(issues, start=1):
            prefix = f"（{idx}）" if len(issues) > 1 else ""
            blocks.append(
                f"{prefix}【发现问题】{item.get('problem', '')}\n"
                f"【为何不能直接计算】{item.get('why', '')}\n"
                f"【需要核实】{item.get('verify', '')}\n"
                f"【下一步操作】{item.get('next_step', '')}"
            )
        return "\n\n".join(blocks)

    # ---------- 规则适用前置条件状态与核实弹窗 ----------
    def _default_rule_prereqs(self) -> dict[str, Any]:
        return {
            "enforcement_basis_verified": False,
            "participation_conditions_verified": False,
            "security_interest_status": "unknown",
            "bankruptcy_transfer_status": "unknown",
            "measure_dates_verified": False,
            "same_debtor_verified": None,
            "no_participation_verified": False,
        }

    def _current_rule_prereqs(self, scope: str = "quick") -> dict[str, Any]:
        attr = "_quick_rule_prereqs" if scope == "quick" else "_fund_rule_prereqs"
        stored = getattr(self, attr, None)
        if not isinstance(stored, dict):
            stored = self._default_rule_prereqs()
            setattr(self, attr, stored)
        part_attr = "_quick_part_status" if scope == "quick" else "_fund_part_status"
        return {
            "participation_status": getattr(self, part_attr, "unknown"),
            "participation_conditions_verified": bool(stored.get("participation_conditions_verified", False)),
            "enforcement_basis_verified": bool(stored.get("enforcement_basis_verified", False)),
            "security_interest_status": stored.get("security_interest_status", "unknown"),
            "bankruptcy_transfer_status": stored.get("bankruptcy_transfer_status", "unknown"),
            "measure_dates_verified": bool(stored.get("measure_dates_verified", False)),
            "same_debtor_verified": stored.get("same_debtor_verified", None),
            "no_participation_verified": bool(stored.get("no_participation_verified", False)),
        }

    def _reset_rule_prereqs(self, scope: str = "quick") -> None:
        attr = "_quick_rule_prereqs" if scope == "quick" else "_fund_rule_prereqs"
        setattr(self, attr, self._default_rule_prereqs())

    def set_rule_prerequisites(self, scope: str = "quick", **updates: Any) -> dict[str, Any]:
        """更新规则前置核实状态并刷新对应页面引导（未核实项保持保守默认，绝不自动推定）。"""
        attr = "_quick_rule_prereqs" if scope == "quick" else "_fund_rule_prereqs"
        stored = getattr(self, attr, None)
        if not isinstance(stored, dict):
            stored = self._default_rule_prereqs()
            setattr(self, attr, stored)
        for key in (
            "enforcement_basis_verified",
            "participation_conditions_verified",
            "security_interest_status",
            "bankruptcy_transfer_status",
            "measure_dates_verified",
            "same_debtor_verified",
            "no_participation_verified",
        ):
            if key in updates:
                stored[key] = updates[key]
        if "participation_status" in updates:
            if scope == "quick":
                self._quick_part_status = updates["participation_status"]
            else:
                self._fund_part_status = updates["participation_status"]
        # 同步破产移送区分状态到任务关键事实，防止状态矛盾
        if self.controller and self.controller.task:
            if updates.get("bankruptcy_accepted") in ("yes", "no", "unknown"):
                self.controller.set_key_fact("bankruptcy_accepted", updates["bankruptcy_accepted"])
            elif "bankruptcy_transfer_status" in updates:
                bk_val = updates["bankruptcy_transfer_status"]
                if bk_val == "bankruptcy_accepted":
                    self.controller.set_key_fact("bankruptcy_accepted", "yes")
                elif bk_val in ("parties_refused", "court_declined"):
                    self.controller.set_key_fact("bankruptcy_accepted", "no")
                else:
                    self.controller.set_key_fact("bankruptcy_accepted", "unknown")
        if scope == "quick" and self.sm and self.sm.has_screen("quick_calc") and self.controller:
            active_ids = set(getattr(self, "_quick_active_case_ids", []) or [])
            cases = [c for c in self.controller.cases if c.id in active_ids]
            assess = self._sync_quick_mode_guidance(cases)
            self._schedule_quick_auto_calc(delay=0.05)
            return assess
        if scope != "quick" and self.sm and self.sm.has_screen("task_fund") and self.controller:
            return self._sync_fund_mode_guide()
        return {}

    def open_rule_prereq_popup(self, scope: str = "quick") -> None:
        """打开规则适用前置条件核实弹窗（覆盖生效法律文书效力、同一主体、担保物权、破产移送四态、措施日期与参与分配核查）。"""
        if not self.require_login() or self.controller is None:
            return
        from .ui_base import ChoicePill

        if scope == "quick":
            active_ids = set(getattr(self, "_quick_active_case_ids", []) or [])
            cases = [c for c in self.controller.cases if c.id in active_ids]
        else:
            cases = self.controller.task_cases()

        prereqs = self._current_rule_prereqs(scope)
        assess = self.controller.assess_distribution_options(cases=cases, **prereqs)
        is_corp = "legal_person" in assess.get("debtor_types", [])
        state: dict[str, Any] = {
            "enforcement_basis_verified": bool(prereqs["enforcement_basis_verified"]),
            "participation_conditions_verified": bool(prereqs["participation_conditions_verified"]),
            "security_interest_status": prereqs["security_interest_status"],
            "bankruptcy_transfer_status": prereqs["bankruptcy_transfer_status"],
            "measure_dates_verified": bool(prereqs["measure_dates_verified"]),
            "same_debtor_verified": bool(prereqs["same_debtor_verified"]) if prereqs["same_debtor_verified"] is not None else False,
            "no_participation_verified": bool(prereqs["no_participation_verified"]),
        }

        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(6))
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
        content = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(8))
        content.bind(minimum_height=content.setter("height"))
        scroll.add_widget(content)

        content.add_widget(InfoRow(text=f"当前识别：{assess['summary']}"))
        if assess.get("missing_prerequisites"):
            content.add_widget(
                InfoRow(
                    text="尚待核实条件：\n" + "\n".join(f"· {m}" for m in assess["missing_prerequisites"])
                )
            )

        pill_h = max(dp(42), self.pill_h)
        btn_h = max(dp(44), self.btn_sm_h)

        def _add_choice_group(title: str, key: str, options: list[tuple[Any, str]], *, per_row: int = 3) -> None:
            content.add_widget(self._picker_label(title, bold=True, size=12))
            pills: list[tuple[Any, ChoicePill]] = []

            def _select(val: Any) -> None:
                state[key] = val
                for v, p in pills:
                    p.active = v == val

            for i in range(0, len(options), per_row):
                row = BoxLayout(size_hint_y=None, height=pill_h, spacing=self.gap_sm)
                for val, cap in options[i : i + per_row]:
                    pill = ChoicePill(text=cap, active=(state[key] == val), height=pill_h)
                    pill.bind(on_release=lambda _b, v=val: _select(v))
                    pills.append((val, pill))
                    row.add_widget(pill)
                content.add_widget(row)

        _add_choice_group(
            "1. 各案生效法律文书及强制执行效力是否已核实？（非仅核对编号）",
            "enforcement_basis_verified",
            [(True, "已核实生效及执行效力"), (False, "未核实")],
            per_row=2,
        )
        if assess.get("case_count", 0) > 1:
            _add_choice_group(
                "2. 各案是否确属同一被执行人？（核对身份证号/统一社会信用代码）",
                "same_debtor_verified",
                [(True, "已核实同一主体"), (False, "未核实")],
                per_row=2,
            )
        _add_choice_group(
            "3. 执行标的物是否存在抵押、质押等担保物权？",
            "security_interest_status",
            [("no", "已核实无担保"), ("yes", "存在担保物权"), ("unknown", "不清楚")],
            per_row=3,
        )
        if is_corp:
            _add_choice_group(
                "4. 破产移送与受理状态（《民诉法解释》第514条）",
                "bankruptcy_transfer_status",
                [
                    ("parties_refused", "当事人不同意移送"),
                    ("court_declined", "住所地法院不受理"),
                    ("bankruptcy_accepted", "已受理破产"),
                    ("unknown", "未知／待核实"),
                ],
                per_row=2,
            )
            _add_choice_group(
                "5. 各案查封/扣押/冻结措施日期是否已核实准确？",
                "measure_dates_verified",
                [(True, "已核实准确"), (False, "未核实")],
                per_row=2,
            )
        elif prereqs["participation_status"] == "yes":
            _add_choice_group(
                "4. 是否已逐项核实参与分配法定条件？（财产不足且在执行终结前申请）",
                "participation_conditions_verified",
                [(True, "已核实符合条件"), (False, "未核实")],
                per_row=2,
            )
        elif prereqs["participation_status"] == "no":
            _add_choice_group(
                "4. 是否已人工核实确不适用参与分配？（无合格参与分配申请）",
                "no_participation_verified",
                [(True, "已核实确不适用"), (False, "未核实")],
                per_row=2,
            )
            _add_choice_group(
                "5. 各案查封/扣押/冻结措施日期是否已核实准确？",
                "measure_dates_verified",
                [(True, "已核实准确"), (False, "未核实")],
                per_row=2,
            )

        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        save_btn = PrimaryButton(text="保存核实状态并重算", height=btn_h)
        close_btn = GhostButton(text="关闭", height=btn_h, size_hint_x=None, width=dp(92) if self.elder_mode else dp(84))
        btns.add_widget(save_btn)
        btns.add_widget(close_btn)
        box.add_widget(scroll)
        box.add_widget(btns)
        popup = Popup(title="核实分配适用前提（不自动下结论）", content=box, size_hint=(0.96, 0.92), title_size=self.fs_title)

        def _save(*_args) -> None:
            popup.dismiss()
            res = self.set_rule_prerequisites(scope=scope, **state)
            if res.get("auto_determined"):
                self.toast(f"前提已核实：{res.get('rule_ref', '')}")
            else:
                self.toast("仍有未核实前置条件，暂保持待核实草稿状态")

        save_btn.bind(on_release=_save)
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def _open_guided_mode_picker(
        self,
        *,
        cases: list,
        current_label: str,
        scope: str,
        on_pick: Callable[[str], None],
        allow_override: bool = False,
    ) -> None:
        """先识别案件类型、文书份数、主体类型、担保物权、破产移送与参与分配条件，再决定提供适用选项或提示人工核实。

        不允许在缺少适用条件判断时让用户随意自选法定清偿顺序。
        """
        prereqs = self._current_rule_prereqs(scope)
        assess = self.controller.assess_distribution_options(cases=cases, **prereqs)
        mode_to_label = {
            "proportional": "按债权比例分配",
            "sequential": "按执行措施先后顺序受偿",
        }
        allowed_labels = {mode_to_label[m] for m in assess["allowed_modes"] if m in mode_to_label}

        # 适用条件不明确时：禁止随意选择法定清偿顺序，弹出明确的人工核实提示并提供前置核实入口
        if not allowed_labels:
            btn_h = max(dp(44), self.btn_sm_h)
            box = BoxLayout(orientation="vertical", padding=dp(12), spacing=self.gap_sm)
            scroll = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
            body = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
            body.bind(minimum_height=body.setter("height"))
            scroll.add_widget(body)
            lines = [
                f"识别结果：{assess['summary']}",
                f"参考依据：{assess.get('rule_ref') or '须人工核实'}",
                f"暂不提供自选顺序原因：{assess['lock_reason']}",
            ]
            body.add_widget(InfoRow(text="\n".join(lines)))
            if assess.get("missing_prerequisites"):
                body.add_widget(
                    InfoRow(
                        text="尚待核实条件：\n" + "\n".join(f"· {m}" for m in assess["missing_prerequisites"])
                    )
                )
            elif assess.get("verify_hint"):
                body.add_widget(InfoRow(text=f"核实指引：{assess['verify_hint']}"))
            body.add_widget(
                InfoRow(text="说明：条件不全时不自动确定法定分配方式，但仍可先生成带「草稿／待核实」标记的试算草稿供参考。")
            )
            btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
            popup = Popup(title="适用分配条件待核实（不自动下结论）", content=box, size_hint=(0.95, 0.88), title_size=self.fs_title)
            if assess.get("needs_prereq_check") and not assess.get("is_same_judgment_multi_creditor"):
                prereq_btn = PrimaryButton(text="去核实前置条件", height=btn_h)
                prereq_btn.bind(on_release=lambda *_: (popup.dismiss(), self.open_rule_prereq_popup(scope=scope)))
                btns.add_widget(prereq_btn)
            close_btn = GhostButton(text="关闭", height=btn_h)
            close_btn.bind(on_release=lambda *_: popup.dismiss())
            btns.add_widget(close_btn)
            box.add_widget(scroll)
            box.add_widget(btns)
            popup.open()
            return

        # 已识别出唯一适用模式时：仅展示符合已识别条件的选项，不提供与主体/程序条件冲突的随意切换
        filtered = [opt for opt in MODE_OPTIONS if opt["value"] in allowed_labels]
        subtitle_parts = [f"已识别条件：{assess['summary']}"]
        if assess.get("rule_ref"):
            subtitle_parts.append(f"参考规则：{assess['rule_ref']}")
        if assess.get("verify_hint"):
            subtitle_parts.append(f"核实提醒：{assess['verify_hint']}")
        if not allow_override and assess.get("lock_reason"):
            subtitle_parts.append(f"说明：{assess['lock_reason']}")

        self.open_option_picker(
            "当前适用的分配计算方式",
            filtered,
            current=current_label,
            subtitle="\n".join(subtitle_parts),
            on_pick=on_pick,
        )

    # ---------- 快速计算：分配方式 & 分配基数弹窗 ----------
    def open_quick_mode_picker(self) -> None:
        if not self.require_login() or self.sm is None or not self.sm.has_screen("quick_calc"):
            return
        screen = self.sm.get_screen("quick_calc")
        active_ids = list(getattr(self, "_quick_active_case_ids", []) or [])
        cases = [c for c in self.controller.cases if c.id in set(active_ids)] if active_ids else []

        def _picked(val: str) -> None:
            screen.ids.quick_mode.text = val
            self._schedule_quick_auto_calc(delay=0.05)

        self._open_guided_mode_picker(
            cases=cases,
            current_label=screen.ids.quick_mode.text,
            scope="quick",
            on_pick=_picked,
            allow_override=False,
        )

    def open_quick_basis_picker(self) -> None:
        if self.sm is None or not self.sm.has_screen("quick_calc"):
            return
        screen = self.sm.get_screen("quick_calc")

        def _picked(val: str) -> None:
            screen.ids.quick_basis.text = val
            self._schedule_quick_auto_calc(delay=0.05)

        self.open_option_picker(
            "选择分配基数",
            list(BASIS_OPTIONS),
            current=screen.ids.quick_basis.text,
            subtitle="仅影响按比例试算时的基数口径，须结合生效文书及本地法院规范核对。",
            on_pick=_picked,
        )

    # ---------- 完整计算：弹窗选择（被执行人 / 分配方式 / 基数 / 费用案号 / 主体类型 / 优先权） ----------
    def open_task_debtor_picker(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        options_data = self.controller.quick_debtor_options()
        if not options_data:
            self.toast("本机暂无历史被执行人，直接输入即可")
            return
        screen = self.sm.get_screen("task_new")
        opts = [
            {
                "value": item["debtor"],
                "title": item["debtor"],
                "desc": f"已有 {item['case_count']} 案 / {item['claim_count']} 债权，余额约 {item['balance']} 元",
                "badge": "含优先权" if item["has_priority"] else "",
            }
            for item in options_data
        ]

        def _picked(debtor: str) -> None:
            screen.ids.debtor.text = debtor
            if not screen.ids.name.text.strip():
                today = date.today()
                screen.ids.name.text = f"{today.year}年{today.month}月{debtor}执行款分配"
            self.toast(f"已回填被执行人：{debtor}")

        self.open_option_picker(
            "从已有被执行人选择",
            opts,
            current=screen.ids.debtor.text.strip(),
            subtitle="点选后自动填入被执行人与建议任务名；第 2 步可逐一勾选该被执行人的案件。",
            searchable=True,
            on_pick=_picked,
        )

    def open_fund_mode_picker(self) -> None:
        if not self.require_login() or self.sm is None or not self.sm.has_screen("task_fund"):
            return
        screen = self.sm.get_screen("task_fund")
        cases = self.controller.task_cases()

        def _picked(val: str) -> None:
            screen.ids.fund_mode.text = val
            self.on_mode_change(val)

        self._open_guided_mode_picker(
            cases=cases,
            current_label=screen.ids.fund_mode.text,
            scope="full",
            on_pick=_picked,
            allow_override=False,
        )

    def open_fund_basis_picker(self) -> None:
        if self.sm is None or not self.sm.has_screen("task_fund"):
            return
        screen = self.sm.get_screen("task_fund")
        self.open_option_picker(
            "选择分配基数",
            list(BASIS_OPTIONS),
            current=screen.ids.fund_basis.text,
            subtitle="按比例试算时的基数口径，须结合具体案件事实与法院口径核对。",
            on_pick=lambda val: setattr(screen.ids.fund_basis, "text", val),
        )

    def open_fee_case_picker(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        cases = self.controller.task_cases()
        screen = self.sm.get_screen("task_fund")
        opts = [
            {
                "value": "",
                "title": "不指定（全体共同承担）",
                "desc": "执行费用从本次可分配款中统一先行扣除，不单独冲抵某个案件。",
                "badge": "默认",
            }
        ]
        for c in cases:
            creds = "、".join(cl.creditor for cl in c.claims if cl.creditor) or "未录债权人"
            opts.append(
                {
                    "value": c.case_no,
                    "title": c.case_no,
                    "desc": f"被执行人：{c.debtor or '未填'}｜债权人：{creds}",
                }
            )
        self.open_option_picker(
            "选择费用所属案号",
            opts,
            current=screen.ids.fee_case_no.text.strip(),
            subtitle="如某笔费用仅由单个案件承担，点选对应案号即可自动回填。",
            searchable=len(opts) >= 5,
            on_pick=lambda val: setattr(screen.ids.fee_case_no, "text", val),
        )

    def open_debtor_type_picker(self) -> None:
        if self.sm is None or not self.sm.has_screen("case_edit"):
            return
        screen = self.sm.get_screen("case_edit")
        opts = [
            {"value": label, "title": label, "desc": DEBTOR_TYPE_DESCRIPTIONS.get(label, "")}
            for label in self.debtor_display
        ]
        self.open_option_picker(
            "选择被执行人主体类型",
            opts,
            current=screen.ids.debtor_type.text,
            subtitle="主体类型直接影响参与分配与顺序受偿的规则提示，请按营业执照或身份信息如实选择。",
            on_pick=lambda val: setattr(screen.ids.debtor_type, "text", val),
        )

    def open_priority_type_picker(self) -> None:
        if self.sm is None or not self.sm.has_screen("claim_edit"):
            return
        screen = self.sm.get_screen("claim_edit")
        opts = [
            {"value": label, "title": label, "desc": PRIORITY_DESCRIPTIONS.get(label, "")}
            for label in self.priority_display
        ]
        self.open_option_picker(
            "选择优先权类型",
            opts,
            current=screen.ids.priority_type.text,
            subtitle="有生效法律文书或登记确认的优先权才选择；不确定时先选普通债权并在复核时人工核实。",
            searchable=True,
            on_pick=lambda val: setattr(screen.ids.priority_type, "text", val),
        )

    def open_priority_asset_picker(self) -> None:
        if self.sm is None or not self.sm.has_screen("claim_edit"):
            return
        screen = self.sm.get_screen("claim_edit")
        opts = [
            {
                "value": label,
                "title": label,
                "desc": "不绑定具体房产/车辆等标的物（普通债权选此项）。"
                if label == "未关联标的物"
                else "该优先权仅就所选标的物处置净额优先受偿。",
            }
            for label in self.priority_asset_display
        ]
        self.open_option_picker(
            "选择优先权对应的执行标的物",
            opts,
            current=screen.ids.priority_asset.text,
            subtitle="优先权须关联具体执行标的物，不能自动扩大到其他财产。",
            searchable=len(opts) >= 5,
            on_pick=lambda val: setattr(screen.ids.priority_asset, "text", val),
        )

    # ---------- 详细计算过程弹窗（默认主界面简洁，点此看完整专业过程） ----------
    def open_calc_process_popup(self) -> None:
        if not self.require_login() or self.controller is None or self.controller.workflow is None:
            self.toast("尚未完成计算，请先计算分配结果")
            return
        wf = self.controller.workflow
        dist = wf.distribution
        rows = self.controller.result_rows()
        d_rows = self.controller.distribution_rows()

        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(6))
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
        content = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(6))
        content.bind(minimum_height=content.setter("height"))
        scroll.add_widget(content)

        # 1) 资金来源与闭合摘要
        if dist is not None:
            rec = dist.reconciliation if isinstance(dist.reconciliation, dict) else {}
            closed_ok = self._is_distribution_closed(dist)
            summary_lines = [
                f"分配方式：{self._plain_distribution_basis()}",
                f"本次可分配总额：{format_money(dist.distributable)} 元",
                f"已分配合计：{format_money(dist.allocated_total)} 元｜未分配余额：{format_money(dist.unallocated)} 元",
                f"整体清偿比例：{dist.settle_ratio_percent or '—'}｜金额闭合：{'通过（差额 0.00）' if closed_ok else '异常，请核对'}",
            ]
            if rec:
                common_g = rec.get("common_gross", str(dist.request.amount))
                asset_g = rec.get("asset_gross", "0")
                fee_d = rec.get("fee_deducted", str(dist.fee_deducted))
                asset_exp = rec.get("asset_expenses", "0")
                summary_lines.append(
                    f"资金拆解：普通到账 {format_money(common_g)} 元 · 标的物处置 {format_money(asset_g)} 元"
                    f" · 扣除费用 {format_money(Decimal(str(fee_d or '0')) + Decimal(str(asset_exp or '0')))} 元"
                )
                unk = Decimal(str(rec.get("unknown_funds", "0") or "0"))
                if unk > Decimal("0"):
                    summary_lines.append(f"来源不明款项：{format_money(unk)} 元（不参与分配）")
            content.add_widget(InfoRow(text="\n".join(summary_lines)))

        # 2) 适用规则依据
        rule_tasks = self.controller.rule_tasks()
        if rule_tasks:
            rule_lines = ["适用规则与依据："]
            for rt in rule_tasks[:6]:
                status_tag = "【无法自动确定】" if rt.get("status") == "undetermined" else "【适用】"
                rule_lines.append(f"· {status_tag}{rt.get('title', '')}（{rt.get('basis', '')}）")
            content.add_widget(InfoRow(text="\n".join(rule_lines)))

        # 3) 逐笔债权完整计算数据（点击任意条可继续看逐段计息明细）
        content.add_widget(
            self._picker_label("各债权详细计算明细（点任意一条可查看逐段计息与清偿抵充过程）：", bold=True, size=12)
        )
        for idx, row in enumerate(rows):
            d = d_rows[idx] if idx < len(d_rows) else None
            if d is not None:
                try:
                    out_val = Decimal(str(row.outstanding).replace(",", ""))
                    alloc_val = Decimal(str(d.total).replace(",", ""))
                    pct = f"{(alloc_val * Decimal('100') / out_val):.2f}%" if out_val > 0 else "—"
                except Exception:
                    pct = "—"
                alloc_part = f"\n本次分配 {d.total} 元（清偿 {pct}）｜分配后剩余 {d.remaining_after} 元"
            else:
                alloc_part = ""
            btn = RowButton(
                text=(
                    f"{row.case_no} / {row.creditor}（{row.priority}）\n"
                    f"未还本金 {row.principal}｜一般利息 {row.general_interest}｜加倍利息 {row.double_interest}\n"
                    f"已清偿 {row.paid}｜分配前剩余债权 {row.outstanding}{alloc_part}\n"
                    "点击查看逐段计息与清偿抵充明细 →"
                )
            )
            btn.bind(on_release=lambda _b, i=idx: self.show_claim_detail(i))
            content.add_widget(btn)

        close_btn = GhostButton(text="关闭", height=max(dp(44), self.btn_sm_h))
        box.add_widget(scroll)
        box.add_widget(close_btn)
        popup = Popup(title="详细计算过程", content=box, size_hint=(0.96, 0.92), title_size=self.fs_title)
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    @staticmethod
    def _is_distribution_closed(dist) -> bool:
        rec = getattr(dist, "reconciliation", None)
        if isinstance(rec, dict) and "delta" in rec:
            try:
                return Decimal(str(rec.get("delta") or "0")) == Decimal("0")
            except Exception:
                return False
        return dist.allocated_total + dist.unallocated == dist.distributable

    def _plain_distribution_basis(self) -> str:
        """把当前任务/快照的分配方式与基数翻译成通俗依据说明。"""
        task = self.controller.task if self.controller is not None else None
        if task is None:
            return "按现有核心分配规则"
        mode_text = "按执行措施先后顺序受偿" if task.mode == "sequential" else "按债权比例分配"
        basis_text = basis_label_from_key(task.basis)
        asset_note = "（标的物/多主体分别核算，优先权就对应标的物先行受偿）" if self.controller.is_asset_mode() else ""
        if task.mode == "sequential":
            return f"{mode_text}{asset_note}"
        return f"{mode_text} · 基数：{basis_text}{asset_note}"

    def _build_result_risk_summary(self) -> tuple[str, str]:
        """汇总当前核算结果中需要醒目提醒的风险/未核实事项；无异常时返回空串。

        Returns:
            (level, text) 其中 level 为 "danger" / "warn" / ""。
        """
        if self.controller is None or self.controller.workflow is None:
            return ("", "")
        wf = self.controller.workflow
        dist = wf.distribution
        review = wf.review
        alerts: list[str] = []
        severe = False

        # 1) 金额闭合或计算错误
        if dist is None:
            alerts.append("尚未生成分配结果，请先核对到位款项与费用。")
            severe = True
        else:
            if not self._is_distribution_closed(dist):
                alerts.append("【计算异常】资金闭合校验未通过，请暂停使用该结果并核对各项金额。")
                severe = True

        # 2) 无法自动确定适用规则 → 明确提示暂停自动确定
        rule_tasks = self.controller.rule_tasks()
        undetermined = [t for t in rule_tasks if t.get("status") == "undetermined"]
        if undetermined:
            titles = "、".join(t.get("title", "") for t in undetermined[:3])
            alerts.append(f"【规则未确定·暂停自动确认】存在无法自动确定的规则（{titles}），须人工核实后再确定分配方案。")
            severe = True

        # 2b) 分配适用前提尚未核实（如多份文书/同一主体/担保物权/破产移送/参与分配条件未明确）
        scope = "quick" if (self.controller.task is not None and self.controller.task.entry_mode == "quick") else "full"
        prereqs = self._current_rule_prereqs(scope)
        assess = self.controller.assess_distribution_options(**prereqs)
        if assess.get("status") == "undetermined" and assess.get("verify_hint"):
            alerts.append(f"【适用条件未核实·已拦截自动确定】{assess['verify_hint']}")

        # 3) 特殊优先权提醒
        prio_cases = [r.case_no for r in self.controller.result_rows() if r.priority and "普通" not in r.priority]
        if prio_cases:
            alerts.append(f"【优先权提醒】涉及优先受偿债权（{len(prio_cases)} 笔），须核对对应标的物、顺位及限额。")

        # 4) 未核实资金与未核实法律事实
        blockers = list(review.blockers) if review is not None else []
        blocker_codes = {b.code for b in blockers}
        if "FUND_SOURCE_UNVERIFIED" in blocker_codes:
            alerts.append("【资金未核实】到账资金尚未人工核实，当前仅作草稿参考，核实后方可正式导出。")
        unknown_facts = [item["label"] for item in self.controller.facts_rows() if item["value"] == "unknown"]
        if unknown_facts:
            alerts.append(f"【待核实事实】{'、'.join(unknown_facts)} 尚为「不清楚/未核实」，系统不会自动当作「没有」。")
        errors = list(review.errors) if review is not None else []
        if errors:
            alerts.append(f"【存在 {len(errors)} 项数据/计算错误】{errors[0].title}")
            severe = True

        if not alerts:
            return ("", "")
        return ("danger" if severe else "warn", "\n".join(alerts))
