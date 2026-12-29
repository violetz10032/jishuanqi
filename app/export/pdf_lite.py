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

import os
import tempfile
from pathlib import Path
from typing import Any

from .plan_content import DRAFT_FULL, build_plan_blocks
from .snapshot import validate_consistency
from .text_safety import clean_text

FONT_CANDIDATES = [
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/NotoSerifCJK-Regular.ttc",
    "/system/fonts/DroidSansFallback.ttf",
    "/system/fonts/NotoSansSC-Regular.ttf",
    "/system/fonts/NotoSansSC-Regular.otf",
    "/system/fonts/MiSans-Regular.ttf",
    "/system/fonts/HarmonyOS_Sans_SC_Regular.ttf",
    "/system/fonts/SourceHanSansCN-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
]

_FONT_FILE: Path | None = None


def _candidate_fonts() -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    for p in FONT_CANDIDATES:
        path = Path(p)
        if path.exists() and str(path) not in seen:
            seen.add(str(path))
            found.append(path)
    # 兜底扫描常见安卓机型系统字体目录（覆盖各厂商自定义中文字体文件名）
    sys_dir = Path("/system/fonts")
    if sys_dir.is_dir():
        for pattern in ("*CJK*.ttc", "*SC*.ttf", "*SC*.otf", "*Han*.ttf", "*Han*.otf", "*Fallback*.ttf"):
            for path in sorted(sys_dir.glob(pattern)):
                if str(path) not in seen:
                    seen.add(str(path))
                    found.append(path)
    return found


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
            os.close(fd)
            Path(name).unlink(missing_ok=True)
            font.save(name)
            _FONT_FILE = Path(name)
            return _FONT_FILE
        except Exception:
            continue
    raise ImportError("未找到可嵌入的中文字体，跳过 PDF 导出")


def _is_number(text: str) -> bool:
    s = str(text or "").strip().rstrip("%").replace(",", "")
    if not s:
        return False
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def _wrap_chars(pdf, text: str, width: float, size: float) -> list[str]:
    """按实际字宽逐字折行（中文没有空格，不能依赖按词换行）。"""
    pdf.set_font("ExecFundCJK", size=size)
    limit = max(width - 1.4, 2.0)
    lines: list[str] = []
    current = ""
    for ch in clean_text(text):
        if ch == "\n":
            lines.append(current)
            current = ""
            continue
        if pdf.get_string_width(current + ch) > limit and current:
            lines.append(current)
            current = ch
        else:
            current += ch
    lines.append(current)
    return lines or [""]


def _table_row_cells(pdf, cells: list[str], widths: list[float], size: float, line_h: float) -> tuple[list[list[str]], float]:
    wrapped = [_wrap_chars(pdf, cell, widths[i], size) for i, cell in enumerate(cells)]
    max_lines = max(len(w) for w in wrapped)
    padded = [w + [""] * (max_lines - len(w)) for w in wrapped]
    return padded, max_lines * line_h


def _draw_table_row(
    pdf,
    wrapped: list[list[str]],
    raw_cells: list[str],
    widths: list[float],
    line_h: float,
    *,
    size: float,
    header: bool = False,
) -> None:
    x0 = pdf.l_margin
    y0 = pdf.get_y()
    if header:
        pdf.set_fill_color(232, 238, 245)
    for i, lines in enumerate(wrapped):
        x = x0 + sum(widths[:i])
        pdf.set_xy(x, y0)
        pdf.set_font("ExecFundCJK", size=size)
        raw = raw_cells[i] if i < len(raw_cells) else ""
        if header or (i == 0 and raw.strip().isdigit()):
            align = "C"
        elif i > 0 and _is_number(raw):
            align = "R"
        else:
            align = "L"
        pdf.multi_cell(
            widths[i],
            line_h,
            "\n".join(lines),
            border=1,
            align=align,
            fill=header,
            new_x="LEFT",
            new_y="TOP",
            max_line_height=line_h,
        )
    pdf.set_xy(x0, y0 + len(wrapped[0]) * line_h)


