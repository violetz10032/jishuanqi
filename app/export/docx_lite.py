"""极简 DOCX 生成器（仅用标准库）。

用途：安卓打包时 python-docx 依赖的 lxml 需要交叉编译，失败概率高。
当 `python-docx` 不可用时，自动降级到本模块，仍能生成结构完整、
Word / WPS 可正常打开的分配方案，只是样式更朴素。

docx 本质是一个 zip 包，本模块直接拼 WordprocessingML。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from ..core.money import D, fmt

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""

RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _p(text: str, *, size: int = 24, bold: bool = False, align: str = "left", indent: bool = False) -> str:
    """size 单位为半磅：24 = 12 磅。"""
    jc = f'<w:jc w:val="{align}"/>' if align != "left" else ""
    ind = '<w:ind w:firstLine="480"/>' if indent else ""
    rpr = f'<w:rPr><w:rFonts w:ascii="仿宋" w:eastAsia="仿宋"/><w:sz w:val="{size}"/>' + (
        "<w:b/>" if bold else ""
    ) + "</w:rPr>"
    return f'<w:p><w:pPr>{jc}{ind}</w:pPr><w:r>{rpr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'


def _cell(text: str, width: int = 1600, bold: bool = False) -> str:
    return (
        f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>'
        f'<w:p><w:pPr><w:jc w:val="left"/></w:pPr><w:r><w:rPr>'
        f'<w:rFonts w:ascii="仿宋" w:eastAsia="仿宋"/><w:sz w:val="18"/>'
        f"{'<w:b/>' if bold else ''}</w:rPr>"
        f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p></w:tc>'
    )


def _table(headers: list[str], rows: list[list[str]], widths: list[int] | None = None) -> str:
    widths = widths or [1600] * len(headers)
    border = (
        '<w:tblBorders><w:top w:val="single" w:sz="4" w:color="999999"/>'
        '<w:left w:val="single" w:sz="4" w:color="999999"/>'
        '<w:bottom w:val="single" w:sz="4" w:color="999999"/>'
        '<w:right w:val="single" w:sz="4" w:color="999999"/>'
        '<w:insideH w:val="single" w:sz="4" w:color="999999"/>'
        '<w:insideV w:val="single" w:sz="4" w:color="999999"/></w:tblBorders>'
    )
    parts = [f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/>{border}</w:tblPr>']
    parts.append("<w:tr>" + "".join(_cell(h, widths[i], True) for i, h in enumerate(headers)) + "</w:tr>")
    for row in rows:
        parts.append("<w:tr>" + "".join(_cell(c, widths[i]) for i, c in enumerate(row)) + "</w:tr>")
    parts.append("</w:tbl>")
    return "".join(parts)


def build_docx(snapshot: dict[str, Any], path: str | Path, debtor: str = "") -> Path:
    results = snapshot.get("results", [])
    dist = snapshot.get("distribution")

    body: list[str] = []
    body.append(_p("执行款分配方案", size=44, bold=True, align="center"))
    body.append(_p(f"（核算截止日：{snapshot.get('cutoff', '')}）", size=21, align="center"))

    body.append(_p("一、基本情况", size=26, bold=True))
    case_nos = "、".join(sorted({r["case_no"] for r in results})) or "（未填写）"
    body.append(_p(f"申请执行人：{'、'.join(r['creditor'] for r in results) or '（未填写）'}", indent=True))
    body.append(_p(f"被执行人：{debtor or '（未填写）'}", indent=True))
    body.append(_p(f"执行案号：{case_nos}", indent=True))
    if dist:
        req = dist.get("request", {})
        body.append(
            _p(
                f"本次到位款项 {fmt(req.get('amount', '0'))} 元，扣除执行费用 "
                f"{fmt(req.get('execution_fee', '0'))} 元后，可分配金额 {fmt(dist.get('distributable', '0'))} 元。",
                indent=True,
            )
        )

    body.append(_p("二、债权核算结果", size=26, bold=True))
    rows = [
        [
            r["case_no"],
            r["creditor"],
            fmt(r["principal_in"]),
            fmt(r["court_costs_in"]),
            fmt(r["general_interest"]),
            fmt(r["double_interest"]),
            fmt(r["total_paid"]),
            fmt(r["total_outstanding"]),
        ]
        for r in results
    ]
    if results:
        rows.append(
            [
                "合计",
                "",
                fmt(sum((D(r["principal_in"]) for r in results), D("0"))),
                fmt(sum((D(r["court_costs_in"]) for r in results), D("0"))),
                fmt(sum((D(r["general_interest"]) for r in results), D("0"))),
                fmt(sum((D(r["double_interest"]) for r in results), D("0"))),
                fmt(sum((D(r["total_paid"]) for r in results), D("0"))),
                fmt(sum((D(r["total_outstanding"]) for r in results), D("0"))),
            ]
        )
    body.append(
        _table(["执行案号", "债权人", "本金", "费用", "一般利息", "加倍利息", "已清偿", "剩余债权"], rows)
    )

    if dist:
        body.append(_p("三、分配方案", size=26, bold=True))
        req = dist.get("request", {})
        body.append(
            _p(
                f"分配方式：{req.get('mode_label', '')}；优先债权先行："
                f"{'是' if req.get('settle_priority_first') else '否'}；"
                f"尾差处理：{req.get('tie_break_label', '')}。",
                indent=True,
            )
        )
        drows = [
            [
                l["case_no"],
                l["creditor"],
                str(l["priority_rank"]),
                fmt(l["priority_amount"]),
                fmt(l["ordinary_amount"]),
                fmt(l["total"]),
                fmt(l["remaining_after"]),
            ]
            for l in dist.get("lines", [])
        ]
        drows.append(["合计", "", "", "", "", fmt(dist.get("allocated_total", "0")), ""])
        body.append(
            _table(["执行案号", "债权人", "顺位", "优先债权", "普通债权", "本次分配", "分配后剩余"], drows)
        )
        body.append(_p("四、分配过程说明", size=26, bold=True))
        for line in dist.get("trace", []):
            body.append(_p(line, indent=True))

    body.append(_p("五、法律依据与规则适用", size=26, bold=True))
    applicable = [e for e in snapshot.get("rule_evaluations", []) if e.get("status") == "applicable"]
    for ev in applicable:
        basis = "；".join(f"{b['source']}{b['article']}" for b in ev.get("legal_basis", []))
        body.append(_p(f"{ev['rule_id']} {ev['title']}（规则版本 {ev['rule_version']}）：{basis}", indent=True))
    if not applicable:
        body.append(_p("本次未命中任何自动提示规则，请人工核对适用法律。", indent=True))

    review = snapshot.get("review")
    if review:
        body.append(_p("六、复核情况", size=26, bold=True))
        body.append(_p(f"复核结论：{review.get('summary', '')}。", indent=True))
        for item in review.get("items", []):
            if item.get("level") in ("error", "warning"):
                body.append(_p(f"[{item.get('level_label')}] {item.get('title')}：{item.get('detail')}", indent=True))

    body.append(_p("七、说明事项", size=26, bold=True))
    for note in [
        "1. 本方案由执行款核算与分配工具生成，金额均按核算截止日计算，采用实际天数、年利率除以 365 的口径，逐段四舍五入至分。",
        "2. 加倍部分债务利息按日万分之一点七五计算。",
        "3. 本方案所载法律规则仅为提示，是否适用及最终分配结果由承办人审查确认。",
        f"4. 本方案对应核算快照 {snapshot.get('snapshot_id', '')}，规则版本 {snapshot.get('rules_version', '')}。",
    ]:
        body.append(_p(note, indent=True))
    body.append(_p(f"生成时间：{snapshot.get('created_at', datetime.now().isoformat(timespec='seconds'))}", align="right"))
    body.append(_p(f"快照指纹：{snapshot.get('payload_hash', '')}", size=18, align="right"))

    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>'
        + "".join(body)
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1134" w:right="1247" w:bottom="1134" w:left="1247"/></w:sectPr>'
        "</w:body></w:document>"
    )

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(out, "w", ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("_rels/.rels", RELS)
        zf.writestr("word/document.xml", document)
    return out
