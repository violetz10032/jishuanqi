"""PDF 导出：执行财产分配方案。

字体策略：优先嵌入系统中文字体（TrueType），保证在未安装 Adobe 中文字体包的
阅读器里也不会出现方块/乱码；找不到可用字体时，退回 ReportLab 内置的
Adobe CJK 字体（STSong-Light）。
正文内容与 Word 导出共用 app/export/plan_content.py 的内容块。
"""

from __future__ import annotations

import os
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
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .plan_content import DRAFT_FULL, build_plan_blocks
from .snapshot import validate_consistency
from .text_safety import clean_text

CID_FONT_NAME = "STSong-Light"
EMBED_FONT_NAME = "ExecFundCJK"
_REGISTERED = False
_FONT_NAME: str | None = None

# 可直接嵌入的中文字体（路径, ttc 子字体序号）
TTF_CANDIDATES = [
    ("C:/Windows/Fonts/msyh.ttc", 0),
    ("C:/Windows/Fonts/simsun.ttc", 0),
    ("C:/Windows/Fonts/simhei.ttf", 0),
    ("/System/Library/Fonts/PingFang.ttc", 0),
    ("/System/Library/Fonts/Supplemental/Songti.ttc", 0),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
    ("/system/fonts/NotoSansCJK-Regular.ttc", 0),
    ("/system/fonts/DroidSansFallback.ttf", 0),
]


def _ensure_font() -> str:
    """返回本次导出使用的中文字体名：能嵌入就嵌入，否则用内置 CID 字体。"""
    global _REGISTERED, _FONT_NAME
    if _REGISTERED and _FONT_NAME:
        return _FONT_NAME
    for path, index in TTF_CANDIDATES:
        if not os.path.exists(path):
            continue
        try:
            pdfmetrics.registerFont(TTFont(EMBED_FONT_NAME, path, subfontIndex=index))
        except Exception:
            continue
        _FONT_NAME = EMBED_FONT_NAME
        _REGISTERED = True
        return _FONT_NAME
    pdfmetrics.registerFont(UnicodeCIDFont(CID_FONT_NAME))
    _FONT_NAME = CID_FONT_NAME
    _REGISTERED = True
    return _FONT_NAME


def _styles() -> dict[str, ParagraphStyle]:
    font = _ensure_font()
    return {
        "court": ParagraphStyle(
            "court", fontName=font, fontSize=15, leading=24, alignment=TA_CENTER, spaceAfter=4
        ),
        "title": ParagraphStyle(
            "title", fontName=font, fontSize=19, leading=28, alignment=TA_CENTER, spaceAfter=12
        ),
        "draft_banner": ParagraphStyle(
            "draft_banner",
            fontName=font,
            fontSize=11.5,
            leading=18,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#C00000"),
            spaceAfter=10,
        ),
        "heading": ParagraphStyle(
            "heading", fontName=font, fontSize=12.5, leading=20, spaceBefore=10, spaceAfter=5, keepWithNext=True
        ),
        "heading2": ParagraphStyle(
            "heading2", fontName=font, fontSize=10.5, leading=18, spaceBefore=8, spaceAfter=3, keepWithNext=True
        ),
        "body": ParagraphStyle(
            "body", fontName=font, fontSize=10.5, leading=19, alignment=TA_JUSTIFY,
            firstLineIndent=21, spaceAfter=4,
        ),
        "notice": ParagraphStyle(
            "notice",
            fontName=font,
            fontSize=10.5,
            leading=18,
            alignment=TA_JUSTIFY,
            firstLineIndent=21,
            textColor=colors.HexColor("#8B1A1A"),
            spaceBefore=3,
            spaceAfter=5,
        ),
        "small": ParagraphStyle(
            "small", fontName=font, fontSize=9.2, leading=16, alignment=TA_JUSTIFY,
            firstLineIndent=18, spaceAfter=3,
        ),
        "right": ParagraphStyle(
            "right", fontName=font, fontSize=10.5, leading=19, alignment=TA_RIGHT, spaceAfter=2
        ),
        "cell": ParagraphStyle("cell", fontName=font, fontSize=7.2, leading=9.8),
        "cellc": ParagraphStyle("cellc", fontName=font, fontSize=7.2, leading=9.8, alignment=TA_CENTER),
        "cellr": ParagraphStyle("cellr", fontName=font, fontSize=7.2, leading=9.8, alignment=TA_RIGHT),
        "cellh": ParagraphStyle("cellh", fontName=font, fontSize=7.2, leading=9.8, alignment=TA_CENTER),
    }


