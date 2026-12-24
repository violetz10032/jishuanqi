"""安卓端界面（Kivy）。

设计：手机竖屏单手可用，把 PC 版七个页签压成
「登录 → 案件列表 → 案件编辑 → 债权编辑 → 工作台（核算/规则/分配/导出/设置）」。
工作台内部用底部导航切换，避免窄屏上页签被裁掉点不到。

所有计算调用 app.core / app.service，与 PC 版共用同一套引擎、规则与快照结构。
配色与主题来自 app/mobile/theme.py，新手引导内容来自 app/mobile/guide.py。
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.lang import Builder
from kivy.metrics import dp
from kivy.properties import BooleanProperty, ListProperty, NumericProperty, StringProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.checkbox import CheckBox
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.screenmanager import Screen, ScreenManager, SlideTransition
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput

from ..core.models import (
    DEBTOR_LEGAL_PERSON,
    DEBTOR_NATURAL,
    DEBTOR_OTHER_ORG,
    DEBTOR_TYPE_LABELS,
    PRIORITY_LABELS,
    Claim,
    Payment,
    Priority,
    RateSegment,
    new_entity_id,
)
from ..core.money import fmt
from . import guide as guide_content
from . import file_picker, theme
from .controller import MobileController, open_session
from .store import VaultError

FONT_CANDIDATES = [
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/NotoSansSC-Regular.otf",
    "/system/fonts/NotoSansHans-Regular.otf",
    "/system/fonts/DroidSansFallback.ttf",
    "/system/fonts/DroidSansChinese.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]

# 系统字体目录里按文件名兜底查找（部分机型路径与文件名与上面不同）
FONT_DIRS = [
    "/system/fonts",
    "/usr/share/fonts/opentype/noto",
    "/usr/share/fonts/truetype/noto",
    "/usr/share/fonts/truetype/wqy",
]
FONT_KEYWORDS = (
    "notosanscjk",
    "notosanssc",
    "notosanshans",
    "notoserifcjk",
    "sourcehansans",
    "droidsansfallback",
    "droidsanschinese",
    "wqy",
    "msyh",
    "simhei",
)


def _font_candidates() -> list[str]:
    """汇总候选字体路径：先按已知路径，再扫描系统字体目录按文件名匹配。"""
    paths = [p for p in FONT_CANDIDATES if os.path.exists(p)]
    for directory in FONT_DIRS:
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names:
            if not name.lower().endswith((".ttf", ".ttc", ".otf")):
                continue
            flat = name.lower().replace("-", "").replace("_", "").replace(" ", "")
            if any(key in flat for key in FONT_KEYWORDS):
                path = os.path.join(directory, name)
                if path not in paths:
                    paths.append(path)
    return paths


def _bold_variant(path: str) -> str | None:
    for old in ("-Regular", "Regular", "-regular"):
        if old in path:
            guess = path.replace(old, old.replace("Regular", "Bold").replace("regular", "Bold"))
            if os.path.exists(guess):
                return guess
    return None


def register_cjk_font() -> str:
    """注册中文字体，避免中文显示为方块（"乱码"）。

    关键点：除注册为 "CJK" 供 KV 中显式引用外，同时把 Kivy 的默认字体名 "Roboto"
    指向中文字体。这样 Spinner 下拉选项、Popup 标题与按钮等未显式设置 font_name
    的控件也不会退回到不含中文字形的 Roboto，从而消除"有的字是乱码"的现象。
    """
    for path in _font_candidates():
        try:
            LabelBase.register(name="CJK", fn_regular=path, fn_bold=_bold_variant(path))
        except Exception:
            continue
        try:
            LabelBase.register(name="Roboto", fn_regular=path, fn_bold=_bold_variant(path))
        except Exception:
            pass
        return "CJK"
    return "Roboto"


DEBTOR_VALUES = [DEBTOR_NATURAL, DEBTOR_OTHER_ORG, DEBTOR_LEGAL_PERSON]
DEBTOR_DISPLAY = [DEBTOR_TYPE_LABELS[k] for k in DEBTOR_VALUES]
PRIORITY_VALUES = [
    "none",
    "mortgage",
    "pledge",
    "lien",
    "construction",
    "home_buyer",
    "tax",
    "labor",
    "other",
]
PRIORITY_DISPLAY = [PRIORITY_LABELS[k] for k in PRIORITY_VALUES]

_PALETTE = theme.palette(theme.DEFAULT_ACCENT)

KV = """
#:import dp kivy.metrics.dp
#:import NoTransition kivy.uix.screenmanager.NoTransition

# ==================== 通用样式组件 ====================

<ScreenRoot>:
    orientation: "vertical"
    size_hint: 1, 1
    padding: dp(12), dp(10)
    spacing: dp(8)
    canvas.before:
        Color:
            rgba: app.c_bg
        Rectangle:
            pos: self.pos
            size: self.size

<Card>:
    orientation: "vertical"
    size_hint_y: None
    height: self.minimum_height
    padding: dp(12), dp(10)
    spacing: dp(8)
    canvas.before:
        Color:
            rgba: app.c_card
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(14)]
    canvas.after:
        Color:
            rgba: app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, self.width - 1, self.height - 1, dp(14))
            width: 1

<BrandCard>:
    orientation: "vertical"
    size_hint_y: None
    padding: dp(18), dp(16)
    spacing: dp(6)
    canvas.before:
        Color:
            rgba: app.a_main
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(18)]
        Color:
            rgba: 1, 1, 1, 0.14
        Line:
            rounded_rectangle: (self.x + dp(8), self.y + dp(8), self.width - dp(16), self.height - dp(16), dp(13))
            width: 1

<HeaderBar>:
    size_hint_y: None
    height: dp(56)
    padding: dp(8), dp(8)
    spacing: dp(6)
    canvas.before:
        Color:
            rgba: app.a_main
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(16)]

<HeaderLabel>:
    font_name: app.font_name
    font_size: dp(17)
    bold: True
    color: 1, 1, 1, 1
    halign: "center"
    valign: "middle"
    text_size: self.size

<HintBar>:
    orientation: "vertical"
    size_hint_y: None
    height: dp(44)
    padding: dp(12), dp(6)
    canvas.before:
        Color:
            rgba: app.a_tint
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]
    Label:
        text: root.text
        font_name: app.font_name
        font_size: dp(12)
        color: app.a_main
        bold: True
        halign: "left"
        valign: "middle"
        text_size: self.size

<FieldLabel>:
    font_name: app.font_name
    font_size: dp(12.5)
    color: app.c_text
    bold: True
    size_hint_y: None
    height: dp(20)
    halign: "left"
    valign: "middle"
    text_size: self.size

<FieldHint>:
    font_name: app.font_name
    font_size: dp(10.5)
    color: app.c_muted
    size_hint_y: None
    height: self.texture_size[1] + dp(2)
    halign: "left"
    valign: "top"
    text_size: self.width, None

<Field>:
    orientation: "vertical"
    size_hint_y: None
    height: self.minimum_height
    spacing: dp(2)

<FormInput>:
    font_name: app.font_name
    font_size: dp(14)
    multiline: False
    size_hint_y: None
    height: dp(46)
    write_tab: False
    background_normal: ""
    background_active: ""
    background_color: 0, 0, 0, 0
    foreground_color: app.c_text
    hint_text_color: app.c_disabled
    cursor_color: app.a_main
    selection_color: app.a_main
    padding: dp(12), dp(11), dp(12), dp(11)
    canvas.before:
        Color:
            rgba: app.c_soft
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(11)]
        Color:
            rgba: app.a_main if self.focus else app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, self.width - 1, self.height - 1, dp(11))
            width: 1.2

<FormTextArea>:
    font_name: app.font_name
    font_size: dp(12.5)
    multiline: True
    background_normal: ""
    background_active: ""
    background_color: 0, 0, 0, 0
    foreground_color: app.c_text
    hint_text_color: app.c_disabled
    cursor_color: app.a_main
    padding: dp(10), dp(8)
    canvas.before:
        Color:
            rgba: app.c_soft
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(11)]
        Color:
            rgba: app.a_main if self.focus else app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, self.width - 1, self.height - 1, dp(11))
            width: 1.2

<FormSpinner>:
    font_name: app.font_name
    font_size: dp(13)
    size_hint_y: None
    height: dp(46)
    background_normal: ""
    background_down: ""
    background_color: 0, 0, 0, 0
    color: app.c_text
    canvas.before:
        Color:
            rgba: app.c_soft
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(11)]
        Color:
            rgba: app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, self.width - 1, self.height - 1, dp(11))
            width: 1.2

<RoundedButton>:
    background_normal: ""
    background_down: ""
    background_color: 0, 0, 0, 0
    font_name: app.font_name
    font_size: dp(14)
    bold: True
    size_hint_y: None
    height: dp(50)
    canvas.before:
        Color:
            rgba: self.down_color if self.state == "down" else self.fill_color
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [self.radius_px]

<PrimaryButton>:
    fill_color: app.a_main
    down_color: app.a_soft
    text_color: app.a_on
    color: self.text_color

<GhostButton>:
    fill_color: app.c_soft
    down_color: app.a_tint
    text_color: app.c_text
    color: self.text_color
    font_size: dp(13)
    height: dp(44)

<DangerButton>:
    fill_color: app.c_card
    down_color: app.a_tint
    text_color: app.c_danger
    color: self.text_color
    font_size: dp(13)
    height: dp(44)

<NavButton>:
    fill_color: app.a_tint if self.active else [0, 0, 0, 0]
    down_color: app.a_tint
    text_color: app.a_main if self.active else app.c_muted
    color: self.text_color
    font_size: dp(12.5)
    height: dp(48)

<RowButton>:
    fill_color: app.c_soft
    down_color: app.a_tint
    text_color: app.c_text
    color: self.text_color
    bold: False
    font_size: dp(13)
    halign: "left"
    valign: "middle"
    size_hint_y: None
    height: self.texture_size[1] + dp(24)
    text_size: self.width - dp(28), None
    canvas.before:
        Color:
            rgba: self.down_color if self.state == "down" else self.fill_color
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]
        Color:
            rgba: app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, self.width - 1, self.height - 1, dp(12))
            width: 1

<InfoRow>:
    font_name: app.font_name
    font_size: dp(12.5)
    color: app.c_text
    halign: "left"
    valign: "middle"
    size_hint_y: None
    height: self.texture_size[1] + dp(22)
    text_size: self.width - dp(28), None
    canvas.before:
        Color:
            rgba: app.c_soft
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]

