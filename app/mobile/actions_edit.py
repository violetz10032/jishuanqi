"""案件与债权录入的交互逻辑。

特点：
1. 常用字段直接展示，专业参数折叠在「高级设置」；
2. 每次输入都会写入加密草稿，误退出后再进入可继续编辑；
3. 删除案件/债权前二次确认，避免误操作丢数据。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from kivy.clock import Clock
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView

from ..core.models import (
    DEBTOR_TYPE_LABELS,
    LENDING_TYPE_LABELS,
    PRIORITY_LABELS,
    Case,
    Claim,
    ExclusionPeriod,
    Payment,
    Priority,
    RateSegment,
    new_entity_id,
)
from . import accessibility
from . import guide as guide_content
from .ui_base import AppPopup as Popup, DangerButton, FormInput, FormSpinner, GhostButton, MoneyInput, PrimaryButton, RowButton
from .ui_util import parse_date, parse_money

DEBTOR_LABELS = list(DEBTOR_TYPE_LABELS.values())


def _fmt_pct(rate: Decimal | None) -> str:
    """将小数年利率格式化为百分数字符串（纯 Decimal，不用 float）。"""
    if rate is None:
        return ""
    text = format(rate * Decimal("100"), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


class EditMixin:
    """案件与债权编辑（由 ExecFundApp 组装）。"""

    # ---------- 案件 ----------
    def open_case(self, case_id: str) -> None:
        if not self.require_login() or self.sm is None:
            return
        case = self.controller.case(case_id)
        if case is None:
            self.toast("案件不存在")
            return
        self.current_case = case
        screen = self.sm.get_screen("case_edit")
        screen.adv_open = False
        screen.ids.case_no.text = case.case_no
        screen.ids.debtor.text = case.debtor
        screen.ids.court.text = case.court
        screen.ids.debtor_type.text = DEBTOR_TYPE_LABELS.get(case.debtor_type, DEBTOR_LABELS[0])
        screen.ids.judgment.text = case.judgment_no
        screen.ids.effective.text = case.effective_date.isoformat() if case.effective_date else ""
        screen.ids.perform_days.text = str(case.perform_days or 0)
        screen.ids.expiry.text = case.expiry_date.isoformat() if case.expiry_date else ""
        screen.ids.measure.text = case.measure_date.isoformat() if case.measure_date else ""
        screen.ids.fee.text = str(case.execution_fee)
        screen.ids.case_msg.text = ""
        screen.ids.draft_hint.text = ""
        for err_id in ("case_no_err", "effective_err", "expiry_err", "measure_err", "case_fee_err"):
            if err_id in screen.ids:
                screen.ids[err_id].text = ""
        self._case_draft = {}
        draft = self.controller.repo.get_draft(self._case_draft_key(case.id))
        if draft:
            self._case_draft = dict(draft)
            self._apply_case_draft(draft)
            screen.ids.draft_hint.text = "已恢复上次未保存的输入（保存后生效）"
        self.refresh_claims()
        self.sm.current = "case_edit"

    def _case_draft_key(self, case_id: str) -> str:
        return f"case:{case_id}"

    def _apply_case_draft(self, draft: dict) -> None:
        screen = self.sm.get_screen("case_edit")
        mapping = {
            "case_no": screen.ids.case_no,
            "debtor": screen.ids.debtor,
            "court": screen.ids.court,
            "judgment_no": screen.ids.judgment,
            "effective_date": screen.ids.effective,
            "perform_days": screen.ids.perform_days,
            "expiry_date": screen.ids.expiry,
            "measure_date": screen.ids.measure,
            "execution_fee": screen.ids.fee,
        }
        for key, widget in mapping.items():
            if key in draft:
                widget.text = str(draft[key] or "")
        label = draft.get("debtor_type_label")
        if label in DEBTOR_LABELS:
            screen.ids.debtor_type.text = label

    def _validate_case_field_inline(self, field: str, text: str) -> None:
        if self.sm is None or not self.sm.has_screen("case_edit"):
            return
        s = self.sm.get_screen("case_edit")
        if field == "case_no" and "case_no_err" in s.ids:
            s.ids.case_no_err.text = "" if text.strip() else "原因：执行案号不能为空。修改方法：照立案通知书或裁定书抄录案号。"
        elif field == "effective_date" and "effective_err" in s.ids:
            ok, err = accessibility.validate_date_field(text, "生效日", required=False)
            s.ids.effective_err.text = "" if ok else err
        elif field == "expiry_date" and "expiry_err" in s.ids:
            ok, err = accessibility.validate_date_field(text, "履行期限届满日", required=False)
            s.ids.expiry_err.text = "" if ok else err
        elif field == "perform_days" and "expiry_err" in s.ids:
            ok, err = accessibility.validate_int_field(text, "履行天数", min_value=0)
            s.ids.expiry_err.text = "" if ok else err
        elif field == "measure_date" and "measure_err" in s.ids:
            ok, err = accessibility.validate_date_field(text, "执行措施日期", required=False)
            s.ids.measure_err.text = "" if ok else err
        elif field == "execution_fee" and "case_fee_err" in s.ids:
            ok, err = accessibility.validate_money_field(text, "执行费用", allow_empty=True, allow_zero=True)
            s.ids.case_fee_err.text = "" if ok else err

    def on_case_field(self, field: str, text: str) -> None:
        self._validate_case_field_inline(field, text)
        if not self.current_case or self.controller is None:
            return
        self._case_draft[field] = text
        Clock.unschedule(self._persist_case_draft)
        Clock.schedule_once(self._persist_case_draft, 0.4)

    def _persist_case_draft(self, *_args) -> None:
        if not self.current_case or not self._case_draft:
            return
        try:
            self.controller.repo.save_draft(self._case_draft_key(self.current_case.id), self._case_draft)
        except Exception:
            pass

    def refresh_claims(self) -> None:
        if self.sm is None:
            return
        screen = self.sm.get_screen("case_edit")
        grid = screen.ids.claim_list
        grid.clear_widgets()
        if not self.current_case:
            return
        claims = self.current_case.claims
        screen.ids.claim_title.text = f"债权（{len(claims)} 条）· 点一条修改"
        if not claims:
            lbl = Label(
                text="还没有债权。点下面「＋ 新增债权」录入申请执行人、本金与利息起算日。",
                font_name=self.font_name,
                font_size=self.fs_hint,
                color=self.c_muted,
                size_hint_y=None,
                halign="left",
                valign="top",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(6), dp(80)), None)))
            lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(34), ts[1] + dp(6))))
            grid.add_widget(lbl)
            return
        for i, claim in enumerate(claims):
            text = f"{claim.creditor}　本金 {claim.principal}"
            if claim.interest_start:
                text += f"\n起算 {claim.interest_start.isoformat()}　{PRIORITY_LABELS.get(claim.priority.type, '')}"
            btn = RowButton(text=text)
            btn.bind(on_release=lambda _b, idx=i: self.edit_claim(idx))
            grid.add_widget(btn)

    def save_case(self) -> None:
        if not self.current_case or self.controller is None or self.sm is None:
            return
        if not self._begin_op("save_case"):
            return
        try:
            screen = self.sm.get_screen("case_edit")
            case = self.current_case
            try:
                case.case_no = screen.ids.case_no.text.strip() or case.case_no
                case.debtor = screen.ids.debtor.text.strip()
                case.court = screen.ids.court.text.strip()
                label = screen.ids.debtor_type.text
                case.debtor_type = next(
                    (key for key, value in DEBTOR_TYPE_LABELS.items() if value == label), case.debtor_type
                )
                case.judgment_no = screen.ids.judgment.text.strip()
                case.effective_date = parse_date(screen.ids.effective.text, "生效日")
                case.perform_days = int(screen.ids.perform_days.text or 0)
                case.expiry_date = parse_date(screen.ids.expiry.text, "履行期限届满日")
                case.measure_date = parse_date(screen.ids.measure.text, "执行措施日期")
                case.execution_fee = parse_money(screen.ids.fee.text, "执行费用")
            except ValueError as exc:
                screen.ids.case_msg.text = str(exc)
                return
            screen.ids.case_msg.text = ""
            self.controller.save_case(case)
            self.controller.repo.clear_draft(self._case_draft_key(case.id))
            self._case_draft = {}
            self.current_case = self.controller.case(case.id)
            self.back_to_task_cases()
            self.toast("案件已保存")
        finally:
            self._end_op("save_case")

    def delete_current_case(self) -> None:
        if not self.current_case or self.controller is None:
            return
        case = self.current_case
        case_snap = case.to_dict()
        task_case_ids = list(self.controller.task.case_ids) if self.controller.task is not None else []
        was_in_task = case.id in task_case_ids
        orig_pos = task_case_ids.index(case.id) if was_in_task else -1
        case_no = case.case_no

        def _do() -> None:
            self.controller.repo.clear_draft(self._case_draft_key(case.id))
            self.controller.delete_case(case.id)
            self.current_case = None

            def _undo() -> None:
                if self.controller is None:
                    return
                restored = Case.from_dict(case_snap)
                self.controller.save_case(restored)
                if was_in_task and self.controller.task is not None:
                    cur_ids = list(self.controller.task.case_ids)
                    if restored.id not in cur_ids:
                        pos = min(max(orig_pos, 0), len(cur_ids)) if orig_pos >= 0 else len(cur_ids)
                        cur_ids.insert(pos, restored.id)
                        self.controller.save_task(case_ids=cur_ids)
                self.controller.refresh()
                self.refresh_task_cases()
                self.refresh_home()

            self.record_undo(f"删除案件「{case_no}」", _undo)
            self.back_to_task_cases()
            self.toast("案件已删除（可点上方「撤销」立即恢复）")

        self.confirm(
            "删除案件",
            f"确定删除案件「{case_no}」及其 {len(case.claims)} 条债权吗？\n删除后支持通过上方「撤销」恢复。",
            _do,
        )

    # ---------- 债权 ----------
    def new_claim(self) -> None:
        if not self.current_case:
            self.toast("请先保存案件")
            return
        self.claim_index = None
        self._fill_claim(None)

    def add_claim_to(self, case_id: str) -> None:
        self.open_case(case_id)
        self.new_claim()

    def edit_claim(self, index: int) -> None:
        if not self.current_case or index >= len(self.current_case.claims):
            return
        self.claim_index = index
        self._fill_claim(self.current_case.claims[index])

    def edit_claim_of(self, case_id: str, index: int) -> None:
        self.open_case(case_id)
        self.edit_claim(index)

    def _claim_draft_key(self) -> str:
        index = "new" if self.claim_index is None else str(self.claim_index)
        case_id = self.current_case.id if self.current_case else ""
        return f"claim:{case_id}:{index}"

    def _fill_claim(self, claim) -> None:
        if self.sm is None or not self.current_case:
            return
        screen = self.sm.get_screen("claim_edit")
        screen.adv_open = False
        screen.ids.claim_msg.text = ""
        screen.ids.creditor.text = claim.creditor if claim else ""
        screen.ids.principal.text = str(claim.principal) if claim else "0"
        screen.ids.costs.text = str(claim.court_costs) if claim else "0"
        screen.ids.fixed_interest.text = str(claim.fixed_interest) if claim else "0"
        screen.ids.fixed_penalty.text = str(claim.fixed_penalty) if claim else "0"
        screen.ids.continuous_penalty.text = str(claim.continuous_penalty) if claim else "0"
        screen.ids.interest_start.text = claim.interest_start.isoformat() if claim and claim.interest_start else ""
        screen.ids.interest_end.text = claim.interest_end.isoformat() if claim and claim.interest_end else ""
        screen.ids.interest_stop_date.text = (
            claim.interest_stop_date.isoformat() if claim and claim.interest_stop_date else ""
        )
        screen.ids.is_guarantee_claim.active = bool(claim and claim.is_guarantee_claim)
        screen.ids.pd_bankruptcy_date.text = (
            claim.principal_debtor_bankruptcy_date.isoformat()
            if claim and claim.principal_debtor_bankruptcy_date
            else ""
        )
        screen.ids.lending_type.text = (
            LENDING_TYPE_LABELS.get(claim.lending_type, "不适用/普通案件") if claim else "不适用/普通案件"
        )
        screen.ids.interest_cap_rate.text = _fmt_pct(claim.interest_cap_annual_rate) if claim else ""
        screen.ids.interest_cap_day_basis.text = (
            str(claim.interest_cap_day_basis)
            if claim and claim.interest_cap_day_basis in (360, 365)
            else "沿用全局"
        )
        screen.ids.double_exclusions.text = (
            "\n".join(
                f"{e.start.isoformat()},{e.end.isoformat()},{e.reason}" if e.reason else f"{e.start.isoformat()},{e.end.isoformat()}"
                for e in claim.double_exclusions
            )
            if claim and claim.double_exclusions
            else ""
        )
        self._segments = [
            {
                "start": seg.start.isoformat() if seg.start else "",
                "end": seg.end.isoformat() if seg.end else "",
                "annual": _fmt_pct(seg.annual_rate),
                "multiple": str(seg.lpr_multiple) if seg.lpr_multiple is not None else "",
                "plus": str(seg.lpr_plus) if seg.lpr_plus is not None else "",
                "term": seg.lpr_term or "1y",
                "label": seg.label or "",
                "is_continuous_penalty": bool(seg.is_continuous_penalty),
            }
            for seg in (claim.rate_segments if claim else [])
        ]
        screen.ids.payments.text = (
            "\n".join(
                f"{p.date.isoformat()},{p.amount},{guide_content.payment_kind_label(p.kind)}"
                for p in claim.payments
            )
            if claim
            else ""
        )
        screen.ids.priority_type.text = (
            PRIORITY_LABELS.get(claim.priority.type, "无优先权（普通债权）") if claim else "无优先权（普通债权）"
        )
        screen.ids.secured.text = (
            str(claim.priority.secured_amount) if claim and claim.priority.secured_amount is not None else ""
        )
        # ---- 优先权关联标的物 / 顺位 / 登记 / 权利范围（第二阶段）----
        assets = self.controller.task_assets() if self.controller is not None else []
        self._priority_asset_map = {"未关联标的物": ""}
        for asset in assets:
            self._priority_asset_map[f"{asset.asset_name}（{asset.asset_id[-6:]}）"] = asset.asset_id
        self.priority_asset_display = list(self._priority_asset_map.keys())
        current_asset = claim.priority.asset_id if claim else ""
        asset_label = next((lab for lab, aid in self._priority_asset_map.items() if aid == current_asset), "未关联标的物")
        screen.ids.priority_asset.text = asset_label
        screen.ids.priority_rank.text = (
            str(claim.priority.rank) if claim and claim.priority.rank is not None else ""
        )
        registered = claim.priority.registered if claim else None
        screen.ids.priority_registered.text = "已登记" if registered is True else ("未登记" if registered is False else "未核实")
        screen.ids.priority_reg_date.text = (
            claim.priority.registration_date.isoformat() if claim and claim.priority.registration_date else ""
        )
        screen.ids.priority_scope.text = (claim.priority.scope if claim else "") or ""
        screen.ids.priority_overdue_unclaimed.active = bool(claim and claim.priority.overdue_unclaimed)
        screen.ids.priority_actor.text = self.controller.repo.get_setting("operator", "") if self.controller else ""
        if claim is not None and claim.priority.verified:
            who = (claim.priority.verification or {}).get("actor", "")
            screen.ids.priority_state.text = f"优先权已核对（{who}）"
        else:
            screen.ids.priority_state.text = "优先权尚未核对：保存后点「确认优先权已核对」" if claim and not claim.priority.is_none else ""
        self._claim_draft = {}
        draft = self.controller.repo.get_draft(self._claim_draft_key())
        if draft:
            self._claim_draft = dict(draft)
            self._apply_claim_draft(draft)
        self.render_segments()
        self.sm.current = "claim_edit"

    def _apply_claim_draft(self, draft: dict) -> None:
        screen = self.sm.get_screen("claim_edit")
        mapping = {
            "creditor": screen.ids.creditor,
            "principal": screen.ids.principal,
            "court_costs": screen.ids.costs,
            "fixed_interest": screen.ids.fixed_interest,
            "fixed_penalty": screen.ids.fixed_penalty,
            "continuous_penalty": screen.ids.continuous_penalty,
            "interest_start": screen.ids.interest_start,
            "interest_end": screen.ids.interest_end,
            "interest_stop_date": screen.ids.interest_stop_date,
            "pd_bankruptcy_date": screen.ids.pd_bankruptcy_date,
            "interest_cap_rate": screen.ids.interest_cap_rate,
            "double_exclusions": screen.ids.double_exclusions,
            "payments": screen.ids.payments,
            "secured_amount": screen.ids.secured,
        }
        for key, widget in mapping.items():
            if key in draft:
                widget.text = str(draft[key] or "")
        lt_label = draft.get("lending_type_label")
        if lt_label in LENDING_TYPE_LABELS.values():
            screen.ids.lending_type.text = lt_label
        cb_label = draft.get("interest_cap_day_basis_label")
        if cb_label in ("沿用全局", "365", "360"):
            screen.ids.interest_cap_day_basis.text = cb_label
        label = draft.get("priority_label")
        if label in PRIORITY_LABELS.values():
            screen.ids.priority_type.text = label
        segments = draft.get("segments")
        if isinstance(segments, list) and segments:
            self._segments = [dict(seg) for seg in segments if isinstance(seg, dict)]

    def _validate_claim_field_inline(self, field: str, text: str) -> None:
        if self.sm is None or not self.sm.has_screen("claim_edit"):
            return
        s = self.sm.get_screen("claim_edit")
        if field == "principal" and "principal_err" in s.ids:
            ok, err = accessibility.validate_money_field(text, "债权本金", allow_empty=True, allow_zero=True)
            s.ids.principal_err.text = "" if ok else err
        elif field == "interest_start" and "interest_start_err" in s.ids:
            ok, err = accessibility.validate_date_field(text, "利息起算日", required=False)
            s.ids.interest_start_err.text = "" if ok else err
        elif field == "interest_end" and "interest_end_err" in s.ids:
            ok, err = accessibility.validate_date_field(text, "利息止算日", required=False)
            s.ids.interest_end_err.text = "" if ok else err

    def on_claim_field(self, field: str, text: str) -> None:
        self._validate_claim_field_inline(field, text)
        if not self.current_case or self.controller is None:
            return
        self._claim_draft[field] = text
        Clock.unschedule(self._persist_claim_draft)
        Clock.schedule_once(self._persist_claim_draft, 0.4)

    def _persist_claim_draft(self, *_args) -> None:
        if not self.current_case or not self._claim_draft:
            return
        try:
            data = dict(self._claim_draft)
            if self._segments:
                data["segments"] = [dict(seg) for seg in self._segments]
            self.controller.repo.save_draft(self._claim_draft_key(), data)
        except Exception:
            pass

    def back_to_case(self) -> None:
        self.refresh_claims()
        if self.sm is not None:
            self.sm.current = "case_edit"

    # ---------- 利率分段（表格化编辑） ----------
    SEGMENT_TERMS = (("1年期", "1y"), ("5年期以上", "5y"))

    def _segment_summary(self, seg: dict) -> str:
        start = seg.get("start") or "未填起算日"
        end = seg.get("end") or "至下一段 / 截止日"
        if seg.get("multiple"):
            term = "5年期以上" if seg.get("term") == "5y" else "1年期"
            rate = f"LPR×{seg['multiple']}（{term}）"
        elif seg.get("annual"):
            rate = f"年利率 {seg['annual']}%"
        elif seg.get("plus"):
            rate = f"LPR 加点 {seg['plus']}%"
        else:
            rate = "待填利率"
        label = f"　{seg['label']}" if seg.get("label") else ""
        tag = "[连续违约金] " if seg.get("is_continuous_penalty") else ""
        return f"{start} ~ {end}\n{tag}{rate}{label}"

    def render_segments(self) -> None:
        if self.sm is None or not self.sm.has_screen("claim_edit"):
            return
        table = self.sm.get_screen("claim_edit").ids.segment_list
        table.clear_widgets()
        if not self._segments:
            lbl = Label(
                text="暂无利率段：不填即按「不计一般利息」处理。",
                font_name=self.font_name,
                font_size=self.fs_hint,
                color=self.c_muted,
                size_hint_y=None,
                halign="left",
                valign="top",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(6), dp(80)), None)))
            lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(28), ts[1] + dp(4))))
            table.add_widget(lbl)
            return
        row_h = max(dp(58), self.btn_sm_h + dp(14))
        del_w = dp(76) if self.elder_mode else dp(62)
        for index, seg in enumerate(self._segments):
            row = BoxLayout(orientation="horizontal", size_hint_y=None, height=row_h, spacing=self.gap_sm)
            btn = RowButton(text=self._segment_summary(seg))
            btn.height = row_h
            btn.bind(on_release=lambda _b, i=index: self.edit_segment(i))
            remove = DangerButton(text="删除", size_hint_x=None, width=del_w, height=row_h)
            remove.bind(on_release=lambda _b, i=index: self.delete_segment(i))
            row.add_widget(btn)
            row.add_widget(remove)
            table.add_widget(row)

    def add_rate_segment(self) -> None:
        screen = self.sm.get_screen("claim_edit")
        self._segments.append(
            {
                "start": (screen.ids.interest_start.text or "").strip() if not self._segments else "",
                "end": "",
                "annual": "",
                "multiple": "",
                "plus": "",
                "term": "1y",
                "label": "",
                "is_continuous_penalty": False,
            }
        )
        self.render_segments()
        self.edit_segment(len(self._segments) - 1)

    def delete_segment(self, index: int) -> None:
        if not (0 <= index < len(self._segments)):
            return
        seg_copy = dict(self._segments[index])
        summary = self._segment_summary(seg_copy).replace("\n", " ")

        def _do() -> None:
            if not (0 <= index < len(self._segments)):
                return
            del self._segments[index]
            self.render_segments()
            self._persist_claim_draft()

            def _undo() -> None:
                pos = min(index, len(self._segments))
                self._segments.insert(pos, dict(seg_copy))
                self.render_segments()
                self._persist_claim_draft()

            self.record_undo("删除利率分段", _undo)
            self.toast("已删除利率分段（可点上方「撤销」恢复）")

        self.confirm("删除利率分段", f"确定删除该利率段吗？\n{summary}", _do)

    def edit_segment(self, index: int) -> None:
        if not (0 <= index < len(self._segments)) or self.sm is None:
            return
        seg = self._segments[index]
        btn_h = max(dp(44), self.btn_sm_h)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)
        grid = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm)
        grid.bind(minimum_height=grid.setter("height"))

        def caption(text: str) -> Label:
            lbl = Label(
                text=text,
                font_name=self.font_name,
                font_size=self.fs_label,
                color=self.c_text,
                bold=True,
                size_hint_y=None,
                halign="left",
                valign="middle",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
            lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(22), ts[1] + dp(4))))
            return lbl

        start_in = FormInput(text=seg.get("start", ""), hint_text="点「选日期」或填 YYYY-MM-DD")
        end_in = FormInput(text=seg.get("end", ""), hint_text="留空=接下一段或截止日")
        pick_w = dp(92) if self.elder_mode else dp(74)
        row_h = max(self.input_h, btn_h)

        start_row = BoxLayout(size_hint_y=None, height=row_h, spacing=self.gap_sm)
        start_pick = GhostButton(text="选日期", size_hint_x=None, width=pick_w, height=row_h)
        start_pick.bind(on_release=lambda *_: self.open_date_picker(start_in))
        start_row.add_widget(start_in)
        start_row.add_widget(start_pick)

        end_row = BoxLayout(size_hint_y=None, height=row_h, spacing=self.gap_sm)
        end_pick = GhostButton(text="选日期", size_hint_x=None, width=pick_w, height=row_h)
        end_pick.bind(on_release=lambda *_: self.open_date_picker(end_in))
        end_row.add_widget(end_in)
        end_row.add_widget(end_pick)

        annual_in = MoneyInput(text=seg.get("annual", ""), hint_text="年利率 % 如 6", max_decimals=4)
        mult_in = MoneyInput(text=seg.get("multiple", ""), hint_text="或 LPR 倍数 如 1.5", max_decimals=4)
        term_sp = FormSpinner(
            text="5年期以上" if seg.get("term") == "5y" else "1年期",
            values=[label for label, _code in self.SEGMENT_TERMS],
        )
        kind_sp = FormSpinner(
            text="连续违约金（不计入加倍基数）" if seg.get("is_continuous_penalty") else "一般债务利息",
            values=("一般债务利息", "连续违约金（不计入加倍基数）"),
        )
        label_in = FormInput(text=seg.get("label", ""), hint_text="说明（可空）如：判决主文第一项")
        for widget, title in (
            (start_row, "本段起算日"),
            (end_row, "本段止算日"),
            (annual_in, "年利率（%）"),
            (mult_in, "LPR 倍数"),
            (term_sp, "LPR 期限"),
            (kind_sp, "性质（内部办案参考）"),
            (label_in, "备注"),
        ):
            grid.add_widget(caption(title))
            grid.add_widget(widget)
        msg = Label(
            text="",
            font_name=self.font_name,
            font_size=self.fs_hint,
            color=self.c_danger,
            size_hint_y=None,
            halign="left",
            valign="middle",
        )
        msg.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
        msg.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(24), ts[1] + dp(4))))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(grid)
        box.add_widget(scroll)
        box.add_widget(msg)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        b_ok = PrimaryButton(text="保存本段", height=btn_h)
        b_cancel = GhostButton(text="取消", height=btn_h)
        btns.add_widget(b_ok)
        btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(title=f"第 {index + 1} 段利率", content=box, size_hint=(0.95, 0.92), title_size=self.fs_title)

        def _submit(*_args) -> None:
            try:
                seg_start = parse_date(start_in.text, "利率段起算日")
                seg_end = parse_date(end_in.text, "利率段止算日")
                if seg_start is None:
                    raise ValueError("请填本段起算日")
                if seg_end and seg_end < seg_start:
                    raise ValueError("止算日不能早于起算日")
                annual = annual_in.text.strip()
                mult = mult_in.text.strip()
                if annual and mult:
                    raise ValueError("年利率与 LPR 倍数只填一个")
                if not annual and not mult and not seg.get("plus"):
                    raise ValueError("请填年利率或 LPR 倍数")
            except ValueError as exc:
                msg.text = str(exc)
                return
            self._segments[index] = {
                "start": seg_start.isoformat(),
                "end": seg_end.isoformat() if seg_end else "",
                "annual": annual,
                "multiple": mult,
                "plus": seg.get("plus", ""),
                "term": "5y" if "5" in term_sp.text else "1y",
                "label": label_in.text.strip(),
                "is_continuous_penalty": kind_sp.text.startswith("连续违约金"),
            }
            popup.dismiss()
            self.render_segments()
            self._persist_claim_draft()

        b_ok.bind(on_release=_submit)
        b_cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=self._schedule_redraw)
        popup.open()
        return popup

    def open_payment_quick_add(self):
        """按日历添加一笔清偿记录（回填到清偿记录文本框，不改原有手动录入与计息抵充逻辑）。"""
        if self.sm is None or not self.sm.has_screen("claim_edit"):
            return None
        screen = self.sm.get_screen("claim_edit")
        btn_h = max(dp(44), self.btn_sm_h)
        pick_w = dp(92) if self.elder_mode else dp(74)
        row_h = max(self.input_h, btn_h)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)

        date_in = FormInput(text="", hint_text="点「选日期」或填 YYYY-MM-DD")
        date_row = BoxLayout(size_hint_y=None, height=row_h, spacing=self.gap_sm)
        pick_btn = GhostButton(text="选日期", size_hint_x=None, width=pick_w, height=row_h)
        pick_btn.bind(on_release=lambda *_: self.open_date_picker(date_in))
        date_row.add_widget(date_in)
        date_row.add_widget(pick_btn)

        amt_in = MoneyInput(text="", hint_text="清偿金额（元），如 20000")
        kind_sp = FormSpinner(text="扣划", values=("扣划", "自愿履行", "拍卖抵扣", "其他"))
        msg = Label(
            text="",
            font_name=self.font_name,
            font_size=self.fs_hint,
            color=self.c_danger,
            size_hint_y=None,
            height=dp(24),
            halign="left",
        )
        msg.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
        for title_txt, widget in (("清偿日期", date_row), ("清偿金额（元）", amt_in), ("清偿方式", kind_sp)):
            lbl = Label(
                text=title_txt,
                font_name=self.font_name,
                font_size=self.fs_label,
                bold=True,
                color=self.c_text,
                size_hint_y=None,
                height=dp(24),
                halign="left",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
            box.add_widget(lbl)
            box.add_widget(widget)
        box.add_widget(msg)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        b_ok = PrimaryButton(text="添加到清偿记录", height=btn_h)
        b_cancel = GhostButton(text="取消", height=btn_h)
        btns.add_widget(b_ok)
        btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(title="按日历添加清偿记录", content=box, size_hint=(0.95, 0.72), title_size=self.fs_title)

        def _submit(*_args) -> None:
            try:
                p_date = parse_date(date_in.text, "清偿日期")
                if p_date is None:
                    raise ValueError("请选择或填写清偿日期")
                p_amt = parse_money(amt_in.text, "清偿金额")
                if p_amt <= Decimal("0"):
                    raise ValueError("清偿金额必须大于 0")
            except ValueError as exc:
                msg.text = str(exc)
                return
            line = f"{p_date.isoformat()},{p_amt},{kind_sp.text}"
            existing = (screen.ids.payments.text or "").strip()
            screen.ids.payments.text = f"{existing}\n{line}" if existing else line
            popup.dismiss()
            self.toast(f"已添加清偿记录：{line}")

        b_ok.bind(on_release=_submit)
        b_cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=self._schedule_redraw)
        popup.open()
        return popup

    def open_exclusion_quick_add(self):
        """按日历添加一段加倍利息排除区间（闭区间：起始日,截止日,原因）。"""
        if self.sm is None or not self.sm.has_screen("claim_edit"):
            return None
        screen = self.sm.get_screen("claim_edit")
        btn_h = max(dp(44), self.btn_sm_h)
        pick_w = dp(92) if self.elder_mode else dp(74)
        row_h = max(self.input_h, btn_h)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)

        s_in = FormInput(text="", hint_text="起始日 YYYY-MM-DD")
        s_row = BoxLayout(size_hint_y=None, height=row_h, spacing=self.gap_sm)
        s_pick = GhostButton(text="选日期", size_hint_x=None, width=pick_w, height=row_h)
        s_pick.bind(on_release=lambda *_: self.open_date_picker(s_in))
        s_row.add_widget(s_in)
        s_row.add_widget(s_pick)

        e_in = FormInput(text="", hint_text="截止日 YYYY-MM-DD")
        e_row = BoxLayout(size_hint_y=None, height=row_h, spacing=self.gap_sm)
        e_pick = GhostButton(text="选日期", size_hint_x=None, width=pick_w, height=row_h)
        e_pick.bind(on_release=lambda *_: self.open_date_picker(e_in))
        e_row.add_widget(e_in)
        e_row.add_widget(e_pick)

        reason_in = FormInput(text="中止执行", hint_text="原因（如：中止执行 / 暂缓执行）")
        msg = Label(
            text="",
            font_name=self.font_name,
            font_size=self.fs_hint,
            color=self.c_danger,
            size_hint_y=None,
            height=dp(24),
            halign="left",
        )
        msg.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
        for title_txt, widget in (("排除起始日", s_row), ("排除截止日", e_row), ("原因", reason_in)):
            lbl = Label(
                text=title_txt,
                font_name=self.font_name,
                font_size=self.fs_label,
                bold=True,
                color=self.c_text,
                size_hint_y=None,
                height=dp(24),
                halign="left",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
            box.add_widget(lbl)
            box.add_widget(widget)
        box.add_widget(msg)
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        b_ok = PrimaryButton(text="添加到排除区间", height=btn_h)
        b_cancel = GhostButton(text="取消", height=btn_h)
        btns.add_widget(b_ok)
        btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(title="按日历添加加倍利息排除区间", content=box, size_hint=(0.95, 0.72), title_size=self.fs_title)

        def _submit(*_args) -> None:
            try:
                d1 = parse_date(s_in.text, "排除起始日")
                d2 = parse_date(e_in.text, "排除截止日")
                if d1 is None or d2 is None:
                    raise ValueError("请填写排除起始日和截止日")
                if d2 < d1:
                    raise ValueError("截止日不能早于起始日")
            except ValueError as exc:
                msg.text = str(exc)
                return
            reason = (reason_in.text or "").strip().replace(",", "，") or "中止执行"
            line = f"{d1.isoformat()},{d2.isoformat()},{reason}"
            existing = (screen.ids.double_exclusions.text or "").strip()
            screen.ids.double_exclusions.text = f"{existing}\n{line}" if existing else line
            popup.dismiss()
            self.toast(f"已添加排除区间：{line}")

        b_ok.bind(on_release=_submit)
        b_cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=self._schedule_redraw)
        popup.open()
        return popup


    def _segments_to_models(self) -> list[RateSegment]:
        models: list[RateSegment] = []
        for seg in sorted(self._segments, key=lambda x: x.get("start") or "9999"):
            seg_start = parse_date(seg.get("start", ""), "利率段起算日")
            if seg_start is None:
                continue
            seg_end = parse_date(seg.get("end", ""), "利率段止算日")
            annual = (seg.get("annual") or "").strip()
            mult = (seg.get("multiple") or "").strip()
            plus = (seg.get("plus") or "").strip()
            models.append(
                RateSegment(
                    start=seg_start,
                    end=seg_end,
                    annual_rate=Decimal(annual) / Decimal("100") if annual else None,
                    lpr_multiple=Decimal(mult) if mult else None,
                    lpr_plus=Decimal(plus) if plus else None,
                    lpr_term=seg.get("term") or "1y",
                    label=seg.get("label") or "",
                    is_continuous_penalty=bool(seg.get("is_continuous_penalty", False)),
                )
            )
        return models

    def save_claim(self) -> None:
        if not self.current_case or self.controller is None or self.sm is None:
            return
        if not self._begin_op("save_claim"):
            return
        try:
            screen = self.sm.get_screen("claim_edit")
            existing = (
                self.current_case.claims[self.claim_index]
                if self.claim_index is not None and self.claim_index < len(self.current_case.claims)
                else None
            )
            try:
                start = parse_date(screen.ids.interest_start.text, "计息起算日")
                interest_end = parse_date(screen.ids.interest_end.text, "计息止算日")
                interest_stop_date = parse_date(screen.ids.interest_stop_date.text, "全部利息停止日")
                if start and interest_end and interest_end < start:
                    raise ValueError("止算日不能早于计息起算日")
                double_exclusions: list[ExclusionPeriod] = []
                for line in (screen.ids.double_exclusions.text or "").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    parts = [p.strip() for p in line.replace("，", ",").split(",")]
                    if len(parts) < 2:
                        raise ValueError("排除区间格式应为：起始日,截止日,原因")
                    ex_s = parse_date(parts[0], "排除起始日")
                    ex_e = parse_date(parts[1], "排除截止日")
                    if ex_s is None or ex_e is None:
                        raise ValueError("排除区间起始日和截止日不能为空")
                    double_exclusions.append(
                        ExclusionPeriod(start=ex_s, end=ex_e, reason=",".join(parts[2:]) if len(parts) > 2 else "")
                    )
                segments = self._segments_to_models()
                if not start and segments:
                    start = segments[0].start
                payments = []
                for line in (screen.ids.payments.text or "").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    parts = [p.strip() for p in line.replace("，", ",").split(",")]
                    if len(parts) < 2:
                        raise ValueError("清偿记录格式应为：日期,金额,方式")
                    payments.append(
                        Payment(
                            date=parse_date(parts[0], "清偿日期"),
                            amount=parse_money(parts[1], "清偿金额"),
                            kind=guide_content.payment_kind_code(parts[2] if len(parts) > 2 else ""),
                        )
                    )
                priority_label = screen.ids.priority_type.text
                ptype = next((k for k, v in PRIORITY_LABELS.items() if v == priority_label), "none")
                asset_label = screen.ids.priority_asset.text
                asset_id = getattr(self, "_priority_asset_map", {}).get(asset_label, "")
                rank_text = screen.ids.priority_rank.text.strip()
                rank = int(rank_text) if rank_text else None
                reg_label = screen.ids.priority_registered.text
                registered = True if reg_label == "已登记" else (False if reg_label == "未登记" else None)
                reg_text = screen.ids.priority_reg_date.text.strip()
                reg_date = parse_date(reg_text, "登记日期") if reg_text else None
                lt_label = screen.ids.lending_type.text
                lending_type = next((k for k, v in LENDING_TYPE_LABELS.items() if v == lt_label), "")
                cap_rate_text = screen.ids.interest_cap_rate.text.strip()
                cap_rate: Decimal | None = None
                if cap_rate_text:
                    try:
                        cap_rate = Decimal(cap_rate_text) / Decimal("100")
                    except InvalidOperation as exc:
                        raise ValueError("利率上限年利率格式不正确") from exc
                cap_basis_text = screen.ids.interest_cap_day_basis.text.strip()
                cap_day_basis = 360 if cap_basis_text == "360" else (365 if cap_basis_text == "365" else None)
                claim = Claim(
                    id=existing.id if existing is not None else new_entity_id("CL"),
                    creditor=screen.ids.creditor.text.strip() or "未命名债权人",
                    principal=parse_money(screen.ids.principal.text, "判决本金"),
                    court_costs=parse_money(screen.ids.costs.text, "诉讼费等费用"),
                    fixed_interest=parse_money(screen.ids.fixed_interest.text, "固定利息"),
                    fixed_penalty=parse_money(screen.ids.fixed_penalty.text, "固定违约金"),
                    continuous_penalty=parse_money(screen.ids.continuous_penalty.text, "连续违约金"),
                    fixed_interest_date=existing.fixed_interest_date if existing else None,
                    rate_segments=segments,
                    interest_start=start,
                    interest_end=interest_end,
                    payments=payments,
                    priority=Priority(
                        type=ptype,
                        secured_amount=parse_money(screen.ids.secured.text, "优先受偿限额")
                        if screen.ids.secured.text.strip()
                        else None,
                        subject=existing.priority.subject if existing else "",
                        registered=registered,
                        rank=rank,
                        note=existing.priority.note if existing else "",
                        asset_id=asset_id if ptype != "none" else "",
                        registration_date=reg_date,
                        scope=screen.ids.priority_scope.text.strip(),
                        overdue_unclaimed=screen.ids.priority_overdue_unclaimed.active,
                    ),
                    note=existing.note if existing else "",
                    interest_base_fixed=existing.interest_base_fixed if existing else False,
                    double_exclusions=double_exclusions,
                    interest_stop_date=interest_stop_date,
                    is_guarantee_claim=screen.ids.is_guarantee_claim.active,
                    principal_debtor_bankruptcy_date=parse_date(
                        screen.ids.pd_bankruptcy_date.text, "主债务人破产受理日"
                    ),
                    lending_type=lending_type,
                    interest_cap_annual_rate=cap_rate,
                    interest_cap_day_basis=cap_day_basis,
                )
                if ptype != "none" and not claim.priority.asset_id:
                    self.sm.get_screen("claim_edit").ids.claim_msg.text = (
                        "提示：优先权尚未关联执行标的物，未关联前不能优先受偿，也不能正式导出。"
                    )
            except ValueError as exc:
                screen.ids.claim_msg.text = str(exc)
                return
            screen.ids.claim_msg.text = ""
            if self.claim_index is None:
                self.controller.add_claim(self.current_case, claim)
            else:
                self.controller.replace_claim(self.current_case, self.claim_index, claim)
            self.controller.repo.clear_draft(self._claim_draft_key())
            self._claim_draft = {}
            self.current_case = self.controller.case(self.current_case.id)
            self.claim_index = None
            self.refresh_claims()
            self.sm.current = "case_edit"
            self.toast("债权已保存")
        finally:
            self._end_op("save_claim")

    def verify_current_priority(self) -> None:
        """核对并确认当前债权的优先权（必须已保存且信息完整，不能绕过缺失项）。"""
        if self.controller is None or self.sm is None or self.current_case is None:
            return
        screen = self.sm.get_screen("claim_edit")
        if self.claim_index is None:
            screen.ids.priority_state.text = "请先保存该债权，再点「确认优先权已核对」。"
            self.toast("请先保存债权")
            return
        actor = screen.ids.priority_actor.text.strip() or self.controller.repo.get_setting("operator", "")
        try:
            priority = self.controller.verify_priority(
                self.current_case.id, self.claim_index, actor, note=""
            )
        except Exception as exc:
            screen.ids.priority_state.text = f"未完成核对：{exc}"
            self.toast("优先权信息不完整，暂不能确认")
            return
        who = (priority.verification or {}).get("actor", "")
        screen.ids.priority_state.text = f"优先权已核对（{who}）：请返回重新核算与复核"
        screen.ids.claim_msg.text = "优先权已核对确认；数据已变动，需重新核算并完成人工复核。"
        self.toast("优先权已核对确认")

    def delete_current_claim(self) -> None:
        if not self.controller or not self.current_case or self.claim_index is None:
            self.back_to_case()
            return
        index = self.claim_index
        case_id = self.current_case.id
        claim = self.current_case.claims[index] if index < len(self.current_case.claims) else None
        claim_snap = claim.to_dict() if claim is not None else None
        creditor_name = claim.creditor if claim else "该债权"

        def _do() -> None:
            self.controller.repo.clear_draft(self._claim_draft_key())
            self.controller.remove_claim(self.current_case, index)
            self.claim_index = None
            self.current_case = self.controller.case(case_id)

            if claim_snap is not None:

                def _undo() -> None:
                    if self.controller is None:
                        return
                    target_case = self.controller.case(case_id)
                    if target_case is None:
                        return
                    restored = Claim.from_dict(claim_snap)
                    pos = min(index, len(target_case.claims))
                    target_case.claims.insert(pos, restored)
                    self.controller.save_case(target_case)
                    self.current_case = self.controller.case(case_id)
                    self.refresh_claims()

                self.record_undo(f"删除债权「{creditor_name}」", _undo)

            self.refresh_claims()
            self.sm.current = "case_edit"
            self.toast("债权已删除（可点上方「撤销」立即恢复）")

        self.confirm(
            "删除债权",
            f"确定删除「{creditor_name}」吗？删除后支持通过上方「撤销」恢复。",
            _do,
        )
