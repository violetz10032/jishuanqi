"""安卓端界面入口。

手机优先（mobile-first）结构：
「登录 → 首页（新建/历史/备份）→ 六步流程 → 复核 → 导出」。

界面拆成多个模块，便于维护：
- ui_base：样式与通用组件；
- ui_home：首页、历史、备份、设置；
- ui_task：六步流程页面；
- ui_edit：案件与债权录入；
- actions_*：各页面的交互逻辑（纯 Python 调用 MobileController）。

所有计算调用 app.core / app.service，与 PC 版共用同一套引擎、规则与快照结构。
"""

from __future__ import annotations

import calendar
import os
from datetime import date, timedelta
from pathlib import Path

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.lang import Builder
from kivy.metrics import dp
from kivy.properties import BooleanProperty, ListProperty, NumericProperty, StringProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.screenmanager import NoTransition, ScreenManager

from ..core.models import (
    DEBTOR_LEGAL_PERSON,
    DEBTOR_NATURAL,
    DEBTOR_OTHER_ORG,
    DEBTOR_TYPE_LABELS,
    PRIORITY_LABELS,
)
from . import accessibility
from . import guide as guide_content
from . import theme
from .actions_assets import AssetsMixin
from .actions_backup import BackupMixin
from .actions_edit import EditMixin
from .actions_export import ExportMixin
from .actions_home import HomeMixin
from .actions_pickers import PickerMixin
from .actions_quick import QuickMixin
from .actions_task import TaskMixin
from .controller import MobileController, open_session
from .store import VaultError
from .ui_base import KV_STYLES, AppPopup
from .ui_edit import KV_EDIT, CaseEditScreen, ClaimEditScreen
from .ui_home import (
    KV_HOME,
    BackupScreen,
    HistoryScreen,
    HomeScreen,
    LoginScreen,
    SettingsScreen,
)
from .ui_quick import KV_QUICK, QuickCalcScreen
from .ui_task import (
    KV_TASK,
    TaskCasesScreen,
    TaskComputeScreen,
    TaskExportScreen,
    TaskFundScreen,
    TaskNewScreen,
    TaskReviewScreen,
)
from .ui_util import parse_date
from .undo import UndoManager

