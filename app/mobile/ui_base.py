"""手机端界面基础样式与通用组件。

把 KV 拆成多个模块，避免单文件过大难以维护：
ui_base（样式组件）+ ui_home（首页/历史/备份/设置）+ ui_quick（快速计算）+
ui_task（六步流程）+ ui_edit（案件与债权录入）。
所有页面共用这里的配色（app.c_* / app.a_*）与圆角组件，保证视觉一致。

Android GLES 2.0 渲染兼容要点：
1. 所有 RoundedRectangle / Line(rounded_rectangle=...) 均对宽高和圆角半径做安全下界/上界夹紧，
   避免零尺寸/负尺寸或 radius > min(w, h)/2 在部分安卓 GPU 驱动下产生黑块或几何异常；
2. FormInput / FormTextArea 使用 `<-FormInput>:` 覆写 TextInput 模板，确保圆角底板和边框
   在光标与文字前景色之前绘制，避免覆盖 TextInput 的文字颜色指令；
3. AppPopup 统一浅色卡片底板与深色文字，解决 Kivy 默认深黑 Popup 底图与深色正文重叠不可见问题；
4. CollapsibleBox 折叠时移出子节点（保留强引用维持 ids 可用），避免零高度容器内的子控件
   绘制越界、拦截点击或嵌套 Stencil 引发残影。
"""

from __future__ import annotations

from kivy.metrics import dp
from kivy.properties import BooleanProperty, ListProperty, NumericProperty, ObjectProperty, StringProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.screenmanager import Screen
from kivy.uix.spinner import Spinner, SpinnerOption
from kivy.uix.textinput import TextInput

from . import accessibility, theme

_PALETTE = theme.palette(theme.DEFAULT_ACCENT)