def _write_table(pdf, block: dict[str, Any], *, size: float = 8.0, line_h: float = 4.5) -> None:
    """带边框、按列宽逐字折行、跨页自动重复表头的表格（避免重叠与截断）。"""
    headers = [clean_text(h) for h in (block.get("headers") or [])]
    rows = block.get("rows") or []
    if not headers:
        return
    usable = pdf.w - pdf.l_margin - pdf.r_margin
    rel = [float(w) for w in (block.get("widths") or [])]
    if len(rel) != len(headers) or sum(rel) <= 0:
        rel = [1.0] * len(headers)
    total = sum(rel)
    widths = [usable * w / total for w in rel]
    bottom = pdf.h - pdf.b_margin

    head_wrapped, head_h = _table_row_cells(pdf, headers, widths, size, line_h)
    if pdf.get_y() + head_h > bottom:
        pdf.add_page()
    _draw_table_row(pdf, head_wrapped, headers, widths, line_h, size=size, header=True)

    for row in rows:
        cells = [clean_text(c) for c in row]
        cells = (cells + [""] * len(headers))[: len(headers)]
        wrapped, height = _table_row_cells(pdf, cells, widths, size, line_h)
        if pdf.get_y() + height > bottom:
            pdf.add_page()
            _draw_table_row(pdf, head_wrapped, headers, widths, line_h, size=size, header=True)
        _draw_table_row(pdf, wrapped, cells, widths, line_h, size=size)
    pdf.ln(1.8)


def export_pdf_lite(
    snapshot: dict[str, Any],
    path: str | Path,
    *,
    debtor: str = "",
    court: str = "",
) -> Path:
    """按同一份快照生成当事人正式版 PDF 分配方案（字体嵌入，离线可用）。"""
    try:
        from fpdf import FPDF
    except ImportError as exc:  # pragma: no cover - 未安装 fpdf2 时
        raise ImportError("未安装 fpdf2，无法生成 PDF") from exc

    problems = validate_consistency(snapshot)
    if problems:
        raise ValueError("快照一致性校验未通过，禁止导出：" + "；".join(problems))

    is_draft = bool(snapshot.get("draft"))
    font_path = _resolve_font()
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    court_name = court or (snapshot.get("meta") or {}).get("court", "") or "人民法院"

    class _PlanPDF(FPDF):
        draft_mode = False

        def header(self) -> None:  # 每一页（含首页）页眉
            if self.draft_mode:
                self.set_font("ExecFundCJK", size=9.5)
                self.set_text_color(192, 0, 0)
                self.cell(0, 6, DRAFT_FULL, align="C", new_x="LMARGIN", new_y="NEXT")
                self.set_text_color(0, 0, 0)
                self.ln(1)

        def footer(self) -> None:
            self.set_y(-13)
            self.set_font("ExecFundCJK", size=8.5)
            self.set_text_color(90, 90, 95)
            if self.draft_mode:
                self.cell(0, 5, f"草稿／待复核，不得作为正式分配方案使用    第 {self.page_no()} 页 / 共 {{nb}} 页", align="C")
            else:
                self.cell(0, 5, f"— 第 {self.page_no()} 页 / 共 {{nb}} 页 —", align="C")
            self.set_text_color(0, 0, 0)

    pdf = _PlanPDF(orientation="P", unit="mm", format="A4")
    pdf.draft_mode = is_draft
    pdf.alias_nb_pages()
    pdf.set_title("执行财产分配方案（草稿）" if is_draft else "执行财产分配方案")
    pdf.set_author(court_name)
    pdf.set_margins(18, 16, 18)
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_font("ExecFundCJK", "", str(font_path))
    pdf.add_page()
    pdf.set_font("ExecFundCJK", size=12)

    def write(text: str, *, size: float, height: float = 7, align: str = "L", rgb: tuple[int, int, int] = (0, 0, 0)) -> None:
        """统一从左边距换行写入，避免 multi_cell 默认右移导致后续宽度为 0。"""
        pdf.set_text_color(*rgb)
        pdf.set_font("ExecFundCJK", size=size)
        pdf.multi_cell(0, height, clean_text(text), align=align, new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)

    for block in build_plan_blocks(snapshot, court=court, debtor=debtor, audience="party"):
        kind = block.get("kind")
        text = str(block.get("text", ""))
        if kind == "page_break":
            pdf.add_page()
        elif kind == "court":
            write(text, size=15, height=9, align="C")
        elif kind == "title":
            write(text, size=16, height=8.5, align="C")
            pdf.ln(1.5)
        elif kind == "draft_banner":
            write(text, size=10.5, height=6.5, align="C", rgb=(192, 0, 0))
            pdf.ln(1)
        elif kind == "head":
            pdf.ln(2)
            write(text, size=13, height=7)
        elif kind == "small_head":
            pdf.ln(1)
            write(text, size=11, height=6)
        elif kind == "notice":
            write(text, size=10.5, height=6.2, rgb=(139, 26, 26))
        elif kind == "para":
            write(text, size=11, height=6.5)
        elif kind == "small":
            write(text, size=9, height=5.2)
        elif kind == "right":
            write(text, size=11, height=6.5, align="R")
        elif kind == "table":
            _write_table(pdf, block)
        else:  # pragma: no cover
            write(text, size=11, height=6.5)
    pdf.output(str(target))
    return target

