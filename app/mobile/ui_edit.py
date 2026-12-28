"""案件与债权录入页（第 2 步「手动添加」进入）。

任务书要求：常用字段优先展示，专业项目（利率、优先权、历史清偿）放在
可展开的高级设置里；金额输入调用数字键盘、日期提供选择器；
输入内容即时保存为草稿，误退出后重新进入可以接着填。
"""

from __future__ import annotations

from .ui_base import BaseScreen

KV_EDIT = """
# ==================== 案件编辑 ====================

<CaseEditScreen>:
    name: "case_edit"
    ScreenRoot:
        HeaderBar:
            GhostButton:
                text: "←"
                size_hint_x: None
                width: dp(48)
                height: dp(38)
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.back_to_task_cases()
            HeaderLabel:
                text: "案件信息"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height
                Card:
                    Label:
                        id: draft_hint
                        text: ""
                        font_name: app.font_name
                        font_size: dp(11)
                        color: app.a_main
                        size_hint_y: None
                        height: self.texture_size[1] + dp(2)
                        text_size: self.width, None
                        halign: "left"
                    FieldLabel:
                        text: "执行案号（必填）"
                    FormInput:
                        id: case_no
                        hint_text: "（2025）京0105执1234号"
                        on_text: app.on_case_field("case_no", self.text)
                    FieldLabel:
                        text: "被执行人"
                    FormInput:
                        id: debtor
                        hint_text: "姓名或单位全称"
                        on_text: app.on_case_field("debtor", self.text)
                    FieldHint:
                        text: "与本次核算任务的被执行人一致时，核对后可直接保存。"
                    FieldLabel:
                        text: "执行法院"
                    FormInput:
                        id: court
                        hint_text: "北京市朝阳区人民法院"
                        on_text: app.on_case_field("court", self.text)
                    FieldLabel:
                        text: "主体类型（影响分配规则）"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(46)
                        spacing: dp(6)
                        FormSpinner:
                            id: debtor_type
                            text: "自然人"
                            values: app.debtor_display
                            on_text: app.on_case_field("debtor_type_label", self.text)
                        GhostButton:
                            text: "选类型"
                            size_hint_x: None
                            width: dp(74)
                            height: dp(46)
                            on_release: app.open_debtor_type_picker()
                    FieldHint:
                        text: "自然人/其他组织财产不足且符合条件时可审查参与分配；企业法人原则上不适用参与分配（须核实是否涉破产及措施顺位）。"
                Card:
                    GhostButton:
                        id: adv_toggle
                        text: "高级设置（执行依据、履行期限、查封日期、执行费用） ▾"
                        on_release: root.toggle_adv()
                    CollapsibleBox:
                        open: root.adv_open
                        FieldLabel:
                            text: "执行依据（判决 / 调解书文号）"
                        FormInput:
                            id: judgment
                            hint_text: "（2024）京0105民初888号"
                            on_text: app.on_case_field("judgment_no", self.text)
                        FieldLabel:
                            text: "生效日"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormInput:
                                id: effective
                                hint_text: "YYYY-MM-DD"
                                on_text: app.on_case_field("effective_date", self.text)
                            GhostButton:
                                text: "选日期"
                                size_hint_x: None
                                width: dp(72)
                                height: dp(46)
                                on_release: app.open_date_picker(effective)
                        FieldLabel:
                            text: "履行天数 / 届满日"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormInput:
                                id: perform_days
                                text: "0"
                                input_type: "number"
                                input_filter: "int"
                                hint_text: "天数"
                                size_hint_x: None
                                width: dp(74)
                                on_text: app.on_case_field("perform_days", self.text)
                            FormInput:
                                id: expiry
                                hint_text: "届满日 YYYY-MM-DD"
                                on_text: app.on_case_field("expiry_date", self.text)
                            GhostButton:
                                text: "选"
                                size_hint_x: None
                                width: dp(48)
                                height: dp(46)
                                on_release: app.open_date_picker(expiry)
                        FieldHint:
                            text: "判决写「生效之日起十日内履行」→ 生效日 + 天数 10 自动推算届满日；直接写明日期的填最后一格。"
                        FieldLabel:
                            text: "执行措施（查封/扣押/冻结）日期"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormInput:
                                id: measure
                                hint_text: "YYYY-MM-DD"
                                on_text: app.on_case_field("measure_date", self.text)
                            GhostButton:
                                text: "选日期"
                                size_hint_x: None
                                width: dp(72)
                                height: dp(46)
                                on_release: app.open_date_picker(measure)
                        FieldLabel:
                            text: "执行费用（元）"
                        FormInput:
                            id: fee
                            text: "0"
                            input_type: "number"
                            input_filter: "float"
                            hint_text: "该案单独承担的执行费用"
                            on_text: app.on_case_field("execution_fee", self.text)
                Card:
                    BoxLayout:
                        size_hint_y: None
                        height: dp(26)
                        Label:
                            id: claim_title
                            text: "债权"
                            font_name: app.font_name
                            font_size: dp(13)
                            bold: True
                            color: app.c_text
                            halign: "left"
                            text_size: self.size
                    GridLayout:
                        id: claim_list
                        cols: 1
                        spacing: dp(6)
                        size_hint_y: None
                        height: self.minimum_height
                    GhostButton:
                        text: "＋ 新增债权"
                        on_release: app.new_claim()
                PrimaryButton:
                    text: "保存案件"
                    height: dp(52)
                    on_release: app.save_case()
                DangerButton:
                    text: "删除当前案件"
                    on_release: app.delete_current_case()
                Label:
                    id: case_msg
                    text: ""
                    font_name: app.font_name
                    font_size: dp(11.5)
                    color: app.c_warn
                    size_hint_y: None
                    height: self.texture_size[1] + dp(4)
                    text_size: self.width, None
                    halign: "left"
        StatusLabel:
            id: status

# ==================== 债权编辑 ====================

<ClaimEditScreen>:
    name: "claim_edit"
    ScreenRoot:
        HeaderBar:
            GhostButton:
                text: "←"
                size_hint_x: None
                width: dp(48)
                height: dp(38)
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.back_to_case()
            HeaderLabel:
                text: "债权信息"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height
                Card:
                    FieldLabel:
                        text: "申请执行人（债权人）"
                    FormInput:
                        id: creditor
                        hint_text: "某银行北京分行"
                        on_text: app.on_claim_field("creditor", self.text)
                    FieldLabel:
                        text: "债权本金（元）"
                    FormInput:
                        id: principal
                        text: "0"
                        input_type: "number"
                        input_filter: "float"
                        hint_text: "如 100000"
                        on_text: app.on_claim_field("principal", self.text)
                    FieldHint:
                        text: "按判决主文填写，不要与利息、费用合并。"
                    FieldLabel:
                        text: "利息起算日"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(46)
                        spacing: dp(6)
                        FormInput:
                            id: interest_start
                            hint_text: "YYYY-MM-DD"
                            on_text: app.on_claim_field("interest_start", self.text)
                        GhostButton:
                            text: "选日期"
                            size_hint_x: None
                            width: dp(72)
                            height: dp(46)
                            on_release: app.open_date_picker(interest_start)
                    FieldHint:
                        text: "通常填生效日或履行期限届满次日；不填则不计一般利息。"
                    FieldLabel:
                        text: "利息止算日（可留空）"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(46)
                        spacing: dp(6)
                        FormInput:
                            id: interest_end
                            hint_text: "YYYY-MM-DD"
                            on_text: app.on_claim_field("interest_end", self.text)
                        GhostButton:
                            text: "选日期"
                            size_hint_x: None
                            width: dp(72)
                            height: dp(46)
                            on_release: app.open_date_picker(interest_end)
                Card:
                    GhostButton:
                        id: adv_toggle
                        text: "高级设置（费用、利率、清偿记录、优先权） ▾"
                        on_release: root.toggle_adv()
                    CollapsibleBox:
                        open: root.adv_open
                        FieldLabel:
                            text: "诉讼费等费用 / 固定利息（元）"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormInput:
                                id: costs
                                text: "0"
                                input_type: "number"
                                input_filter: "float"
                                hint_text: "费用"
                                on_text: app.on_claim_field("court_costs", self.text)
                            FormInput:
                                id: fixed_interest
                                text: "0"
                                input_type: "number"
                                input_filter: "float"
                                hint_text: "固定利息"
                                on_text: app.on_claim_field("fixed_interest", self.text)
                        FieldLabel:
                            text: "固定违约金 / 连续违约金（内部办案参考，元）"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormInput:
                                id: fixed_penalty
                                text: "0"
                                input_type: "number"
                                input_filter: "float"
                                hint_text: "固定违约金"
                                on_text: app.on_claim_field("fixed_penalty", self.text)
                            FormInput:
                                id: continuous_penalty
                                text: "0"
                                input_type: "number"
                                input_filter: "float"
                                hint_text: "连续违约金(已核算)"
                                on_text: app.on_claim_field("continuous_penalty", self.text)
                        FieldHint:
                            text: "固定数额违约金计入加倍利息基数；按比率连续计算的违约金不计入（仅作内部参考，不得写入方案依据）。"
                        FieldLabel:
                            text: "利率分段（可多段，按起算日先后）"
                        BoxLayout:
                            id: segment_list
                            orientation: "vertical"
                            size_hint_y: None
                            height: self.minimum_height
                            spacing: dp(6)
                        GhostButton:
                            text: "＋ 添加利率段"
                            on_release: app.add_rate_segment()
                        FieldHint:
                            text: "判决写「按年利率 6% 计算」就填 6；写「LPR 的 1.5 倍」就填 1.5 并选期限。"
                        FieldLabel:
                            text: "清偿记录（一行一笔：日期,金额,方式）"
                        FormTextArea:
                            id: payments
                            height: dp(96)
                            hint_text: "2025-08-01,20000,扣划"
                            on_text: app.on_claim_field("payments", self.text)
                        FieldHint:
                            text: "只填此前已经还过的钱；没有还过留空即可，不要把本次待分配的钱填在这里。"
                        FieldLabel:
                            text: "全部利息停止日（不含当日，可留空）"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormInput:
                                id: interest_stop_date
                                hint_text: "YYYY-MM-DD（自该日起停息）"
                                on_text: app.on_claim_field("interest_stop_date", self.text)
                            GhostButton:
                                text: "选日期"
                                size_hint_x: None
                                width: dp(72)
                                height: dp(46)
                                on_release: app.open_date_picker(interest_stop_date)
                        FieldHint:
                            text: "自该日起停止计算一般利息与加倍利息（不含当日，如破产受理日）。"
                        FieldLabel:
                            text: "加倍利息排除区间（一行一段：起始日,截止日,原因）"
                        FormTextArea:
                            id: double_exclusions
                            height: dp(76)
                            hint_text: "2015-08-01,2015-08-10,中止执行"
                            on_text: app.on_claim_field("double_exclusions", self.text)
                        FieldHint:
                            text: "闭区间，依据法释〔2014〕8号第3条（非因被执行人申请的中止、暂缓执行期间等），仅排除加倍利息。"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(40)
                            spacing: dp(4)
                            CheckBox:
                                id: is_guarantee_claim
                                active: False
                                size_hint_x: None
                                width: dp(34)
                                color: app.a_main
                            Label:
                                text: "属担保债务（内部参考：主债务人破产受理后停息）"
                                font_name: app.font_name
                                font_size: dp(11.5)
                                color: app.c_text
                                halign: "left"
                                valign: "middle"
                                text_size: self.size
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormInput:
                                id: pd_bankruptcy_date
                                hint_text: "主债务人破产受理日 YYYY-MM-DD"
                                on_text: app.on_claim_field("pd_bankruptcy_date", self.text)
                            GhostButton:
                                text: "选日期"
                                size_hint_x: None
                                width: dp(72)
                                height: dp(46)
                                on_release: app.open_date_picker(pd_bankruptcy_date)
                        FieldLabel:
                            text: "借贷利率上限截断（内部办案参考，可留空）"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormSpinner:
                                id: lending_type
                                text: "不适用/普通案件"
                                values: ("不适用/普通案件", "民间借贷", "金融借款")
                                on_text: app.on_claim_field("lending_type_label", self.text)
                            FormInput:
                                id: interest_cap_rate
                                input_type: "number"
                                input_filter: "float"
                                hint_text: "上限年利率%"
                                on_text: app.on_claim_field("interest_cap_rate", self.text)
                            FormSpinner:
                                id: interest_cap_day_basis
                                text: "沿用全局"
                                values: ("沿用全局", "365", "360")
                                size_hint_x: None
                                width: dp(92)
                                on_text: app.on_claim_field("interest_cap_day_basis_label", self.text)
                        FieldHint:
                            text: "一般利息+加倍利息超上限部分不计加倍利息（不调减一般利息）；仅作内部参考，不得作为法律依据写入方案。"
                        FieldLabel:
                            text: "优先权类型"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormSpinner:
                                id: priority_type
                                text: "无优先权（普通债权）"
                                values: app.priority_display
                                on_text: app.on_claim_field("priority_label", self.text)
                            GhostButton:
                                text: "选类型"
                                size_hint_x: None
                                width: dp(74)
                                height: dp(46)
                                on_release: app.open_priority_type_picker()
                        FieldHint:
                            text: "有抵押、质押、留置、工程款等生效依据才选；不确定不要乱选，点「选类型」可看白话说明。"
                        FieldLabel:
                            text: "优先受偿限额（元）"
                        FormInput:
                            id: secured
                            input_type: "number"
                            input_filter: "float"
                            hint_text: "无优先权可留空"
                            on_text: app.on_claim_field("secured_amount", self.text)
                        FieldHint:
                            text: "有最高额抵押等限额时按登记/判决填；无明确限额可留空，不要把普通债权全部算作优先权。"
                        FieldLabel:
                            text: "优先权对应的执行标的物（必选）"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            FormSpinner:
                                id: priority_asset
                                text: "未关联标的物"
                                values: app.priority_asset_display
                                on_text: app.on_claim_field("priority_asset_label", self.text)
                            GhostButton:
                                text: "选标的物"
                                size_hint_x: None
                                width: dp(84)
                                height: dp(46)
                                on_release: app.open_priority_asset_picker()
                        FieldLabel:
                            text: "优先顺位（第几顺位，数字）"
                        FormInput:
                            id: priority_rank
                            input_type: "number"
                            input_filter: "int"
                            hint_text: "如 1、2"
                            on_text: app.on_claim_field("priority_rank", self.text)
                        FieldHint:
                            text: "同一标的物有多个优先权时填顺位数字（1 最先）；不知道顺位请先查登记再填。"
                        FieldLabel:
                            text: "是否已办理登记"
                        FormSpinner:
                            id: priority_registered
                            text: "未核实"
                            values: ("未核实", "已登记", "未登记")
                            on_text: app.on_claim_field("priority_registered_label", self.text)
                        FieldLabel:
                            text: "登记日期（已登记时填，可留空）"
                        FormInput:
                            id: priority_reg_date
                            hint_text: "YYYY-MM-DD"
                            on_text: app.on_claim_field("priority_reg_date", self.text)
                        FieldLabel:
                            text: "权利范围（担保范围 / 工程款范围）"
                        FormInput:
                            id: priority_scope
                            hint_text: "如：全部本息及实现债权费用"
                            on_text: app.on_claim_field("priority_scope", self.text)
                        BoxLayout:
                            size_hint_y: None
                            height: dp(40)
                            spacing: dp(4)
                            CheckBox:
                                id: priority_overdue_unclaimed
                                active: False
                                size_hint_x: None
                                width: dp(34)
                                color: app.a_main
                            Label:
                                text: "已知优先权人逾期未申请（内部参考：预留不发放）"
                                font_name: app.font_name
                                font_size: dp(11.5)
                                color: app.c_text
                                halign: "left"
                                valign: "middle"
                                text_size: self.size
                        FieldHint:
                            text: "不同标的物上的优先权分别计算，不合并为同一顺位队列；请先在「执行款」页录入标的物。"
                        FormInput:
                            id: priority_actor
                            hint_text: "核对人（确认优先权时必填）"
                        BoxLayout:
                            size_hint_y: None
                            height: dp(44)
                            spacing: dp(6)
                            GhostButton:
                                text: "确认优先权已核对"
                                on_release: app.verify_current_priority()
                            Label:
                                id: priority_state
                                text: ""
                                font_name: app.font_name
                                font_size: dp(11)
                                color: app.c_muted
                                halign: "left"
                                valign: "middle"
                                text_size: self.size
                PrimaryButton:
                    text: "保存债权"
                    height: dp(52)
                    on_release: app.save_claim()
                DangerButton:
                    text: "删除当前债权"
                    on_release: app.delete_current_claim()
                Label:
                    id: claim_msg
                    text: ""
                    font_name: app.font_name
                    font_size: dp(11.5)
                    color: app.c_danger
                    size_hint_y: None
                    height: self.texture_size[1] + dp(4)
                    text_size: self.width, None
                    halign: "left"
        StatusLabel:
            id: status
"""


class CaseEditScreen(BaseScreen):
    pass


class ClaimEditScreen(BaseScreen):
    pass