KV_STYLES = """
#:import dp kivy.metrics.dp
#:import NoTransition kivy.uix.screenmanager.NoTransition

# ==================== 通用样式组件 ====================

<ScreenRoot>:
    orientation: "vertical"
    size_hint: 1, 1
    padding: dp(12), dp(10)
    spacing: app.gap_md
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
    padding: app.card_pad, max(dp(10), app.card_pad * 0.85)
    spacing: app.gap_md
    canvas.before:
        Color:
            rgba: app.c_card
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(14), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]
    canvas.after:
        Color:
            rgba: app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(dp(14), max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: app.border_w

<BrandCard>:
    orientation: "vertical"
    size_hint_y: None
    height: max(dp(118), self.minimum_height)
    padding: max(dp(16), app.card_pad + dp(2)), max(dp(14), app.card_pad)
    spacing: app.gap_sm
    canvas.before:
        Color:
            rgba: app.a_main
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(18), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]
        Color:
            rgba: 1, 1, 1, 0.16
        Line:
            rounded_rectangle: (self.x + dp(8), self.y + dp(8), max(self.width - dp(16), 1), max(self.height - dp(16), 1), min(dp(12), max(self.width - dp(16), 2) / 2.0, max(self.height - dp(16), 2) / 2.0))
            width: 1

<HeaderBar>:
    size_hint_y: None
    height: max(dp(56), app.btn_sm_h + dp(12))
    padding: dp(8), dp(8)
    spacing: app.gap_sm
    canvas.before:
        Color:
            rgba: app.a_main
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(16), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]

<HeaderLabel>:
    font_name: app.font_name
    font_size: app.fs_title
    bold: True
    color: 1, 1, 1, 1
    halign: "center"
    valign: "middle"
    shorten: True
    shorten_from: "right"
    text_size: self.size

<HintBar>:
    orientation: "vertical"
    size_hint_y: None
    height: max(dp(40), hint_lbl.texture_size[1] + dp(16))
    padding: dp(12), dp(8)
    canvas.before:
        Color:
            rgba: app.a_tint
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(12), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]
    Label:
        id: hint_lbl
        text: root.text
        font_name: app.font_name
        font_size: app.fs_hint
        color: app.a_main
        bold: True
        size_hint_y: None
        height: self.texture_size[1] + dp(2)
        halign: "left"
        valign: "middle"
        text_size: self.width, None

<FieldLabel>:
    font_name: app.font_name
    font_size: app.fs_label
    color: app.c_text
    bold: True
    size_hint_y: None
    height: max(dp(22), self.texture_size[1] + dp(4))
    halign: "left"
    valign: "middle"
    text_size: self.width, None

<FieldHint>:
    font_name: app.font_name
    font_size: app.fs_hint
    color: app.c_muted
    size_hint_y: None
    height: self.texture_size[1] + dp(4)
    halign: "left"
    valign: "top"
    text_size: self.width, None

<FieldError>:
    font_name: app.font_name
    font_size: app.fs_hint
    bold: True
    color: app.c_danger
    size_hint_y: None
    height: (self.texture_size[1] + dp(6)) if self.text else 0
    opacity: 1 if self.text else 0
    halign: "left"
    valign: "top"
    text_size: self.width, None

<Field>:
    orientation: "vertical"
    size_hint_y: None
    height: self.minimum_height
    spacing: max(dp(3), app.gap_sm * 0.5)

<-FormInput>:
    font_name: app.font_name
    font_size: app.fs_input
    multiline: False
    size_hint_y: None
    height: app.input_h
    write_tab: False
    background_normal: ""
    background_active: ""
    background_disabled_normal: ""
    background_color: 0, 0, 0, 0
    foreground_color: app.c_text
    disabled_foreground_color: app.c_muted
    hint_text_color: app.c_disabled
    cursor_color: app.a_main
    selection_color: app.a_tint
    padding: dp(12), max(dp(8), (self.height - self.font_size * 1.35) / 2.0), dp(12), max(dp(8), (self.height - self.font_size * 1.35) / 2.0)
    canvas.before:
        Color:
            rgba: app.c_soft if not self.disabled else app.c_bg
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(11), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]
        Color:
            rgba: app.a_main if self.focus else app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(dp(11), max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: max(1.2, app.border_w)
        Color:
            rgba:
                (self.cursor_color
                if self.focus and not self._cursor_blink
                and int(self.x + self.padding[0]) <= self._cursor_visual_pos[0] <= int(self.x + self.width - self.padding[2])
                else (0, 0, 0, 0))
        Rectangle:
            pos: self._cursor_visual_pos
            size: root.cursor_width, -self._cursor_visual_height
        Color:
            rgba: self.disabled_foreground_color if self.disabled else (self.hint_text_color if not self.text else self.foreground_color)

<MoneyInput>:
    input_type: "number"

<IntInput>:
    input_type: "number"

<-FormTextArea>:
    font_name: app.font_name
    font_size: app.fs_body
    multiline: True
    background_normal: ""
    background_active: ""
    background_disabled_normal: ""
    background_color: 0, 0, 0, 0
    foreground_color: app.c_text
    disabled_foreground_color: app.c_muted
    hint_text_color: app.c_disabled
    cursor_color: app.a_main
    selection_color: app.a_tint
    padding: dp(10), dp(8)
    canvas.before:
        Color:
            rgba: app.c_soft if not self.disabled else app.c_bg
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(11), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]
        Color:
            rgba: app.a_main if self.focus else app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(dp(11), max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: max(1.2, app.border_w)
        Color:
            rgba:
                (self.cursor_color
                if self.focus and not self._cursor_blink
                and int(self.x + self.padding[0]) <= self._cursor_visual_pos[0] <= int(self.x + self.width - self.padding[2])
                else (0, 0, 0, 0))
        Rectangle:
            pos: self._cursor_visual_pos
            size: root.cursor_width, -self._cursor_visual_height
        Color:
            rgba: self.disabled_foreground_color if self.disabled else (self.hint_text_color if not self.text else self.foreground_color)

<LightSpinnerOption>:
    font_name: app.font_name
    font_size: app.fs_body
    size_hint_y: None
    height: max(app.btn_sm_h, self.texture_size[1] + dp(18))
    halign: "left"
    valign: "middle"
    text_size: max(self.width - dp(24), dp(40)), None
    background_normal: ""
    background_down: ""
    background_color: 0, 0, 0, 0
    color: app.c_text
    canvas.before:
        Color:
            rgba: app.a_tint if self.state == "down" else app.c_card
        Rectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
        Color:
            rgba: app.c_border
        Line:
            points: [self.x, self.y, self.right, self.y]
            width: app.border_w

<FormSpinner>:
    font_name: app.font_name
    font_size: app.fs_body
    size_hint_y: None
    height: app.input_h
    halign: "center"
    valign: "middle"
    text_size: max(self.width - dp(20), dp(40)), self.height
    shorten: True
    shorten_from: "right"
    background_normal: ""
    background_down: ""
    background_disabled_normal: ""
    background_color: 0, 0, 0, 0
    color: app.c_text
    canvas.before:
        Color:
            rgba: app.c_soft
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(11), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]
        Color:
            rgba: app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(dp(11), max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: max(1.2, app.border_w)

<AppPopup>:
    background: ""
    background_color: app.c_card
    overlay_color: 0.08, 0.10, 0.16, 0.55
    title_color: app.c_text
    title_font: app.font_name
    title_size: app.fs_title
    separator_color: app.a_main
    separator_height: dp(2)
    canvas.after:
        Color:
            rgba: app.c_border
        Line:
            rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1))
            width: max(1.2, app.border_w)

<RoundedButton>:
    background_normal: ""
    background_down: ""
    background_disabled_normal: ""
    background_color: 0, 0, 0, 0
    font_name: app.font_name
    font_size: app.fs_btn
    bold: True
    halign: "center"
    valign: "middle"
    text_size: max(self.width - dp(12), dp(24)), None
    size_hint_y: None
    height: max(app.btn_h, self.texture_size[1] + dp(14))
    canvas.before:
        Color:
            rgba: self.down_color if self.state == "down" else self.fill_color
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(self.radius_px, max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]

<PrimaryButton>:
    fill_color: app.a_main
    down_color: app.a_soft
    text_color: app.a_on
    color: self.text_color
    disabled_color: 1, 1, 1, 0.72

<GhostButton>:
    fill_color: app.c_soft
    down_color: app.a_tint
    text_color: app.c_text
    color: self.text_color
    disabled_color: app.c_muted
    font_size: app.fs_btn_sm
    height: max(app.btn_sm_h, self.texture_size[1] + dp(14))
    canvas.after:
        Color:
            rgba: app.c_border if app.high_contrast else [0, 0, 0, 0]
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(self.radius_px, max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: app.border_w

<HelpBtn>:
    fill_color: app.a_tint
    down_color: app.a_soft
    text_color: app.a_main
    color: self.text_color
    font_size: app.fs_hint
    size_hint_x: None
    width: dp(68) if app.elder_mode else dp(52)
    height: max(dp(40) if app.elder_mode else dp(28), self.texture_size[1] + dp(8))
    radius_px: dp(9)

<DangerButton>:
    fill_color: app.c_card
    down_color: app.a_tint
    text_color: app.c_danger
    color: self.text_color
    disabled_color: app.c_muted
    font_size: app.fs_btn_sm
    height: max(app.btn_sm_h, self.texture_size[1] + dp(14))
    canvas.after:
        Color:
            rgba: app.c_danger if app.high_contrast else app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(self.radius_px, max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: app.border_w

<NavButton>:
    fill_color: app.a_tint if self.active else [0, 0, 0, 0]
    down_color: app.a_tint
    text_color: app.a_main if self.active else app.c_muted
    color: self.text_color
    disabled_color: app.c_muted
    font_size: app.fs_hint
    height: max(app.btn_sm_h, self.texture_size[1] + dp(12))

<RowButton>:
    fill_color: app.c_soft
    down_color: app.a_tint
    text_color: app.c_text
    color: self.text_color
    disabled_color: app.c_muted
    bold: False
    font_size: app.fs_body
    halign: "left"
    valign: "middle"
    size_hint_y: None
    height: max(app.btn_sm_h, self.texture_size[1] + dp(24))
    text_size: max(self.width - dp(28), dp(40)), None
    canvas.after:
        Color:
            rgba: app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(dp(12), max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: app.border_w

<InfoRow>:
    font_name: app.font_name
    font_size: app.fs_label
    color: app.c_text
    halign: "left"
    valign: "middle"
    size_hint_y: None
    height: max(dp(38), self.texture_size[1] + dp(22))
    text_size: max(self.width - dp(28), dp(40)), None
    canvas.before:
        Color:
            rgba: app.c_soft
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(12), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]

<StatusLabel>:
    font_name: app.font_name
    font_size: app.fs_hint
    color: app.c_muted
    size_hint_y: None
    height: max(dp(22), self.texture_size[1] + dp(4)) if self.text else dp(20)
    opacity: 1 if self.text else 0
    halign: "center"
    valign: "middle"
    text_size: max(self.width - dp(8), dp(40)), None

<MoneyText>:
    font_name: app.font_name
    font_size: app.fs_money
    bold: True
    color: app.a_main
    size_hint_y: None
    height: max(dp(30), self.texture_size[1] + dp(4))
    halign: "left"
    valign: "middle"
    text_size: self.width, None

<SectionHead>:
    font_name: app.font_name
    font_size: app.fs_head
    bold: True
    color: app.c_text
    size_hint_y: None
    height: max(dp(24), self.texture_size[1] + dp(6))
    halign: "left"
    valign: "middle"
    text_size: self.width, None

<TinyHint>:
    font_name: app.font_name
    font_size: app.fs_hint
    color: app.c_muted
    size_hint_y: None
    height: self.texture_size[1] + dp(2)
    halign: "left"
    valign: "top"
    text_size: self.width, None

<StepActionBar>:
    orientation: "horizontal"
    size_hint_y: None
    height: max(dp(56), app.btn_h + dp(6))
    spacing: app.gap_md

<CollapsibleBox>:
    orientation: "vertical"
    size_hint_y: None
    spacing: app.gap_sm

<AlertBanner>:
    orientation: "vertical"
    size_hint_y: None
    height: (alert_lbl.texture_size[1] + dp(18)) if self.text else 0
    opacity: 1 if self.text else 0
    disabled: not bool(self.text)
    padding: (dp(10), dp(8)) if self.text else (0, 0)
    canvas.before:
        Color:
            rgba: ([0.99, 0.93, 0.94, 1] if self.level == "danger" else ([0.99, 0.96, 0.89, 1] if self.level == "warn" else app.a_tint)) if self.text else [0, 0, 0, 0]
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(11), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]
        Color:
            rgba: (app.c_danger if self.level == "danger" else (app.c_warn if self.level == "warn" else app.a_main)) if self.text else [0, 0, 0, 0]
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(dp(11), max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: max(1.0, app.border_w)
    Label:
        id: alert_lbl
        text: root.text
        font_name: app.font_name
        font_size: app.fs_hint
        color: app.c_danger if root.level == "danger" else (app.c_warn if root.level == "warn" else app.a_main)
        halign: "left"
        valign: "middle"
        size_hint_y: None
        height: self.texture_size[1] + dp(4) if root.text else 0
        text_size: max(root.width - dp(20), dp(60)), None

<UndoBar>:
    orientation: "horizontal"
    size_hint_y: None
    height: max(app.btn_sm_h + dp(10), undo_lbl.texture_size[1] + dp(16)) if app.can_undo else 0
    opacity: 1 if app.can_undo else 0
    disabled: not app.can_undo
    padding: (dp(10), dp(5)) if app.can_undo else (0, 0)
    spacing: app.gap_sm if app.can_undo else 0
    canvas.before:
        Color:
            rgba: app.a_tint if app.can_undo else [0, 0, 0, 0]
        RoundedRectangle:
            pos: self.pos
            size: max(self.width, 1), max(self.height, 1)
            radius: [min(dp(11), max(self.width, 2) / 2.0, max(self.height, 2) / 2.0)]
        Color:
            rgba: app.a_main if app.can_undo else [0, 0, 0, 0]
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(dp(11), max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: max(1.0, app.border_w)
    Label:
        id: undo_lbl
        text: ("可撤销：" + app.undo_label) if app.can_undo else ""
        font_name: app.font_name
        font_size: app.fs_hint
        bold: True
        color: app.c_text
        halign: "left"
        valign: "middle"
        text_size: max(self.width - dp(6), dp(40)), None
    PrimaryButton:
        text: "撤销"
        size_hint_x: None
        width: dp(84) if app.elder_mode else dp(68)
        height: max(dp(36), app.btn_sm_h - dp(4)) if app.can_undo else 0
        pos_hint: {"center_y": 0.5}
        on_release: app.undo_last_action()

<ChoicePill>:
    fill_color: app.a_main if self.active else app.c_soft
    down_color: app.a_soft if self.active else app.a_tint
    text_color: [1, 1, 1, 1] if self.active else app.c_text
    color: self.text_color
    disabled_color: app.c_muted
    font_size: app.fs_label
    bold: self.active
    height: max(app.pill_h, self.texture_size[1] + dp(14))
    canvas.after:
        Color:
            rgba: [0, 0, 0, 0] if self.active else app.c_border
        Line:
            rounded_rectangle: (self.x + 0.5, self.y + 0.5, max(self.width - 1, 1), max(self.height - 1, 1), min(dp(11), max(self.width - 1, 2) / 2.0, max(self.height - 1, 2) / 2.0))
            width: max(1.0, app.border_w)
"""


