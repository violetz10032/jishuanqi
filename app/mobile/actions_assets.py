"""候选案件勾选、执行标的物录入、多被执行人责任关系录入的交互逻辑。

设计要点（对应第二阶段任务书）：
1. 同一被执行人的案件只作为「候选」列出，由承办人查看案号、被执行人、申请执行人、
   债权余额和更新时间后逐一勾选，不自动全部纳入；
2. 勾选多个同名被执行人的案件时提示核实是否同一主体；
3. 标的物逐项录入（名称、类型、归属、成交/到账金额、处置费用、剩余款项处理），
   保存不等于核对：必须点「确认标的物已核对」并填写核对人；
4. 多被执行人责任关系由承办人根据执行依据录入并逐项核对确认。
"""

from __future__ import annotations

from decimal import Decimal

from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView

from ..core.models import (
    ASSET_OTHER,
    ASSET_OWNER_DEBTOR,
    ASSET_OWNER_LABELS,
    ASSET_STATUS_LABELS,
    ASSET_STATUS_RECEIVED,
    ASSET_STATUS_UNKNOWN,
    ASSET_TYPE_LABELS,
    FUND_SOURCE_COMMON,
    FUND_SOURCE_LABELS,
    FUND_SOURCE_UNKNOWN,
    LIABILITY_GUARANTEE,
    LIABILITY_JOINT,
    LIABILITY_JOINT_SEVERAL,
    LIABILITY_LABELS,
    LIABILITY_SOLE,
    LIABILITY_UNKNOWN,
    AssetExpense,
)
from .ui_base import AppPopup as Popup, DangerButton, FormInput, FormSpinner, GhostButton, InfoRow, MoneyInput, PrimaryButton, RowButton
from .ui_util import parse_date, parse_money

POLICY_LABELS = ["未确认（暂不分配）", "并入普通分配资金池", "不并入（另行处理）"]
POLICY_VALUES: list[bool | None] = [None, True, False]
SHARE_CONFIRM_LABELS = ["未人工核实确认", "已人工核实确认"]