def _is_number(text: str) -> bool:
    s = str(text or "").strip().rstrip("%").replace(",", "")
    if not s:
        return False
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(clean_text(text)).replace("\n", "<br/>"), style)


def _table(block: dict[str, Any], styles: dict) -> Table:
    headers = block["headers"]
    rows = block["rows"]
    formatted = [[_p(cell, styles["cellh"]) for cell in headers]]
    for row in rows:
        out_row = []
        for idx, c in enumerate(row):
            txt = clean_text(c)
            if idx == 0 and txt.isdigit():
                st = styles["cellc"]
            elif idx > 0 and _is_number(txt):
                st = styles["cellr"]
            else:
                st = styles["cell"]
            out_row.append(_p(txt, st))
        formatted.append(out_row)
    raw_widths = [float(w) for w in (block.get("widths") or [2.0] * len(headers))]
    total_cm = sum(raw_widths) or 1.0
    scale = min(1.0, 16.4 / total_cm)
    widths = [w * scale * cm for w in raw_widths]
    table = Table(formatted, colWidths=widths, repeatRows=1, hAlign="CENTER")
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9FA6B2")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF5")),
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
    font = _ensure_font()
    canvas.saveState()
    if getattr(doc, "draft_mode", False):
        canvas.setFont(font, 10)
        canvas.setFillColor(colors.HexColor("#C00000"))
        canvas.drawCentredString(A4[0] / 2, A4[1] - 1.25 * cm, DRAFT_FULL)
    canvas.setFont(font, 8.5)
    canvas.setFillColor(colors.HexColor("#555555"))
    if getattr(doc, "draft_mode", False):
        canvas.drawString(2.2 * cm, 1.25 * cm, "草稿／待复核，不得作为正式分配方案使用")
        canvas.drawRightString(A4[0] - 2.2 * cm, 1.25 * cm, f"第 {doc.page} 页")
    else:
        canvas.drawCentredString(A4[0] / 2, 1.25 * cm, f"— 第 {doc.page} 页 —")
    canvas.restoreState()


def export_pdf(
    snapshot: dict[str, Any],
    path: str | Path,
    debtor: str = "",
    court: str = "",
) -> Path:
    problems = validate_consistency(snapshot)
    if problems:
        raise ValueError("快照一致性校验未通过，禁止导出：" + "；".join(problems))
    styles = _styles()
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    is_draft = bool(snapshot.get("draft"))
    court_name = court or (snapshot.get("meta") or {}).get("court", "") or "人民法院"
    doc = SimpleDocTemplate(
        str(out),
        pagesize=A4,
        leftMargin=2.2 * cm,
        rightMargin=2.2 * cm,
        topMargin=2.2 * cm,
        bottomMargin=2.2 * cm,
        title="执行财产分配方案（草稿）" if is_draft else "执行财产分配方案",
        author=court_name,
        subject="",
        keywords="草稿待复核" if is_draft else "执行财产分配方案",
    )
    doc.draft_mode = is_draft
    story = []
    for block in build_plan_blocks(snapshot, court=court, debtor=debtor, audience="party"):
        kind = block["kind"]
        if kind == "page_break":
            story.append(PageBreak())
        elif kind == "court":
            story.append(_p(block["text"], styles["court"]))
        elif kind == "title":
            story.append(_p(block["text"], styles["title"]))
        elif kind == "draft_banner":
            story.append(_p(block["text"], styles["draft_banner"]))
        elif kind == "head":
            story.append(_p(block["text"], styles["heading"]))
        elif kind == "small_head":
            story.append(_p(block["text"], styles["heading2"]))
        elif kind == "notice":
            story.append(_p(block["text"], styles["notice"]))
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

