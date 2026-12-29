"""极简 DOCX 生成器（仅用标准库）。

用途：安卓打包时 python-docx 依赖的 lxml 需要交叉编译，失败概率高。
当 `python-docx` 不可用时，自动降级到本模块，仍能生成结构完整、
Word / WPS 可正常打开的分配方案与评议笔录，只是样式更朴素。

docx 本质是一个 zip 包，本模块直接拼 WordprocessingML。
正文内容与 python-docx 路径共用 app/export/plan_content.py 的内容块。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .plan_content import DRAFT_FULL, build_minutes_blocks, build_plan_blocks
from .snapshot import validate_consistency
from .text_safety import clean_text

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""

CONTENT_TYPES_WITH_HEADER = CONTENT_TYPES.replace(
    "</Types>",
    '  <Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>\n</Types>',
)

RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

DOC_RELS_WITH_HEADER = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>
</Relationships>"""

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _header_xml(text: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:hdr xmlns:w="{W_NS}"><w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体"/><w:b/><w:color w:val="C00000"/>'
        '<w:sz w:val="21"/></w:rPr>'
        f'<w:t xml:space="preserve">{escape(clean_text(text))}</w:t></w:r></w:p></w:hdr>'
    )

# 1 厘米 = 567 twips
CM_TO_TWIPS = 567


def _p(text: str, *, size: int = 24, bold: bool = False, align: str = "left", indent: bool = False) -> str:
    """size 单位为半磅：24 = 12 磅。"""
    jc = f'<w:jc w:val="{align}"/>' if align != "left" else ""
    ind = '<w:ind w:firstLine="480"/>' if indent else ""
    rpr = f'<w:rPr><w:rFonts w:ascii="仿宋" w:eastAsia="仿宋"/><w:sz w:val="{size}"/>' + (
        "<w:b/>" if bold else ""
    ) + "</w:rPr>"
    lines = []
    for i, line in enumerate(clean_text(text).split("\n")):
        prefix = '<w:br/>' if i else ""
        lines.append(f'{prefix}<w:t xml:space="preserve">{escape(line)}</w:t>')
    return f'<w:p><w:pPr>{jc}{ind}</w:pPr><w:r>{rpr}{"".join(lines)}</w:r></w:p>'


def _cell(text: str, width: int = 1600, bold: bool = False) -> str:
    return (
        f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>'
        f'<w:p><w:pPr><w:jc w:val="left"/></w:pPr><w:r><w:rPr>'
        f'<w:rFonts w:ascii="仿宋" w:eastAsia="仿宋"/><w:sz w:val="18"/>'
        f"{'<w:b/>' if bold else ''}</w:rPr>"
        f'<w:t xml:space="preserve">{escape(clean_text(text))}</w:t></w:r></w:p></w:tc>'
    )


def _table(headers: list[str], rows: list[list[str]], widths: list[float] | None = None) -> str:
    twips = [int(w * CM_TO_TWIPS) for w in widths] if widths else [1600] * len(headers)
    border = (
        '<w:tblBorders><w:top w:val="single" w:sz="4" w:color="999999"/>'
        '<w:left w:val="single" w:sz="4" w:color="999999"/>'
        '<w:bottom w:val="single" w:sz="4" w:color="999999"/>'
        '<w:right w:val="single" w:sz="4" w:color="999999"/>'
        '<w:insideH w:val="single" w:sz="4" w:color="999999"/>'
        '<w:insideV w:val="single" w:sz="4" w:color="999999"/></w:tblBorders>'
    )
    parts = [f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/>{border}</w:tblPr>']
    parts.append("<w:tr>" + "".join(_cell(h, twips[i], True) for i, h in enumerate(headers)) + "</w:tr>")
    for row in rows:
        parts.append("<w:tr>" + "".join(_cell(c, twips[i]) for i, c in enumerate(row)) + "</w:tr>")
    parts.append("</w:tbl>")
    return "".join(parts)


def _render(blocks: list[dict[str, Any]]) -> str:
    body: list[str] = []
    for block in blocks:
        kind = block["kind"]
        if kind == "court":
            body.append(_p(block["text"], size=32, bold=True, align="center"))
        elif kind == "title":
            body.append(_p(block["text"], size=44, bold=True, align="center"))
        elif kind == "head":
            body.append(_p(block["text"], size=26, bold=True))
        elif kind == "small_head":
            body.append(_p(block["text"], size=22, bold=True))
        elif kind == "para":
            body.append(_p(block["text"], size=24, indent=True))
        elif kind == "small":
            body.append(_p(block["text"], size=21, indent=True))
        elif kind == "right":
            body.append(_p(block["text"], size=24, align="right"))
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
    """生成 docx。kind = plan（分配方案）或 minutes（评议笔录）。"""
    problems = validate_consistency(snapshot)
    if problems:
        raise ValueError("快照一致性校验未通过，禁止导出：" + "；".join(problems))
    blocks = (
        build_minutes_blocks(snapshot, court=court, debtor=debtor)
        if kind == "minutes"
        else build_plan_blocks(snapshot, court=court, debtor=debtor)
    )
    is_draft = bool(snapshot.get("draft"))
    sect = '<w:sectPr>'
    if is_draft:
        sect += '<w:headerReference w:type="default" r:id="rId1"/>'
    sect += (
        '<w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1134" w:right="1247" w:bottom="1134" w:left="1247"/></w:sectPr>'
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
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_WITH_HEADER if is_draft else CONTENT_TYPES)
        zf.writestr("_rels/.rels", RELS)
        zf.writestr("word/document.xml", document)
        if is_draft:
            zf.writestr("word/header1.xml", _header_xml(DRAFT_FULL))
            zf.writestr("word/_rels/document.xml.rels", DOC_RELS_WITH_HEADER)
    return out