class AssetsMixin:
    """由 ExecFundApp 组装。"""

    # ---------- 通用小部件 ----------
    def _msg_label(self, text: str = "", *, color=None, size: float = 11.5) -> Label:
        scale = max(1.0, float(getattr(self, "ui_scale", 1.0) or 1.0))
        scaled = min(size * scale, 19.5)
        lbl = Label(
            text=text,
            font_name=self.font_name,
            font_size=dp(scaled),
            color=color or self.c_text,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(6), dp(80)), None)))
        lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(20), ts[1] + dp(6))))
        return lbl

    # ---------- 候选案件勾选（P1） ----------
    def open_case_picker(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        task = self.controller.task if self.controller is not None else None
        if task is None:
            self.toast("请先新建核算")
            return
        btn_h = max(dp(44), self.btn_sm_h)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        hint = self._msg_label(
            f"被执行人「{task.debtor or '（未填）'}」的候选案件如下（仅展示，不会自动纳入）。\n"
            "点一条勾选/取消，核对案号、申请执行人、债权余额与更新时间后，再点「加入已勾选」。",
            size=11,
            color=self.c_muted,
        )
        search = FormInput(hint_text="按案号 / 申请执行人 / 被执行人筛选（可留空）", size_hint_y=None, height=self.input_h)
        scroll = ScrollView(do_scroll_x=False)
        grid = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        grid.bind(minimum_height=grid.setter("height"))
        scroll.add_widget(grid)
        msg = self._msg_label("", color=self.c_warn, size=11)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        ok = PrimaryButton(text="加入已勾选", height=btn_h)
        close = GhostButton(text="关闭", height=btn_h)
        btns.add_widget(ok)
        btns.add_widget(close)
        box.add_widget(hint)
        box.add_widget(search)
        box.add_widget(scroll)
        box.add_widget(msg)
        box.add_widget(btns)
        popup = Popup(title="选择已有案件（候选勾选）", content=box, size_hint=(0.96, 0.92), title_size=self.fs_title)
        state: dict[str, set] = {"selected": set()}
        detail_w = dp(72) if self.elder_mode else dp(58)

        def render(*_args) -> None:
            grid.clear_widgets()
            rows = self.controller.candidate_cases(debtor=task.debtor, keyword=search.text.strip())
            if not rows:
                grid.add_widget(
                    self._msg_label(
                        "没有符合条件的候选案件：可「手动添加」「批量粘贴」或「从历史复制」。",
                        color=self.c_muted,
                        size=11,
                    )
                )
                return
            for row in rows:
                mark = "☑" if row["id"] in state["selected"] else "☐"
                tag = "　[已在本次]" if row["in_task"] else ""
                line = BoxLayout(size_hint_y=None, spacing=self.gap_sm)
                btn = RowButton(
                    text=(
                        f"{mark} {row['case_no']}　被执行人 {row['debtor'] or '（未填）'}{tag}\n"
                        f"申请执行人：{row['creditors']}\n"
                        f"债权余额约 {row['balance']} 元（{row['claim_count']} 笔）　更新 {row['updated_at']}"
                    )
                )
                detail_btn = GhostButton(text="详情", size_hint_x=None, width=detail_w, height=btn_h)
                line.height = max(dp(64), btn_h, btn.height)
                btn.bind(height=lambda w, h, ln=line, bh=btn_h: setattr(ln, "height", max(dp(60), bh, h)))
                btn.bind(on_release=lambda _b, cid=row["id"]: toggle(cid))
                detail_btn.bind(on_release=lambda _b, cid=row["id"]: self.open_case_detail_popup(cid))
                line.add_widget(btn)
                line.add_widget(detail_btn)
                grid.add_widget(line)
            ok.text = f"加入已勾选（{len(state['selected'])} 件）" if state["selected"] else "加入已勾选"

        def toggle(case_id: str) -> None:
            if case_id in state["selected"]:
                state["selected"].discard(case_id)
            else:
                state["selected"].add(case_id)
            msg.text = self.controller.same_name_warning(sorted(state["selected"]))
            render()

        def apply(*_args) -> None:
            ids = sorted(state["selected"])
            if not ids:
                msg.text = "请先点选要纳入本次任务的案件。"
                return
            warning = self.controller.same_name_warning(ids)
            added = self.controller.add_cases_selected(ids)
            popup.dismiss()
            self.refresh_task_cases()
            if self.sm is not None and self.sm.current == "task_fund":
                self.refresh_assets()
            if warning:
                self._text_popup("同名案件核实提示", warning)
            self.toast(f"已加入 {added} 件案件（仅限本次勾选的案件）")

        ok.bind(on_release=apply)
        close.bind(on_release=lambda *_: popup.dismiss())
        search.bind(on_text=lambda *_: render())
        render()
        popup.open()

    # ---------- 执行标的物列表（第 3 步卡片） ----------
    def refresh_assets(self) -> None:
        if self.sm is None or self.controller is None or not self.sm.has_screen("task_fund"):
            return
        screen = self.sm.get_screen("task_fund")
        assets = self.controller.task_assets()
        fund_sources = self.controller.task_fund_sources()
        grid = screen.ids.asset_list
        grid.clear_widgets()
        self._sync_fund_input_mode()
        self._sync_priority_toggle()
        extra_src = (
            f"；资金来源明细 {len(fund_sources)} 笔（未核实 {sum(1 for f in fund_sources if not f.verified)} 笔）"
            if fund_sources
            else ""
        )
        if not assets:
            screen.ids.asset_summary.text = (
                "尚未录入执行标的物；本次到位款按第 3 步填写金额或逐笔资金来源进入分配"
                f"{extra_src}。如有房产、车辆、股权等处置款，请逐项添加并分别核算。"
            )
            screen.ids.asset_msg.text = ""
            return
        gross = sum((a.actual_received_amount or Decimal("0") for a in assets), Decimal("0"))
        unverified = sum(1 for a in assets if not a.verified)
        screen.ids.asset_summary.text = (
            f"已录入 {len(assets)} 项标的物，到账合计 {gross} 元；未核对 {unverified} 项{extra_src}。"
            "各标的物的优先权、剩余款项分别计算，未经确认不合并。"
        )
        for asset in assets:
            state = "已核对" if asset.verified else "未核对（阻断正式导出）"
            policy = {None: "剩余款项未确认", True: "剩余款项并入普通分配", False: "剩余款项不并入"}.get(
                asset.remainder_to_common, ""
            )
            received = (
                f"到账 {asset.actual_received_amount} 元，净额 {asset.net_proceeds} 元"
                if asset.actual_received_amount is not None
                else "未填到账金额"
            )
            btn = RowButton(
                text=(
                    f"{asset.asset_name}（{asset.type_label}）· {state}\n"
                    f"归属 {asset.debtor or '未填'}（{asset.ownership_label}）· {asset.status_label} · {received}\n"
                    f"{policy} · 点此修改 / 核对 / 删除"
                )
            )
            btn.bind(on_release=lambda _b, aid=asset.asset_id: self.open_asset_form(aid))
            grid.add_widget(btn)

    def open_asset_form(self, asset_id: str = "") -> None:
        if not self.require_login() or self.sm is None:
            return
        if self.controller.task is None:
            self.toast("请先新建核算")
            return
        asset = self.controller.asset(asset_id) if asset_id else None
        type_keys = list(ASSET_TYPE_LABELS.keys())
        type_labels = [ASSET_TYPE_LABELS[k] for k in type_keys]
        status_keys = list(ASSET_STATUS_LABELS.keys())
        status_labels = [ASSET_STATUS_LABELS[k] for k in status_keys]
        owner_keys = list(ASSET_OWNER_LABELS.keys())
        owner_labels = [ASSET_OWNER_LABELS[k] for k in owner_keys]

        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        scroll = ScrollView(do_scroll_x=False)
        form = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        form.bind(minimum_height=form.setter("height"))
        scroll.add_widget(form)
        box.add_widget(scroll)

        def field(label: str, widget) -> None:
            form.add_widget(self._msg_label(label, size=11, color=self.c_text))
            form.add_widget(widget)

        name_in = FormInput(text=asset.asset_name if asset else "", hint_text="如：××小区3号楼2单元501室", size_hint_y=None, height=self.input_h)
        type_sp = FormSpinner(
            text=ASSET_TYPE_LABELS.get(asset.asset_type, ASSET_TYPE_LABELS[ASSET_OTHER]) if asset else ASSET_TYPE_LABELS[ASSET_OTHER],
            values=type_labels,
            size_hint_y=None,
            height=self.input_h,
        )
        debtor_in = FormInput(text=asset.debtor if asset else (self.controller.task.debtor or ""), hint_text="财产归属的被执行人", size_hint_y=None, height=self.input_h)
        owner_type_sp = FormSpinner(
            text=ASSET_OWNER_LABELS.get(asset.ownership_type, ASSET_OWNER_LABELS[ASSET_OWNER_DEBTOR]) if asset else ASSET_OWNER_LABELS[ASSET_OWNER_DEBTOR],
            values=owner_labels,
            size_hint_y=None,
            height=self.input_h,
        )
        owner_name_in = FormInput(
            text=asset.owner_name if asset else "",
            hint_text="共有权人或第三人物保人名称（单独财产可留空）",
            size_hint_y=None,
            height=self.input_h,
        )
        share_sp = FormSpinner(
            text=SHARE_CONFIRM_LABELS[1] if (asset and asset.share_confirmed) else SHARE_CONFIRM_LABELS[0],
            values=SHARE_CONFIRM_LABELS,
            size_hint_y=None,
            height=self.input_h,
        )
        status_sp = FormSpinner(
            text=ASSET_STATUS_LABELS.get(asset.status, ASSET_STATUS_LABELS["unknown"]) if asset else ASSET_STATUS_LABELS[ASSET_STATUS_RECEIVED],
            values=status_labels,
            size_hint_y=None,
            height=self.input_h,
        )
        disposal_in = MoneyInput(
            text=str(asset.disposal_amount) if asset and asset.disposal_amount is not None else "",
            hint_text="成交价 / 变价金额（可留空）",
            size_hint_y=None,
            height=self.input_h,
        )
        received_in = MoneyInput(
            text=str(asset.actual_received_amount) if asset and asset.actual_received_amount is not None else "",
            hint_text="实际到账金额（必填）",
            size_hint_y=None,
            height=self.input_h,
        )
        expense_in = MoneyInput(
            text=str(asset.expense_total) if asset and asset.expense_total > 0 else "",
            hint_text="评估、拍卖辅助、税费等合计（无则留空）",
            size_hint_y=None,
            height=self.input_h,
        )
        disposal_in.next_focus_widget = received_in
        received_in.next_focus_widget = expense_in
        policy_sp = FormSpinner(
            text=POLICY_LABELS[POLICY_VALUES.index(asset.remainder_to_common)] if asset else POLICY_LABELS[0],
            values=POLICY_LABELS,
            size_hint_y=None,
            height=self.input_h,
        )
        note_in = FormInput(text=asset.note if asset else "", hint_text="备注（选填）", size_hint_y=None, height=self.input_h)
        actor_in = FormInput(
            text=self.controller.repo.get_setting("operator", ""),
            hint_text="核对人（点「保存并确认已核对」时必填）",
            size_hint_y=None,
            height=self.input_h,
        )
        for label, widget in (
            ("标的物名称（必填）", name_in),
            ("标的物类型", type_sp),
            ("归属被执行人（必填）", debtor_in),
            ("权属情形（共同财产/第三人担保须人工核实）", owner_type_sp),
            ("共有权人 / 第三人物保人（特殊情形填写）", owner_name_in),
            ("共有份额 / 第三人担保核实状态", share_sp),
            ("处置状态", status_sp),
            ("成交 / 变价金额（元）", disposal_in),
            ("实际到账金额（元）", received_in),
            ("标的物层面处置费用合计（元）", expense_in),
            ("剩余款项处理（必须确认）", policy_sp),
            ("备注", note_in),
            ("核对人", actor_in),
        ):
            field(label, widget)
        msg = self._msg_label("", color=self.c_danger, size=11.5)
        box.add_widget(msg)
        btn_h = max(dp(44), self.btn_sm_h)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        save_btn = GhostButton(text="仅保存", height=btn_h)
        verify_btn = PrimaryButton(text="保存并确认已核对", height=btn_h)
        del_btn = DangerButton(text="删除", height=btn_h, size_hint_x=None, width=dp(74) if self.elder_mode else dp(64))
        close_btn = GhostButton(text="关闭", height=btn_h, size_hint_x=None, width=dp(68) if self.elder_mode else dp(56))
        btns.add_widget(save_btn)
        btns.add_widget(verify_btn)
        if asset is not None:
            btns.add_widget(del_btn)
        btns.add_widget(close_btn)
        box.add_widget(btns)
        popup = Popup(
            title="执行标的物" if asset is None else f"修改标的物：{asset.asset_name}",
            content=box,
            size_hint=(0.96, 0.94),
            title_size=self.fs_title,
        )

        def _save_fields():
            name = name_in.text.strip()
            if not name:
                raise ValueError("请填写标的物名称")
            atype = type_keys[type_labels.index(type_sp.text)] if type_sp.text in type_labels else ASSET_OTHER
            status = status_keys[status_labels.index(status_sp.text)] if status_sp.text in status_labels else ASSET_STATUS_UNKNOWN
            otype = owner_keys[owner_labels.index(owner_type_sp.text)] if owner_type_sp.text in owner_labels else ASSET_OWNER_DEBTOR
            share_ok = share_sp.text == SHARE_CONFIRM_LABELS[1]
            disposal = parse_money(disposal_in.text, "成交金额") if disposal_in.text.strip() else None
            received = parse_money(received_in.text, "实际到账金额") if received_in.text.strip() else None
            expense = parse_money(expense_in.text, "处置费用") if expense_in.text.strip() else Decimal("0")
            policy = POLICY_VALUES[POLICY_LABELS.index(policy_sp.text)] if policy_sp.text in POLICY_LABELS else None
            expenses = [AssetExpense(name="处置费用", amount=expense)] if expense > 0 else []
            if asset is None:
                return self.controller.new_asset(
                    name,
                    asset_type=atype,
                    debtor=debtor_in.text.strip(),
                    status=status,
                    disposal_amount=disposal,
                    actual_received_amount=received,
                    expense_items=[e.to_dict() for e in expenses],
                    remainder_to_common=policy,
                    note=note_in.text.strip(),
                    ownership_type=otype,
                    owner_name=owner_name_in.text.strip(),
                    share_confirmed=share_ok,
                )
            asset.asset_name = name
            asset.asset_type = atype
            asset.debtor = debtor_in.text.strip()
            asset.ownership_type = otype
            asset.owner_name = owner_name_in.text.strip()
            asset.share_confirmed = share_ok
            asset.status = status
            asset.disposal_amount = disposal
            asset.actual_received_amount = received
            asset.expense_items = expenses
            asset.remainder_to_common = policy
            asset.note = note_in.text.strip()
            self.controller.save_asset(asset)
            return asset

        def on_save(*_args) -> None:
            try:
                _save_fields()
            except Exception as exc:
                msg.text = str(exc)
                return
            popup.dismiss()
            self.refresh_assets()
            self.toast("标的物已保存（尚未核对，正式导出前须核对确认）")

        def on_verify(*_args) -> None:
            try:
                saved = _save_fields()
                if saved is None:
                    raise ValueError("标的物保存失败")
                self.controller.verify_asset(saved.asset_id, actor_in.text.strip(), note_in.text.strip())
            except Exception as exc:
                msg.text = str(exc)
                return
            popup.dismiss()
            self.refresh_assets()
            self.toast("标的物已保存并核对确认")

        def on_delete(*_args) -> None:
            if asset is None:
                return
            aid = asset.asset_id
            asset_snap = asset.to_dict()
            asset_name = asset.asset_name
            orig_asset_ids = list(self.controller.task.asset_ids) if self.controller.task is not None else []
            orig_pos = orig_asset_ids.index(aid) if aid in orig_asset_ids else len(orig_asset_ids)
            affected_claims = [
                (c.id, cl.id, cl.priority.to_dict())
                for c in self.controller.cases
                for cl in c.claims
                if cl.priority.asset_id == aid
            ]
            affected_liabilities = {
                str(r.get("id")): dict(r)
                for r in (self.controller.task.liabilities or [])
                if isinstance(r, dict) and aid in (r.get("asset_ids") or [])
            } if self.controller.task is not None else {}
            affected_funds = {
                str(f.get("source_id")): dict(f)
                for f in (self.controller.task.fund_sources or [])
                if isinstance(f, dict) and f.get("asset_id") == aid
            } if self.controller.task is not None else {}

            def _do() -> None:
                from ..core.models import EnforcementAsset, Priority

                self.controller.delete_asset(aid)
                popup.dismiss()

                def _undo() -> None:
                    if self.controller is None:
                        return
                    self.controller.repo.save_asset(EnforcementAsset.from_dict(asset_snap))
                    if self.controller.task is not None:
                        aids = list(self.controller.task.asset_ids)
                        if aid not in aids:
                            pos = min(max(orig_pos, 0), len(aids))
                            aids.insert(pos, aid)
                            self.controller.task.asset_ids = aids
                        if affected_liabilities:
                            self.controller.task.liabilities = [
                                dict(affected_liabilities[str(r.get("id"))])
                                if isinstance(r, dict) and str(r.get("id")) in affected_liabilities
                                else r
                                for r in (self.controller.task.liabilities or [])
                            ]
                        if affected_funds:
                            self.controller.task.fund_sources = [
                                dict(affected_funds[str(f.get("source_id"))])
                                if isinstance(f, dict) and str(f.get("source_id")) in affected_funds
                                else f
                                for f in (self.controller.task.fund_sources or [])
                            ]
                        self.controller.repo.save_task(self.controller.task)
                    for cid, clid, prio_dict in affected_claims:
                        case_obj = self.controller.case(cid)
                        if case_obj is None:
                            continue
                        changed = False
                        for cl in case_obj.claims:
                            if cl.id == clid:
                                cl.priority = Priority.from_dict(prio_dict)
                                changed = True
                        if changed:
                            self.controller.repo.save_case(case_obj)
                    self.controller.refresh()
                    self.controller._invalidate_review()
                    if self.sm is not None and self.sm.has_screen("task_fund"):
                        self.refresh_assets()
                    if self.sm is not None and self.sm.has_screen("task_cases"):
                        self.refresh_task_cases()

                self.record_undo(f"删除标的物「{asset_name}」", _undo)
                if self.sm is not None and self.sm.has_screen("task_fund"):
                    self.refresh_assets()
                self.toast("标的物已删除（可点上方「撤销」恢复）")

            self.confirm("删除标的物", f"删除「{asset_name}」后，引用它的优先权关联会被清空，删除后支持撤销。", _do)

        save_btn.bind(on_release=on_save)
        verify_btn.bind(on_release=on_verify)
        del_btn.bind(on_release=on_delete)
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    # ---------- 多被执行人责任关系 ----------
    def open_liability_form(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if self.controller.task is None:
            self.toast("请先新建核算")
            return
        type_keys = list(LIABILITY_LABELS.keys())
        type_labels = [LIABILITY_LABELS[k] for k in type_keys]
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        hint = self._msg_label(
            "责任关系必须根据执行依据由承办人录入并核对：只有经确认的共同/连带责任才合并分配；"
            "单独责任各自成组；保证责任在限额内归入主债务人组；未确认不得合并。",
            size=11.5,
            color=self.c_muted,
        )
        box.add_widget(hint)
        scroll = ScrollView(do_scroll_x=False)
        form = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        form.bind(minimum_height=form.setter("height"))
        scroll.add_widget(form)
        box.add_widget(scroll)

        list_head = self._msg_label("已录入的责任关系", size=12, color=self.c_text)
        form.add_widget(list_head)
        existing_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        existing_box.bind(minimum_height=existing_box.setter("height"))
        form.add_widget(existing_box)

        in_h = self.input_h
        btn_h = max(dp(42), self.btn_sm_h)
        type_sp = FormSpinner(text=LIABILITY_LABELS[LIABILITY_UNKNOWN], values=type_labels, size_hint_y=None, height=in_h)
        debtors_in = FormInput(hint_text="被执行人（多人用顿号、逗号分隔；保证时填保证人）", size_hint_y=None, height=in_h)
        principal_in = FormInput(hint_text="主债务人（仅保证责任填）", size_hint_y=None, height=in_h)
        limit_in = MoneyInput(hint_text="责任限额（仅保证责任填）", size_hint_y=None, height=in_h)
        basis_in = FormInput(hint_text="执行依据 / 共同执行依据文号（必填）", size_hint_y=None, height=in_h)
        scope_in = FormInput(hint_text="责任范围说明（选填）", size_hint_y=None, height=in_h)
        actor_in = FormInput(text=self.controller.repo.get_setting("operator", ""), hint_text="核对人（确认责任关系时必填）", size_hint_y=None, height=in_h)
        for label, widget in (
            ("责任类型", type_sp),
            ("承担责任的被执行人", debtors_in),
            ("主债务人（保证责任）", principal_in),
            ("责任限额（元，保证责任必填）", limit_in),
            ("执行依据（必填）", basis_in),
            ("责任范围说明", scope_in),
            ("核对人", actor_in),
        ):
            form.add_widget(self._msg_label(label, size=11.5, color=self.c_text))
            form.add_widget(widget)
        msg = self._msg_label("", color=self.c_danger, size=11.5)
        box.add_widget(msg)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        add_btn = GhostButton(text="添加责任关系", height=btn_h)
        close_btn = GhostButton(text="关闭", height=btn_h, size_hint_x=None, width=dp(72) if self.elder_mode else dp(60))
        btns.add_widget(add_btn)
        btns.add_widget(close_btn)
        box.add_widget(btns)
        popup = Popup(title="多被执行人责任关系", content=box, size_hint=(0.96, 0.94), title_size=self.fs_title)

        def render_list() -> None:
            existing_box.clear_widgets()
            relations = self.controller.liabilities()
            if not relations:
                existing_box.add_widget(self._msg_label("尚未录入责任关系；单一被执行人无需录入。", size=11.5, color=self.c_muted))
                return
            for rel in relations:
                state = "已核对" if rel.verified else "未核对（阻断正式导出）"
                limit = f"　限额 {rel.limit_amount} 元" if rel.limit_amount is not None else ""
                existing_box.add_widget(
                    self._msg_label(
                        f"{rel.type_label}：{'、'.join(rel.debtors) or '（未填）'}"
                        + (f"　主债务人 {rel.principal_debtor}" if rel.principal_debtor else "")
                        + f"{limit}\n执行依据：{rel.basis or '未填'} · {state}",
                        size=11.5,
                        color=self.c_text,
                    )
                )
                row = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
                verify_btn = GhostButton(text="确认已核对", height=btn_h)
                del_btn = DangerButton(text="删除", height=btn_h, size_hint_x=None, width=dp(76) if self.elder_mode else dp(64))
                row.add_widget(verify_btn)
                row.add_widget(del_btn)
                existing_box.add_widget(row)

                def _verify(_b=None, rid=rel.id) -> None:
                    try:
                        self.controller.verify_liability(rid, actor_in.text.strip(), scope_in.text.strip())
                    except Exception as exc:
                        msg.text = str(exc)
                        return
                    msg.text = ""
                    render_list()
                    self.toast("责任关系已核对确认")

                def _remove(_b=None, target_rel=rel) -> None:
                    rid = target_rel.id
                    rel_snap = target_rel.to_dict()
                    debtors_txt = "、".join(target_rel.debtors)
                    cur_list = list(self.controller.task.liabilities or []) if self.controller.task is not None else []
                    orig_idx = next(
                        (i for i, r in enumerate(cur_list) if isinstance(r, dict) and r.get("id") == rid),
                        len(cur_list),
                    )

                    def _do_del() -> None:
                        self.controller.remove_liability(rid)
                        render_list()

                        def _undo() -> None:
                            if self.controller is None or self.controller.task is None:
                                return
                            liabilities = [dict(r) for r in (self.controller.task.liabilities or []) if isinstance(r, dict)]
                            if not any(r.get("id") == rel_snap.get("id") for r in liabilities):
                                pos = min(max(orig_idx, 0), len(liabilities))
                                liabilities.insert(pos, dict(rel_snap))
                                self.controller.save_task(liabilities=liabilities)
                                self.controller._invalidate_review()
                            self.refresh_assets()

                        self.record_undo(f"删除责任关系（{debtors_txt}）", _undo)
                        self.toast("责任关系已删除（可点「撤销」恢复）")

                    self.confirm("删除责任关系", f"确定删除「{target_rel.type_label}：{debtors_txt}」吗？", _do_del)

                verify_btn.bind(on_release=_verify)
                del_btn.bind(on_release=_remove)

        def add_relation(*_args) -> None:
            try:
                ltype = type_keys[type_labels.index(type_sp.text)] if type_sp.text in type_labels else LIABILITY_UNKNOWN
                debtors = [d.strip() for d in debtors_in.text.replace("，", "、").replace(",", "、").replace(";", "、").split("、") if d.strip()]
                if not debtors:
                    raise ValueError("请填写承担责任的被执行人")
                basis = basis_in.text.strip()
                if not basis:
                    raise ValueError("请填写执行依据（共同执行依据文号或判决/调解书案号）")
                limit = parse_money(limit_in.text, "责任限额") if limit_in.text.strip() else None
                if ltype == LIABILITY_GUARANTEE and limit is None:
                    raise ValueError("保证责任必须填写责任限额")
                self.controller.add_liability(
                    ltype,
                    debtors,
                    principal_debtor=principal_in.text.strip(),
                    basis=basis,
                    scope_note=scope_in.text.strip(),
                    limit_amount=limit,
                )
            except Exception as exc:
                msg.text = str(exc)
                return
            msg.text = ""
            render_list()
            self.toast("责任关系已添加，请核对后点「确认已核对」")

        def _close_lia(*_args) -> None:
            popup.dismiss()
            self.refresh_assets()

        add_btn.bind(on_release=add_relation)
        close_btn.bind(on_release=_close_lia)
        render_list()
        popup.open()

    # ---------- 资金来源明细（多被执行人 / 逐笔核实） ----------
    def open_fund_source_form(self) -> None:
        if not self.require_login() or self.sm is None:
            return
        if self.controller.task is None:
            self.toast("请先新建核算")
            return
        type_keys = list(FUND_SOURCE_LABELS.keys())
        type_labels = [FUND_SOURCE_LABELS[k] for k in type_keys]
        assets = self.controller.task_assets()
        asset_map = {"无关联标的物": ""}
        for a in assets:
            asset_map[f"{a.asset_name}（{a.asset_id[-6:]}）"] = a.asset_id
        asset_labels = list(asset_map.keys())

        in_h = self.input_h
        btn_h = max(dp(42), self.btn_sm_h)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        hint = self._msg_label(
            "普通到账快捷输入框与逐笔普通资金来源为互斥方式、不会叠加：一旦添加普通类逐笔明细，"
            "普通到账合计完全以逐笔明细为准并自动清零快捷输入框；每笔资金均须经人工核实后方可进入正式分配。",
            size=11.5,
            color=self.c_muted,
        )
        box.add_widget(hint)
        scroll = ScrollView(do_scroll_x=False)
        form = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        form.bind(minimum_height=form.setter("height"))
        scroll.add_widget(form)
        box.add_widget(scroll)

        form.add_widget(self._msg_label("已录入的资金来源明细", size=12, color=self.c_text))
        existing_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        existing_box.bind(minimum_height=existing_box.setter("height"))
        form.add_widget(existing_box)

        type_sp = FormSpinner(text=FUND_SOURCE_LABELS[FUND_SOURCE_COMMON], values=type_labels, size_hint_y=None, height=in_h)
        amount_in = MoneyInput(hint_text="金额（元，须大于 0）", size_hint_y=None, height=in_h)
        source_name_in = FormInput(hint_text="具体来源（如：银行扣划、主动履行、拍卖款）", size_hint_y=None, height=in_h)
        debtor_in = FormInput(text=self.controller.task.debtor or "", hint_text="对应被执行人（来源明确时必填）", size_hint_y=None, height=in_h)
        amount_in.next_focus_widget = source_name_in
        source_name_in.next_focus_widget = debtor_in
        asset_sp = FormSpinner(text=asset_labels[0], values=asset_labels, size_hint_y=None, height=in_h)
        note_in = FormInput(hint_text="备注（选填）", size_hint_y=None, height=in_h)
        actor_in = FormInput(text=self.controller.repo.get_setting("operator", ""), hint_text="核对人（确认已核实时必填）", size_hint_y=None, height=in_h)
        for label, widget in (
            ("资金来源类型", type_sp),
            ("金额（元）", amount_in),
            ("来源说明", source_name_in),
            ("对应被执行人", debtor_in),
            ("对应执行标的物（如有）", asset_sp),
            ("备注", note_in),
            ("核对人", actor_in),
        ):
            form.add_widget(self._msg_label(label, size=11.5, color=self.c_text))
            form.add_widget(widget)
        msg = self._msg_label("", color=self.c_danger, size=11.5)
        box.add_widget(msg)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        add_btn = GhostButton(text="添加资金来源", height=btn_h)
        close_btn = GhostButton(text="关闭", height=btn_h, size_hint_x=None, width=dp(72) if self.elder_mode else dp(60))
        btns.add_widget(add_btn)
        btns.add_widget(close_btn)
        box.add_widget(btns)
        popup = Popup(title="资金来源明细（多被执行人）", content=box, size_hint=(0.96, 0.94), title_size=self.fs_title)

        def render_list() -> None:
            existing_box.clear_widgets()
            items = self.controller.task_fund_sources()
            if not items:
                existing_box.add_widget(self._msg_label("尚未录入逐笔资金来源；单被执行人可直接填普通到账款（仍须人工核实）。", size=11.5, color=self.c_muted))
                return
            for item in items:
                asset_tag = f" · 标的物 {item.asset_id}" if item.asset_id else ""
                existing_box.add_widget(
                    self._msg_label(
                        f"{item.source_name or item.type_label}：{item.amount} 元 · 被执行人 {item.debtor or '未填'}{asset_tag}\n"
                        f"核实状态：{item.verify_status_label}",
                        size=11.5,
                        color=self.c_text,
                    )
                )
                row = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
                verify_btn = GhostButton(text="确认已核实", height=btn_h)
                del_btn = DangerButton(text="删除", height=btn_h, size_hint_x=None, width=dp(76) if self.elder_mode else dp(64))
                row.add_widget(verify_btn)
                row.add_widget(del_btn)
                existing_box.add_widget(row)

                def _verify(_b=None, sid=item.source_id) -> None:
                    try:
                        self.controller.verify_fund_source(sid, actor_in.text.strip(), note_in.text.strip())
                    except Exception as exc:
                        msg.text = str(exc)
                        return
                    msg.text = ""
                    render_list()
                    self.toast("资金来源已核实确认")

                def _remove(_b=None, target_item=item) -> None:
                    sid = target_item.source_id
                    fs_snap = target_item.to_dict()
                    amt_txt = str(target_item.amount)
                    cur_list = list(self.controller.task.fund_sources or []) if self.controller.task is not None else []
                    orig_idx = next(
                        (i for i, f in enumerate(cur_list) if isinstance(f, dict) and f.get("source_id") == sid),
                        len(cur_list),
                    )

                    def _do_del() -> None:
                        self.controller.remove_fund_source(sid)
                        render_list()

                        def _undo() -> None:
                            if self.controller is None or self.controller.task is None:
                                return
                            sources = [dict(f) for f in (self.controller.task.fund_sources or []) if isinstance(f, dict)]
                            if not any(f.get("source_id") == fs_snap.get("source_id") for f in sources):
                                pos = min(max(orig_idx, 0), len(sources))
                                sources.insert(pos, dict(fs_snap))
                                kwargs = {"fund_sources": sources}
                                if fs_snap.get("source_type") == FUND_SOURCE_COMMON:
                                    kwargs["amount"] = "0"
                                self.controller.save_task(**kwargs)
                                self.controller._invalidate_review()
                            self.refresh_assets()
                            if self.sm is not None and self.sm.current == "task_review":
                                self.refresh_review()

                        self.record_undo(f"删除资金来源（{amt_txt} 元）", _undo)
                        self.toast("资金来源已删除（可点「撤销」恢复）")

                    self.confirm(
                        "删除资金来源",
                        f"确定删除「{target_item.source_name or target_item.type_label}：{target_item.amount} 元」吗？",
                        _do_del,
                    )

                verify_btn.bind(on_release=_verify)
                del_btn.bind(on_release=_remove)

        def add_source(*_args) -> None:
            try:
                stype = type_keys[type_labels.index(type_sp.text)] if type_sp.text in type_labels else FUND_SOURCE_UNKNOWN
                amount = parse_money(amount_in.text, "资金金额")
                if amount <= 0:
                    raise ValueError("资金金额必须大于 0")
                aid = asset_map.get(asset_sp.text, "")
                self.controller.add_fund_source(
                    amount,
                    source_type=stype,
                    debtor=debtor_in.text.strip(),
                    asset_id=aid,
                    source_name=source_name_in.text.strip(),
                    note=note_in.text.strip(),
                )
                if stype == FUND_SOURCE_COMMON and self.controller.task is not None and self.controller.task.amount not in ("", "0", "0.00"):
                    self.controller.save_task(amount="0")
            except Exception as exc:
                msg.text = str(exc)
                return
            msg.text = ""
            amount_in.text = ""
            render_list()
            self.toast("资金来源已添加（快捷普通到账已停用以防重复），请核实后点「确认已核实」")

        def _close_src(*_args) -> None:
            popup.dismiss()
            self.refresh_assets()
            if self.sm is not None and self.sm.current == "task_review":
                self.refresh_review()

        add_btn.bind(on_release=add_source)
        close_btn.bind(on_release=_close_src)
        render_list()
        popup.open()
