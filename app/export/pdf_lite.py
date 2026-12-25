"""纯 Python（fpdf2）PDF 导出，用于没有 reportlab 的安卓包。

为什么要这一层：
- reportlab 的 python-for-android 配方下载源对 CI 不可用，APK 里没有它；
- 但任务要求手机端一次生成 Word / Excel / PDF 且金额完全一致，
  因此用纯 Python 的 fpdf2 + 系统中文字体补齐 PDF 能力；
- 正文内容与 Word/PDF（reportlab 版）共用 plan_content.build_plan_blocks，
  保证三种文件的金额与文字口径一致。

字体：优先嵌入手机自带中文字体（.ttc 会先用 fontTools 转成单字体 .ttf），
找不到字体时抛出 ImportError，由调用方按「无 PDF」降级，不产出乱码文件。
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from .plan_content import build_plan_blocks

FONT_CANDIDATES = [
    "/system/fonts/DroidSansFallback.ttf",
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/NotoSansSC-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
]

_FONT_FILE: Path | None = None


def _candidate_fonts() -> list[Path]:
    return [Path(p) for p in FONT_CANDIDATES if Path(p).exists()]


def _resolve_font() -> Path:
    """返回可被 fpdf2 嵌入的 TrueType 字体文件（.ttc 自动转换第一套字体）。"""
    global _FONT_FILE
    if _FONT_FILE is not None and _FONT_FILE.exists():
        return _FONT_FILE
    for path in _candidate_fonts():
        if path.suffix.lower() != ".ttc":
            _FONT_FILE = path
            return path
        try:
            from fontTools.ttLib import TTFont  # type: ignore

            font = TTFont(str(path), fontNumber=0)
            fd, name = tempfile.mkstemp(prefix="execfund-font-", suffix=".ttf")
            Path(name).unlink(missing_ok=True)
            font.save(name)
            _FONT_FILE = Path(name)
            return _FONT_FILE
        except Exception:
            continue
    raise ImportError("未找到可嵌入的中文字体，跳过 PDF 导出")


def export_pdf_lite(
    snapshot: dict[str, Any],
    path: str | Path,
    *,
    debtor: str = "",
    court: str = "",
) -> Path:
    """按同一份快照生成 PDF 分配材料（字体嵌入，离线可用）。"""
    try:
        from fpdf import FPDF
    except ImportError as exc:  # pragma: no cover - 未安装 fpdf2 时
        raise ImportError("未安装 fpdf2，无法生成 PDF") from exc

    font_path = _resolve_font()
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()
    pdf.add_font("ExecFundCJK", "", str(font_path))
    pdf.set_font("ExecFundCJK", size=12)

    def write(text: str, *, size: float, height: float = 7, align: str = "L") -> None:
        """统一从左边距换行写入，避免 multi_cell 默认右移导致后续宽度为 0。"""
        pdf.set_font("ExecFundCJK", size=size)
        pdf.multi_cell(0, height, text, align=align, new_x="LMARGIN", new_y="NEXT")

    for block in build_plan_blocks(snapshot, court=court, debtor=debtor):
        kind = block.get("kind")
        text = str(block.get("text", ""))
        if kind == "court":
            write(text, size=15, height=9, align="C")
        elif kind == "title":
            write(text, size=15, height=8, align="C")
            pdf.ln(1)
        elif kind == "head":
            pdf.ln(2)
            write(text, size=13, height=7)
        elif kind == "small_head":
            pdf.ln(1)
            write(text, size=11, height=6)
        elif kind == "para":
            write(text, size=12, height=7)
        elif kind == "small":
            write(text, size=9, height=5)
        elif kind == "right":
            write(text, size=12, height=7, align="R")
        elif kind == "table":
            headers = [str(h) for h in (block.get("headers") or [])]
            if headers:
                write("　".join(headers), size=9, height=5)
            for row in block.get("rows") or []:
                cells = [("" if c is None else str(c)) for c in row]
                write("　".join(cells), size=9, height=5)
            pdf.ln(1)
    pdf.output(str(target))
    return target
