"""纯标准库 DOCX 生成器（Android 手机端主路径）。

用途：安卓打包时不包含 python-docx（其依赖 lxml 需交叉编译），因此手机端所有 Word 均由本模块直接拼装
符合 OOXML 规范的 WordprocessingML，确保 WPS Office / Microsoft Word 打开后呈现规范的法院 A4 文书排版：
- A4 纸张、规范页边距、字体字号层级、1.45 倍行距、段落间距、标题防孤行；
- 页脚自动页码（第 X 页 共 Y 页）；
- 表格跨页重复表头（<w:tblHeader/>）、单行不跨页断开（<w:cantSplit/>）、表头底纹、金额右对齐；
- 支持按当事人分生成的分页符（page_break）；
- 草稿材料在每页页眉显著标红，正式当事人版保持页眉整洁且无内部技术字样。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .plan_content import (
    DRAFT_FULL,
    build_minutes_blocks,
    build_plan_blocks,
    build_receipt_blocks,
)
from .snapshot import validate_consistency
from .text_safety import clean_text

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

# 1 厘米 = 567 twips
CM_TO_TWIPS = 567


def _content_types_xml(has_header: bool) -> str:
    extra = (
        '  <Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>\n'
        if has_header
        else ""
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        '  <Default Extension="xml" ContentType="application/xml"/>\n'
        '  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>\n'
        f"{extra}"
        '  <Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>\n'
        "</Types>"
    )


def _doc_rels_xml(has_header: bool) -> str:
    rels = [
        '  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>',
    ]
    if has_header:
        rels.insert(
            0,
            '  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>',
        )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        + "\n".join(rels)
        + "\n</Relationships>"
    )


def _header_xml(text: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:hdr xmlns:w="{W_NS}"><w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:ascii="黑体" w:hAnsi="黑体" w:eastAsia="黑体"/><w:b/><w:color w:val="C00000"/>'
        '<w:sz w:val="21"/><w:szCs w:val="21"/></w:rPr>'
        f'<w:t xml:space="preserve">{escape(clean_text(text))}</w:t></w:r></w:p></w:hdr>'
    )


def _field_run(field_name: str) -> str:
    rpr = '<w:rPr><w:rFonts w:ascii="仿宋" w:hAnsi="仿宋" w:eastAsia="仿宋"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
    return (
        f'<w:r>{rpr}<w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r>{rpr}<w:instrText xml:space="preserve"> {field_name} </w:instrText></w:r>'
        f'<w:r>{rpr}<w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:r>{rpr}<w:fldChar w:fldCharType="end"/></w:r>'
    )


def _footer_xml() -> str:
    rpr = '<w:rPr><w:rFonts w:ascii="仿宋" w:hAnsi="仿宋" w:eastAsia="仿宋"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr>'
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:ftr xmlns:w="{W_NS}"><w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
        f'<w:r>{rpr}<w:t xml:space="preserve">第 </w:t></w:r>'
        + _field_run("PAGE")
        + f'<w:r>{rpr}<w:t xml:space="preserve"> 页  共 </w:t></w:r>'
        + _field_run("NUMPAGES")
        + f'<w:r>{rpr}<w:t xml:space="preserve"> 页</w:t></w:r>'
        + "</w:p></w:ftr>"
    )


def _is_number(text: str) -> bool:
    s = str(text or "").strip().rstrip("%").replace(",", "")
    if not s:
        return False
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def _p(
    text: str,
    *,
    size: int = 24,
    bold: bool = False,
    font: str = "仿宋",
    align: str = "left",
    indent: bool = False,
    space_before: int = 0,
    space_after: int = 120,
    line: int = 348,
    keep_next: bool = False,
    color: str | None = None,
) -> str:
    """size 单位为半磅：24 = 12 磅；line 348 ≈ 1.45 倍行距。"""
    ppr_parts: list[str] = []
    if keep_next:
        ppr_parts.append("<w:keepNext/>")
    ppr_parts.append(f'<w:spacing w:before="{space_before}" w:after="{space_after}" w:line="{line}" w:lineRule="auto"/>')
    if indent:
        ppr_parts.append(f'<w:ind w:firstLine="{size * 20}"/>')
    if align != "left":
        ppr_parts.append(f'<w:jc w:val="{align}"/>')
    rpr_parts = [
        f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}"/>',
        f'<w:sz w:val="{size}"/>',
        f'<w:szCs w:val="{size}"/>',
    ]
    if bold:
        rpr_parts.append("<w:b/>")
    if color:
        rpr_parts.append(f'<w:color w:val="{color}"/>')
    rpr = f'<w:rPr>{"".join(rpr_parts)}</w:rPr>'
    lines = []
    for i, line_txt in enumerate(clean_text(text).split("\n")):
        prefix = "<w:br/>" if i else ""
        lines.append(f'{prefix}<w:t xml:space="preserve">{escape(line_txt)}</w:t>')
    return f'<w:p><w:pPr>{"".join(ppr_parts)}</w:pPr><w:r>{rpr}{"".join(lines)}</w:r></w:p>'


def _cell(
    text: str,
    width: int = 1600,
    *,
    bold: bool = False,
    font: str = "仿宋",
    align: str = "left",
    fill: str | None = None,
) -> str:
    tc_pr = [
        f'<w:tcW w:w="{width}" w:type="dxa"/>',
        '<w:vAlign w:val="center"/>',
        '<w:tcMar><w:top w:w="80" w:type="dxa"/><w:bottom w:w="80" w:type="dxa"/>'
        '<w:left w:w="100" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tcMar>',
    ]
    if fill:
        tc_pr.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>')
    rpr = (
        f'<w:rPr><w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}"/>'
        f'<w:sz w:val="19"/><w:szCs w:val="19"/>{"<w:b/>" if bold else ""}</w:rPr>'
    )
    lines = []
    for i, line_txt in enumerate(clean_text(text).split("\n")):
        prefix = "<w:br/>" if i else ""
        lines.append(f'{prefix}<w:t xml:space="preserve">{escape(line_txt)}</w:t>')
    return (
        f'<w:tc><w:tcPr>{"".join(tc_pr)}</w:tcPr>'
        f'<w:p><w:pPr><w:spacing w:before="40" w:after="40" w:line="280" w:lineRule="auto"/>'
        f'<w:jc w:val="{align}"/></w:pPr><w:r>{rpr}{"".join(lines)}</w:r></w:p></w:tc>'
    )


def _table(headers: list[str], rows: list[list[str]], widths: list[float] | None = None) -> str:
    if widths and len(widths) == len(headers):
        total_w = sum(widths) or 1.0
        scale = min(1.0, 16.0 / total_w)
        twips = [max(480, int(w * scale * CM_TO_TWIPS)) for w in widths]
    else:
        each = max(900, int((16.0 / max(len(headers), 1)) * CM_TO_TWIPS))
        twips = [each] * len(headers)
    total_twips = sum(twips)
    border = (
        '<w:tblBorders><w:top w:val="single" w:sz="6" w:color="666666"/>'
        '<w:left w:val="single" w:sz="6" w:color="666666"/>'
        '<w:bottom w:val="single" w:sz="6" w:color="666666"/>'
        '<w:right w:val="single" w:sz="6" w:color="666666"/>'
        '<w:insideH w:val="single" w:sz="4" w:color="999999"/>'
        '<w:insideV w:val="single" w:sz="4" w:color="999999"/></w:tblBorders>'
    )
    tbl_grid = "<w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in twips) + "</w:tblGrid>"
    parts = [
        f'<w:tbl><w:tblPr><w:tblW w:w="{total_twips}" w:type="dxa"/><w:jc w:val="center"/>'
        f'<w:tblLayout w:type="fixed"/>{border}</w:tblPr>{tbl_grid}'
    ]
    # 表头行标记 tblHeader（跨页重复表头）与 cantSplit（行不跨页折断）
    parts.append(
        "<w:tr><w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>"
        + "".join(_cell(h, twips[i], bold=True, font="黑体", align="center", fill="E8EEF5") for i, h in enumerate(headers))
        + "</w:tr>"
    )
    for row in rows:
        is_total = bool(row) and str(row[0]).strip() == "合计"
        row_cells: list[str] = []
        for i in range(len(headers)):
            raw = row[i] if i < len(row) else ""
            val = clean_text(raw)
            if i == 0 and val.isdigit():
                align = "center"
            elif i > 0 and _is_number(val):
                align = "right"
            else:
                align = "left"
            row_cells.append(
                _cell(
                    val,
                    twips[i],
                    bold=is_total,
                    font="黑体" if is_total else "仿宋",
                    align=align,
                    fill="F4F6FA" if is_total else None,
                )
            )
        parts.append("<w:tr><w:trPr><w:cantSplit/></w:trPr>" + "".join(row_cells) + "</w:tr>")
    parts.append("</w:tbl>")
    return "".join(parts)


def _render(blocks: list[dict[str, Any]]) -> str:
    body: list[str] = []
    for block in blocks:
        kind = block["kind"]
        if kind == "page_break":
            body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        elif kind == "court":
            body.append(_p(block["text"], size=32, bold=True, font="方正小标宋简体", align="center", space_after=140, line=300))
        elif kind == "title":
            body.append(_p(block["text"], size=40, bold=True, font="方正小标宋简体", align="center", space_after=220, line=300))
        elif kind == "draft_banner":
            body.append(_p(block["text"], size=24, bold=True, font="黑体", align="center", space_after=180, color="C00000"))
        elif kind == "head":
            body.append(_p(block["text"], size=26, bold=True, font="黑体", space_before=160, space_after=100, keep_next=True))
        elif kind == "small_head":
            body.append(_p(block["text"], size=22, bold=True, font="黑体", space_before=140, space_after=60, keep_next=True))
        elif kind == "notice":
            body.append(_p(block["text"], size=23, bold=True, font="仿宋", indent=True, space_before=80, space_after=120, color="8B1A1A"))
        elif kind == "para":
            body.append(_p(block["text"], size=24, indent=True))
        elif kind == "small":
            body.append(_p(block["text"], size=21, indent=True, space_after=60, line=320))
        elif kind == "right":
            body.append(_p(block["text"], size=24, align="right", space_after=80))
        elif kind == "table":
            body.append(_table(block["headers"], block["rows"], block.get("widths")))
        else:  # pragma: no cover
            body.append(_p(str(block.get("text", ""))))
    return "".join(body)


def build_docx(
    snapshot: dict[str, Any],
    path: str | Path,
    debtor: str = "",
    *,
    court: str = "",
    kind: str = "plan",
) -> Path:
    """生成 docx。kind = plan（分配方案）、receipt（送达及意见确认书）或 minutes（内部评议笔录）。"""
    problems = validate_consistency(snapshot)
    if problems:
        raise ValueError("快照一致性校验未通过，禁止导出：" + "；".join(problems))
    if kind == "minutes":
        blocks = build_minutes_blocks(snapshot, court=court, debtor=debtor)
    elif kind == "receipt":
        blocks = build_receipt_blocks(snapshot, court=court, debtor=debtor)
    else:
        blocks = build_plan_blocks(snapshot, court=court, debtor=debtor, audience="party")
    is_draft = bool(snapshot.get("draft"))
    sect = "<w:sectPr>"
    if is_draft:
        sect += '<w:headerReference w:type="default" r:id="rId1"/>'
    sect += '<w:footerReference w:type="default" r:id="rId2"/>'
    # A4: 210mm x 297mm = 11906 x 16838 twips；页边距 2.5cm = 1417 twips
    sect += (
        '<w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1417" w:right="1417" w:bottom="1417" w:left="1417" w:header="737" w:footer="794"/>'
        "</w:sectPr>"
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>'
        + _render(blocks)
        + sect
        + "</w:body></w:document>"
    )

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(out, "w", ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _content_types_xml(is_draft))
        zf.writestr("_rels/.rels", RELS)
        zf.writestr("word/document.xml", document)
        zf.writestr("word/footer1.xml", _footer_xml())
        zf.writestr("word/_rels/document.xml.rels", _doc_rels_xml(is_draft))
        if is_draft:
            zf.writestr("word/header1.xml", _header_xml(DRAFT_FULL))
    return out

