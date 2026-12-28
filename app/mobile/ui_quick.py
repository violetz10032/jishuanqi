"""快速计算单页入口（默认入口，适用于单一被执行人、单笔普通到账、无复杂优先权的常见案件）。

设计边界：
- 快速的是操作，不是法律判断：一页内自动读取已有案件/债权/余额、填金额与费用、选分配方式并直接出草稿结果；
- 遇到多被执行人、多个资金来源、标的物、优先权或责任关系不明时，明确提示转入「完整计算」；
- 与完整计算共用同一引擎与复核/闭合规则，须完成资金来源核实与人工复核后才能正式导出。
"""

from __future__ import annotations

from .ui_base import BaseScreen

KV_QUICK = """
# ==================== 快速计算（默认入口） ====================

<QuickCalcScreen>:
    name: "quick_calc"
    ScreenRoot:
        HeaderBar:
            GhostButton:
                text: "←"
                size_hint_x: None
                width: dp(48)
                height: dp(38)
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.goto_home()
            HeaderLabel:
                text: "快速计算"
            GhostButton:
                text: "完整计算"
                size_hint_x: None
                width: dp(84)
                height: dp(38)
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.escalate_quick_to_full()
        HintBar:
            text: "快速计算（默认入口）· 适用单被执行人、单笔普通到账、无优先权常见案件；复杂情形请转完整计算"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height
                Card:
                    SectionHead:
                        text: "① 自动读取已有案件与债权余额"
                    FormSpinner:
                        id: quick_debtor
                        text: "请选择被执行人"
                        values: ("暂无已有案件",)
                        on_text: app.on_quick_debtor_change(self.text)
                    Label:
                        id: quick_cases_summary
                        text: "正在读取已有案件与债权余额…"
                        font_name: app.font_name
                        font_size: dp(11.5)
                        color: app.c_muted
                        size_hint_y: None
                        height: self.texture_size[1] + dp(4)
                        text_size: self.width, None
                        halign: "left"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(40)
                        spacing: dp(6)
                        GhostButton:
                            text: "新增 / 管理案件"
                            height: dp(40)
                            on_release: app.quick_manage_cases()
                        GhostButton:
                            text: "转入完整计算 →"
                            height: dp(40)
                            on_release: app.escalate_quick_to_full()
                Label:
                    id: quick_alert
                    text: ""
                    font_name: app.font_name
                    font_size: dp(11.5)
                    color: app.c_danger
                    size_hint_y: None
                    height: self.texture_size[1] + dp(4) if self.text else 0
                    text_size: self.width, None
                    halign: "left"
                Card:
                    SectionHead:
                        text: "② 输入本次到位款并计算（修改金额可随时重算）"
                    FieldLabel:
                        text: "本次执行到位金额（元）"
                    FormInput:
                        id: quick_amount
                        input_type: "number"
                        input_filter: "float"
                        hint_text: "如 60000"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(76)
                        spacing: dp(6)
                        BoxLayout:
                            orientation: "vertical"
                            spacing: dp(2)
                            FieldLabel:
                                text: "执行费用（默认 0）"
                            FormInput:
                                id: quick_fee
                                text: "0"
                                input_type: "number"
                                input_filter: "float"
                                hint_text: "0"
                        BoxLayout:
                            orientation: "vertical"
                            spacing: dp(2)
                            FieldLabel:
                                text: "其他扣除（默认 0）"
                            FormInput:
                                id: quick_other
                                text: "0"
                                input_type: "number"
                                input_filter: "float"
                                hint_text: "0"
                    FieldLabel:
                        text: "分配方式"
                    FormSpinner:
                        id: quick_mode
                        text: "按债权比例分配"
                        values: ("按债权比例分配", "按执行措施先后顺序受偿")
                    FieldLabel:
                        text: "分配基数"
                    FormSpinner:
                        id: quick_basis
                        text: "按尚未清偿本金"
                        values: ("按尚未清偿本金", "按剩余债权总额")
                    FieldLabel:
                        text: "核算截止日期"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(44)
                        spacing: dp(6)
                        FormInput:
                            id: quick_cutoff
                            hint_text: "YYYY-MM-DD（默认今天）"
                        GhostButton:
                            text: "选日期"
                            size_hint_x: None
                            width: dp(72)
                            height: dp(44)
                            on_release: app.open_date_picker(quick_cutoff)
                    PrimaryButton:
                        id: quick_calc_btn
                        text: "计算 / 重新计算"
                        height: dp(50)
                        on_release: app.run_quick_calc()
                Card:
                    SectionHead:
                        text: "③ 分配结果（草稿 · 同源引擎）"
                    MoneyText:
                        id: quick_result_head
                        text: "尚未计算"
                    Label:
                        id: quick_review_hint
                        text: "填写到位金额并点击「计算 / 重新计算」；结果为草稿，须完成资金来源核实与人工复核后方可正式导出。"
                        font_name: app.font_name
                        font_size: dp(11)
                        color: app.c_muted
                        size_hint_y: None
                        height: self.texture_size[1] + dp(4)
                        text_size: self.width, None
                        halign: "left"
                    GridLayout:
                        id: quick_result_list
                        cols: 1
                        spacing: dp(6)
                        size_hint_y: None
                        height: self.minimum_height
        StepActionBar:
            GhostButton:
                text: "先出草稿"
                on_release: app.quick_draft_export()
            PrimaryButton:
                text: "去复核并正式导出"
                on_release: app.quick_goto_review()
        StatusLabel:
            id: status
"""


class QuickCalcScreen(BaseScreen):
    pass
