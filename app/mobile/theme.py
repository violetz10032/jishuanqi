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


# 高对比度中性色与加深主题色（长辈友好 / 弱视 / 户外强光模式，满足 WCAG AAA 对比度）
HC_ACCENTS: dict[str, tuple[str, str, str]] = {
    "indigo": ("藏青（高对比）", "#1D2896", "#DCE2FF"),
    "teal": ("墨绿（高对比）", "#065F58", "#D4F3EE"),
    "crimson": ("绛红（高对比）", "#8F140E", "#FAD9D6"),
    "violet": ("靛紫（高对比）", "#4C1D95", "#E9D8FF"),
    "slate": ("炭灰（高对比）", "#111827", "#DCE3EC"),
}

HC_SCREEN_BG = "#F5F7FA"
HC_CARD_BG = "#FFFFFF"
HC_SURFACE_SOFT = "#E2E8F0"
HC_BORDER = "#1F2937"
HC_TEXT = "#000000"
HC_MUTED = "#1F2937"
HC_DANGER = "#991B1B"
HC_WARN = "#7C2D12"
HC_SUCCESS = "#065F46"
HC_DISABLED = "#475569"

# 字号档位：标准 / 大号 / 特大号
FONT_TIERS: tuple[tuple[str, str], ...] = (
    ("standard", "标准"),
    ("large", "大号"),
    ("xlarge", "特大号"),
)
DEFAULT_FONT_TIER = "standard"
FONT_TIER_SCALES: dict[str, float] = {
    "standard": 1.0,
    "large": 1.22,
    "xlarge": 1.42,
}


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


def _relative_luminance(color: str) -> float:
    r, g, b, _ = rgba(color)

    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """计算两色 WCAG 2.1 对比度（1.0 ~ 21.0）。"""
    l1 = _relative_luminance(fg_hex)
    l2 = _relative_luminance(bg_hex)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return round((hi + 0.05) / (lo + 0.05), 2)


def normalize_accent(key: str | None) -> str:
    """把存储值归一为主题键；旧数据里没有该键时回落到默认主题。"""
    k = (key or "").strip().lower()
    return k if k in ACCENTS else DEFAULT_ACCENT


def accent_label(key: str | None) -> str:
    return ACCENTS[normalize_accent(key)][0]


def accent_colors(key: str | None, *, high_contrast: bool = False) -> tuple[str, str, str]:
    """返回 (显示名, 主色, 浅色底)。"""
    norm = normalize_accent(key)
    return HC_ACCENTS[norm] if high_contrast else ACCENTS[norm]


def accent_mix(key: str | None, ratio: float = 0.82, *, high_contrast: bool = False) -> str:
    """主色与白色混合，得到按下态/渐变用的浅主色。"""
    _, main, _ = accent_colors(key, high_contrast=high_contrast)
    r, g, b, _a = rgba(main)
    ratio = min(max(ratio, 0.0), 1.0)
    mixed = [c + (1.0 - c) * ratio for c in (r, g, b)]
    return "#%02X%02X%02X" % tuple(int(round(c * 255)) for c in mixed)


def normalize_font_tier(tier: str | None) -> str:
    k = (tier or "").strip().lower()
    return k if k in FONT_TIER_SCALES else DEFAULT_FONT_TIER


def font_tier_label(tier: str | None) -> str:
    norm = normalize_font_tier(tier)
    for k, label in FONT_TIERS:
        if k == norm:
            return label
    return "标准"


