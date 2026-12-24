"""安卓端界面（Kivy）。

设计：手机竖屏单手可用，把 PC 版七个页签压成
「登录 → 案件列表 → 案件编辑 → 债权编辑 → 工作台（核算/规则/分配/导出）」。
所有计算调用 app.core / app.service，与 PC 版共用同一套引擎、规则与快照结构。
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from kivy.app import App
from kivy.core.text import LabelBase
from kivy.lang import Builder
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.checkbox import CheckBox
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.properties import ListProperty
from kivy.uix.screenmanager import Screen, ScreenManager
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem
from kivy.uix.textinput import TextInput

from ..core.models import (
    ASSET_OTHER,
    ASSET_TYPE_LABELS,
    EXCLUSION_TYPE_LABELS,
    DEBTOR_LEGAL_PERSON,
    DEBTOR_NATURAL,
    DEBTOR_OTHER_ORG,
    DEBTOR_TYPE_LABELS,
    PRIORITY_LABELS,
    PRIORITY_REVIEW_LABELS,
    PRIORITY_REVIEW_PENDING,
    Asset,
    Claim,
    DoubleInterestExclusion,
    Installment,
    Payment,
    Priority,
    RateSegment,
    new_entity_id,
)
from ..core.money import fmt
from .controller import MobileController, open_session
from .store import VaultError

FONT_CANDIDATES = [
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/NotoSansSC-Regular.otf",
    "/system/fonts/DroidSansFallback.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]


def register_cjk_font() -> str:
    """注册中文字体：优先系统 CJK 字体，避免安卓上出现方块字。"""
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                LabelBase.register(name="CJK", fn_regular=path)
                return "CJK"
            except Exception:
                continue
    return "Roboto"


DEBTOR_VALUES = [DEBTOR_NATURAL, DEBTOR_OTHER_ORG, DEBTOR_LEGAL_PERSON]
DEBTOR_DISPLAY = [DEBTOR_TYPE_LABELS[k] for k in DEBTOR_VALUES]
PRIORITY_VALUES = ["none", "mortgage", "pledge", "lien", "construction", "home_buyer", "tax", "other"]
PRIORITY_DISPLAY = [PRIORITY_LABELS[k] for k in PRIORITY_VALUES]

# 标的物：优先权必须落到具体财产上；手机端按"一行一项"录入
ASSET_NONE_LABEL = "（未归属具体标的物）"
ASSET_TYPE_VALUES = list(ASSET_TYPE_LABELS)
ASSET_TYPE_DISPLAY = [ASSET_TYPE_LABELS[k] for k in ASSET_TYPE_VALUES]
PRIORITY_REVIEW_VALUES = list(PRIORITY_REVIEW_LABELS)
PRIORITY_REVIEW_DISPLAY = [PRIORITY_REVIEW_LABELS[k] for k in PRIORITY_REVIEW_VALUES]

# 导出状态与排版：与桌面端同一快照、同一金额
EXPORT_STATE_VALUES = ["draft", "formal"]
EXPORT_STATE_DISPLAY = ["内部草稿（全篇草稿标识）", "正式复核版（阻断项须清零）"]
ASSET_LAYOUT_VALUES = ["batch", "per_asset"]
ASSET_LAYOUT_DISPLAY = ["按批次汇总", "按执行标的物分表"]

KV = """
#:import dp kivy.metrics.dp

<LoginScreen>:
    name: "login"
    BoxLayout:
        size: root.size
        orientation: "vertical"
        padding: dp(24)
        spacing: dp(14)
        Label:
            text: "执行款核算与分配工具"
            font_name: app.font_name
            font_size: dp(22)
            size_hint_y: None
            height: dp(56)
        Label:
            text: "安卓版 · 完全离线 · 数据本机加密"
            font_name: app.font_name
            font_size: dp(13)
            color: 0.4, 0.4, 0.45, 1
            size_hint_y: None
            height: dp(28)
        TextInput:
            id: pw
            password: True
            multiline: False
            font_name: app.font_name
            hint_text: "数据库口令（至少 6 位）"
            size_hint_y: None
            height: dp(48)
        TextInput:
            id: pw2
            password: True
            multiline: False
            font_name: app.font_name
            hint_text: "新建时再次输入口令"
            size_hint_y: None
            height: dp(48)
        Button:
            text: "解锁 / 创建"
            font_name: app.font_name
            size_hint_y: None
            height: dp(52)
            on_release: app.on_unlock(pw.text, pw2.text)
        Label:
            id: msg
            text: ""
            font_name: app.font_name
            color: 0.85, 0.25, 0.2, 1
            text_size: self.width, None
            halign: "center"
        Widget:

<CaseListScreen>:
    name: "cases"
    BoxLayout:
        size: root.size
        orientation: "vertical"
        padding: dp(12)
        spacing: dp(8)
        BoxLayout:
            size_hint_y: None
            height: dp(48)
            Label:
                text: "案件"
                font_name: app.font_name
                font_size: dp(20)
                halign: "left"
                text_size: self.size
            Button:
                text: "新增"
                font_name: app.font_name
                size_hint_x: None
                width: dp(80)
                on_release: app.new_case()
            Button:
                text: "工作台"
                font_name: app.font_name
                size_hint_x: None
                width: dp(90)
                on_release: app.goto_work()
        BoxLayout:
            size_hint_y: None
            height: dp(38)
            spacing: dp(6)
            Button:
                text: "全选核算"
                font_name: app.font_name
                on_release: app.select_all_cases()
            Button:
                text: "仅选同被执行人"
                font_name: app.font_name
                on_release: app.select_same_debtor()
        ScrollView:
            GridLayout:
                id: case_list
                cols: 1
                spacing: dp(6)
                size_hint_y: None
                height: self.minimum_height
        Label:
            id: list_msg
            text: ""
            font_name: app.font_name
            size_hint_y: None
            height: dp(28)
            color: 0.45, 0.32, 0.05, 1

<CaseEditScreen>:
    name: "case_edit"
    BoxLayout:
        size: root.size
        orientation: "vertical"
        padding: dp(12)
        spacing: dp(6)
        BoxLayout:
            size_hint_y: None
            height: dp(46)
            Button:
                text: "← 返回"
                font_name: app.font_name
                size_hint_x: None
                width: dp(90)
                on_release: app.goto_cases()
            Label:
                text: "案件信息"
                font_name: app.font_name
                font_size: dp(18)
        ScrollView:
            GridLayout:
                cols: 1
                spacing: dp(6)
                size_hint_y: None
                height: self.minimum_height
                Label:
                    text: "执行案号"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                TextInput:
                    id: case_no
                    font_name: app.font_name
                    multiline: False
                    size_hint_y: None
                    height: dp(44)
                Label:
                    text: "被执行人"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                TextInput:
                    id: debtor
                    font_name: app.font_name
                    multiline: False
                    size_hint_y: None
                    height: dp(44)
                Label:
                    text: "主体类型（决定分配规则）"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                Spinner:
                    id: debtor_type
                    font_name: app.font_name
                    text: "自然人"
                    values: app.debtor_display
                    size_hint_y: None
                    height: dp(44)
                Label:
                    text: "执行依据"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                TextInput:
                    id: judgment
                    font_name: app.font_name
                    multiline: False
                    size_hint_y: None
                    height: dp(44)
                Label:
                    text: "生效日 / 履行天数 / 届满日"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                BoxLayout:
                    size_hint_y: None
                    height: dp(44)
                    spacing: dp(6)
                    TextInput:
                        id: effective
                        font_name: app.font_name
                        multiline: False
                        hint_text: "YYYY-MM-DD"
                    TextInput:
                        id: perform_days
                        font_name: app.font_name
                        multiline: False
                        text: "0"
                        input_filter: "int"
                    TextInput:
                        id: expiry
                        font_name: app.font_name
                        multiline: False
                        hint_text: "届满日"
                Label:
                    text: "执行措施日期 / 执行费用"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                BoxLayout:
                    size_hint_y: None
                    height: dp(44)
                    spacing: dp(6)
                    TextInput:
                        id: measure
                        font_name: app.font_name
                        multiline: False
                        hint_text: "查封日期"
                    TextInput:
                        id: fee
                        font_name: app.font_name
                        multiline: False
                        text: "0"
                Label:
                    text: "债权"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(26)
                    color: 0.2,0.2,0.25,1
                GridLayout:
                    id: claim_list
                    cols: 1
                    spacing: dp(4)
                    size_hint_y: None
                    height: self.minimum_height
                Button:
                    text: "＋ 新增债权"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(46)
                    on_release: app.new_claim()
                Label:
                    text: "执行标的物（每行：名称,类型,评估值,处置变价款,处置日期）"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                TextInput:
                    id: assets
                    font_name: app.font_name
                    multiline: True
                    size_hint_y: None
                    height: dp(110)
                    hint_text: "某小区3-101,不动产（房屋）,280000,300000,2026-06-01"
                Button:
                    text: "保存案件"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(52)
                    background_color: 0.29, 0.24, 0.89, 1
                    on_release: app.save_case()
                Button:
                    text: "删除当前案件"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(46)
                    background_color: 0.78, 0.22, 0.22, 1
                    on_release: app.delete_current_case()
                Label:
                    id: case_msg
                    text: ""
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(30)
                    color: 0.45, 0.32, 0.05, 1

