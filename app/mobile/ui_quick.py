"""快速计算单页入口（默认入口，适用于单一被执行人、单笔普通到账、无复杂优先权的常见案件）。

设计边界与交互原则：
- 默认页面只保留必要输入：选被执行人/案件、特殊情况判断、本次到账金额与费用（默认 0）；
- 先识别案件主体类型、参与分配条件及相关权利，再决定适用计算方式；
  单笔普通债权或已核实规则确定的内容自动处理，不要求用户重复选择；
  自然人/其他组织多笔普通债权须先判断参与分配条件，未核实时明确提醒，绝不擅自以默认值替代法律判断；
- 分配方式说明、分配基数、核算截止日期收进「更多设置」折叠区；
- 发现复杂情况时，按「发现问题 / 为何不能直接计算 / 需要核实 / 下一步操作」四要素明确提醒并引导转入完整计算；
- 与完整计算共用同一核心引擎与复核/闭合规则。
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
            text: "常见案件精简入口：核对案件 → 填到账金额 → 系统按已识别规则自动试算（复杂情形明确提示转完整计算）"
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
                        text: "自动读取本机已有案件与剩余债权；同名字不等于同一主体，点下方「勾选案件」可逐案核对详情。"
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
                        text: "例如：房产/车辆等处置款、多个被执行人、抵押/工程款等优先权、来源不明款项、破产或刑事涉案。"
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
                            text: "【发现问题】您已标记存在特殊情况（标的物/多主体/优先权/不明款/破产或刑民交叉）。\\n【为何不能直接计算】特殊情形不能按单一普通到账款直接简单分摊，否则会违反法定受偿顺序。\\n【需要核实】请核对标的物权属与处置费用、优先权登记与限额、多主体责任关系或破产/刑事裁定。\\n【下一步操作】点击下方按钮带入当前案件与金额，转入「完整计算」第 3 步逐项登记核实。"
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
                        text: "③ 输入到账金额并自动试算"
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
                        text: "没有要扣除的费用保持 0 即可；填好到账金额后会自动试算。"
                    InfoRow:
                        id: quick_mode_guide
                        text: "正在识别案件主体类型与适用分配条件…"
                    CollapsibleBox:
                        id: quick_part_box
                        open: root.part_open
                        FieldLabel:
                            text: "是否符合参与分配条件？（须先核实，不自动下结论）"
                        FieldHint:
                            text: "自然人/其他组织财产不能清偿全部债务且有债权人依法申请参与分配时，方可审查适用参与分配（R-01）。"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(40)
                            spacing: dp(6)
                            ChoicePill:
                                id: quick_part_yes
                                text: "符合参与分配"
                                active: False
                                on_release: app.set_quick_participation_status("yes")
                            ChoicePill:
                                id: quick_part_no
                                text: "未进入参与分配"
                                active: False
                                on_release: app.set_quick_participation_status("no")
                            ChoicePill:
                                id: quick_part_unknown
                                text: "不清楚"
                                active: True
                                on_release: app.set_quick_participation_status("unknown")
                        AlertBanner:
                            id: quick_part_banner
                            level: "warn"
                            text: ""
                    GhostButton:
                        id: quick_more_toggle
                        text: "更多设置（适用方式说明、分配基数、截止日期） ▾"
                        height: dp(40)
                        on_release: root.toggle_adv()
                    CollapsibleBox:
                        id: quick_more_box
                        open: root.adv_open
                        FieldLabel:
                            text: "适用分配方式（按已识别规则确定，不可随意切换）"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormSpinner:
                                id: quick_mode
                                text: "按债权比例分配"
                                values: ("按债权比例分配",)
                                on_text: app.on_quick_input_change()
                            GhostButton:
                                text: "查看依据"
                                size_hint_x: None
                                width: dp(84)
                                height: dp(46)
                                on_release: app.open_quick_mode_picker()
                        FieldHint:
                            id: quick_mode_hint
                            text: "法定清偿顺序由主体类型、参与分配条件与相关权利决定；点「查看依据」核对适用条件。"
                        FieldLabel:
                            text: "分配基数"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormSpinner:
                                id: quick_basis
                                text: "按判决确定的金钱债务（分段清偿加倍利息）"
                                values: ("按判决确定的金钱债务（分段清偿加倍利息）", "按尚未清偿本金", "按剩余债权总额（本金+利息+费用）")
                                on_text: app.on_quick_input_change()
                            GhostButton:
                                text: "选基数"
                                size_hint_x: None
                                width: dp(74)
                                height: dp(46)
                                on_release: app.open_quick_basis_picker()
                        FieldHint:
                            text: "按比例试算时的基数口径，须结合生效文书及法院实务核对。"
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