FONT_CANDIDATES = [
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/NotoSansSC-Regular.otf",
    "/system/fonts/NotoSansHans-Regular.otf",
    "/system/fonts/DroidSansFallback.ttf",
    "/system/fonts/DroidSansChinese.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]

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

    同时把 Kivy 默认字体名 "Roboto" 指向中文字体，这样 Spinner 下拉选项、
    Popup 标题与按钮等未显式设置 font_name 的控件也不会退回到不含中文字形的 Roboto。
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
_DEFAULT_METRICS = theme.compute_ui_metrics()

KV = KV_STYLES + KV_HOME + KV_QUICK + KV_TASK + KV_EDIT
_KV_LOADED = False


def resolve_app_icon_path() -> str:
    """定位应用内统一品牌标识图标（蓝金色司法天平＋计算器＋金币），缺失时安全回退为空字符串。"""
    candidates = [
        Path(__file__).resolve().parents[2] / "assets" / "app_icon.png",
        Path.cwd() / "assets" / "app_icon.png",
        Path(__file__).resolve().parents[2] / "assets" / "android" / "icon.png",
    ]
    for path in candidates:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return ""


class ExecFundApp(HomeMixin, QuickMixin, TaskMixin, AssetsMixin, EditMixin, BackupMixin, ExportMixin, PickerMixin, App):
    font_name = StringProperty("Roboto")
    app_icon_path = StringProperty(resolve_app_icon_path())
    debtor_display = ListProperty(DEBTOR_DISPLAY)
    priority_display = ListProperty(PRIORITY_DISPLAY)
    priority_asset_display = ListProperty(["未关联标的物"])
    accent_display = ListProperty([name for name, _m, _t in theme.ACCENTS.values()])
    alloc_order_display = ListProperty(
        [
            "费用→一般利息→本金→加倍利息（默认）",
            "费用→本金→一般利息→加倍利息（先本后息）",
            "费用→本息并还→加倍利息（办案口径）",
            "费用→一般利息→加倍利息→本金",
            "本金→费用→一般利息→加倍利息",
        ]
    )
    accent_key = StringProperty(theme.DEFAULT_ACCENT)

    # 长辈友好与无障碍显示状态（自动持久化到加密 settings 表）
    elder_mode = BooleanProperty(False)
    font_tier = StringProperty(theme.DEFAULT_FONT_TIER)
    high_contrast = BooleanProperty(False)
    voice_help_enabled = BooleanProperty(False)
    system_font_scale = NumericProperty(1.0)
    ui_scale = NumericProperty(1.0)

    # 响应式字号与触控尺寸（标准模式与既有尺寸完全一致；长辈/大号/特大号实时放大）
    fs_title = NumericProperty(dp(_DEFAULT_METRICS["fs_title"]))
    fs_head = NumericProperty(dp(_DEFAULT_METRICS["fs_head"]))
    fs_body = NumericProperty(dp(_DEFAULT_METRICS["fs_body"]))
    fs_input = NumericProperty(dp(_DEFAULT_METRICS["fs_input"]))
    fs_label = NumericProperty(dp(_DEFAULT_METRICS["fs_label"]))
    fs_hint = NumericProperty(dp(_DEFAULT_METRICS["fs_hint"]))
    fs_money = NumericProperty(dp(_DEFAULT_METRICS["fs_money"]))
    fs_btn = NumericProperty(dp(_DEFAULT_METRICS["fs_btn"]))
    fs_btn_sm = NumericProperty(dp(_DEFAULT_METRICS["fs_btn_sm"]))
    btn_h = NumericProperty(dp(_DEFAULT_METRICS["btn_h"]))
    btn_sm_h = NumericProperty(dp(_DEFAULT_METRICS["btn_sm_h"]))
    input_h = NumericProperty(dp(_DEFAULT_METRICS["input_h"]))
    pill_h = NumericProperty(dp(_DEFAULT_METRICS["pill_h"]))
    gap_sm = NumericProperty(dp(_DEFAULT_METRICS["gap_sm"]))
    gap_md = NumericProperty(dp(_DEFAULT_METRICS["gap_md"]))
    card_pad = NumericProperty(dp(_DEFAULT_METRICS["card_pad"]))
    border_w = NumericProperty(_DEFAULT_METRICS["border_w"])

    # 最近一次可撤销操作状态
    can_undo = BooleanProperty(False)
    undo_label = StringProperty("")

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

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.sm = None
        self.session = None
        self.controller: MobileController | None = None
        self.current_case = None
        self.claim_index: int | None = None
        self._segments: list[dict[str, str]] = []
        self._case_draft: dict[str, str] = {}
        self._claim_draft: dict[str, str] = {}
        self._new_task_draft: dict[str, str] = {}
        self._quick_draft: dict[str, str] = {}
        self._editing_new = False
        self._last_export_paths: dict[str, Path] = {}
        self._last_export_uris: dict[str, object] = {}
        self._last_export_snapshot: dict | None = None
        self._last_publish_errors: dict[str, str] = {}
        self._external_backup: Path | None = None
        self._history_keyword = ""
        self._fund_cache: dict | None = None
        self._busy_ops: set[str] = set()
        self._compute_seq: int = 0
        self.undo_manager = UndoManager()
        self.voice_speaker = accessibility.LocalVoiceSpeaker(enabled=False)

    def _begin_op(self, name: str) -> bool:
        """防重复点击/重入锁：同类提交、核算、导出、备份同时只允许执行一次。"""
        if name in self._busy_ops:
            return False
        self._busy_ops.add(name)
        return True

    def _end_op(self, name: str) -> None:
        self._busy_ops.discard(name)

    def flush_pending_drafts(self) -> None:
        """立即落盘所有防抖中的未保存草稿（切屏、锁屏、后台暂停、进程回收前调用，防数据丢失）。"""
        if self.controller is None:
            return
        for fn_name in (
            "_persist_quick_draft",
            "_persist_new_task_draft",
            "_persist_case_draft",
            "_persist_claim_draft",
        ):
            fn = getattr(self, fn_name, None)
            if fn is None:
                continue
            try:
                Clock.unschedule(fn)
            except Exception:
                pass
        try:
            if self.sm is not None and self.sm.has_screen("quick_calc"):
                qs = self.sm.get_screen("quick_calc")
                if any(
                    (qs.ids[k].text or "").strip() not in ("", "0")
                    for k in ("quick_amount", "quick_fee", "quick_other")
                    if k in qs.ids
                ):
                    self._persist_quick_draft()
        except Exception:
            pass
        try:
            if getattr(self, "_editing_new", False) and self._new_task_draft:
                self._persist_new_task_draft()
        except Exception:
            pass
        try:
            if self.current_case is not None and self._case_draft:
                self._persist_case_draft()
        except Exception:
            pass
        try:
            if self.current_case is not None and self._claim_draft:
                self._persist_claim_draft()
        except Exception:
            pass

    # ---------- 生命周期 ----------
    @staticmethod
    def _reset_kv_app_proxy() -> None:
        try:
            from kivy.lang.builder import global_idmap

            proxy = global_idmap.get("app")
            if proxy is not None:
                object.__setattr__(proxy, "_obj", None)
        except Exception:
            pass

    def build(self):
        App._running_app = self
        self._reset_kv_app_proxy()
        self.font_name = register_cjk_font()
        self.app_icon_path = resolve_app_icon_path()
        if self.app_icon_path:
            self.icon = self.app_icon_path
        self.title = "执行款核算与分配工具"
        self._setup_window()
        load_kv()
        sm = ScreenManager(transition=NoTransition())
        for cls in (
            LoginScreen,
            HomeScreen,
            QuickCalcScreen,
            HistoryScreen,
            BackupScreen,
            SettingsScreen,
            TaskNewScreen,
            TaskCasesScreen,
            TaskFundScreen,
            TaskComputeScreen,
            TaskReviewScreen,
            TaskExportScreen,
            CaseEditScreen,
            ClaimEditScreen,
        ):
            sm.add_widget(cls())
        self.sm = sm
        self.sm.bind(current=self._on_screen_change)
        self.system_font_scale = accessibility.read_android_font_scale()
        self._refresh_ui_metrics()
        self.apply_theme(theme.DEFAULT_ACCENT, persist=False)
        return sm

    def _setup_window(self) -> None:
        """手机端细节：键盘弹出时把输入框顶到可视区，监听安卓返回键，防止切屏/恢复出现黑屏残影。"""
        try:
            from kivy.core.window import Window

            if Window is not None:
                Window.softinput_mode = "below_target"
                Window.clearcolor = tuple(theme.rgba(theme.SCREEN_BG))
                Window.bind(on_keyboard=self._on_keyboard)
        except Exception:
            pass

    def _request_redraw(self, *_args) -> None:
        """显式触发窗口重绘与背景色同步，避免 Android GLES2 切屏/关弹窗后残留黑块或残影。"""
        try:
            from kivy.core.window import Window

            if Window is not None:
                Window.clearcolor = tuple(self.c_bg)
                Window.canvas.ask_update()
        except Exception:
            pass

    def _schedule_redraw(self, *_args) -> bool:
        """供 Popup.on_dismiss 绑定的重绘调度：必须返回 False，避免 Kivy 把真值当作取消关闭。"""
        Clock.schedule_once(self._request_redraw, 0)
        return False

    def _dismiss_open_popups(self) -> int:
        """关闭当前挂在 Window 上的全部弹窗（避免切屏、锁定或返回时弹窗滞留遮挡）。"""
        closed = 0
        try:
            from kivy.core.window import Window

            if Window is None:
                return 0
            for child in list(Window.children):
                if isinstance(child, Popup):
                    try:
                        child.dismiss()
                        closed += 1
                    except Exception:
                        pass
        except Exception:
            pass
        return closed

    def _unfocus_inputs(self, widget) -> None:
        """切屏时收起聚焦中的输入框与软键盘，避免软键盘遮挡新页面或留下光标残影。"""
        from kivy.uix.textinput import TextInput

        if isinstance(widget, TextInput) and widget.focus:
            widget.focus = False
            return
        for child in getattr(widget, "children", ()):
            self._unfocus_inputs(child)

    def _reset_scrollviews(self, widget) -> None:
        from kivy.uix.scrollview import ScrollView

        if isinstance(widget, ScrollView):
            widget.scroll_y = 1.0
            widget.scroll_x = 0.0
        for child in getattr(widget, "children", ()):
            self._reset_scrollviews(child)

    _SCREEN_A11Y_TITLES = {
        "login": "解锁页面",
        "home": "首页",
        "quick_calc": "快速计算页面",
        "history": "历史核算与快照页面",
        "backup": "数据备份与恢复页面",
        "settings": "设置与长辈友好模式页面",
        "task_new": "第一步 新建核算",
        "task_cases": "第二步 添加案件与债权",
        "task_fund": "第三步 执行款与分配设置",
        "task_compute": "第四步 自动核算结果",
        "task_review": "第五步 人工复核",
        "task_export": "第六步 导出分配材料",
        "case_edit": "案件信息编辑页面",
        "claim_edit": "债权信息编辑页面",
    }

    def _on_screen_change(self, sm, current_name: str) -> None:
        if current_name != "task_compute":
            self._compute_seq += 1
            self._end_op("compute")
        self.flush_pending_drafts()
        try:
            for scr in sm.screens:
                if scr is not sm.current_screen:
                    self._unfocus_inputs(scr)
            if sm.current_screen is not None:
                self._reset_scrollviews(sm.current_screen)
        except Exception:
            pass
        title = self._SCREEN_A11Y_TITLES.get(current_name)
        if title:
            accessibility.announce_for_accessibility(title)
        Clock.schedule_once(self._request_redraw, 0)

    def _on_keyboard(self, _window, key: int, *_args) -> bool:
        """处理 Android 返回键（keycode 27）：先关弹窗，再按流程逐级返回，避免误退应用。"""
        if key != 27:
            return False
        try:
            from kivy.core.window import Window

            if Window is not None:
                for child in list(Window.children):
                    if isinstance(child, Popup):
                        child.dismiss()
                        self._request_redraw()
                        return True
        except Exception:
            pass
        if self.sm is None:
            return False
        cur = self.sm.current
        if cur in ("login", "home"):
            return False
        back_map = {
            "quick_calc": self.goto_home,
            "history": self.goto_home,
            "backup": self.goto_home,
            "settings": self.goto_home,
            "task_new": self.goto_home,
            "task_cases": self.back_to_task_new,
            "task_fund": self.goto_task_cases,
            "task_compute": self.goto_task_fund,
            "task_review": self.goto_task_compute,
            "task_export": self.goto_task_review,
            "case_edit": self.back_to_task_cases,
            "claim_edit": self.back_to_case,
        }
        handler = back_map.get(cur)
        if handler is not None:
            handler()
            return True
        return False

    def on_pause(self):
        # 切到后台/锁屏/进程回收前立即刷盘未落盘草稿，避免数据丢失
        self.flush_pending_drafts()
        return True

    def on_resume(self):
        # 返回前台时重新同步 Android 系统字体缩放
        self.system_font_scale = accessibility.read_android_font_scale()
        self._refresh_ui_metrics()
        if self.sm is not None and self.sm.current == "home":
            self.refresh_home()
        Clock.schedule_once(self._request_redraw, 0.05)
        return True

    def on_stop(self):
        self._compute_seq += 1
        self._busy_ops.clear()
        self.flush_pending_drafts()
        self._dismiss_open_popups()
        self.voice_speaker.stop()
        self.undo_manager.clear()
        self._sync_undo_props()
        try:
            from kivy.core.window import Window

            if Window is not None:
                Window.unbind(on_keyboard=self._on_keyboard)
        except Exception:
            pass
        if self.session is not None:
            try:
                self.session.store.close()
            except Exception:
                pass
        self.session = None
        self.controller = None
        self._reset_kv_app_proxy()

    # ---------- 主题与长辈友好/无障碍显示 ----------
    def _refresh_ui_metrics(self) -> None:
        m = theme.compute_ui_metrics(
            elder_mode=bool(self.elder_mode),
            font_tier=self.font_tier,
            high_contrast=bool(self.high_contrast),
            system_font_scale=float(self.system_font_scale or 1.0),
        )
        self.ui_scale = m["font_scale"]
        self.fs_title = dp(m["fs_title"])
        self.fs_head = dp(m["fs_head"])
        self.fs_body = dp(m["fs_body"])
        self.fs_input = dp(m["fs_input"])
        self.fs_label = dp(m["fs_label"])
        self.fs_hint = dp(m["fs_hint"])
        self.fs_money = dp(m["fs_money"])
        self.fs_btn = dp(m["fs_btn"])
        self.fs_btn_sm = dp(m["fs_btn_sm"])
        self.btn_h = dp(m["btn_h"])
        self.btn_sm_h = dp(m["btn_sm_h"])
        self.input_h = dp(m["input_h"])
        self.pill_h = dp(m["pill_h"])
        self.gap_sm = dp(m["gap_sm"])
        self.gap_md = dp(m["gap_md"])
        self.card_pad = dp(m["card_pad"])
        self.border_w = m["border_w"]

    def apply_accessibility_settings(
        self,
        *,
        elder_mode: bool | None = None,
        font_tier: str | None = None,
        high_contrast: bool | None = None,
        voice_help: bool | None = None,
        persist: bool = True,
    ) -> None:
        """应用长辈友好模式、字号档位、高对比度与离线语音朗读，并自动持久化。"""
        if elder_mode is not None:
            self.elder_mode = bool(elder_mode)
        if font_tier is not None:
            self.font_tier = theme.normalize_font_tier(font_tier)
        if high_contrast is not None:
            self.high_contrast = bool(high_contrast)
        if voice_help is not None:
            self.voice_help_enabled = bool(voice_help)
            self.voice_speaker.enabled = self.voice_help_enabled
            if not self.voice_help_enabled:
                self.voice_speaker.stop()
        self._refresh_ui_metrics()
        self.apply_theme(self.accent_key, persist=False)
        if persist and self.controller is not None:
            self.controller.set_setting("ui_elder_mode", "1" if self.elder_mode else "0")
            self.controller.set_setting("ui_font_tier", self.font_tier)
            self.controller.set_setting("ui_high_contrast", "1" if self.high_contrast else "0")
            self.controller.set_setting("ui_voice_help", "1" if self.voice_help_enabled else "0")
        if self.sm is not None and self.sm.has_screen("settings"):
            self.sync_settings_ui()
        Clock.schedule_once(self._request_redraw, 0)

    def toggle_elder_mode(self, enabled: bool) -> None:
        """设置页一键切换长辈友好模式（开启时自动切至大号字体+高对比度+大按钮，均可再微调）。"""
        enabled = bool(enabled)
        if enabled:
            next_tier = self.font_tier if self.font_tier in ("large", "xlarge") else "large"
            self.apply_accessibility_settings(
                elder_mode=True,
                font_tier=next_tier,
                high_contrast=True,
                persist=True,
            )
            msg = "已开启长辈友好模式（大字体、高对比度、大按钮已自动保存）"
        else:
            self.apply_accessibility_settings(
                elder_mode=False,
                font_tier=theme.DEFAULT_FONT_TIER,
                high_contrast=False,
                persist=True,
            )
            msg = "已恢复标准模式（已自动保存）"
        accessibility.announce_for_accessibility(msg)
        self.toast(msg)

    def set_font_tier(self, tier: str) -> None:
        norm = theme.normalize_font_tier(tier)
        self.apply_accessibility_settings(font_tier=norm, persist=True)
        msg = f"字号已切换为「{theme.font_tier_label(norm)}」（已自动保存）"
        accessibility.announce_for_accessibility(msg)
        self.toast(msg)

    def toggle_high_contrast(self, enabled: bool) -> None:
        self.apply_accessibility_settings(high_contrast=bool(enabled), persist=True)
        msg = "已开启高对比度显示（已自动保存）" if enabled else "已关闭高对比度显示（已自动保存）"
        accessibility.announce_for_accessibility(msg)
        self.toast(msg)

    def toggle_voice_help(self, enabled: bool) -> None:
        self.apply_accessibility_settings(voice_help=bool(enabled), persist=True)
        msg = (
            "已开启本地语音朗读字段说明（离线运行、不联网、不上传案件信息）"
            if enabled
            else "已关闭本地语音朗读字段说明"
        )
        accessibility.announce_for_accessibility(msg)
        self.toast(msg)

    def apply_theme(self, key: str | None, *, persist: bool = True) -> None:
        key = theme.normalize_accent(key)
        pal = theme.palette(key, high_contrast=bool(self.high_contrast))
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
        Clock.schedule_once(self._request_redraw, 0)

    def accent_label(self, key: str | None) -> str:
        return theme.accent_label(key)

    def on_accent_spinner(self, label: str) -> None:
        for key, (name, _main, _tint) in theme.ACCENTS.items():
            if name != (label or "").strip():
                continue
            if key == self.accent_key:
                return
            self.apply_theme(key)
            self.toast(f"已切换主题：{name}")
            return

    def focus_next(self, widget) -> None:
        """软键盘回车/下一项时将焦点顺畅移至下一可编辑输入框。"""
        if widget is not None and not getattr(widget, "disabled", False):
            widget.focus = True

    # ---------- 撤销最近一次可撤销操作 ----------
    def _sync_undo_props(self) -> None:
        self.can_undo = self.undo_manager.can_undo
        self.undo_label = self.undo_manager.last_label

    def record_undo(self, label: str, undo_fn, detail: str = "") -> None:
        self.undo_manager.record(label, undo_fn, detail=detail)
        self._sync_undo_props()

    def undo_last_action(self) -> None:
        ok, msg = self.undo_manager.undo()
        self._sync_undo_props()
        accessibility.announce_for_accessibility(msg)
        self.toast(msg)

    # ---------- 字段通俗说明与离线本地语音朗读 ----------
    def open_field_help(self, field_key: str) -> None:
        """弹出专业字段的通俗解释、填写示例与易错提醒；支持纯离线本地语音朗读。"""
        title, body = accessibility.format_field_help(field_key)
        from kivy.uix.scrollview import ScrollView
        from .ui_base import GhostButton, PrimaryButton

        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=self.gap_md)
        sv = ScrollView(do_scroll_x=False, bar_width=dp(4))
        body_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(6))
        body_box.bind(minimum_height=body_box.setter("height"))
        for line in body.split("\n"):
            lbl = Label(
                text=line if line.strip() else " ",
                font_name=self.font_name,
                font_size=self.fs_body,
                color=self.c_text,
                size_hint_y=None,
                halign="left",
                valign="top",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(10), dp(80)), None)))
            lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(18), ts[1] + dp(4))))
            body_box.add_widget(lbl)
        sv.add_widget(body_box)
        box.add_widget(sv)

        voice_msg = Label(
            text="离线说明：语音朗读仅调用本机离线语音引擎，仅朗读固定字段说明，不联网、不上传任何案件数据。",
            font_name=self.font_name,
            font_size=self.fs_hint,
            color=self.c_muted,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        voice_msg.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(8), dp(80)), None)))
        voice_msg.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(18), ts[1] + dp(4))))
        box.add_widget(voice_msg)

        btns = BoxLayout(size_hint_y=None, height=self.btn_sm_h, spacing=self.gap_sm)
        speak_btn = PrimaryButton(text="本地朗读说明", height=self.btn_sm_h)
        close_btn = GhostButton(text="我知道了", height=self.btn_sm_h)
        btns.add_widget(speak_btn)
        btns.add_widget(close_btn)
        box.add_widget(btns)

        popup = AppPopup(title=title, content=box, size_hint=(0.95, 0.78))

        def _do_speak(*_args) -> None:
            if self.voice_speaker.speak_field_help(field_key, force=True):
                voice_msg.text = "正在使用本机离线语音朗读字段说明…"
            else:
                voice_msg.text = (
                    self.voice_speaker.unavailable_reason
                    or accessibility.LocalVoiceSpeaker.OFFLINE_UNAVAILABLE_MSG
                )

        def _on_dismiss(*_args) -> bool:
            self.voice_speaker.stop()
            return self._schedule_redraw()

        speak_btn.bind(on_release=_do_speak)
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=_on_dismiss)
        popup.open()
        if self.voice_help_enabled:
            _do_speak()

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
    def require_login(self) -> bool:
        if self.controller is not None:
            return True
        if self.sm is not None:
            self.sm.current = "login"
        self.toast("请先输入口令解锁")
        return False

    def on_unlock(self, pw: str, pw2: str) -> None:
        if self.sm is None:
            return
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
        self.system_font_scale = accessibility.read_android_font_scale()
        cfg = self.controller.settings()
        self.apply_accessibility_settings(
            elder_mode=cfg.get("ui_elder_mode") == "1",
            font_tier=cfg.get("ui_font_tier") or theme.DEFAULT_FONT_TIER,
            high_contrast=cfg.get("ui_high_contrast") == "1",
            voice_help=cfg.get("ui_voice_help") == "1",
            persist=False,
        )
        self.apply_theme(cfg.get("ui_accent", ""), persist=False)
        self.sync_settings_ui()
        self.refresh_home()
        self.sm.current = "home"
        if not is_new and self.controller.repo.get_setting("onboard_seen") == "1":
            self.toast("已解锁")
            return
        self.toast("解锁成功，先花 3 分钟看看怎么用")
        self.open_guide(first_run=True)

    def lock(self) -> None:
        """锁定并回到登录页：手机借出或离席时避免数据被看到。"""
        self._compute_seq += 1
        self._busy_ops.clear()
        self.flush_pending_drafts()
        self._dismiss_open_popups()
        self.voice_speaker.stop()
        self.undo_manager.clear()
        self._sync_undo_props()
        if self.session is not None:
            try:
                self.session.store.close()
            except Exception:
                pass
        self.session = None
        self.controller = None
        self.current_case = None
        self.claim_index = None
        self._fund_cache = None
        self._last_export_paths = {}
        self._last_export_uris = {}
        self._last_export_snapshot = None
        self._last_publish_errors = {}
        if self.sm is None:
            return
        self.sm.current = "login"
        self.sm.get_screen("login").ids.msg.text = "已锁定，重新输入口令解锁。"
        self.sm.get_screen("login").ids.pw.text = ""
        self.sm.get_screen("login").ids.pw2.text = ""

    # ---------- 新手引导 ----------
    def open_guide(self, first_run: bool = False) -> None:
        self._dismiss_open_popups()
        pages = guide_content.guide_pages()
        state = {"i": 0}
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=self.gap_md)
        title = Label(
            text="",
            font_name=self.font_name,
            font_size=self.fs_title,
            bold=True,
            color=self.a_main,
            size_hint_y=None,
            height=dp(30),
            halign="left",
            valign="middle",
        )
        title.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(4), dp(80)), None)))
        title.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(30), ts[1] + dp(6))))
        from kivy.uix.scrollview import ScrollView

        sv = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
        body_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=self.gap_sm, padding=[dp(2), dp(4), dp(6), dp(8)])
        body_box.bind(minimum_height=body_box.setter("height"))
        sv.add_widget(body_box)
        indicator = Label(
            text="",
            font_name=self.font_name,
            font_size=self.fs_hint,
            color=self.c_muted,
            size_hint_y=None,
            height=max(dp(24), self.fs_hint + dp(10)),
            halign="center",
            valign="middle",
        )
        indicator.bind(size=lambda w, v: setattr(w, "text_size", v))
        from .ui_base import GhostButton, PrimaryButton

        prev_btn = GhostButton(text="上一步", height=self.btn_sm_h)
        close_btn = GhostButton(text="关闭", height=self.btn_sm_h)
        next_btn = PrimaryButton(text="下一步", height=self.btn_h)
        box.add_widget(title)
        box.add_widget(sv)
        box.add_widget(indicator)
        nav = BoxLayout(size_hint_y=None, height=self.btn_sm_h, spacing=self.gap_sm)
        nav.add_widget(prev_btn)
        nav.add_widget(close_btn)
        box.add_widget(nav)
        box.add_widget(next_btn)
        popup = AppPopup(
            title="新手引导 · 3 分钟上手",
            content=box,
            size_hint=(0.95, 0.92),
        )

        def _sync_widths(*_args) -> None:
            avail = max(sv.width - dp(12), dp(120))
            title.text_size = (max(box.width - dp(24), dp(120)), None)
            for child in body_box.children:
                if isinstance(child, Label):
                    child.text_size = (avail, None)
                    child.texture_update()
                    child.height = max(dp(18), child.texture_size[1] + dp(6))

        def render() -> None:
            i = state["i"]
            page_title, page_body = pages[i]
            title.text = page_title
            body_box.clear_widgets()
            # 按段落拆分渲染：避免第 5 页长速查表在安卓高 DPI 下单张纹理超过 GL_MAX_TEXTURE_SIZE(4096px) 变黑/不显示
            paragraphs = [p for p in page_body.split("\n") if p.strip()]
            avail = max(sv.width - dp(12), dp(180))
            for para in paragraphs:
                lbl = Label(
                    text=para,
                    font_name=self.font_name,
                    font_size=self.fs_body,
                    color=self.c_text,
                    size_hint_y=None,
                    halign="left",
                    valign="top",
                    text_size=(avail, None),
                )
                lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(4), dp(100)), None)))
                lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(18), ts[1] + dp(6))))
                lbl.texture_update()
                lbl.height = max(dp(18), lbl.texture_size[1] + dp(6))
                body_box.add_widget(lbl)
            sv.scroll_y = 1.0
            indicator.text = f"第 {i + 1} / {len(pages)} 页"
            prev_btn.disabled = i == 0
            prev_btn.opacity = 0.45 if i == 0 else 1.0
            next_btn.text = (
                "填入示例数据，带我走一遍" if i == len(pages) - 1 and self.controller else "我知道了"
                if i == len(pages) - 1
                else "下一步"
            )
            Clock.schedule_once(_sync_widths, 0)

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

        def _on_dismiss(*_args) -> None:
            self._mark_onboard_seen()
            Clock.schedule_once(self._request_redraw, 0)

        sv.bind(width=_sync_widths)
        prev_btn.bind(on_release=lambda *_: go(-1))
        next_btn.bind(on_release=on_next)
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_open=lambda *_: Clock.schedule_once(_sync_widths, 0))
        popup.bind(on_dismiss=_on_dismiss)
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
        self.controller.refresh()
        self.refresh_home()
        self.toast("已填入示例案件，可点「快速计算」或「新建核算」试一遍")

    # ---------- 日期选择器 ----------
    def open_date_picker(self, target=None, *, initial_text: str = "", on_pick=None):
        """日历选择器：支持直选年份、直选月份、日历点选及今天/昨天/本月首日/本月末日快捷选择。"""
        from kivy.uix.scrollview import ScrollView
        from .ui_base import ChoicePill, GhostButton
        from .ui_util import date_picker_shortcuts

        raw_val = initial_text or (getattr(target, "text", "") if target is not None else "")
        try:
            current = parse_date(raw_val) or date.today()
        except ValueError:
            current = date.today()
        today = date.today()
        state = {"year": current.year, "month": current.month, "view": "days"}
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_sm)

        nav_h = max(dp(42), self.btn_sm_h)
        step_w = dp(52) if self.elder_mode else dp(44)

        # 1) 顶部直选年份 + 直选月份栏（不再依赖逐月翻页）
        ym_row = BoxLayout(size_hint_y=None, height=nav_h, spacing=dp(4))
        prev_y = GhostButton(text="«", height=nav_h, size_hint_x=None, width=step_w)
        year_btn = ChoicePill(text=f"{state['year']}年 ▾", active=False, height=nav_h)
        next_y = GhostButton(text="»", height=nav_h, size_hint_x=None, width=step_w)
        prev_m = GhostButton(text="‹", height=nav_h, size_hint_x=None, width=step_w)
        month_btn = ChoicePill(text=f"{state['month']}月 ▾", active=False, height=nav_h)
        next_m = GhostButton(text="›", height=nav_h, size_hint_x=None, width=step_w)
        for w in (prev_y, year_btn, next_y, prev_m, month_btn, next_m):
            ym_row.add_widget(w)
        box.add_widget(ym_row)

        # 2) 快捷日期行：今天 / 昨天 / 本月首日 / 本月末日
        quick_h = max(dp(38), self.pill_h)
        quick_row = BoxLayout(size_hint_y=None, height=quick_h, spacing=dp(4))
        shortcuts = date_picker_shortcuts(today)
        quick_buttons: dict[str, GhostButton] = {}
        for label_txt, shortcut_date in shortcuts.items():
            qbtn = GhostButton(text=label_txt, height=quick_h)
            qbtn.bind(on_release=lambda _b, d=shortcut_date: choose(d))
            quick_row.add_widget(qbtn)
            quick_buttons[label_txt] = qbtn
        box.add_widget(quick_row)

        # 3) 星期标题（仅日历视图显示）
        week_h = max(dp(26), self.fs_hint + dp(10))
        week = GridLayout(cols=7, size_hint_y=None, height=week_h)
        for name in ("一", "二", "三", "四", "五", "六", "日"):
            week.add_widget(
                Label(text=name, font_name=self.font_name, font_size=self.fs_hint, bold=True, color=self.c_muted)
            )
        box.add_widget(week)

        # 4) 主体滚动区：支持在「日历网格 / 直选年份面板 / 直选月份面板」间即时切换
        grid_host = GridLayout(cols=7, spacing=dp(4), size_hint_y=None)
        grid_host.bind(minimum_height=grid_host.setter("height"))
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(4))
        scroll.add_widget(grid_host)
        box.add_widget(scroll)

        foot = BoxLayout(size_hint_y=None, height=self.btn_sm_h, spacing=self.gap_sm)
        clear_btn = GhostButton(text="清空", height=self.btn_sm_h)
        close_btn = GhostButton(text="取消", height=self.btn_sm_h)
        if target is not None:
            foot.add_widget(clear_btn)
        foot.add_widget(close_btn)
        box.add_widget(foot)

        popup = AppPopup(title="选择日期（可直选年份、月份或点日历）", content=box, size_hint=(0.96, 0.90))
        day_h = max(dp(42), self.btn_sm_h)

        def _sync_nav() -> None:
            year_btn.text = f"{state['year']}年 ▴" if state["view"] == "years" else f"{state['year']}年 ▾"
            year_btn.active = state["view"] == "years"
            month_btn.text = f"{state['month']}月 ▴" if state["view"] == "months" else f"{state['month']}月 ▾"
            month_btn.active = state["view"] == "months"
            week.height = week_h if state["view"] == "days" else 0
            week.opacity = 1.0 if state["view"] == "days" else 0.0

        def render() -> None:
            _sync_nav()
            grid_host.clear_widgets()
            view = state["view"]
            if view == "years":
                grid_host.cols = 4
                min_year = min(1990, state["year"] - 10)
                max_year = max(today.year + 10, state["year"] + 10)
                for yr in range(max_year, min_year - 1, -1):
                    pill = ChoicePill(text=f"{yr}年", active=(yr == state["year"]), height=day_h)
                    pill.bind(on_release=lambda _b, y=yr: _pick_year(y))
                    grid_host.add_widget(pill)
                scroll.scroll_y = 1.0
                return
            if view == "months":
                grid_host.cols = 3
                for mo in range(1, 13):
                    pill = ChoicePill(text=f"{mo}月", active=(mo == state["month"]), height=max(dp(48), day_h))
                    pill.bind(on_release=lambda _b, m=mo: _pick_month(m))
                    grid_host.add_widget(pill)
                scroll.scroll_y = 1.0
                return

            grid_host.cols = 7
            for week_days in calendar.Calendar(firstweekday=0).monthdayscalendar(
                state["year"], state["month"]
            ):
                for day in week_days:
                    if day == 0:
                        grid_host.add_widget(Label(text="", size_hint_y=None, height=day_h))
                        continue
                    picked = date(state["year"], state["month"], day)
                    btn = Button(
                        text=str(day),
                        font_name=self.font_name,
                        font_size=self.fs_body,
                        background_normal="",
                        background_down="",
                        background_color=self.a_tint if picked == current else (0, 0, 0, 0),
                        color=self.a_main if picked in (current, today) else self.c_text,
                        bold=picked in (current, today),
                        size_hint_y=None,
                        height=day_h,
                    )
                    btn.bind(on_release=lambda _b, d=picked: choose(d))
                    grid_host.add_widget(btn)
            scroll.scroll_y = 1.0

        def _pick_year(yr: int) -> None:
            state["year"] = yr
            state["view"] = "days"
            render()

        def _pick_month(mo: int) -> None:
            state["month"] = mo
            state["view"] = "days"
            render()

        def _toggle_view(mode: str) -> None:
            state["view"] = "days" if state["view"] == mode else mode
            render()

        def choose(value: date) -> None:
            if on_pick is not None:
                on_pick(value)
            elif target is not None:
                target.text = value.isoformat()
            popup.dismiss()

        def clear_date(*_args) -> None:
            if target is None:
                popup.dismiss()
                return
            old_val = (target.text or "").strip()
            popup.dismiss()
            if not old_val:
                return

            def _do_clear() -> None:
                target.text = ""
                self.record_undo(
                    f"清空日期（{old_val}）",
                    lambda prev=old_val, t=target: setattr(t, "text", prev),
                )
                self.toast("已清空日期（可点「撤销」恢复）")

            self.confirm("清空日期", f"确定清空已填写的日期「{old_val}」吗？", _do_clear)

        def shift(delta_months: int) -> None:
            month = state["month"] + delta_months
            year = state["year"] + (month - 1) // 12
            month = (month - 1) % 12 + 1
            state["year"], state["month"] = year, month
            state["view"] = "days"
            render()

        prev_y.bind(on_release=lambda *_: shift(-12))
        next_y.bind(on_release=lambda *_: shift(12))
        prev_m.bind(on_release=lambda *_: shift(-1))
        next_m.bind(on_release=lambda *_: shift(1))
        year_btn.bind(on_release=lambda *_: _toggle_view("years"))
        month_btn.bind(on_release=lambda *_: _toggle_view("months"))
        clear_btn.bind(on_release=clear_date)
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=self._schedule_redraw)
        # 挂载引用便于自动化回归验证年份/月份直选与快捷按钮
        popup._date_picker_state = state
        popup._date_picker_api = {
            "select_year": _pick_year,
            "select_month": _pick_month,
            "choose": choose,
            "shortcuts": quick_buttons,
            "toggle_years": lambda: _toggle_view("years"),
            "toggle_months": lambda: _toggle_view("months"),
        }
        render()
        popup.open()
        return popup


    # ---------- 通用反馈 ----------
    def _text_popup(self, title: str, text: str) -> None:
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=self.gap_md)
        from kivy.uix.scrollview import ScrollView

        sv = ScrollView(do_scroll_x=False, bar_width=dp(4))
        body_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(4))
        body_box.bind(minimum_height=body_box.setter("height"))
        for line in (text or "").split("\n"):
            lbl = Label(
                text=line if line.strip() else " ",
                font_name=self.font_name,
                font_size=self.fs_body,
                color=self.c_text,
                size_hint_y=None,
                halign="left",
                valign="top",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(10), dp(80)), None)))
            lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(18), ts[1] + dp(4))))
            body_box.add_widget(lbl)
        sv.add_widget(body_box)
        box.add_widget(sv)
        from .ui_base import GhostButton

        close = GhostButton(text="关闭", height=self.btn_sm_h)
        box.add_widget(close)
        popup = AppPopup(title=title, content=box, size_hint=(0.95, 0.9))
        close.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=self._schedule_redraw)
        popup.open()

    def confirm(
        self,
        title: str,
        text: str,
        on_yes,
        *,
        confirm_text: str = "确定",
        cancel_text: str = "取消",
        primary: bool = False,
    ):
        """重要操作二次确认（删除、清空、覆盖恢复、计算前金额汇总确认等），大字体下可滚动不截断。"""
        from kivy.uix.scrollview import ScrollView
        from .ui_base import DangerButton, GhostButton, PrimaryButton

        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=self.gap_md)
        sv = ScrollView(do_scroll_x=False, bar_width=dp(4))
        body_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(4))
        body_box.bind(minimum_height=body_box.setter("height"))
        for line in (text or "").split("\n"):
            lbl = Label(
                text=line if line.strip() else " ",
                font_name=self.font_name,
                font_size=self.fs_body,
                color=self.c_text,
                size_hint_y=None,
                halign="left",
                valign="top",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(10), dp(80)), None)))
            lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(18), ts[1] + dp(4))))
            body_box.add_widget(lbl)
        sv.add_widget(body_box)
        box.add_widget(sv)
        btn_h = max(self.btn_sm_h, dp(46))
        btns = BoxLayout(size_hint_y=None, height=btn_h, spacing=self.gap_sm)
        yes = PrimaryButton(text=confirm_text, height=btn_h) if primary else DangerButton(text=confirm_text, height=btn_h)
        no = GhostButton(text=cancel_text, height=btn_h)
        btns.add_widget(no)
        btns.add_widget(yes)
        box.add_widget(btns)
        popup_h = 0.72 if (self.elder_mode or self.font_tier == "xlarge" or primary) else 0.56
        popup = AppPopup(title=title, content=box, size_hint=(0.94, popup_h))

        fired = {"done": False}

        def _yes(*_args) -> None:
            if fired["done"]:
                return
            fired["done"] = True
            yes.disabled = True
            popup.dismiss()
            on_yes()

        yes.bind(on_release=_yes)
        no.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=self._schedule_redraw)
        popup.open()
        return popup

    def toast(self, text: str) -> None:
        """在页面底部显示一行状态文字，几秒后自动消失。"""
        if not text or self.sm is None:
            return
        screen = self.sm.current_screen
        if screen is None:
            return
        if "status" in screen.ids:
            screen.ids["status"].text = text
            Clock.unschedule(self._clear_status)
            Clock.schedule_once(self._clear_status, 3.5)

    def _clear_status(self, *_args) -> None:
        if self.sm is None:
            return
        for screen in self.sm.screens:
            if "status" in screen.ids:
                screen.ids["status"].text = ""


def load_kv() -> None:
    """加载 KV 模板（幂等：避免重复加载导致同一页面叠加多套控件树）。"""
    global _KV_LOADED
    if not _KV_LOADED:
        Builder.load_string(KV)
        _KV_LOADED = True


def main() -> None:
    ExecFundApp().run()


if __name__ == "__main__":
    main()