<ClaimEditScreen>:
    name: "claim_edit"
    BoxLayout:
        size: root.size
        orientation: "vertical"
        padding: dp(12)
        spacing: dp(6)
        BoxLayout:
            size_hint_y: None
            height: dp(46)
            Button:
                text: "← 返回"
                font_name: app.font_name
                size_hint_x: None
                width: dp(90)
                on_release: app.back_to_case()
            Label:
                text: "债权信息"
                font_name: app.font_name
                font_size: dp(18)
        ScrollView:
            GridLayout:
                cols: 1
                spacing: dp(6)
                size_hint_y: None
                height: self.minimum_height
                Label:
                    text: "债权人"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                TextInput:
                    id: creditor
                    font_name: app.font_name
                    multiline: False
                    size_hint_y: None
                    height: dp(44)
                Label:
                    text: "判决本金 / 诉讼费等费用 / 固定利息"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                BoxLayout:
                    size_hint_y: None
                    height: dp(44)
                    spacing: dp(6)
                    TextInput:
                        id: principal
                        font_name: app.font_name
                        multiline: False
                        text: "0"
                    TextInput:
                        id: costs
                        font_name: app.font_name
                        multiline: False
                        text: "0"
                    TextInput:
                        id: fixed_interest
                        font_name: app.font_name
                        multiline: False
                        text: "0"
                Label:
                    text: "一般利息起算日"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                TextInput:
                    id: interest_start
                    font_name: app.font_name
                    multiline: False
                    hint_text: "YYYY-MM-DD"
                    size_hint_y: None
                    height: dp(44)
                Label:
                    text: "年利率(%) 或 LPR 倍数（填其一）及 LPR 期限"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                BoxLayout:
                    size_hint_y: None
                    height: dp(44)
                    spacing: dp(6)
                    TextInput:
                        id: annual_rate
                        font_name: app.font_name
                        multiline: False
                        hint_text: "如 6"
                    TextInput:
                        id: lpr_multiple
                        font_name: app.font_name
                        multiline: False
                        hint_text: "如 1.5"
                    Spinner:
                        id: lpr_term
                        font_name: app.font_name
                        text: "1年期"
                        values: ("1年期", "5年期以上")
                        size_hint_x: None
                        width: dp(100)
                Label:
                    text: "清偿记录（每行：日期,金额,方式）"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                TextInput:
                    id: payments
                    font_name: app.font_name
                    multiline: True
                    size_hint_y: None
                    height: dp(110)
                    hint_text: "2024-03-01,20000,seizure"
                Label:
                    text: "分期履行（每行：届满日,应履行金额）"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                TextInput:
                    id: installments
                    font_name: app.font_name
                    multiline: True
                    size_hint_y: None
                    height: dp(80)
                    hint_text: "2024-01-31,50000"
                Label:
                    text: "不计息期间（每行：起始日,截止日,类型,审查状态）"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                TextInput:
                    id: exclusions
                    font_name: app.font_name
                    multiline: True
                    size_hint_y: None
                    height: dp(90)
                    hint_text: "2024-03-01,2024-03-10,破产受理后,已核实成立"
                Label:
                    text: "优先权类型 / 优先受偿限额"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                BoxLayout:
                    size_hint_y: None
                    height: dp(44)
                    spacing: dp(6)
                    Spinner:
                        id: priority_type
                        font_name: app.font_name
                        text: "无优先权（普通债权）"
                        values: app.priority_display
                    TextInput:
                        id: secured
                        font_name: app.font_name
                        multiline: False
                        hint_text: "限额"
                Label:
                    text: "所属标的物 / 优先权审查状态"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(22)
                    color: 0.4,0.4,0.45,1
                BoxLayout:
                    size_hint_y: None
                    height: dp(44)
                    spacing: dp(6)
                    Spinner:
                        id: asset_name
                        font_name: app.font_name
                        text: "（未归属具体标的物）"
                        values: app.asset_names
                    Spinner:
                        id: pri_review
                        font_name: app.font_name
                        text: "待核查"
                        values: app.priority_review_display
                Label:
                    id: claim_msg
                    text: ""
                    font_name: app.font_name
                    color: 0.85,0.25,0.2,1
                    size_hint_y: None
                    height: dp(40)
                    text_size: self.width, None
                Button:
                    text: "保存债权"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(52)
                    background_color: 0.29, 0.24, 0.89, 1
                    on_release: app.save_claim()
                Button:
                    text: "删除当前债权"
                    font_name: app.font_name
                    size_hint_y: None
                    height: dp(44)
                    background_color: 0.78, 0.22, 0.22, 1
                    on_release: app.delete_current_claim()