<StatusLabel>:
    font_name: app.font_name
    font_size: dp(11.5)
    color: app.c_muted
    size_hint_y: None
    height: dp(20)
    opacity: 1 if self.text else 0
    halign: "center"
    valign: "middle"
    text_size: self.size

# ==================== 登录 ====================

<LoginScreen>:
    name: "login"
    ScreenRoot:
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: dp(10)
                size_hint_y: None
                height: self.minimum_height
                BrandCard:
                    height: dp(126)
                    Label:
                        text: "执行款核算与分配"
                        font_name: app.font_name
                        font_size: dp(23)
                        bold: True
                        color: 1, 1, 1, 1
                        halign: "left"
                        valign: "middle"
                        text_size: self.size
                    Label:
                        text: "手机版 · 完全离线 · 数据本机加密"
                        font_name: app.font_name
                        font_size: dp(12.5)
                        color: 1, 1, 1, 0.88
                        halign: "left"
                        valign: "middle"
                        text_size: self.size
                    Label:
                        text: "算清利息与剩余债权 → 按规则分配到位款 → 生成方案文书"
                        font_name: app.font_name
                        font_size: dp(11.5)
                        color: 1, 1, 1, 0.8
                        halign: "left"
                        valign: "middle"
                        text_size: self.size
                Card:
                    FieldLabel:
                        text: "本机存储口令"
                    FormInput:
                        id: pw
                        password: True
                        hint_text: "至少 6 位，如 138000abcd"
                    FieldHint:
                        text: "第一次使用：输入口令 → 下格再输入一次 → 点「解锁 / 创建」，即在本机建立加密数据库。"
                    FormInput:
                        id: pw2
                        password: True
                        hint_text: "新建时再次输入口令"
                    FieldHint:
                        text: "已用过本机数据：只需填第一格，直接点「解锁」。口令忘记无法找回。"
                PrimaryButton:
                    text: "解锁 / 创建"
                    height: dp(54)
                    on_release: app.on_unlock(pw.text, pw2.text)
                GhostButton:
                    text: "先看 3 分钟新手引导（不用口令）"
                    on_release: app.open_guide()
                Label:
                    id: msg
                    text: ""
                    font_name: app.font_name
                    font_size: dp(12)
                    color: app.c_danger
                    size_hint_y: None
                    height: self.texture_size[1] + dp(4)
                    text_size: self.width, None
                    halign: "center"
                Label:
                    text: "不联网、不上传；换手机请用「设置 → 创建加密备份」迁移数据。"
                    font_name: app.font_name
                    font_size: dp(10.5)
                    color: app.c_muted
                    size_hint_y: None
                    height: dp(34)
                    text_size: self.width, None
                    halign: "center"

# ==================== 案件列表 ====================

<CaseListScreen>:
    name: "cases"
    ScreenRoot:
        HeaderBar:
            HeaderLabel:
                text: "我的案件"
            GhostButton:
                text: "引导"
                size_hint_x: None
                width: dp(64)
                height: dp(38)
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.open_guide()
        Card:
            FieldLabel:
                id: summary
                text: "共 0 个案件"
            FieldHint:
                text: "勾选表示参与本次一起核算与分配；点卡片进入编辑。同一被执行人多个案件可一起勾选。"
        BoxLayout:
            size_hint_y: None
            height: dp(42)
            spacing: dp(6)
            GhostButton:
                text: "全选"
                on_release: app.select_all_cases()
            GhostButton:
                text: "仅选同被执行人"
                on_release: app.select_same_debtor()
        ScrollView:
            do_scroll_x: False
            GridLayout:
                id: case_list
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height
        PrimaryButton:
            text: "＋ 新增案件"
            on_release: app.new_case()
        GhostButton:
            text: "批量粘贴导入（从 Excel 复制）"
            on_release: app.open_batch_import()
        GhostButton:
            text: "进入工作台 →"
            on_release: app.goto_work()
        StatusLabel:
            id: status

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
                on_release: app.goto_cases()
            HeaderLabel:
                text: "案件信息"
            GhostButton:
                text: "工作台"
                size_hint_x: None
                width: dp(70)
                height: dp(38)
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.goto_work()
        ScrollView:
            do_scroll_x: False
            GridLayout:
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height
                Card:
                    FieldLabel:
                        text: "执行案号（必填）"
                    FormInput:
                        id: case_no
                        hint_text: "（2025）京0105执1234号"
                    FieldLabel:
                        text: "被执行人"
                    FormInput:
                        id: debtor
                        hint_text: "姓名或单位全称"
                    FieldHint:
                        text: "同一被执行人的多个案件，可分别录入后在案件列表一起勾选。"
                    FieldLabel:
                        text: "执行法院"
                    FormInput:
                        id: court
                        hint_text: "北京市朝阳区人民法院"
                    FieldHint:
                        text: "法院全称会出现在分配方案文书抬头，建议填写。"
                    FieldLabel:
                        text: "主体类型（影响分配规则）"
                    FormSpinner:
                        id: debtor_type
                        text: "自然人"
                        values: app.debtor_display
                    FieldHint:
                        text: "自然人一般是顺序受偿；企业法人适用参与分配。选错会导致分配结果与规则提示不同。"
                    FieldLabel:
                        text: "执行依据（判决 / 调解书文号）"
                    FormInput:
                        id: judgment
                        hint_text: "（2024）京0105民初888号"
                Card:
                    FieldLabel:
                        text: "生效日 / 履行天数 / 届满日"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(46)
                        spacing: dp(6)
                        FormInput:
                            id: effective
                            hint_text: "生效日"
                        FormInput:
                            id: perform_days
                            text: "0"
                            input_filter: "int"
                            hint_text: "天数"
                            size_hint_x: None
                            width: dp(74)
                        FormInput:
                            id: expiry
                            hint_text: "届满日"
                    FieldHint:
                        text: "判决写「生效之日起十日内履行」→ 生效日 + 天数 10 自动推算届满日；判决直接写明届满日的填最后一格。"
                    FieldLabel:
                        text: "执行措施日期 / 执行费用"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(46)
                        spacing: dp(6)
                        FormInput:
                            id: measure
                            hint_text: "查封日期"
                        FormInput:
                            id: fee
                            text: "0"
                            input_filter: "float"
                            hint_text: "执行费用"
                    FieldHint:
                        text: "查封/扣押/冻结日期用于「按顺序受偿」排序；执行费用会在分配时先行扣除。"
                Card:
                    BoxLayout:
                        size_hint_y: None
                        height: dp(24)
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
                StatusLabel:
                    id: status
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
                        text: "债权人（申请执行人）"
                    FormInput:
                        id: creditor
                        hint_text: "某银行北京分行"
                    FieldLabel:
                        text: "判决本金 / 诉讼费等费用 / 固定利息"
                    BoxLayout:
                        size_hint_y: None
                        height: dp(46)
                        spacing: dp(6)
                        FormInput:
                            id: principal
                            text: "0"
                            input_filter: "float"
                            hint_text: "本金"
                        FormInput:
                            id: costs
                            text: "0"
                            input_filter: "float"
                            hint_text: "费用"
                        FormInput:
                            id: fixed_interest
                            text: "0"
                            input_filter: "float"
                            hint_text: "固定利息"
                    FieldHint:
                        text: "按判决主文分项填，不要合并；没有的项目填 0。"
                Card:
                    FieldLabel:
                        text: "一般利息起算日"
                    FormInput:
                        id: interest_start
                        hint_text: "YYYY-MM-DD"
                    FieldHint:
                        text: "通常填生效日或履行期限届满次日；不填则不计一般利息。"
                    FieldLabel:
                        text: "一般利息止算日（可留空）"
                    FormInput:
                        id: interest_end
                        hint_text: "YYYY-MM-DD，如 2024-12-31"
                    FieldHint:
                        text: "判决/和解约定了利息截止日就填；留空表示算到核算截止日。"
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
                        text: "判决写「按年利率 6% 计算」就填 6；写「LPR 的 1.5 倍」就填 1.5 并选期限。利率调整过（如 LPR 变动）就再加一段，起算日接上一段即可。"
                Card:
                    FieldLabel:
                        text: "清偿记录（一行一笔：日期,金额,方式）"
                    TextInput:
                        id: payments
                        font_name: app.font_name
                        font_size: dp(13)
                        multiline: True
                        size_hint_y: None
                        height: dp(104)
                        background_normal: ""
                        background_active: ""
                        background_color: 0, 0, 0, 0
                        foreground_color: app.c_text
                        hint_text_color: app.c_disabled
                        cursor_color: app.a_main
                        padding: dp(12), dp(10)
                        hint_text: "2024-08-01,20000,扣划"
                        canvas.before:
                            Color:
                                rgba: app.c_soft
                            RoundedRectangle:
                                pos: self.pos
                                size: self.size
                                radius: [dp(11)]
                            Color:
                                rgba: app.a_main if self.focus else app.c_border
                            Line:
                                rounded_rectangle: (self.x + 0.5, self.y + 0.5, self.width - 1, self.height - 1, dp(11))
                                width: 1.2
                    FieldHint:
                        text: "方式可填：主动履行 / 扣划 / 拍卖变卖。没有清偿记录就留空。"
                Card:
                    FieldLabel:
                        text: "优先权类型"
                    FormSpinner:
                        id: priority_type
                        text: "无优先权（普通债权）"
                        values: app.priority_display
                    FieldLabel:
                        text: "优先受偿限额"
                    FormInput:
                        id: secured
                        input_filter: "float"
                        hint_text: "限额（无优先权可留空）"
                    FieldHint:
                        text: "只有抵押、质权、建设工程价款、消费者购房等情形才选，其余保持「无优先权」。"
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

# ==================== 工作台 ====================

