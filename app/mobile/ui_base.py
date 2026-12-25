"""手机端界面基础样式与通用组件。

把 KV 拆成多个模块，避免单文件过大难以维护：
ui_base（样式组件）+ ui_home（首页/历史/备份/设置）+ ui_task（六步流程）+ ui_edit（案件与债权录入）。
所有页面共用这里的配色（app.c_* / app.a_*）与圆角组件，保证视觉一致。
"""

from __future__ import annotations

from kivy.metrics import dp
from kivy.properties import BooleanProperty, ListProperty, NumericProperty, StringProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.screenmanager import Screen
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

from . import theme

_PALETTE = theme.palette(theme.DEFAULT_ACCENT)

KV_STYLES = """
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
    font_size: dp(12)
    height: dp(46)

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

<MoneyText>:
    font_name: app.font_name
    font_size: dp(20)
    bold: True
    color: app.a_main
    size_hint_y: None
    height: dp(30)
    halign: "left"
    valign: "middle"
    text_size: self.size

<SectionHead>:
    font_name: app.font_name
    font_size: dp(13.5)
    bold: True
    color: app.c_text
    size_hint_y: None
    height: dp(24)
    halign: "left"
    valign: "middle"
    text_size: self.size

<TinyHint>:
    font_name: app.font_name
    font_size: dp(10.5)
    color: app.c_muted
    size_hint_y: None
    height: self.texture_size[1] + dp(2)
    halign: "left"
    valign: "top"
    text_size: self.width, None

<StepActionBar>:
    orientation: "horizontal"
    size_hint_y: None
    height: dp(56)
    spacing: dp(8)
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
    """主操作按钮（手机端放屏幕下方，便于单手点击）。"""


class GhostButton(RoundedButton):
    """次要操作按钮。"""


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
    """更小字号的辅助说明。"""


class StepActionBar(BoxLayout):
    """页面底部操作条：主要按钮固定在拇指容易点到的高度。"""


class BaseScreen(Screen):
    """带「高级设置」折叠状态的页面基类。"""

    adv_open = BooleanProperty(False)

    def toggle_adv(self) -> None:
        self.adv_open = not self.adv_open


class GuideScreen(Screen):
    """新手引导页占位：内容由弹窗展示。"""
