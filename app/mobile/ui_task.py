"""六步核算流程页面：新建核算 → 添加案件 → 执行款 → 自动核算 → 人工复核 → 导出。

手机端把每一步单独做成一屏，底部固定「上一步 / 下一步」，
减少返回首页和跳转设置页的次数；专业参数收在「高级设置」折叠区里。
"""

from __future__ import annotations

from .ui_base import BaseScreen

KV_TASK = """
# ==================== 第 1 步：新建核算 ====================

<TaskNewScreen>:
    name: "task_new"
    ScreenRoot:
        HeaderBar:
            GhostButton:
                text: "←"
                size_hint_x: None
                width: dp(56) if app.elder_mode else dp(48)
                height: max(dp(38), app.btn_sm_h - dp(4))
                pos_hint: {"center_y": 0.5}
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.goto_home()
            HeaderLabel:
                text: "新建核算"
        HintBar:
            id: step_tag
            text: "第 1/6 步 · 新建核算"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                Card:
                    BoxLayout:
                        size_hint_y: None
                        height: max(tn_name_lbl.height, tn_name_help.height)
                        spacing: app.gap_sm
                        FieldLabel:
                            id: tn_name_lbl
                            text: "本次核算名称（必填）"
                        HelpBtn:
                            id: tn_name_help
                            text: "说明"
                            on_release: app.open_field_help("task_name")
                    FormInput:
                        id: name
                        hint_text: "如：2026年1月张某执行款分配"
                        next_focus_widget: debtor
                        a11y_label: "本次核算名称输入框"
                        on_text: app.on_task_field("name", self.text)
                    FieldError:
                        id: task_name_err
                        text: ""
                    BoxLayout:
                        size_hint_y: None
                        height: max(tn_debtor_lbl.height, tn_debtor_help.height)
                        spacing: app.gap_sm
                        FieldLabel:
                            id: tn_debtor_lbl
                            text: "被执行人（必填）"
                        HelpBtn:
                            id: tn_debtor_help
                            text: "说明"
                            on_release: app.open_field_help("task_debtor")
                    BoxLayout:
                        size_hint_y: None
                        height: max(app.input_h, app.btn_sm_h)
                        spacing: app.gap_sm
                        FormInput:
                            id: debtor
                            hint_text: "姓名或单位全称"
                            next_focus_widget: amount
                            a11y_label: "被执行人输入框"
                            on_text: app.on_task_field("debtor", self.text)
                        GhostButton:
                            text: "选已有"
                            size_hint_x: None
                            width: dp(92) if app.elder_mode else dp(76)
                            height: max(app.input_h, app.btn_sm_h)
                            on_release: app.open_task_debtor_picker()
                    FieldError:
                        id: task_debtor_err
                        text: ""
                    FieldHint:
                        text: "点「选已有」可直接选择本机已录入的被执行人，免去重复输入；第 2 步可逐一勾选案件。"
                Card:
                    BoxLayout:
                        size_hint_y: None
                        height: max(tn_amt_lbl.height, tn_amt_help.height)
                        spacing: app.gap_sm
                        FieldLabel:
                            id: tn_amt_lbl
                            text: "本次到位执行款（元）"
                        HelpBtn:
                            id: tn_amt_help
                            text: "说明"
                            on_release: app.open_field_help("fund_amount")
                    MoneyInput:
                        id: amount
                        hint_text: "只填数字，如 60000；仅有标的物处置款填 0"
                        next_focus_widget: cutoff
                        a11y_label: "本次到位执行款输入框，单位元"
                        on_text: app.on_task_field("amount", self.text)
                    FieldError:
                        id: task_amount_err
                        text: ""
                    FieldHint:
                        text: "填本次真正到账的普通执行款；如仅有房产/车辆等拍卖变卖款可填 0，不要填未到账的评估价。"
                    BoxLayout:
                        size_hint_y: None
                        height: max(tn_cut_lbl.height, tn_cut_help.height)
                        spacing: app.gap_sm
                        FieldLabel:
                            id: tn_cut_lbl
                            text: "核算截止日期"
                        HelpBtn:
                            id: tn_cut_help
                            text: "说明"
                            on_release: app.open_field_help("quick_cutoff")
                    BoxLayout:
                        size_hint_y: None
                        height: max(app.input_h, app.btn_sm_h)
                        spacing: app.gap_sm
                        FormInput:
                            id: cutoff
                            hint_text: "点右侧「选日期」（默认今天）"
                            a11y_label: "核算截止日期输入框"
                            on_text: app.on_task_field("cutoff", self.text)
                        GhostButton:
                            text: "选日期"
                            size_hint_x: None
                            width: dp(92) if app.elder_mode else dp(74)
                            height: max(app.input_h, app.btn_sm_h)
                            on_release: app.open_date_picker(cutoff)
                    FieldError:
                        id: task_cutoff_err
                        text: ""
                    FieldHint:
                        text: "一般填执行款到账日或评议日，利息算到这一天为止；建议点「选日期」从日历挑选。"
                Card:
                    FieldLabel:
                        text: "备注（选填）"
                    FormTextArea:
                        id: note
                        height: dp(92) if app.elder_mode else dp(72)
                        hint_text: "如：本次为第一次分配，剩余款项待下次处理"
                        on_text: app.on_task_field("note", self.text)
        StepActionBar:
            GhostButton:
                text: "返回首页"
                on_release: app.goto_home()
            PrimaryButton:
                text: "下一步：添加案件"
                on_release: app.submit_task_new()
        StatusLabel:
            id: status

# ==================== 第 2 步：添加案件与债权 ====================

<TaskCasesScreen>:
    name: "task_cases"
    ScreenRoot:
        HeaderBar:
            GhostButton:
                text: "←"
                size_hint_x: None
                width: dp(56) if app.elder_mode else dp(48)
                height: max(dp(38), app.btn_sm_h - dp(4))
                pos_hint: {"center_y": 0.5}
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.back_to_task_new()
            HeaderLabel:
                text: "添加案件与债权"
        HintBar:
            id: step_tag
            text: "第 2/6 步 · 添加案件与债权"
        UndoBar:
        Label:
            id: case_summary
            text: "本次核算还没有案件"
            font_name: app.font_name
            font_size: app.fs_hint
            color: app.c_muted
            size_hint_y: None
            height: self.texture_size[1] + dp(4)
            text_size: self.width, None
            halign: "left"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                GhostButton:
                    text: "① 从候选案件勾选（推荐）"
                    on_release: app.open_case_picker()
                BoxLayout:
                    size_hint_y: None
                    height: max(app.btn_sm_h, tc_add_btn.height, tc_batch_btn.height, tc_copy_btn.height)
                    spacing: app.gap_sm
                    GhostButton:
                        id: tc_add_btn
                        text: "手动添加"
                        on_release: app.manual_add_case()
                    GhostButton:
                        id: tc_batch_btn
                        text: "批量粘贴"
                        on_release: app.open_batch_import()
                    GhostButton:
                        id: tc_copy_btn
                        text: "从历史复制"
                        on_release: app.open_copy_from_history()
                GridLayout:
                    id: case_list
                    cols: 1
                    spacing: app.gap_md
                    size_hint_y: None
                    height: self.minimum_height
        StepActionBar:
            GhostButton:
                text: "上一步"
                on_release: app.back_to_task_new()
            PrimaryButton:
                text: "下一步：执行款"
                on_release: app.submit_task_cases()
        StatusLabel:
            id: status

# ==================== 第 3 步：输入执行款 ====================

<TaskFundScreen>:
    name: "task_fund"
    ScreenRoot:
        HeaderBar:
            GhostButton:
                text: "←"
                size_hint_x: None
                width: dp(56) if app.elder_mode else dp(48)
                height: max(dp(38), app.btn_sm_h - dp(4))
                pos_hint: {"center_y": 0.5}
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.goto_task_cases()
            HeaderLabel:
                text: "输入执行款"
        HintBar:
            id: step_tag
            text: "第 3/6 步 · 输入执行款"
        UndoBar:
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                Card:
                    BoxLayout:
                        size_hint_y: None
                        height: max(tf_amt_lbl.height, tf_amt_help.height)
                        spacing: app.gap_sm
                        FieldLabel:
                            id: tf_amt_lbl
                            text: "本次普通到账执行款（元）"
                        HelpBtn:
                            id: tf_amt_help
                            text: "说明"
                            on_release: app.open_field_help("fund_amount")
                    MoneyInput:
                        id: fund_amount
                        hint_text: "只填数字，如 60000；仅有标的物处置款填 0"
                        next_focus_widget: fund_fee
                        a11y_label: "本次普通到账执行款输入框"
                        on_text: app.on_task_field("amount", self.text)
                    FieldError:
                        id: fund_amount_err
                        text: ""
                    FieldHint:
                        id: fund_amount_hint
                        text: "填除标的物处置款以外的实际到账/扣划款（可填 0）；与下方逐笔普通资金来源互斥、不会叠加，且须人工核实后方可正式导出。"
                    BoxLayout:
                        size_hint_y: None
                        height: max(tf_fee_lbl.height, tf_fee_help.height)
                        spacing: app.gap_sm
                        FieldLabel:
                            id: tf_fee_lbl
                            text: "执行费用（元）"
                        HelpBtn:
                            id: tf_fee_help
                            text: "说明"
                            on_release: app.open_field_help("quick_fee")
                    MoneyInput:
                        id: fund_fee
                        hint_text: "没有就填 0，如 500"
                        next_focus_widget: fund_other
                        a11y_label: "执行费用输入框"
                        on_text: app.on_task_field("execution_fee", self.text)
                    FieldError:
                        id: fund_fee_err
                        text: ""
                    FieldHint:
                        text: "法院应先行扣除的执行费，没有填 0；别重复扣掉已扣除的费用。"
                    FieldLabel:
                        text: "其他依法需要扣除的费用（元）"
                    MoneyInput:
                        id: fund_other
                        hint_text: "没有就保留 0"
                        a11y_label: "其他依法需要扣除的费用输入框"
                        on_text: app.on_task_field("other_fees", self.text)
                    FieldError:
                        id: fund_other_err
                        text: ""
                    FieldHint:
                        text: "如评估费、拍卖费、保管费等；费用按全部已确认资金来源核验，执行费先行扣除。"
                    BoxLayout:
                        size_hint_y: None
                        height: max(tf_mode_lbl.height, tf_mode_help.height)
                        spacing: app.gap_sm
                        FieldLabel:
                            id: tf_mode_lbl
                            text: "分配计算模式（按已识别规则与程序条件确定）"
                        HelpBtn:
                            id: tf_mode_help
                            text: "说明"
                            on_release: app.open_field_help("quick_mode")
                    InfoRow:
                        id: fund_mode_guide
                        text: "系统会先识别被执行人主体类型、参与分配条件与优先权，再提示适用方式。"
                    CollapsibleBox:
                        id: fund_part_box
                        open: root.part_open
                        FieldLabel:
                            text: "是否符合参与分配条件？（自然人/其他组织多笔普通债权须先核实）"
                        BoxLayout:
                            size_hint_y: None
                            height: max(app.pill_h, fund_part_yes.height, fund_part_no.height, fund_part_unknown.height)
                            spacing: app.gap_sm
                            ChoicePill:
                                id: fund_part_yes
                                text: "符合参与分配"
                                active: False
                                on_release: app.set_fund_participation_status("yes")
                            ChoicePill:
                                id: fund_part_no
                                text: "未进入参与分配"
                                active: False
                                on_release: app.set_fund_participation_status("no")
                            ChoicePill:
                                id: fund_part_unknown
                                text: "不清楚"
                                active: True
                                on_release: app.set_fund_participation_status("unknown")
                    BoxLayout:
                        size_hint_y: None
                        height: max(app.input_h, app.btn_sm_h)
                        spacing: app.gap_sm
                        FormSpinner:
                            id: fund_mode
                            text: "按债权比例分配"
                            values: ("按债权比例分配", "按执行措施先后顺序受偿")
                            on_text: app.on_mode_change(self.text)
                        GhostButton:
                            text: "查看依据"
                            size_hint_x: None
                            width: dp(100) if app.elder_mode else dp(84)
                            height: max(app.input_h, app.btn_sm_h)
                            on_release: app.open_fund_mode_picker()
                    FieldHint:
                        id: fund_mode_hint
                        text: "法定清偿顺序由主体类型、参与分配条件与优先权决定；点「查看依据」核对适用条件。"
                Card:
                    SectionHead:
                        text: "是否有特殊资金或复杂情况？"
                    FieldHint:
                        text: "如：房产/车辆等标的物处置款、来源不明款项、多个被执行人、分别登记多笔资金来源。"
                    BoxLayout:
                        size_hint_y: None
                        height: max(app.pill_h, fund_sp_no.height, fund_sp_yes.height, fund_sp_unknown.height)
                        spacing: app.gap_sm
                        ChoicePill:
                            id: fund_sp_no
                            text: "没有"
                            active: False
                            on_release: app.set_fund_special_state("no")
                        ChoicePill:
                            id: fund_sp_yes
                            text: "有"
                            active: False
                            on_release: app.set_fund_special_state("yes")
                        ChoicePill:
                            id: fund_sp_unknown
                            text: "不清楚"
                            active: True
                            on_release: app.set_fund_special_state("unknown")
                    FieldHint:
                        id: fund_special_hint
                        text: "不确定时系统不会自动当作“没有”；请核实是否有标的物处置款、来源不明款或多被执行人后再正式定案。"
                    CollapsibleBox:
                        id: special_box
                        open: root.special_open
                        BoxLayout:
                            size_hint_y: None
                            height: max(tf_unk_lbl.height, tf_unk_help.height)
                            spacing: app.gap_sm
                            FieldLabel:
                                id: tf_unk_lbl
                                text: "来源或归属尚未明确的款项（元）"
                            HelpBtn:
                                id: tf_unk_help
                                text: "说明"
                                on_release: app.open_field_help("fund_unknown")
                        MoneyInput:
                            id: fund_unknown
                            hint_text: "没有就填 0"
                            a11y_label: "来源不明款项输入框"
                            on_text: app.on_task_field("unknown_fund_amount", self.text)
                        FieldError:
                            id: fund_unknown_err
                            text: ""
                        FieldHint:
                            text: "来源不明的款项不参与任何分配，并阻断正式导出，需核实后再改填到明确的款项或标的物。"
                        SectionHead:
                            text: "执行标的物与资金来源（多标的物 / 多被执行人分别核算）"
                        Label:
                            id: asset_summary
                            text: "尚未录入执行标的物；如有房产、车辆、股权等处置款，请逐项添加。"
                            font_name: app.font_name
                            font_size: app.fs_hint
                            color: app.c_muted
                            size_hint_y: None
                            height: self.texture_size[1] + dp(4)
                            text_size: self.width, None
                            halign: "left"
                        GridLayout:
                            id: asset_list
                            cols: 1
                            spacing: app.gap_sm
                            size_hint_y: None
                            height: self.minimum_height
                        BoxLayout:
                            size_hint_y: None
                            height: max(app.btn_sm_h, tf_add_asset_btn.height, tf_lia_btn.height)
                            spacing: app.gap_sm
                            GhostButton:
                                id: tf_add_asset_btn
                                text: "＋ 添加标的物"
                                on_release: app.open_asset_form()
                            GhostButton:
                                id: tf_lia_btn
                                text: "责任关系（多被执行人）"
                                on_release: app.open_liability_form()
                        GhostButton:
                            text: "资金来源明细（多被执行人 / 逐笔核实）"
                            on_release: app.open_fund_source_form()
                        Label:
                            id: asset_msg
                            text: ""
                            font_name: app.font_name
                            font_size: app.fs_hint
                            color: app.c_warn
                            size_hint_y: None
                            height: self.texture_size[1] + dp(4)
                            text_size: self.width, None
                            halign: "left"
                        FieldHint:
                            text: "标的物的剩余款项须逐项确认是否并入普通分配；多被执行人不同资金须逐笔登记归属与核实状态。"
                Card:
                    GhostButton:
                        id: adv_toggle
                        text: "高级设置（分配基数、费用归属） ▾"
                        on_release: root.toggle_adv()
                    CollapsibleBox:
                        id: adv_box
                        open: root.adv_open
                        BoxLayout:
                            size_hint_y: None
                            height: max(tf_basis_lbl.height, tf_basis_help.height)
                            spacing: app.gap_sm
                            FieldLabel:
                                id: tf_basis_lbl
                                text: "分配基数"
                            HelpBtn:
                                id: tf_basis_help
                                text: "说明"
                                on_release: app.open_field_help("quick_basis")
                        BoxLayout:
                            size_hint_y: None
                            height: max(app.input_h, app.btn_sm_h)
                            spacing: app.gap_sm
                            FormSpinner:
                                id: fund_basis
                                text: "按判决确定的金钱债务（分段清偿加倍利息）"
                                values: ("按判决确定的金钱债务（分段清偿加倍利息）", "按尚未清偿本金", "按剩余债权总额（本金+利息+费用）")
                            GhostButton:
                                text: "选基数"
                                size_hint_x: None
                                width: dp(92) if app.elder_mode else dp(74)
                                height: max(app.input_h, app.btn_sm_h)
                                on_release: app.open_fund_basis_picker()
                        BoxLayout:
                            size_hint_y: None
                            height: max(tf_fc_lbl.height, tf_fc_help.height)
                            spacing: app.gap_sm
                            FieldLabel:
                                id: tf_fc_lbl
                                text: "费用所属案号（可选）"
                            HelpBtn:
                                id: tf_fc_help
                                text: "说明"
                                on_release: app.open_field_help("fee_case_no")
                        BoxLayout:
                            size_hint_y: None
                            height: max(app.input_h, app.btn_sm_h)
                            spacing: app.gap_sm
                            FormInput:
                                id: fee_case_no
                                hint_text: "仅一个案件承担费用时填写"
                                on_text: app.on_task_field("fee_case_no", self.text)
                            GhostButton:
                                text: "选案号"
                                size_hint_x: None
                                width: dp(92) if app.elder_mode else dp(74)
                                height: max(app.input_h, app.btn_sm_h)
                                on_release: app.open_fee_case_picker()
                        BoxLayout:
                            size_hint_y: None
                            height: max(dp(42), pf_lbl.texture_size[1] + dp(12))
                            spacing: dp(4)
                            CheckBox:
                                id: priority_first
                                active: True
                                size_hint_x: None
                                width: dp(40) if app.elder_mode else dp(34)
                                color: app.a_main
                            Label:
                                id: pf_lbl
                                text: "优先债权先行受偿"
                                font_name: app.font_name
                                font_size: app.fs_label
                                color: app.c_text
                                halign: "left"
                                valign: "middle"
                                text_size: self.width, None
                            HelpBtn:
                                text: "说明"
                                on_release: app.open_field_help("priority_first")
                        FieldHint:
                            id: priority_first_hint
                            text: "标的物模式下依法须就对应标的物优先清偿有效优先权，不可关闭。"
                        BoxLayout:
                            size_hint_y: None
                            height: max(dp(42), fo_lbl.texture_size[1] + dp(12))
                            spacing: dp(4)
                            CheckBox:
                                id: fee_offsets
                                size_hint_x: None
                                width: dp(40) if app.elder_mode else dp(34)
                                color: app.a_main
                            Label:
                                id: fo_lbl
                                text: "费用冲抵对应债权"
                                font_name: app.font_name
                                font_size: app.fs_label
                                color: app.c_text
                                halign: "left"
                                valign: "middle"
                                text_size: self.width, None
                AlertBanner:
                    id: fund_msg
                    level: "danger"
                    text: ""
        StepActionBar:
            GhostButton:
                text: "上一步"
                on_release: app.goto_task_cases()
            PrimaryButton:
                text: "核对金额并核算"
                on_release: app.confirm_and_run_compute()
        StatusLabel:
            id: status

# ==================== 第 4 步：自动核算 ====================

<TaskComputeScreen>:
    name: "task_compute"
    ScreenRoot:
        HeaderBar:
            GhostButton:
                text: "←"
                size_hint_x: None
                width: dp(56) if app.elder_mode else dp(48)
                height: max(dp(38), app.btn_sm_h - dp(4))
                pos_hint: {"center_y": 0.5}
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.goto_task_fund()
            HeaderLabel:
                text: "自动核算"
        HintBar:
            id: step_tag
            text: "第 4/6 步 · 自动核算"
        MoneyText:
            id: total_text
            text: "尚未核算"
        Label:
            id: progress
            text: "点上一步「核对金额并核算」，系统自动算出可分配总额、各案件分配额、清偿比例与剩余余额。"
            font_name: app.font_name
            font_size: app.fs_hint
            color: app.c_muted
            size_hint_y: None
            height: self.texture_size[1] + dp(4)
            text_size: self.width, None
            halign: "left"
        AlertBanner:
            id: compute_risk_banner
            level: "warn"
            text: ""
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_sm
                size_hint_y: None
                height: self.minimum_height
                GridLayout:
                    id: result_list
                    cols: 1
                    spacing: app.gap_sm
                    size_hint_y: None
                    height: self.minimum_height
                GhostButton:
                    text: "查看详细计算过程（本金 / 利息 / 抵充 / 依据）"
                    on_release: app.open_calc_process_popup()
        StepActionBar:
            GhostButton:
                text: "上一步"
                on_release: app.goto_task_fund()
            PrimaryButton:
                text: "去复核"
                on_release: app.goto_task_review()
        StatusLabel:
            id: status

# ==================== 第 5 步：人工复核 ====================

<TaskReviewScreen>:
    name: "task_review"
    ScreenRoot:
        HeaderBar:
            GhostButton:
                text: "←"
                size_hint_x: None
                width: dp(56) if app.elder_mode else dp(48)
                height: max(dp(38), app.btn_sm_h - dp(4))
                pos_hint: {"center_y": 0.5}
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.goto_task_compute()
            HeaderLabel:
                text: "人工复核"
        HintBar:
            id: step_tag
            text: "第 5/6 步 · 人工复核"
        Label:
            id: review_summary
            text: ""
            font_name: app.font_name
            font_size: app.fs_hint
            color: app.c_muted
            size_hint_y: None
            height: self.texture_size[1] + dp(4)
            text_size: self.width, None
            halign: "left"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                Card:
                    SectionHead:
                        text: "资金来源核实（单一被执行人也须核实，未核实阻断正式文书）"
                    Label:
                        id: fund_verify_status
                        text: "尚未核实资金来源"
                        font_name: app.font_name
                        font_size: app.fs_hint
                        color: app.c_text
                        size_hint_y: None
                        height: self.texture_size[1] + dp(4)
                        text_size: self.width, None
                        halign: "left"
                    FormInput:
                        id: fund_source_desc
                        hint_text: "资金来源说明（如：银行扣划 / 案款专户到账，选填）"
                    GhostButton:
                        id: fund_verify_btn
                        text: "确认普通到账资金已核实"
                        on_release: app.verify_common_fund_now()
                Card:
                    SectionHead:
                        text: "法律事实（未核实前阻断正式文书）"
                    GridLayout:
                        id: fact_list
                        cols: 1
                        spacing: app.gap_sm
                        size_hint_y: None
                        height: self.minimum_height
                Card:
                    SectionHead:
                        id: rule_head
                        text: "适用规则逐项确认（未确认阻断正式文书）"
                    GridLayout:
                        id: rule_list
                        cols: 1
                        spacing: app.gap_sm
                        size_hint_y: None
                        height: self.minimum_height
                    FormInput:
                        id: rule_actor
                        hint_text: "确认人（逐项确认规则时必须填写）"
                    FieldHint:
                        text: "点每一条待确认事项即记录确认人、时间、事项；再点一次可取消。未全部确认前只能生成草稿。"
                Card:
                    SectionHead:
                        id: must_head
                        text: "必须处理"
                    GridLayout:
                        id: must_list
                        cols: 1
                        spacing: app.gap_sm
                        size_hint_y: None
                        height: self.minimum_height
                Card:
                    SectionHead:
                        id: facts_head
                        text: "需确认的法律事实"
                    GridLayout:
                        id: facts_list
                        cols: 1
                        spacing: app.gap_sm
                        size_hint_y: None
                        height: self.minimum_height
                Card:
                    SectionHead:
                        id: money_head
                        text: "需要核对的金额"
                    GridLayout:
                        id: money_list
                        cols: 1
                        spacing: app.gap_sm
                        size_hint_y: None
                        height: self.minimum_height
                Card:
                    SectionHead:
                        id: warn_head
                        text: "计算警告"
                    GridLayout:
                        id: warn_list
                        cols: 1
                        spacing: app.gap_sm
                        size_hint_y: None
                        height: self.minimum_height
                Card:
                    SectionHead:
                        id: passed_head
                        text: "已通过的检查"
                    GridLayout:
                        id: passed_list
                        cols: 1
                        spacing: app.gap_sm
                        size_hint_y: None
                        height: self.minimum_height
                Card:
                    SectionHead:
                        text: "复核确认"
                    FormInput:
                        id: review_actor
                        hint_text: "复核人姓名或工号（必填）"
                        next_focus_widget: review_note
                    FormTextArea:
                        id: review_note
                        height: dp(84) if app.elder_mode else dp(64)
                        hint_text: "复核说明（选填，如：已核对判决主文与清偿凭证）"
                    PrimaryButton:
                        text: "复核通过并保存快照"
                        on_release: app.confirm_review_now()
                    GhostButton:
                        text: "先出草稿／待复核材料"
                        on_release: app.draft_export_now()
                AlertBanner:
                    id: review_msg
                    level: "danger"
                    text: ""
        StepActionBar:
            GhostButton:
                text: "上一步"
                on_release: app.goto_task_compute()
            PrimaryButton:
                text: "去导出材料"
                on_release: app.goto_task_export()
        StatusLabel:
            id: status

# ==================== 第 6 步：导出材料 ====================

<TaskExportScreen>:
    name: "task_export"
    ScreenRoot:
        HeaderBar:
            GhostButton:
                text: "←"
                size_hint_x: None
                width: dp(56) if app.elder_mode else dp(48)
                height: max(dp(38), app.btn_sm_h - dp(4))
                pos_hint: {"center_y": 0.5}
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.goto_task_review()
            HeaderLabel:
                text: "导出材料"
        HintBar:
            id: step_tag
            text: "第 6/6 步 · 导出材料"
        MoneyText:
            id: export_total
            text: "—"
        Label:
            id: export_status
            text: ""
            font_name: app.font_name
            font_size: app.fs_hint
            color: app.c_muted
            size_hint_y: None
            height: self.texture_size[1] + dp(4)
            text_size: self.width, None
            halign: "left"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                PrimaryButton:
                    id: export_btn
                    text: "生成正式分配材料"
                    height: max(dp(54), app.btn_h + dp(4))
                    on_release: app.generate_materials()
                FieldHint:
                    text: "所有材料来自同一份核算快照，金额完全一致；当事人送达版不含内部技术信息，导出失败不影响已有数据。"
                GridLayout:
                    id: file_list
                    cols: 1
                    spacing: app.gap_md
                    size_hint_y: None
                    height: self.minimum_height
                BoxLayout:
                    size_hint_y: None
                    height: app.btn_sm_h
                    spacing: app.gap_sm
                    GhostButton:
                        text: "快速分享方案"
                        height: app.btn_sm_h
                        on_release: app.share_last_export()
                    GhostButton:
                        text: "批量另存目录"
                        height: app.btn_sm_h
                        on_release: app.save_exports_to_folder()
        StepActionBar:
            GhostButton:
                text: "返回首页"
                on_release: app.goto_home()
            PrimaryButton:
                text: "完成"
                on_release: app.finish_task()
        StatusLabel:
            id: status
"""


class TaskNewScreen(BaseScreen):
    pass


class TaskCasesScreen(BaseScreen):
    pass


class TaskFundScreen(BaseScreen):
    pass


class TaskComputeScreen(BaseScreen):
    pass


class TaskReviewScreen(BaseScreen):
    pass


class TaskExportScreen(BaseScreen):
    pass