<WorkScreen>:
    name: "work"
    BoxLayout:
        size: root.size
        orientation: "vertical"
        padding: dp(10)
        spacing: dp(6)
        BoxLayout:
            size_hint_y: None
            height: dp(44)
            Button:
                text: "← 案件"
                font_name: app.font_name
                size_hint_x: None
                width: dp(90)
                on_release: app.goto_cases()
            Label:
                text: "工作台"
                font_name: app.font_name
                font_size: dp(18)
        TabbedPanel:
            do_default_tab: False
            tab_width: dp(70)
            TabbedPanelItem:
                text: "核算"
                font_name: app.font_name
                BoxLayout:
                    orientation: "vertical"
                    padding: dp(8)
                    spacing: dp(6)
                    BoxLayout:
                        size_hint_y: None
                        height: dp(44)
                        spacing: dp(6)
                        TextInput:
                            id: cutoff
                            font_name: app.font_name
                            multiline: False
                            hint_text: "核算截止日 YYYY-MM-DD"
                        Button:
                            text: "核算"
                            font_name: app.font_name
                            size_hint_x: None
                            width: dp(80)
                            on_release: app.do_compute()
                    BoxLayout:
                        size_hint_y: None
                        height: dp(36)
                        spacing: dp(6)
                        Button:
                            id: fact_bankruptcy
                            text: "破产受理：未核实"
                            font_name: app.font_name
                            font_size: dp(11)
                            on_release: app.cycle_fact("bankruptcy_accepted", "fact_bankruptcy")
                        Button:
                            id: fact_criminal
                            text: "涉刑事：未核实"
                            font_name: app.font_name
                            font_size: dp(11)
                            on_release: app.cycle_fact("cross_criminal", "fact_criminal")
                    Label:
                        id: calc_msg
                        text: ""
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(40)
                        text_size: self.width, None
                        color: 0.45,0.32,0.05,1
                    ScrollView:
                        GridLayout:
                            id: result_list
                            cols: 1
                            spacing: dp(4)
                            size_hint_y: None
                            height: self.minimum_height
            TabbedPanelItem:
                text: "规则"
                font_name: app.font_name
                ScrollView:
                    GridLayout:
                        id: rule_list
                        cols: 1
                        spacing: dp(4)
                        padding: dp(6)
                        size_hint_y: None
                        height: self.minimum_height
            TabbedPanelItem:
                text: "分配"
                font_name: app.font_name
                BoxLayout:
                    orientation: "vertical"
                    padding: dp(8)
                    spacing: dp(6)
                    BoxLayout:
                        size_hint_y: None
                        height: dp(44)
                        spacing: dp(6)
                        TextInput:
                            id: amount
                            font_name: app.font_name
                            multiline: False
                            hint_text: "到位款项"
                        TextInput:
                            id: dist_fee
                            font_name: app.font_name
                            multiline: False
                            hint_text: "执行费用"
                            text: "0"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(44)
                        spacing: dp(6)
                        TextInput:
                            id: dist_costs
                            font_name: app.font_name
                            multiline: False
                            hint_text: "诉讼费"
                            text: "0"
                        Spinner:
                            id: dist_basis
                            font_name: app.font_name
                            text: "按尚未清偿本金"
                            values: ("按尚未清偿本金", "按剩余债权总额")
                    BoxLayout:
                        size_hint_y: None
                        height: dp(42)
                        spacing: dp(6)
                        TextInput:
                            id: fee_case_no
                            font_name: app.font_name
                            multiline: False
                            hint_text: "费用所属案号（可选）"
                        CheckBox:
                            id: fee_offsets_claim
                            size_hint_x: None
                            width: dp(36)
                        Label:
                            text: "冲抵费用"
                            font_name: app.font_name
                            font_size: dp(12)
                            size_hint_x: None
                            width: dp(64)
                    BoxLayout:
                        size_hint_y: None
                        height: dp(44)
                        spacing: dp(6)
                        Spinner:
                            id: mode
                            font_name: app.font_name
                            text: "按债权比例分配"
                            values: ("按债权比例分配", "按执行措施先后顺序受偿")
                        CheckBox:
                            id: priority_first
                            active: True
                            size_hint_x: None
                            width: dp(40)
                        Label:
                            text: "优先债权先行"
                            font_name: app.font_name
                            size_hint_x: None
                            width: dp(120)
                        Button:
                            text: "分配"
                            font_name: app.font_name
                            size_hint_x: None
                            width: dp(70)
                            on_release: app.do_distribute()
                    Label:
                        id: dist_msg
                        text: ""
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(40)
                        text_size: self.width, None
                    ScrollView:
                        GridLayout:
                            id: dist_list
                            cols: 1
                            spacing: dp(4)
                            size_hint_y: None
                            height: self.minimum_height
            TabbedPanelItem:
                text: "导出"
                font_name: app.font_name
                BoxLayout:
                    orientation: "vertical"
                    padding: dp(8)
                    spacing: dp(6)
                    BoxLayout:
                        size_hint_y: None
                        height: dp(44)
                        spacing: dp(6)
                        Spinner:
                            id: export_state
                            font_name: app.font_name
                            text: "内部草稿（全篇草稿标识）"
                            values: app.export_state_display
                        Spinner:
                            id: asset_layout
                            font_name: app.font_name
                            text: "按批次汇总"
                            values: app.asset_layout_display
                    Button:
                        text: "生成 方案 / 笔录 / Excel / PDF"
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(52)
                        background_color: 0.29, 0.24, 0.89, 1
                        on_release: app.do_export()
                    Button:
                        text: "系统分享已导出文件"
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(44)
                        on_release: app.share_last_export()
                    Button:
                        text: "保存快照到本机"
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(46)
                        on_release: app.save_snapshot()
                    Label:
                        id: export_msg
                        text: ""
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(120)
                        text_size: self.width, None
                    Label:
                        text: "历史快照"
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(26)
                        color: 0.3,0.3,0.35,1
                    ScrollView:
                        GridLayout:
                            id: snapshot_list
                            cols: 1
                            spacing: dp(4)
                            size_hint_y: None
                            height: self.minimum_height
            TabbedPanelItem:
                text: "设置"
                font_name: app.font_name
                ScrollView:
                    GridLayout:
                        cols: 1
                        padding: dp(10)
                        spacing: dp(8)
                        size_hint_y: None
                        height: self.minimum_height
                        BoxLayout:
                            size_hint_y: None
                            height: dp(38)
                            spacing: dp(6)
                            CheckBox:
                                id: lpr_verified
                                size_hint_x: None
                                width: dp(40)
                            Label:
                                text: "LPR 参数已与官方公布值核对"
                                font_name: app.font_name
                                halign: "left"
                                text_size: self.size
                        BoxLayout:
                            size_hint_y: None
                            height: dp(42)
                            spacing: dp(6)
                            Spinner:
                                id: day_basis
                                font_name: app.font_name
                                text: "365天制"
                                values: ("365天制", "360天制")
                            Spinner:
                                id: double_start
                                font_name: app.font_name
                                text: "届满次日起算"
                                values: ("届满次日起算", "届满当日起算")
                        Button:
                            text: "保存计算口径与设置"
                            font_name: app.font_name
                            size_hint_y: None
                            height: dp(46)
                            on_release: app.save_settings()
                        Button:
                            text: "维护 LPR 参数表"
                            font_name: app.font_name
                            size_hint_y: None
                            height: dp(46)
                            on_release: app.open_lpr_manager()
                        Button:
                            text: "修改存储口令"
                            font_name: app.font_name
                            size_hint_y: None
                            height: dp(46)
                            on_release: app.open_change_passphrase()
                        BoxLayout:
                            size_hint_y: None
                            height: dp(46)
                            spacing: dp(6)
                            Button:
                                text: "创建加密备份"
                                font_name: app.font_name
                                on_release: app.open_create_backup()
                            Button:
                                text: "从备份恢复"
                                font_name: app.font_name
                                on_release: app.open_restore_backup()
                        Button:
                            text: "查看操作日志"
                            font_name: app.font_name
                            size_hint_y: None
                            height: dp(46)
                            on_release: app.show_audit()
                        Label:
                            id: settings_msg
                            text: ""
                            font_name: app.font_name
                            size_hint_y: None
                            height: dp(64)
                            text_size: self.width, None
                            color: 0.35,0.35,0.4,1
