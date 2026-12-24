"""界面主题：中文字体绑定 + 统一配色。

为什么需要本模块：
1. 程序原先没有绑定任何中文字体，完全依赖系统默认字体。系统默认字体不含中文时
   （精简版 Windows、部分 Linux 桌面、远程桌面会话等），界面文字会显示为方块或空白，
   这正是用户反馈的"有的字是乱码"。这里显式挑选系统已安装的中文字体并设为全局字体，
   同时保留 Qt 的字体回退，确保文案能正常显示。
2. 统一按钮、表格、输入框、页签的样式，避免各页签风格不一致、界面显得粗糙。
3. 提供可选主题色，用户可在「设置与安全」中切换，偏好保存在既有 settings 表中
   （键 ui_accent），不涉及数据库结构变更。
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

# 常见中文字体，按优先级排列；Windows 自带微软雅黑，macOS 自带苹方，Linux 多为 Noto/文泉驿
CJK_FONT_CANDIDATES = [
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "微软雅黑",
    "PingFang SC",
    "Hiragino Sans GB",
    "Noto Sans CJK SC",
    "Noto Sans SC",
    "Source Han Sans SC",
    "Source Han Sans CN",
    "WenQuanYi Zen Hei",
    "WenQuanYi Micro Hei",
    "Droid Sans Fallback",
    "SimHei",
    "SimSun",
]

# 主题色：key -> (显示名, 主色, 悬停浅色底)
ACCENTS: dict[str, tuple[str, str, str]] = {
    "indigo": ("藏青（默认）", "#3B4BD8", "#EEF0FF"),
    "teal": ("墨绿", "#0F766E", "#E6F6F3"),
    "crimson": ("绛红", "#B42318", "#FDEDEB"),
    "violet": ("靛紫", "#6D28D9", "#F3EDFF"),
    "slate": ("炭灰", "#334155", "#EFF2F6"),
}
DEFAULT_ACCENT = "indigo"


def pick_cjk_family() -> str:
    """返回系统已安装的第一个中文字体名；都没有时返回空串（交给 Qt 回退）。"""
    installed = set(QFontDatabase.families())
    for name in CJK_FONT_CANDIDATES:
        if name in installed:
            return name
    return ""


def accent_colors(key: str) -> tuple[str, str, str]:
    return ACCENTS.get(key or DEFAULT_ACCENT, ACCENTS[DEFAULT_ACCENT])


def _stylesheet(accent: str, base_size: int) -> str:
    _, main, tint = accent_colors(accent)
    main_soft = QColor(main).lighter(160).name()
    return f"""
    QWidget {{ font-size: {base_size}px; color: #1F2430; }}
    QMainWindow, QDialog {{ background: #F4F5FA; }}

    /* ---- 顶部品牌栏 ---- */
    QWidget#BrandHeader {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {main}, stop:1 {main_soft});
        border-radius: 10px;
    }}
    QLabel#BrandTitle {{ color: #FFFFFF; font-size: {base_size + 8}px; font-weight: 700; }}
    QLabel#BrandSub {{ color: rgba(255,255,255,0.86); font-size: {base_size}px; }}
    QLabel#StepHint {{
        color: {main};
        background: {tint};
        border: 1px solid {main_soft};
        border-radius: 6px;
        padding: 4px 10px;
    }}
    QPushButton#HeaderButton {{
        color: #FFFFFF;
        background: rgba(255,255,255,0.18);
        border: 1px solid rgba(255,255,255,0.45);
        border-radius: 6px;
        padding: 6px 14px;
    }}
    QPushButton#HeaderButton:hover {{ background: rgba(255,255,255,0.30); }}

    /* ---- 页签 ---- */
    QTabWidget::pane {{
        border: 1px solid #E3E6F0;
        border-radius: 10px;
        background: #FFFFFF;
        top: -1px;
    }}
    QTabBar::tab {{
        background: transparent;
        color: #5A6072;
        padding: 9px 16px;
        margin-right: 2px;
        border: 1px solid transparent;
        border-top-left-radius: 8px;
        border-top-right-radius: 8px;
    }}
    QTabBar::tab:hover {{ color: {main}; background: {tint}; }}
    QTabBar::tab:selected {{
        color: {main};
        background: #FFFFFF;
        border: 1px solid #E3E6F0;
        border-bottom-color: #FFFFFF;
        font-weight: 600;
    }}

    /* ---- 按钮 ---- */
    QPushButton {{
        background: #FFFFFF;
        border: 1px solid #D7DAE6;
        border-radius: 6px;
        padding: 6px 14px;
        min-height: 18px;
    }}
    QPushButton:hover {{ border-color: {main}; color: {main}; background: {tint}; }}
    QPushButton:pressed {{ background: {main_soft}; }}
    QPushButton:disabled {{ color: #A0A4B2; background: #F2F3F7; border-color: #E3E6F0; }}
    QPushButton[primary="true"] {{
        background: {main};
        color: #FFFFFF;
        border: 1px solid {main};
        font-weight: 600;
        padding: 7px 18px;
    }}
    QPushButton[primary="true"]:hover {{ background: {main_soft}; border-color: {main_soft}; color: #FFFFFF; }}

    /* ---- 输入控件 ---- */
    QLineEdit, QComboBox, QDateEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit, QTextBrowser {{
        background: #FFFFFF;
        border: 1px solid #D7DAE6;
        border-radius: 6px;
        padding: 4px 8px;
        selection-background-color: {main};
    }}
    QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QSpinBox:focus,
    QDoubleSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
        border: 1px solid {main};
    }}
    QLineEdit:disabled, QComboBox:disabled, QDateEdit:disabled {{ background: #F2F3F7; color: #9BA0AE; }}
    QComboBox {{ padding-right: 18px; }}
    QComboBox QAbstractItemView {{
        border: 1px solid #E3E6F0;
        selection-background-color: {tint};
        selection-color: {main};
        background: #FFFFFF;
    }}

    /* ---- 分组框 ---- */
    QGroupBox {{
        background: #FFFFFF;
        border: 1px solid #E3E6F0;
        border-radius: 8px;
        margin-top: 14px;
        padding: 10px 10px 8px 10px;
        font-weight: 600;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 12px;
        padding: 0 4px;
        color: {main};
    }}

    /* ---- 表格 / 列表 ---- */
    QTableWidget, QListWidget, QTreeWidget {{
        background: #FFFFFF;
        border: 1px solid #E3E6F0;
        border-radius: 8px;
        gridline-color: #EDEFF6;
        alternate-background-color: #FAFBFE;
        selection-background-color: {tint};
        selection-color: #1F2430;
    }}
    QHeaderView::section {{
        background: #F1F3FA;
        color: #495066;
        border: none;
        border-right: 1px solid #E7E9F2;
        border-bottom: 1px solid #E7E9F2;
        padding: 6px 8px;
        font-weight: 600;
    }}
    QTableCornerButton::section {{ background: #F1F3FA; border: none; }}
    QListWidget::item {{ padding: 4px 6px; border-radius: 4px; }}
    QListWidget::item:selected {{ background: {tint}; color: {main}; }}

    /* ---- 其他 ---- */
    QStatusBar {{ background: #FFFFFF; border-top: 1px solid #E3E6F0; color: #5A6072; }}
    QCheckBox, QRadioButton {{ spacing: 6px; }}
    QSplitter::handle {{ background: #EDEFF6; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: #C9CDDB; border-radius: 5px; min-height: 24px; }}
    QScrollBar::handle:vertical:hover {{ background: {main_soft}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: #C9CDDB; border-radius: 5px; min-width: 24px; }}
    """


def apply_theme(app: QApplication, accent: str = DEFAULT_ACCENT, base_size: int = 13) -> str:
    """设置全局字体与样式表，返回实际使用的中文字体名（可能为空）。"""
    family = pick_cjk_family()
    font = QFont()
    if family:
        font.setFamilies([family, "Microsoft YaHei", "Noto Sans CJK SC", "sans-serif"])
    else:
        font.setFamilies(["Microsoft YaHei", "Noto Sans CJK SC", "PingFang SC", "sans-serif"])
    font.setPixelSize(base_size)
    app.setFont(font)
    app.setStyleSheet(_stylesheet(accent, base_size))
    return family