class ScreenRoot(BoxLayout):
    """页面根容器：统一背景与安全边距。"""


class Card(BoxLayout):
    """圆角白底分组卡片。"""


class BrandCard(BoxLayout):
    """首页顶部品牌区（主色卡片）。"""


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
    """输入项下方的填写说明。"""


class FieldError(Label):
    """字段附近的就地错误提示（说明原因与修改方法，无错误时自动收起）。"""


class Field(BoxLayout):
    """名称 + 输入框 + 说明的纵向组合。"""


def _scroll_widget_into_view(widget) -> None:
    """输入框获焦时安全向上查找父级 ScrollView 并滚入可视区（兼容 Kivy Window.parent is Window 自环）。"""
    from kivy.uix.scrollview import ScrollView

    visited: set[int] = set()
    parent = getattr(widget, "parent", None)
    while parent is not None and id(parent) not in visited:
        visited.add(id(parent))
        if isinstance(parent, ScrollView):
            try:
                parent.scroll_to(widget, padding=dp(28), animate=False)
            except Exception:
                pass
            return
        nxt = getattr(parent, "parent", None)
        if nxt is parent:
            return
        parent = nxt


class FormInput(TextInput):
    """统一样式的单行输入框，支持回车跳至下一项、获得焦点自动滚动防键盘遮挡及无障碍说明。"""

    next_focus_widget = ObjectProperty(None, allownone=True)
    a11y_label = StringProperty("")
    a11y_hint = StringProperty("")

    def on_focus(self, _instance, focused: bool) -> None:
        if not focused:
            return
        if self.a11y_label:
            accessibility.announce_for_accessibility(self.a11y_label)
        _scroll_widget_into_view(self)

    def on_text_validate(self):
        nxt = self.next_focus_widget
        if nxt is not None and not getattr(nxt, "disabled", False):
            nxt.focus = True


