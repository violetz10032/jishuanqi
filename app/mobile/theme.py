"""手机端主题：配色方案与颜色换算（纯 Python，不依赖 Kivy）。

与桌面端 app/ui/theme.py 使用同一套主题键与色值，用户在手机「设置」里切换主题后，
偏好写入既有 settings 存储（键 ui_accent），不改动任何表结构。

单独成模块的原因：颜色换算与主题清单可以脱离 Kivy 在无图形环境下做自动化测试，
保证"换主题后不再是默认灰按钮"这类改动可验证。
"""

from __future__ import annotations

# 主题键 -> (显示名, 主色, 浅色底)，与桌面端保持一致
ACCENTS: dict[str, tuple[str, str, str]] = {
    "indigo": ("藏青（默认）", "#3B4BD8", "#EEF0FF"),
    "teal": ("墨绿", "#0F766E", "#E6F6F3"),
    "crimson": ("绛红", "#B42318", "#FDEDEB"),
    "violet": ("靛紫", "#6D28D9", "#F3EDFF"),
    "slate": ("炭灰", "#334155", "#EFF2F6"),
}
DEFAULT_ACCENT = "indigo"

# 中性色（浅色背景 + 卡片 + 文字），手机强光下对比度更高
SCREEN_BG = "#F4F5FA"
CARD_BG = "#FFFFFF"
SURFACE_SOFT = "#F1F3FA"
BORDER = "#E3E6F0"
TEXT = "#1F2430"
MUTED = "#5A6072"
DANGER = "#B42318"
WARN = "#B45309"
SUCCESS = "#0F766E"
DISABLED = "#A0A4B2"


def rgba(color: str, alpha: float = 1.0) -> list[float]:
    """把 #RRGGBB 转成 Kivy 需要的 [r, g, b, a]（0~1 浮点）。"""
    raw = (color or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        raise ValueError(f"颜色格式应为 #RRGGBB：{color}")
    return [
        int(raw[0:2], 16) / 255.0,
        int(raw[2:4], 16) / 255.0,
        int(raw[4:6], 16) / 255.0,
        float(alpha),
    ]


def normalize_accent(key: str | None) -> str:
    """把存储值归一为主题键；旧数据里没有该键时回落到默认主题。"""
    k = (key or "").strip().lower()
    return k if k in ACCENTS else DEFAULT_ACCENT


def accent_label(key: str | None) -> str:
    return ACCENTS[normalize_accent(key)][0]


def accent_colors(key: str | None) -> tuple[str, str, str]:
    """返回 (显示名, 主色, 浅色底)。"""
    return ACCENTS[normalize_accent(key)]


def accent_mix(key: str | None, ratio: float = 0.82) -> str:
    """主色与白色混合，得到按下态/渐变用的浅主色。"""
    _, main, _ = accent_colors(key)
    r, g, b, _a = rgba(main)
    ratio = min(max(ratio, 0.0), 1.0)
    mixed = [c + (1.0 - c) * ratio for c in (r, g, b)]
    return "#%02X%02X%02X" % tuple(int(round(c * 255)) for c in mixed)


def palette(key: str | None) -> dict[str, list[float]]:
    """一次性返回界面需要的全部颜色（Kivy ListProperty 值）。"""
    name, main, tint = accent_colors(key)
    return {
        "accent_name": name,
        "accent_main": rgba(main),
        "accent_soft": rgba(accent_mix(key, 0.28)),
        "accent_tint": rgba(tint),
        "accent_on": rgba("#FFFFFF"),
        "screen_bg": rgba(SCREEN_BG),
        "card_bg": rgba(CARD_BG),
        "surface_soft": rgba(SURFACE_SOFT),
        "border": rgba(BORDER),
        "text": rgba(TEXT),
        "muted": rgba(MUTED),
        "danger": rgba(DANGER),
        "warn": rgba(WARN),
        "success": rgba(SUCCESS),
        "disabled": rgba(DISABLED),
        "transparent": [0, 0, 0, 0],
    }
