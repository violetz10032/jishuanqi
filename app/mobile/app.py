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
from kivy.properties import ListProperty, StringProperty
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
        self._editing_new = False
        self._last_export_paths: dict[str, Path] = {}
        self._last_export_uris: dict[str, object] = {}
        self._external_backup: Path | None = None
        self._history_keyword = ""
        self._fund_cache: dict | None = None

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

    def _on_screen_change(self, sm, _current_name: str) -> None:
        try:
            for scr in sm.screens:
                if scr is not sm.current_screen:
                    self._unfocus_inputs(scr)
            if sm.current_screen is not None:
                self._reset_scrollviews(sm.current_screen)
        except Exception:
            pass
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
            "task_cases": self.goto_task_new,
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
        # 切到后台不丢数据：输入已实时保存，返回时继续编辑
        return True

    def on_resume(self):
        if self.sm is not None and self.sm.current == "home":
            self.refresh_home()
        Clock.schedule_once(self._request_redraw, 0.05)
        return True

    def on_stop(self):
        self._dismiss_open_popups()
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
        self.apply_theme(self.controller.repo.get_setting("ui_accent", ""), persist=False)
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
        self._dismiss_open_popups()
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
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(8))
        title = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(16),
            bold=True,
            color=self.a_main,
            size_hint_y=None,
            height=dp(28),
            halign="left",
            valign="middle",
        )
        title.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(4), dp(80)), None)))
        title.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(28), ts[1] + dp(4))))
        from kivy.uix.scrollview import ScrollView

        sv = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
        body_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(6), padding=[dp(2), dp(4), dp(6), dp(8)])
        body_box.bind(minimum_height=body_box.setter("height"))
        sv.add_widget(body_box)
        indicator = Label(
            text="",
            font_name=self.font_name,
            font_size=dp(11.5),
            color=self.c_muted,
            size_hint_y=None,
            height=dp(22),
            halign="center",
            valign="middle",
        )
        indicator.bind(size=lambda w, v: setattr(w, "text_size", v))
        from .ui_base import GhostButton, PrimaryButton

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
        popup = AppPopup(
            title="新手引导 · 3 分钟上手",
            content=box,
            size_hint=(0.95, 0.9),
        )

        def _sync_widths(*_args) -> None:
            avail = max(sv.width - dp(12), dp(120))
            title.text_size = (max(box.width - dp(24), dp(120)), None)
            for child in body_box.children:
                if isinstance(child, Label):
                    child.text_size = (avail, None)
                    child.texture_update()
                    child.height = max(dp(18), child.texture_size[1] + dp(4))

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
                    font_size=dp(13),
                    color=self.c_text,
                    size_hint_y=None,
                    halign="left",
                    valign="top",
                    text_size=(avail, None),
                )
                lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(4), dp(100)), None)))
                lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(18), ts[1] + dp(4))))
                lbl.texture_update()
                lbl.height = max(dp(18), lbl.texture_size[1] + dp(4))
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
    def open_date_picker(self, target) -> None:
        """简洁日历选择器：按月翻页，点日期回填输入框。"""
        try:
            current = parse_date(target.text) or date.today()
        except ValueError:
            current = date.today()
        state = {"year": current.year, "month": current.month}
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(6))
        head = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(6))
        from .ui_base import GhostButton

        prev_btn = GhostButton(text="‹ 上月", height=dp(40), size_hint_x=None, width=dp(84))
        next_btn = GhostButton(text="下月 ›", height=dp(40), size_hint_x=None, width=dp(84))
        title = Label(text="", font_name=self.font_name, font_size=dp(14), bold=True, color=self.c_text)
        head.add_widget(prev_btn)
        head.add_widget(title)
        head.add_widget(next_btn)
        week = GridLayout(cols=7, size_hint_y=None, height=dp(26))
        for name in ("一", "二", "三", "四", "五", "六", "日"):
            week.add_widget(
                Label(text=name, font_name=self.font_name, font_size=dp(11), color=self.c_muted)
            )
        days = GridLayout(cols=7, spacing=dp(4), size_hint_y=None)
        days.bind(minimum_height=days.setter("height"))
        from kivy.uix.scrollview import ScrollView

        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(days)
        box.add_widget(head)
        box.add_widget(week)
        box.add_widget(scroll)
        foot = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(6))
        today_btn = GhostButton(text="今天", height=dp(44))
        close_btn = GhostButton(text="取消", height=dp(44))
        foot.add_widget(today_btn)
        foot.add_widget(close_btn)
        box.add_widget(foot)
        popup = AppPopup(title="选择日期", content=box, size_hint=(0.95, 0.8))

        def render() -> None:
            title.text = f"{state['year']} 年 {state['month']} 月"
            days.clear_widgets()
            for week_days in calendar.Calendar(firstweekday=0).monthdayscalendar(
                state["year"], state["month"]
            ):
                for day in week_days:
                    if day == 0:
                        days.add_widget(Label(text="", size_hint_y=None, height=dp(40)))
                        continue
                    btn = Button(
                        text=str(day),
                        font_name=self.font_name,
                        font_size=dp(13),
                        background_normal="",
                        background_down="",
                        background_color=(0, 0, 0, 0),
                        color=self.c_text,
                        size_hint_y=None,
                        height=dp(40),
                    )
                    picked = date(state["year"], state["month"], day)
                    if picked == current:
                        btn.color = self.a_main
                        btn.bold = True
                    btn.bind(on_release=lambda _b, d=picked: choose(d))
                    days.add_widget(btn)

        def choose(value: date) -> None:
            target.text = value.isoformat()
            popup.dismiss()

        def shift(delta: int) -> None:
            month = state["month"] + delta
            year = state["year"] + (month - 1) // 12
            month = (month - 1) % 12 + 1
            state["year"], state["month"] = year, month
            render()

        prev_btn.bind(on_release=lambda *_: shift(-1))
        next_btn.bind(on_release=lambda *_: shift(1))
        today_btn.bind(on_release=lambda *_: choose(date.today()))
        close_btn.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=self._schedule_redraw)
        render()
        popup.open()

    # ---------- 通用反馈 ----------
    def _text_popup(self, title: str, text: str) -> None:
        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(8))
        from kivy.uix.scrollview import ScrollView

        sv = ScrollView(do_scroll_x=False, bar_width=dp(4))
        body_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(4))
        body_box.bind(minimum_height=body_box.setter("height"))
        for line in (text or "").split("\n"):
            lbl = Label(
                text=line if line.strip() else " ",
                font_name=self.font_name,
                font_size=dp(12.5),
                color=self.c_text,
                size_hint_y=None,
                halign="left",
                valign="top",
            )
            lbl.bind(width=lambda w, v: setattr(w, "text_size", (max(v - dp(10), dp(80)), None)))
            lbl.bind(texture_size=lambda w, ts: setattr(w, "height", max(dp(16), ts[1] + dp(2))))
            body_box.add_widget(lbl)
        sv.add_widget(body_box)
        box.add_widget(sv)
        from .ui_base import GhostButton

        close = GhostButton(text="关闭", height=dp(44))
        box.add_widget(close)
        popup = AppPopup(title=title, content=box, size_hint=(0.95, 0.9))
        close.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=self._schedule_redraw)
        popup.open()

    def confirm(self, title: str, text: str, on_yes) -> None:
        """重要操作二次确认（删除、覆盖恢复等）。"""
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(8))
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
        box.add_widget(lbl)
        btns = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        from .ui_base import DangerButton, GhostButton

        yes = DangerButton(text="确定", height=dp(46))
        no = GhostButton(text="取消", height=dp(46))
        btns.add_widget(no)
        btns.add_widget(yes)
        box.add_widget(btns)
        popup = AppPopup(title=title, content=box, size_hint=(0.92, 0.45))

        def _yes(*_args) -> None:
            popup.dismiss()
            on_yes()

        yes.bind(on_release=_yes)
        no.bind(on_release=lambda *_: popup.dismiss())
        popup.bind(on_dismiss=self._schedule_redraw)
        popup.open()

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
            Clock.schedule_once(self._clear_status, 3.0)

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
