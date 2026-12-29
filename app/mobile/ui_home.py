"""首页、历史核算、数据备份、设置四类页面。

首页只保留任务书要求的三个入口（新建核算 / 历史核算 / 数据备份），
同时展示最近一次核算、未完成任务与待人工复核事项数量，不堆放统计图表。
"""

from __future__ import annotations

from kivy.uix.screenmanager import Screen

KV_HOME = """
# ==================== 登录 ====================

<LoginScreen>:
    name: "login"
    ScreenRoot:
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                BrandCard:
                    BoxLayout:
                        orientation: "horizontal"
                        spacing: dp(12)
                        size_hint_y: None
                        height: max(dp(72), login_title_box.height)
                        AppIconBadge:
                            id: login_app_icon
                            source: app.app_icon_path
                            size_hint: None, None
                            size: (dp(60), dp(60)) if app.app_icon_path else (0, 0)
                            pos_hint: {"center_y": 0.5}
                            allow_stretch: True
                            keep_ratio: True
                            opacity: 1 if app.app_icon_path else 0
                        BoxLayout:
                            id: login_title_box
                            orientation: "vertical"
                            spacing: dp(4)
                            size_hint_y: None
                            height: self.minimum_height
                            pos_hint: {"center_y": 0.5}
                            Label:
                                text: "执行款核算与分配"
                                font_name: app.font_name
                                font_size: app.fs_money
                                bold: True
                                color: 1, 1, 1, 1
                                size_hint_y: None
                                height: self.texture_size[1] + dp(4)
                                halign: "left"
                                valign: "middle"
                                text_size: self.width, None
                            Label:
                                text: "手机版 · 完全离线 · 数据本机加密"
                                font_name: app.font_name
                                font_size: app.fs_label
                                color: 1, 1, 1, 0.92
                                size_hint_y: None
                                height: self.texture_size[1] + dp(4)
                                halign: "left"
                                valign: "middle"
                                text_size: self.width, None
                            Label:
                                text: "算清利息 → 按规则分配 → 复核后出文书"
                                font_name: app.font_name
                                font_size: app.fs_hint
                                color: 1, 1, 1, 0.86
                                size_hint_y: None
                                height: self.texture_size[1] + dp(4)
                                halign: "left"
                                valign: "middle"
                                text_size: self.width, None
                Card:
                    FieldLabel:
                        text: "本机存储口令"
                    FormInput:
                        id: pw
                        password: True
                        hint_text: "至少 6 位，如 138000abcd"
                        next_focus_widget: pw2
                        a11y_label: "本机存储口令输入框"
                    FieldHint:
                        text: "第一次使用：输入口令 → 下格再输入一次 → 点「解锁 / 创建」，即在本机建立加密数据库。"
                    FormInput:
                        id: pw2
                        password: True
                        hint_text: "新建时再次输入口令"
                        a11y_label: "再次输入存储口令输入框"
                        on_text_validate: app.on_unlock(pw.text, pw2.text)
                    FieldHint:
                        text: "已用过本机数据：只填第一格，直接点「解锁」。口令忘记无法找回。"
                PrimaryButton:
                    text: "解锁 / 创建"
                    height: max(dp(54), app.btn_h + dp(4))
                    on_release: app.on_unlock(pw.text, pw2.text)
                GhostButton:
                    text: "先看 3 分钟新手引导（不用口令）"
                    on_release: app.open_guide()
                Label:
                    id: msg
                    text: ""
                    font_name: app.font_name
                    font_size: app.fs_label
                    color: app.c_danger
                    size_hint_y: None
                    height: self.texture_size[1] + dp(4)
                    text_size: self.width, None
                    halign: "center"
                Label:
                    text: "不联网、不上传；换手机请用「数据备份」迁移。"
                    font_name: app.font_name
                    font_size: app.fs_hint
                    color: app.c_muted
                    size_hint_y: None
                    height: self.texture_size[1] + dp(12)
                    text_size: self.width, None
                    halign: "center"

# ==================== 首页（主要入口） ====================

<HomeScreen>:
    name: "home"
    ScreenRoot:
        HeaderBar:
            AppIconBadge:
                id: home_app_icon
                source: app.app_icon_path
                size_hint: None, None
                size: (dp(34), dp(34)) if app.app_icon_path else (0, 0)
                pos_hint: {"center_y": 0.5}
                allow_stretch: True
                keep_ratio: True
                opacity: 1 if app.app_icon_path else 0
            HeaderLabel:
                text: "执行款核算"
                halign: "left"
            GhostButton:
                text: "设置"
                size_hint_x: None
                width: dp(78) if app.elder_mode else dp(64)
                height: max(dp(38), app.btn_sm_h - dp(4))
                pos_hint: {"center_y": 0.5}
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.goto_settings()
        UndoBar:
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                BrandCard:
                    Label:
                        text: "本次要做哪一步？"
                        font_name: app.font_name
                        font_size: app.fs_title
                        bold: True
                        color: 1, 1, 1, 1
                        size_hint_y: None
                        height: self.texture_size[1] + dp(4)
                        halign: "left"
                        valign: "middle"
                        text_size: self.width, None
                    Label:
                        id: recent_text
                        text: "还没有核算记录"
                        font_name: app.font_name
                        font_size: app.fs_label
                        color: 1, 1, 1, 0.94
                        size_hint_y: None
                        height: self.texture_size[1] + dp(4)
                        halign: "left"
                        valign: "middle"
                        text_size: self.width, None
                    Label:
                        id: recent_sub
                        text: "常见案件点「快速计算」一页算完；复杂案件点「新建核算（完整计算）」"
                        font_name: app.font_name
                        font_size: app.fs_hint
                        color: 1, 1, 1, 0.88
                        size_hint_y: None
                        height: self.texture_size[1] + dp(4)
                        halign: "left"
                        valign: "middle"
                        text_size: self.width, None
                Card:
                    SectionHead:
                        text: "待办"
                    BoxLayout:
                        size_hint_y: None
                        height: max(dp(66), open_col.height, review_col.height)
                        spacing: app.gap_md
                        BoxLayout:
                            id: open_col
                            orientation: "vertical"
                            size_hint_y: None
                            height: self.minimum_height
                            spacing: dp(4)
                            Label:
                                id: open_count
                                text: "0"
                                font_name: app.font_name
                                font_size: app.fs_money
                                bold: True
                                color: app.a_main
                                size_hint_y: None
                                height: max(dp(36), self.texture_size[1] + dp(6))
                                halign: "center"
                                valign: "middle"
                                text_size: self.width, None
                            TinyHint:
                                text: "未完成任务"
                                halign: "center"
                                valign: "middle"
                        BoxLayout:
                            id: review_col
                            orientation: "vertical"
                            size_hint_y: None
                            height: self.minimum_height
                            spacing: dp(4)
                            Label:
                                id: review_count
                                text: "0"
                                font_name: app.font_name
                                font_size: app.fs_money
                                bold: True
                                color: app.c_warn
                                size_hint_y: None
                                height: max(dp(36), self.texture_size[1] + dp(6))
                                halign: "center"
                                valign: "middle"
                                text_size: self.width, None
                            TinyHint:
                                text: "待人工复核"
                                halign: "center"
                                valign: "middle"
                    GhostButton:
                        text: "继续上次未完成的核算 →"
                        on_release: app.resume_last_task()
                PrimaryButton:
                    text: "快速计算（默认入口 · 常见案件一页算完）"
                    height: max(dp(56), app.btn_h + dp(6), self.texture_size[1] + dp(18))
                    on_release: app.goto_quick_calc()
                GhostButton:
                    text: "＋ 新建核算（完整计算 · 多标的物/多主体）"
                    height: max(dp(52), app.btn_h + dp(2), self.texture_size[1] + dp(18))
                    on_release: app.goto_task_new()
                GhostButton:
                    text: "历史核算"
                    height: max(dp(50), app.btn_h, self.texture_size[1] + dp(16))
                    on_release: app.goto_history()
                GhostButton:
                    text: "数据备份"
                    height: max(dp(50), app.btn_h, self.texture_size[1] + dp(16))
                    on_release: app.goto_backup()
                SectionHead:
                    text: "未完成的核算"
                GridLayout:
                    id: open_tasks
                    cols: 1
                    spacing: app.gap_sm
                    size_hint_y: None
                    height: self.minimum_height
        StatusLabel:
            id: status

# ==================== 历史核算 ====================

<HistoryScreen>:
    name: "history"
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
                text: "历史核算"
        UndoBar:
        BoxLayout:
            size_hint_y: None
            height: max(app.input_h, app.btn_sm_h)
            spacing: app.gap_sm
            FormInput:
                id: search_input
                hint_text: "搜索：核算名称 / 被执行人 / 备注"
                a11y_label: "历史核算搜索框"
                on_text: app.on_history_search(self.text)
            GhostButton:
                text: "清空"
                size_hint_x: None
                width: dp(78) if app.elder_mode else dp(64)
                height: max(app.input_h, app.btn_sm_h)
                on_release: app.clear_history_search()
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                FieldLabel:
                    id: history_summary
                    text: "共 0 条核算记录"
                GridLayout:
                    id: history_list
                    cols: 1
                    spacing: app.gap_md
                    size_hint_y: None
                    height: self.minimum_height
                SectionHead:
                    text: "已保存的核算快照"
                TinyHint:
                    text: "快照不可修改；点一条可校验是否被篡改。"
                GridLayout:
                    id: snapshot_list
                    cols: 1
                    spacing: app.gap_sm
                    size_hint_y: None
                    height: self.minimum_height
                GhostButton:
                    text: "对比两份快照"
                    on_release: app.open_snapshot_compare()
        StatusLabel:
            id: status

# ==================== 数据备份 ====================

<BackupScreen>:
    name: "backup"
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
                text: "数据备份"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                Card:
                    SectionHead:
                        text: "创建加密备份"
                    FieldHint:
                        text: "备份文件用独立口令加密，可存到手机下载目录或微信传给自己；换机时用「从备份恢复」导入。"
                    FormInput:
                        id: backup_pw
                        password: True
                        hint_text: "设置备份口令（至少 6 位）"
                        a11y_label: "备份口令输入框"
                    PrimaryButton:
                        text: "生成备份"
                        on_release: app.create_backup_now()
                    GhostButton:
                        text: "生成并另存到手机文件"
                        on_release: app.create_backup_and_save()
                Card:
                    SectionHead:
                        text: "从备份恢复"
                    FormSpinner:
                        id: backup_sp
                        text: "（本机暂无备份）"
                        values: ("（本机暂无备份）",)
                    FormInput:
                        id: restore_pw
                        password: True
                        hint_text: "备份口令"
                        a11y_label: "恢复备份口令输入框"
                    FieldHint:
                        text: "错误口令不会改动现有数据；恢复前会自动留一份 .before-restore 副本。"
                    GhostButton:
                        text: "选择手机里的备份文件（.mbak）"
                        on_release: app.pick_backup_file()
                    DangerButton:
                        text: "确认恢复（覆盖当前数据）"
                        on_release: app.confirm_restore_backup()
                Card:
                    SectionHead:
                        text: "安全"
                    GhostButton:
                        text: "修改存储口令"
                        on_release: app.open_change_passphrase()
                    GhostButton:
                        text: "查看操作日志"
                        on_release: app.show_audit()
                    GhostButton:
                        text: "锁定并退出"
                        on_release: app.lock()
                Label:
                    id: backup_msg
                    text: ""
                    font_name: app.font_name
                    font_size: app.fs_hint
                    color: app.c_muted
                    size_hint_y: None
                    height: self.texture_size[1] + dp(6)
                    text_size: self.width, None
                    halign: "left"
        StatusLabel:
            id: status

# ==================== 设置 ====================

<SettingsScreen>:
    name: "settings"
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
                text: "设置"
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: app.gap_md
                size_hint_y: None
                height: self.minimum_height
                Card:
                    SectionHead:
                        text: "长辈友好模式与无障碍显示"
                    FieldHint:
                        text: "开启后自动放大字体、增强高对比度、加大按钮与输入间距；所有选择自动保存，退出重进仍保留。"
                    FieldLabel:
                        text: "长辈友好模式（一键开关）"
                    BoxLayout:
                        size_hint_y: None
                        height: max(app.pill_h, elder_off_btn.height, elder_on_btn.height)
                        spacing: app.gap_sm
                        ChoicePill:
                            id: elder_off_btn
                            text: "标准模式"
                            active: not app.elder_mode
                            on_release: app.toggle_elder_mode(False)
                        ChoicePill:
                            id: elder_on_btn
                            text: "长辈友好模式"
                            active: app.elder_mode
                            on_release: app.toggle_elder_mode(True)
                    FieldLabel:
                        text: "字体大小"
                    BoxLayout:
                        size_hint_y: None
                        height: max(app.pill_h, font_std_btn.height, font_large_btn.height, font_xlarge_btn.height)
                        spacing: app.gap_sm
                        ChoicePill:
                            id: font_std_btn
                            text: "标准"
                            active: app.font_tier == "standard"
                            on_release: app.set_font_tier("standard")
                        ChoicePill:
                            id: font_large_btn
                            text: "大号"
                            active: app.font_tier == "large"
                            on_release: app.set_font_tier("large")
                        ChoicePill:
                            id: font_xlarge_btn
                            text: "特大号"
                            active: app.font_tier == "xlarge"
                            on_release: app.set_font_tier("xlarge")
                    FieldLabel:
                        text: "高对比度显示"
                    BoxLayout:
                        size_hint_y: None
                        height: max(app.pill_h, hc_off_btn.height, hc_on_btn.height)
                        spacing: app.gap_sm
                        ChoicePill:
                            id: hc_off_btn
                            text: "默认对比度"
                            active: not app.high_contrast
                            on_release: app.toggle_high_contrast(False)
                        ChoicePill:
                            id: hc_on_btn
                            text: "高对比度"
                            active: app.high_contrast
                            on_release: app.toggle_high_contrast(True)
                    FieldLabel:
                        text: "本地语音朗读字段说明（纯离线）"
                    BoxLayout:
                        size_hint_y: None
                        height: max(app.pill_h, voice_off_btn.height, voice_on_btn.height)
                        spacing: app.gap_sm
                        ChoicePill:
                            id: voice_off_btn
                            text: "关闭语音"
                            active: not app.voice_help_enabled
                            on_release: app.toggle_voice_help(False)
                        ChoicePill:
                            id: voice_on_btn
                            text: "开启离线朗读"
                            active: app.voice_help_enabled
                            on_release: app.toggle_voice_help(True)
                    FieldHint:
                        id: a11y_status_hint
                        text: "点字段旁的「说明」可听本机离线语音解释（不联网、不上传案件信息）；已兼容系统字体缩放与 TalkBack。"
                Card:
                    SectionHead:
                        text: "操作人"
                    FormInput:
                        id: operator
                        hint_text: "姓名或工号，如：张三"
                        a11y_label: "操作人姓名或工号输入框"
                    FieldHint:
                        text: "会写进核算快照、复核记录与操作日志，便于事后追溯。"
                Card:
                    SectionHead:
                        text: "计算口径"
                    BoxLayout:
                        size_hint_y: None
                        height: max(dp(38), lpr_v_lbl.texture_size[1] + dp(12))
                        spacing: dp(4)
                        CheckBox:
                            id: lpr_verified
                            size_hint_x: None
                            width: dp(40) if app.elder_mode else dp(34)
                            color: app.a_main
                        Label:
                            id: lpr_v_lbl
                            text: "LPR 参数已与官方公布值核对"
                            font_name: app.font_name
                            font_size: app.fs_label
                            color: app.c_text
                            halign: "left"
                            valign: "middle"
                            text_size: self.width, None
                    BoxLayout:
                        size_hint_y: None
                        height: app.input_h
                        spacing: app.gap_sm
                        FormSpinner:
                            id: day_basis
                            text: "365天制"
                            values: ("365天制", "360天制")
                        FormSpinner:
                            id: double_start
                            text: "届满次日起算"
                            values: ("届满次日起算", "届满当日起算")
                    FieldLabel:
                        text: "清偿抵充顺序"
                    FormSpinner:
                        id: alloc_order
                        text: "费用→一般利息→本金→加倍利息（默认）"
                        values: app.alloc_order_display
                    FieldHint:
                        text: "本金与一般利息的抵充顺序实务存在分歧，须逐案确认并记录依据；「本息并还」为办案口径。"
                    PrimaryButton:
                        text: "保存设置"
                        on_release: app.save_settings()
                Card:
                    SectionHead:
                        text: "界面主题色"
                    FormSpinner:
                        id: accent_spinner
                        text: "藏青（默认）"
                        values: app.accent_display
                        on_text: app.on_accent_spinner(self.text)
                    FieldHint:
                        text: "切换后立即生效，并记住选择。"
                Card:
                    SectionHead:
                        text: "数据与帮助"
                    GhostButton:
                        text: "维护 LPR 参数表"
                        on_release: app.open_lpr_manager()
                    GhostButton:
                        text: "新手引导"
                        on_release: app.open_guide()
                Card:
                    BoxLayout:
                        orientation: "horizontal"
                        spacing: dp(10)
                        size_hint_y: None
                        height: max(dp(48), settings_brand_box.height)
                        AppIconBadge:
                            id: settings_app_icon
                            source: app.app_icon_path
                            size_hint: None, None
                            size: (dp(44), dp(44)) if app.app_icon_path else (0, 0)
                            pos_hint: {"center_y": 0.5}
                            allow_stretch: True
                            keep_ratio: True
                            opacity: 1 if app.app_icon_path else 0
                        BoxLayout:
                            id: settings_brand_box
                            orientation: "vertical"
                            spacing: dp(2)
                            size_hint_y: None
                            height: self.minimum_height
                            pos_hint: {"center_y": 0.5}
                            FieldLabel:
                                text: "执行款核算与分配工具 · v1.2.1"
                            FieldHint:
                                text: "完全离线 · 本机 AES-256-GCM 加密 · 与桌面端共用核心引擎"
                Label:
                    id: settings_msg
                    text: ""
                    font_name: app.font_name
                    font_size: app.fs_hint
                    color: app.c_muted
                    size_hint_y: None
                    height: self.texture_size[1] + dp(4)
                    text_size: self.width, None
                    halign: "left"
        StatusLabel:
            id: status
"""


class LoginScreen(Screen):
    pass


class HomeScreen(Screen):
    pass


class HistoryScreen(Screen):
    pass


class BackupScreen(Screen):
    pass


class SettingsScreen(Screen):
    pass
