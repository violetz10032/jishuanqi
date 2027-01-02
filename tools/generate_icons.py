"""从 assets/icon-source.png 生成安卓桌面启动图标、Adaptive Icon、单色主题图标与应用内标识。

设计基准：唯一使用 assets/icon-source.png（蓝金色司法天平＋计算器＋人民币金币）。
生成产物：
- assets/android/icon.png             : Android 旧式启动图标（512x512 RGBA，圆角透明外边，无白底/杂边）
- assets/android/icon_foreground.png  : Android Adaptive Icon 前景（512x512 RGBA，主体严格位于 66/108 安全区内）
- assets/android/icon_background.png  : Android Adaptive Icon 背景（512x512 RGB，与原图蓝金主色协调的满幅蓝底渐变）
- assets/android/icon_monochrome.png  : Android 13+ 单色主题图标（512x512 RGBA，纯白透明镂空，供系统动态取色）
- assets/android/icon_v33.xml         : Android 13+ (API 33+) adaptive-icon XML（含 background/foreground/monochrome）
- assets/app_icon.png                 : 应用内标识（登录页/首页/设置页，256x256 RGBA，无白边、圆角干净）

可选 --preview <path> 输出裁切预览对比图（支持传入 --old-icon <path> 对比新旧图标）。
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = REPO_ROOT / "assets" / "icon-source.png"
ANDROID_DIR = REPO_ROOT / "assets" / "android"
APP_ICON_PATH = REPO_ROOT / "assets" / "app_icon.png"

ICON_V33_XML = """<?xml version="1.0" encoding="utf-8"?>
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@mipmap/icon_background"/>
    <foreground android:drawable="@mipmap/icon_foreground"/>
    <monochrome android:drawable="@mipmap/icon_monochrome"/>