def compute_ui_metrics(
    *,
    elder_mode: bool = False,
    font_tier: str = DEFAULT_FONT_TIER,
    high_contrast: bool = False,
    system_font_scale: float = 1.0,
) -> dict[str, float]:
    """计算字号、按钮高度、输入框高度、控件间距与边框宽度（单位：逻辑 dp 数值）。

    标准模式（elder_mode=False, font_tier="standard", high_contrast=False, system_font_scale=1.0）
    返回与原有界面完全一致的尺寸，确保标准模式体验零变化。
    """
    norm_tier = normalize_font_tier(font_tier)
    tier_scale = FONT_TIER_SCALES[norm_tier]
    sys_scale = min(max(float(system_font_scale or 1.0), 0.85), 1.50)

    # 结合字号档位与系统字体缩放，同时封顶在 1.65 防止 360dp 窄屏溢出
    font_scale = min(max(tier_scale * sys_scale, 0.90), 1.65)
    # 长辈友好模式保证最小可读字号与更大点击目标和间距
    if elder_mode and font_scale < 1.18:
        font_scale = 1.18
    ctrl_scale = font_scale
    if elder_mode:
        ctrl_scale = min(max(font_scale * 1.08, 1.24), 1.55)

    is_default = (
        not elder_mode
        and norm_tier == DEFAULT_FONT_TIER
        and not high_contrast
        and abs(sys_scale - 1.0) < 0.01
    )
    if is_default:
        return {
            "font_scale": 1.0,
            "ctrl_scale": 1.0,
            "fs_title": 17.0,
            "fs_head": 13.5,
            "fs_body": 13.0,
            "fs_input": 14.0,
            "fs_label": 12.5,
            "fs_hint": 11.5,
            "fs_money": 19.0,
            "fs_btn": 14.0,
            "fs_btn_sm": 12.5,
            "btn_h": 50.0,
            "btn_sm_h": 44.0,
            "input_h": 46.0,
            "pill_h": 40.0,
            "gap_sm": 6.0,
            "gap_md": 8.0,
            "card_pad": 12.0,
            "border_w": 1.0,
        }

    def _s(base: float, scale: float, *, floor: float = 0.0, cap: float = 999.0) -> float:
        return round(min(max(base * scale, floor), cap), 1)

    hint_floor = 15.0 if norm_tier == "xlarge" else (13.5 if (elder_mode or norm_tier == "large") else 11.5)
    return {
        "font_scale": round(font_scale, 2),
        "ctrl_scale": round(ctrl_scale, 2),
        "fs_title": _s(17.0, font_scale, floor=17.0, cap=25.0),
        "fs_head": _s(13.5, font_scale, floor=13.5, cap=21.0),
        "fs_body": _s(13.0, font_scale, floor=13.0, cap=20.0),
        "fs_input": _s(14.0, font_scale, floor=14.0, cap=21.0),
        "fs_label": _s(12.5, font_scale, floor=12.5, cap=19.5),
        "fs_hint": _s(11.5, font_scale, floor=hint_floor, cap=18.0),
        "fs_money": _s(19.0, font_scale, floor=19.0, cap=28.0),
        "fs_btn": _s(14.0, font_scale, floor=14.0, cap=20.0),
        "fs_btn_sm": _s(12.5, font_scale, floor=12.5, cap=18.5),
        "btn_h": _s(50.0, ctrl_scale, floor=56.0 if elder_mode else 50.0, cap=72.0),
        "btn_sm_h": _s(44.0, ctrl_scale, floor=52.0 if elder_mode else 44.0, cap=66.0),
        "input_h": _s(46.0, ctrl_scale, floor=54.0 if elder_mode else 46.0, cap=66.0),
        "pill_h": _s(40.0, ctrl_scale, floor=48.0 if elder_mode else 40.0, cap=60.0),
        "gap_sm": _s(6.0, ctrl_scale, floor=9.0 if elder_mode else 6.0, cap=14.0),
        "gap_md": _s(8.0, ctrl_scale, floor=12.0 if elder_mode else 8.0, cap=18.0),
        "card_pad": _s(12.0, ctrl_scale, floor=15.0 if elder_mode else 12.0, cap=20.0),
        "border_w": 1.7 if high_contrast else (1.3 if elder_mode else 1.0),
    }


def palette(key: str | None, *, high_contrast: bool = False) -> dict[str, list[float]]:
    """一次性返回界面需要的全部颜色（Kivy ListProperty 值）。"""
    name, main, tint = accent_colors(key, high_contrast=high_contrast)
    if high_contrast:
        return {
            "accent_name": name,
            "accent_main": rgba(main),
            "accent_soft": rgba(accent_mix(key, 0.22, high_contrast=True)),
            "accent_tint": rgba(tint),
            "accent_on": rgba("#FFFFFF"),
            "screen_bg": rgba(HC_SCREEN_BG),
            "card_bg": rgba(HC_CARD_BG),
            "surface_soft": rgba(HC_SURFACE_SOFT),
            "border": rgba(HC_BORDER),
            "text": rgba(HC_TEXT),
            "muted": rgba(HC_MUTED),
            "danger": rgba(HC_DANGER),
            "warn": rgba(HC_WARN),
            "success": rgba(HC_SUCCESS),
            "disabled": rgba(HC_DISABLED),
            "transparent": [0, 0, 0, 0],
        }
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
