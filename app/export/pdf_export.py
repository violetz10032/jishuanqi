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
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .plan_content import DRAFT_FULL, build_plan_blocks
from .snapshot import validate_consistency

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
            "title", fontName=font, fontSize=20, leading=30, alignment=TA_CENTER, spaceAfter=14
        ),
        "heading": ParagraphStyle(
            "heading", fontName=font, fontSize=12.5, leading=20, spaceBefore=10, spaceAfter=6
        ),
        "heading2": ParagraphStyle(
            "heading2", fontName=font, fontSize=10.5, leading=18, spaceBefore=8, spaceAfter=3
        ),
        "body": ParagraphStyle(
            "body", fontName=font, fontSize=10.5, leading=19, alignment=TA_JUSTIFY,
            firstLineIndent=21, spaceAfter=4,
        ),
        "small": ParagraphStyle(
            "small", fontName=font, fontSize=9.2, leading=16, alignment=TA_JUSTIFY,
            firstLineIndent=18, spaceAfter=3,
        ),
        "right": ParagraphStyle(
            "right", fontName=font, fontSize=10.5, leading=19, alignment=TA_RIGHT, spaceAfter=2
        ),
        "cell": ParagraphStyle("cell", fontName=font, fontSize=7.0, leading=9.2),
        "cellr": ParagraphStyle("cellr", fontName=font, fontSize=7.0, leading=9.2, alignment=TA_RIGHT),
        "cellh": ParagraphStyle("cellh", fontName=font, fontSize=7.0, leading=9.2, alignment=TA_CENTER),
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
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return table


def _footer(canvas, doc) -> None:
    font = _ensure_font()
    canvas.saveState()
    if getattr(doc, "draft_mode", False):
        # 草稿材料在每一页页眉位置标明，首页正文亦有草稿标题块
        canvas.setFont(font, 10)
        canvas.setFillColor(colors.HexColor("#C00000"))
        canvas.drawCentredString(A4[0] / 2, A4[1] - 1.25 * cm, DRAFT_FULL)
    canvas.setFont(font, 8)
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
    problems = validate_consistency(snapshot)
    if problems:
        raise ValueError("快照一致性校验未通过，禁止导出：" + "；".join(problems))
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
        title="执行财产分配方案（草稿）" if snapshot.get("draft") else "执行财产分配方案",
        author="执行款核算与分配工具",
        subject=f"snapshot:{snapshot.get('snapshot_id', '')} hash:{snapshot.get('payload_hash', '')}",
        keywords="草稿待复核" if snapshot.get("draft") else "正式分配方案",
    )
    doc.draft_mode = bool(snapshot.get("draft"))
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
