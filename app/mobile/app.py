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
from kivy.uix.screenmanager import Screen, ScreenManager
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.tabbedpanel import TabbedPanel, TabbedPanelItem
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
                BoxLayout:
                    orientation: "vertical"
                    padding: dp(10)
                    spacing: dp(10)
                    CheckBox:
                        id: lpr_verified
                        size_hint_y: None
                        height: dp(30)
                    Label:
                        text: "LPR 参数已与官方公布值核对"
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(30)
                    Button:
                        text: "保存设置"
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(48)
                        on_release: app.save_settings()
                    Button:
                        text: "查看操作日志"
                        font_name: app.font_name
                        size_hint_y: None
                        height: dp(48)
                        on_release: app.show_audit()
                    Label:
                        id: settings_msg
                        text: ""
                        font_name: app.font_name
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


class ExecFundApp(App):
    font_name = "Roboto"
    debtor_display = DEBTOR_DISPLAY
    priority_display = PRIORITY_DISPLAY

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.session = None
        self.controller: MobileController | None = None
        self.current_case = None
        self.claim_index: int | None = None
        self._last_export_paths: dict[str, Path] = {}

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
            btn = Button(
                text=f"{case.case_no}\n{case.debtor or '（未填被执行人）'}　本金合计 {fmt(total)}",
                font_name=self.font_name,
                size_hint_y=None,
                height=dp(64),
                halign="left",
            )
            btn.bind(on_release=lambda _b, cid=case.id: self.open_case(cid))
            grid.add_widget(btn)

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
        except ValueError as exc:
            self.toast(str(exc))
            return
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
        s.ids.priority_type.text = PRIORITY_LABELS.get(claim.priority.type, PRIORITY_DISPLAY[0]) if claim else PRIORITY_DISPLAY[0]
        s.ids.secured.text = str(claim.priority.secured_amount) if claim and claim.priority.secured_amount is not None else ""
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
                priority=Priority(
                    type=ptype,
                    secured_amount=_parse_money(s.ids.secured.text, "优先受偿限额") if s.ids.secured.text.strip() else None,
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
        if self.claim_index is None:
            self.controller.add_claim(self.current_case, claim)
        else:
            self.controller.replace_claim(self.current_case, self.claim_index, claim)
        self.refresh_claims()
        self.refresh_cases()
        self.sm.current = "case_edit"

    # ---------- 工作台 ----------
    def goto_work(self) -> None:
        self.sm.current = "work"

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
        wf = self.controller.compute(cutoff)
        grid = s.ids.result_list
        grid.clear_widgets()
        if wf is None:
            s.ids.calc_msg.text = self.controller.last_error
            return
        s.ids.calc_msg.text = f"截止 {cutoff}，共 {len(wf.results)} 条债权"
        for row in self.controller.result_rows():
            grid.add_widget(
                Label(
                    text=f"{row.case_no} / {row.creditor}\n本金 {row.principal}　一般利息 {row.general_interest}\n"
                    f"加倍 {row.double_interest}　已清偿 {row.paid}　剩余 {row.outstanding}",
                    font_name=self.font_name,
                    size_hint_y=None,
                    height=dp(76),
                    halign="left",
                    valign="middle",
                    text_size=(dp(330), None),
                )
            )
        self.refresh_rules()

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
            grid.add_widget(
                Label(
                    text=f"{snap['id']}　截止 {snap['cutoff']}\n剩余合计 {fmt(snap['total_outstanding'])}　"
                    f"指纹 {snap['sha256'][:12]}",
                    font_name=self.font_name,
                    size_hint_y=None,
                    height=dp(56),
                    halign="left",
                    text_size=(dp(330), None),
                )
            )

    def do_export(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller or not self.controller.workflow:
            s.ids.export_msg.text = "请先核算并分配"
            return
        out = self.export_dir()
        try:
            paths = self.controller.export(out, debtor=self.current_case.debtor if self.current_case else "")
        except Exception as exc:
            s.ids.export_msg.text = str(exc)
            return
        self._last_export_paths = paths
        lines = ["已生成（同一快照）："]
        for key, p in paths.items():
            lines.append(f"{key.upper()}  {p.name}")
        lines.append(f"目录：{out}")
        s.ids.export_msg.text = "\n".join(lines)
        self.refresh_snapshots()

    def share_last_export(self) -> None:
        """在 Android 11+ 通过系统 Intent 分享导出文件，避免私有目录外部不可见。"""
        s = self.sm.get_screen("work")
        if not self._last_export_paths:
            s.ids.export_msg.text = "请先导出文书再分享"
            return
        target = self._last_export_paths.get("pdf") or next(iter(self._last_export_paths.values()))
        try:
            from jnius import autoclass  # type: ignore

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            File = autoclass("java.io.File")
            FileProvider = autoclass("androidx.core.content.FileProvider")
            activity = PythonActivity.mActivity
            authority = f"{activity.getPackageName()}.fileprovider"
            uri = FileProvider.getUriForFile(activity, authority, File(str(target)))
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

    def save_settings(self) -> None:
        s = self.sm.get_screen("work")
        if not self.controller:
            return
        self.controller.set_setting("lpr_verified", "1" if s.ids.lpr_verified.active else "0")
        s.ids.settings_msg.text = "设置已保存。LPR 参数需在 PC 端维护后导入，或按需核对。"

    def show_audit(self) -> None:
        if not self.controller:
            return
        rows = self.controller.audit(100)
        text = "\n".join(f"{r['ts']} {r['action']} {r['target']}" for r in rows) or "（暂无日志）"
        box = BoxLayout(orientation="vertical", padding=dp(8))
        box.add_widget(Label(text=text, font_name=self.font_name, text_size=(dp(300), None), halign="left"))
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