</adaptive-icon>
"""


def _detect_blue_square_box(im: Image.Image) -> tuple[int, int, int, int]:
    """定位原图中蓝色圆角图标主体的边界框（排除白底与外侧投影）。"""
    rgb = im.convert("RGB")
    w, h = rgb.size
    px = rgb.load()
    blue_x = [x for x in range(w) if px[x, h // 2][2] - px[x, h // 2][0] > 40]
    blue_y = [y for y in range(h) if px[w // 2, y][2] - px[w // 2, y][0] > 40]
    if not blue_x or not blue_y:
        return (0, 0, w, h)
    x0, x1 = min(blue_x), max(blue_x)
    y0, y1 = min(blue_y), max(blue_y)
    # 收缩 4px 去掉最外圈浅灰抗锯齿白边，并归一为正方形
    inset = max(2, int(round(min(w, h) * 0.005)))
    x0 += inset
    y0 += inset
    x1 -= inset
    y1 -= inset
    side = min(x1 - x0, y1 - y0)
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    left = int(round(cx - side / 2.0))
    top = int(round(cy - side / 2.0))
    return (left, top, left + side, top + side)


def _rounded_rect_mask(size: int, radius: int, inset: int = 0) -> Image.Image:
    """高采样 4x 抗锯齿圆角矩形遮罩。"""
    scale = 4
    s = size * scale
    ins = inset * scale
    rad = radius * scale
    mask = Image.new("L", (s, s), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((ins, ins, s - ins - 1, s - ins - 1), radius=rad, fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def _make_royal_blue_background(size: int = 512) -> Image.Image:
    """生成与原图内区宝蓝底色无缝匹配的满幅渐变背景（无白角、无接缝，适配任意形状裁切）。"""
    img = Image.new("RGB", (size, size))
    px = img.load()
    # 精准采样自原图内区主蓝色调，使前景羽化过渡与背景浑然一体
    top_l = (55, 86, 226)
    top_r = (42, 74, 218)
    bot_l = (38, 66, 204)
    bot_r = (26, 50, 182)
    for y in range(size):
        ty = y / max(size - 1, 1)
        for x in range(size):
            tx = x / max(size - 1, 1)
            r = (
                top_l[0] * (1 - tx) * (1 - ty)
                + top_r[0] * tx * (1 - ty)
                + bot_l[0] * (1 - tx) * ty
                + bot_r[0] * tx * ty
            )
            g = (
                top_l[1] * (1 - tx) * (1 - ty)
                + top_r[1] * tx * (1 - ty)
                + bot_l[1] * (1 - tx) * ty
                + bot_r[1] * tx * ty
            )
            b = (
                top_l[2] * (1 - tx) * (1 - ty)
                + top_r[2] * tx * (1 - ty)
                + bot_l[2] * (1 - tx) * ty
                + bot_r[2] * tx * ty
            )
            px[x, y] = (
                min(255, int(round(r))),
                min(255, int(round(g))),
                min(255, int(round(b))),
            )
    return img


def _make_clean_square_artwork(src: Image.Image) -> tuple[Image.Image, Image.Image]:
    """裁剪出原图内部蓝金主体，并去除原图外圈白色圆角（返回满幅无白角方形图与圆角透明图）。"""
    box = _detect_blue_square_box(src)
    crop = src.convert("RGBA").crop(box)
    side = crop.size[0]

    # 原图蓝色圆角半径约占主体宽度的 21.5%，稍微向内裁切 1% 消除任何外缘浅色高光/白边
    inner_mask = _rounded_rect_mask(side, radius=int(round(side * 0.215)), inset=int(round(side * 0.012)))
    clean_rounded = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    clean_rounded.paste(crop, (0, 0), inner_mask)

    # 满幅无白角底图：把圆角透明图叠加到协调的宝蓝渐变底上，并对外缘做柔和羽化过渡
    bg = _make_royal_blue_background(side).convert("RGBA")
    soft_mask = _rounded_rect_mask(side, radius=int(round(side * 0.23)), inset=int(round(side * 0.035)))
    soft_mask = soft_mask.filter(ImageFilter.GaussianBlur(radius=max(6, int(round(side * 0.022)))))
    full_bleed = bg.copy()
    full_bleed.paste(crop, (0, 0), soft_mask)
    return full_bleed, clean_rounded


def _extract_subject_alpha(crop_rgba: Image.Image) -> Image.Image:
    """从蓝底原图中提取核心主体（司法天平、计算器、金币）的清晰轮廓蒙版（供单色主题图标使用）。"""
    w, h = crop_rgba.size
    px = crop_rgba.load()
    alpha = Image.new("L", (w, h), 0)
    apx = alpha.load()

    cx, cy = w * 0.50, h * 0.50
    for y in range(h):
        ny = (y - cy) / (h * 0.5)
        for x in range(w):
            nx = (x - cx) / (w * 0.5)
            r, g, b, a = px[x, y]
            if a < 10:
                continue
            if abs(nx) > 0.90 or abs(ny) > 0.90:
                continue
            # 排除右上方单据纸顶部的细碎高光孤线，保持单色天平与计算器轮廓纯粹干净
            if x > w * 0.76 and y < h * 0.48:
                continue
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            is_gold = (r > 160 and g > 105 and (r - b) > 35) or (r > 130 and g > 80 and b < 95)
            is_white_silver = (luma > 168 and (b - r) < 46 and y < int(h * 0.89))
            in_calc_body = (
                x > w * 0.42 and x < w * 0.88 and y > h * 0.46 and y < h * 0.88
                and (luma > 125 or (b - r) < 40)
            )
            if is_gold or is_white_silver or in_calc_body:
                apx[x, y] = 255

    alpha = alpha.filter(ImageFilter.MaxFilter(5))
    alpha = alpha.filter(ImageFilter.MinFilter(3))
    alpha = alpha.filter(ImageFilter.GaussianBlur(radius=max(1.2, w * 0.0025)))
    return alpha


def _make_adaptive_foreground(crop_rgba: Image.Image, size: int = 512) -> Image.Image:
    """生成 512x512 Android Adaptive Icon 前景层。

    遵循 Android Adaptive Icon 规范（108dp 总画布，72dp 可见区，66dp=61.1% 圆形安全区）：
    将完整蓝金主图外缘柔和羽化后精准缩放至画布 64%（内部天平/计算器/金币实际跨度约 54%，
    在最严苛的圆形裁切与桌面视差动画下四周均保留充裕的宝蓝呼吸边距，零裁切、零白角、过渡自然）。
    """
    side = crop_rgba.size[0]
    # 柔和圆形/大圆角羽化蒙版，使原图宝蓝底纹无缝融入 icon_background.png 的渐变宝蓝底
    feather_mask = _rounded_rect_mask(side, radius=int(round(side * 0.34)), inset=int(round(side * 0.045)))
    feather_mask = feather_mask.filter(ImageFilter.GaussianBlur(radius=max(16, int(round(side * 0.048)))))
    feathered = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    feathered.paste(crop_rgba, (0, 0), feather_mask)

    target = int(round(size * 0.64))
    scaled = feathered.resize((target, target), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    offset_x = (size - target) // 2
    offset_y = (size - target) // 2 - int(round(size * 0.008))
    canvas.paste(scaled, (offset_x, offset_y), scaled)
    return canvas


def _make_monochrome_icon(crop_rgba: Image.Image, size: int = 512) -> Image.Image:
    """生成 Android 13+ 单色主题图标（512x512 RGBA，纯白前景 + 透明背景，严格位于 66/108 安全区内）。"""
    subj_alpha = _extract_subject_alpha(crop_rgba)
    w, h = crop_rgba.size
    px = crop_rgba.load()
    apx = subj_alpha.load()
    mono_alpha = Image.new("L", (w, h), 0)
    mpx = mono_alpha.load()
    for y in range(h):
        for x in range(w):
            a = apx[x, y]
            if a < 45:
                continue
            r, g, b, _ = px[x, y]
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            # 计算器深色屏幕及蓝色按钮底色适度镂空，使白色 ¥ 和 + - × ÷ = 符号清晰可读
            in_calc = x > w * 0.43 and x < w * 0.86 and y > h * 0.47 and y < h * 0.86
            if in_calc and luma < 145 and (b - r) > 30:
                mpx[x, y] = 0
                continue
            # 金币层间暗影镂空，保留叠放层次
            in_coins = x > w * 0.12 and x < w * 0.42 and y > h * 0.62 and y < h * 0.88
            if in_coins and luma < 135:
                mpx[x, y] = 25
                continue
            mpx[x, y] = a

    mono_alpha = mono_alpha.filter(ImageFilter.GaussianBlur(radius=0.8))
    target = int(round(size * 0.59))
    scaled_a = mono_alpha.resize((target, target), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (255, 255, 255, 0))
    white_layer = Image.new("RGBA", (target, target), (255, 255, 255, 255))
    white_layer.putalpha(scaled_a)
    offset_x = (size - target) // 2
    offset_y = (size - target) // 2 - int(round(size * 0.008))
    canvas.paste(white_layer, (offset_x, offset_y), white_layer)
    return canvas


def _make_legacy_launcher_icon(full_bleed: Image.Image, size: int = 512) -> Image.Image:
    """生成 Android 旧式桌面启动图标（512x512 RGBA）：92% 饱满圆角方形，干净无白边/杂影。"""
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    inner_size = int(round(size * 0.92))
    resized = full_bleed.resize((inner_size, inner_size), Image.Resampling.LANCZOS)
    mask = _rounded_rect_mask(inner_size, radius=int(round(inner_size * 0.22)))
    offset = (size - inner_size) // 2
    canvas.paste(resized, (offset, offset), mask)
    return canvas


def _make_in_app_icon(clean_rounded: Image.Image, size: int = 256) -> Image.Image:
    """生成应用内 UI 标识（登录页/首页/设置页，256x256 RGBA，紧贴蓝金主体、无白边）。"""
    return clean_rounded.resize((size, size), Image.Resampling.LANCZOS)


def _apply_shape_mask(img: Image.Image, shape: str) -> Image.Image:
    """模拟安卓不同桌面图标形状裁切（圆形、圆角方形、超椭圆、旧式方形）。"""
    size = img.size[0]
    scale = 4
    s = size * scale
    mask = Image.new("L", (s, s), 0)
    draw = ImageDraw.Draw(mask)
    if shape == "circle":
        draw.ellipse((0, 0, s - 1, s - 1), fill=255)
    elif shape == "rounded":
        draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=255)
    elif shape == "squircle":
        # 超椭圆（近似 MIUI / OneUI / ColorOS 桌面图标）
        pts = []
        r = s / 2.0
        n = 4.2
        for deg in range(360):
            rad = math.radians(deg)
            c, sn = math.cos(rad), math.sin(rad)
            x = r + math.copysign(abs(c) ** (2.0 / n), c) * (r - 1)
            y = r + math.copysign(abs(sn) ** (2.0 / n), sn) * (r - 1)
            pts.append((x, y))
        draw.polygon(pts, fill=255)
    else:
        draw.rectangle((0, 0, s - 1, s - 1), fill=255)
    mask = mask.resize((size, size), Image.Resampling.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out


def _render_preview_sheet(
    *,
    old_icon_path: Path | None,
    legacy_icon: Image.Image,
    fg: Image.Image,
    bg: Image.Image,
    mono: Image.Image,
    out_path: Path,
) -> None:
    """生成新旧图标对比与安卓多形状裁切效果验收图（含安全区可视化）。"""
    # 合成 Adaptive 108dp 全画布，并截取中心 72/108 (66.67%) 可见区域模拟 Android 系统裁切
    adaptive_full = bg.convert("RGBA").copy()
    adaptive_full.paste(fg, (0, 0), fg)
    s = adaptive_full.size[0]
    margin = int(round(s * (18.0 / 108.0)))
    adaptive_viewport = adaptive_full.crop((margin, margin, s - margin, s - margin))

    # 模拟 Android 13+ Material You 单色主题图标（浅蓝底 + 藏青单色）
    mono_tinted = Image.new("RGBA", (s, s), (221, 228, 255, 255))
    tint_fg = Image.new("RGBA", (s, s), (43, 66, 198, 255))
    tint_fg.putalpha(mono.split()[3])
    mono_tinted.paste(tint_fg, (0, 0), tint_fg)
    mono_viewport = mono_tinted.crop((margin, margin, s - margin, s - margin))

    tile = 200
    pad = 28
    cols = 3
    rows = 2
    sheet_w = cols * (tile + pad) + pad
    sheet_h = rows * (tile + pad + 36) + pad + 44
    sheet = Image.new("RGB", (sheet_w, sheet_h), (244, 245, 250))
    draw = ImageDraw.Draw(sheet)

    # 标题
    draw.text((pad, 14), "ExecFund Android Launcher Icon Verification (Old vs New + Shape Masks)", fill=(31, 36, 48))

    cells: list[tuple[str, Image.Image]] = []
    if old_icon_path and old_icon_path.exists():
        old_im = Image.open(old_icon_path).convert("RGBA").resize((tile, tile), Image.Resampling.LANCZOS)
        cells.append(("1. OLD APK Icon (Default Kivy)", old_im))
    else:
        cells.append(("1. Adaptive Full (108dp)", adaptive_full.resize((tile, tile), Image.Resampling.LANCZOS)))

    cells.extend(
        [
            ("2. NEW Legacy Icon (API 24-25)", legacy_icon.resize((tile, tile), Image.Resampling.LANCZOS)),
            ("3. Adaptive Circle (Pixel/AOSP)", _apply_shape_mask(adaptive_viewport.resize((tile, tile), Image.Resampling.LANCZOS), "circle")),
            ("4. Adaptive Squircle (MIUI/OneUI)", _apply_shape_mask(adaptive_viewport.resize((tile, tile), Image.Resampling.LANCZOS), "squircle")),
            ("5. Adaptive Rounded Square", _apply_shape_mask(adaptive_viewport.resize((tile, tile), Image.Resampling.LANCZOS), "rounded")),
            ("6. Android 13+ Monochrome Themed", _apply_shape_mask(mono_viewport.resize((tile, tile), Image.Resampling.LANCZOS), "circle")),
        ]
    )

    for idx, (label, img_cell) in enumerate(cells):
        r = idx // cols
        c = idx % cols
        x = pad + c * (tile + pad)
        y = 44 + pad + r * (tile + pad + 36)
        # 棋盘格底卡，直观检查透明边界与无白角
        draw.rounded_rectangle((x - 8, y - 8, x + tile + 8, y + tile + 28), radius=14, fill=(255, 255, 255), outline=(224, 228, 240))
        sheet.paste(img_cell, (x, y), img_cell)
        draw.text((x, y + tile + 8), label, fill=(45, 52, 72))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG")


def generate_all(source: Path = DEFAULT_SOURCE, preview_out: Path | None = None, old_icon: Path | None = None) -> dict[str, Path]:
    if not source.exists():
        raise FileNotFoundError(f"未找到图标基准原图：{source}")
    ANDROID_DIR.mkdir(parents=True, exist_ok=True)

    src = Image.open(source).convert("RGBA")
    full_bleed, clean_rounded = _make_clean_square_artwork(src)
    crop_box = _detect_blue_square_box(src)
    crop_rgba = src.crop(crop_box)

    legacy = _make_legacy_launcher_icon(full_bleed, size=512)
    fg = _make_adaptive_foreground(crop_rgba, size=512)
    bg = _make_royal_blue_background(size=512)
    mono = _make_monochrome_icon(crop_rgba, size=512)
    in_app = _make_in_app_icon(clean_rounded, size=256)

    outputs = {
        "legacy": ANDROID_DIR / "icon.png",
        "foreground": ANDROID_DIR / "icon_foreground.png",
        "background": ANDROID_DIR / "icon_background.png",
        "monochrome": ANDROID_DIR / "icon_monochrome.png",
        "v33_xml": ANDROID_DIR / "icon_v33.xml",
        "app_icon": APP_ICON_PATH,
    }
    legacy.save(outputs["legacy"], format="PNG", optimize=True)
    fg.save(outputs["foreground"], format="PNG", optimize=True)
    bg.save(outputs["background"], format="PNG", optimize=True)
    mono.save(outputs["monochrome"], format="PNG", optimize=True)
    outputs["v33_xml"].write_text(ICON_V33_XML, encoding="utf-8")
    in_app.save(outputs["app_icon"], format="PNG", optimize=True)

    if preview_out is not None:
        _render_preview_sheet(
            old_icon_path=old_icon,
            legacy_icon=legacy,
            fg=fg,
            bg=bg,
            mono=mono,
            out_path=preview_out,
        )
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description="生成执行款核算工具 Android 图标与裁切预览")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--preview", type=Path, default=None)
    parser.add_argument("--old-icon", type=Path, default=None)
    args = parser.parse_args()
    out = generate_all(source=args.source, preview_out=args.preview, old_icon=args.old_icon)
    for k, p in out.items():
        print(f"generated {k}: {p} ({p.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