class MoneyInput(FormInput):
    """金额/数字专用输入框：自动弹出数字键盘，支持粘贴清洗、全选覆盖、全角转换与小数位保护。"""

    allow_negative = BooleanProperty(False)
    max_decimals = NumericProperty(2)

    def insert_text(self, substring, from_undo=False):
        sel_from = self.selection_from
        sel_to = self.selection_to
        filtered = accessibility.filter_money_insert(
            substring,
            self.text,
            allow_negative=bool(self.allow_negative),
            max_decimals=int(self.max_decimals),
            cursor_index=self.cursor_index(),
            selection_from=sel_from,
            selection_to=sel_to,
        )
        if not filtered:
            return
        if sel_from is not None and sel_to is not None and sel_from != sel_to:
            self.delete_selection(from_undo=from_undo)
        return super().insert_text(filtered, from_undo=from_undo)


class IntInput(FormInput):
    """整数专用输入框（履行天数、顺位等）：仅允许数字并兼容全角数字与粘贴。"""

    def insert_text(self, substring, from_undo=False):
        filtered = accessibility.filter_int_insert(substring)
        if not filtered:
            return
        return super().insert_text(filtered, from_undo=from_undo)


class FormTextArea(TextInput):
    """统一样式的多行文本框（粘贴批量导入、备注用），获焦时自动滚动防键盘遮挡。"""

    a11y_label = StringProperty("")
    a11y_hint = StringProperty("")

    def on_focus(self, _instance, focused: bool) -> None:
        if not focused:
            return
        if self.a11y_label:
            accessibility.announce_for_accessibility(self.a11y_label)
        _scroll_widget_into_view(self)


