"""Word 导出：执行财产分配方案、合议庭评议笔录。

正文内容由 app/export/plan_content.py 统一生成，本模块只负责排版。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.money import fmt
from .plan_content import DRAFT_FULL, build_minutes_blocks, build_plan_blocks
from .snapshot import validate_consistency
from .text_safety import clean_text

# python-docx 依赖 lxml；安卓打包时可能不可用，因此改为可选导入，
# 由调用方决定是否降级到 app/export/docx_lite.py。
try:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    DOCX_AVAILABLE = True
except ImportError:  # pragma: no cover
    Document = None  # type: ignore
    WD_TABLE_ALIGNMENT = WD_ALIGN_PARAGRAPH = None  # type: ignore
    qn = None  # type: ignore
    Cm = Pt = RGBColor = None  # type: ignore
    DOCX_AVAILABLE = False

BODY_FONT = "仿宋"
TITLE_FONT = "方正小标宋简体"
HEAD_FONT = "黑体"


def _set_font(run, name: str, size: float | None = None, bold: bool = False) -> None:
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size:
        run.font.size = Pt(size)
    run.font.bold = bold


def _para(doc, text: str, *, size: float = 12, bold: bool = False, font: str = BODY_FONT,
          align=None, space_after: float = 6, indent: bool = False):
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    if indent:
        p.paragraph_format.first_line_indent = Pt(size * 2)
    p.paragraph_format.space_after = Pt(space_after)
    run = p.add_run(clean_text(text))
    _set_font(run, font, size, bold)
    return p


def _heading(doc, text: str) -> None:
    _para(doc, text, size=13, bold=True, font=HEAD_FONT, space_after=6)


def _money(value: Any) -> str:
    return fmt(value)


def _table(doc, headers: list[str], rows: list[list[str]], widths: list[float] | None = None):
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    hdr = table.rows[0].cells
    for i, head in enumerate(headers):
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_font(p.add_run(head), HEAD_FONT, 9, True)
    for row in rows:
        cells = table.add_row().cells
        for i, value in enumerate(row):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if i > 0 and _is_number(value) else WD_ALIGN_PARAGRAPH.LEFT
            _set_font(p.add_run(clean_text(value)), BODY_FONT, 9, False)
    if widths:
        for i, w in enumerate(widths):
            for row in table.rows:
                row.cells[i].width = Cm(w)
    return table


def _is_number(text: str) -> bool:
    try:
        float(str(text).replace(",", ""))
        return True
    except (TypeError, ValueError):
        return False


def _render_blocks(doc, blocks: list[dict[str, Any]]) -> None:
    for block in blocks:
        kind = block["kind"]
        if kind == "court":
            _para(doc, block["text"], size=16, bold=True, font=TITLE_FONT,
                  align=WD_ALIGN_PARAGRAPH.CENTER, space_after=20)
        elif kind == "title":
            _para(doc, block["text"], size=22, bold=True, font=TITLE_FONT,
                  align=WD_ALIGN_PARAGRAPH.CENTER, space_after=14)
        elif kind == "head":
            _heading(doc, block["text"])
        elif kind == "small_head":
            _para(doc, block["text"], size=11, bold=True, font=HEAD_FONT, space_after=3)
        elif kind == "para":
            _para(doc, block["text"], indent=True)
        elif kind == "small":
            _para(doc, block["text"], size=10.5, indent=True, space_after=2)
        elif kind == "right":
            _para(doc, block["text"], align=WD_ALIGN_PARAGRAPH.RIGHT, space_after=4)
        elif kind == "table":
            _table(doc, block["headers"], block["rows"], block.get("widths"))
        else:  # pragma: no cover
            _para(doc, str(block.get("text", "")))


def _new_document(snapshot: dict[str, Any] | None = None):
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = BODY_FONT
    normal.font.size = Pt(12)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    _apply_header(doc, snapshot or {})
    return doc


def _apply_header(doc, snapshot: dict[str, Any]) -> None:
    """页眉：草稿材料必须在每一页显著位置标明「草稿／待复核」。"""
    section = doc.sections[0]
    paragraph = section.header.paragraphs[0]
    paragraph.text = ""
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    is_draft = bool(snapshot.get("draft"))
    run = paragraph.add_run(DRAFT_FULL if is_draft else "执行款核算与分配材料（正式）")
    _set_font(run, HEAD_FONT if is_draft else BODY_FONT, 10.5 if is_draft else 9, is_draft)
    if is_draft:
        run.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)


def _check_available() -> None:
    if not DOCX_AVAILABLE:
        raise ImportError("当前环境缺少 python-docx，无法生成 Word；请改用 docx_lite")


def _ensure_consistent(snapshot: dict[str, Any]) -> None:
    problems = validate_consistency(snapshot)
    if problems:
        raise ValueError("快照一致性校验未通过，禁止导出：" + "；".join(problems))


def export_word(snapshot: dict[str, Any], path: str | Path, court: str = "", debtor: str = "") -> Path:
    """生成《执行财产分配方案》。"""
    _check_available()
    _ensure_consistent(snapshot)
    doc = _new_document(snapshot)
    _render_blocks(doc, build_plan_blocks(snapshot, court=court, debtor=debtor))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out


def export_minutes(snapshot: dict[str, Any], path: str | Path, court: str = "", debtor: str = "") -> Path:
    """生成《合议庭评议笔录》。"""
    _check_available()
    _ensure_consistent(snapshot)
    doc = _new_document(snapshot)
    _render_blocks(doc, build_minutes_blocks(snapshot, court=court, debtor=debtor))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out
