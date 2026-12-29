"""Word 导出：执行财产分配方案、分配方案送达及意见确认书、合议庭评议笔录（内部存档）。

正文内容由 app/export/plan_content.py 统一生成，本模块只负责规范法院文书排版。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.money import fmt
from .plan_content import (
    DRAFT_FULL,
    build_minutes_blocks,
    build_plan_blocks,
    build_receipt_blocks,
)
from .snapshot import validate_consistency
from .text_safety import clean_text

# python-docx 依赖 lxml；安卓打包时可能不可用，因此改为可选导入，
# 由调用方决定是否降级到 app/export/docx_lite.py。
try:
    from docx import Document
    from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    DOCX_AVAILABLE = True
except ImportError:  # pragma: no cover
    Document = None  # type: ignore
    WD_ALIGN_VERTICAL = WD_TABLE_ALIGNMENT = WD_ALIGN_PARAGRAPH = None  # type: ignore
    OxmlElement = None  # type: ignore
    qn = None  # type: ignore
    Cm = Pt = RGBColor = None  # type: ignore
    DOCX_AVAILABLE = False

BODY_FONT = "仿宋"
TITLE_FONT = "方正小标宋简体"
HEAD_FONT = "黑体"


def _set_font(
    run,
    name: str,
    size: float | None = None,
    bold: bool = False,
    color: tuple[int, int, int] | None = None,
) -> None:
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.rFonts
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    rfonts.set(qn("w:eastAsia"), name)
    if size:
        run.font.size = Pt(size)
    run.font.bold = bold
    if color is not None:
        run.font.color.rgb = RGBColor(*color)


def _para(
    doc,
    text: str,
    *,
    size: float = 12,
    bold: bool = False,
    font: str = BODY_FONT,
    align=None,
    space_before: float = 0,
    space_after: float = 6,
    indent: bool = False,
    line_spacing: float | None = 1.45,
    keep_with_next: bool = False,
    color: tuple[int, int, int] | None = None,
):
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    if indent:
        p.paragraph_format.first_line_indent = Pt(size * 2)
    p.paragraph_format.space_before = Pt(space_before)
    p.paragraph_format.space_after = Pt(space_after)
    if line_spacing is not None:
        p.paragraph_format.line_spacing = line_spacing
    if keep_with_next:
        p.paragraph_format.keep_with_next = True
    run = p.add_run(clean_text(text))
    _set_font(run, font, size, bold, color=color)
    return p


def _heading(doc, text: str) -> None:
    _para(
        doc,
        text,
        size=13,
        bold=True,
        font=HEAD_FONT,
        space_before=8,
        space_after=5,
        keep_with_next=True,
    )


def _money(value: Any) -> str:
    return fmt(value)


def _shade_cell(cell, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex)
    tc_pr.append(shd)


def _set_cell_margins(cell, *, top: int = 80, bottom: int = 80, left: int = 100, right: int = 100) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tc_pr.append(tc_mar)


def _mark_row_header(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:tblHeader"))
    tr_pr.append(OxmlElement("w:cantSplit"))


def _mark_row_cant_split(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:cantSplit"))


def _table(doc, headers: list[str], rows: list[list[str]], widths: list[float] | None = None):
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    _mark_row_header(table.rows[0])
    hdr = table.rows[0].cells
    for i, head in enumerate(headers):
        hdr[i].text = ""
        hdr[i].vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _shade_cell(hdr[i], "E8EEF5")
        _set_cell_margins(hdr[i])
        p = hdr[i].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(2)
        _set_font(p.add_run(clean_text(head)), HEAD_FONT, 9.5, True)
    for row in rows:
        t_row = table.add_row()
        _mark_row_cant_split(t_row)
        cells = t_row.cells
        is_total = bool(row) and str(row[0]).strip() == "合计"
        for i, value in enumerate(row):
            cells[i].text = ""
            cells[i].vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            _set_cell_margins(cells[i])
            if is_total:
                _shade_cell(cells[i], "F4F6FA")
            p = cells[i].paragraphs[0]
            text_val = clean_text(value)
            if i == 0 and text_val.isdigit():
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif i > 0 and _is_number(text_val):
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            else:
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(2)
            _set_font(p.add_run(text_val), HEAD_FONT if is_total else BODY_FONT, 9.5, is_total)
    if widths:
        total_w = sum(widths) or 1.0
        scale = min(1.0, 16.0 / total_w)
        for i, w in enumerate(widths):
            col_w = Cm(w * scale)
            for row in table.rows:
                row.cells[i].width = col_w
    return table


def _is_number(text: str) -> bool:
    s = str(text or "").strip().rstrip("%").replace(",", "")
    if not s:
        return False
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def _render_blocks(doc, blocks: list[dict[str, Any]]) -> None:
    for block in blocks:
        kind = block["kind"]
        if kind == "page_break":
            doc.add_page_break()
        elif kind == "court":
            _para(
                doc,
                block["text"],
                size=16,
                bold=True,
                font=TITLE_FONT,
                align=WD_ALIGN_PARAGRAPH.CENTER,
                space_after=8,
                line_spacing=1.25,
            )
        elif kind == "title":
            _para(
                doc,
                block["text"],
                size=20,
                bold=True,
                font=TITLE_FONT,
                align=WD_ALIGN_PARAGRAPH.CENTER,
                space_after=12,
                line_spacing=1.25,
            )
        elif kind == "draft_banner":
            _para(
                doc,
                block["text"],
                size=12,
                bold=True,
                font=HEAD_FONT,
                align=WD_ALIGN_PARAGRAPH.CENTER,
                space_after=10,
                color=(0xC0, 0x00, 0x00),
            )
        elif kind == "head":
            _heading(doc, block["text"])
        elif kind == "small_head":
            _para(
                doc,
                block["text"],
                size=11,
                bold=True,
                font=HEAD_FONT,
                space_before=8,
                space_after=3,
                keep_with_next=True,
            )
        elif kind == "notice":
            _para(
                doc,
                block["text"],
                size=11.5,
                bold=True,
                font=BODY_FONT,
                indent=True,
                space_before=4,
                space_after=6,
                color=(0x8B, 0x1A, 0x1A),
            )
        elif kind == "para":
            _para(doc, block["text"], indent=True)
        elif kind == "small":
            _para(doc, block["text"], size=10.5, indent=True, space_after=3, line_spacing=1.35)
        elif kind == "right":
            _para(doc, block["text"], align=WD_ALIGN_PARAGRAPH.RIGHT, space_after=4)
        elif kind == "table":
            _table(doc, block["headers"], block["rows"], block.get("widths"))
        else:  # pragma: no cover
            _para(doc, str(block.get("text", "")))


def _append_field(paragraph, field_name: str) -> None:
    run = paragraph.add_run()
    _set_font(run, BODY_FONT, 9.5, False)
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {field_name} "
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_sep)
    run._r.append(fld_end)


def _configure_page_setup(doc, snapshot: dict[str, Any]) -> None:
    """规范法院 A4 页面设置、草稿页眉与页码页脚（正式当事人版不印任何内部软件字样）。"""
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.5)
    section.bottom_margin = Cm(2.5)
    section.left_margin = Cm(2.5)
    section.right_margin = Cm(2.5)
    section.header_distance = Cm(1.3)
    section.footer_distance = Cm(1.4)

    is_draft = bool(snapshot.get("draft"))
    h_para = section.header.paragraphs[0]
    h_para.text = ""
    h_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if is_draft:
        run = h_para.add_run(DRAFT_FULL)
        _set_font(run, HEAD_FONT, 10.5, True, color=(0xC0, 0x00, 0x00))

    f_para = section.footer.paragraphs[0]
    f_para.text = ""
    f_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r1 = f_para.add_run("第 ")
    _set_font(r1, BODY_FONT, 9.5, False)
    _append_field(f_para, "PAGE")
    r2 = f_para.add_run(" 页  共 ")
    _set_font(r2, BODY_FONT, 9.5, False)
    _append_field(f_para, "NUMPAGES")
    r3 = f_para.add_run(" 页")
    _set_font(r3, BODY_FONT, 9.5, False)


def _new_document(snapshot: dict[str, Any] | None = None):
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = BODY_FONT
    normal.font.size = Pt(12)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    _configure_page_setup(doc, snapshot or {})
    return doc


def _check_available() -> None:
    if not DOCX_AVAILABLE:
        raise ImportError("当前环境缺少 python-docx，无法生成 Word；请改用 docx_lite")


def _ensure_consistent(snapshot: dict[str, Any]) -> None:
    problems = validate_consistency(snapshot)
    if problems:
        raise ValueError("快照一致性校验未通过，禁止导出：" + "；".join(problems))


def export_word(snapshot: dict[str, Any], path: str | Path, court: str = "", debtor: str = "") -> Path:
    """生成当事人正式版《执行财产分配方案》。"""
    _check_available()
    _ensure_consistent(snapshot)
    doc = _new_document(snapshot)
    _render_blocks(doc, build_plan_blocks(snapshot, court=court, debtor=debtor, audience="party"))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out


def export_receipt(snapshot: dict[str, Any], path: str | Path, court: str = "", debtor: str = "") -> Path:
    """生成按当事人分列的《分配方案送达及意见确认书》。"""
    _check_available()
    _ensure_consistent(snapshot)
    doc = _new_document(snapshot)
    _render_blocks(doc, build_receipt_blocks(snapshot, court=court, debtor=debtor))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out


def export_minutes(snapshot: dict[str, Any], path: str | Path, court: str = "", debtor: str = "") -> Path:
    """生成内部存档版《合议庭评议笔录》（含快照指纹、版本与复核留痕）。"""
    _check_available()
    _ensure_consistent(snapshot)
    doc = _new_document(snapshot)
    _render_blocks(doc, build_minutes_blocks(snapshot, court=court, debtor=debtor))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return out