class LightSpinnerOption(SpinnerOption):
    """浅色主题下拉菜单项，避免 Kivy 默认深黑下拉列表在浅色界面上突兀或难以辨认。"""


class FormSpinner(Spinner):
    """统一样式的下拉选择。"""

    option_cls = ObjectProperty(LightSpinnerOption)
    a11y_label = StringProperty("")


class AppPopup(Popup):
    """浅色卡片风格弹窗：统一 TalkBack 播报、关闭时收起输入框焦点并触发重绘，杜绝残影与焦点残留。"""

    def _clear_popup_focus(self, widget) -> None:
        if isinstance(widget, TextInput) and widget.focus:
            widget.focus = False
            return
        for ch in getattr(widget, "children", ()):
            self._clear_popup_focus(ch)

    def open(self, *largs, **kwargs):
        kwargs.setdefault("animation", False)
        res = super().open(*largs, **kwargs)
        if self.title:
            accessibility.announce_for_accessibility(f"已打开：{self.title}")
        return res

    def dismiss(self, *largs, **kwargs):
        kwargs.setdefault("animation", False)
        self._clear_popup_focus(self)
        res = super().dismiss(*largs, **kwargs)
        try:
            from kivy.app import App

            running = App.get_running_app()
            if running is not None and hasattr(running, "_schedule_redraw"):
                running._schedule_redraw()
        except Exception:
            pass
        return res


