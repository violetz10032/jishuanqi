"""快速计算单页入口（默认入口，适用于单一被执行人、单笔普通到账、无复杂优先权的常见案件）。

设计边界与交互优化：
- 弹窗选择优先：被执行人、参与案件（含搜索/多选/看详情）、分配方式与基数均支持简洁弹窗点选回填；
- 就地提醒：金额、费用、分配方式旁用通俗短句说明填什么与易错点；仅在异常或法律风险时展示醒目警告；
- 渐进式操作：默认只显示必要项，提供「没有 / 有 / 不清楚」特殊情况三态判断，选「有」才展开复杂情形提示，选「不清楚」提醒核实且绝不自动当作没有；
- 自动读取与实时重算：修改金额/费用后实时预览净额并自动调用核心引擎更新结果；
- 结果清晰：首行展示可分配总额与各案件分配额、依据、清偿比例与剩余余额，详细计算过程收在「查看详细计算过程」弹窗入口。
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
            text: "常见案件一页算完：选好案件 → 填到账金额 → 自动出结果；有标的物、优先权或多被执行人请转完整计算"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height
                Card:
                    SectionHead:
                        text: "① 选择被执行人与参与案件（自动读取余额）"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(46)
                        spacing: dp(6)
                        FormSpinner:
                            id: quick_debtor
                            text: "请选择被执行人"
                            values: ("暂无已有案件",)
                            on_text: app.on_quick_debtor_change(self.text)
                        GhostButton:
                            text: "搜索选人"
                            size_hint_x: None
                            width: dp(84)
                            height: dp(46)
                            on_release: app.open_quick_debtor_picker()
                    FieldHint:
                        text: "自动读取本机已有案件与剩余债权；同名字不等于同一主体，点下方「勾选案件」可逐案核对并查看详情。"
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
                        height: dp(42)
                        spacing: dp(6)
                        GhostButton:
                            text: "勾选案件 / 看详情"
                            height: dp(42)
                            on_release: app.open_quick_case_picker()
                        GhostButton:
                            text: "新增 / 管理案件"
                            height: dp(42)
                            on_release: app.quick_manage_cases()
                Card:
                    SectionHead:
                        text: "② 是否有特殊情况？"
                    FieldHint:
                        text: "例如：房产/车辆等拍卖变卖款、多个被执行人、抵押/工程款等优先权、来源不明款项、破产或刑事涉案。"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(42)
                        spacing: dp(6)
                        ChoicePill:
                            id: quick_sp_no
                            text: "没有"
                            active: False
                            on_release: app.set_quick_special_state("no")
                        ChoicePill:
                            id: quick_sp_yes
                            text: "有"
                            active: False
                            on_release: app.set_quick_special_state("yes")
                        ChoicePill:
                            id: quick_sp_unknown
                            text: "不清楚"
                            active: True
                            on_release: app.set_quick_special_state("unknown")
                    FieldHint:
                        id: quick_special_hint
                        text: "当前选「不清楚」：系统不会自动当作“没有”，仅可试算草稿，请核实后再确定方案。"
                    CollapsibleBox:
                        id: quick_special_box
                        open: root.special_open
                        AlertBanner:
                            id: quick_special_banner
                            level: "warn"
                            text: "存在特殊情况时不能仅按简单普通到账直接定案，请转入「完整计算」逐项登记标的物、优先权或责任关系（已填金额与案件会自动带入）。"
                        PrimaryButton:
                            text: "带入当前数据，转入完整计算 →"
                            height: dp(44)
                            on_release: app.escalate_quick_to_full()
                AlertBanner:
                    id: quick_alert
                    level: "danger"
                    text: ""
                Card:
                    SectionHead:
                        text: "③ 输入到账金额与分配方式（修改金额自动重算）"
                    FieldLabel:
                        text: "本次实际到账金额（元）"
                    FormInput:
                        id: quick_amount
                        input_type: "number"
                        input_filter: "float"
                        hint_text: "如 60000"
                        on_text: app.on_quick_input_change()
                    FieldHint:
                        text: "填本次真正到账的钱；不要把还没到账的评估价或全部债权总额填进来。"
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
                                on_text: app.on_quick_input_change()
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
                                on_text: app.on_quick_input_change()
                    FieldHint:
                        id: quick_net_preview
                        text: "没有要扣除的费用保持 0 即可，注意不要重复扣除已经扣过的费用。"
                    FieldLabel:
                        text: "分配方式"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(46)
                        spacing: dp(6)
                        FormSpinner:
                            id: quick_mode
                            text: "按债权比例分配"
                            values: ("按债权比例分配", "按执行措施先后顺序受偿")
                            on_text: app.on_quick_input_change()
                        GhostButton:
                            text: "选方式"
                            size_hint_x: None
                            width: dp(74)
                            height: dp(46)
                            on_release: app.open_quick_mode_picker()
                    FieldHint:
                        text: "钱不够还清所有人时通常选「按比例」；法律或判决要求排先后时选「按顺序」。"
                    GhostButton:
                        id: quick_more_toggle
                        text: "更多条件：分配基数与截止日期（一般保持默认即可） ▾"
                        height: dp(40)
                        on_release: root.toggle_adv()
                    CollapsibleBox:
                        id: quick_more_box
                        open: root.adv_open
                        FieldLabel:
                            text: "分配基数"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormSpinner:
                                id: quick_basis
                                text: "按尚未清偿本金"
                                values: ("按尚未清偿本金", "按剩余债权总额")
                                on_text: app.on_quick_input_change()
                            GhostButton:
                                text: "选基数"
                                size_hint_x: None
                                width: dp(74)
                                height: dp(46)
                                on_release: app.open_quick_basis_picker()
                        FieldHint:
                            text: "按比例分时用什么作分母：默认「按尚未清偿本金」，如需把利息算入比例再改选总额。"
                        FieldLabel:
                            text: "核算截止日期"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(44)
                            spacing: dp(6)
                            FormInput:
                                id: quick_cutoff
                                hint_text: "YYYY-MM-DD（默认今天）"
                                on_text: app.on_quick_input_change()
                            GhostButton:
                                text: "选日期"
                                size_hint_x: None
                                width: dp(72)
                                height: dp(44)
                                on_release: app.open_date_picker(quick_cutoff)
                        FieldHint:
                            text: "一般填案款到账日或评议日，利息算到这一天为止。"
                    PrimaryButton:
                        id: quick_calc_btn
                        text: "计算 / 重新计算"
                        height: dp(50)
                        on_release: app.run_quick_calc()
                Card:
                    SectionHead:
                        text: "④ 分配结果（草稿 · 同源引擎）"
                    MoneyText:
                        id: quick_result_head
                        text: "尚未计算"
                    Label:
                        id: quick_review_hint
                        text: "输入到账金额后会自动更新草稿结果；正式导出前须核实资金来源并完成复核。"
                        font_name: app.font_name
                        font_size: dp(11.5)
                        color: app.c_muted
                        size_hint_y: None
                        height: self.texture_size[1] + dp(4)
                        text_size: self.width, None
                        halign: "left"
                    AlertBanner:
                        id: quick_risk_banner
                        level: "warn"
                        text: ""
                    GridLayout:
                        id: quick_result_list
                        cols: 1
                        spacing: dp(6)
                        size_hint_y: None
                        height: self.minimum_height
                    GhostButton:
                        id: quick_detail_btn
                        text: "查看详细计算过程（本金 / 利息 / 抵充 / 依据）"
                        height: dp(42)
                        on_release: app.open_calc_process_popup()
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
