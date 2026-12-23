"""PDF 导出：执行财产分配方案。

使用 ReportLab 内置的 Adobe CJK 字体（STSong-Light），
不依赖系统安装中文字体，因此在没有中文环境的 Windows 上也能正常显示。
正文内容与 Word 导出共用 app/export/plan_content.py 的内容块。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .plan_content import build_plan_blocks

FONT_NAME = "STSong-Light"
_REGISTERED = False


def _ensure_font() -> None:
    global _REGISTERED
    if not _REGISTERED:
        pdfmetrics.registerFont(UnicodeCIDFont(FONT_NAME))
        _REGISTERED = True


def _styles() -> dict[str, ParagraphStyle]:
    _ensure_font()
    return {
        "court": ParagraphStyle(
            "court", fontName=FONT_NAME, fontSize=15, leading=24, alignment=TA_CENTER, spaceAfter=4
        ),
        "title": ParagraphStyle(
            "title", fontName=FONT_NAME, fontSize=20, leading=30, alignment=TA_CENTER, spaceAfter=14
        ),
        "heading": ParagraphStyle(
            "heading", fontName=FONT_NAME, fontSize=12.5, leading=20, spaceBefore=10, spaceAfter=6
        ),
        "heading2": ParagraphStyle(
            "heading2", fontName=FONT_NAME, fontSize=10.5, leading=18, spaceBefore=8, spaceAfter=3
        ),
        "body": ParagraphStyle(
            "body", fontName=FONT_NAME, fontSize=10.5, leading=19, alignment=TA_JUSTIFY,
            firstLineIndent=21, spaceAfter=4,
        ),
        "small": ParagraphStyle(
            "small", fontName=FONT_NAME, fontSize=9.2, leading=16, alignment=TA_JUSTIFY,
            firstLineIndent=18, spaceAfter=3,
        ),
        "right": ParagraphStyle(
            "right", fontName=FONT_NAME, fontSize=10.5, leading=19, alignment=TA_RIGHT, spaceAfter=2
        ),
        "cell": ParagraphStyle("cell", fontName=FONT_NAME, fontSize=8.2, leading=11),
        "cellr": ParagraphStyle("cellr", fontName=FONT_NAME, fontSize=8.2, leading=11, alignment=TA_RIGHT),
        "cellh": ParagraphStyle("cellh", fontName=FONT_NAME, fontSize=8.2, leading=11, alignment=TA_CENTER),
    }


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)


def _table(block: dict[str, Any], styles: dict) -> Table:
    headers = block["headers"]
    rows = block["rows"]
    formatted = [[_p(cell, styles["cellh"]) for cell in headers]]
    for row in rows:
        formatted.append(
            [_p(row[0], styles["cell"])] + [_p(c, styles["cellr"]) for c in row[1:]]
        )
    widths = [w * cm for w in block.get("widths") or [2.0] * len(headers)]
    table = Table(formatted, colWidths=widths, repeatRows=1, hAlign="CENTER")
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C9C9D4")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDEDF5")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def _footer(canvas, doc) -> None:
    _ensure_font()
    canvas.saveState()
    canvas.setFont(FONT_NAME, 8)
    canvas.setFillColor(colors.HexColor("#8A8A94"))
    canvas.drawString(2 * cm, 1.2 * cm, "执行款核算与分配工具 - 分配方案")
    canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"第 {doc.page} 页")
    canvas.restoreState()


def export_pdf(
    snapshot: dict[str, Any],
    path: str | Path,
    debtor: str = "",
    court: str = "",
) -> Path:
    styles = _styles()
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(out),
        pagesize=A4,
        leftMargin=2.2 * cm,
        rightMargin=2.2 * cm,
        topMargin=2.0 * cm,
        bottomMargin=2.0 * cm,
        title="执行财产分配方案",
        author="执行款核算与分配工具",
    )
    story = []
    for block in build_plan_blocks(snapshot, court=court, debtor=debtor):
        kind = block["kind"]
        if kind == "court":
            story.append(_p(block["text"], styles["court"]))
        elif kind == "title":
            story.append(_p(block["text"], styles["title"]))
        elif kind == "head":
            story.append(_p(block["text"], styles["heading"]))
        elif kind == "small_head":
            story.append(_p(block["text"], styles["heading2"]))
        elif kind == "para":
            story.append(_p(block["text"], styles["body"]))
        elif kind == "small":
            story.append(_p(block["text"], styles["small"]))
        elif kind == "right":
            story.append(_p(block["text"], styles["right"]))
        elif kind == "table":
            story.append(_table(block, styles))
            story.append(Spacer(1, 6))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return out