class CollapsibleBox(BoxLayout):
    """可折叠容器：收起时真正移出子节点（保留强引用以维持 screen.ids），彻底杜绝点击穿透与绘制溢出。"""

    open = BooleanProperty(False)

    def __init__(self, **kwargs):
        self._managed_children: list = []
        self._syncing_children = False
        super().__init__(**kwargs)
        self.height = 0
        self.opacity = 0
        self.disabled = True
        self.bind(minimum_height=self._update_open_height)

    def add_widget(self, widget, *args, **kwargs):
        if self._syncing_children:
            return super().add_widget(widget, *args, **kwargs)
        self._managed_children.append(widget)
        if self.open:
            super().add_widget(widget, *args, **kwargs)
            self._update_open_height()

    def remove_widget(self, widget, *args, **kwargs):
        if self._syncing_children:
            return super().remove_widget(widget, *args, **kwargs)
        if widget in self._managed_children:
            self._managed_children.remove(widget)
        if widget in self.children:
            super().remove_widget(widget, *args, **kwargs)
        self._update_open_height()

    def _update_open_height(self, *_args) -> None:
        self.height = self.minimum_height if self.open else 0

    def on_open(self, _instance, is_open: bool) -> None:
        self._syncing_children = True
        try:
            if is_open:
                self.disabled = False
                self.opacity = 1
                for child in self._managed_children:
                    if child.parent is None:
                        super().add_widget(child)
                self.height = self.minimum_height
            else:
                for child in list(self.children):
                    super().remove_widget(child)
                self.height = 0
                self.opacity = 0
                self.disabled = True
        finally:
            self._syncing_children = False

    def on_touch_down(self, touch):
        if not self.open:
            return False
        return super().on_touch_down(touch)


class RoundedButton(Button):
    """圆角扁平按钮基类：颜色来自主题，避免默认灰色方块。"""

    fill_color = ListProperty(list(_PALETTE["accent_main"]))
    down_color = ListProperty(list(_PALETTE["accent_soft"]))
    text_color = ListProperty([1, 1, 1, 1])
    radius_px = NumericProperty(dp(12))
    a11y_label = StringProperty("")


class PrimaryButton(RoundedButton):
    """主操作按钮（手机端放屏幕下方，便于单手点击）。"""


class GhostButton(RoundedButton):
    """次要操作按钮。"""


class HelpBtn(GhostButton):
    """字段说明按钮：点开可查看通俗解释、示例并可本地语音朗读。"""


class DangerButton(RoundedButton):
    """删除类操作按钮。"""


class NavButton(RoundedButton):
    """底部导航项。"""

    active = BooleanProperty(False)


class RowButton(RoundedButton):
    """列表行（可点击）。"""


class InfoRow(Label):
    """列表行（只读展示）。"""


class StatusLabel(Label):
    """页面底部的一行状态提示。"""


class MoneyText(Label):
    """突出显示的金额文字。"""


class SectionHead(Label):
    """分组小标题。"""


class TinyHint(Label):
    """辅助说明文字（不低于最小可读字号）。"""


class StepActionBar(BoxLayout):
    """页面底部操作条：主要按钮固定在拇指容易点到的高度。"""


class AlertBanner(BoxLayout):
    """醒目异常/法律风险提醒条：无内容时自动收起为 0 高度，避免日常界面视觉干扰。"""

    text = StringProperty("")
    level = StringProperty("warn")


class UndoBar(BoxLayout):
    """最近一次可撤销操作提示条：无可撤销项时自动收起。"""


class ChoicePill(RoundedButton):
    """渐进式三态/单选标签按钮（如「没有 / 有 / 不清楚」）。"""

    active = BooleanProperty(False)


class BaseScreen(Screen):
    """带「高级设置」「特殊情况」与「参与分配条件」折叠状态的页面基类。"""

    adv_open = BooleanProperty(False)
    special_open = BooleanProperty(False)
    part_open = BooleanProperty(False)

    def toggle_adv(self) -> None:
        self.adv_open = not self.adv_open


class AppIconBadge(Image):
    """统一应用品牌标识组件（登录页、首页标题栏、设置页共用新图标，缺失时自动隐藏）。"""


class GuideScreen(Screen):
    """新手引导页占位：内容由弹窗展示。"""