<WorkScreen>:
    name: "work"
    ScreenRoot:
        padding: dp(10), dp(8)
        spacing: dp(6)
        HeaderBar:
            GhostButton:
                text: "← 案件"
                size_hint_x: None
                width: dp(74)
                height: dp(38)
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.goto_cases()
            HeaderLabel:
                text: "工作台"
            GhostButton:
                text: "引导"
                size_hint_x: None
                width: dp(60)
                height: dp(38)
                fill_color: 1, 1, 1, 0.22
                text_color: 1, 1, 1, 1
                on_release: app.open_guide()
        HintBar:
            id: step_hint
            text: "第 1 步 · 先在「案件」里新增案件与债权"
        ScreenManager:
            id: work_sm
            transition: NoTransition()
            Screen:
                name: "calc"
                ScrollView:
                    do_scroll_x: False
                    GridLayout:
                        cols: 1
                        spacing: dp(8)
                        padding: dp(2)
                        size_hint_y: None
                        height: self.minimum_height
                        Card:
                            FieldLabel:
                                text: "核算截止日"
                            BoxLayout:
                                size_hint_y: None
                                height: dp(46)
                                spacing: dp(6)
                                FormInput:
                                    id: cutoff
                                    hint_text: "YYYY-MM-DD（不填默认今天）"
                                PrimaryButton:
                                    text: "开始核算"
                                    size_hint_x: None
                                    width: dp(100)
                                    height: dp(46)
                                    on_release: app.do_compute()
                            FieldHint:
                                text: "一般填执行款到账日或评议日，利息算到这一天为止。"
                            BoxLayout:
                                size_hint_y: None
                                height: dp(34)
                                spacing: dp(4)
                                CheckBox:
                                    id: chk_bankruptcy
                                    size_hint_x: None
                                    width: dp(34)
                                Label:
                                    text: "已受理破产"
                                    font_name: app.font_name
                                    font_size: dp(12)
                                    color: app.c_text
                                    halign: "left"
                                    text_size: self.size
                                CheckBox:
                                    id: chk_criminal
                                    size_hint_x: None
                                    width: dp(34)
                                Label:
                                    text: "涉刑事执行"
                                    font_name: app.font_name
                                    font_size: dp(12)
                                    color: app.c_text
                                    halign: "left"
                                    text_size: self.size
                            FieldHint:
                                text: "按案件事实勾选，会影响规则提示与受偿顺序。"
                        Label:
                            id: calc_msg
                            text: ""
                            font_name: app.font_name
                            font_size: dp(11.5)
                            color: app.c_warn
                            size_hint_y: None
                            height: self.texture_size[1] + dp(4)
                            text_size: self.width, None
                            halign: "left"
                        GridLayout:
                            id: result_list
                            cols: 1
                            spacing: dp(6)
                            size_hint_y: None
                            height: self.minimum_height
            Screen:
                name: "rule"
                ScrollView:
                    do_scroll_x: False
                    GridLayout:
                        cols: 1
                        spacing: dp(6)
                        padding: dp(2)
                        size_hint_y: None
                        height: self.minimum_height
                        FieldHint:
                            text: "点规则查看依据并逐项勾选「人工确认」；未确认完不建议进入分配。"
                        GridLayout:
                            id: rule_list
                            cols: 1
                            spacing: dp(6)
                            size_hint_y: None
                            height: self.minimum_height
            Screen:
                name: "dist"
                ScrollView:
                    do_scroll_x: False
                    GridLayout:
                        cols: 1
                        spacing: dp(8)
                        padding: dp(2)
                        size_hint_y: None
                        height: self.minimum_height
                        Card:
                            FieldLabel:
                                text: "到位款项 / 执行费用"
                            BoxLayout:
                                size_hint_y: None
                                height: dp(46)
                                spacing: dp(6)
                                FormInput:
                                    id: amount
                                    input_filter: "float"
                                    hint_text: "本次到位金额"
                                FormInput:
                                    id: dist_fee
                                    text: "0"
                                    input_filter: "float"
                                    hint_text: "执行费用"
                            FieldLabel:
                                text: "诉讼费 / 分配基数"
                            BoxLayout:
                                size_hint_y: None
                                height: dp(46)
                                spacing: dp(6)
                                FormInput:
                                    id: dist_costs
                                    text: "0"
                                    input_filter: "float"
                                    hint_text: "诉讼费"
                                FormSpinner:
                                    id: dist_basis
                                    text: "按尚未清偿本金"
                                    values: ("按尚未清偿本金", "按剩余债权总额")
                            FieldHint:
                                text: "执行费用与诉讼费会先从到位款项中扣除；基数一般选「尚未清偿本金」。"
                            BoxLayout:
                                size_hint_y: None
                                height: dp(44)
                                spacing: dp(6)
                                FormInput:
                                    id: fee_case_no
                                    hint_text: "费用所属案号（可选）"
                                CheckBox:
                                    id: fee_offsets_claim
                                    size_hint_x: None
                                    width: dp(34)
                                Label:
                                    text: "冲抵费用"
                                    font_name: app.font_name
                                    font_size: dp(12)
                                    color: app.c_text
                                    size_hint_x: None
                                    width: dp(64)
                                    halign: "left"
                                    text_size: self.size
                            FieldLabel:
                                text: "分配方式"
                            BoxLayout:
                                size_hint_y: None
                                height: dp(46)
                                spacing: dp(6)
                                FormSpinner:
                                    id: mode
                                    text: "按债权比例分配"
                                    values: ("按债权比例分配", "按执行措施先后顺序受偿")
                                CheckBox:
                                    id: priority_first
                                    active: True
                                    size_hint_x: None
                                    width: dp(34)
                                Label:
                                    text: "优先债权先行"
                                    font_name: app.font_name
                                    font_size: dp(12)
                                    color: app.c_text
                                    size_hint_x: None
                                    width: dp(96)
                                    halign: "left"
                                    text_size: self.size
                            PrimaryButton:
                                text: "开始分配"
                                height: dp(50)
                                on_release: app.do_distribute()
                        Label:
                            id: dist_msg
                            text: ""
                            font_name: app.font_name
                            font_size: dp(11.5)
                            color: app.c_warn
                            size_hint_y: None
                            height: self.texture_size[1] + dp(4)
                            text_size: self.width, None
                            halign: "left"
                        GridLayout:
                            id: dist_list
                            cols: 1
                            spacing: dp(6)
                            size_hint_y: None
                            height: self.minimum_height
            Screen:
                name: "export"
                ScrollView:
                    do_scroll_x: False
                    GridLayout:
                        cols: 1
                        spacing: dp(8)
                        padding: dp(2)
                        size_hint_y: None
                        height: self.minimum_height
                        PrimaryButton:
                            text: "生成 方案 / 笔录 / Excel / PDF"
                            height: dp(54)
                            on_release: app.do_export()
                        GhostButton:
                            text: "系统分享已导出文件"
                            on_release: app.share_last_export()
                        GhostButton:
                            text: "保存核算快照到本机"
                            on_release: app.save_snapshot()
                        GhostButton:
                            text: "对比两份快照（看计算变化）"
                            on_release: app.open_snapshot_compare()
                        Label:
                            id: export_msg
                            text: ""
                            font_name: app.font_name
                            font_size: dp(11.5)
                            color: app.c_muted
                            size_hint_y: None
                            height: self.texture_size[1] + dp(6)
                            text_size: self.width, None
                            halign: "left"
                        FieldLabel:
                            text: "历史快照（点一条校验是否被篡改）"
                        GridLayout:
                            id: snapshot_list
                            cols: 1
                            spacing: dp(6)
                            size_hint_y: None
                            height: self.minimum_height
            Screen:
                name: "settings"
                ScrollView:
                    do_scroll_x: False
                    GridLayout:
                        cols: 1
                        spacing: dp(8)
                        padding: dp(2)
                        size_hint_y: None
                        height: self.minimum_height
                        Card:
                            FieldLabel:
                                text: "操作人"
                            FormInput:
                                id: operator
                                hint_text: "姓名或工号，如：张三"
                            FieldHint:
                                text: "会写进核算快照与操作日志，便于事后追溯是谁算的、谁导出的。"
                        Card:
                            FieldLabel:
                                text: "计算口径"
                            BoxLayout:
                                size_hint_y: None
                                height: dp(34)
                                spacing: dp(4)
                                CheckBox:
                                    id: lpr_verified
                                    size_hint_x: None
                                    width: dp(34)
                                Label:
                                    text: "LPR 参数已与官方公布值核对"
                                    font_name: app.font_name
                                    font_size: dp(12)
                                    color: app.c_text
                                    halign: "left"
                                    text_size: self.size
                            BoxLayout:
                                size_hint_y: None
                                height: dp(46)
                                spacing: dp(6)
                                FormSpinner:
                                    id: day_basis
                                    text: "365天制"
                                    values: ("365天制", "360天制")
                                FormSpinner:
                                    id: double_start
                                    text: "届满次日起算"
                                    values: ("届满次日起算", "届满当日起算")
                            PrimaryButton:
                                text: "保存计算口径"
                                height: dp(46)
                                on_release: app.save_settings()
                        Card:
                            FieldLabel:
                                text: "界面主题色"
                            FormSpinner:
                                id: accent_spinner
                                text: "藏青（默认）"
                                values: app.accent_display
                                on_text: app.on_accent_spinner(self.text)
                            FieldHint:
                                text: "切换后立即生效，并记住选择。"
                        Card:
                            FieldLabel:
                                text: "数据与安全"
                            GhostButton:
                                text: "维护 LPR 参数表"
                                on_release: app.open_lpr_manager()
                            GhostButton:
                                text: "修改存储口令"
                                on_release: app.open_change_passphrase()
                            BoxLayout:
                                size_hint_y: None
                                height: dp(44)
                                spacing: dp(6)
                                GhostButton:
                                    text: "创建加密备份"
                                    on_release: app.open_create_backup()
                                GhostButton:
                                    text: "从备份恢复"
                                    on_release: app.open_restore_backup()
                            GhostButton:
                                text: "查看操作日志"
                                on_release: app.show_audit()
                            GhostButton:
                                text: "锁定并退出"
                                on_release: app.lock()
                        Label:
                            id: settings_msg
                            text: ""
                            font_name: app.font_name
                            font_size: dp(11.5)
                            color: app.c_muted
                            size_hint_y: None
                            height: self.texture_size[1] + dp(4)
                            text_size: self.width, None
                            halign: "left"
        StatusLabel:
            id: status
        BoxLayout:
            size_hint_y: None
            height: dp(52)
            spacing: dp(2)
            canvas.before:
                Color:
                    rgba: app.c_card
                RoundedRectangle:
                    pos: self.pos
                    size: self.size
                    radius: [dp(14)]
            NavButton:
                id: nav_calc
                text: "核算"
                active: True
                on_release: app.switch_work_tab("calc")
            NavButton:
                id: nav_rule
                text: "规则"
                on_release: app.switch_work_tab("rule")
            NavButton:
                id: nav_dist
                text: "分配"
                on_release: app.switch_work_tab("dist")
            NavButton:
                id: nav_export
                text: "导出"
                on_release: app.switch_work_tab("export")
            NavButton:
                id: nav_settings
                text: "设置"
                on_release: app.switch_work_tab("settings")