"""


class LoginScreen(Screen):
    pass


class CaseListScreen(Screen):
    pass


class CaseEditScreen(Screen):
    pass


class ClaimEditScreen(Screen):
    pass


class WorkScreen(Screen):
    pass


def _parse_date(text: str, field: str = "日期") -> date | None:
    raw = (text or "").strip().replace("/", "-").replace(".", "-")
    if not raw:
        return None
    parts = raw.split("-")
    if len(parts) != 3:
        raise ValueError(f"{field}格式应为 YYYY-MM-DD")
    return date(int(parts[0]), int(parts[1]), int(parts[2]))


def _parse_money(text: str, field: str = "金额") -> Decimal:
    raw = (text or "").strip().replace(",", "").replace("，", "")
    if not raw:
        return Decimal("0")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"{field}不是有效数字") from exc
    if value < 0:
        raise ValueError(f"{field}不能为负数")
    return value


def _parse_assets_text(text: str, existing: list, case_id: str) -> list:
    """解析手机端标的物录入：每行「名称,类型,评估值,处置变价款,处置日期」。

    已有标的物按名称保留原编号，避免优先权指向被悄悄改写；改名会产生新编号，
    由复核环节以"标的物不存在"阻断提示，而不是静默错配。
    """
    assets: list = []
    for line in (text or "").splitlines():
        raw = line.strip().replace("，", ",")
        if not raw:
            continue
        parts = [p.strip() for p in raw.split(",")]
        name = parts[0]
        if not name:
            continue
        type_text = parts[1] if len(parts) > 1 else ""
        type_key = next(
            (k for k, label in ASSET_TYPE_LABELS.items() if type_text in (k, label)),
            ASSET_OTHER,
        )
        appraisal = _parse_money(parts[2], "标的物评估值") if len(parts) > 2 and parts[2] else None
        disposal = _parse_money(parts[3], "标的物处置变价款") if len(parts) > 3 and parts[3] else None
        disposal_date = _parse_date(parts[4], "标的物处置日期") if len(parts) > 4 and parts[4] else None
        old = next((a for a in existing if a.asset_name == name), None)
        assets.append(
            Asset(
                asset_id=old.asset_id if old is not None else new_entity_id("AST"),
                asset_name=name,
                case_id=case_id,
                asset_type=type_key,
                appraisal_value=appraisal,
                disposal_amount=disposal,
                disposal_date=disposal_date,
                notes=old.notes if old is not None else "",
            )
        )
    return assets


def _parse_installments(text: str) -> list:
    """每行「届满日,应履行金额」，用于分期履行各自起算加倍利息。"""
    items: list = []
    for line in (text or "").splitlines():
        raw = line.strip().replace("，", ",")
        if not raw:
            continue
        parts = [p.strip() for p in raw.split(",")]
        due = _parse_date(parts[0], "分期届满日")
        if due is None:
            raise ValueError("分期履行缺少履行期限届满日")
        amount = _parse_money(parts[1] if len(parts) > 1 else "0", "分期履行金额")
        items.append(Installment(due_date=due, amount=amount))
    return items


def _installment_lines(installments: list) -> str:
    return "\n".join(f"{i.due_date.isoformat()},{i.amount}" for i in installments)


def _parse_exclusions(text: str) -> list:
    """每行「起始日,截止日,类型,审查状态」；仅"已核实成立"的期间会被扣除。"""
    items: list = []
    for line in (text or "").splitlines():
        raw = line.strip().replace("，", ",")
        if not raw:
            continue
        parts = [p.strip() for p in raw.split(",")]
        start = _parse_date(parts[0], "不计息起始日")
        if start is None:
            raise ValueError("不计息期间缺少起始日")
        end = _parse_date(parts[1], "不计息截止日") if len(parts) > 1 and parts[1] else None
        type_text = parts[2] if len(parts) > 2 else ""
        type_key = next(
            (k for k, label in EXCLUSION_TYPE_LABELS.items() if type_text in (k, label)), "other"
        )
        review_text = parts[3] if len(parts) > 3 else ""
        review_key = next(
            (k for k, label in PRIORITY_REVIEW_LABELS.items() if review_text in (k, label)),
            PRIORITY_REVIEW_PENDING,
        )
        items.append(
            DoubleInterestExclusion(
                start=start,
                end=end,
                exclusion_type=type_key,
                review_status=review_key,
            )
        )
    return items


def _exclusion_lines(exclusions: list) -> str:
    return "\n".join(
        ",".join(
            [
                e.start.isoformat(),
                e.end.isoformat() if e.end else "",
                e.type_label,
                PRIORITY_REVIEW_LABELS.get(e.review_status, e.review_status),
            ]
        )
        for e in exclusions
    )


def _asset_lines(assets: list) -> str:    return "\n".join(
        ",".join(
            [
                a.asset_name,
                a.type_label,
                "" if a.appraisal_value is None else str(a.appraisal_value),
                "" if a.disposal_amount is None else str(a.disposal_amount),
                a.disposal_date.isoformat() if a.disposal_date else "",
            ]
        )
        for a in assets
    )


class ExecFundApp(App):
    font_name = "Roboto"
    debtor_display = DEBTOR_DISPLAY
    priority_display = PRIORITY_DISPLAY
    priority_review_display = PRIORITY_REVIEW_DISPLAY
    export_state_display = EXPORT_STATE_DISPLAY
    asset_layout_display = ASSET_LAYOUT_DISPLAY
    asset_names = ListProperty([ASSET_NONE_LABEL])

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.session = None
        self.controller: MobileController | None = None
        self.current_case = None
        self.claim_index: int | None = None
        self._last_export_paths: dict[str, Path] = {}
        self._last_export_uris: dict[str, object] = {}

    # ---------- 生命周期 ----------
    def build(self):
        self.font_name = register_cjk_font()
        self.title = "执行款核算与分配工具"
        Builder.load_string(KV)
        sm = ScreenManager()
        for cls in (LoginScreen, CaseListScreen, CaseEditScreen, ClaimEditScreen, WorkScreen):
            sm.add_widget(cls())
        self.sm = sm
        return sm

    def db_path(self) -> Path:
        env = os.environ.get("EXECFUND_MOBILE_DB")
        if env:
            return Path(env)
        try:
            from android.storage import app_storage_path  # type: ignore

            base = Path(app_storage_path())
        except Exception:
            base = Path.home() / ".execfund_mobile"
        base.mkdir(parents=True, exist_ok=True)
        return base / "mobile.db"

    # ---------- 登录 ----------
    def on_unlock(self, pw: str, pw2: str) -> None:
        screen = self.sm.get_screen("login")
        msg = screen.ids.msg
        if len(pw or "") < 6:
            msg.text = "口令至少 6 位"
            return
        path = self.db_path()
        is_new = not path.exists()
        if is_new and pw != pw2:
            msg.text = "两次输入的口令不一致"
            return
        try:
            self.session = open_session(path, pw)
        except VaultError as exc:
            msg.text = str(exc)
            return
        except Exception as exc:
            msg.text = f"{type(exc).__name__}: {exc}"
            return
        self.controller = self.session.controller
        msg.text = ""
        self.sync_settings_ui()
        self.refresh_cases()
        self.sm.current = "cases"

    # ---------- 案件列表 ----------
    def refresh_cases(self) -> None:
        grid = self.sm.get_screen("cases").ids.case_list
        grid.clear_widgets()
        if not self.controller:
            return
        self.controller.refresh()
        if not self.controller.cases:
            grid.add_widget(Label(text="还没有案件，点右上角新增", font_name=self.font_name, size_hint_y=None, height=dp(48)))
            return
        for case in self.controller.cases:
            total = sum((c.principal for c in case.claims), Decimal("0"))
            row = BoxLayout(size_hint_y=None, height=dp(64), spacing=dp(6))
            cb = CheckBox(active=(case.id in self.controller.selected_case_ids), size_hint_x=None, width=dp(40))
            cb.bind(active=lambda _w, val, cid=case.id: self.controller.set_case_selected(cid, val))
            btn = Button(
                text=f"{case.case_no}\n{case.debtor or '（未填被执行人）'}　本金合计 {fmt(total)}",
                font_name=self.font_name,
                halign="left",
            )
            btn.bind(on_release=lambda _b, cid=case.id: self.open_case(cid))
            row.add_widget(cb)
            row.add_widget(btn)
            grid.add_widget(row)

    def select_all_cases(self) -> None:
        if not self.controller:
            return
        self.controller.select_all_cases()
        self.refresh_cases()
        self.toast(f"已全选 {len(self.controller.selected_case_ids)} 个案件")

    def select_same_debtor(self) -> None:
        if not self.controller:
            return
        target = self.current_case.debtor if self.current_case else ""
        if not target and self.controller.cases:
            for c in self.controller.cases:
                if c.id in self.controller.selected_case_ids and (c.debtor or "").strip():
                    target = c.debtor
                    break
        count = self.controller.select_cases_by_debtor(target)
        self.refresh_cases()
        self.toast(f"已筛选同被执行人「{target}」共 {count} 个案件" if count else "请先打开或填写一个含被执行人的案件")

    def new_case(self) -> None:
        if not self.controller:
            return
        case = self.controller.new_case("新案件")
        self.open_case(case.id)

    def open_case(self, case_id: str) -> None:
        case = self.controller.case(case_id) if self.controller else None
        if not case:
            return
        self.current_case = case
        s = self.sm.get_screen("case_edit")
        s.ids.case_no.text = case.case_no
        s.ids.debtor.text = case.debtor
        s.ids.debtor_type.text = DEBTOR_TYPE_LABELS.get(case.debtor_type, DEBTOR_DISPLAY[0])
        s.ids.judgment.text = case.judgment_no
        s.ids.effective.text = case.effective_date.isoformat() if case.effective_date else ""
        s.ids.perform_days.text = str(case.perform_days)
        s.ids.expiry.text = case.expiry_date.isoformat() if case.expiry_date else ""
        s.ids.measure.text = case.measure_date.isoformat() if case.measure_date else ""
        s.ids.fee.text = str(case.execution_fee)
        s.ids.assets.text = _asset_lines(case.assets)
        self.asset_names = [ASSET_NONE_LABEL] + [a.asset_name for a in case.assets]
        self.refresh_claims()
        self.sm.current = "case_edit"

    def refresh_claims(self) -> None:
        grid = self.sm.get_screen("case_edit").ids.claim_list
        grid.clear_widgets()
        if not self.current_case:
            return
        if not self.current_case.claims:
            grid.add_widget(Label(text="（暂无债权）", font_name=self.font_name, size_hint_y=None, height=dp(36)))
            return
        for i, claim in enumerate(self.current_case.claims):
            btn = Button(
                text=f"{claim.creditor}　本金 {fmt(claim.principal)}　剩余按核算",
                font_name=self.font_name,
                size_hint_y=None,
                height=dp(46),
                halign="left",
            )
            btn.bind(on_release=lambda _b, idx=i: self.edit_claim(idx))
            grid.add_widget(btn)

    def save_case(self) -> None:
        if not self.current_case:
            return
        s = self.sm.get_screen("case_edit")
        case = self.current_case
        try:
            case.case_no = s.ids.case_no.text.strip() or case.case_no
            case.debtor = s.ids.debtor.text.strip()
            idx = DEBTOR_DISPLAY.index(s.ids.debtor_type.text) if s.ids.debtor_type.text in DEBTOR_DISPLAY else 0
            case.debtor_type = DEBTOR_VALUES[idx]
            case.judgment_no = s.ids.judgment.text.strip()
            case.effective_date = _parse_date(s.ids.effective.text, "生效日")
            case.perform_days = int(s.ids.perform_days.text or 0)
            case.expiry_date = _parse_date(s.ids.expiry.text, "履行期限届满日")
            case.measure_date = _parse_date(s.ids.measure.text, "执行措施日期")
            case.execution_fee = _parse_money(s.ids.fee.text, "执行费用")
            case.assets = _parse_assets_text(s.ids.assets.text, case.assets, case.id)
        except ValueError as exc:
            self.toast(str(exc))
            return
        self.asset_names = [ASSET_NONE_LABEL] + [a.asset_name for a in case.assets]
        self.controller.save_case(case)
        self.toast("案件已保存")
        self.refresh_cases()

    def delete_current_case(self) -> None:
        if not self.controller or not self.current_case:
            return
        self.controller.delete_case(self.current_case.id)
        self.current_case = None
        self.refresh_cases()
        self.sm.current = "cases"

    # ---------- 债权 ----------
    def new_claim(self) -> None:
        self.claim_index = None
        self._fill_claim(None)

    def edit_claim(self, index: int) -> None:
        if not self.current_case or index >= len(self.current_case.claims):
            return
        self.claim_index = index
        self._fill_claim(self.current_case.claims[index])

    def _fill_claim(self, claim) -> None:
        s = self.sm.get_screen("claim_edit")
        s.ids.claim_msg.text = ""
        s.ids.creditor.text = claim.creditor if claim else ""
        s.ids.principal.text = str(claim.principal) if claim else "0"
        s.ids.costs.text = str(claim.court_costs) if claim else "0"
        s.ids.fixed_interest.text = str(claim.fixed_interest) if claim else "0"
        s.ids.interest_start.text = claim.interest_start.isoformat() if claim and claim.interest_start else ""
        seg = claim.rate_segments[0] if claim and claim.rate_segments else None
        s.ids.annual_rate.text = f"{float(seg.annual_rate) * 100:g}" if seg and seg.annual_rate is not None else ""
        s.ids.lpr_multiple.text = str(seg.lpr_multiple) if seg and seg.lpr_multiple is not None else ""
        s.ids.lpr_term.text = "5年期以上" if (seg and seg.lpr_term == "5y") else "1年期"
        s.ids.payments.text = (
            "\n".join(f"{p.date.isoformat()},{p.amount},{p.kind}" for p in claim.payments) if claim else ""
        )
        s.ids.installments.text = _installment_lines(claim.installments) if claim else ""
        s.ids.exclusions.text = _exclusion_lines(claim.double_exclusions) if claim else ""
        s.ids.priority_type.text = PRIORITY_LABELS.get(claim.priority.type, PRIORITY_DISPLAY[0]) if claim else PRIORITY_DISPLAY[0]
        s.ids.secured.text = str(claim.priority.secured_amount) if claim and claim.priority.secured_amount is not None else ""
        assets = self.current_case.assets if self.current_case else []
        self.asset_names = [ASSET_NONE_LABEL] + [a.asset_name for a in assets]
        selected = ""
        if claim and claim.priority.asset_id:
            selected = next((a.asset_name for a in assets if a.asset_id == claim.priority.asset_id), "")
        s.ids.asset_name.text = selected or ASSET_NONE_LABEL
        s.ids.pri_review.text = (
            PRIORITY_REVIEW_LABELS.get(claim.priority.review_status, PRIORITY_REVIEW_LABELS[PRIORITY_REVIEW_PENDING])
            if claim
            else PRIORITY_REVIEW_LABELS[PRIORITY_REVIEW_PENDING]
        )
        self.sm.current = "claim_edit"

    def delete_current_claim(self) -> None:
        if not self.controller or not self.current_case or self.claim_index is None:
            self.sm.current = "case_edit"
            return
        self.controller.remove_claim(self.current_case, self.claim_index)
        self.claim_index = None
        self.refresh_claims()
        self.refresh_cases()
        self.sm.current = "case_edit"

    def save_claim(self) -> None:
        s = self.sm.get_screen("claim_edit")
        if not self.current_case:
            return
        existing = (
            self.current_case.claims[self.claim_index]
            if self.claim_index is not None and self.claim_index < len(self.current_case.claims)
            else None
        )
        try:
            start = _parse_date(s.ids.interest_start.text, "计息起算日")
            annual = s.ids.annual_rate.text.strip()
            mult = s.ids.lpr_multiple.text.strip()
            lpr_term = "5y" if "5" in s.ids.lpr_term.text else "1y"
            # 编辑已有债权时，无损保留后续多段利率或原 LPR 加点分段
            segments = list(existing.rate_segments[1:]) if existing and len(existing.rate_segments) > 1 else []
            if start and (annual or mult):
                first_seg = RateSegment(
                    start=start,
                    end=existing.rate_segments[0].end if existing and existing.rate_segments else None,
                    annual_rate=Decimal(annual) / Decimal("100") if annual else None,
                    lpr_multiple=Decimal(mult) if mult else None,
                    lpr_term=lpr_term,
                    label=existing.rate_segments[0].label if existing and existing.rate_segments else "",
                )
                segments.insert(0, first_seg)
            elif existing and existing.rate_segments and existing.rate_segments[0].lpr_plus is not None:
                segments.insert(0, existing.rate_segments[0])
            payments = []
            for line in (s.ids.payments.text or "").splitlines():
                line = line.strip()
                if not line:
                    continue
                parts = [p.strip() for p in line.split(",")]
                if len(parts) < 2:
                    raise ValueError("清偿记录格式应为：日期,金额,方式")
                payments.append(
                    Payment(
                        date=_parse_date(parts[0], "清偿日期"),
                        amount=_parse_money(parts[1], "清偿金额"),
                        kind=parts[2] if len(parts) > 2 else "voluntary",
                    )
                )
            ptype = PRIORITY_VALUES[PRIORITY_DISPLAY.index(s.ids.priority_type.text)]
            installments = _parse_installments(s.ids.installments.text)
            exclusions = _parse_exclusions(s.ids.exclusions.text)
            selected_asset = s.ids.asset_name.text.strip()
            asset_id = next(
                (a.asset_id for a in (self.current_case.assets or []) if a.asset_name == selected_asset),
                "",
            )
            review_label = s.ids.pri_review.text
            review_status = next(
                (k for k, v in PRIORITY_REVIEW_LABELS.items() if v == review_label),
                PRIORITY_REVIEW_PENDING,
            )
            claim = Claim(
                id=existing.id if existing is not None else new_entity_id("CL"),
                creditor=s.ids.creditor.text.strip() or "未命名债权人",
                principal=_parse_money(s.ids.principal.text, "判决本金"),
                court_costs=_parse_money(s.ids.costs.text, "诉讼费等费用"),
                fixed_interest=_parse_money(s.ids.fixed_interest.text, "固定利息"),
                fixed_interest_date=existing.fixed_interest_date if existing else None,
                rate_segments=segments,
                interest_start=start,
                interest_end=existing.interest_end if existing else None,
                payments=payments,
                installments=installments,
                double_exclusions=exclusions,
                priority=Priority(
                    type=ptype,
                    secured_amount=_parse_money(s.ids.secured.text, "优先受偿限额") if s.ids.secured.text.strip() else None,
                    subject=existing.priority.subject if existing else "",
                    registered=existing.priority.registered if existing else None,
                    rank=existing.priority.rank if existing else None,
                    note=existing.priority.note if existing else "",
                    asset_id=asset_id,
                    scope=existing.priority.scope if existing else "",
                    establishment_date=existing.priority.establishment_date if existing else None,
                    registration_date=existing.priority.registration_date if existing else None,
                    evidence_reference=existing.priority.evidence_reference if existing else "",
                    legal_basis=existing.priority.legal_basis if existing else "",
                    review_status=review_status,
                ),
                note=existing.note if existing else "",
                interest_base_fixed=existing.interest_base_fixed if existing else False,
            )
        except ValueError as exc:
            s.ids.claim_msg.text = str(exc)
            return
        if self.claim_index is None:
            self.controller.add_claim(self.current_case, claim)
        else:
            self.controller.replace_claim(self.current_case, self.claim_index, claim)
        self.refresh_claims()
        self.refresh_cases()
        self.sm.current = "case_edit"

    # ---------- 工作台 ----------
    FACT_BUTTON_LABELS = {
        "bankruptcy_accepted": "破产受理",
        "cross_criminal": "涉刑事",
    }

    def cycle_fact(self, key: str, widget_id: str) -> None:
        """三态循环：未核实 → 已确认存在 → 已确认不存在 → 未核实。"""
        from ..core.facts import STATE_CHOICES

        current = self.controller.repo.get_setting(f"fact:{key}", "unknown") or "unknown"
        index = STATE_CHOICES.index(current) if current in STATE_CHOICES else 0
        self.controller.set_fact(key, STATE_CHOICES[(index + 1) % len(STATE_CHOICES)])
        self.refresh_fact_buttons()

    def refresh_fact_buttons(self) -> None:
        from ..core.facts import STATE_LABELS

        try:
            screen = self.sm.get_screen("work")
        except Exception:
            return
        for key, widget_id in (
            ("bankruptcy_accepted", "fact_bankruptcy"),
            ("cross_criminal", "fact_criminal"),
        ):
            state = self.controller.repo.get_setting(f"fact:{key}", "unknown") or "unknown"
            if widget_id in screen.ids:
                screen.ids[widget_id].text = f"{self.FACT_BUTTON_LABELS[key]}：{STATE_LABELS.get(state, state)}"

    def goto_work(self) -> None:
        self.sm.current = "work"
        self.refresh_fact_buttons()

    def goto_cases(self) -> None:
        self.refresh_cases()
        self.sm.current = "cases"

    def back_to_case(self) -> None:
        self.sm.current = "case_edit"

    def do_compute(self) -> None:
        s = self.sm.get_screen("work")
        try:
            cutoff = _parse_date(s.ids.cutoff.text, "核算截止日") or date.today()
        except ValueError as exc:
            s.ids.calc_msg.text = str(exc)
            return
        wf = self.controller.compute(cutoff, asset_layout=self._asset_layout())
        grid = s.ids.result_list
        grid.clear_widgets()
        if wf is None:
            s.ids.calc_msg.text = self.controller.last_error
            return
        s.ids.calc_msg.text = f"截止 {cutoff}，共 {len(wf.results)} 条债权（点击行看逐段明细）"
        for idx, row in enumerate(self.controller.result_rows()):
            btn = Button(
                text=f"{row.case_no} / {row.creditor}\n本金 {row.principal}　一般利息 {row.general_interest}\n"
                f"加倍 {row.double_interest}　已清偿 {row.paid}　剩余 {row.outstanding}",
                font_name=self.font_name,
                size_hint_y=None,
                height=dp(78),
                halign="left",
                valign="middle",
                text_size=(dp(310), None),
            )
            btn.bind(on_release=lambda _b, i=idx: self.show_claim_detail(i))
            grid.add_widget(btn)
        self.refresh_rules()

    def show_claim_detail(self, index: int) -> None:
        if not self.controller:
            return
        detail = self.controller.claim_detail_text(index)
        if not detail:
            return
        box = BoxLayout(orientation="vertical", padding=dp(8), spacing=dp(8))
        sv = ScrollView()
        lbl = Label(
            text=detail,
            font_name=self.font_name,
            text_size=(dp(300), None),
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        lbl.bind(texture_size=lambda w, ts: setattr(w, "height", ts[1] + dp(12)))
        sv.add_widget(lbl)
        box.add_widget(sv)
        close = Button(text="关闭", font_name=self.font_name, size_hint_y=None, height=dp(44))
        box.add_widget(close)
        popup = Popup(title="逐段计息与清偿明细", content=box, size_hint=(0.94, 0.9))
        close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def refresh_rules(self) -> None:
        grid = self.sm.get_screen("work").ids.rule_list
        grid.clear_widgets()
        if not self.controller:
            return
        for row in self.controller.rule_rows():
            btn = Button(
                text=f"{row['id']} {row['title']}\n{row['status']}　待确认 {row['pending']}",
                font_name=self.font_name,
                size_hint_y=None,
                height=dp(60),
                halign="left",
            )
            btn.bind(on_release=lambda _b, rid=row["id"]: self.open_rule(rid))
            grid.add_widget(btn)

    def open_rule(self, rule_id: str) -> None:
        rows = [r for r in self.controller.rule_rows() if r["id"] == rule_id]
        if not rows:
            return
        row = rows[0]
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        info = Label(
            text=f"{row['summary']}\n\n{row['basis']}\n\n{row['notes']}\n\n本工具不作出法律结论，请逐项确认。",
            font_name=self.font_name,
            text_size=(dp(300), None),
            size_hint_y=None,
            height=dp(320),
            halign="left",
        )
        box.add_widget(info)
        for item in row["confirmations"]:
            line = BoxLayout(size_hint_y=None, height=dp(56), spacing=dp(6))
            cb = CheckBox(active=item in row["confirmed"], size_hint_x=None, width=dp(40))
            label = Label(text=item, font_name=self.font_name, text_size=(dp(250), None), halign="left")
            cb.bind(active=lambda _w, value, it=item: self.controller.confirm(rule_id, it, value))
            line.add_widget(cb)
            line.add_widget(label)
            box.add_widget(line)
        close = Button(text="关闭", font_name=self.font_name, size_hint_y=None, height=dp(46))
        box.add_widget(close)
        popup = Popup(title=f"{row['id']} {row['title']}", content=box, size_hint=(0.94, 0.9))
        close.bind(on_release=lambda *_: (popup.dismiss(), self.refresh_rules()))
        popup.open()

    def do_distribute(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller or not self.controller.workflow:
            s.ids.dist_msg.text = "请先执行核算"
            return
        mode = "sequential" if "顺序" in s.ids.mode.text else "proportional"
        basis = "principal" if "本金" in s.ids.dist_basis.text else "total"
        try:
            dist = self.controller.distribute(
                s.ids.amount.text or "0",
                s.ids.dist_fee.text or "0",
                mode=mode,
                priority_first=s.ids.priority_first.active,
                court_costs=s.ids.dist_costs.text or "0",
                basis=basis,
                fee_case_no=s.ids.fee_case_no.text.strip(),
                fee_offsets_claim=s.ids.fee_offsets_claim.active,
            )
        except Exception as exc:
            s.ids.dist_msg.text = str(exc)
            return
        grid = s.ids.dist_list
        grid.clear_widgets()
        if dist is None:
            s.ids.dist_msg.text = self.controller.last_error
            return
        passed = self.controller.review_passed()
        s.ids.dist_msg.text = (
            f"可分配 {fmt(dist.distributable)}，基数 {fmt(dist.basis_total)}，"
            f"清偿率 {dist.settle_ratio_percent or '—'}；已分 {fmt(dist.allocated_total)}，"
            f"未分配 {fmt(dist.unallocated)}；复核{'通过' if passed else '存在错误'}"
        )
        for row in self.controller.distribution_rows():
            grid.add_widget(
                Label(
                    text=f"{row.case_no} / {row.creditor}　顺位 {row.rank}\n"
                    f"优先 {row.priority_amount}　普通 {row.ordinary_amount}　本次 {row.total}　余 {row.remaining_after}",
                    font_name=self.font_name,
                    size_hint_y=None,
                    height=dp(64),
                    halign="left",
                    text_size=(dp(330), None),
                )
            )
        self.refresh_review_inline()

    def refresh_review_inline(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller or not self.controller.workflow:
            return
        problems = [r for r in self.controller.review_rows() if r[0] in ("错误", "警告")]
        if problems:
            extra = "；".join(f"[{lv}] {t}" for lv, t, _ in problems[:3])
            s.ids.export_msg.text = "复核提示：" + extra
        else:
            s.ids.export_msg.text = "复核无异常"

    def save_snapshot(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller or not self.controller.workflow:
            s.ids.export_msg.text = "请先核算"
            return
        sid = self.controller.repo.save_snapshot(self.controller.workflow.snapshot)
        s.ids.export_msg.text = f"快照已保存：{sid}"
        self.refresh_snapshots()

    def refresh_snapshots(self) -> None:
        grid = self.sm.get_screen("work").ids.snapshot_list
        grid.clear_widgets()
        if not self.controller:
            return
        for snap in self.controller.repo.list_snapshots()[:20]:
            btn = Button(
                text=f"{snap['id']}　截止 {snap['cutoff']}\n剩余合计 {fmt(snap['total_outstanding'])}　"
                f"指纹 {snap['sha256'][:12]}（点击校验）",
                font_name=self.font_name,
                size_hint_y=None,
                height=dp(58),
                halign="left",
                text_size=(dp(310), None),
            )
            btn.bind(on_release=lambda _b, sid=snap["id"]: self.verify_snapshot_popup(sid))
            grid.add_widget(btn)

    def verify_snapshot_popup(self, snapshot_id: str) -> None:
        if not self.controller:
            return
        ok = self.controller.verify_snapshot(snapshot_id)
        self.sm.get_screen("work").ids.export_msg.text = (
            f"快照 {snapshot_id} 校验通过：内容完整未篡改。"
            if ok
            else f"快照 {snapshot_id} 校验失败：内容与指纹不一致！"
        )

    def _asset_layout(self) -> str:
        s = self.sm.get_screen("work")
        text = s.ids.asset_layout.text if "asset_layout" in s.ids else ASSET_LAYOUT_DISPLAY[0]
        return "per_asset" if text == ASSET_LAYOUT_DISPLAY[1] else "batch"

    def _export_state(self) -> str:
        s = self.sm.get_screen("work")
        text = s.ids.export_state.text if "export_state" in s.ids else EXPORT_STATE_DISPLAY[0]
        return "formal" if text == EXPORT_STATE_DISPLAY[1] else "draft"

    def do_export(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller or not self.controller.workflow:
            s.ids.export_msg.text = "请先核算并分配"
            return
        out = self.export_dir()
        try:
            paths = self.controller.export(
                out,
                debtor=self.current_case.debtor if self.current_case else "",
                state=self._export_state(),
                asset_layout=self._asset_layout(),
            )
        except Exception as exc:
            s.ids.export_msg.text = str(exc)
            return
        self._last_export_paths = paths
        self._last_export_uris = self._publish_to_android_downloads(paths)
        lines = ["已生成（同一快照）："]
        for key, p in paths.items():
            lines.append(f"{key.upper()}  {p.name}")
        if "pdf" not in paths:
            lines.append("安卓版未内置 PDF 排版库，PDF 请在桌面端按同一快照导出")
        if self._last_export_uris:
            lines.append("已同步保存至手机「下载/ExecFund」目录")
        else:
            lines.append(f"目录：{out}")
        s.ids.export_msg.text = "\n".join(lines)
        self.refresh_snapshots()

    def _publish_to_android_downloads(self, paths: dict[str, Path]) -> dict[str, object]:
        """在 Android 10+ (API 29+) 通过 MediaStore.Downloads 写入公共下载目录，无需存储权限。"""
        uris: dict[str, object] = {}
        try:
            from jnius import autoclass  # type: ignore

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            ContentValues = autoclass("android.content.ContentValues")
            MediaStoreDownloads = autoclass("android.provider.MediaStore$Downloads")
            MediaColumns = autoclass("android.provider.MediaStore$MediaColumns")
            Environment = autoclass("android.os.Environment")

            activity = PythonActivity.mActivity
            resolver = activity.getContentResolver()
            mime_map = {
                "pdf": "application/pdf",
                "excel": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "word": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "minutes": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            }
            for key, file_path in paths.items():
                values = ContentValues()
                values.put(MediaColumns.DISPLAY_NAME, file_path.name)
                values.put(MediaColumns.MIME_TYPE, mime_map.get(key, "application/octet-stream"))
                values.put(MediaColumns.RELATIVE_PATH, f"{Environment.DIRECTORY_DOWNLOADS}/ExecFund")
                uri = resolver.insert(MediaStoreDownloads.EXTERNAL_CONTENT_URI, values)
                if uri is not None:
                    out_stream = resolver.openOutputStream(uri)
                    out_stream.write(file_path.read_bytes())
                    out_stream.close()
                    uris[key] = uri
        except Exception:
            return {}
        return uris

    def share_last_export(self) -> None:
        """通过系统 Intent 分享已导出文件（优先使用 MediaStore content:// URI，无需 FileProvider 配置）。"""
        s = self.sm.get_screen("work")
        if not self._last_export_paths:
            s.ids.export_msg.text = "请先导出文书再分享"
            return
        uri = self._last_export_uris.get("pdf") or next(iter(self._last_export_uris.values()), None)
        target = self._last_export_paths.get("pdf") or next(iter(self._last_export_paths.values()))
        try:
            from jnius import autoclass  # type: ignore

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            activity = PythonActivity.mActivity
            if uri is None:
                s.ids.export_msg.text = f"未生成系统共享 URI，文件位于：{target}"
                return
            intent = Intent(Intent.ACTION_SEND)
            intent.setType("*/*")
            intent.putExtra(Intent.EXTRA_STREAM, uri)
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            activity.startActivity(Intent.createChooser(intent, "分享执行款分配文书"))
        except Exception:
            s.ids.export_msg.text = f"当前环境不支持系统分享，文件保存在：{target.parent}"

    def export_dir(self) -> Path:
        base = None
        try:
            from jnius import autoclass  # type: ignore

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            base = activity.getExternalFilesDir(None).getAbsolutePath()
        except Exception:
            base = None
        if not base:
            base = str(Path.home() / "ExecFundExports")
        path = Path(base) / "执行款分配输出"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def sync_settings_ui(self) -> None:
        if not self.controller:
            return
        s = self.sm.get_screen("work")
        cfg = self.controller.settings()
        s.ids.lpr_verified.active = cfg.get("lpr_verified") == "1"
        s.ids.day_basis.text = "360天制" if cfg.get("day_basis") == "360" else "365天制"
        s.ids.double_start.text = "届满当日起算" if cfg.get("double_start_rule") == "expiry_date" else "届满次日起算"

    def save_settings(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller:
            return
        self.controller.set_setting("lpr_verified", "1" if s.ids.lpr_verified.active else "0")
        self.controller.set_setting("day_basis", "360" if "360" in s.ids.day_basis.text else "365")
        self.controller.set_setting(
            "double_start_rule", "expiry_date" if "当日" in s.ids.double_start.text else "next_day"
        )
        s.ids.settings_msg.text = "计算口径与核对状态已保存，下次核算生效。"

    def open_lpr_manager(self) -> None:
        if not self.controller:
            return
        box = BoxLayout(orientation="vertical", padding=dp(8), spacing=dp(6))
        sv = ScrollView()
        grid = GridLayout(cols=1, spacing=dp(4), size_hint_y=None)
        grid.bind(minimum_height=grid.setter("height"))
        sv.add_widget(grid)

        def _reload():
            grid.clear_widgets()
            for entry in reversed(self.controller.lpr_entries()):
                row = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(4))
                five = f" / 5Y:{float(entry.five_year) * 100:.2f}%" if entry.five_year else ""
                row.add_widget(
                    Label(
                        text=f"{entry.effective_date}  1Y:{float(entry.one_year) * 100:.2f}%{five}",
                        font_name=self.font_name,
                        halign="left",
                    )
                )
                del_btn = Button(text="删", font_name=self.font_name, size_hint_x=None, width=dp(48))
                del_btn.bind(on_release=lambda _b, d=entry.effective_date: (self.controller.delete_lpr_entry(d), _reload()))
                row.add_widget(del_btn)
                grid.add_widget(row)

        _reload()
        box.add_widget(sv)

        ed_date = TextInput(hint_text="生效日 YYYY-MM-DD", multiline=False, font_name=self.font_name, size_hint_y=None, height=dp(40))
        add_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(4))
        ed_1y = TextInput(hint_text="1年期%", multiline=False, font_name=self.font_name)
        ed_5y = TextInput(hint_text="5年期%(可空)", multiline=False, font_name=self.font_name)
        add_row.add_widget(ed_1y)
        add_row.add_widget(ed_5y)
        msg_lbl = Label(text="", font_name=self.font_name, size_hint_y=None, height=dp(26), color=(0.85, 0.2, 0.2, 1))
        box.add_widget(ed_date)
        box.add_widget(add_row)
        box.add_widget(msg_lbl)

        btn_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_add = Button(text="新增/更新", font_name=self.font_name)
        b_close = Button(text="关闭", font_name=self.font_name)
        btn_row.add_widget(b_add)
        btn_row.add_widget(b_close)
        box.add_widget(btn_row)

        def _on_add(*_):
            try:
                d = _parse_date(ed_date.text, "生效日")
                if d is None:
                    raise ValueError("请填写生效日")
                self.controller.upsert_lpr_entry(d, ed_1y.text.strip(), ed_5y.text.strip() or None)
                ed_date.text = ""
                ed_1y.text = ""
                ed_5y.text = ""
                msg_lbl.text = ""
                _reload()
            except Exception as exc:
                msg_lbl.text = str(exc)

        popup = Popup(title="LPR 参数维护（单位：%）", content=box, size_hint=(0.94, 0.9))
        b_add.bind(on_release=_on_add)
        b_close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def open_change_passphrase(self) -> None:
        if not self.controller:
            return
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        old_pw = TextInput(hint_text="原口令", password=True, multiline=False, font_name=self.font_name, size_hint_y=None, height=dp(44))
        new_pw1 = TextInput(hint_text="新口令（至少 6 位）", password=True, multiline=False, font_name=self.font_name, size_hint_y=None, height=dp(44))
        new_pw2 = TextInput(hint_text="确认新口令", password=True, multiline=False, font_name=self.font_name, size_hint_y=None, height=dp(44))
        msg_lbl = Label(text="", font_name=self.font_name, size_hint_y=None, height=dp(30), color=(0.85, 0.2, 0.2, 1))
        box.add_widget(old_pw); box.add_widget(new_pw1); box.add_widget(new_pw2); box.add_widget(msg_lbl)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_ok = Button(text="确认修改", font_name=self.font_name)
        b_cancel = Button(text="取消", font_name=self.font_name)
        btns.add_widget(b_ok); btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(title="修改存储口令", content=box, size_hint=(0.9, 0.65))

        def _submit(*_):
            if new_pw1.text != new_pw2.text:
                msg_lbl.text = "两次输入的新口令不一致"
                return
            try:
                self.controller.change_passphrase(old_pw.text, new_pw1.text)
            except Exception as exc:
                msg_lbl.text = str(exc)
                return
            popup.dismiss()
            self.sm.get_screen("work").ids.settings_msg.text = "存储口令已修改并完成全库重加密。"

        b_ok.bind(on_release=_submit)
        b_cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def _backup_dir(self) -> Path:
        p = self.db_path().parent / "backups"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def open_create_backup(self) -> None:
        if not self.controller:
            return
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        pw = TextInput(hint_text="设置备份口令（至少 6 位）", password=True, multiline=False, font_name=self.font_name, size_hint_y=None, height=dp(44))
        msg_lbl = Label(text="", font_name=self.font_name, size_hint_y=None, height=dp(36), text_size=(dp(280), None))
        box.add_widget(pw); box.add_widget(msg_lbl)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_ok = Button(text="生成备份", font_name=self.font_name)
        b_cancel = Button(text="取消", font_name=self.font_name)
        btns.add_widget(b_ok); btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(title="创建加密备份", content=box, size_hint=(0.9, 0.5))

        def _submit(*_):
            try:
                dest = self._backup_dir() / f"execfund-{date.today().strftime('%Y%m%d')}.mbak"
                out = self.controller.create_backup(dest, pw.text)
            except Exception as exc:
                msg_lbl.text = str(exc)
                return
            popup.dismiss()
            self.sm.get_screen("work").ids.settings_msg.text = f"备份已保存：{out.name}"

        b_ok.bind(on_release=_submit)
        b_cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def open_restore_backup(self) -> None:
        if not self.controller:
            return
        files = sorted(self._backup_dir().glob("*.mbak"), reverse=True)
        if not files:
            self.sm.get_screen("work").ids.settings_msg.text = f"未找到备份文件（目录：{self._backup_dir()}）"
            return
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        sp = Spinner(text=files[0].name, values=[f.name for f in files], font_name=self.font_name, size_hint_y=None, height=dp(44))
        pw = TextInput(hint_text="输入备份口令", password=True, multiline=False, font_name=self.font_name, size_hint_y=None, height=dp(44))
        msg_lbl = Label(text="", font_name=self.font_name, size_hint_y=None, height=dp(36), text_size=(dp(280), None))
        box.add_widget(sp); box.add_widget(pw); box.add_widget(msg_lbl)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_ok = Button(text="确认恢复", font_name=self.font_name)
        b_cancel = Button(text="取消", font_name=self.font_name)
        btns.add_widget(b_ok); btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(title="从加密备份恢复", content=box, size_hint=(0.9, 0.55))

        def _submit(*_):
            try:
                self.controller.restore_backup(self._backup_dir() / sp.text, pw.text)
            except Exception as exc:
                msg_lbl.text = str(exc)
                return
            popup.dismiss()
            self.refresh_cases()
            self.sync_settings_ui()
            self.sm.get_screen("work").ids.settings_msg.text = "已从备份恢复数据。"

        b_ok.bind(on_release=_submit)
        b_cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def show_audit(self) -> None:
        if not self.controller:
            return
        rows = self.controller.audit(100)
        text = "\n".join(f"{r['ts']} {r['action']} {r['target']}" for r in rows) or "（暂无日志）"
        box = BoxLayout(orientation="vertical", padding=dp(8), spacing=dp(8))
        sv = ScrollView()
        lbl = Label(text=text, font_name=self.font_name, text_size=(dp(300), None), size_hint_y=None, halign="left", valign="top")
        lbl.bind(texture_size=lambda w, ts: setattr(w, "height", ts[1] + dp(12)))
        sv.add_widget(lbl)
        box.add_widget(sv)
        close = Button(text="关闭", font_name=self.font_name, size_hint_y=None, height=dp(46))
        box.add_widget(close)
        popup = Popup(title="操作日志", content=box, size_hint=(0.94, 0.9))
        close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    # ---------- 工具 ----------
    def toast(self, text: str) -> None:
        """在当前位置显示一行状态文字（不用弹窗，避免遮挡内容）。"""
        screen = self.sm.current_screen
        for attr in ("case_msg", "claim_msg", "list_msg", "calc_msg", "dist_msg", "export_msg", "settings_msg"):
            if attr in screen.ids:
                screen.ids[attr].text = text
                return


def main() -> None:
    ExecFundApp().run()


if __name__ == "__main__":
    main()