"""


# ---------------------------------------------------------------------------
# 界面组件：只负责外观，业务仍全部走 MobileController
# ---------------------------------------------------------------------------


class ScreenRoot(BoxLayout):
    """页面根容器：统一背景与安全边距。"""


class Card(BoxLayout):
    """圆角白底分组卡片。"""


class BrandCard(BoxLayout):
    """登录页顶部品牌区（主色卡片）。"""


class HeaderBar(BoxLayout):
    """顶部标题栏（主色圆角条）。"""


class HeaderLabel(Label):
    """标题栏内的白色标题。"""


class HintBar(BoxLayout):
    """「下一步」提示条，文案由 Python 侧根据流程状态更新。"""

    text = StringProperty("")


class FieldLabel(Label):
    """输入项名称。"""


class FieldHint(Label):
    """输入项下方的填写说明（新手引导的关键）。"""


class Field(BoxLayout):
    """名称 + 输入框 + 说明的纵向组合。"""


class FormInput(TextInput):
    """统一样式的单行输入框。"""


class FormSpinner(Spinner):
    """统一样式的下拉选择。"""


class FormTextArea(TextInput):
    """统一样式的多行文本框（粘贴批量导入、备注用）。"""


class RoundedButton(Button):
    """圆角扁平按钮基类：颜色来自主题，避免默认灰色方块。"""

    fill_color = ListProperty(list(_PALETTE["accent_main"]))
    down_color = ListProperty(list(_PALETTE["accent_soft"]))
    text_color = ListProperty([1, 1, 1, 1])
    radius_px = NumericProperty(dp(12))


class PrimaryButton(RoundedButton):
    """主操作按钮。"""


class GhostButton(RoundedButton):
    """次要操作按钮。"""


class DangerButton(RoundedButton):
    """删除类操作按钮。"""


class NavButton(RoundedButton):
    """工作台底部导航项。"""

    active = BooleanProperty(False)


class RowButton(RoundedButton):
    """列表行（可点击）。"""


class InfoRow(Label):
    """列表行（只读展示）。"""


class StatusLabel(Label):
    """页面底部的一行状态提示。"""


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


def load_kv() -> None:
    """加载 KV 模板（单独成函数，便于无图形环境做语法校验）。"""
    Builder.load_string(KV)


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


class ExecFundApp(App):
    font_name = StringProperty("Roboto")
    debtor_display = ListProperty(DEBTOR_DISPLAY)
    priority_display = ListProperty(PRIORITY_DISPLAY)
    pay_kind_display = ListProperty([label for label, _code in guide_content.PAYMENT_KINDS])
    accent_display = ListProperty([name for name, _m, _t in theme.ACCENTS.values()])
    accent_key = StringProperty(theme.DEFAULT_ACCENT)

    # 主题色（a_ = 主色系，c_ = 中性色），由 apply_theme() 动态刷新
    a_main = ListProperty(list(_PALETTE["accent_main"]))
    a_soft = ListProperty(list(_PALETTE["accent_soft"]))
    a_tint = ListProperty(list(_PALETTE["accent_tint"]))
    a_on = ListProperty(list(_PALETTE["accent_on"]))
    c_bg = ListProperty(list(_PALETTE["screen_bg"]))
    c_card = ListProperty(list(_PALETTE["card_bg"]))
    c_soft = ListProperty(list(_PALETTE["surface_soft"]))
    c_border = ListProperty(list(_PALETTE["border"]))
    c_text = ListProperty(list(_PALETTE["text"]))
    c_muted = ListProperty(list(_PALETTE["muted"]))
    c_danger = ListProperty(list(_PALETTE["danger"]))
    c_warn = ListProperty(list(_PALETTE["warn"]))
    c_success = ListProperty(list(_PALETTE["success"]))
    c_disabled = ListProperty(list(_PALETTE["disabled"]))

    WORK_TABS = (
        ("calc", "nav_calc"),
        ("rule", "nav_rule"),
        ("dist", "nav_dist"),
        ("export", "nav_export"),
        ("settings", "nav_settings"),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.sm = None
        self.session = None
        self.controller: MobileController | None = None
        self.current_case = None
        self.claim_index: int | None = None
        # 债权编辑页的利率段草稿：表格里每行一段，保存时统一转成 RateSegment
        self._segments: list[dict[str, str]] = []
        self._last_export_paths: dict[str, Path] = {}
        self._last_export_uris: dict[str, object] = {}
        self._work_tab = "calc"

    # ---------- 生命周期 ----------
    def build(self):
        self.font_name = register_cjk_font()
        self.title = "执行款核算与分配工具"
        self._setup_window()
        load_kv()
        sm = ScreenManager(transition=SlideTransition(duration=0.18))
        for cls in (LoginScreen, CaseListScreen, CaseEditScreen, ClaimEditScreen, WorkScreen):
            sm.add_widget(cls())
        self.sm = sm
        self.apply_theme(theme.DEFAULT_ACCENT, persist=False)
        self.update_step_hint()
        return sm

    def _setup_window(self) -> None:
        """手机端细节：键盘弹出时把输入框顶到可视区，避免输入被遮挡。"""
        try:
            from kivy.core.window import Window

            if Window is not None:
                Window.softinput_mode = "below_target"
                Window.clearcolor = tuple(theme.rgba(theme.SCREEN_BG))
        except Exception:
            pass

    def on_pause(self):
        return True

    def on_resume(self):
        return True

    # ---------- 主题 ----------
    def apply_theme(self, key: str | None, *, persist: bool = True) -> None:
        key = theme.normalize_accent(key)
        pal = theme.palette(key)
        self.a_main = list(pal["accent_main"])
        self.a_soft = list(pal["accent_soft"])
        self.a_tint = list(pal["accent_tint"])
        self.a_on = list(pal["accent_on"])
        self.c_bg = list(pal["screen_bg"])
        self.c_card = list(pal["card_bg"])
        self.c_soft = list(pal["surface_soft"])
        self.c_border = list(pal["border"])
        self.c_text = list(pal["text"])
        self.c_muted = list(pal["muted"])
        self.c_danger = list(pal["danger"])
        self.c_warn = list(pal["warn"])
        self.c_success = list(pal["success"])
        self.c_disabled = list(pal["disabled"])
        self.accent_key = key
        if persist and self.controller:
            self.controller.set_setting("ui_accent", key)

    def on_accent_spinner(self, label: str) -> None:
        for key, (name, _main, _tint) in theme.ACCENTS.items():
            if name != (label or "").strip():
                continue
            if key == self.accent_key:
                return
            self.apply_theme(key)
            self.toast(f"已切换主题：{name}")
            return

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
        msg.text = ""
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
        # 恢复上次选择的主题（不改存储结构，仅读既有 settings 键）
        self.apply_theme(self.controller.repo.get_setting("ui_accent", ""), persist=False)
        self.sync_settings_ui()
        self.refresh_cases()
        self.switch_work_tab("calc")
        self.sm.current = "cases"
        if not is_new and self.controller.repo.get_setting("onboard_seen") == "1":
            self.toast("已解锁")
            return
        self.toast("解锁成功，先花 3 分钟看看怎么用")
        self.open_guide(first_run=True)

    def lock(self) -> None:
        """锁定并回到登录页：手机借出或离席时避免数据被看到。"""
        if self.session is not None:
            try:
                self.session.store.close()
            except Exception:
                pass
        self.session = None
        self.controller = None
        self.current_case = None
        self.claim_index = None
        self._last_export_paths = {}
        self._last_export_uris = {}
        self.sm.current = "login"
        self.sm.get_screen("login").ids.msg.text = "已锁定，重新输入口令解锁。"
        self.sm.get_screen("login").ids.pw.text = ""
        self.sm.get_screen("login").ids.pw2.text = ""

    # ---------- 新手引导 ----------
    def open_guide(self, first_run: bool = False) -> None:
        pages = guide_content.guide_pages()
        state = {"i": 0}
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(8))
        title = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(16),
            bold=True,
            color=self.a_main,
            size_hint_y=None,
            height=dp(26),
            halign="left",
            valign="middle",
        )
        title.bind(size=lambda w, v: setattr(w, "text_size", v))
        sv = ScrollView(do_scroll_x=False)
        body = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(13),
            color=self.c_text,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        body.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(10), dp(80)), None)))
        body.bind(texture_size=lambda w, ts: setattr(w, "height", ts[1] + dp(8)))
        sv.add_widget(body)
        indicator = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(11),
            color=self.c_muted,
            size_hint_y=None,
            height=dp(20),
        )
        prev_btn = GhostButton(text="上一步", height=dp(44))
        close_btn = GhostButton(text="关闭", height=dp(44))
        next_btn = PrimaryButton(text="下一步", height=dp(48))

        box.add_widget(title)
        box.add_widget(sv)
        box.add_widget(indicator)
        nav = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        nav.add_widget(prev_btn)
        nav.add_widget(close_btn)
        box.add_widget(nav)
        box.add_widget(next_btn)

        popup = Popup(
            title="新手引导 · 3 分钟上手",
            content=box,
            size_hint=(0.95, 0.9),
            title_size=dp(15),
            separator_color=self.a_main,
        )

        def render() -> None:
            i = state["i"]
            page_title, page_body = pages[i]
            title.text = page_title
            body.text = page_body
            indicator.text = f"第 {i + 1} / {len(pages)} 页　左右按钮翻页"
            prev_btn.disabled = i == 0
            prev_btn.opacity = 0.4 if i == 0 else 1
            if i == len(pages) - 1:
                next_btn.text = "填入示例数据，带我走一遍" if self.controller else "我知道了"
            else:
                next_btn.text = "下一步"

        def go(delta: int) -> None:
            state["i"] = min(max(state["i"] + delta, 0), len(pages) - 1)
            render()

        def on_next(*_args) -> None:
            if state["i"] < len(pages) - 1:
                go(1)
                return
            if self.controller:
                self.fill_sample_data()
            popup.dismiss()

        prev_btn.bind(on_release=lambda *_: go(-1))
        next_btn.bind(on_release=on_next)
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=lambda *_: self._mark_onboard_seen())
        render()
        popup.open()

    def _mark_onboard_seen(self) -> None:
        if self.controller:
            self.controller.set_setting("onboard_seen", "1")

    def fill_sample_data(self) -> None:
        """写入一条可直接核算的示例案件（普通案件记录，不改存储结构）。"""
        if not self.controller:
            return
        case = guide_content.build_sample_case()
        self.controller.repo.save_case(case)
        self.refresh_cases()
        self.sm.current = "cases"
        self.toast("已填入示例案件（2 笔债权），进「工作台」可直接核算")

    # ---------- 案件列表 ----------
    def refresh_cases(self) -> None:
        screen = self.sm.get_screen("cases")
        grid = screen.ids.case_list
        grid.clear_widgets()
        if not self.controller:
            return
        self.controller.refresh()
        cases = self.controller.cases
        screen.ids.summary.text = (
            f"共 {len(cases)} 个案件，已勾选 {len(self.controller.selected_case_ids)} 个参与本次核算"
        )
        if not cases:
            grid.add_widget(
                InfoRow(
                    text="还没有案件。点下方「＋ 新增案件」开始录入；点右上角「引导」可填入示例数据先试一遍。"
                )
            )
            return
        for case in cases:
            total = sum((c.principal for c in case.claims), Decimal("0"))
            row = BoxLayout(size_hint_y=None, height=dp(68), spacing=dp(4))
            cb = CheckBox(
                active=(case.id in self.controller.selected_case_ids),
                size_hint_x=None,
                width=dp(40),
            )
            cb.bind(active=lambda _w, val, cid=case.id: self.controller.set_case_selected(cid, val))
            btn = RowButton(
                text=f"{case.case_no}\n{case.debtor or '（未填被执行人）'} · 本金合计 {fmt(total)}"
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
        if not target:
            for c in self.controller.cases:
                if c.id in self.controller.selected_case_ids and (c.debtor or "").strip():
                    target = c.debtor
                    break
        if not target and self.controller.cases:
            target = self.controller.cases[0].debtor
        count = self.controller.select_cases_by_debtor(target)
        self.refresh_cases()
        self.toast(
            f"已筛选同被执行人「{target}」共 {count} 个案件" if count else "请先填写被执行人后再筛选"
        )

    def new_case(self) -> None:
        if not self.controller:
            return
        case = self.controller.new_case("新案件")
        self.open_case(case.id)

    def open_batch_import(self) -> None:
        """批量粘贴导入：从 Excel/WPS 复制多行，预览无误后一次写入。"""
        if not self.controller:
            return
        from .importer import SAMPLE_TEXT, apply_rows, parse_rows

        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(6))
        hint = Label(
            text="每行一条债权：案号,被执行人,债权人,本金,起算日,年利率[,止算日]\n"
            "年利率可写 6 或 LPR1.5；表头行会自动跳过。",
            font_name=self.font_name,
            font_size=dp(11.5),
            color=self.c_muted,
            size_hint_y=None,
            height=dp(44),
            halign="left",
            valign="middle",
            text_size=(dp(290), dp(44)),
        )
        area = FormTextArea(hint_text=SAMPLE_TEXT, size_hint_y=None, height=dp(140))
        preview = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(11.5),
            color=self.c_text,
            size_hint_y=None,
            height=dp(40),
            halign="left",
            valign="top",
            text_size=(dp(290), None),
        )
        preview.bind(texture_size=lambda _w, _v: setattr(preview, "height", preview.texture_size[1] + dp(6)))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(preview)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_check = GhostButton(text="解析预览", height=dp(44))
        b_ok = PrimaryButton(text="确认导入", height=dp(44))
        b_close = GhostButton(text="关闭", height=dp(44))
        for b in (b_check, b_ok, b_close):
            btns.add_widget(b)
        box.add_widget(hint)
        box.add_widget(area)
        box.add_widget(scroll)
        box.add_widget(btns)
        popup = Popup(title="批量粘贴导入", content=box, size_hint=(0.95, 0.9), title_size=dp(15))
        state: dict[str, object] = {"rows": []}

        def _preview(*_args) -> None:
            result = parse_rows(area.text)
            state["rows"] = result.rows
            preview.text = result.preview_text()
            if not result.ok_rows:
                preview.color = self.c_danger
            else:
                preview.color = self.c_text

        def _apply(*_args) -> None:
            rows = state["rows"] or parse_rows(area.text).rows
            ok_rows = [r for r in rows if r.ok]
            if not ok_rows:
                preview.text = "没有可导入的行，请先点「解析预览」检查格式。"
                preview.color = self.c_danger
                return
            new_cases, new_claims = apply_rows(self.controller, ok_rows)
            self.current_case = None
            self.refresh_cases()
            popup.dismiss()
            s = self.sm.get_screen("cases")
            s.ids.status.text = f"导入完成：新增 {new_cases} 个案件、{new_claims} 条债权"
            self.toast("批量导入完成")

        b_check.bind(on_release=_preview)
        b_ok.bind(on_release=_apply)
        b_close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def open_case(self, case_id: str) -> None:
        case = self.controller.case(case_id) if self.controller else None
        if not case:
            return
        self.current_case = case
        s = self.sm.get_screen("case_edit")
        s.ids.case_no.text = case.case_no
        s.ids.debtor.text = case.debtor
        s.ids.court.text = case.court
        s.ids.debtor_type.text = DEBTOR_TYPE_LABELS.get(case.debtor_type, DEBTOR_DISPLAY[0])
        s.ids.judgment.text = case.judgment_no
        s.ids.effective.text = case.effective_date.isoformat() if case.effective_date else ""
        s.ids.perform_days.text = str(case.perform_days)
        s.ids.expiry.text = case.expiry_date.isoformat() if case.expiry_date else ""
        s.ids.measure.text = case.measure_date.isoformat() if case.measure_date else ""
        s.ids.fee.text = str(case.execution_fee)
        s.ids.case_msg.text = ""
        self.refresh_claims()
        self.sm.current = "case_edit"

    def refresh_claims(self) -> None:
        s = self.sm.get_screen("case_edit")
        grid = s.ids.claim_list
        grid.clear_widgets()
        if not self.current_case:
            return
        claims = self.current_case.claims
        s.ids.claim_title.text = f"债权（{len(claims)} 条）· 点一条修改"
        if not claims:
            grid.add_widget(InfoRow(text="还没有债权。点下面「＋ 新增债权」录入本金、起算日、利率。"))
            return
        for i, claim in enumerate(claims):
            priority_label = PRIORITY_LABELS.get(claim.priority.type, "")
            btn = RowButton(
                text=f"{claim.creditor}\n本金 {fmt(claim.principal)} · 优先权：{priority_label}"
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
            case.court = s.ids.court.text.strip()
            idx = DEBTOR_DISPLAY.index(s.ids.debtor_type.text) if s.ids.debtor_type.text in DEBTOR_DISPLAY else 0
            case.debtor_type = DEBTOR_VALUES[idx]
            case.judgment_no = s.ids.judgment.text.strip()
            case.effective_date = _parse_date(s.ids.effective.text, "生效日")
            case.perform_days = int(s.ids.perform_days.text or 0)
            case.expiry_date = _parse_date(s.ids.expiry.text, "履行期限届满日")
            case.measure_date = _parse_date(s.ids.measure.text, "执行措施日期")
            case.execution_fee = _parse_money(s.ids.fee.text, "执行费用")
        except ValueError as exc:
            s.ids.case_msg.text = str(exc)
            return
        s.ids.case_msg.text = ""
        self.controller.save_case(case)
        self.current_case = self.controller.case(case.id)
        self.refresh_cases()
        self.toast("案件已保存")

    def delete_current_case(self) -> None:
        if not self.controller or not self.current_case:
            return
        self.controller.delete_case(self.current_case.id)
        self.current_case = None
        self.refresh_cases()
        self.sm.current = "cases"
        self.toast("案件已删除")

    # ---------- 债权 ----------
    def new_claim(self) -> None:
        self.claim_index = None
        self._fill_claim(None)

    def edit_claim(self, index: int) -> None:
        if not self.current_case or index >= len(self.current_case.claims):
            return
        self.claim_index = index
        self._fill_claim(self.current_case.claims[index])

    # ---------- 利率分段（表格化编辑） ----------
    SEGMENT_TERMS = (("1年期", "1y"), ("5年期以上", "5y"))

    def _segment_summary(self, seg: dict[str, str]) -> str:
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
        return f"{start} ~ {end}\n{rate}{label}"

    def render_segments(self) -> None:
        """把利率段草稿渲染成表格行（每行可点开编辑、右侧可删除）。"""
        if not self.sm or not self.sm.has_screen("claim_edit"):
            return
        table = self.sm.get_screen("claim_edit").ids.segment_list
        table.clear_widgets()
        if not self._segments:
            table.add_widget(
                Label(
                    text="暂无利率段：不填即按「不计一般利息」处理。",
                    font_name=self.font_name,
                    font_size=dp(12),
                    color=self.c_muted,
                    size_hint_y=None,
                    height=dp(28),
                    halign="left",
                    valign="middle",
                    text_size=(dp(300), dp(28)),
                )
            )
            return
        for index, seg in enumerate(self._segments):
            row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(58), spacing=dp(6))
            btn = RowButton(text=self._segment_summary(seg))
            btn.height = dp(58)
            btn.bind(on_release=lambda _b, i=index: self.edit_segment(i))
            remove = DangerButton(text="删除", size_hint_x=None, width=dp(62), height=dp(58))
            remove.bind(on_release=lambda _b, i=index: self.delete_segment(i))
            row.add_widget(btn)
            row.add_widget(remove)
            table.add_widget(row)

    def add_rate_segment(self) -> None:
        s = self.sm.get_screen("claim_edit")
        self._segments.append(
            {
                # 第一段默认沿用「计息起算日」，少填一次
                "start": (s.ids.interest_start.text or "").strip() if not self._segments else "",
                "end": "",
                "annual": "",
                "multiple": "",
                "plus": "",
                "term": "1y",
                "label": "",
            }
        )
        self.render_segments()
        self.edit_segment(len(self._segments) - 1)

    def delete_segment(self, index: int) -> None:
        if 0 <= index < len(self._segments):
            del self._segments[index]
            self.render_segments()

    def edit_segment(self, index: int) -> None:
        if not (0 <= index < len(self._segments)):
            return
        seg = self._segments[index]
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(6))
        grid = GridLayout(cols=1, spacing=dp(4), size_hint_y=None)
        grid.bind(minimum_height=grid.setter("height"))

        def caption(text: str) -> Label:
            return Label(
                text=text,
                font_name=self.font_name,
                font_size=dp(12),
                color=self.c_text,
                bold=True,
                size_hint_y=None,
                height=dp(22),
                halign="left",
                valign="middle",
                text_size=(dp(280), dp(22)),
            )

        start_in = FormInput(text=seg.get("start", ""), hint_text="起算日 如 2024-05-12")
        end_in = FormInput(text=seg.get("end", ""), hint_text="止算日（留空=接下一段或截止日）")
        annual_in = FormInput(text=seg.get("annual", ""), hint_text="年利率 % 如 6", input_filter="float")
        mult_in = FormInput(text=seg.get("multiple", ""), hint_text="或 LPR 倍数 如 1.5", input_filter="float")
        term_sp = FormSpinner(
            text="5年期以上" if seg.get("term") == "5y" else "1年期",
            values=[label for label, _code in self.SEGMENT_TERMS],
        )
        label_in = FormInput(text=seg.get("label", ""), hint_text="说明（可空）如：判决主文第一项")
        for widget, title in (
            (start_in, "本段起算日"),
            (end_in, "本段止算日"),
            (annual_in, "年利率（%）"),
            (mult_in, "LPR 倍数"),
            (term_sp, "LPR 期限"),
            (label_in, "备注"),
        ):
            grid.add_widget(caption(title))
            grid.add_widget(widget)
        msg = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(11.5),
            color=self.c_danger,
            size_hint_y=None,
            height=dp(24),
            halign="left",
            valign="middle",
            text_size=(dp(280), dp(24)),
        )
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(grid)
        box.add_widget(scroll)
        box.add_widget(msg)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_ok = PrimaryButton(text="保存本段", height=dp(44))
        b_cancel = GhostButton(text="取消", height=dp(44))
        btns.add_widget(b_ok)
        btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(
            title=f"第 {index + 1} 段利率",
            content=box,
            size_hint=(0.95, 0.9),
            title_size=dp(15),
        )

        def _submit(*_args) -> None:
            try:
                seg_start = _parse_date(start_in.text, "利率段起算日")
                seg_end = _parse_date(end_in.text, "利率段止算日")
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
            }
            popup.dismiss()
            self.render_segments()

        b_ok.bind(on_release=_submit)
        b_cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def _segments_to_models(self) -> list[RateSegment]:
        """把表格草稿按起算日排序后转成模型；空行（没填起算日）直接忽略。"""
        models: list[RateSegment] = []
        for seg in sorted(self._segments, key=lambda x: x.get("start") or "9999"):
            seg_start = _parse_date(seg.get("start", ""), "利率段起算日")
            if seg_start is None:
                continue
            seg_end = _parse_date(seg.get("end", ""), "利率段止算日")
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
                )
            )
        return models

    def _fill_claim(self, claim) -> None:
        s = self.sm.get_screen("claim_edit")
        s.ids.claim_msg.text = ""
        s.ids.creditor.text = claim.creditor if claim else ""
        s.ids.principal.text = str(claim.principal) if claim else "0"
        s.ids.costs.text = str(claim.court_costs) if claim else "0"
        s.ids.fixed_interest.text = str(claim.fixed_interest) if claim else "0"
        s.ids.interest_start.text = claim.interest_start.isoformat() if claim and claim.interest_start else ""
        s.ids.interest_end.text = claim.interest_end.isoformat() if claim and claim.interest_end else ""
        self._segments = [
            {
                "start": seg.start.isoformat() if seg.start else "",
                "end": seg.end.isoformat() if seg.end else "",
                "annual": f"{float(seg.annual_rate) * 100:g}" if seg.annual_rate is not None else "",
                "multiple": str(seg.lpr_multiple) if seg.lpr_multiple is not None else "",
                "plus": str(seg.lpr_plus) if seg.lpr_plus is not None else "",
                "term": seg.lpr_term or "1y",
                "label": seg.label or "",
            }
            for seg in (claim.rate_segments if claim else [])
        ]
        self.render_segments()
        # 清偿方式按中文显示，用户不必记英文代码
        s.ids.payments.text = (
            "\n".join(
                f"{p.date.isoformat()},{p.amount},{guide_content.payment_kind_label(p.kind)}"
                for p in claim.payments
            )
            if claim
            else ""
        )
        s.ids.priority_type.text = (
            PRIORITY_LABELS.get(claim.priority.type, PRIORITY_DISPLAY[0]) if claim else PRIORITY_DISPLAY[0]
        )
        s.ids.secured.text = (
            str(claim.priority.secured_amount) if claim and claim.priority.secured_amount is not None else ""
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
        self.toast("债权已删除")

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
            interest_end = _parse_date(s.ids.interest_end.text, "计息止算日")
            if start and interest_end and interest_end < start:
                raise ValueError("止算日不能早于计息起算日")
            segments = self._segments_to_models()
            # 起算日可只填在利率段里；两处都填时以「计息起算日」为准
            if not start and segments:
                start = segments[0].start
            payments = []
            for line in (s.ids.payments.text or "").splitlines():
                line = line.strip()
                if not line:
                    continue
                parts = [p.strip() for p in line.replace("，", ",").split(",")]
                if len(parts) < 2:
                    raise ValueError("清偿记录格式应为：日期,金额,方式")
                payments.append(
                    Payment(
                        date=_parse_date(parts[0], "清偿日期"),
                        amount=_parse_money(parts[1], "清偿金额"),
                        kind=guide_content.payment_kind_code(parts[2] if len(parts) > 2 else ""),
                    )
                )
            ptype = PRIORITY_VALUES[PRIORITY_DISPLAY.index(s.ids.priority_type.text)]
            claim = Claim(
                id=existing.id if existing is not None else new_entity_id("CL"),
                creditor=s.ids.creditor.text.strip() or "未命名债权人",
                principal=_parse_money(s.ids.principal.text, "判决本金"),
                court_costs=_parse_money(s.ids.costs.text, "诉讼费等费用"),
                fixed_interest=_parse_money(s.ids.fixed_interest.text, "固定利息"),
                fixed_interest_date=existing.fixed_interest_date if existing else None,
                rate_segments=segments,
                interest_start=start,
                interest_end=interest_end,
                payments=payments,
                priority=Priority(
                    type=ptype,
                    secured_amount=_parse_money(s.ids.secured.text, "优先受偿限额")
                    if s.ids.secured.text.strip()
                    else None,
                    subject=existing.priority.subject if existing else "",
                    registered=existing.priority.registered if existing else None,
                    rank=existing.priority.rank if existing else None,
                    note=existing.priority.note if existing else "",
                ),
                note=existing.note if existing else "",
                interest_base_fixed=existing.interest_base_fixed if existing else False,
            )
        except ValueError as exc:
            s.ids.claim_msg.text = str(exc)
            return
        s.ids.claim_msg.text = ""
        if self.claim_index is None:
            self.controller.add_claim(self.current_case, claim)
        else:
            self.controller.replace_claim(self.current_case, self.claim_index, claim)
        self.refresh_claims()
        self.refresh_cases()
        self.sm.current = "case_edit"
        self.toast("债权已保存")

    # ---------- 工作台 ----------
    def goto_work(self) -> None:
        if not self.controller:
            return
        self.sm.current = "work"
        self.switch_work_tab(self._work_tab)
        self.refresh_snapshots()
        self.sync_settings_ui()
        self.update_step_hint()

    def goto_cases(self) -> None:
        self.refresh_cases()
        self.sm.current = "cases"

    def back_to_case(self) -> None:
        self.sm.current = "case_edit"

    def switch_work_tab(self, name: str) -> None:
        try:
            work = self.sm.get_screen("work")
            work.ids.work_sm.current = name
            for key, btn_id in self.WORK_TABS:
                work.ids[btn_id].active = key == name
        except Exception:
            return
        self._work_tab = name
        if name == "export":
            self.refresh_snapshots()
        elif name == "settings":
            self.sync_settings_ui()
        self.update_step_hint()

    def update_step_hint(self) -> None:
        """顶部「下一步」提示：让第一次用的人知道现在该点哪里。"""
        if not self.sm:
            return
        try:
            bar = self.sm.get_screen("work").ids.step_hint
        except Exception:
            return
        if not self.controller or not self.controller.workflow:
            bar.text = "第 1→2 步 · 回到「案件」录入债权，再来这里点【开始核算】"
            return
        wf = self.controller.workflow
        pending = sum(int(r.get("pending") or 0) for r in self.controller.rule_rows())
        if pending:
            bar.text = f"第 3 步 · 去「规则」逐项确认（还剩 {pending} 项）"
        elif not wf.distribution:
            bar.text = "第 4 步 · 去「分配」填到位款项后点【开始分配】"
        elif not self.controller.review_passed():
            bar.text = "复核有错误项 · 请在「导出」页按提示处理后再导出"
        elif not self._last_export_paths:
            bar.text = "第 5 步 · 去「导出」生成方案 / 笔录 / Excel / PDF"
        else:
            bar.text = "已完成 · 可分享文书，或核对历史快照"

    def do_compute(self) -> None:
        s = self.sm.get_screen("work")
        try:
            cutoff = _parse_date(s.ids.cutoff.text, "核算截止日") or date.today()
        except ValueError as exc:
            s.ids.calc_msg.text = str(exc)
            return
        facts_extra = {
            "bankruptcy_accepted": s.ids.chk_bankruptcy.active,
            "cross_criminal": s.ids.chk_criminal.active,
        }
        wf = self.controller.compute(cutoff, facts_extra=facts_extra)
        grid = s.ids.result_list
        grid.clear_widgets()
        if wf is None:
            s.ids.calc_msg.text = self.controller.last_error
            self.update_step_hint()
            return
        s.ids.calc_msg.text = f"截止 {cutoff}，共 {len(wf.results)} 条债权（点一行看逐段计息明细）"
        for idx, row in enumerate(self.controller.result_rows()):
            btn = RowButton(
                text=(
                    f"{row.case_no} / {row.creditor}\n"
                    f"本金 {row.principal}　一般利息 {row.general_interest}\n"
                    f"加倍 {row.double_interest}　已清偿 {row.paid}\n"
                    f"剩余 {row.outstanding}　{row.priority}"
                )
            )
            btn.bind(on_release=lambda _b, i=idx: self.show_claim_detail(i))
            grid.add_widget(btn)
        self.refresh_rules()
        self.update_step_hint()
        self.toast(f"核算完成：{len(wf.results)} 条债权，去「规则」确认")

    def show_claim_detail(self, index: int) -> None:
        if not self.controller:
            return
        detail = self.controller.claim_detail_text(index)
        if not detail:
            return
        self._text_popup("逐段计息与清偿明细", detail)

    def refresh_rules(self) -> None:
        grid = self.sm.get_screen("work").ids.rule_list
        grid.clear_widgets()
        if not self.controller:
            return
        rows = self.controller.rule_rows()
        if not rows:
            grid.add_widget(InfoRow(text="先完成「核算」，这里才会列出适用的规则与人工确认项。"))
            return
        for row in rows:
            btn = RowButton(
                text=f"{row['id']} {row['title']}\n{row['status']} · 待确认 {row['pending']} 项"
            )
            btn.bind(on_release=lambda _b, rid=row["id"]: self.open_rule(rid))
            grid.add_widget(btn)

    def open_rule(self, rule_id: str) -> None:
        if not self.controller:
            return
        rows = [r for r in self.controller.rule_rows() if r["id"] == rule_id]
        if not rows:
            return
        row = rows[0]
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        sv = ScrollView(do_scroll_x=False)
        grid = GridLayout(cols=1, spacing=dp(6), size_hint_y=None)
        grid.bind(minimum_height=grid.setter("height"))
        info = Label(
            text=(
                f"{row['summary']}\n\n依据：{row['basis']}\n\n{row['notes']}\n\n"
                "本工具不作出法律结论，请逐项确认后再继续。"
            ),
            font_name=self.font_name,
            font_size=dp(12),
            color=self.c_text,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        info.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
        info.bind(texture_size=lambda w, ts: setattr(w, "height", ts[1] + dp(8)))
        grid.add_widget(info)
        confirmations = row["confirmations"]
        if not confirmations:
            grid.add_widget(InfoRow(text="本条规则无需人工确认项。"))
        for item in confirmations:
            line = BoxLayout(size_hint_y=None, height=dp(50), spacing=dp(4))
            cb = CheckBox(active=item in row["confirmed"], size_hint_x=None, width=dp(38))
            lbl = Label(
                text=item,
                font_name=self.font_name,
                font_size=dp(12),
                color=self.c_text,
                halign="left",
                valign="middle",
            )
            lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
            cb.bind(active=lambda _w, value, it=item: self.controller.confirm(rule_id, it, value))
            cb.bind(active=lambda *_a: self.update_step_hint())
            line.add_widget(cb)
            line.add_widget(lbl)
            grid.add_widget(line)
        sv.add_widget(grid)
        box.add_widget(sv)
        close = PrimaryButton(text="完成，返回列表", height=dp(46))
        box.add_widget(close)
        popup = Popup(
            title=f"{row['id']} {row['title']}",
            content=box,
            size_hint=(0.95, 0.9),
            title_size=dp(14),
            separator_color=self.a_main,
        )
        close.bind(on_release=lambda *_: (popup.dismiss(), self.refresh_rules(), self.update_step_hint()))
        popup.open()

    def do_distribute(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller or not self.controller.workflow:
            s.ids.dist_msg.text = "请先在「核算」页执行核算"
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
            self.update_step_hint()
            return
        passed = self.controller.review_passed()
        s.ids.dist_msg.text = (
            f"可分配 {fmt(dist.distributable)}，基数 {fmt(dist.basis_total)}，"
            f"清偿率 {dist.settle_ratio_percent or '—'}\n已分 {fmt(dist.allocated_total)}，"
            f"未分配 {fmt(dist.unallocated)}；复核{'通过' if passed else '存在错误项'}"
        )
        for row in self.controller.distribution_rows():
            grid.add_widget(
                InfoRow(
                    text=(
                        f"{row.case_no} / {row.creditor}\n"
                        f"优先 {row.priority_amount}　普通 {row.ordinary_amount}\n"
                        f"本次 {row.total}　余 {row.remaining_after}"
                    )
                )
            )
        self.refresh_review_inline()
        self.update_step_hint()
        self.toast("分配完成，去「导出」生成文书")

    def refresh_review_inline(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller or not self.controller.workflow:
            return
        problems = [r for r in self.controller.review_rows() if r[0] in ("错误", "警告")]
        if problems:
            extra = "；".join(f"[{lv}] {t}" for lv, t, _ in problems[:3])
            s.ids.export_msg.text = "复核提示：" + extra
        else:
            s.ids.export_msg.text = "复核无异常，可以生成文书。"

    def save_snapshot(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller or not self.controller.workflow:
            s.ids.export_msg.text = "请先执行核算"
            return
        sid = self.controller.repo.save_snapshot(self.controller.workflow.snapshot)
        s.ids.export_msg.text = f"快照已保存：{sid}"
        self.refresh_snapshots()
        self.toast("快照已保存")

    def refresh_snapshots(self) -> None:
        grid = self.sm.get_screen("work").ids.snapshot_list
        grid.clear_widgets()
        if not self.controller:
            return
        snaps = self.controller.repo.list_snapshots()[:20]
        if not snaps:
            grid.add_widget(InfoRow(text="还没有快照。核算后点「保存核算快照」即可留档校验。"))
            return
        for snap in snaps:
            btn = RowButton(
                text=(
                    f"{snap['id']}　截止 {snap['cutoff']}\n"
                    f"剩余合计 {fmt(snap['total_outstanding'])}　指纹 {snap['sha256'][:12]}\n点一下校验是否被篡改"
                )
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
        self.toast("校验通过" if ok else "校验失败")

    def open_snapshot_compare(self) -> None:
        """双快照对比：看两次核算之间金额、分配结果与指纹有没有变化。"""
        if not self.controller:
            return
        s = self.sm.get_screen("work")
        snaps = self.controller.repo.list_snapshots()[:20]
        if len(snaps) < 2:
            s.ids.export_msg.text = "至少要有两份快照才能对比；导出或点「保存核算快照」都会生成一份。"
            return
        ids = [snap["id"] for snap in snaps]
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(6))
        caption = Label(
            text="选两份快照：左边当旧快照，右边当新快照",
            font_name=self.font_name,
            font_size=dp(12),
            color=self.c_muted,
            size_hint_y=None,
            height=dp(24),
            halign="left",
            valign="middle",
            text_size=(dp(280), dp(24)),
        )
        old_sp = FormSpinner(text=ids[1], values=ids)
        new_sp = FormSpinner(text=ids[0], values=ids)
        result = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(12),
            color=self.c_text,
            size_hint_y=None,
            height=dp(40),
            halign="left",
            valign="top",
            text_size=(dp(280), None),
        )
        result.bind(texture_size=lambda _w, _v: setattr(result, "height", result.texture_size[1] + dp(8)))
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(result)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_ok = PrimaryButton(text="开始对比", height=dp(44))
        b_close = GhostButton(text="关闭", height=dp(44))
        btns.add_widget(b_ok)
        btns.add_widget(b_close)
        box.add_widget(caption)
        box.add_widget(old_sp)
        box.add_widget(new_sp)
        box.add_widget(scroll)
        box.add_widget(btns)
        popup = Popup(title="快照对比", content=box, size_hint=(0.95, 0.88), title_size=dp(15))

        def _run(*_args) -> None:
            diff = self.controller.compare_snapshots(old_sp.text, new_sp.text)
            result.text = self._format_snapshot_diff(diff) if diff else self.controller.last_error

        b_ok.bind(on_release=_run)
        b_close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()
        _run()

    def _format_snapshot_diff(self, diff: dict) -> str:
        old, new = diff["left"], diff["right"]
        same_cutoff = old["cutoff"] == new["cutoff"]
        lines = [
            f"旧：截止 {old['cutoff']}　清偿率 {old.get('settle_ratio') or '—'}",
            f"新：截止 {new['cutoff']}　清偿率 {new.get('settle_ratio') or '—'}"
            + ("" if same_cutoff else "　（截止日不同）"),
            "指纹：" + ("两份完全一致（同一份数据）" if diff["hash_same"] else "两份不同（有数据变化）"),
            "",
            "【合计：旧 → 新（差额）】",
        ]
        for row in diff["totals"]:
            if row["delta"] == "0.00":
                lines.append(f"{row['label']}：{row['right']}（无变化）")
            else:
                lines.append(f"{row['label']}：{row['left']} → {row['right']}（{row['delta']}）")
        lines.append("")
        lines.append("【逐债权人本次分配：旧 → 新（差额）】")
        if not diff["creditors"]:
            lines.append("两份快照都没有分配结果，只做过核算。")
        for row in diff["creditors"]:
            lines.append(
                f"{row['case_no']} {row['creditor']}：{row['left_total']} → {row['right_total']}"
                f"（{row['delta']}）　余 {row['left_remaining']} → {row['right_remaining']}"
            )
        return "\n".join(lines)

    def do_export(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller or not self.controller.workflow:
            s.ids.export_msg.text = "请先核算并分配"
            return
        out = self.export_dir()
        try:
            # 被执行人由本次参与核算的案件推导，避免用到别的案件的被执行人
            paths = self.controller.export(out)
        except Exception as exc:
            s.ids.export_msg.text = str(exc)
            return
        self._last_export_paths = paths
        self._last_export_uris = self._publish_to_android_downloads(paths)
        lines = ["已生成（同一快照）："]
        for key, p in paths.items():
            lines.append(f"{key.upper()}　{p.name}")
        if self._last_export_uris:
            lines.append("已同步保存到手机「下载 / ExecFund」目录，可直接用 WPS 打开。")
        else:
            lines.append(f"目录：{out}")
        s.ids.export_msg.text = "\n".join(lines)
        self.refresh_snapshots()
        self.update_step_hint()
        self.toast("文书已生成")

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

    # ---------- 设置 ----------
    def sync_settings_ui(self) -> None:
        if not self.controller:
            return
        s = self.sm.get_screen("work")
        cfg = self.controller.settings()
        s.ids.operator.text = cfg.get("operator", "")
        s.ids.lpr_verified.active = cfg.get("lpr_verified") == "1"
        s.ids.day_basis.text = "360天制" if cfg.get("day_basis") == "360" else "365天制"
        s.ids.double_start.text = "届满当日起算" if cfg.get("double_start_rule") == "expiry_date" else "届满次日起算"
        s.ids.accent_spinner.text = theme.accent_label(cfg.get("ui_accent"))

    def save_settings(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller:
            return
        self.controller.set_setting("lpr_verified", "1" if s.ids.lpr_verified.active else "0")
        self.controller.set_setting("day_basis", "360" if "360" in s.ids.day_basis.text else "365")
        self.controller.set_setting(
            "double_start_rule", "expiry_date" if "当日" in s.ids.double_start.text else "next_day"
        )
        self.controller.set_setting("operator", s.ids.operator.text.strip())
        s.ids.settings_msg.text = "计算口径、操作人与核对状态已保存，下次核算生效。"
        self.toast("设置已保存")

    def open_lpr_manager(self) -> None:
        if not self.controller:
            return
        box = BoxLayout(orientation="vertical", padding=dp(8), spacing=dp(6))
        sv = ScrollView(do_scroll_x=False)
        grid = GridLayout(cols=1, spacing=dp(4), size_hint_y=None)
        grid.bind(minimum_height=grid.setter("height"))
        sv.add_widget(grid)

        def _reload() -> None:
            grid.clear_widgets()
            entries = list(reversed(self.controller.lpr_entries()))
            if not entries:
                grid.add_widget(InfoRow(text="LPR 表为空，请至少录入一条（如 2026-01-20 / 2.95）。"))
            for entry in entries:
                row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(4))
                five = f" / 5Y:{float(entry.five_year) * 100:.2f}%" if entry.five_year else ""
                lbl = Label(
                    text=f"{entry.effective_date}　1Y:{float(entry.one_year) * 100:.2f}%{five}",
                    font_name=self.font_name,
                    font_size=dp(12),
                    color=self.c_text,
                    halign="left",
                    valign="middle",
                )
                lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
                del_btn = GhostButton(text="删", size_hint_x=None, width=dp(52), height=dp(36))
                del_btn.bind(
                    on_release=lambda _b, d=entry.effective_date: (
                        self.controller.delete_lpr_entry(d),
                        _reload(),
                    )
                )
                row.add_widget(lbl)
                row.add_widget(del_btn)
                grid.add_widget(row)

        _reload()
        box.add_widget(sv)

        ed_date = FormInput(hint_text="生效日 YYYY-MM-DD")
        add_row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        ed_1y = FormInput(hint_text="1年期%", input_filter="float")
        ed_5y = FormInput(hint_text="5年期%(可空)", input_filter="float")
        add_row.add_widget(ed_1y)
        add_row.add_widget(ed_5y)
        msg_lbl = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(12),
            color=self.c_danger,
            size_hint_y=None,
            height=dp(26),
        )
        box.add_widget(ed_date)
        box.add_widget(add_row)
        box.add_widget(msg_lbl)

        btn_row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_add = PrimaryButton(text="新增/更新", height=dp(44))
        b_close = GhostButton(text="关闭", height=dp(44))
        btn_row.add_widget(b_add)
        btn_row.add_widget(b_close)
        box.add_widget(btn_row)

        def _on_add(*_args) -> None:
            try:
                d = _parse_date(ed_date.text, "生效日")
                if d is None:
                    raise ValueError("请填写生效日")
                self.controller.upsert_lpr_entry(d, ed_1y.text.strip(), ed_5y.text.strip() or None)
                ed_date.text = ""
                ed_1y.text = ""
                ed_5y.text = ""
                msg_lbl.text = "已保存"
                _reload()
            except Exception as exc:
                msg_lbl.text = str(exc)

        popup = Popup(title="LPR 参数维护（单位：%）", content=box, size_hint=(0.95, 0.9), title_size=dp(15))
        b_add.bind(on_release=_on_add)
        b_close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def open_change_passphrase(self) -> None:
        if not self.controller:
            return
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        old_pw = FormInput(hint_text="原口令", password=True)
        new_pw1 = FormInput(hint_text="新口令（至少 6 位）", password=True)
        new_pw2 = FormInput(hint_text="确认新口令", password=True)
        msg_lbl = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(12),
            color=self.c_danger,
            size_hint_y=None,
            height=dp(30),
        )
        box.add_widget(old_pw)
        box.add_widget(new_pw1)
        box.add_widget(new_pw2)
        box.add_widget(msg_lbl)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_ok = PrimaryButton(text="确认修改", height=dp(44))
        b_cancel = GhostButton(text="取消", height=dp(44))
        btns.add_widget(b_ok)
        btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(title="修改存储口令", content=box, size_hint=(0.95, 0.62), title_size=dp(15))

        def _submit(*_args) -> None:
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
        pw = FormInput(hint_text="设置备份口令（至少 6 位）", password=True)
        msg_lbl = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(12),
            color=self.c_danger,
            size_hint_y=None,
            height=dp(36),
        )
        msg_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
        box.add_widget(pw)
        box.add_widget(msg_lbl)
        b_export = GhostButton(text="生成后另存到手机文件（下载等）", height=dp(44))
        box.add_widget(b_export)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_ok = PrimaryButton(text="生成备份", height=dp(44))
        b_cancel = GhostButton(text="取消", height=dp(44))
        btns.add_widget(b_ok)
        btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(title="创建加密备份", content=box, size_hint=(0.95, 0.58), title_size=dp(15))

        def _submit(*_args) -> None:
            try:
                dest = self._backup_dir() / f"execfund-{date.today().strftime('%Y%m%d')}.mbak"
                out = self.controller.create_backup(dest, pw.text)
            except Exception as exc:
                msg_lbl.text = str(exc)
                return
            popup.dismiss()
            self.sm.get_screen("work").ids.settings_msg.text = f"备份已保存：{out.name}"

        def _export(*_args) -> None:
            try:
                dest = self._backup_dir() / f"execfund-{date.today().strftime('%Y%m%d')}.mbak"
                out = self.controller.create_backup(dest, pw.text)
            except Exception as exc:
                msg_lbl.text = str(exc)
                return
            settings_msg = self.sm.get_screen("work").ids.settings_msg
            settings_msg.text = f"备份已生成：{out.name}，请选择保存位置……"

            def _done(target: str) -> None:
                popup.dismiss()
                settings_msg.text = f"备份已导出：{target}"

            def _fail(message: str) -> None:
                msg_lbl.text = message
                settings_msg.text = f"备份已保存在本机：{out}"

            file_picker.choose_save_file(out.name, out, _done, _fail)

        b_ok.bind(on_release=_submit)
        b_export.bind(on_release=_export)
        b_cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def open_restore_backup(self) -> None:
        if not self.controller:
            return
        files = sorted(self._backup_dir().glob("*.mbak"), reverse=True)
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        sp = FormSpinner(
            text=files[0].name if files else "（本机暂无备份）",
            values=[f.name for f in files] or ["（本机暂无备份）"],
        )
        pw = FormInput(hint_text="输入备份口令", password=True)
        msg_lbl = Label(
            text="恢复会覆盖当前数据（原库自动留 .before-restore 副本）。",
            font_name=self.font_name,
            font_size=dp(11),
            color=self.c_warn,
            size_hint_y=None,
            height=dp(34),
        )
        msg_lbl.bind(size=lambda w, v: setattr(w, "text_size", v))
        box.add_widget(sp)
        box.add_widget(pw)
        box.add_widget(msg_lbl)
        state: dict[str, Path | None] = {"external": None}
        b_pick = GhostButton(text="从手机文件选择备份（.mbak）", height=dp(44))
        box.add_widget(b_pick)
        btns = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        b_ok = PrimaryButton(text="确认恢复", height=dp(44))
        b_cancel = GhostButton(text="取消", height=dp(44))
        btns.add_widget(b_ok)
        btns.add_widget(b_cancel)
        box.add_widget(btns)
        popup = Popup(title="从加密备份恢复", content=box, size_hint=(0.95, 0.68), title_size=dp(15))

        def _picked(path: Path) -> None:
            state["external"] = path
            msg_lbl.color = self.c_warn
            msg_lbl.text = f"已选择外部文件：{path.name}（将覆盖当前数据）"

        def _pick_failed(message: str) -> None:
            msg_lbl.color = self.c_danger
            msg_lbl.text = message

        def _submit(*_args) -> None:
            source = state["external"] or (self._backup_dir() / sp.text)
            try:
                self.controller.restore_backup(source, pw.text)
            except Exception as exc:
                msg_lbl.text = str(exc)
                return
            popup.dismiss()
            if state["external"] is not None:
                try:
                    Path(state["external"]).unlink(missing_ok=True)
                except OSError:
                    pass
            self.refresh_cases()
            self.sync_settings_ui()
            self.sm.get_screen("work").ids.settings_msg.text = "已从备份恢复数据。"

        b_pick.bind(on_release=lambda *_: file_picker.choose_open_file(_picked, _pick_failed))
        b_ok.bind(on_release=_submit)
        b_cancel.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def show_audit(self) -> None:
        if not self.controller:
            return
        rows = self.controller.audit(100)
        text = "\n".join(f"{r['ts']}　{r['action']}　{r['target']}" for r in rows) or "（暂无日志）"
        self._text_popup("操作日志", text)

    # ---------- 工具 ----------
    def _text_popup(self, title: str, text: str) -> None:
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        sv = ScrollView(do_scroll_x=False)
        lbl = Label(
            text=text,
            font_name=self.font_name,
            font_size=dp(12.5),
            color=self.c_text,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(10), dp(80)), None)))
        lbl.bind(texture_size=lambda w, ts: setattr(w, "height", ts[1] + dp(8)))
        sv.add_widget(lbl)
        box.add_widget(sv)
        close = GhostButton(text="关闭", height=dp(44))
        box.add_widget(close)
        popup = Popup(title=title, content=box, size_hint=(0.95, 0.9), title_size=dp(15))
        close.bind(on_release=lambda *_: popup.dismiss())
        popup.open()

    def toast(self, text: str) -> None:
        """在页面底部显示一行状态文字，几秒后自动消失。"""
        if not text or not self.sm:
            return
        screen = self.sm.current_screen
        if "status" in screen.ids:
            screen.ids["status"].text = text
            Clock.unschedule(self._clear_status)
            Clock.schedule_once(self._clear_status, 3.0)

    def _clear_status(self, *_args) -> None:
        if not self.sm:
            return
        for name in ("cases", "case_edit", "claim_edit", "work", "login"):
            try:
                screen = self.sm.get_screen(name)
            except Exception:
                continue
            if "status" in screen.ids:
                screen.ids["status"].text = ""


def main() -> None:
    ExecFundApp().run()


if __name__ == "__main__":
    main()
